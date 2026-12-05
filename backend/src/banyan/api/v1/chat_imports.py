"""Chat import (design §15, §9), stage I1: upload a Claude / ChatGPT export, read the run, narrow
its selection or cancel it. Every route is 404 while `BANYAN_CHAT_IMPORT_ENABLED` is off."""

import asyncio
import os
import tempfile
import uuid
from functools import partial
from pathlib import Path

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from banyan.api.deps import Session
from banyan.api.schemas import (
    ImportAction,
    ImportConversationOut,
    ImportRunOut,
    ImportRunPatch,
)
from banyan.config import Settings
from banyan.errors import NotFound, PayloadTooLarge, UnsupportedExport
from banyan.importing.chats import ExportError, read_export
from banyan.models import ImportRun
from banyan.services import chat_imports


def _enabled(request: Request) -> None:
    if not request.app.state.settings.chat_import_enabled:
        raise NotFound("chat import is not enabled (BANYAN_CHAT_IMPORT_ENABLED)")


router = APIRouter(prefix="/imports/chats", tags=["imports"], dependencies=[Depends(_enabled)])

_UPLOAD = {
    "requestBody": {
        "required": True,
        "description": "The export: the zip from Claude.ai or ChatGPT, or its conversations.json",
        "content": {
            "application/zip": {"schema": {"type": "string", "format": "binary"}},
            "application/json": {"schema": {"type": "string", "format": "binary"}},
        },
    }
}


_WRITE_BATCH = 4 << 20


def _too_large(limit: int) -> PayloadTooLarge:
    return PayloadTooLarge(
        f"the upload is larger than {limit} bytes (BANYAN_CHAT_IMPORT_MAX_UPLOAD_BYTES)"
    )


def _discard(path: Path) -> None:
    path.unlink(missing_ok=True)


async def _receive(request: Request, limit: int) -> Path:
    """Stream the body to a temporary file, refusing it as soon as it passes `limit`: a 2 GB
    export never sits in memory."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _too_large(limit)
    fd, name = tempfile.mkstemp(prefix="banyan-chat-import-")
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            size = 0
            batch = bytearray()  # one thread hop per few MB, not per 64 KB chunk
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise _too_large(limit)
                batch += chunk
                if len(batch) >= _WRITE_BATCH:
                    await asyncio.to_thread(f.write, bytes(batch))
                    batch.clear()
            await asyncio.to_thread(f.write, bytes(batch))
    except BaseException:
        _discard(path)
        raise
    return path


async def _out(s: AsyncSession, run: ImportRun) -> ImportRunOut:
    out = ImportRunOut.model_validate(run)
    out.conversations = [
        ImportConversationOut.model_validate(v, from_attributes=True)
        for v in await chat_imports.run_conversations(s, run)
    ]
    return out


@router.post("", status_code=status.HTTP_201_CREATED, openapi_extra=_UPLOAD)
async def upload_export(request: Request, s: Session) -> ImportRunOut:
    """Parse the export, store its conversations once each and create a run (`parsed`) with every
    conversation that has unprocessed turns selected. 413 past the size limits, 422 when the file
    is not an export, 409 `import_active` while another import is unfinished."""
    settings: Settings = request.app.state.settings
    path = await _receive(request, settings.chat_import_max_upload_bytes)
    try:
        # Decompressing and parsing hundreds of MB is CPU work: off the event loop.
        parsed = await asyncio.to_thread(
            partial(read_export, path, max_bytes=settings.chat_import_max_bytes)
        )
    except ExportError as e:
        if e.code == "too_large":
            raise PayloadTooLarge(f"{e.detail} (BANYAN_CHAT_IMPORT_MAX_BYTES)") from e
        raise UnsupportedExport(e.code, e.detail) from e
    finally:
        _discard(path)
    run = await chat_imports.create_run(s, parsed, token_budget=settings.bulk_max_tokens)
    return await _out(s, run)


@router.get("")
async def list_imports(s: Session) -> list[ImportRunOut]:
    """Newest first, without their conversations."""
    return [ImportRunOut.model_validate(r) for r in await chat_imports.list_runs(s)]


@router.get("/{run_id}")
async def get_import(run_id: uuid.UUID, s: Session) -> ImportRunOut:
    return await _out(s, await chat_imports.get_run(s, run_id))


@router.patch("/{run_id}")
async def patch_import(run_id: uuid.UUID, body: ImportRunPatch, s: Session) -> ImportRunOut:
    """`{conversation_ids}` narrows the selection (only while `parsed`; each id must have
    unprocessed turns, else 422); `{action: cancel}` cancels an unfinished run (409 if finished)."""
    if isinstance(body, ImportAction):
        run = await chat_imports.cancel_run(s, run_id)
    else:
        run = await chat_imports.select_conversations(s, run_id, body.conversation_ids)
    return await _out(s, run)
