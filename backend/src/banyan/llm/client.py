"""Calling a role: one model, a timeout, one retry on invalid structured output, a usage row per
attempt (design §7.2). There is no fallback: a failure raises `RoleError`."""

import asyncio
import os
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from pydantic import BaseModel
from pydantic_ai import Agent, AgentRunResultEvent, capture_run_messages
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    ModelMessage,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
)
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import UsageLimits

from banyan.llm.config import ProviderConfig, RolesConfig
from banyan.llm.roles import Role
from banyan.llm.usage import CallContext, ErrorKind, UsageCollector, UsageRecord

T = TypeVar("T", bound=BaseModel)

STRUCTURED_ATTEMPTS = 2  # the first try and one retry on invalid output, same model

# A tool the answer loop may call (design §6.2): a plain async function whose parameters and
# docstring describe it to the model. Callers outside banyan.llm never see Pydantic AI.
Tool = Callable[..., Awaitable[str]]


@dataclass(frozen=True)
class ToolCalled:
    """The model called a tool. Streamed between text chunks, in order: text before it was the
    model thinking aloud, not the answer (the client drops it, design §9)."""

    name: str
    args: dict[str, Any]


# The model is out of reach for a while, through no fault of the request (design §7.1, provider
# `aicli`): the lite-aicli facade has no connector online, the subscription's daily limit is
# reached, or every slot of the CLI is taken by other calls (busy). Still kind "provider" (a
# stored error kind); `unavailable` says which, so a job pauses instead of spending its attempts
# and the learner is told what to do.
Unavailable = Literal["connector_offline", "over_limit", "busy"]


@dataclass(frozen=True)
class UnavailableSpec:
    provider_type: str  # the facade's error `type`
    code: str  # the SSE `error` / problem code (design §9)
    text: str  # the fixed message: the provider's body is never shown for these


UNAVAILABLE: dict[Unavailable, UnavailableSpec] = {
    "connector_offline": UnavailableSpec(
        "liteaicli_connector_offline", "connector_offline", "the subscription connector is offline"
    ),
    "over_limit": UnavailableSpec(
        "liteaicli_over_limit", "aicli_over_limit", "the subscription's daily limit is reached"
    ),
    "busy": UnavailableSpec(
        "liteaicli_busy", "aicli_busy", "the subscription is busy with other calls"
    ),
}
_BY_PROVIDER_TYPE: dict[str, Unavailable] = {
    spec.provider_type: kind for kind, spec in UNAVAILABLE.items()
}


class RoleError(Exception):
    """A role call failed (design §6.4 row 7): the caller stops; nothing is retried elsewhere."""

    def __init__(
        self, role: Role, kind: ErrorKind, detail: str, *, unavailable: Unavailable | None = None
    ) -> None:
        if unavailable is not None:
            detail = UNAVAILABLE[unavailable].text
        super().__init__(f"{role.value} failed ({kind}): {detail}")
        self.role = role
        self.kind = kind
        self.detail = detail
        self.unavailable = unavailable

    @property
    def code(self) -> str:
        """The client-facing error code (design §9)."""
        if self.unavailable is not None:
            return UNAVAILABLE[self.unavailable].code
        return f"role_{self.kind}"


@dataclass(frozen=True)
class RoleModel:
    """A role's model, named for provenance (`role:provider:model`, AGENTS.md rule 5)."""

    provider: str
    name: str
    model: Model
    base_url: str | None = None  # where an OpenAI-compatible provider is reached
    # Multiplies every timeout of this role's calls, for a model known to be slower (the client
    # edition's Gemini through Antigravity CLI). Lives with the model, so a switch changes both.
    timeout_scale: float = 1.0
    context: int = 200_000  # the model's context window in tokens (roles config `context`)


class RoleClient:
    def __init__(self, models: Mapping[Role, RoleModel], *, timeout_s: float) -> None:
        self._timeout_s = timeout_s
        # One agent per role, built once (design §12 B4); instructions, output type and tools are
        # given per call. Pydantic AI's own output retries are off: the role layer retries once.
        # Model and agent live in one table, so swapping it (`replace_with`) is one assignment.
        self._table: dict[Role, tuple[RoleModel, Agent[None, Any]]] = {
            role: (m, Agent(m.model, retries={"output": 0})) for role, m in models.items()
        }

    @classmethod
    def from_config(
        cls, config: RolesConfig, *, timeout_s: float, timeout_scale: float = 1.0
    ) -> "RoleClient":
        models = {}
        for role in config.roles:
            spec = config.model_for(role)
            assert spec is not None  # RolesConfig validated the mapping
            provider = config.providers[spec.provider]
            url = provider.url()
            models[role] = RoleModel(
                spec.provider, spec.name, _build(provider, spec.name, url), url, timeout_scale,
                spec.context,
            )  # fmt: skip
        return cls(models, timeout_s=timeout_s)

    def replace_with(self, other: "RoleClient") -> None:
        """Take `other`'s models for every role from the next call on (the client edition's model
        choice, C5): one assignment of the table, so a call sees the old model and agent or the
        new ones; a call already running keeps the agent it started with. Everything holding this
        client — the API, the worker, the pipeline — sees the change."""
        self._table = other._table

    def roles(self) -> list[Role]:
        return sorted(self._table)

    def configured(self, role: Role) -> bool:
        return role in self._table

    def base_url(self, role: Role) -> str | None:
        entry = self._table.get(role)
        return entry[0].base_url if entry else None

    def timeout_s(self, role: Role) -> float:
        """How long a call of `role` may take (a stream given its own timeout scales that one)."""
        return self._timeout_s * self._model(role).timeout_scale

    def context_tokens(self, role: Role) -> int:
        """The context window of the model behind `role`, in tokens."""
        return self._model(role).context

    def provenance(self, role: Role) -> str:
        m = self._model(role)
        return f"{role.value}:{m.provider}:{m.name}"

    async def structured(
        self,
        role: Role,
        output_type: type[T],
        *,
        instructions: str,
        prompt: str,
        context: CallContext,
        usage: UsageCollector,
    ) -> T:
        m, agent = self._bound(role)
        for number in range(1, STRUCTURED_ATTEMPTS + 1):
            attempt = _Attempt(role, m, number, context, usage)
            with capture_run_messages() as messages:
                try:
                    async with asyncio.timeout(self._timeout_s * m.timeout_scale):
                        result = await agent.run(
                            prompt, output_type=output_type, instructions=instructions
                        )
                except BaseException as exc:
                    error = attempt.failed(exc, messages)
                    if isinstance(error, RoleError) and error.kind == "validation":
                        if number < STRUCTURED_ATTEMPTS:
                            continue  # one retry on invalid output, same model (design §7.2)
                    raise error from exc
            attempt.succeeded(result.usage.input_tokens, result.usage.output_tokens)
            return result.output
        raise AssertionError("unreachable")

    async def stream(
        self,
        role: Role,
        *,
        instructions: str,
        prompt: str,
        context: CallContext,
        usage: UsageCollector,
        validate: Callable[[str], None] | None = None,
        tools: Sequence[Tool] = (),
        max_steps: int | None = None,
        max_output_tokens: int | None = None,
        max_total_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> AsyncGenerator[str | ToolCalled]:
        """Text deltas as they arrive and, with `tools`, a `ToolCalled` for each call, in order
        (an agent loop, design §6.2). The final answer is the text after the last `ToolCalled`.
        The usage row (one for the whole loop) is added when the stream ends, however it ends:
        closed or cancelled is `aborted` (design §9); over `max_steps` requests or
        `max_total_tokens` tokens is `budget`. `validate` checks the final answer; raising
        ValueError makes the attempt a validation failure. A streamed answer is not retried:
        its tokens are out."""
        m, agent = self._bound(role)
        settings: ModelSettings | None = (
            {"max_tokens": max_output_tokens} if max_output_tokens else None
        )
        attempt = _Attempt(role, m, 1, context, usage)
        with capture_run_messages() as messages:
            try:
                async with (
                    asyncio.timeout((timeout_s or self._timeout_s) * m.timeout_scale),
                    agent.run_stream_events(
                        prompt, instructions=instructions, model_settings=settings,
                        toolsets=[FunctionToolset(list(tools))] if tools else None,
                        usage_limits=UsageLimits(
                            request_limit=max_steps, total_tokens_limit=max_total_tokens
                        ),
                    ) as events,
                ):  # fmt: skip
                    # A response's tool calls run after the response ends, so all its text
                    # comes before the `ToolCalled`: the client's reset there drops it all.
                    async for event in events:
                        match event:
                            case PartStartEvent(part=TextPart(content=text)) if text:
                                yield text
                            case PartDeltaEvent(delta=TextPartDelta(content_delta=text)) if text:
                                yield text
                            case FunctionToolCallEvent(part=call):
                                yield ToolCalled(call.tool_name, call.args_as_dict())
                            case AgentRunResultEvent(result=result):
                                output, run = result.output, result.usage
                if validate is not None:
                    validate(output)
            except BaseException as exc:
                raise attempt.failed(exc, messages) from exc
        attempt.succeeded(run.input_tokens, run.output_tokens)

    def _model(self, role: Role) -> RoleModel:
        return self._bound(role)[0]

    def _bound(self, role: Role) -> tuple[RoleModel, Agent[None, Any]]:
        try:
            return self._table[role]
        except KeyError:
            raise RoleError(role, "provider", "role has no model configured") from None


class _Attempt:
    """One provider attempt: it ends in exactly one usage row (design §4)."""

    def __init__(
        self, role: Role, m: RoleModel, number: int, context: CallContext, usage: UsageCollector
    ) -> None:
        self.role, self.m, self.number, self.context, self.usage = role, m, number, context, usage
        self.started = time.monotonic()

    def succeeded(self, input_tokens: int | None, output_tokens: int | None) -> None:
        self._row(input_tokens, output_tokens, None)

    def failed(self, exc: BaseException, messages: list[ModelMessage]) -> BaseException:
        """Records the attempt and returns what to raise. The role layer is a complete boundary:
        cancellation stays cancellation, every other failure becomes a RoleError."""
        kind = _classify(exc)
        self._row(*_tokens(messages), kind)
        if kind == "aborted":
            return exc
        return RoleError(
            self.role, kind, str(exc) or type(exc).__name__, unavailable=_unavailable(exc)
        )

    def _row(
        self, input_tokens: int | None, output_tokens: int | None, error: ErrorKind | None
    ) -> None:
        self.usage.add(
            UsageRecord(
                role=self.role.value,
                provider=self.m.provider,
                model=self.m.name,
                attempt=self.number,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                ok=error is None,
                error_kind=error,
                latency_ms=int((time.monotonic() - self.started) * 1000),
                context=self.context,
            )
        )


def _classify(exc: BaseException) -> ErrorKind:
    if isinstance(exc, asyncio.CancelledError | GeneratorExit):
        return "aborted"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, UsageLimitExceeded):
        return "budget"
    if isinstance(exc, UnexpectedModelBehavior | ValueError):
        # Pydantic AI's "output did not validate" (output retries are 0), or a stream's `validate`
        return "validation"
    return "provider"


def _unavailable(exc: BaseException) -> Unavailable | None:
    """The lite-aicli facade's refusals that mean "not now" (its error `type`)."""
    if isinstance(exc, ModelAPIError) and exc.provider_error_type is not None:
        return _BY_PROVIDER_TYPE.get(exc.provider_error_type)
    return None


def _tokens(messages: list[ModelMessage]) -> tuple[int | None, int | None]:
    """Tokens the provider reported for a failed attempt; None when it reported nothing."""
    responses = [m for m in messages if isinstance(m, ModelResponse)]
    if not responses:
        return None, None
    return (
        sum(r.usage.input_tokens for r in responses),
        sum(r.usage.output_tokens for r in responses),
    )


def _build(provider: ProviderConfig, name: str, url: str | None) -> Model:
    key = os.environ.get(provider.api_key_env) if provider.api_key_env else None
    if provider.kind == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        return AnthropicModel(name, provider=AnthropicProvider(api_key=key))
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    # `openai_compatible` (DeepSeek, Kimi, Ollama, llm-gateway) is `openai` with a base_url.
    return OpenAIChatModel(name, provider=OpenAIProvider(base_url=url, api_key=key or "unused"))
