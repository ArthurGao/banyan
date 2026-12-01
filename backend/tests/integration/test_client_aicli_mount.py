"""lite-aicli's local entrance served inside Banyan at /_aicli (client edition, design §14): a role
call goes through it over real HTTP, streamed; other pages on this computer cannot use it. The
upstream is a fake OpenAI server on loopback (lite-aicli's `http` kind), never a real model."""

import asyncio
import json
import secrets
import signal
import socket
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from pydantic_ai import models
from sse_starlette.sse import AppStatus
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from banyan.client.aicli import local_app
from banyan.llm import CallContext, Role, RoleClient, UsageCollector, load_roles
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from tests.conftest import settings_for

WORDS = ["Service ", "gives ", "pods ", "a stable IP."]
ROLES = """
providers:
  aicli:
    kind: openai_compatible
    base_url_env: BANYAN_AICLI_BASE_URL
    api_key_env: BANYAN_AICLI_TOKEN
models:
  - {provider: aicli, name: fake-model, tools: true, structured: true, context: 32000}
roles:
""" + "".join(f"  {role.value}: aicli/fake-model\n" for role in Role)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _chunk(model: str, delta: dict[str, str], finish: str | None = None) -> dict[str, object]:
    choice = {"index": 0, "delta": delta, "finish_reason": finish}
    return {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": model,
            "choices": [choice]}  # fmt: skip


async def _fake_chat(request: Request) -> Response:
    model = (await request.json())["model"]

    async def chunks() -> AsyncIterator[str]:
        for i, word in enumerate(WORDS):
            delta = {"role": "assistant", "content": word} if i == 0 else {"content": word}
            yield f"data: {json.dumps(_chunk(model, delta))}\n\n"
        end = _chunk(model, {}, "stop")
        end["usage"] = {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}
        yield f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n"

    return StreamingResponse(chunks(), media_type="text/event-stream")


async def _fake_models(request: Request) -> Response:
    return JSONResponse({"object": "list", "data": [{"id": "fake-model", "object": "model"}]})


@pytest.fixture
async def served(
    migrated_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[int, str]]:
    upstream_port, port, token = _free_port(), _free_port(), secrets.token_urlsafe(24)
    config = tmp_path / "aicli" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        f'[upstreams.fake]\nkind = "http"\nbase_url = "http://127.0.0.1:{upstream_port}"\n'
        'models = ["fake-model"]\nfeatures = ["stream"]\n',
        encoding="utf-8",
    )
    entrance, upstreams = local_app(config, tmp_path / "aicli" / "state", port=port, token=token)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>shell</title>", encoding="utf-8")
    settings = settings_for(migrated_url).model_copy(update={"frontend_dist": dist})
    upstream = Starlette(
        routes=[
            Route("/v1/chat/completions", _fake_chat, methods=["POST"]),
            Route("/v1/models", _fake_models),
        ]
    )
    banyan = create_app(settings, llm=FakeLLM().client(), aicli_local=entrance)
    servers = [
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=p, log_level="warning"))
        for app, p in ((upstream, upstream_port), (banyan, port))
    ]
    # Two uvicorn servers in one thread each install and later "restore" signal handlers; the
    # second restores the first's, which sse-starlette then finds and reads as shut down.
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    for _ in range(500):  # up to 10 s
        if all(s.started for s in servers):
            break
        await asyncio.sleep(0.02)
    monkeypatch.setenv("BANYAN_AICLI_BASE_URL", f"http://127.0.0.1:{port}/_aicli/v1")
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", token)
    try:
        yield port, token
    finally:
        for s in servers:
            s.should_exit = True
        await asyncio.gather(*tasks)
        await upstreams.aclose()
        # Otherwise every later test's SSE stream would end at once (`banyan start` runs one
        # server, and the process ends with it).
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        AppStatus.should_exit = False


async def test_a_role_streams_through_the_mounted_entrance(
    served: tuple[int, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The model at the end is the fake server above, on loopback: no real model is reached
    # (AGENTS.md rule 8), so Pydantic AI's guard may let this one request through.
    monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", True)
    roles = tmp_path / "roles.yaml"
    roles.write_text(ROLES, encoding="utf-8")
    client = RoleClient.from_config(load_roles(roles), timeout_s=10)
    usage = UsageCollector()
    text = ""
    async for piece in client.stream(
        Role.ANSWER_COMPOSE, instructions="answer", prompt="What does a Service give pods?",
        context=CallContext(path_kind="test"), usage=usage,
    ):  # fmt: skip
        assert isinstance(piece, str)
        text += piece
    assert text == "".join(WORDS)
    (record,) = usage.records
    assert (record.provider, record.model, record.ok) == ("aicli", "fake-model", True)


async def test_other_pages_cannot_use_the_entrance(served: tuple[int, str]) -> None:
    port, token = served
    base = f"http://127.0.0.1:{port}"
    bearer = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient() as http:
        assert (await http.get(f"{base}/_aicli/v1/models")).status_code == 401
        forged = await http.get(f"{base}/_aicli/v1/models", headers={**bearer, "Host": "evil.test"})
        assert forged.status_code == 400  # Banyan's own Host check, before lite-aicli's (421)
        assert (await http.get(f"{base}/_aicli/v1/models", headers=bearer)).status_code == 200
        unknown = await http.get(f"{base}/_aicli/nothing-here")
        assert "shell" not in unknown.text  # not the app shell's catch-all
