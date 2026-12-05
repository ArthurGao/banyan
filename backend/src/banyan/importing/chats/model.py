"""One shape for an imported conversation, whatever the export it came from (design §15).
Plain data: no database, no model calls."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

Provider = Literal["claude", "chatgpt"]
Role = Literal["user", "assistant"]
ExportErrorCode = Literal["unsupported_export", "too_large", "mixed_export"]

UNTITLED = "Untitled"


@dataclass(frozen=True)
class Turn:
    role: Role
    content_md: str
    created_at: datetime | None
    model: str | None = None


@dataclass(frozen=True)
class ImportedConversation:
    provider: Provider
    external_id: str
    title: str
    created_at: datetime | None
    updated_at: datetime | None
    turns: tuple[Turn, ...]


@dataclass(frozen=True)
class Unparseable:
    external_id: str | None
    title: str
    reason: str


@dataclass(frozen=True)
class ParsedExport:
    provider: Provider
    conversations: tuple[ImportedConversation, ...]
    unparseable: tuple[Unparseable, ...]


class ExportError(Exception):
    """The upload as a whole is not a usable export; `code` goes to the client (HTTP 422 / 413)."""

    def __init__(self, code: ExportErrorCode, detail: str) -> None:
        super().__init__(detail)
        self.code: ExportErrorCode = code
        self.detail = detail


class BadConversation(ValueError):
    """One conversation cannot be read; it is listed as unparseable, the rest still import."""


def turns_hash(turns: Sequence[Turn]) -> str:
    """Hex SHA-256 over roles and contents only: a re-export that changes only times or model
    names hashes the same."""
    canonical = json.dumps(
        [[t.role, t.content_md] for t in turns], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def epoch(value: object) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def iso(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def title_of(value: object) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else UNTITLED


def merge_turns(turns: list[Turn]) -> tuple[Turn, ...]:
    """Consecutive turns of one role become one (an answer split around tool calls)."""
    merged: list[Turn] = []
    for turn in turns:
        if merged and merged[-1].role == turn.role:
            prev = merged[-1]
            merged[-1] = Turn(
                prev.role,
                f"{prev.content_md}\n\n{turn.content_md}",
                prev.created_at,
                prev.model or turn.model,
            )
        else:
            merged.append(turn)
    return tuple(merged)
