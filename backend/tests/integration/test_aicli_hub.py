"""The lite-aicli hub mounted in Banyan (design §7.1, provider `aicli`), in process: the facade
answers only its own host, the app shell never answers under /aicli, /health reports it without
letting it decide the overall status. Over real sockets with a real connector: test_aicli_e2e.py."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from banyan.config import Settings
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.steward import FakeSteward
from tests.conftest import API_TOKEN, app_client, settings_for

FACADE_KEY = "test-facade-key-" + "k" * 32
ACCOUNT = "owner"
INDEX = "<!doctype html><title>Banyan</title>"


def with_hub(url: str, tmp_path: Path, **changes: Any) -> Settings:
    return settings_for(url).model_copy(
        update={"aicli_tokens_file": tmp_path / "hub-tokens.json", "aicli_account": ACCOUNT,
                "aicli_facade_key": SecretStr(FACADE_KEY), **changes}
    )  # fmt: skip


@pytest.fixture
async def hub_app(migrated_url: str, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(INDEX)
    app = create_app(
        with_hub(migrated_url, tmp_path, frontend_dist=dist),
        steward=FakeSteward(), llm=FakeLLM().client(),
    )  # fmt: skip
    async with app_client(app, token=API_TOKEN) as client:
        yield client


def facade(key: str = FACADE_KEY, **headers: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}", **headers}


async def test_the_facade_answers_its_host_and_says_when_no_connector_is_online(
    hub_app: httpx.AsyncClient,
) -> None:
    # httpx's in-process transport is a loopback peer, like Banyan's own role client.
    r = await hub_app.get(f"/aicli/a/{ACCOUNT}/v1/models", headers=facade())
    assert r.status_code == 503
    assert r.json()["error"]["type"] == "liteaicli_connector_offline"


@pytest.mark.parametrize(
    "headers",
    [{"X-Forwarded-For": "203.0.113.9"}, {"Forwarded": "for=203.0.113.9"}, {"Via": "1.1 caddy"}],
)
async def test_the_facade_refuses_anything_that_came_through_a_proxy(
    hub_app: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    r = await hub_app.get(f"/aicli/a/{ACCOUNT}/v1/models", headers=facade(**headers))
    assert r.status_code == 403
    assert INDEX not in r.text


async def test_the_facade_needs_its_key(hub_app: httpx.AsyncClient) -> None:
    r = await hub_app.get(f"/aicli/a/{ACCOUNT}/v1/models", headers=facade("wrong-" + "x" * 32))
    assert r.status_code == 401


async def test_the_app_shell_never_answers_under_aicli(hub_app: httpx.AsyncClient) -> None:
    for path in ("/aicli", "/aicli/", "/aicli/nothing-here", "/aicli/a/owner/v1/unknown"):
        r = await hub_app.get(path)
        assert r.status_code == 404, path
        assert INDEX not in r.text, path
    assert (await hub_app.get("/topics/x")).text == INDEX  # the shell still answers pages


async def test_health_reports_the_connector_without_degrading(hub_app: httpx.AsyncClient) -> None:
    body = (await hub_app.get("/health")).json()
    assert (body["status"], body["checks"]["aicli"]) == ("ok", "unreachable")


async def test_without_the_hub_nothing_is_mounted(api: httpx.AsyncClient) -> None:
    assert (await api.get("/health")).json()["checks"]["aicli"] == "not_configured"
    r = await api.get(f"/aicli/a/{ACCOUNT}/v1/models", headers=facade())
    assert (r.status_code, r.json()) == (404, {"detail": "Not Found"})  # FastAPI's, not the hub's


async def test_serve_with_the_hub_and_its_in_process_worker_starts(
    migrated_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Validated as `banyan serve` reads them (the worker in process, the default), then moved to
    # the test schema, which Settings refuses for real deployments.
    monkeypatch.setenv("LITEAICLI_FACADE_KEY", FACADE_KEY)
    settings = Settings(
        _env_file=None, database_url=migrated_url, api_token=API_TOKEN,
        aicli_tokens_file=tmp_path / "hub-tokens.json", aicli_account=ACCOUNT,
    ).model_copy(update={"db_schema": settings_for(migrated_url).db_schema})  # fmt: skip
    assert settings.run_worker is True
    app = create_app(settings, steward=FakeSteward(), llm=FakeLLM().client())
    async with app_client(app) as client:
        body = (await client.get("/health")).json()
    assert (body["status"], body["checks"]["aicli"]) == ("ok", "unreachable")
