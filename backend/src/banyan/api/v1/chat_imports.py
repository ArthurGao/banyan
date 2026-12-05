"""Chat import (design §15, §9): upload a Claude / ChatGPT export, read the run, narrow its
selection, start and steer it, review what it proposes. Every route is 404 while
`BANYAN_CHAT_IMPORT_ENABLED` is off."""

import asyncio
import os
import pathlib
import tempfile
import uuid
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from banyan.api.deps import MaxLevels, Session
from banyan.api.schemas import (
    DRAFT_KEY,
    FailedConversationOut,
    ImportApply,
    ImportControl,
    ImportConversationOut,
    ImportDraftIn,
    ImportDraftNodeIn,
    ImportDraftNodeOut,
    ImportDraftOut,
    ImportPlacement,
    ImportProgressOut,
    ImportReviewOut,
    ImportRunOut,
    ImportRunPatch,
    ImportSegmentOut,
    ImportSegmentTextOut,
    ImportStart,
    ImportTurnOut,
    ReviewNodeOut,
    ReviewTopicOut,
)
from banyan.config import Settings
from banyan.errors import NotFound, PayloadTooLarge, UnsupportedExport
from banyan.importing.chats import ExportError, read_export
from banyan.models import ImportRun, ImportSegment
from banyan.services import chat_import_apply, chat_import_review, chat_import_runs, chat_imports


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


def _discard(path: pathlib.Path) -> None:
    path.unlink(missing_ok=True)


async def _receive(request: Request, limit: int) -> pathlib.Path:
    """Stream the body to a temporary file, refusing it as soon as it passes `limit`: a 2 GB
    export never sits in memory."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _too_large(limit)
    fd, name = tempfile.mkstemp(prefix="banyan-chat-import-")
    path = pathlib.Path(name)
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
    out.tokens_used = await chat_import_runs.tokens_used(s, run.id)
    out.progress = ImportProgressOut.model_validate(
        await chat_import_runs.progress(s, run), from_attributes=True
    )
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
    run = await chat_imports.create_run(
        s, parsed, token_budget=settings.bulk_max_tokens,
        group_batch=settings.chat_import_group_batch,
    )  # fmt: skip
    return await _out(s, run)


@router.get("")
async def list_imports(s: Session) -> list[ImportRunOut]:
    """Newest first, without their conversations."""
    return [ImportRunOut.model_validate(r) for r in await chat_imports.list_runs(s)]


@router.get("/{run_id}")
async def get_import(run_id: uuid.UUID, s: Session) -> ImportRunOut:
    return await _out(s, await chat_imports.get_run(s, run_id))


@router.patch("/{run_id}")
async def patch_import(
    run_id: uuid.UUID, body: ImportRunPatch, request: Request, s: Session
) -> ImportRunOut:
    """`{conversation_ids}` narrows the selection (only while `parsed`; each id must have
    unprocessed turns, else 422). `{action: start, token_budget?}` starts segmenting (409 unless
    `parsed`, 422 `nothing_selected`). `{action: pause|resume|cancel}` and `{add_budget}` steer an
    unfinished run (409 once finished)."""
    settings: Settings = request.app.state.settings
    if isinstance(body, ImportStart):
        run = await chat_import_runs.start_run(s, run_id, token_budget=body.token_budget)
    elif isinstance(body, ImportControl):
        run = await chat_import_runs.change_run(
            s, run_id, action=body.action, add_budget=body.add_budget
        )
    else:
        run = await chat_imports.select_conversations(
            s, run_id, body.conversation_ids, group_batch=settings.chat_import_group_batch
        )
    return await _out(s, run)


# -- review (stage I2): every change is 409 unless the import is in `review` ----------------------


@router.get("/{run_id}/review")
async def get_review(run_id: uuid.UUID, s: Session) -> ImportReviewOut:
    """The proposed forest: every existing topic with its nodes, the proposed topics and nodes,
    each segment with its placement, and the conversations whose segmenting gave up."""
    view = await chat_import_review.review_view(s, run_id)
    return ImportReviewOut(
        topics=[
            ReviewTopicOut(
                id=t.id,
                title=t.title,
                nodes=[ReviewNodeOut.model_validate(n, from_attributes=True) for n in nodes],
            )
            for t, nodes in view.topics
        ],
        drafts=[ImportDraftOut.model_validate(d, from_attributes=True) for d in view.drafts],
        draft_nodes=[
            ImportDraftNodeOut.model_validate({**_columns(n), "depth": depth})
            for n, depth in view.draft_nodes
        ],
        segments=[_segment_out(*row) for row in view.segments],
        failed_conversations=[
            FailedConversationOut(id=c.id, title=c.title) for c in view.failed_conversations
        ],
        retrying=[FailedConversationOut(id=c.id, title=c.title) for c in view.retrying],
        stale=view.stale,
        apply_failed=view.apply_failed,
    )


def _columns(row: object) -> dict[str, object]:
    return {c.key: getattr(row, c.key) for c in row.__table__.columns}  # type: ignore[attr-defined]


def _segment_out(g: ImportSegment, title: str, cards: int) -> ImportSegmentOut:
    return ImportSegmentOut.model_validate(
        {**_columns(g), "conversation_title": title, "card_count": cards,
         "turns": (g.turn_from, g.turn_to)}
    )  # fmt: skip


@router.get("/{run_id}/segments/{segment_id}")
async def get_segment(run_id: uuid.UUID, segment_id: uuid.UUID, s: Session) -> ImportSegmentTextOut:
    """A segment's turns, for the preview."""
    segment, turns = await chat_import_review.segment_text(s, run_id, segment_id)
    return ImportSegmentTextOut(
        id=segment.id, title=segment.title,
        turns=[ImportTurnOut.model_validate(t) for t in turns],
    )  # fmt: skip


@router.patch("/{run_id}/segments/{segment_id}")
async def place_segment(
    run_id: uuid.UUID, segment_id: uuid.UUID, body: ImportPlacement, s: Session
) -> ImportSegmentOut:
    """Move the segment ("Move to…"): onto an existing node, a proposed node, skip or unsorted.
    422 when the node or proposed node does not exist."""
    return _segment_out(
        *await chat_import_review.place_segment(s, run_id, segment_id, body.model_dump(mode="json"))
    )


@router.put("/{run_id}/drafts/{key}")
async def put_draft(
    run_id: uuid.UUID, key: Annotated[str, Path(pattern=DRAFT_KEY)], body: ImportDraftIn,
    s: Session,
) -> ImportDraftOut:  # fmt: skip
    """Create or rename a proposed topic."""
    draft = await chat_import_review.put_draft(
        s, run_id, key, title=body.title, goal=body.goal, language=body.language
    )
    return ImportDraftOut.model_validate(draft, from_attributes=True)


@router.delete("/{run_id}/drafts/{key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_draft(run_id: uuid.UUID, key: str, s: Session) -> None:
    """The proposed topic and its proposed nodes go; their segments go back to unsorted."""
    await chat_import_review.delete_draft(s, run_id, key)


@router.put("/{run_id}/draft-nodes/{key}")
async def put_draft_node(
    run_id: uuid.UUID, key: Annotated[str, Path(pattern=DRAFT_KEY)], body: ImportDraftNodeIn,
    max_levels: MaxLevels, s: Session,
) -> ImportDraftNodeOut:  # fmt: skip
    """Create or update a proposed node. 422 on an unknown topic or parent, a parent in another
    topic, or a depth past the limit (three levels in a proposed topic,
    `BANYAN_OUTLINE_MAX_LEVELS` in an existing one)."""
    node, depth = await chat_import_review.put_draft_node(
        s, run_id, key, max_levels=max_levels, **body.model_dump()
    )
    return ImportDraftNodeOut.model_validate({**_columns(node), "depth": depth})


@router.delete("/{run_id}/draft-nodes/{key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_draft_node(run_id: uuid.UUID, key: str, s: Session) -> None:
    """The proposed node and everything under it go; their segments go back to unsorted."""
    await chat_import_review.delete_draft_node(s, run_id, key)


@router.post(
    "/{run_id}/conversations/{conversation_id}/retry", status_code=status.HTTP_202_ACCEPTED
)
async def retry_conversation(run_id: uuid.UUID, conversation_id: uuid.UUID, s: Session) -> None:
    """Segment a conversation whose segmenting gave up again; its segments land in unsorted.
    422 unless it failed in this import."""
    await chat_import_review.retry_conversation(s, run_id, conversation_id)


@router.post("/{run_id}/apply", status_code=status.HTTP_202_ACCEPTED)
async def apply_import(run_id: uuid.UUID, body: ImportApply, s: Session) -> ImportRunOut:
    """Build what the review decided, in the worker: topics, nodes, imported branches, pending
    cards, advanced watermarks. 409 unless in review; 422 for an unknown project. A target deleted
    since the review sends its segments back to review (`stats.stale`)."""
    run = await chat_import_apply.request_apply(s, run_id, project_id=body.project_id)
    return await _out(s, run)
