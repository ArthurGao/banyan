"""lite-aicli for the client edition (design §14): its configuration is derived from Banyan's roles
file (the models lite-aicli may serve are the ones the roles name), and its local entrance is served
inside Banyan at /_aicli."""

import json
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.applications import Starlette

from banyan.client.home import write_private
from banyan.llm.config import RolesConfig

PROVIDER = "aicli"
# Defaults that are policy, not models: two calls at a time per CLI, a daily request cap.
MAX_CONCURRENCY = 2
DAILY_REQUESTS = 300


def cli_models(roles: RolesConfig, provider: str = PROVIDER) -> tuple[str, ...]:
    return tuple(dict.fromkeys(m.name for m in roles.models if m.provider == provider))


def write_config(path: Path, models: tuple[str, ...]) -> None:
    """lite-aicli's config.toml, rewritten on every start (it is derived from the roles file)."""
    listed = ", ".join(json.dumps(m) for m in models)  # a JSON string is a TOML basic string
    text = (
        "# Written by `banyan start` from roles.yaml; edit the roles file, not this one.\n"
        "[upstreams.claude]\n"
        'kind = "cli"\n'
        'driver = "claude"\n'
        f"models = [{listed}]\n"
        f"max_concurrency = {MAX_CONCURRENCY}\n"
        "timeout_s = 300\n\n"
        "[limits]\n"
        f"daily_requests = {DAILY_REQUESTS}\n"
    )
    write_private(path, text)


if TYPE_CHECKING:  # lite_aicli is imported when used: it is POSIX-only (fcntl at import)
    from lite_aicli.upstreams.layer import Upstreams


def local_app(
    config: Path, state_dir: Path, *, port: int, token: str
) -> tuple[Starlette, "Upstreams"]:
    """lite-aicli's OpenAI-compatible entrance over the configured upstreams, for the port Banyan
    serves on (its Host check names it). The caller mounts the app and closes the upstreams."""
    from lite_aicli.local.server import create_app as entrance_app
    from lite_aicli.upstreams.config import load
    from lite_aicli.upstreams.layer import Upstreams

    upstreams = Upstreams(load(config), state_dir=state_dir)
    return entrance_app(upstreams, port=port, local_token=token), upstreams
