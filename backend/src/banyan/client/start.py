"""`banyan start` (design §14): the client edition from a double-click to an open browser.

First start: the data folder, its settings and roles (`home.prepare`), lite-aicli's configuration
derived from the roles, the risk notice, the checks of Claude Code. Then the database, one server
on loopback (API, worker and lite-aicli's entrance at /_aicli) and the browser, signed in through
the URL's fragment. One instance per data folder, held by an operating-system lock that the system
releases when the process ends however it ends; a second start only opens the browser.
"""

import asyncio
import json
import os
import secrets
import signal
import socket
import sys
import time
import webbrowser
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import uvicorn
from pydantic import ValidationError
from starlette.types import ASGIApp

from banyan.bootstrap import ensure_schema
from banyan.client import llm
from banyan.client.aicli import MAX_CONCURRENCY, local_app, write_config
from banyan.client.choice import LocalLlmChoice, read_checks
from banyan.client.home import prepare
from banyan.config import LOCAL_AICLI, Settings
from banyan.llm import RoleClient
from banyan.main import create_app

LOCK_FILE = "banyan.lock"  # the running instance's port, for a second start
INSTANCE_FILE = "banyan.instance"  # held locked by the running instance
if TYPE_CHECKING:  # lite_aicli is imported when used: it is POSIX-only (fcntl at import)
    from lite_aicli.upstreams.layer import Upstreams

FIRST_PORT, PORT_TRIES = 8800, 10


def accept_notice(state_dir: Path, ask: Callable[[str], str]) -> bool:
    """lite-aicli's risk notice, shown once, recorded where `liteaicli accept-risk` records it."""
    from lite_aicli.upstreams import notice

    if notice.accepted_on(state_dir) is not None:
        return True
    try:
        answer = ask(f"{notice.NOTICE}\n\nAccept and continue? [y/N] ")
    except EOFError:  # no console to answer on: not accepted
        return False
    if answer.strip().lower() not in ("y", "yes"):
        return False
    notice.accept(state_dir, date.today())
    return True


class InstanceLock:
    """An exclusive lock on the data folder, held for the life of the process. The operating
    system drops it when the process ends, killed or not, so there is no stale lock to guess at."""

    def __init__(self, home: Path) -> None:
        self.path = home / INSTANCE_FILE
        self._file: object = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._file = handle
        return True

    def release(self) -> None:
        if self._file is not None:
            self._file.close()  # type: ignore[attr-defined]  # closing drops the lock
            self._file = None


def running_port(home: Path, wait_s: float = 30.0) -> int | None:
    """The port of the instance holding the lock, once it has written it (it may be starting)."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            return int(json.loads((home / LOCK_FILE).read_text(encoding="utf-8"))["port"])
        except (OSError, ValueError, KeyError, TypeError):
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)


def pick_port(
    first: int = FIRST_PORT, tries: int = PORT_TRIES, *, exact: bool = False
) -> int | None:
    """`first` or one of the next ports free on loopback; 0 asks the system for any. `exact`: only
    `first` (the learner asked for it), None when it is taken."""
    for port in [first] if first == 0 or exact else range(first, first + tries):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return int(s.getsockname()[1])
    return None if exact else pick_port(0)


def default_frontend_dist() -> Path | None:
    """The built frontend: inside the package (the downloaded build, C4) or this checkout's."""
    for candidate in (
        Path(__file__).resolve().parent.parent / "web",
        Path(__file__).resolve().parents[4] / "frontend" / "dist",
    ):
        if (candidate / "index.html").exists():
            return candidate
    return None


def client_settings(settings: Settings) -> Settings:
    """The worker runs at most one job fewer than lite-aicli has slots per CLI, so a learner's own
    request always finds one free (lite-aicli answers `busy` past its slots instead of queueing).
    Generate-all then explains one node at a time, a chat import segments one conversation at a
    time; a lower value from banyan.env is kept."""
    slots = min(settings.worker_slots, MAX_CONCURRENCY - 1)
    return settings.model_copy(
        update={
            "worker_slots": slots,
            "bulk_concurrency": min(settings.bulk_concurrency, slots),
            "chat_import_concurrency": min(settings.chat_import_concurrency, slots),
        }
    )


def _base(port: int) -> str:
    return f"http://127.0.0.1:{port}/"


def _aicli_entrance(
    home: Path, settings: Settings, port: int, token: str
) -> "tuple[ASGIApp, Upstreams, RoleClient, LocalLlmChoice] | int":
    """lite-aicli for this start: its config from models.yaml, the notice, the chosen CLI's checks,
    then the entrance, the roles on the chosen CLI and the settings page's chooser. An int is the
    exit code of a start that cannot go on."""
    config, state = home / "aicli" / "config.toml", home / "aicli" / "state"
    try:
        models = llm.load_models(home)
    except llm.ModelsError as exc:
        print(f"Not started: {exc}")
        return 1
    choice = llm.read_choice(home)
    write_config(config, models)
    if not accept_notice(state, input):
        print("Not started: the notice was not accepted.")
        return 1
    checks = read_checks(config, state)
    ready = checks.per_cli[choice.cli]
    for line in (*checks.general, *ready.warns):
        print(f"note: {line}")
    fails = ready.fails
    if fails:  # the start goes on: another AI can be chosen on the settings page
        label = llm.LABELS[choice.cli]
        print("\n".join(f"note: {label} cannot answer yet: {line}" for line in fails))
        print("note: fix that and start again, or choose another AI on Banyan's Settings page.")
    entrance, upstreams = local_app(config, state, port=port, token=token)
    roles = llm.roles_for(models, choice.cli)
    client = RoleClient.from_config(
        roles, timeout_s=settings.role_timeout_s, timeout_scale=llm.TIMEOUT_SCALE[choice.cli]
    )
    chooser = LocalLlmChoice(home, models, config, state, client, timeout_s=settings.role_timeout_s)
    return entrance, upstreams, client, chooser


def start(home: Path, *, port: int | None, open_browser: bool) -> int:
    """Returns the process exit code."""
    lock = InstanceLock(home)
    if not lock.acquire():
        already = running_port(home)
        print(f"Banyan is already running at {_base(already)}" if already else
              "Banyan is starting in another window.")  # fmt: skip
        if already and open_browser:
            webbrowser.open(_base(already))
        return 0
    try:
        return _start(home, port, open_browser)
    finally:
        for name in llm.AICLI_ENV:  # this start's entrance only; nothing outlives it
            os.environ.pop(name, None)
        lock.release()


def _start(home: Path, wanted: int | None, open_browser: bool) -> int:
    env = prepare(home)
    port = pick_port(FIRST_PORT, exact=False) if wanted is None else pick_port(wanted, exact=True)
    if port is None:
        print(f"Not started: port {wanted} is in use.")
        return 1
    token = secrets.token_urlsafe(32)
    # Read by the roles file's aicli provider (base_url_env, api_key_env); this process only.
    os.environ[llm.AICLI_BASE_URL_ENV] = f"{_base(port).rstrip('/')}{LOCAL_AICLI}/v1"
    os.environ[llm.AICLI_TOKEN_ENV] = token
    try:
        settings = Settings(_env_file=env)
    except ValidationError as exc:
        print(f"Not started: {env} is not valid: {_first_error(exc)}")
        return 1
    if settings.frontend_dist is None:
        settings = settings.model_copy(update={"frontend_dist": default_frontend_dist()})
    settings = client_settings(settings)
    entrance: ASGIApp | None = None
    upstreams: Upstreams | None = None
    client: RoleClient | None = None
    chooser: LocalLlmChoice | None = None
    if not settings.fakes:
        prepared = _aicli_entrance(home, settings, port, token)
        if isinstance(prepared, int):
            return prepared
        entrance, upstreams, client, chooser = prepared
    ensure_schema(settings.database_url, settings.db_schema)
    app = create_app(settings, llm=client, aicli_local=entrance, llm_choice=chooser)
    url = f"{_base(port)}#token={settings.api_token.get_secret_value()}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    _interrupt_on_terminate()
    return asyncio.run(_serve(server, home, port, url, open_browser, upstreams))


def _interrupt_on_terminate() -> None:
    """After a graceful shutdown uvicorn re-raises the signal with the handler it found. For SIGTERM
    and Windows' SIGBREAK (a closed console) that is the default, which ends the process before
    `finally` releases the lock file and closes lite-aicli; make them interrupt like Ctrl-C."""
    for name in ("SIGTERM", "SIGBREAK"):
        if (number := getattr(signal, name, None)) is not None:
            signal.signal(number, signal.default_int_handler)


def _first_error(exc: ValidationError) -> str:
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    return f"{where}: {first['msg']}" if where else str(first["msg"])


async def _serve(
    server: uvicorn.Server,
    home: Path,
    port: int,
    url: str,
    open_browser: bool,
    upstreams: "Upstreams | None",
) -> int:
    lock = home / LOCK_FILE
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if serving.done():
                return 1  # it could not start (the error is printed by uvicorn)
            await asyncio.sleep(0.05)
        lock.write_text(json.dumps({"port": port}), encoding="utf-8")
        # The address without the token: the terminal may be logged or scrolled back.
        print(f"Banyan is running at {_base(port)}\nPress Ctrl-C to stop.", flush=True)
        if open_browser:
            webbrowser.open(url)
        await serving
        return 0
    finally:
        lock.unlink(missing_ok=True)
        if upstreams is not None:
            await upstreams.aclose()
        sys.stdout.flush()
