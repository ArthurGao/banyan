"""Chat import, stage I2 (design §15): a run's life after the selection — start, budget, pause,
resume, cancel — and the hand-over from segmenting to grouping. Mirrors generation runs
(`services/runs.py`) on the import's own tables: tokens are metered by `usage_log.import_run_id`,
waiting jobs are found by `payload.run_id`."""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from banyan.errors import Conflict, Unprocessable
from banyan.jobs.queue import PARKED
from banyan.models import (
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
from banyan.services.lookup import get_or_404
from banyan.services.runs import TOTAL_TOKENS, Admission, waiting_jobs

Action = Literal["pause", "resume", "cancel"]
_WORKING = (ImportRunStatus.SEGMENTING, ImportRunStatus.GROUPING)
_HELD = (ImportRunStatus.PAUSED, ImportRunStatus.BUDGET_EXHAUSTED)


class NothingSelected(Unprocessable):
    code = "nothing_selected"


@dataclass(frozen=True)
class ImportProgress:
    conversations: int
    segmented: int  # conversations with segments
    failed: int  # conversations whose segment job gave up
    batches: int  # import.group batches, known once grouping started
    grouped: int


def group_key(run_id: uuid.UUID) -> str:
    return f"import_group:{run_id}"


async def locked_run(s: AsyncSession, run_id: uuid.UUID) -> ImportRun:
    run = await s.get(ImportRun, run_id, with_for_update=True)
    return run if run is not None else await get_or_404(s, ImportRun, run_id)


async def start_run(s: AsyncSession, run_id: uuid.UUID, *, token_budget: int | None) -> ImportRun:
    """Segment every selected conversation, one job each, within the budget. Commits."""
    run = await locked_run(s, run_id)
    if run.status != ImportRunStatus.PARSED:
        raise Conflict(f"import {run.id} is {run.status}; it can be started only once")
    if not run.conversation_ids:
        raise NothingSelected("no conversation is selected")
    if token_budget is not None:
        run.token_budget = token_budget
    run.status = ImportRunStatus.SEGMENTING
    for conversation_id in run.conversation_ids:
        await enqueue(
            s, JobKind.IMPORT_SEGMENT, key=f"import_segment:{run.id}:{conversation_id}",
            payload={"run_id": str(run.id), "conversation_id": str(conversation_id)},
        )  # fmt: skip
    await s.commit()
    return run


async def phase(s: AsyncSession, run: ImportRun) -> ImportRunStatus:
    """Where a held run goes back to: grouping once its group job exists."""
    grouping = await s.scalar(select(Job.id).where(Job.idempotency_key == group_key(run.id)))
    return ImportRunStatus.GROUPING if grouping else ImportRunStatus.SEGMENTING


async def change_run(
    s: AsyncSession, run_id: uuid.UUID, *, action: Action | None, add_budget: int | None
) -> ImportRun:
    """Pause, resume, cancel or add budget (design §15, as generation runs §5.1.1). Commits."""
    run = await locked_run(s, run_id)
    if run.finished:
        raise Conflict(f"import {run.id} is already {run.status}")
    if add_budget:
        run.token_budget += add_budget
        if run.status == ImportRunStatus.BUDGET_EXHAUSTED:
            run.status = await phase(s, run)
    if action == "pause":
        if run.status not in _WORKING:
            raise Conflict(f"import {run.id} is {run.status}; only a working import pauses")
        run.status = ImportRunStatus.PAUSED
    elif action == "resume":
        if run.status not in _HELD:
            raise Conflict(f"import {run.id} is {run.status}; nothing to resume")
        run.status = await phase(s, run)
    elif action == "cancel":
        run.status = ImportRunStatus.CANCELLED
    if run.status == ImportRunStatus.CANCELLED:
        # Jobs not taken yet are abandoned; one already running finishes and writes nothing more
        # once `admit` answers `over`.
        await s.execute(waiting_jobs(run.id).values(status=JobStatus.DEAD, last_error="cancelled"))
    elif run.status in _HELD:
        await s.execute(waiting_jobs(run.id).values(run_after=PARKED))
    else:
        await s.execute(waiting_jobs(run.id).values(run_after=utcnow()))
    await s.commit()
    return run


async def tokens_used(s: AsyncSession, run_id: uuid.UUID) -> int:
    used = await s.scalar(select(func.sum(TOTAL_TOKENS)).where(UsageLog.import_run_id == run_id))
    return int(used or 0)


async def admit(s: AsyncSession, run_id: uuid.UUID, need: int) -> Admission:
    """May a job of this run make a model call estimated at `need` tokens? `over` when the run
    ended, `wait` while it is held or would go over budget (its jobs are then parked). Commits."""
    run = await s.get(ImportRun, run_id, with_for_update=True)
    if run is None or run.finished:
        await s.commit()
        return "over"
    if run.status in _WORKING and await tokens_used(s, run_id) + need > run.token_budget:
        run.status = ImportRunStatus.BUDGET_EXHAUSTED  # calls already running finish
        await s.execute(waiting_jobs(run_id).values(run_after=PARKED))
    await s.commit()
    return "wait" if run.status in _HELD else "go"


async def settle_segmenting(s: AsyncSession, run_id: uuid.UUID) -> None:
    """Once no segment job of the run is waiting or running, grouping starts. Called when one
    of them ends, done or dead. A run held meanwhile gets its group job too (it waits there), so
    the resume finds it. Commits."""
    run = await s.get(ImportRun, run_id, with_for_update=True)
    segmenting = run is not None and (
        run.status == ImportRunStatus.SEGMENTING
        or (run.status in _HELD and await phase(s, run) == ImportRunStatus.SEGMENTING)
    )
    if run is None or not segmenting:
        await s.commit()
        return
    open_jobs = await s.scalar(
        select(func.count()).select_from(Job).where(
            Job.kind == JobKind.IMPORT_SEGMENT,
            Job.status.in_((JobStatus.PENDING, JobStatus.RUNNING)),
            Job.payload["run_id"].as_string() == str(run_id),
        )
    )  # fmt: skip
    if not open_jobs:
        await enqueue(
            s, JobKind.IMPORT_GROUP, key=group_key(run_id), payload={"run_id": str(run_id)}
        )
        if run.status == ImportRunStatus.SEGMENTING:
            run.status = ImportRunStatus.GROUPING
    await s.commit()


async def failed_conversations(
    s: AsyncSession, run_id: uuid.UUID, segmented: set[uuid.UUID] | None = None
) -> set[uuid.UUID]:
    """Conversations whose segment job gave up (not cancelled) and that have no segments: a retry
    that succeeded clears them. `segmented`: the run's segmented conversations, when known."""
    dead = await s.scalars(
        select(Job.payload["conversation_id"].as_string()).where(
            Job.kind == JobKind.IMPORT_SEGMENT,
            Job.status == JobStatus.DEAD,
            Job.last_error.is_distinct_from("cancelled"),
            Job.payload["run_id"].as_string() == str(run_id),
        )
    )  # fmt: skip
    if segmented is None:
        segmented = await _segmented(s, run_id)
    return {uuid.UUID(c) for c in dead} - segmented - await segmenting(s, run_id)


async def segmenting(s: AsyncSession, run_id: uuid.UUID) -> set[uuid.UUID]:
    """Conversations of the run with a segment job waiting or running (a retry, in review)."""
    found = await s.scalars(
        select(Job.payload["conversation_id"].as_string()).where(
            Job.kind == JobKind.IMPORT_SEGMENT,
            Job.status.in_((JobStatus.PENDING, JobStatus.RUNNING)),
            Job.payload["run_id"].as_string() == str(run_id),
        )
    )  # fmt: skip
    return {uuid.UUID(c) for c in found}


async def _segmented(s: AsyncSession, run_id: uuid.UUID) -> set[uuid.UUID]:
    query = select(ImportSegment.conversation_id).where(ImportSegment.run_id == run_id).distinct()
    return set(await s.scalars(query))


async def progress(s: AsyncSession, run: ImportRun) -> ImportProgress:
    groups = run.stats.get("groups", {})
    segmented = await _segmented(s, run.id)
    return ImportProgress(
        conversations=len(run.conversation_ids), segmented=len(segmented),
        failed=len(await failed_conversations(s, run.id, segmented)),
        batches=int(groups.get("total", 0)),
        grouped=int(groups.get("done", 0)),
    )  # fmt: skip


async def give_up(s: AsyncSession, run_id: uuid.UUID, kind: JobKind) -> None:
    """A group or apply job went dead (the model or the database kept failing): the run goes to
    review instead of hanging. Segments not placed yet are left in Unsorted; a failed apply is
    noted for the review page (`stats.apply_failed`). Commits."""
    run = await s.get(ImportRun, run_id, with_for_update=True)
    stuck = {
        JobKind.IMPORT_GROUP: (ImportRunStatus.GROUPING, *_HELD),
        JobKind.IMPORT_APPLY: (ImportRunStatus.APPLYING,),
    }[kind]
    if run is not None and run.status in stuck:
        if kind == JobKind.IMPORT_GROUP:
            await s.execute(
                update(ImportSegment)
                .where(ImportSegment.run_id == run_id, ImportSegment.placement.is_(None))
                .values(placement={"kind": "unsorted"})
            )
        else:
            run.stats = {**run.stats, "apply_failed": True}
        run.status = ImportRunStatus.REVIEW
    await s.commit()
