"""Chat import, stage I1 (design §15): store an uploaded export's conversations once each, classify
them against their watermark, and keep one run per upload that the learner narrows or cancels.
Nothing here calls a model; segmenting and grouping arrive in I2."""

import math
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from banyan.errors import Conflict, ImportActive, Unprocessable
from banyan.importing.chats import ImportedConversation, ParsedExport, Turn, turns_hash
from banyan.models import (
    ImportConversation,
    ImportProvider,
    ImportRun,
    ImportRunStatus,
)
from banyan.services.lookup import get_or_404

ConversationState = Literal["new", "continued", "edited", "unchanged"]
STATES: tuple[ConversationState, ...] = get_args(ConversationState)

# The I1 estimate (chat-import spec §5.4): reading the pending text with prompt overhead, plus an
# output allowance per conversation for its segments and cards. Not pipeline.types' 4 chars/token.
IMPORT_CHARS_PER_TOKEN = 3.5
PROMPT_OVERHEAD = 1.15
OUTPUT_PER_CONVERSATION = 1500
# Grouping (spec §5.4, by batch): what a batch writes, the forest it reads (an allowance: the
# learner's outlines are not read for the estimate), one segment's line, and the segments a
# conversation is assumed to give until it is segmented.
OUTPUT_PER_BATCH = 2000
FOREST_CHARS = 8000
SEGMENT_LINE_CHARS = 300
SEGMENTS_PER_CONVERSATION = 3


def estimate_tokens(chars: int, output: int) -> int:
    """Tokens a call reading `chars` characters and writing about `output` tokens is counted at."""
    return math.ceil(chars / IMPORT_CHARS_PER_TOKEN * PROMPT_OVERHEAD) + output


_IN_CHUNK = 500  # ids per IN (...): well under SQLite's bound-parameter limit
_UNDATED = datetime.min.replace(tzinfo=UTC)  # sorts last, latest first


@dataclass(frozen=True)
class ConversationView:
    """One conversation of a run, as classified at upload, with what the page shows of it."""

    id: uuid.UUID
    title: str
    last_message_at: datetime | None
    state: ConversationState
    pending_turns: int
    pending_chars: int
    selected: bool


def _classify(
    turns: Sequence[Turn], done: int, prefix_hash: str | None
) -> tuple[ConversationState, Sequence[Turn]]:
    """New, continued since the watermark, edited before it, or unchanged; and the pending turns."""
    if done == 0:
        return "new", turns
    pending = turns[done:]
    if prefix_hash != turns_hash(turns[:done]):
        return "edited", pending
    return ("continued" if pending else "unchanged"), pending


def _stored_turns(conv: ImportedConversation) -> list[dict[str, Any]]:
    return [
        {**asdict(t), "created_at": t.created_at.isoformat() if t.created_at else None}
        for t in conv.turns
    ]


def _estimate(
    items: Iterable[dict[str, Any]], chosen: Collection[uuid.UUID], *, group_batch: int
) -> dict[str, Any]:
    """Segmenting by the pending text's length, plus grouping by batch (chat-import spec §5.4):
    until segmenting, a conversation counts as SEGMENTS_PER_CONVERSATION segments; each batch
    reads the forest (FOREST_CHARS, an allowance) and one line per segment."""
    picked = [i for i in items if uuid.UUID(i["id"]) in chosen]
    chars = sum(i["pending_chars"] for i in picked)
    segmenting = estimate_tokens(chars, OUTPUT_PER_CONVERSATION * len(picked))
    segments = SEGMENTS_PER_CONVERSATION * len(picked)
    batches = math.ceil(segments / group_batch)
    grouping = estimate_tokens(
        batches * FOREST_CHARS + segments * SEGMENT_LINE_CHARS, OUTPUT_PER_BATCH * batches
    )
    return {"tokens": segmenting + grouping, "basis": "chars", "grouping": grouping}


# Everything but `turns`: the watermark and hash decide; the turns come from the upload.
_LIGHT = load_only(
    ImportConversation.id,
    ImportConversation.external_id,
    ImportConversation.content_hash,
    ImportConversation.prefix_hash,
    ImportConversation.turns_imported,
)


async def _existing(
    s: AsyncSession, provider: ImportProvider, external_ids: Sequence[str]
) -> dict[str, ImportConversation]:
    found: dict[str, ImportConversation] = {}
    for i in range(0, len(external_ids), _IN_CHUNK):
        query = (
            select(ImportConversation)
            .options(_LIGHT)
            .where(
                ImportConversation.provider == provider,
                ImportConversation.external_id.in_(external_ids[i : i + _IN_CHUNK]),
            )
        )
        found.update((row.external_id, row) for row in await s.scalars(query))
    return found


async def _active(s: AsyncSession) -> ImportRun | None:
    return await s.scalar(select(ImportRun).where(ImportRun.active.is_(True)))


def _refuse(active: ImportRun) -> ImportActive:
    return ImportActive(f"import {active.id} is not finished: cancel it or finish it first")


async def create_run(
    s: AsyncSession, parsed: ParsedExport, *, token_budget: int, group_batch: int
) -> ImportRun:
    """One transaction: store or refresh every parsed conversation, never touching its watermark,
    and create the run with every conversation that has pending turns selected."""
    if (active := await _active(s)) is not None:
        raise _refuse(active)
    provider = ImportProvider(parsed.provider)
    run = ImportRun(
        provider=provider, status=ImportRunStatus.PARSED, conversation_ids=[], items=[],
        token_budget=token_budget, estimate={}, stats={},
    )  # fmt: skip
    s.add(run)
    try:
        await s.flush()  # the unique index is the backstop for a concurrent upload
    except IntegrityError:
        await s.rollback()
        if (active := await _active(s)) is not None:
            raise _refuse(active) from None
        raise
    existing = await _existing(s, provider, [c.external_id for c in parsed.conversations])
    rows: list[tuple[ImportConversation, ImportedConversation]] = []
    for conv in parsed.conversations:
        row = existing.get(conv.external_id)
        if row is None:
            row = ImportConversation(
                provider=provider, external_id=conv.external_id, turns_imported=0
            )
            s.add(row)
        row.title = conv.title[:500]
        row.started_at = conv.created_at
        row.last_message_at = next(
            (t.created_at for t in reversed(conv.turns) if t.created_at), conv.updated_at
        )
        content_hash = turns_hash(conv.turns)
        if row.content_hash != content_hash:  # an unchanged re-upload rewrites no turns
            row.turns = _stored_turns(conv)
            row.content_hash = content_hash
        row.last_run_id = run.id
        rows.append((row, conv))
    await s.flush()
    items: list[dict[str, Any]] = []
    for row, conv in rows:
        state, pending = _classify(conv.turns, row.turns_imported, row.prefix_hash)
        items.append({
            "id": str(row.id), "state": state, "pending_turns": len(pending),
            "pending_chars": sum(len(t.content_md) for t in pending),
        })  # fmt: skip
    chosen = [uuid.UUID(i["id"]) for i in items if i["pending_turns"]]
    run.items = items
    run.conversation_ids = chosen
    run.estimate = _estimate(items, set(chosen), group_batch=group_batch)
    run.stats = {
        "total": len(items),
        **{state: sum(i["state"] == state for i in items) for state in STATES},
        "unparseable": [{"title": u.title, "reason": u.reason} for u in parsed.unparseable],
    }
    await s.commit()
    return run


async def get_run(s: AsyncSession, run_id: uuid.UUID) -> ImportRun:
    return await get_or_404(s, ImportRun, run_id)


async def list_runs(s: AsyncSession) -> list[ImportRun]:
    """Newest first."""
    query = select(ImportRun).order_by(ImportRun.created_at.desc(), ImportRun.id.desc())
    return list(await s.scalars(query))


async def run_conversations(s: AsyncSession, run: ImportRun) -> list[ConversationView]:
    """The run's conversations as classified at upload, latest message first. Their turns are not
    read: titles and dates come from the rows, the rest from the run."""
    ids = [uuid.UUID(i["id"]) for i in run.items]
    rows: dict[uuid.UUID, ImportConversation] = {}
    light = load_only(
        ImportConversation.id, ImportConversation.title, ImportConversation.last_message_at
    )
    for i in range(0, len(ids), _IN_CHUNK):
        query = (
            select(ImportConversation)
            .options(light)
            .where(ImportConversation.id.in_(ids[i : i + _IN_CHUNK]))
        )
        rows.update((row.id, row) for row in await s.scalars(query))
    selected = set(run.conversation_ids)
    views = [
        ConversationView(
            id=row.id,
            title=row.title,
            last_message_at=row.last_message_at,
            state=item["state"],
            pending_turns=item["pending_turns"],
            pending_chars=item["pending_chars"],
            selected=row.id in selected,
        )
        for item in run.items
        if (row := rows.get(uuid.UUID(item["id"]))) is not None
    ]
    return sorted(views, key=lambda v: v.last_message_at or _UNDATED, reverse=True)


async def select_conversations(
    s: AsyncSession, run_id: uuid.UUID, ids: list[uuid.UUID], *, group_batch: int
) -> ImportRun:
    run = await get_run(s, run_id)
    if run.status != ImportRunStatus.PARSED:
        raise Conflict(f"import {run.id} is {run.status}; the selection can no longer change")
    chosen = set(ids)
    selectable = {uuid.UUID(i["id"]) for i in run.items if i["pending_turns"]}
    if strangers := chosen - selectable:
        raise Unprocessable(
            f"not selectable in this import: {', '.join(sorted(map(str, strangers)))}"
        )
    run.conversation_ids = [uuid.UUID(i["id"]) for i in run.items if uuid.UUID(i["id"]) in chosen]
    run.estimate = _estimate(run.items, chosen, group_batch=group_batch)
    await s.commit()
    return run
