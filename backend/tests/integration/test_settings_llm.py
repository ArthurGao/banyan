"""`/v1/settings/llm`: choosing the AI that answers (client edition, design §14, C5). lite-aicli's
checks are faked at their boundary; no CLI runs."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from lite_aicli.doctor import Check

from banyan.client import llm
from banyan.client.choice import LocalLlmChoice
from banyan.llm import RoleClient
from banyan.llm.fakes import FakeLLM
from banyan.llm.roles import Role
from banyan.main import create_app
from tests.conftest import API_TOKEN, app_client, settings_for

READY = [
    Check("claude: claude login", "ok", "logged in"),
    Check("codex: codex CLI", "fail", "not found on PATH: install it and sign in"),
    Check("gemini: agy login", "ok", "signed in with Google"),
    Check("gemini: Antigravity terms", "warn", "Antigravity's terms forbid this use"),
]


@pytest.fixture(autouse=True)
def aicli_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BANYAN_AICLI_BASE_URL", "http://127.0.0.1:1/_aicli/v1")
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", "t")


LOOPBACK = {"Host": "127.0.0.1"}  # the client edition answers only this computer


def client_app(url: str, home: Path, run: Callable[..., list[Any]] = lambda *a, **k: READY) -> Any:
    models = llm.load_models(home)
    client = RoleClient.from_config(llm.roles_for(models, "claude"), timeout_s=5)
    chooser = LocalLlmChoice(
        home, models, home / "config.toml", home / "state", client, timeout_s=5, run=run
    )
    settings = settings_for(url).model_copy(
        update={"edition": "client", "knowledge_dir": home / "kb", "run_worker": True}
    )
    return create_app(settings, llm=client, llm_choice=chooser), client


async def test_the_server_edition_has_no_choice(migrated_url: str) -> None:
    app = create_app(settings_for(migrated_url), llm=FakeLLM().client())
    async with app_client(app, token=API_TOKEN) as http:
        got = await http.get("/v1/settings/llm")
        meta = (await http.get("/v1/meta")).json()

    assert (got.status_code, got.json()["title"]) == (404, "not_supported")
    assert meta["llm_choice"] is False


async def test_the_page_lists_each_cli_and_the_choice(migrated_url: str, tmp_path: Path) -> None:
    app, _ = client_app(migrated_url, tmp_path)
    async with app_client(app, token=API_TOKEN) as http:
        body = (await http.get("/v1/settings/llm", headers=LOOPBACK)).json()
        meta = (await http.get("/v1/meta", headers=LOOPBACK)).json()

    assert meta["llm_choice"] is True
    assert (body["chosen"], body["gemini_warning_accepted"]) == ("claude", False)
    options = {o["id"]: o for o in body["options"]}
    assert options["claude"] == {
        "id": "claude", "label": "Claude", "strong_model": "claude-sonnet-5-5",
        "cheap_model": "claude-haiku-5-5", "ready": True, "problems": [], "warning": None,
    }  # fmt: skip
    assert options["codex"]["ready"] is False
    assert options["codex"]["problems"] == ["not found on PATH: install it and sign in"]
    assert "suspended" in options["gemini"]["warning"]
    assert "Antigravity" in options["gemini"]["warning"]  # Gemini runs through Antigravity CLI
    assert "Gemini CLI" not in options["gemini"]["warning"]


async def test_gemini_asks_first_then_switches_every_role(
    migrated_url: str, tmp_path: Path
) -> None:
    app, client = client_app(migrated_url, tmp_path)
    async with app_client(app, token=API_TOKEN) as http:
        refused = await http.put("/v1/settings/llm", json={"cli": "gemini"}, headers=LOOPBACK)
        still = (await http.get("/v1/settings/llm", headers=LOOPBACK)).json()["chosen"]
        accepted = await http.put(
            "/v1/settings/llm",
            json={"cli": "gemini", "accept_gemini_warning": True},
            headers=LOOPBACK,
        )

    assert (refused.status_code, refused.json()["title"]) == (409, "gemini_warning_not_accepted")
    assert "suspended" in refused.json()["detail"]
    assert still == "claude"
    assert accepted.status_code == 200
    assert (accepted.json()["chosen"], accepted.json()["gemini_warning_accepted"]) == (
        "gemini",
        True,
    )
    assert client.provenance(Role.ANSWER_COMPOSE) == "answer.compose:aicli:gemini-4-hydrogen-high"


async def test_a_cli_that_is_not_ready_cannot_be_chosen(migrated_url: str, tmp_path: Path) -> None:
    app, client = client_app(migrated_url, tmp_path)
    async with app_client(app, token=API_TOKEN) as http:
        refused = await http.put("/v1/settings/llm", json={"cli": "codex"}, headers=LOOPBACK)

    assert (refused.status_code, refused.json()["title"]) == (409, "cli_not_ready")
    assert "not found on PATH" in refused.json()["detail"]
    assert client.provenance(Role.ANSWER_COMPOSE) == "answer.compose:aicli:claude-sonnet-5-5"


async def test_an_unknown_cli_is_a_validation_error(migrated_url: str, tmp_path: Path) -> None:
    app, _ = client_app(migrated_url, tmp_path)
    async with app_client(app, token=API_TOKEN) as http:
        refused = await http.put("/v1/settings/llm", json={"cli": "deepseek"}, headers=LOOPBACK)

    assert refused.status_code == 422


async def test_the_choice_needs_the_token(migrated_url: str, tmp_path: Path) -> None:
    app, _ = client_app(migrated_url, tmp_path)
    async with app_client(app, token=None) as http:
        assert (await http.get("/v1/settings/llm", headers=LOOPBACK)).status_code == 401
        assert (
            await http.put("/v1/settings/llm", json={"cli": "claude"}, headers=LOOPBACK)
        ).status_code == 401
