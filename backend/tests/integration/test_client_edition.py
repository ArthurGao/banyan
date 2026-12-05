"""What the client edition changes in the running app (design §14): only this computer may call it
(Host check against DNS rebinding), `/v1/meta` tells the frontend what it can offer, and the worker
never runs as a second process next to SQLite."""

from pathlib import Path

import httpx
import pytest
from starlette.applications import Starlette
from typer.testing import CliRunner

from banyan.cli import app as cli
from banyan.config import Settings
from banyan.knowledge import LocalKnowledge
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.steward import HttpStewardClient
from banyan.steward.client import MemoryEditor
from tests.conftest import API_TOKEN, app_client, client_for, settings_for


def _client_settings(url: str, tmp_path: Path) -> Settings:
    return settings_for(url).model_copy(
        update={"edition": "client", "knowledge_dir": tmp_path / "kb", "run_worker": True}
    )


async def test_the_client_edition_answers_only_loopback_hosts(
    migrated_url: str, tmp_path: Path
) -> None:
    local = LocalKnowledge(tmp_path / "kb")
    app = create_app(
        _client_settings(migrated_url, tmp_path), llm=FakeLLM().client(), steward=local
    )
    async with app_client(app, token=API_TOKEN) as http:
        assert (await http.get("/health", headers={"Host": "localhost:8800"})).status_code == 200
        assert (await http.get("/health", headers={"Host": "127.0.0.1:8801"})).status_code == 200
        rebinding = await http.get("/health", headers={"Host": "evil.test"})
        assert rebinding.status_code == 400


async def test_the_server_edition_keeps_any_host(api: httpx.AsyncClient) -> None:
    assert (await api.get("/health", headers={"Host": "api.example.org"})).status_code == 200


async def test_meta_on_the_server_edition(migrated_url: str) -> None:
    # No knowledge backend configured: nothing takes hand-written memories.
    app = create_app(settings_for(migrated_url), llm=FakeLLM().client())
    async with app_client(app, token=API_TOKEN) as http:
        meta = (await http.get("/v1/meta")).json()
    assert meta == {
        "edition": "server", "memory_editing": False, "web_search": False, "llm_choice": False,
        "chat_import_enabled": False,
    }  # fmt: skip
    assert not issubclass(HttpStewardClient, MemoryEditor)  # steward's client neither


async def test_serving_the_entrance_checks_the_host_whatever_the_edition(migrated_url: str) -> None:
    # banyan.env edited to drop BANYAN_EDITION must not drop the loopback-only check.
    entrance = Starlette()
    app = create_app(settings_for(migrated_url), llm=FakeLLM().client(), aicli_local=entrance)
    async with app_client(app, token=API_TOKEN) as http:
        assert (await http.get("/health", headers={"Host": "evil.test"})).status_code == 400
        assert (await http.get("/health", headers={"Host": "localhost"})).status_code == 200


async def test_meta_on_the_client_edition(migrated_url: str, tmp_path: Path) -> None:
    local = LocalKnowledge(tmp_path / "kb")
    app = create_app(
        _client_settings(migrated_url, tmp_path), llm=FakeLLM().client(), steward=local
    )
    async with app_client(app, token=API_TOKEN) as http:
        meta = await http.get("/v1/meta", headers={"Host": "localhost"})
        assert meta.json() == {
            "edition": "client", "memory_editing": True, "web_search": False, "llm_choice": False,
            "chat_import_enabled": False,
        }  # fmt: skip


async def test_meta_needs_the_token(migrated_url: str) -> None:
    async with client_for(migrated_url) as http:
        assert (await http.get("/v1/meta")).status_code == 401


def test_the_worker_does_not_run_apart_on_the_client_edition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # no developer .env (it may name a steward)
    monkeypatch.setenv("BANYAN_EDITION", "client")
    monkeypatch.setenv("BANYAN_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/b.db")
    monkeypatch.setenv("BANYAN_API_TOKEN", "t" * 32)
    monkeypatch.setenv("BANYAN_KNOWLEDGE_DIR", str(tmp_path / "kb"))
    monkeypatch.setenv("BANYAN_FAKES", "true")
    result = CliRunner().invoke(cli, ["worker"])
    assert result.exit_code == 2
    assert "banyan start" in result.output
