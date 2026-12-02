"""Where the client edition keeps its data, and its first start: `banyan.env` (settings with a fresh
API token) and `models.yaml` (each AI CLI's models, from the template in this package) are written
once and never overwritten, so the learner may edit both; only a models line an earlier version
shipped that no longer works is replaced (RETIRED_LINES)."""

import os
import secrets
from importlib import resources
from pathlib import Path

import platformdirs

ENV_FILE = "banyan.env"
MODELS_FILE = "models.yaml"
# Lines earlier versions shipped that no longer work; each is replaced by the template's line for
# the same CLI. 0.2.x named Gemini CLI's models; Gemini now runs through Antigravity CLI (lite-aicli
# 0.3.1), which knows other names.
RETIRED_LINES = frozenset({"gemini: {strong: gemini-2.5-pro, cheap: gemini-2.5-flash}"})


def data_dir() -> Path:
    """`BANYAN_HOME`, else the platform's user data folder (macOS Application Support, Windows
    %APPDATA%, Linux ~/.local/share)."""
    override = os.environ.get("BANYAN_HOME")
    if override:
        return Path(override)
    return Path(platformdirs.user_data_dir("Banyan", appauthor=False))


def prepare(home: Path) -> Path:
    """The data folder ready for a start; returns the settings file to load. Called while holding
    the folder's instance lock, so two starts never write these at once."""
    home.mkdir(parents=True, exist_ok=True)
    models = home / MODELS_FILE
    if not models.exists():
        write_private(models, models_template())
    _replace_retired_lines(models)
    env = home / ENV_FILE
    if not env.exists():
        values = {
            "BANYAN_EDITION": "client",
            "BANYAN_DATABASE_URL": f"sqlite+aiosqlite:///{home / 'banyan.db'}",
            "BANYAN_API_TOKEN": secrets.token_urlsafe(32),
            "BANYAN_KNOWLEDGE_DIR": str(home / "knowledge"),
        }
        lines = ["# Banyan client edition (design §14). Written on the first start; edit freely."]
        lines += [f"{name}={_dotenv(value)}" for name, value in values.items()]
        write_private(env, "\n".join(lines) + "\n")  # the token is a secret
    return env


def _replace_retired_lines(models: Path) -> None:
    """A line exactly as an earlier version shipped it, and no longer working, is replaced; a line
    the learner edited is theirs and stays."""
    current = {line.split(":", 1)[0]: line for line in models_template().splitlines()}
    lines = models.read_text(encoding="utf-8").splitlines(keepends=True)
    new = [
        line.replace(key, current[key.split(":", 1)[0]]) if (key := line.strip()) in RETIRED_LINES
        else line
        for line in lines
    ]  # fmt: skip
    if new != lines:
        write_private(models, "".join(new))


def models_template() -> str:
    return resources.files("banyan.client").joinpath(MODELS_FILE).read_text(encoding="utf-8")


def _dotenv(value: str) -> str:
    """A value the settings' dotenv parser reads back unchanged: single quotes keep spaces, `#`
    and Windows backslashes literal; a value holding a single quote gets escaped double quotes."""
    if "'" not in value:
        return f"'{value}'"
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_private(path: Path, text: str) -> None:
    """Replaces `path` in one step with a file only its owner may read (mode 600 where the system
    has modes; Windows keeps it private through the per-user folder). A crash leaves the old file
    or none, never half of the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):  # Windows has it only from Python 3.13
        os.fchmod(fd, 0o600)  # a leftover temporary file may carry another mode
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            out.write(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
