"""Chat import, stage I2 (design §15): the `import_group` job places segments into the forest in
batches, through FakeLLM; each batch sees the drafts of the earlier ones."""

import json
import re
from typing import Any

from banyan.llm import Role
from banyan.llm.fakes import FakeLLM, demo_answers
from banyan.models import (
    ImportDraft,
    ImportDraftNode,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    JobKind,
    enqueue,
)
from banyan.services import chat_import_group
from banyan.services.chat_import_group import Grouping
from banyan.services.chat_import_segment import segments_model
from tests.conftest import Sessions, rows, run_next, worker_ctx
from tests.integration.chat_import_seed import seed_run, seed_segments, seed_topic


async def grouping_run(db: Sessions, n: int) -> tuple[ImportRun, list[ImportSegment]]:
    run, convs = await seed_run(db, status=ImportRunStatus.GROUPING, n_turns=n)
    segs = await seed_segments(db, run, convs[0], n)
    async with db() as s, s.begin():
        await enqueue(
            s, JobKind.IMPORT_GROUP, key=f"import_group:{run.id}", payload={"run_id": str(run.id)}
        )
    return run, segs


def placing(labels: list[str], target: str, **more: Any) -> str:
    return json.dumps({"placements": [{"segment": g, "target": target} for g in labels], **more})


NEW_TOPIC = {
    "new_topics": [{"ref": "x", "title": "Async Python", "goal": "", "language": "en"}],
    "new_nodes": [{"ref": "y", "title": "Event loop", "topic": "x"}],
}


async def placements(db: Sessions) -> list[Any]:
    return [g.placement for g in sorted(await rows(db, ImportSegment), key=lambda g: g.seq)]


async def test_batches_run_in_order_and_see_earlier_drafts(db: Sessions, migrated_url: str) -> None:
    await grouping_run(db, 12)
    await seed_topic(db)
    fake = FakeLLM({
        Role.IMPORT_GROUP: [
            placing([f"G{i}" for i in range(1, 11)], "y", **NEW_TOPIC),
            placing(["G1", "G2"], "E1"),
        ]
    })  # fmt: skip
    ctx = worker_ctx(db, migrated_url, fake, chat_import_group_batch=10)
    assert await run_next(ctx) == "done"
    first, second = fake.calls_of(Role.IMPORT_GROUP)
    assert "T1 Rust" in first.prompt and "N1 Rust level 0" in first.prompt
    assert 'id="G10"' in first.prompt and 'id="G11"' not in first.prompt
    assert "D1 Async Python" in second.prompt and "E1 Event loop" in second.prompt
    assert 'id="G2"' in second.prompt and 'id="G3"' not in second.prompt
    drafts, nodes = await rows(db, ImportDraft), await rows(db, ImportDraftNode)
    assert [(d.key, d.title) for d in drafts] == [("d1", "Async Python")]
    assert [(n.key, n.draft_topic_key, n.title) for n in nodes] == [("e1", "d1", "Event loop")]
    assert await placements(db) == [{"kind": "draft", "key": "e1"}] * 12
    (done,) = await rows(db, ImportRun)
    assert (done.status, done.stats["groups"]) == (ImportRunStatus.REVIEW, {"total": 2, "done": 2})


async def test_a_retried_group_job_sends_only_unplaced_segments(
    db: Sessions, migrated_url: str
) -> None:
    await grouping_run(db, 12)
    fake = FakeLLM({
        Role.IMPORT_GROUP: [
            placing([f"G{i}" for i in range(1, 11)], "y", **NEW_TOPIC),
            RuntimeError("worker killed"),
        ]
    })  # fmt: skip
    ctx = worker_ctx(db, migrated_url, fake, chat_import_group_batch=10)
    assert await run_next(ctx) == "pending"  # retried later
    fake.script(Role.IMPORT_GROUP, placing(["G1", "G2"], "E1"))
    async with db() as s, s.begin():
        from sqlalchemy import update

        from banyan.models import Job

        await s.execute(update(Job).values(run_after=Job.created_at))  # due now
    assert await run_next(ctx) == "done"
    last = fake.calls_of(Role.IMPORT_GROUP)[-1]
    assert re.findall(r'id="(G\d+)"', last.prompt) == ["G1", "G2"]
    assert "Seg 10" in last.prompt and "Seg 0" not in last.prompt
    assert len(await rows(db, ImportDraft)) == 1
    assert (await rows(db, ImportRun))[0].stats["groups"] == {"total": 2, "done": 2}


async def test_an_invalid_grouping_leaves_the_batch_unsorted(
    db: Sessions, migrated_url: str
) -> None:
    await grouping_run(db, 3)
    fake = FakeLLM({Role.IMPORT_GROUP: ["not json", '{"placements": "no"}']})
    assert await run_next(worker_ctx(db, migrated_url, fake)) == "done"
    assert await placements(db) == [{"kind": "unsorted"}] * 3
    assert (await rows(db, ImportRun))[0].status == ImportRunStatus.REVIEW


def test_demo_answers_validate_for_the_import_roles() -> None:
    prompt = "\n".join(f'<source-ab id="T{i}" kind="imported">x</source-ab>' for i in (1, 2, 3, 4))
    cut = segments_model(4).model_validate_json(demo_answers(Role.IMPORT_SEGMENT, prompt))
    assert [s.turns for s in cut.segments] == [(1, 4)]
    groups = '<source-ab id="G1" kind="imported">a</source-ab> <source-ab id="G2" kind="imported">b'
    grouping = Grouping.model_validate_json(demo_answers(Role.IMPORT_GROUP, groups))
    assert sorted(p.segment for p in grouping.placements) == ["G1", "G2"]
    assert {p.target for p in grouping.placements} == {grouping.new_nodes[0].ref}


async def test_a_group_job_ending_while_paused_waits_for_the_resume(
    db: Sessions, migrated_url: str
) -> None:
    """Paused while the last batch was with the model: the job waits instead of ending, so the
    resume finds it and the run reaches review."""
    run, segs = await grouping_run(db, 1)
    async with db() as s, s.begin():
        (await s.get_one(ImportSegment, segs[0].id)).placement = {"kind": "unsorted"}
        (await s.get_one(ImportRun, run.id)).status = ImportRunStatus.PAUSED
    ctx = worker_ctx(db, migrated_url)
    args = (ctx.sessions, ctx.llm, ctx.settings)
    assert await chat_import_group.group_run(*args, run_id=run.id) == "wait"
    async with db() as s, s.begin():
        (await s.get_one(ImportRun, run.id)).status = ImportRunStatus.GROUPING
    assert await chat_import_group.group_run(*args, run_id=run.id) == "done"
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.REVIEW]
