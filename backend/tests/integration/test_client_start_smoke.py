"""`banyan start` as a learner runs it (design §14), in a child process with a fresh data folder:
first start, the address with the token, a second start that only points at the first, Ctrl-C.
Models are faked (BANYAN_FAKES): no Claude Code, no lite-aicli entrance."""

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

BANYAN = str(Path(sys.executable).with_name("banyan"))
ADDRESS = re.compile(r"running at (http://127\.0\.0\.1:(\d+)/)")


def _env(home: Path) -> dict[str, str]:
    keep = {k: v for k, v in os.environ.items() if not k.startswith("BANYAN_")}
    return {**keep, "BANYAN_HOME": str(home), "BANYAN_FAKES": "true"}


def test_first_start_second_start_and_stop(tmp_path: Path) -> None:
    home = tmp_path / "home"
    first = subprocess.Popen(
        [BANYAN, "start", "--no-browser", "--port", "0"], cwd=tmp_path, env=_env(home),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    try:
        found = None
        deadline = time.monotonic() + 60
        assert first.stdout is not None
        while found is None and time.monotonic() < deadline:
            line = first.stdout.readline()
            assert line, "banyan start ended before it was ready"
            found = ADDRESS.search(line)
        assert found is not None
        base, port = found.group(1), found.group(2)
        assert "token" not in found.string  # the terminal may be logged: no token printed
        token = dotenv_values(home / "banyan.env")["BANYAN_API_TOKEN"]
        assert httpx.get(f"{base}health").status_code == 200
        meta = httpx.get(f"{base}v1/meta", headers={"Authorization": f"Bearer {token}"})
        assert meta.json()["edition"] == "client"
        assert (home / "banyan.lock").exists() and (home / "banyan.db").exists()

        again = subprocess.run(
            [BANYAN, "start", "--no-browser"], cwd=tmp_path, env=_env(home),
            capture_output=True, text=True, timeout=60,
        )  # fmt: skip
        assert again.returncode == 0
        assert f"already running at http://127.0.0.1:{port}/" in again.stdout
    finally:
        first.send_signal(signal.SIGINT)
        first.wait(timeout=30)
    assert not (home / "banyan.lock").exists()


def test_a_terminate_signal_still_cleans_up(tmp_path: Path) -> None:
    # uvicorn re-raises the signal with the original handler after its graceful shutdown; for
    # SIGTERM (and Windows' SIGBREAK, a closed console) that is the default: the process would end
    # before `finally` removed the lock file and closed lite-aicli.
    home = tmp_path / "home"
    server = subprocess.Popen(
        [BANYAN, "start", "--no-browser", "--port", "0"], cwd=tmp_path, env=_env(home),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    assert server.stdout is not None
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not ADDRESS.search(server.stdout.readline()):
        pass
    server.send_signal(signal.SIGTERM)
    server.wait(timeout=30)
    assert not (home / "banyan.lock").exists()
