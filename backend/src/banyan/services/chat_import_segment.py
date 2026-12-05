"""Chat import, stage I2 (design §15): cut one conversation's pending turns into topic segments,
with draft knowledge cards, through `import.segment`. Long conversations go in chunks at turn
boundaries; a segment the model says continues across a chunk boundary is merged back.

Turn labels in the prompt (`T1…`) are local to a chunk; stored turn indexes are absolute and
0-based. Invalid twice (the role layer retries once): the conversation becomes one segment, marked
`segment_failed`, and the run goes on."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model, model_validator
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.llm import CallContext, Role, RoleClient, RoleError, UsageCollector
from banyan.models import (
    ImportCard,
    ImportCardStatus,
    ImportConversation,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
)
from banyan.pipeline.record import add_usage, save_usage
from banyan.pipeline.sources import SourceText, Wrapper
from banyan.prompts import render
from banyan.services import chat_import_runs
from banyan.services.chat_imports import (
    IMPORT_CHARS_PER_TOKEN,
    OUTPUT_PER_CONVERSATION,
    estimate_tokens,
)

CONTEXT_SHARE = 0.6  # of the model's context a chunk of turns may fill (spec §5.3)


class SegmentCard(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content_md: str = Field(min_length=1, max_length=4000)


class SegmentOut(BaseModel):
    turns: tuple[int, int]
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=600)
    learning: bool
    continues_previous: bool = False
    cards: list[SegmentCard] = Field(default_factory=list, max_length=5)


class Segmented(BaseModel):
    segments: list[SegmentOut]


def segments_model(n_turns: int) -> type[Segmented]:
    """The output type for `n_turns` turns: segments must cover 1..n_turns once, in order; a
    reply that does not is a validation error, which the role layer retries once."""

    def covers(self: Segmented) -> Segmented:
        expected = 1
        for s in self.segments:
            start, end = s.turns
            if start != expected or end < start:
                raise ValueError(f"segment {list(s.turns)} should start at turn {expected}")
            expected = end + 1
        if expected != n_turns + 1:
            raise ValueError(f"the segments must end at turn {n_turns}, they end at {expected - 1}")
        return self

    return create_model(
        "Segmented",
        __base__=Segmented,
        __validators__={"covers": model_validator(mode="after")(covers)},  # type: ignore[dict-item]
    )


@dataclass
class Segment:
    turn_from: int  # absolute, 0-based, inclusive
    turn_to: int
    title: str
    summary: str
    learning: bool
    cards: list[SegmentCard] = field(default_factory=list)
    continues_previous: bool = False
    failed: bool = False


def chunks(lengths: Sequence[int], *, max_chars: int) -> list[range]:
    """Turn index ranges, cut at turn boundaries, each at most `max_chars` unless one turn alone
    is longer (it is then a chunk of its own)."""
    out: list[range] = []
    start, size = 0, 0
    for i, n in enumerate(lengths):
        if i > start and size + n > max_chars:
            out.append(range(start, i))
            start, size = i, 0
        size += n
    if lengths:
        out.append(range(start, len(lengths)))
    return out


def merge(previous: list[Segment], new: list[Segment]) -> list[Segment]:
    """Fold the first new segment into the last previous one when it continues that subject."""
    if previous and new and new[0].continues_previous:
        last, first = previous[-1], new[0]
        last.turn_to = first.turn_to
        last.cards = [*last.cards, *first.cards]
        if not last.summary:
            last.summary = first.summary
        new = new[1:]
    return [*previous, *new]


def _need(chars: int, calls: int) -> int:
    """The admission estimate for one conversation: its text, and an output allowance per call
    (a long conversation is read in several chunks)."""
    return estimate_tokens(chars, OUTPUT_PER_CONVERSATION * max(calls, 1))


def _text(turn: dict[str, Any]) -> str:
    return f"{turn['role']}: {turn['content_md']}"


async def segment_conversation(
    sessions: async_sessionmaker[AsyncSession],
    llm: RoleClient,
    *,
    run_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> Literal["done", "wait"]:
    """Segment the conversation's turns past its watermark for this run. `wait`: the run is held
    or out of budget (the caller retries later). Replaces any segments an earlier attempt wrote."""
    max_chars = int(
        llm.context_tokens(Role.IMPORT_SEGMENT) * CONTEXT_SHARE * IMPORT_CHARS_PER_TOKEN
    )
    async with sessions() as s:
        conv = await s.get_one(ImportConversation, conversation_id)
        pending = conv.turns[conv.turns_imported :]
        base, title = conv.turns_imported, conv.title
        lengths = [len(_text(t)) for t in pending]
        parts = chunks(lengths, max_chars=max_chars)
        admission = await chat_import_runs.admit(s, run_id, _need(sum(lengths), len(parts)))
    if admission == "over" or not pending:
        return "done"
    if admission == "wait":
        return "wait"
    usage = UsageCollector()
    context = CallContext(import_run_id=run_id, path_kind="import_segment")
    found: list[Segment] = []
    try:
        for part in parts:
            wrapper = Wrapper()
            turns = wrapper.wrap(
                SourceText(f"T{i}", "imported", _text(pending[k])) for i, k in enumerate(part, 1)
            )
            previous = found[-1].summary if found else ""
            prompt = render(
                "import_segment",
                title=title,
                n_turns=len(part),
                turns=turns,
                previous=wrapper.wrap([SourceText("previous", "imported", previous)])
                if previous
                else "",
                sources_rule=wrapper.rule,
            )
            reply = await llm.structured(
                Role.IMPORT_SEGMENT,
                segments_model(len(part)),
                instructions=prompt.instructions,
                prompt=prompt.prompt,
                context=context,
                usage=usage,
            )
            new = [
                Segment(
                    turn_from=base + part.start + o.turns[0] - 1,
                    turn_to=base + part.start + o.turns[1] - 1,
                    title=o.title,
                    summary=o.summary,
                    learning=o.learning,
                    cards=list(o.cards) if o.learning else [],
                    continues_previous=o.continues_previous,
                )
                for o in reply.segments
            ]
            found = merge(found, new)
    except RoleError as exc:
        if exc.kind != "validation":
            await save_usage(sessions, usage)
            raise
        found = [
            Segment(
                turn_from=base,
                turn_to=base + len(pending) - 1,
                title=title,
                summary="",
                learning=True,
                failed=True,
            )
        ]
    await _store(sessions, run_id, conversation_id, found, usage)
    return "done"


_TAKES_SEGMENTS = (
    ImportRunStatus.SEGMENTING, ImportRunStatus.PAUSED, ImportRunStatus.BUDGET_EXHAUSTED,
    ImportRunStatus.REVIEW,
)  # fmt: skip


async def _store(
    sessions: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID,
    conversation_id: uuid.UUID,
    found: list[Segment],
    usage: UsageCollector,
) -> None:
    async with sessions() as s:
        run = await s.get_one(ImportRun, run_id)
        if run.status not in _TAKES_SEGMENTS:  # gone on (applying, done, cancelled): tokens only
            add_usage(s, usage)
            await s.commit()
            return
        in_review = run.status == ImportRunStatus.REVIEW  # a retried conversation: no grouping
        of_this = (ImportSegment.run_id == run_id, ImportSegment.conversation_id == conversation_id)
        await s.execute(delete(ImportSegment).where(*of_this))  # cards go with them (cascade)
        rows = [
            ImportSegment(
                run_id=run_id,
                conversation_id=conversation_id,
                seq=seq,
                turn_from=g.turn_from,
                turn_to=g.turn_to,
                title=g.title[:300],
                summary=g.summary,
                learning=g.learning,
                segment_failed=g.failed,
                placement={"kind": "unsorted"} if in_review or not g.learning else None,
            )
            for seq, g in enumerate(found)
        ]
        s.add_all(rows)
        await s.flush()
        s.add_all(
            ImportCard(
                segment_id=row.id,
                title=c.title,
                content_md=c.content_md,
                status=ImportCardStatus.DRAFT,
                edited=False,
            )
            for row, g in zip(rows, found, strict=True)
            for c in g.cards
        )
        add_usage(s, usage)
        await s.commit()
