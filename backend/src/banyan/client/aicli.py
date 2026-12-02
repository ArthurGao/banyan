"""lite-aicli for the client edition (design §14): its configuration is derived from models.yaml
(one upstream per CLI, serving exactly the models named there), and its local entrance is served
inside Banyan at /_aicli."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.applications import Starlette

from banyan.client.home import write_private

# Defaults that are policy, not models: two calls at a time per CLI, a daily request cap.
MAX_CONCURRENCY = 2
DAILY_REQUESTS = 300


def write_config(path: Path, models: "Mapping[Cli, Pair]") -> None:
    """lite-aicli's config.toml, rewritten on every start: one upstream per CLI with its two
    models (models.yaml), so the choice on the settings page can switch without a restart."""
    parts = ["# Written by `banyan start` from models.yaml; edit that file, not this one.\n"]
    for cli, pair in models.items():
        listed = ", ".join(json.dumps(m) for m in pair.names())
        parts.append(
            f"[upstreams.{cli}]\n"
            'kind = "cli"\n'
            f'driver = "{cli}"\n'  # each upstream is named after its driver
            f"models = [{listed}]\n"
            f"max_concurrency = {MAX_CONCURRENCY}\n"
            "timeout_s = 300\n\n"
        )
    parts.append(f"[limits]\ndaily_requests = {DAILY_REQUESTS}\n")
    write_private(path, "".join(parts))


if TYPE_CHECKING:
    # lite_aicli is imported when used: it is POSIX-only (fcntl at import) before its v0.3.0.
    from lite_aicli.upstreams.layer import Upstreams

    from banyan.client.llm import Pair
    from banyan.services.llm_choice import Cli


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
