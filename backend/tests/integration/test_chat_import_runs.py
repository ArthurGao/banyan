"""Chat import, stage I2 (design §15): start a parsed run with a budget, pause, resume, cancel, add
budget; the budget is admitted per model call; the last segment job hands over to grouping."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from banyan.jobs.queue import PARKED, Claimed
from banyan.models import (
    ImportConversation,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Job,
    JobKind,
    JobStatus,
    UsageLog,
    enqueue,
)
from banyan.models.base import utcnow
from banyan.services import chat_import_runs
from banyan.worker.handlers import settled
from tests.conftest import API_TOKEN, Sessions, client_for, rows, worker_ctx
from tests.integration.chat_import_seed import seed_run, seed_segments
from tests.unit.chat_import_samples import chatgpt_linear, export_zip


@pytest.fixture
async def chats(migrated_url: str) -> AsyncIterator[httpx.AsyncClient]:
    settings = {"chat_import_enabled": True}
    async with client_for(migrated_url, token=API_TOKEN, settings=settings) as client:
        yield client


async def patch(
    api: httpx.AsyncClient, run: ImportRun, body: dict[str, Any], status: int = 200
) -> Any:
    response = await api.patch(f"/v1/imports/chats/{run.id}", json=body)
    assert response.status_code == status, response.text
    return response.json()


async def jobs(db: Sessions) -> list[Job]:
    return sorted(await rows(db, Job), key=lambda j: j.idempotency_key)


async def test_start_enqueues_one_segment_job_per_selected_conversation(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, convs = await seed_run(db, conversations=3)
    async with db() as s, s.begin():
        (await s.get_one(ImportRun, run.id)).conversation_ids = [convs[0].id, convs[2].id]
    body = await patch(chats, run, {"action": "start", "token_budget": 50000})
    assert (body["status"], body["token_budget"]) == ("segmenting", 50000)
    expected = sorted(f"import_segment:{run.id}:{c.id}" for c in (convs[0], convs[2]))
    assert [(j.kind, j.idempotency_key) for j in await jobs(db)] == [
        (JobKind.IMPORT_SEGMENT, k) for k in expected
    ]
    assert all(j.payload["run_id"] == str(run.id) for j in await jobs(db))


async def test_start_twice_or_with_nothing_selected_is_refused(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, _ = await seed_run(db)
    await patch(chats, run, {"action": "start"})
    await patch(chats, run, {"action": "start"}, status=409)
    async with db() as s, s.begin():
        await s.delete(await s.get_one(ImportRun, run.id))
    empty, _ = await seed_run(db)
    await patch(chats, empty, {"conversation_ids": []})
    problem = await patch(chats, empty, {"action": "start"}, status=422)
    assert problem["title"] == "nothing_selected"


async def test_pause_parks_and_resume_wakes_the_jobs(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, _ = await seed_run(db, conversations=2)
    await patch(chats, run, {"action": "start"})
    assert (await patch(chats, run, {"action": "pause"}))["status"] == "paused"
    assert {j.run_after for j in await jobs(db)} == {PARKED}
    assert (await patch(chats, run, {"action": "resume"}))["status"] == "segmenting"
    assert all(j.run_after <= utcnow() for j in await jobs(db))


async def _spent(db: Sessions, run: ImportRun, tokens: int) -> None:
    async with db() as s, s.begin():
        s.add(UsageLog(
            import_run_id=run.id, role="import.segment", provider="fake", model="m", attempt=1,
            input_tokens=tokens, output_tokens=None, ok=True, latency_ms=1,
        ))  # fmt: skip


async def test_budget_is_admitted_per_call_and_exhaustion_parks(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, _ = await seed_run(db, budget=1000)
    await patch(chats, run, {"action": "start"})
    await _spent(db, run, 900)
    async with db() as s:
        assert await chat_import_runs.admit(s, run.id, 50) == "go"
    async with db() as s:
        assert await chat_import_runs.admit(s, run.id, 200) == "wait"
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.BUDGET_EXHAUSTED]
    assert {j.run_after for j in await jobs(db)} == {PARKED}
    body = await patch(chats, run, {"add_budget": 500})
    assert (body["status"], body["token_budget"], body["tokens_used"]) == ("segmenting", 1500, 900)
    async with db() as s:
        assert await chat_import_runs.admit(s, run.id, 200) == "go"


async def test_cancel_while_segmenting_stops_the_jobs_and_frees_the_slot(
    chats: httpx.AsyncClient, db: Sessions, tmp_path: Path
) -> None:
    run, _ = await seed_run(db, conversations=2)
    await patch(chats, run, {"action": "start"})
    body = await patch(chats, run, {"action": "cancel"})
    assert (body["status"], body["finished"]) == ("cancelled", True)
    assert {(j.status, j.last_error) for j in await jobs(db)} == {(JobStatus.DEAD, "cancelled")}
    async with db() as s:
        assert await chat_import_runs.admit(s, run.id, 1) == "over"
        await chat_import_runs.settle_segmenting(s, run.id)
    assert all(j.kind == JobKind.IMPORT_SEGMENT for j in await jobs(db))
    assert {c.turns_imported for c in await rows(db, ImportConversation)} == {0}
    await patch(chats, run, {"action": "cancel"}, status=409)
    export = export_zip(tmp_path, [chatgpt_linear("A", [("user", "q"), ("assistant", "a")])])
    response = await chats.post(
        "/v1/imports/chats",
        content=export.read_bytes(),
        headers={"Content-Type": "application/zip"},
    )
    assert response.status_code == 201, response.text


async def test_the_last_settled_segment_job_enqueues_grouping(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, _ = await seed_run(db, conversations=2)
    await patch(chats, run, {"action": "start"})
    first, second = await jobs(db)
    async with db() as s, s.begin():
        (await s.get_one(Job, first.id)).status = JobStatus.DONE
    async with db() as s:
        await chat_import_runs.settle_segmenting(s, run.id)
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.SEGMENTING]
    async with db() as s, s.begin():
        (await s.get_one(Job, second.id)).status = JobStatus.DEAD
    for _ in range(2):
        async with db() as s:
            await chat_import_runs.settle_segmenting(s, run.id)
    groups = [j for j in await jobs(db) if j.kind == JobKind.IMPORT_GROUP]
    assert [(j.idempotency_key, j.payload) for j in groups] == [
        (f"import_group:{run.id}", {"run_id": str(run.id)})
    ]
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.GROUPING]
    # Paused while grouping, a resume goes back to grouping.
    assert (await patch(chats, run, {"action": "pause"}))["status"] == "paused"
    assert (await patch(chats, run, {"action": "resume"}))["status"] == "grouping"


async def test_progress_counts(chats: httpx.AsyncClient, db: Sessions) -> None:
    run, convs = await seed_run(db, conversations=2)
    await patch(chats, run, {"action": "start"})
    async with db() as s, s.begin():
        s.add(ImportSegment(
            run_id=run.id, conversation_id=convs[0].id, seq=0, turn_from=0, turn_to=3,
            title="t", summary="", learning=True, segment_failed=False, placement=None,
        ))  # fmt: skip
        job = await s.scalar(
            select(Job).where(Job.idempotency_key == f"import_segment:{run.id}:{convs[1].id}")
        )
        assert job is not None
        job.status = JobStatus.DEAD
        run_row = await s.get_one(ImportRun, run.id)
        run_row.stats = {**run_row.stats, "groups": {"total": 3, "done": 1}}
    body = (await chats.get(f"/v1/imports/chats/{run.id}")).json()
    assert body["progress"] == {
        "conversations": 2, "segmented": 1, "failed": 1, "batches": 3, "grouped": 1,
    }  # fmt: skip
    assert body["tokens_used"] == 0


async def test_a_settled_segment_job_hands_over_to_grouping(
    chats: httpx.AsyncClient, db: Sessions, migrated_url: str
) -> None:
    run, _ = await seed_run(db)
    await patch(chats, run, {"action": "start"})
    (job,) = await jobs(db)
    async with db() as s, s.begin():
        (await s.get_one(Job, job.id)).status = JobStatus.DONE
    claimed = Claimed(
        id=job.id, kind=job.kind, payload=job.payload, idempotency_key=job.idempotency_key,
        attempts=1, created_at=job.created_at, token="test-claim",
    )  # fmt: skip
    await settled(worker_ctx(db, migrated_url), claimed, "done")
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.GROUPING]


async def test_a_segment_job_ending_while_paused_still_hands_over(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    """Paused while the last segment job runs: once resumed the run groups, it does not hang."""
    run, _ = await seed_run(db)
    await patch(chats, run, {"action": "start"})
    (job,) = await jobs(db)
    await patch(chats, run, {"action": "pause"})
    async with db() as s, s.begin():
        (await s.get_one(Job, job.id)).status = JobStatus.DONE  # it was running
    async with db() as s:
        await chat_import_runs.settle_segmenting(s, run.id)
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.PAUSED]
    assert (await patch(chats, run, {"action": "resume"}))["status"] == "grouping"
    groups = [j for j in await jobs(db) if j.kind == JobKind.IMPORT_GROUP]
    assert [(j.status, j.run_after <= utcnow()) for j in groups] == [(JobStatus.PENDING, True)]


def _claimed(job: Job) -> Claimed:
    return Claimed(
        id=job.id, kind=job.kind, payload=job.payload, idempotency_key=job.idempotency_key,
        attempts=5, created_at=job.created_at, token="test-claim",
    )  # fmt: skip


async def test_a_dead_group_job_leaves_the_rest_unsorted_in_review(
    db: Sessions, migrated_url: str
) -> None:
    """The model kept failing: the run is not left grouping forever; what was not placed is in
    Unsorted, for the learner to place."""
    run, convs = await seed_run(db, status=ImportRunStatus.GROUPING, n_turns=4)
    segs = await seed_segments(db, run, convs[0], 2)
    async with db() as s, s.begin():
        (await s.get_one(ImportSegment, segs[0].id)).placement = {"kind": "skip"}
        await enqueue(
            s, JobKind.IMPORT_GROUP, key=f"import_group:{run.id}", payload={"run_id": str(run.id)}
        )
    (job,) = await jobs(db)
    await settled(worker_ctx(db, migrated_url), _claimed(job), "dead")
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.REVIEW]
    by_seq = sorted(await rows(db, ImportSegment), key=lambda g: g.seq)
    assert [g.placement for g in by_seq] == [{"kind": "skip"}, {"kind": "unsorted"}]


async def test_a_dead_apply_job_goes_back_to_review_and_says_so(
    chats: httpx.AsyncClient, db: Sessions, migrated_url: str
) -> None:
    run, _ = await seed_run(db, status=ImportRunStatus.APPLYING)
    async with db() as s, s.begin():
        await enqueue(
            s, JobKind.IMPORT_APPLY, key=f"import_apply:{run.id}:x", payload={"run_id": str(run.id)}
        )
    (job,) = await jobs(db)
    await settled(worker_ctx(db, migrated_url), _claimed(job), "dead")
    assert [r.status for r in await rows(db, ImportRun)] == [ImportRunStatus.REVIEW]
    review = (await chats.get(f"/v1/imports/chats/{run.id}/review")).json()
    assert review["apply_failed"] is True
    assert (await chats.post(f"/v1/imports/chats/{run.id}/apply", json={})).status_code == 202
    review = (await chats.get(f"/v1/imports/chats/{run.id}/review")).json()
    assert review["apply_failed"] is False
