"""End to end over real sockets, no network beyond loopback (design §7.1, provider `aicli`): Banyan
on real uvicorn with the hub mounted ← the real lite-aicli connector (`run_connector`, over a real
WebSocket) → its `http` upstream, a fake OpenAI server on loopback. Banyan's role layer calls the
facade like the roles file on the VM says. No real model, no vendor CLI, no subscription."""

import asyncio
import json
import socket
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
import websockets
from lite_aicli.connector.client import run_connector
from lite_aicli.hub import FileTokenStore
from lite_aicli.upstreams.config import parse
from lite_aicli.upstreams.layer import Upstreams
from pydantic import BaseModel
from pydantic_ai import models
from sqlalchemy import select, text
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from banyan.llm import CallContext, Role, RoleClient, RoleError, RolesConfig, UsageCollector
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.models import Job, JobKind
from banyan.steward import FakeSteward
from banyan.worker.connector import OFFLINE_REASON
from tests.conftest import Sessions
from tests.integration.test_aicli_hub import ACCOUNT, FACADE_KEY, with_hub

MODEL = "claude-sonnet-5-5"


class Notes(BaseModel):
    summary: str


@dataclass
class FakeOpenAI:
    """The connector's upstream: answers a chat completion with the output tool's call."""

    bodies: list[dict[str, Any]] = field(default_factory=list)

    def app(self) -> Starlette:
        async def chat(request: Request) -> JSONResponse:
            body = await request.json()
            self.bodies.append(body)
            tool = body["tools"][0]["function"]["name"]  # Pydantic AI's output tool
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": tool, "arguments": json.dumps({"summary": "via the laptop"})},
            }]}  # fmt: skip
            return JSONResponse({
                "id": "r1", "object": "chat.completion", "created": 1, "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            })  # fmt: skip

        return Starlette(routes=[Route("/v1/chat/completions", chat, methods=["POST"])])


@contextmanager
def serving(app: Any, **options: Any) -> Iterator[int]:
    """`app` on real uvicorn, on an ephemeral loopback port, in a thread; yields the port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port: int = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", **options))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        while not server.started:
            if not thread.is_alive():
                raise RuntimeError("the server did not start")
            threading.Event().wait(0.01)
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


async def until(check: Callable[[], bool], timeout_s: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not check():
        if loop.time() > deadline:
            raise TimeoutError("the condition did not hold in time")
        await asyncio.sleep(0.02)


@dataclass
class Stack:
    port: int
    app: Any
    tokens: FileTokenStore
    upstream: FakeOpenAI
    upstream_port: int
    tmp: Path
    tasks: list[asyncio.Task[int]] = field(default_factory=list)
    stops: list[asyncio.Event] = field(default_factory=list)

    def online(self) -> bool:
        return self.app.state.hub.registry.get(ACCOUNT) is not None

    async def connect(self) -> asyncio.Event:
        """The owner's `liteaicli connect`, with a token from the hub's tokens file."""
        cfg = parse({
            "hub": f"http://127.0.0.1:{self.port}/aicli/connect",
            "upstreams": {"sub": {
                "kind": "http", "base_url": f"http://127.0.0.1:{self.upstream_port}",
                "models": [MODEL], "features": ["tools", "structured", "stream"],
            }},
        })  # fmt: skip
        stop = asyncio.Event()
        self.stops.append(stop)
        self.tasks.append(asyncio.create_task(run_connector(
            cfg, token=self.tokens.add(ACCOUNT, "laptop"),
            upstreams=Upstreams(cfg, state_dir=self.tmp / "connector-state"),
            on_status=lambda line: None, stop=stop,
        )))  # fmt: skip
        await until(self.online)
        return stop

    def roles(self) -> RoleClient:
        """As deploy/oracle/roles.yaml.example: notes.update on provider `aicli`."""
        base = f"http://127.0.0.1:{self.port}/aicli/a/{ACCOUNT}/v1"
        config = RolesConfig.model_validate({
            "providers": {"aicli": {"kind": "openai_compatible", "base_url": base,
                                    "api_key_env": "LITEAICLI_FACADE_KEY"}},
            "models": [{"provider": "aicli", "name": MODEL, "tools": True, "structured": True,
                        "context": 200000}],
            "roles": {role.value: f"aicli/{MODEL}" for role in Role},
        })  # fmt: skip
        return RoleClient.from_config(config, timeout_s=20)


@pytest.fixture
async def stack(
    migrated_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Stack]:
    monkeypatch.setenv("LITEAICLI_FACADE_KEY", FACADE_KEY)
    # The role layer's real OpenAI model, aimed at the facade on loopback only (rule 8 holds: the
    # far end is FakeOpenAI). conftest refuses every non-test model otherwise.
    monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", True)
    upstream = FakeOpenAI()
    app = create_app(with_hub(migrated_url, tmp_path), steward=FakeSteward(),
                     llm=FakeLLM().client())  # fmt: skip
    # uvicorn's defaults, as `banyan serve` runs it (proxy headers on, from loopback).
    with serving(upstream.app(), lifespan="off") as up_port, serving(app) as port:
        s = Stack(port, app, FileTokenStore(tmp_path / "hub-tokens.json"), upstream, up_port,
                  tmp_path)  # fmt: skip
        try:
            yield s
        finally:
            for stop in s.stops:
                stop.set()
            await asyncio.wait_for(asyncio.gather(*s.tasks, return_exceptions=True), 10)


async def notes_call(client: RoleClient, usage: UsageCollector) -> Notes:
    return await client.structured(
        Role.NOTES_UPDATE, Notes, instructions="update the notes", prompt="Services",
        context=CallContext(path_kind="notes"), usage=usage,
    )  # fmt: skip


async def test_a_role_is_served_through_the_connector_until_it_stops(stack: Stack) -> None:
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{stack.port}") as http:
        assert (await http.get("/health")).json()["checks"]["aicli"] == "unreachable"
        stop = await stack.connect()
        health = (await http.get("/health")).json()
        assert (health["status"], health["checks"]["aicli"]) == ("ok", "ok")

        client, usage = stack.roles(), UsageCollector()
        assert await notes_call(client, usage) == Notes(summary="via the laptop")
        assert client.provenance(Role.NOTES_UPDATE) == f"notes.update:aicli:{MODEL}"
        (row,) = usage.records
        assert (row.provider, row.model, row.ok, row.input_tokens, row.output_tokens) == (
            "aicli", MODEL, True, 11, 7,
        )  # fmt: skip
        (sent,) = stack.upstream.bodies
        assert sent["model"] == MODEL
        assert sent["messages"][-1] == {"role": "user", "content": "Services"}

        stop.set()
        await until(lambda: not stack.online())
        offline = UsageCollector()
        with pytest.raises(RoleError) as failed:
            await notes_call(client, offline)
        assert (failed.value.unavailable, failed.value.code) == (
            "connector_offline", "connector_offline",
        )  # fmt: skip
        assert [(r.ok, r.error_kind) for r in offline.records] == [(False, "provider")]
        assert len(stack.upstream.bodies) == 1  # nothing reached the laptop
        assert (await http.get("/health")).json()["checks"]["aicli"] == "unreachable"


async def test_the_facade_refuses_a_request_that_came_through_the_proxy(stack: Stack) -> None:
    await stack.connect()
    url = f"http://127.0.0.1:{stack.port}/aicli/a/{ACCOUNT}/v1/models"
    async with httpx.AsyncClient() as http:
        mine = await http.get(url, headers={"Authorization": f"Bearer {FACADE_KEY}"})
        proxied = await http.get(url, headers={"Authorization": f"Bearer {FACADE_KEY}",
                                               "X-Forwarded-For": "203.0.113.9"})  # fmt: skip
    assert mine.status_code == 200
    assert [m["id"] for m in mine.json()["data"]] == [MODEL]
    assert proxied.status_code == 403


async def test_a_connector_without_a_token_is_closed_4401(stack: Stack) -> None:
    async with websockets.connect(
        f"ws://127.0.0.1:{stack.port}/aicli/connect",
        subprotocols=["liteaicli.v1"],  # type: ignore[list-item]
    ) as ws:
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await asyncio.wait_for(ws.recv(), 5)
    assert closed.value.rcvd is not None and closed.value.rcvd.code == 4401
    assert not stack.online()


async def test_jobs_paused_while_offline_are_due_once_the_connector_connects(
    stack: Stack, db: Sessions
) -> None:
    # As a notes update paused by an offline connector leaves it (test_connector_pause.py).
    async with db() as s:
        later = text("now() + interval '30 minutes'")
        s.add(Job(kind=JobKind.NOTES_UPDATE, idempotency_key="paused", payload={},
                  last_error=OFFLINE_REASON, run_after=later))  # fmt: skip
        await s.commit()

    async def run_after() -> datetime:
        async with db() as s:
            return (await s.scalars(select(Job.run_after))).one()

    await asyncio.sleep(0.3)
    assert await run_after() > datetime.now(UTC) + timedelta(minutes=25)  # offline: untouched
    await stack.connect()  # the app's own watcher sees it (main.create_app's lifespan)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10
    while await run_after() > datetime.now(UTC):
        assert loop.time() < deadline, "the paused job did not become due"
        await asyncio.sleep(0.05)
