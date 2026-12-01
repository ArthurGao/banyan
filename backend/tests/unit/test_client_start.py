"""`banyan start`'s steps that need no server (design §14): what to tell a learner whose Claude Code
is not ready, the risk notice, one instance, the port."""

import json
import os
import socket
from pathlib import Path

import pytest
from lite_aicli.doctor import Check

from banyan.client import start


def _run_checks(*checks: Check):  # type: ignore[no-untyped-def]
    return lambda *args, **kwargs: list(checks)


def test_a_missing_login_says_what_to_do(tmp_path: Path) -> None:
    fails, warns = start.problems(
        tmp_path / "config.toml", tmp_path, environ={},
        run=_run_checks(
            Check("claude: claude CLI", "ok", "/bin/claude"),
            Check("claude: claude login", "fail", "not logged in: run `claude auth login`"),
            Check("daily caps", "warn", "no daily cap set"),
            Check("risk notice", "fail", "not accepted"),  # asked about before the checks
        ),
    )  # fmt: skip
    assert len(fails) == 1 and "/login" in fails[0] and "Claude Code" in fails[0]
    assert warns == ["daily caps: no daily cap set"]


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


def test_a_broken_roles_file_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BANYAN_FAKES", raising=False)
    from banyan.client.home import prepare

    prepare(tmp_path)
    (tmp_path / "roles.yaml").write_text("providers: [\n", encoding="utf-8")
    assert start.start(tmp_path, port=0, open_browser=False) == 1
    assert str(tmp_path / "roles.yaml") in capsys.readouterr().out


def test_a_start_that_stops_early_leaves_no_token_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BANYAN_FAKES", raising=False)
    monkeypatch.setattr(start, "accept_notice", lambda state, ask: False)
    assert start.start(tmp_path, port=0, open_browser=False) == 1
    assert "BANYAN_AICLI_TOKEN" not in os.environ
    assert "BANYAN_AICLI_BASE_URL" not in os.environ


def test_windows_says_claude_is_not_supported_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # lite-aicli cannot run Claude Code on Windows yet (its driver and its notice file are POSIX):
    # a clear message, not a traceback after the learner accepts the notice.
    monkeypatch.delenv("BANYAN_FAKES", raising=False)
    monkeypatch.setattr(start, "_windows", lambda: True)
    assert start.start(tmp_path, port=0, open_browser=False) == 1
    assert "Windows" in capsys.readouterr().out
