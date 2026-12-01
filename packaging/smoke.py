"""Smoke-test a client edition zip the way a learner uses it (design §14, C4).

    python packaging/smoke.py packaging/dist/banyan-<version>-<os>-<arch>.zip

Unzips into a folder whose path has spaces, checks the package (`selfcheck`, `version`), starts it
with fake models (no Claude needed), checks the API and the page, checks that a second start only
points at the first, stops it and checks that its lock is gone. Exit code 0 only if all passed.
"""

import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from dotenv import dotenv_values  # run under `uv run` (backend's environment)

WINDOWS = sys.platform == "win32"
ADDRESS = re.compile(r"running at (http://127\.0\.0\.1:\d+/)")


def fail(step: str, detail: str = "") -> None:
    print(f"FAIL {step}{': ' + detail if detail else ''}", flush=True)
    sys.exit(1)


def ok(step: str) -> None:
    print(f"ok   {step}", flush=True)


def get(url: str, token: str | None = None) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""


def main(archive: Path) -> None:
    work = Path(tempfile.mkdtemp(prefix="banyan smoke "))
    folder = work / "My Apps"
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(folder)
        if not WINDOWS:  # extractall drops the modes the zip recorded (the executable bit)
            for info in zf.infolist():
                if mode := info.external_attr >> 16:
                    (folder / info.filename).chmod(mode & 0o7777)
    exe = folder / "banyan" / ("banyan.exe" if WINDOWS else "banyan")
    ok(f"unzipped to {folder}")

    home = work / "home with space"
    env = {k: v for k, v in os.environ.items() if not k.startswith("BANYAN_")}
    env |= {"BANYAN_HOME": str(home), "BANYAN_FAKES": "true"}

    check = subprocess.run([exe, "selfcheck"], capture_output=True, text=True, env=env, timeout=120)
    print(check.stdout.strip())
    if check.returncode != 0:
        fail("selfcheck", check.stderr.strip()[-500:])
    ok("selfcheck")
    expected = archive.name.split("-")[1]  # banyan-<version>-<os>-<arch>.zip
    version = subprocess.run([exe, "version"], capture_output=True, text=True, env=env, timeout=60)
    if version.returncode != 0 or version.stdout.strip() != expected:
        got = version.stdout.strip()
        fail("version", f"expected {expected}, got {got!r} {version.stderr[-300:]}")
    ok(f"version {version.stdout.strip()}")

    flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0  # type: ignore[attr-defined]
    server = subprocess.Popen(
        [exe, "start", "--no-browser", "--port", "0"], env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, creationflags=flags,
    )  # fmt: skip
    try:
        # A reader thread, so a package that hangs silently cannot hang the smoke test: readline()
        # would block past any deadline.
        lines: queue.Queue[str | None] = queue.Queue()
        assert server.stdout is not None
        stdout = server.stdout

        def read() -> None:
            for line in stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        base = None
        deadline = time.monotonic() + 120
        while base is None:
            try:
                line = lines.get(timeout=max(deadline - time.monotonic(), 0.01))
            except queue.Empty:
                fail("start", "not ready in 120 s")
            if line is None:
                fail("start", "ended before it was ready")
            print("     |", line.rstrip())
            if found := ADDRESS.search(line):
                base = found.group(1)
        if base is None:
            fail("start", "not ready in 120 s")
        ok(f"started at {base}")

        token = dotenv_values(home / "banyan.env")["BANYAN_API_TOKEN"]
        status, _ = get(f"{base}health")
        if status != 200:
            fail("/health", str(status))
        ok("/health")
        status, body = get(f"{base}v1/meta", token)
        if status != 200 or json.loads(body).get("edition") != "client":
            fail("/v1/meta", f"{status} {body[:200]}")
        ok("/v1/meta edition=client")
        status, body = get(base)
        if status != 200 or 'id="root"' not in body:
            fail("the page", f"{status} {body[:200]}")
        ok("the page")

        again = subprocess.run(
            [exe, "start", "--no-browser"], capture_output=True, text=True, env=env, timeout=120
        )
        if "already running" not in again.stdout:
            fail("second start", again.stdout[-300:] + again.stderr[-300:])
        ok("second start points at the first")
    finally:
        if server.poll() is None:
            server.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)  # type: ignore[attr-defined]
            try:
                server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()
                fail("stop", "did not stop within 30 s")
    if (home / "banyan.lock").exists():
        fail("stop", "banyan.lock left behind")
    ok("stopped, lock released")
    print("SMOKE PASSED", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
