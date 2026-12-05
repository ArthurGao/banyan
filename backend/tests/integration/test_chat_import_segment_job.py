"""Chat import, stage I2 (design §15): the `import_segment` job cuts one conversation into
segments with draft cards, through FakeLLM."""

import json
import math
from typing import Any

from sqlalchemy import select

from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.models import (
    ImportCard,
    ImportCardStatus,
    ImportConversation,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Job,
    JobStatus,
    UsageLog,
)
from banyan.services import chat_import_runs
from banyan.worker.context import WorkerContext
from tests.conftest import Sessions, rows, run_next, settings_for, worker_ctx
from tests.integration.chat_import_seed import seed_run


def reply(*segments: dict[str, Any]) -> str:
    return json.dumps({"segments": list(segments)})


def seg(
    start: int, end: int, *, learning: bool = True, cards: int = 0, **more: Any
) -> dict[str, Any]:
    return {
        "turns": [start, end], "title": f"Seg {start}-{end}", "summary": f"About {start}-{end}",
        "learning": learning,
        "cards": [
            {"title": f"Card {start}.{i}", "content_md": "General fact."} for i in range(cards)
        ],
        **more,
    }  # fmt: skip


async def started(db: Sessions, **seed: Any) -> ImportRun:
    run, _ = await seed_run(db, **seed)
    async with db() as s:
        await chat_import_runs.start_run(s, run.id, token_budget=None)
    return run


async def segments(db: Sessions) -> list[tuple[int, int, bool, Any]]:
    async with db() as s:
        found = await s.scalars(select(ImportSegment).order_by(ImportSegment.seq))
        return [(g.turn_from, g.turn_to, g.learning, g.placement) for g in found]


async def test_segments_and_draft_cards_are_stored(db: Sessions, migrated_url: str) -> None:
    run = await started(db)
    fake = FakeLLM({Role.IMPORT_SEGMENT: [reply(seg(1, 2, cards=1), seg(3, 4, learning=False))]})
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "done"
    assert await segments(db) == [(0, 1, True, None), (2, 3, False, {"kind": "unsorted"})]
    cards = await rows(db, ImportCard)
    assert [(c.title, c.status, c.edited) for c in cards] == [
        ("Card 1.0", ImportCardStatus.DRAFT, False)
    ]
    usage = await rows(db, UsageLog)
    assert [(u.import_run_id, u.path_kind, u.ok) for u in usage] == [
        (run.id, "import_segment", True)
    ]
    (call,) = fake.calls_of(Role.IMPORT_SEGMENT)
    assert "<source-" in call.prompt and 'kind="imported"' in call.prompt
    assert 'id="T4"' in call.prompt and 'id="T5"' not in call.prompt


async def test_pending_turns_only_after_the_watermark(db: Sessions, migrated_url: str) -> None:
    await started(db)
    async with db() as s, s.begin():
        conv = (await s.scalars(select(ImportConversation))).one()
        conv.turns_imported = 2
    fake = FakeLLM({Role.IMPORT_SEGMENT: [reply(seg(1, 2))]})
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "done"
    (call,) = fake.calls_of(Role.IMPORT_SEGMENT)
    assert 'id="T2"' in call.prompt and 'id="T3"' not in call.prompt
    assert "turn 2 text" in call.prompt and "turn 1 text" not in call.prompt
    assert await segments(db) == [(2, 3, True, None)]


async def test_invalid_twice_falls_back_to_one_segment(db: Sessions, migrated_url: str) -> None:
    await started(db)
    fake = FakeLLM({Role.IMPORT_SEGMENT: [reply(seg(1, 2)), reply(seg(2, 4))]})  # gap, overlap
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "done"
    (only,) = await rows(db, ImportSegment)
    assert (only.turn_from, only.turn_to, only.learning, only.segment_failed) == (0, 3, True, True)
    assert (only.title, only.summary, only.placement) == ("Chat 0", "", None)
    assert await rows(db, ImportCard) == []
    assert [(u.ok, u.error_kind) for u in await rows(db, UsageLog)] == [
        (False, "validation"),
        (False, "validation"),
    ]


async def test_a_retried_job_replaces_its_segments(db: Sessions, migrated_url: str) -> None:
    run = await started(db)
    fake = FakeLLM({Role.IMPORT_SEGMENT: [reply(seg(1, 4, cards=2)), reply(seg(1, 2), seg(3, 4))]})
    ctx = worker_ctx(db, migrated_url, fake)
    assert await run_next(ctx) == "done"
    async with db() as s, s.begin():
        job = (await s.scalars(select(Job))).one()
        job.status = JobStatus.PENDING  # as a lost lease would leave it
    assert await run_next(ctx) == "done"
    assert await segments(db) == [(0, 1, True, None), (2, 3, True, None)]
    assert await rows(db, ImportCard) == []
    assert {g.run_id for g in await rows(db, ImportSegment)} == {run.id}


async def test_over_budget_waits_and_spends_nothing(db: Sessions, migrated_url: str) -> None:
    await started(db, budget=10)
    fake = FakeLLM()
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "pending"
    assert fake.calls == []
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.BUDGET_EXHAUSTED]


async def test_a_retried_conversation_in_review_lands_in_unsorted(
    db: Sessions, migrated_url: str
) -> None:
    run = await started(db)
    async with db() as s, s.begin():
        (await s.get_one(ImportRun, run.id)).status = ImportRunStatus.REVIEW
    fake = FakeLLM({Role.IMPORT_SEGMENT: [reply(seg(1, 4))]})
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "done"
    assert await segments(db) == [(0, 3, True, {"kind": "unsorted"})]


async def test_a_long_conversation_is_chunked_with_the_previous_summary(
    db: Sessions, migrated_url: str
) -> None:
    await started(db, n_turns=3)
    async with db() as s, s.begin():
        conv = (await s.scalars(select(ImportConversation))).one()
        conv.turns = [{**t, "content_md": f"{i}" * 150} for i, t in enumerate(conv.turns)]
    fake = FakeLLM({
        Role.IMPORT_SEGMENT: [
            reply(seg(1, 1)), reply(seg(1, 1, continues_previous=True)), reply(seg(1, 1)),
        ]
    })  # fmt: skip
    # 100 tokens of context: chunks of int(100 * 0.6 * 3.5) = 210 chars, one 150-char turn each.
    ctx = WorkerContext(db, fake.client(context_tokens=100), None, settings_for(migrated_url))
    assert await run_next(ctx) == "done"
    calls = fake.calls_of(Role.IMPORT_SEGMENT)
    assert len(calls) == 3
    assert "About 1-1" in calls[1].prompt and "About 1-1" not in calls[0].prompt
    assert await segments(db) == [(0, 1, True, None), (2, 2, True, None)]


async def test_segments_that_land_after_the_review_was_left_are_not_stored(
    db: Sessions, migrated_url: str
) -> None:
    """A segment job finishing after the run went on (applying, done, cancelled) writes no
    segments: they would be dropped and their turns marked imported. Its tokens still count."""
    run = await started(db)
    async with db() as s, s.begin():
        (await s.get_one(ImportRun, run.id)).status = ImportRunStatus.APPLYING
    fake = FakeLLM({Role.IMPORT_SEGMENT: [reply(seg(1, 4))]})
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "done"
    assert await segments(db) == []
    assert [u.import_run_id for u in await rows(db, UsageLog)] == [run.id]


async def test_a_conversation_in_several_chunks_is_admitted_for_each_call(
    db: Sessions, migrated_url: str
) -> None:
    """Codex I2: three chunks are three calls, each writing its segments; a budget that covers
    the text and one call's output does not let the job start."""
    await started(db, n_turns=3)
    async with db() as s, s.begin():
        conv = (await s.scalars(select(ImportConversation))).one()
        conv.turns = [{**t, "content_md": f"{i}" * 150} for i, t in enumerate(conv.turns)]
        chars = sum(len(f"{t['role']}: {t['content_md']}") for t in conv.turns)
        one_call = math.ceil(chars / 3.5 * 1.15) + 1500
        (await s.scalars(select(ImportRun))).one().token_budget = one_call + 100
    fake = FakeLLM()
    ctx = WorkerContext(db, fake.client(context_tokens=100), None, settings_for(migrated_url))
    assert await run_next(ctx) == "pending"
    assert fake.calls == []
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.BUDGET_EXHAUSTED]
