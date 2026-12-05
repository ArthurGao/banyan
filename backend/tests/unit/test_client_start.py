"""`banyan start`'s steps that need no server (design §14): what to tell a learner whose Claude Code
is not ready, the risk notice, one instance, the port."""

import json
import os
import socket
from pathlib import Path
from typing import Any

import pytest
from lite_aicli.doctor import Check

from banyan.client import start
from banyan.client.choice import Checks, Readiness, read_checks
from banyan.services.llm_choice import CLIS, Cli


def _run_checks(*checks: Check):  # type: ignore[no-untyped-def]
    return lambda *args, **kwargs: list(checks)


def test_each_cli_gets_its_checks_and_lite_aicli_setup_is_a_note(tmp_path: Path) -> None:
    checks = read_checks(
        tmp_path / "config.toml", tmp_path,
        run=_run_checks(
            Check("claude: claude CLI", "ok", "/bin/claude"),
            Check("claude: claude login", "fail", "not logged in: run `claude auth login`"),
            Check("codex: codex CLI", "fail", "not found on PATH: install it and sign in"),
            Check("gemini: Antigravity terms", "warn", "Antigravity's terms forbid this use"),
            Check("daily caps", "warn", "no daily cap set"),
            Check("risk notice", "fail", "not accepted"),  # asked about before the checks
        ),
    )  # fmt: skip
    assert checks.per_cli["claude"].fails == ["not logged in: run `claude auth login`"]
    assert checks.per_cli["codex"].fails == ["not found on PATH: install it and sign in"]
    assert (checks.per_cli["gemini"].fails, checks.per_cli["gemini"].warns) == (
        [], ["Antigravity's terms forbid this use"])  # fmt: skip
    assert checks.general == ["daily caps: no daily cap set"]


def test_a_login_that_bills_per_token_keeps_the_cli_from_answering(tmp_path: Path) -> None:
    bills = "this login bills per token; the driver will refuse it"
    checks = read_checks(
        tmp_path / "c", tmp_path, run=_run_checks(Check("codex: codex login", "warn", bills))
    )
    assert (checks.per_cli["codex"].fails, checks.per_cli["codex"].warns) == ([bills], [])


def test_the_notice_is_recorded_only_when_accepted(tmp_path: Path) -> None:
    shown: list[str] = []

    def decline(text: str) -> str:
        shown.append(text)
        return "n"

    assert start.accept_notice(tmp_path, decline) is False
    assert start.accept_notice(tmp_path, lambda text: "n") is False
    assert start.accept_notice(tmp_path, lambda text: "Y") is True
    assert start.accept_notice(tmp_path, lambda text: "n") is True  # accepted already: not asked
    assert "your subscription" in shown[0].lower()


def test_a_second_start_finds_the_port_of_the_first(tmp_path: Path) -> None:
    assert start.running_port(tmp_path, wait_s=0) is None  # starting, or gone
    (tmp_path / start.LOCK_FILE).write_text(json.dumps({"port": 8801}), encoding="utf-8")
    assert start.running_port(tmp_path, wait_s=0) == 8801


def test_a_taken_port_moves_to_the_next() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert start.pick_port(port, tries=3) != port
    assert (start.pick_port(0) or 0) > 0  # 0: any free port


def test_one_instance_per_folder(tmp_path: Path) -> None:
    first = start.InstanceLock(tmp_path)
    assert first.acquire() is True
    assert start.InstanceLock(tmp_path).acquire() is False
    first.release()
    again = start.InstanceLock(tmp_path)
    assert again.acquire() is True
    again.release()


def test_a_closed_console_declines_the_notice(tmp_path: Path) -> None:
    def no_console(text: str) -> str:
        raise EOFError

    assert start.accept_notice(tmp_path, no_console) is False


def test_an_explicit_port_that_is_taken_is_an_error() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert start.pick_port(port, tries=3, exact=True) is None


def test_a_broken_settings_file_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / "banyan.env"
    env.write_text("BANYAN_EDITION=nonsense\n", encoding="utf-8")
    assert start.start(tmp_path, port=0, open_browser=False) == 1
    assert str(env) in capsys.readouterr().out


def test_a_broken_models_file_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BANYAN_FAKES", raising=False)
    (tmp_path / "models.yaml").write_text("claude: [\n", encoding="utf-8")
    assert start.start(tmp_path, port=0, open_browser=False) == 1
    assert str(tmp_path / "models.yaml") in capsys.readouterr().out


def _entrance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checks: Checks) -> Any:
    from banyan.config import Settings

    monkeypatch.setattr(start, "accept_notice", lambda state, ask: True)
    monkeypatch.setattr(start, "local_app", lambda *a, **k: ("entrance", "upstreams"))
    monkeypatch.setattr(start, "read_checks", lambda *a, **k: checks)
    monkeypatch.setenv("BANYAN_AICLI_BASE_URL", "http://127.0.0.1:1/_aicli/v1")
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", "t")
    settings = Settings(
        _env_file=None, api_token="x" * 32, database_url="sqlite+aiosqlite:///unused"
    )  # not the developer's backend/.env: CI has none
    return start._aicli_entrance(tmp_path, settings, 1, "t")


@pytest.mark.parametrize(
    ("cli", "label", "strong", "timeout_s"),
    [("claude", "Claude", "claude-sonnet-5-5", 60),
     ("codex", "ChatGPT (Codex)", "gpt-5.6-terra", 60),
     ("gemini", "Gemini", "gemini-4-hydrogen-high", 180)],
)  # fmt: skip
def test_a_chosen_cli_that_is_signed_out_still_starts_with_a_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
    cli: Cli, label: str, strong: str, timeout_s: float,
) -> None:  # fmt: skip
    # The learner can choose another AI on the settings page, so the start goes on.
    from banyan.client import llm
    from banyan.llm.roles import Role

    lacking = Checks({c: Readiness() for c in CLIS}, ["daily caps: no daily cap set"])
    lacking.per_cli[cli].fails.append("not signed in")
    llm.write_choice(tmp_path, llm.Choice(cli, "2026-12-01" if cli == "gemini" else None))

    prepared = _entrance(tmp_path, monkeypatch, lacking)

    assert not isinstance(prepared, int)
    out = capsys.readouterr().out
    assert f"{label} cannot answer yet: not signed in" in out
    assert "Settings page" in out
    assert "note: daily caps: no daily cap set" in out
    _, _, client, _ = prepared
    assert client.provenance(Role.ANSWER_COMPOSE) == f"answer.compose:aicli:{strong}"
    assert client.timeout_s(Role.JUDGE_SUFFICIENCY) == timeout_s


def test_gemini_chosen_by_hand_without_the_warning_starts_on_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from banyan.client import llm
    from banyan.llm.roles import Role

    (tmp_path / llm.CHOICE_FILE).write_text('{"cli": "gemini"}', encoding="utf-8")

    prepared = _entrance(tmp_path, monkeypatch, Checks({c: Readiness() for c in CLIS}, []))

    _, _, client, _ = prepared
    assert client.provenance(Role.ANSWER_COMPOSE) == "answer.compose:aicli:claude-sonnet-5-5"


def test_a_start_that_stops_early_leaves_no_token_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BANYAN_FAKES", raising=False)
    monkeypatch.setattr(start, "accept_notice", lambda state, ask: False)
    assert start.start(tmp_path, port=0, open_browser=False) == 1
    assert "BANYAN_AICLI_TOKEN" not in os.environ
    assert "BANYAN_AICLI_BASE_URL" not in os.environ


def test_background_jobs_leave_a_slot_for_the_learner() -> None:
    # lite-aicli runs at most MAX_CONCURRENCY calls per CLI and answers `busy` past that. Found in
    # the Codex acceptance (2026-12-02): right after an explanation, notes and a KB draft held both
    # slots and the learner's question was refused. The worker runs one job fewer.
    from banyan.client.aicli import MAX_CONCURRENCY
    from banyan.config import Settings

    base = Settings(_env_file=None, api_token="x" * 32, database_url="sqlite+aiosqlite:///u")
    assert (base.worker_slots, base.bulk_concurrency) == (4, 2)  # the server edition's defaults

    client = start.client_settings(base)

    assert client.worker_slots == MAX_CONCURRENCY - 1
    assert client.bulk_concurrency <= client.worker_slots
    assert client.chat_import_concurrency == 1 == MAX_CONCURRENCY - 1  # one conversation at a time
    lower = start.client_settings(base.model_copy(update={"worker_slots": 1}))
    assert lower.worker_slots == 1  # a lower value from banyan.env is kept


def test_banyan_start_runs_the_app_with_the_reserved_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from banyan.client.aicli import MAX_CONCURRENCY

    seen: list[Any] = []

    class Stop(Exception):
        pass

    def capture(settings: Any, **kwargs: Any) -> Any:
        seen.append(settings)
        raise Stop

    monkeypatch.setenv("BANYAN_FAKES", "true")  # no CLI: the start goes straight to the app
    monkeypatch.setattr(start, "create_app", capture)
    with pytest.raises(Stop):
        start.start(tmp_path, port=0, open_browser=False)

    assert seen[0].worker_slots == MAX_CONCURRENCY - 1
