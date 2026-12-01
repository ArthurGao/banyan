"""Knowledge files: YAML frontmatter between `---` lines, then a Markdown body. The files are the
only source of truth (the index is derived); people may open and edit them, so they stay readable
(Unicode, not escapes) and are replaced atomically."""

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_FENCE = "---\n"


class BadFile(Exception):
    """A file whose frontmatter cannot be read: skipped and reported, never fatal."""


@dataclass(frozen=True)
class Doc:
    meta: dict[str, Any] = field(default_factory=dict)
    body: str = ""

    @property
    def id(self) -> str | None:
        value = self.meta.get("id")
        return str(value) if value is not None else None


def parse(text: str) -> Doc:
    text = text.replace("\r\n", "\n")
    if not text.startswith(_FENCE):
        return Doc({}, text)
    end = text.find("\n" + _FENCE, len(_FENCE) - 1)
    if end == -1:
        raise BadFile("the frontmatter has no closing ---")
    try:
        meta = yaml.safe_load(text[len(_FENCE) : end + 1])
    except yaml.YAMLError as exc:
        raise BadFile(f"the frontmatter is not valid YAML: {exc}") from exc
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise BadFile("the frontmatter is not a mapping")
    return Doc(meta, text[end + 1 + len(_FENCE) :].removeprefix("\n"))


def render(meta: dict[str, Any], body: str) -> str:
    head = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
    return f"{_FENCE}{head}{_FENCE}\n{body}"


def write_atomic(path: Path, text: str, *, attempts: int = 3, pause_s: float = 0.1) -> None:
    """Write beside the target, then replace it in one step. Windows refuses the replace while an
    editor holds the file open: try a few times, then raise and leave the old file as it was."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    try:
        for attempt in range(attempts):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(pause_s)
    finally:
        temporary.unlink(missing_ok=True)
