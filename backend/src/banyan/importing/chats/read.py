"""Read an uploaded export (a zip, or a bare `conversations.json`) into a `ParsedExport`.

Only zip members named `conversations.json` or `conversations-NNN.json` are opened: a ChatGPT zip
can hold hundreds of MB of images. Bytes are counted as they are decompressed, so a zip bomb or a
lying header stops at `max_bytes`. Nothing is written to disk. Sync and CPU-bound: run it in a
thread."""

import json
import re
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from typing import IO, Any

from banyan.importing.chats.chatgpt import parse_chatgpt
from banyan.importing.chats.claude import parse_claude
from banyan.importing.chats.model import (
    BadConversation,
    ExportError,
    ImportedConversation,
    ParsedExport,
    Provider,
    Unparseable,
    title_of,
)

_MEMBER = re.compile(r"^conversations.*\.json$")  # conversations.json, conversations-000.json, …
_CHUNK = 1 << 20
_PARSERS: dict[Provider, Callable[[dict[str, Any]], ImportedConversation]] = {
    "claude": parse_claude,
    "chatgpt": parse_chatgpt,
}


def _read(stream: IO[bytes], budget: int) -> bytes:
    data = bytearray()
    while chunk := stream.read(_CHUNK):
        data += chunk
        if len(data) > budget:
            raise ExportError(
                "too_large", "the conversations in this export are larger than the import limit"
            )
    return bytes(data)


def _documents(path: Path, max_bytes: int) -> Iterator[bytes]:
    if not zipfile.is_zipfile(path):
        with path.open("rb") as f:
            yield _read(f, max_bytes)
        return
    left = max_bytes
    with zipfile.ZipFile(path) as z:
        members = sorted(
            (
                i
                for i in z.infolist()
                if not i.is_dir() and _MEMBER.match(PurePosixPath(i.filename).name)
            ),
            key=lambda i: i.filename,
        )
        if not members:
            raise ExportError("unsupported_export", "the zip holds no conversations.json")
        for info in members:
            with z.open(info) as f:
                data = _read(f, left)
            left -= len(data)
            yield data


def _provider(obj: object) -> Provider | None:
    if not isinstance(obj, dict):
        return None
    if "chat_messages" in obj:
        return "claude"
    if "mapping" in obj:
        return "chatgpt"
    return None


def _label(obj: object) -> tuple[str | None, str]:
    """An unreadable item's id and title, for the list of what could not be read."""
    if not isinstance(obj, dict):
        return None, title_of(None)
    external = obj.get("uuid") or obj.get("id") or obj.get("conversation_id")
    return (external if isinstance(external, str) else None), title_of(
        obj.get("title") or obj.get("name")
    )


def _items(data: bytes) -> list[Any]:
    try:
        loaded = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ExportError(
            "unsupported_export", f"the file cannot be read as an export: {type(e).__name__}"
        ) from e
    if not isinstance(loaded, list):
        raise ExportError("unsupported_export", "conversations.json is not a list of conversations")
    return loaded


def read_export(path: Path, *, max_bytes: int) -> ParsedExport:
    """Each file is parsed into conversations as soon as it is read, and its raw JSON dropped: a
    split export never holds all of its files' object trees at once."""
    provider: Provider | None = None
    conversations: dict[str, ImportedConversation] = {}
    unparseable: list[Unparseable] = []
    try:
        for data in _documents(path, max_bytes):
            for obj in _items(data):
                kind = _provider(obj)
                if kind is None:
                    unparseable.append(Unparseable(*_label(obj), "not a conversation"))
                    continue
                if provider not in (None, kind):
                    raise ExportError(
                        "mixed_export", "the file mixes Claude and ChatGPT conversations"
                    )
                provider = kind
                try:
                    conv = _PARSERS[kind](obj)
                except BadConversation as e:
                    unparseable.append(Unparseable(*_label(obj), str(e)))
                    continue
                except (TypeError, AttributeError, KeyError, ValueError):
                    # A field of an unexpected shape (the formats are undocumented and change):
                    # this conversation is listed, the rest of the export still imports.
                    unparseable.append(Unparseable(*_label(obj), "malformed conversation"))
                    continue
                # A conversation repeated across split files: the last one wins.
                conversations[conv.external_id] = conv
    except (zipfile.BadZipFile, EOFError) as e:
        raise ExportError(
            "unsupported_export", f"the file cannot be read as an export: {type(e).__name__}"
        ) from e
    if provider is None:
        raise ExportError("unsupported_export", "no Claude or ChatGPT conversations found")
    return ParsedExport(provider, tuple(conversations.values()), tuple(unparseable))
