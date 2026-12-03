"""Explanations and answers over SSE (design §5.2, §5.3, §9).

`start_*` runs in the request, before the stream opens: it writes the user message (ask) and the
`streaming` placeholder in one transaction, so a second stream on the branch is a plain 409. The
stream then runs the pipeline; the answer is committed with its usage and jobs at `done`. A client
that disconnects stops watching, nothing more: the answer finishes and is committed (owner decision
2026-12-01). Only an explicit stop, or the process shutting down, cancels the model call and makes
the placeholder `aborted`, unless the answer was already being committed, which then completes
(design §9).
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncGenerator, Coroutine
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.config import Settings
from banyan.errors import Conflict
from banyan.llm import RoleClient, RoleError
from banyan.models import (
    Branch,
    BranchKind,
    Feedback,
    Message,
    MessageRole,
    MessageStatus,
    Node,
    Topic,
    TopicStatus,
)
from banyan.models.base import utcnow
from banyan.pipeline import record
from banyan.pipeline.events import DoneEvent, ErrorEvent, Event
from banyan.pipeline.run import run_ask
from banyan.pipeline.types import (
    AnswerConfig,
    AskInput,
    Deps,
    Mode,
    Turn,
    WebSource,
)
from banyan.services import branches, outline, proposals, topics
from banyan.services.lookup import get_or_404
from banyan.steward import StewardReader, collection_name
from banyan.tools.web import Web

log = logging.getLogger("banyan.answers")


class AlreadyExplained(Conflict):
    pass


class AnswerStreaming(Conflict):
    pass


EXPLANATION_CONTEXT_CHARS = 3000
RETRYABLE = (MessageStatus.ABORTED, MessageStatus.FAILED)


class RunningAnswers:
    """The answers a request started that are still running in this process, by placeholder id.
    They outlive their request (design §9), so something has to hold them: to stop one when the
    learner asks, and all of them when the process shuts down."""

    def __init__(self) -> None:
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def add(self, message_id: uuid.UUID, task: asyncio.Task[None]) -> None:
        self._tasks[message_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(message_id, None))

    async def stop(self, message_id: uuid.UUID) -> bool:
        """Cancels the answer and waits until its placeholder is `aborted` (or its commit, already
        started, is through). False: it is not running here."""
        task = self._tasks.get(message_id)
        if task is None:
            return False
        task.cancel()
        await asyncio.wait([task])
        return True

    async def stop_all(self) -> None:
        await asyncio.gather(*(self.stop(message_id) for message_id in list(self._tasks)))


class _Feed:
    """The answer's events on their way to the stream; dropped once nobody reads them."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[Event | None] = asyncio.Queue()
        self.watched = True

    async def put(self, event: Event) -> None:
        if self.watched:
            await self.queue.put(event)


@dataclass(frozen=True)
class Runtime:
    llm: RoleClient
    steward: StewardReader | None
    sessions: async_sessionmaker[AsyncSession]
    user_id: str
    history_budget: int
    # The sweeper fails `streaming` answers untouched for this long; a running one touches its
    # placeholder well within it, so only abandoned ones are swept (design §9).
    stale_s: float = 600.0
    episode_every: int = 5
    config: AnswerConfig = field(default_factory=AnswerConfig)
    web: Web | None = None
    # A job's answer, nobody watching: when the model is out of reach (design §7.1) the placeholder
    # is discarded instead of failed, since the job pauses and tries again.
    background: bool = False
    # Where a request's answers are held once they outlive it (design §9). None: the caller owns
    # the answer (a job), and closing its stream cancels it.
    running: RunningAnswers | None = None

    @classmethod
    def from_settings(
        cls,
        llm: RoleClient,
        steward: StewardReader | None,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        web: Web | None = None,
        *,
        background: bool = False,
        running: RunningAnswers | None = None,
    ) -> "Runtime":
        config = AnswerConfig(
            top_k=settings.retrieve_top_k, context_budget=settings.context_budget,
            judge_threshold=settings.judge_threshold,
            judge_threshold_explain=settings.judge_threshold_explain,
            answer_max_steps=settings.answer_max_steps,
            answer_max_tokens=settings.answer_max_tokens,
            answer_timeout_s=settings.answer_timeout_s, web_valid_days=settings.web_valid_days,
            answer_loop_tokens=settings.answer_loop_tokens, inbox_collection=settings.steward_inbox,
        )  # fmt: skip
        return cls(
            llm, steward, sessions, settings.user_id, settings.history_budget,
            stale_s=settings.stream_stale_s, config=config, web=web,
            episode_every=settings.episode_every, background=background,
            running=running,
        )  # fmt: skip


async def start_explain(s: AsyncSession, node_id: uuid.UUID) -> AskInput:
    node = await outline.get_node(s, node_id)
    main = await s.scalar(
        select(Branch).where(Branch.node_id == node_id, Branch.kind == BranchKind.MAIN)
    )
    if main is None:
        main = Branch(node_id=node_id, kind=BranchKind.MAIN, title=node.title)
        s.add(main)
        await s.flush()
    elif await branches.explanation(s, node_id) is not None:
        raise AlreadyExplained("the node is already explained")
    return await _explain_input(s, node, main.id)


async def start_ask(
    s: AsyncSession, branch_id: uuid.UUID, question: str, rt: Runtime, *, allow_web: bool = True
) -> AskInput:
    branch = await branches.get_branch(s, branch_id)
    if branch.closed_at is not None:
        raise Conflict("the branch is closed")
    node = await outline.get_node(s, branch.node_id)
    past = await branches.history(s, branch, rt.history_budget)
    episode_due = await _episode_due(s, branch, rt, asking=1)
    s.add(
        Message(
            branch_id=branch_id,
            role=MessageRole.USER,
            status=MessageStatus.DONE,
            content_md=question,
        )
    )
    inp = await _ask_input(s, node, branch_id, question, past, allow_web=allow_web)
    return inp.model_copy(update={"episode_due": episode_due})


async def _episode_due(s: AsyncSession, branch: Branch, rt: Runtime, *, asking: int) -> bool:
    """With the `asking` questions about to be written, does the branch hold enough new turns for
    an episode (design §8.5)?"""
    unsent = await branches.unsent(s, branch)
    return asking + sum(m.role == MessageRole.USER for m in unsent) >= rt.episode_every


async def start_retry(s: AsyncSession, message_id: uuid.UUID, rt: Runtime) -> AskInput:
    """The same question again after an answer that was stopped or that failed (design §9): no
    second message from the learner, the history as it was. Web search is allowed as by default:
    what the learner chose for the lost answer is not stored."""
    old = await get_or_404(s, Message, message_id)
    if old.role != MessageRole.ASSISTANT or old.status not in RETRYABLE:
        raise Conflict("only an answer that was stopped or that failed can be retried")
    branch = await branches.get_branch(s, old.branch_id)
    if branch.kind == BranchKind.MAIN:
        return await start_explain(s, branch.node_id)  # 409 when it is explained by now
    if branch.closed_at is not None:
        raise Conflict("the branch is closed")
    # Its own question, and still the branch's last message: not answered since, and no newer
    # question that this retry would answer in its place.
    asked = await branches.asked_for(s, old)
    current = await branches.current_messages(s, branch.id)
    if asked is None or current[-1].id != asked.id:
        raise Conflict("the question was answered since, or a newer one was asked")
    node = await outline.get_node(s, branch.node_id)
    past = await branches.history(s, branch, rt.history_budget, until=asked.id)
    inp = await _ask_input(s, node, branch.id, asked.content_md, past)
    return inp.model_copy(update={"episode_due": await _episode_due(s, branch, rt, asking=0)})


async def start_reanswer(s: AsyncSession, message_id: uuid.UUID, rt: Runtime) -> AskInput:
    """A new answer to the same question after "wrong"/"incomplete" (design §6.3): `force_llm`,
    in the same branch; the old answer is superseded when the new one commits."""
    old = await branches.get_answer(s, message_id)
    if old.superseded_by is not None:
        raise Conflict("this answer was already answered again")
    branch = await branches.get_branch(s, old.branch_id)
    node = await outline.get_node(s, branch.node_id)
    if branch.kind == BranchKind.MAIN:
        inp = await _explain_input(s, node, branch.id)
    else:
        asked = await branches.asked_for(s, old)
        if asked is None:
            raise Conflict("no question to answer again")
        # What came before that question, with the branch's summary (design §5.3).
        past = await branches.history(s, branch, rt.history_budget, until=asked.id)
        inp = await _ask_input(s, node, branch.id, asked.content_md, past, compress=False)
    # The verdict and note were recorded in this transaction (api/v1/messages.py).
    verdict = old.feedback.value if old.feedback in (Feedback.WRONG, Feedback.INCOMPLETE) else None
    return inp.model_copy(
        update={"force_llm": True, "supersedes": old.id, "feedback": verdict,
                "feedback_note": old.feedback_note}
    )  # fmt: skip


async def _explain_input(s: AsyncSession, node: Node, branch_id: uuid.UUID) -> AskInput:
    placeholder = await _placeholder(s, branch_id)
    topic = await topics.get_topic(s, node.topic_id)
    nodes = await outline.topic_nodes(s, node.topic_id)
    return await _input(
        s, topic, node, placeholder, branch_id, mode="explain",
        question=branches.explain_question(node), outline_text=outline.outline_text(nodes),
    )  # fmt: skip


async def _ask_input(
    s: AsyncSession, node: Node, branch_id: uuid.UUID, question: str, past: branches.History,
    *, allow_web: bool = True, compress: bool = True,
) -> AskInput:  # fmt: skip
    """`past`: the branch's summary and recent turns; when turns fell out that the summary does
    not cover, this answer's commit queues their compression (`compress`)."""
    explained = await branches.explanation(s, node.id)
    placeholder = await _placeholder(s, branch_id)
    topic = await topics.get_topic(s, node.topic_id)
    inp = await _input(
        s, topic, node, placeholder, branch_id, mode="ask", question=question,
        history=[Turn(role=m.role.value, content=m.content_md) for m in past.turns],
        explanation=explained.content_md[:EXPLANATION_CONTEXT_CHARS] if explained else None,
        allow_web=allow_web,
    )  # fmt: skip
    return inp.model_copy(
        update={"history_summary": past.summary, "compress_due": compress and bool(past.dropped)}
    )


def stream_answer(inp: AskInput, rt: Runtime) -> AsyncGenerator[Event]:
    """Runs the pipeline in a task and forwards its events. The task owns every outcome. A
    learner who leaves the stream only stops watching: the answer goes on to its commit, held by
    `rt.running` until it ends or is stopped. Without `rt.running` (a job) closing the stream
    cancels the answer, as the job itself was cancelled (design §9).

    The task starts here, not at the first event read: the placeholder is already committed, and
    a client gone before the stream was read would leave it `streaming` with nothing writing it."""
    feed = _Feed()
    deps = Deps(
        llm=rt.llm, steward=rt.steward, emit=feed.put, user_id=rt.user_id,
        config=rt.config, web=rt.web, expired=partial(proposals.expired_entries, rt.sessions),
    )  # fmt: skip
    task = asyncio.create_task(_answer(inp, rt, deps, feed))
    if rt.running is not None:
        rt.running.add(inp.message_id, task)

    async def events() -> AsyncGenerator[Event]:
        try:
            while (event := await feed.queue.get()) is not None:
                yield event
        finally:
            feed.watched = False
            if rt.running is None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    return events()


async def stop(s: AsyncSession, message_id: uuid.UUID, rt: Runtime) -> None:
    """The learner's Stop (design §9). An answer that already ended, or that this process is not
    running (a job's), is left as it is."""
    await get_or_404(s, Message, message_id)
    if rt.running is not None:
        await rt.running.stop(message_id)


async def _answer(inp: AskInput, rt: Runtime, deps: Deps, feed: _Feed) -> None:
    async def end(status: MessageStatus) -> None:
        await record.ended(rt.sessions, inp.message_id, status, deps.usage, deps.path)

    alive = asyncio.create_task(_keep_alive(rt, inp.message_id))
    try:
        result = await run_ask(inp, deps)
        # The commit point (design §9).
        await _through(record.done(rt.sessions, inp, result, deps.usage, deps.path))
        await feed.put(
            DoneEvent(
                inp.message_id,
                result.answer.source,
                deps.usage.input_tokens,
                deps.usage.output_tokens,
                list(deps.path),
                result.answer.warnings,
            )
        )
    except asyncio.CancelledError:
        await _through(end(MessageStatus.ABORTED))  # a no-op if it was committed
        raise
    except RoleError as exc:
        if rt.background and exc.unavailable is not None:
            await _through(record.discarded(rt.sessions, inp.message_id, deps.usage))
        else:
            await _through(end(MessageStatus.FAILED))
        await feed.put(ErrorEvent.from_role(exc))
    except Exception:  # a Banyan bug: the role layer turns every model failure into RoleError
        log.exception("answer %s failed", inp.message_id)
        await _through(end(MessageStatus.FAILED))
        await feed.put(ErrorEvent("internal", "the answer failed; try again"))
    finally:
        alive.cancel()
        feed.queue.put_nowait(None)


async def _through(write: Coroutine[Any, Any, object]) -> None:
    """Writes an answer's outcome to the end, then lets a cancellation through: a stop or a
    shutdown that arrives mid-write must not leave the placeholder `streaming`, or a commit half
    done (design §9)."""
    writing = asyncio.ensure_future(write)
    try:
        await asyncio.shield(writing)
    except asyncio.CancelledError:
        await writing
        raise


async def _keep_alive(rt: Runtime, message_id: uuid.UUID) -> None:
    """Touches the placeholder while the answer runs, so the stale-stream sweeper (which fails
    placeholders of processes that died) never takes a live one."""
    while True:
        await asyncio.sleep(rt.stale_s / 3)
        async with rt.sessions() as s:
            await s.execute(
                update(Message)
                .where(Message.id == message_id, Message.status == MessageStatus.STREAMING)
                .values(updated_at=utcnow())
            )
            await s.commit()


async def _placeholder(s: AsyncSession, branch_id: uuid.UUID) -> uuid.UUID:
    message = Message(
        branch_id=branch_id, role=MessageRole.ASSISTANT, status=MessageStatus.STREAMING
    )
    s.add(message)
    try:
        await s.commit()
    except IntegrityError as exc:
        await s.rollback()
        raise AnswerStreaming("an answer is already streaming on this branch") from exc
    return message.id


async def _input(
    s: AsyncSession,
    topic: Topic,
    node: Node,
    message_id: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    mode: Mode,
    question: str,
    outline_text: str = "",
    history: list[Turn] | None = None,
    explanation: str | None = None,
    allow_web: bool = True,
) -> AskInput:
    is_active = Topic.status == TopicStatus.ACTIVE
    active = (await s.execute(select(Topic.id, Topic.project_id).where(is_active))).all()
    fellows = [t for t, p in active if topic.project_id is not None and p == topic.project_id]
    return AskInput(
        topic_id=topic.id, node_id=node.id, message_id=message_id, branch_id=branch_id,
        mode=mode, question=question, topic_title=topic.title, goal=topic.goal,
        level=topic.level.value, language_name=topic.language.prompt_name,
        instructions=topic.instructions, node_title=node.title, node_summary=node.summary,
        outline=outline_text, explanation=explanation, history=history or [],
        collection=collection_name(topic.id),
        all_collections=[collection_name(t) for t, _ in active],
        project_collections=[collection_name(t) for t in fellows],
        research=[WebSource.model_validate(r) for r in topic.research_sources],
        allow_web=allow_web,
    )  # fmt: skip
