"""Job handlers by kind. A kind without a handler here is not claimed and waits for its stage
(kb_propose, kb_feedback, kb_deprecate: B3; episode_submit: B5)."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial, wraps

from banyan.errors import NotFound
from banyan.jobs import Claimed, Handler, Permanent, RetryLater
from banyan.llm import Role, RoleError, Unavailable
from banyan.models import JobKind, Topic
from banyan.pipeline.events import ErrorEvent, Event
from banyan.services import (
    answers,
    chat_import_apply,
    chat_import_group,
    chat_import_runs,
    chat_import_segment,
    compress,
    episodes,
    notes,
    proposals,
    runs,
)
from banyan.steward import StewardRejected, collection_name
from banyan.worker.connector import pause
from banyan.worker.context import WorkerContext

# Model-written entries go live without a person's look (owner decision, design §8.1).
REVIEW_POLICY = {"low": "auto", "medium": "auto"}
BUSY_RETRY_S = 15.0
WAITING_RUN_RETRY_S = 10.0
VERSION_RETRY_S = 1.0
COLLECTION_RETRY_S = 30.0


def handlers(ctx: WorkerContext) -> dict[str, Handler]:
    registry: dict[str, Handler] = {
        JobKind.NODE_EXPLAIN: partial(node_explain, ctx),
        JobKind.NOTES_UPDATE: partial(notes_update, ctx),
        JobKind.BRANCH_COMPRESS: partial(branch_compress, ctx),
        JobKind.IMPORT_SEGMENT: partial(import_segment, ctx),
        JobKind.IMPORT_GROUP: partial(import_group, ctx),
        JobKind.IMPORT_APPLY: partial(import_apply, ctx),
    }
    if ctx.steward is not None:  # the KB writes wait for steward (design §8)
        registry[JobKind.COLLECTION_ENSURE] = partial(collection_ensure, ctx)
        registry[JobKind.KB_PROPOSE] = partial(kb_propose, ctx)
        registry[JobKind.KB_FEEDBACK] = partial(kb_feedback, ctx)
        registry[JobKind.KB_DEPRECATE] = partial(kb_deprecate, ctx)
        registry[JobKind.EPISODE_SUBMIT] = partial(episode_submit, ctx)
    # Every kind: whichever role a job calls may be out of reach for a while (design §7.1).
    return {kind: _waits_for_the_model(ctx, handler) for kind, handler in registry.items()}


class ModelUnavailable(Exception):
    """A job's model is out of reach for a while (design §7.1): the job pauses."""

    def __init__(self, unavailable: Unavailable, detail: str) -> None:
        super().__init__(detail)
        self.unavailable: Unavailable | None = unavailable


async def settled(ctx: WorkerContext, job: Claimed, status: str) -> None:
    """A run's status settles when one of its jobs ends, done or dead (design §5.1.1)."""
    if status not in ("done", "dead") or "run_id" not in job.payload:
        return
    run_id = uuid.UUID(job.payload["run_id"])
    if job.kind == JobKind.NODE_EXPLAIN:
        async with ctx.sessions() as s:
            await runs.settle(s, run_id)
    elif job.kind == JobKind.IMPORT_SEGMENT:  # the last one hands over to grouping (§15)
        async with ctx.sessions() as s:
            await chat_import_runs.settle_segmenting(s, run_id)
    elif job.kind in (JobKind.IMPORT_GROUP, JobKind.IMPORT_APPLY) and status == "dead":
        async with ctx.sessions() as s:
            await chat_import_runs.give_up(s, run_id, JobKind(job.kind))


async def collection_ensure(ctx: WorkerContext, job: Claimed) -> None:
    """The topic's steward collection (design §5.1 step 6); a no-op once it is known."""
    assert ctx.steward is not None
    topic_id = uuid.UUID(job.payload["topic_id"])
    async with ctx.sessions() as s:
        topic = await s.get(Topic, topic_id)
        if topic is None or topic.steward_collection_id:
            return  # deleted meanwhile, or done before
    with _steward_rejections_final():
        collection_id = await ctx.steward.ensure_collection(
            collection_name(topic_id), review_policy=REVIEW_POLICY,
            idempotency_key=job.idempotency_key,
        )  # fmt: skip
    async with ctx.sessions() as s:
        topic = await s.get(Topic, topic_id)
        if topic is not None:
            topic.steward_collection_id = collection_id
            await s.commit()


async def node_explain(ctx: WorkerContext, job: Claimed) -> None:
    """One node's explanation in the background (design §5.1.1): the same pipeline as a request,
    tokens dropped. Explained already → nothing to do; another answer streaming on it → later
    (a dead process's leftover is failed by the worker's sweeper)."""
    node_id = uuid.UUID(job.payload["node_id"])
    run_id = uuid.UUID(job.payload["run_id"]) if "run_id" in job.payload else None
    if run_id is not None:
        async with ctx.sessions() as s:
            admission = await runs.admit(s, run_id)
        if admission == "over":
            return
        if admission == "wait":  # paused or out of budget: parked until it runs again
            raise RetryLater("the run is not running", after_s=WAITING_RUN_RETRY_S)
    if ctx.connector_online(Role.NODE_EXPLAIN) is False:  # pause before writing anything
        raise ModelUnavailable("connector_offline", "the connector is offline")
    async with ctx.sessions() as s:
        try:
            inp = await answers.start_explain(s, node_id)
        except (answers.AlreadyExplained, NotFound):
            return
        except answers.AnswerStreaming as exc:
            raise RetryLater("the node is being explained", after_s=BUSY_RETRY_S) from exc
    inp = inp.model_copy(update={"generation_run_id": run_id})
    last: Event | None = None
    rt = answers.Runtime.from_settings(
        ctx.llm, ctx.steward, ctx.sessions, ctx.settings, ctx.web, background=True
    )
    async for event in answers.stream_answer(inp, rt):
        last = event
    if isinstance(last, ErrorEvent):
        if last.unavailable is not None:
            raise ModelUnavailable(last.unavailable, last.message)
        raise RuntimeError(f"{last.code}: {last.message}")  # retried with backoff


async def notes_update(ctx: WorkerContext, job: Claimed) -> None:
    """Merges what the node's notes do not include yet (design §5.4); a lost version race runs
    again on the new version."""
    try:
        await notes.update_notes(ctx.sessions, ctx.llm, uuid.UUID(job.payload["node_id"]))
    except NotFound:
        return  # the node was deleted
    except notes.VersionConflict as exc:
        raise RetryLater(str(exc), after_s=VERSION_RETRY_S) from exc


async def branch_compress(ctx: WorkerContext, job: Claimed) -> None:
    """A long branch's early turns into its summary (design §5.3); a failed role retries."""
    try:
        await compress.compress(
            ctx.sessions, ctx.llm, uuid.UUID(job.payload["branch_id"]),
            budget=ctx.settings.history_budget,
        )  # fmt: skip
    except NotFound:
        return  # the branch or its node was deleted


async def kb_propose(ctx: WorkerContext, job: Claimed) -> None:
    """An answer the strong model wrote goes back to the KB (design §6.2 step 6)."""
    assert ctx.steward is not None
    try:
        with _steward_rejections_final():
            await proposals.propose(
                ctx.sessions, ctx.llm, ctx.steward, uuid.UUID(job.payload["message_id"]),
                idempotency_key=job.idempotency_key,
            )  # fmt: skip
    except NotFound:
        return
    except proposals.CollectionNotReady as exc:
        raise RetryLater(str(exc), after_s=COLLECTION_RETRY_S) from exc


async def kb_feedback(ctx: WorkerContext, job: Claimed) -> None:
    assert ctx.steward is not None
    with _steward_rejections_final():
        await proposals.give_feedback(
            ctx.sessions, ctx.steward, uuid.UUID(job.payload["message_id"]),
            helpful=bool(job.payload["helpful"]), note=job.payload.get("note"),
            idempotency_key=job.idempotency_key,
        )  # fmt: skip


async def kb_deprecate(ctx: WorkerContext, job: Claimed) -> None:
    """A wrong answer's proposed entries, or the given ones (a deleted node's)."""
    assert ctx.steward is not None
    with _steward_rejections_final():
        if "entry_ids" in job.payload:
            await proposals.deprecate(
                ctx.steward, job.payload["entry_ids"], idempotency_key=job.idempotency_key
            )
        else:
            await proposals.deprecate_proposed(
                ctx.sessions, ctx.steward, uuid.UUID(job.payload["message_id"]),
                idempotency_key=job.idempotency_key,
            )  # fmt: skip


async def episode_submit(ctx: WorkerContext, job: Claimed) -> None:
    """A question branch's new turns go to steward's memory (design §8.5)."""
    assert ctx.steward is not None
    with _steward_rejections_final():
        await episodes.submit(
            ctx.sessions, ctx.steward, uuid.UUID(job.payload["branch_id"]),
            user_id=ctx.settings.user_id, every=ctx.settings.episode_every,
        )  # fmt: skip


def _waits_for_the_model(ctx: WorkerContext, handler: Handler) -> Handler:
    """A role whose model is out of reach for a while (the lite-aicli connector offline, the
    daily limit) pauses the job without spending an attempt (design §7.1)."""

    @wraps(handler)
    async def run(job: Claimed) -> None:
        try:
            await handler(job)
        except (RoleError, ModelUnavailable) as exc:
            if exc.unavailable is None:
                raise
            if exc.unavailable == "connector_offline" and ctx.connector is not None:
                ctx.connector.paused_offline()
            raise pause(exc.unavailable) from exc

    return run


@contextmanager
def _steward_rejections_final() -> Iterator[None]:
    """A steward 4xx is replayed for 24 h under the same key (design §4): retrying is useless."""
    try:
        yield
    except StewardRejected as exc:
        raise Permanent(str(exc)) from exc


async def import_segment(ctx: WorkerContext, job: Claimed) -> None:
    """One conversation of a chat import cut into segments (design §15)."""
    result = await chat_import_segment.segment_conversation(
        ctx.sessions, ctx.llm, run_id=uuid.UUID(job.payload["run_id"]),
        conversation_id=uuid.UUID(job.payload["conversation_id"]),
    )  # fmt: skip
    if result == "wait":
        raise RetryLater("the import is paused or out of budget", after_s=WAITING_RUN_RETRY_S)


async def import_group(ctx: WorkerContext, job: Claimed) -> None:
    """A chat import's segments placed into the forest, batch by batch (design §15)."""
    run_id = uuid.UUID(job.payload["run_id"])
    if (
        await chat_import_group.group_run(ctx.sessions, ctx.llm, ctx.settings, run_id=run_id)
        == "wait"
    ):
        raise RetryLater("the import is paused or out of budget", after_s=WAITING_RUN_RETRY_S)


async def import_apply(ctx: WorkerContext, job: Claimed) -> None:
    """A reviewed chat import built into topics, nodes and imported branches (design §15)."""
    async with ctx.sessions() as s:
        await chat_import_apply.apply_run(s, uuid.UUID(job.payload["run_id"]))
