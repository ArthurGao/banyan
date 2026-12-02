"""Choosing the AI CLI that answers (client edition, design §14, C5): what the API needs of it.

The client edition implements `LlmChooser` (`banyan.client.choice`); the server edition has none and
its roles come from the roles file. The choice swaps every role at once; a call already running
keeps the model it started with.
"""

from dataclasses import dataclass
from typing import Literal, Protocol, get_args

Cli = Literal["claude", "codex", "gemini"]
CLIS: tuple[Cli, ...] = get_args(Cli)


@dataclass(frozen=True)
class CliOption:
    id: Cli
    label: str
    strong_model: str
    cheap_model: str
    ready: bool  # installed and signed in to the subscription
    problems: tuple[str, ...]  # why it is not ready (lite-aicli's words, no account details)
    warning: str | None  # Gemini: Google's terms


@dataclass(frozen=True)
class LlmChoiceView:
    chosen: Cli
    gemini_warning_accepted: bool
    options: tuple[CliOption, ...]


class LlmChooser(Protocol):
    async def view(self) -> LlmChoiceView: ...

    async def choose(self, cli: Cli, *, accept_gemini_warning: bool) -> LlmChoiceView:
        """Switch every role to `cli`. Raises GeminiWarningNotAccepted or CliNotReady; nothing
        changes when it raises."""
