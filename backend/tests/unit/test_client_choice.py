"""Switching the AI CLI on the settings page (client edition, C5), with lite-aicli's checks faked at
their boundary (`run_checks`): no CLI runs here."""

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from lite_aicli.doctor import Check

from banyan.client import llm
from banyan.client.choice import LocalLlmChoice
from banyan.errors import CliNotReady, GeminiWarningNotAccepted
from banyan.llm import RoleClient
from banyan.llm.roles import Role

READY = [
    Check("config", "ok", "x"),
    Check("claude: claude CLI", "ok", "/bin/claude"),
    Check("claude: claude login", "ok", "logged in via claude.ai (max)"),
    Check("codex: codex CLI", "ok", "/bin/codex"),
    Check("codex: codex login", "ok", "signed in with ChatGPT"),
    Check("gemini: gemini CLI", "ok", "/bin/gemini"),
    Check("gemini: agy login", "ok", "signed in with Google"),
    Check("gemini: Antigravity terms", "warn", "Antigravity's terms forbid this use"),
]


def checks(*replaced: Check) -> Callable[..., list[Check]]:
    by_name = {c.name: c for c in READY} | {c.name: c for c in replaced}
    return lambda *a, **k: list(by_name.values())


@pytest.fixture(autouse=True)
def aicli_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BANYAN_AICLI_BASE_URL", "http://127.0.0.1:1/_aicli/v1")
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", "t")


def chooser(
    home: Path, run: Callable[..., list[Check]] | None = None
) -> tuple[LocalLlmChoice, RoleClient]:
    run = run or checks()
    models = llm.load_models(home)
    client = RoleClient.from_config(llm.roles_for(models, llm.read_choice(home).cli), timeout_s=5)
    choice = LocalLlmChoice(
        home, models, home / "config.toml", home / "state", client,
        timeout_s=5, run=run, today=lambda: date(2026, 12, 1),
    )  # fmt: skip
    return choice, client


async def test_the_view_lists_each_cli_with_its_models_and_readiness(tmp_path: Path) -> None:
    run = checks(Check("codex: codex login", "fail", "not signed in: run `codex login`"))
    choice, _ = chooser(tmp_path, run)

    view = await choice.view()

    assert view.chosen == "claude" and view.gemini_warning_accepted is False
    by_id = {o.id: o for o in view.options}
    assert [o.id for o in view.options] == ["claude", "codex", "gemini"]
    assert (by_id["claude"].ready, by_id["claude"].strong_model) == (True, "claude-sonnet-5-5")
    assert (by_id["codex"].ready, by_id["codex"].problems) == (
        False, ("not signed in: run `codex login`",))  # fmt: skip
    assert by_id["gemini"].ready is True  # the terms warning is a warning, not a problem
    assert by_id["gemini"].warning is not None and "suspend" in by_id["gemini"].warning
    assert by_id["claude"].warning is None


async def test_choosing_codex_moves_every_role_at_once_and_is_kept(tmp_path: Path) -> None:
    choice, client = chooser(tmp_path)

    view = await choice.choose("codex", accept_gemini_warning=False)

    assert view.chosen == "codex"
    assert client.provenance(Role.ANSWER_COMPOSE) == "answer.compose:aicli:gpt-5.6-terra"
    assert client.provenance(Role.JUDGE_SUFFICIENCY) == "judge.sufficiency:aicli:gpt-6-luna"
    assert llm.read_choice(tmp_path) == llm.Choice("codex", None)


async def test_gemini_needs_the_warning_accepted_once(tmp_path: Path) -> None:
    choice, client = chooser(tmp_path)

    with pytest.raises(GeminiWarningNotAccepted):
        await choice.choose("gemini", accept_gemini_warning=False)
    assert client.provenance(Role.NOTES_UPDATE) == "notes.update:aicli:claude-haiku-5-5"
    assert llm.read_choice(tmp_path).cli == "claude"

    view = await choice.choose("gemini", accept_gemini_warning=True)
    assert (view.chosen, view.gemini_warning_accepted) == ("gemini", True)
    assert client.provenance(Role.NOTES_UPDATE) == "notes.update:aicli:gemini-4-hydrogen-low"
    assert llm.read_choice(tmp_path) == llm.Choice("gemini", "2026-12-01")
    # Gemini through agy is slower: three times the timeout, for every role (measured 2026-12-02)
    assert client.timeout_s(Role.NOTES_UPDATE) == 15
    assert client.timeout_s(Role.ANSWER_COMPOSE) == 15

    await choice.choose("claude", accept_gemini_warning=False)
    assert client.timeout_s(Role.ANSWER_COMPOSE) == 5
    again = await choice.choose("gemini", accept_gemini_warning=False)  # accepted before
    assert again.chosen == "gemini"


async def test_a_cli_that_is_not_ready_is_refused_and_nothing_changes(tmp_path: Path) -> None:
    run = checks(Check("codex: codex CLI", "fail", "not found on PATH: install it and sign in"))
    choice, client = chooser(tmp_path, run)

    with pytest.raises(CliNotReady, match="not found on PATH"):
        await choice.choose("codex", accept_gemini_warning=False)

    assert client.provenance(Role.ANSWER_COMPOSE) == "answer.compose:aicli:claude-sonnet-5-5"
    assert not (tmp_path / llm.CHOICE_FILE).exists()


async def test_an_api_key_login_is_not_ready(tmp_path: Path) -> None:
    warn = Check(
        "codex: codex login", "warn", "this login bills per token; the driver will refuse it"
    )
    choice, _ = chooser(tmp_path, checks(warn))

    with pytest.raises(CliNotReady, match="bills per token"):
        await choice.choose("codex", accept_gemini_warning=False)


async def test_the_checks_never_see_the_entrance_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []

    def run(*args: Any, **kwargs: Any) -> list[Check]:
        seen.append(dict(kwargs["environ"]))
        return list(READY)

    choice, _ = chooser(tmp_path, run)
    await choice.view()

    assert seen and all(not k.startswith("BANYAN_AICLI_") for k in seen[0])


async def test_a_config_lite_aicli_cannot_load_makes_every_cli_not_ready(tmp_path: Path) -> None:
    broken = checks(Check("config", "fail", "upstreams.codex.driver must be 'claude'"))
    choice, _ = chooser(tmp_path, broken)

    view = await choice.view()

    assert [o.ready for o in view.options] == [False, False, False]
    assert all("upstreams.codex.driver" in o.problems[0] for o in view.options)
    with pytest.raises(CliNotReady):
        await choice.choose("codex", accept_gemini_warning=False)
