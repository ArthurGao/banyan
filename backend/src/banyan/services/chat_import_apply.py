"""Chat import, stage I2 (design §15, spec §5.4): apply a reviewed run. In one transaction the
proposed topics and nodes become real ones (`origin=import`), each placed segment becomes an
`imported` branch whose messages are the conversation's turns, cards of placed segments become
`pending` (skipped and unsorted ones go), and every conversation's watermark advances. A target
deleted since the review sends its segments back to review instead, and nothing is built."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from banyan.errors import Conflict
from banyan.ids import uuid7
from banyan.importing.chats import Turn, turns_hash
from banyan.models import (
    Branch,
    BranchKind,
    ExplainMode,
    ImportCard,
    ImportCardStatus,
    ImportConversation,
    ImportDraft,
    ImportDraftNode,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    JobKind,
    Level,
    Message,
    MessageRole,
    MessageStatus,
    Node,
    NodeOrigin,
    OutlineStatus,
    Source,
    Topic,
    enqueue,
)
from banyan.services import chat_import_runs, topics
from banyan.services.projects import check_project


async def request_apply(
    s: AsyncSession, run_id: uuid.UUID, *, project_id: uuid.UUID | None
) -> ImportRun:
    """Hand the reviewed run to the worker. 409 unless in review. Commits."""
    run = await chat_import_runs.locked_run(s, run_id)
    if run.status != ImportRunStatus.REVIEW:
        raise Conflict(f"import {run.id} is {run.status}; only an import in review can be applied")
    if await chat_import_runs.segmenting(s, run_id):
        raise Conflict("a retried conversation is still being segmented; build once it is done")
    await check_project(s, project_id)
    run.status = ImportRunStatus.APPLYING
    # The banners are about the last apply.
    stats = {k: v for k, v in run.stats.items() if k not in ("stale", "apply_failed")}
    run.stats = {**stats, "apply": {"project_id": str(project_id) if project_id else None}}
    await enqueue(
        s, JobKind.IMPORT_APPLY, key=f"import_apply:{run_id}:{uuid7()}",
        payload={"run_id": str(run_id)}, dedupe_key=f"import_apply:{run_id}",
    )  # fmt: skip
    await s.commit()
    return run


def _topological(nodes: list[ImportDraftNode]) -> list[ImportDraftNode]:
    """Parents before children; positions kept among siblings."""
    by_key = {n.key: n for n in nodes}
    out: list[ImportDraftNode] = []
    done: set[str] = set()

    def visit(n: ImportDraftNode) -> None:
        if n.key in done:
            return
        if n.parent_key and n.parent_key in by_key:
            visit(by_key[n.parent_key])
        done.add(n.key)
        out.append(n)

    for n in sorted(nodes, key=lambda n: (n.position, n.created_at)):
        visit(n)
    return out


async def _stale(
    s: AsyncSession, segments: list[ImportSegment], nodes: list[ImportDraftNode]
) -> int:
    """Segments whose target no longer resolves go to unsorted; the number moved. A draft node
    whose existing topic or parent node was deleted is gone already (foreign key cascade); one
    left under it by `parent_key` is deleted here, with its own subtree."""
    by_key = {n.key: n for n in nodes}
    broken = set()
    for n in _topological(nodes):
        if n.parent_key and (n.parent_key not in by_key or n.parent_key in broken):
            broken.add(n.key)
    on_node = {
        g.id: uuid.UUID((g.placement or {})["node_id"]) for g in segments if _kind(g) == "node"
    }
    targets = set(on_node.values())
    live = set(await s.scalars(select(Node.id).where(Node.id.in_(targets)))) if targets else set()
    moved = 0
    for g in segments:
        if g.id in on_node:
            gone = on_node[g.id] not in live
        else:
            key = (g.placement or {}).get("key") if _kind(g) == "draft" else None
            gone = key is not None and (key not in by_key or key in broken)
        if gone:
            g.placement = {"kind": "unsorted"}
            moved += 1
    for key in broken:
        await s.delete(by_key[key])
    return moved


def _kind(segment: ImportSegment) -> str | None:
    return (segment.placement or {}).get("kind")


async def apply_run(s: AsyncSession, run_id: uuid.UUID) -> None:
    """Build what the review decided. A no-op unless the run is `applying`. Commits."""
    run = await s.get(ImportRun, run_id, with_for_update=True)
    if run is None or run.status != ImportRunStatus.APPLYING:
        await s.commit()
        return
    segments = list(await s.scalars(
        select(ImportSegment).where(ImportSegment.run_id == run.id)
        .order_by(ImportSegment.conversation_id, ImportSegment.seq)
    ))  # fmt: skip
    nodes = list(await s.scalars(select(ImportDraftNode).where(ImportDraftNode.run_id == run.id)))
    if stale := await _stale(s, segments, nodes):
        run.status = ImportRunStatus.REVIEW
        run.stats = {**run.stats, "stale": stale}
        await s.commit()
        return
    project = (run.stats.get("apply") or {}).get("project_id")
    new_topics: dict[str, Topic] = {}
    for d in await s.scalars(
        select(ImportDraft).where(ImportDraft.run_id == run.id).order_by(ImportDraft.created_at)
    ):
        topic = await topics.add_topic(
            s, title=d.title, goal=d.goal or None, level=Level.BEGINNER, language=d.language,
            instructions=None, project_id=uuid.UUID(project) if project else None,
        )  # fmt: skip
        topic.outline_status, topic.explain_mode = OutlineStatus.CONFIRMED, ExplainMode.MANUAL
        new_topics[d.key] = topic
    built: dict[str, Node] = {}
    for n in _topological(nodes):
        topic_id = new_topics[n.draft_topic_key].id if n.draft_topic_key else n.topic_id
        parent = built[n.parent_key] if n.parent_key else (
            await s.get_one(Node, n.parent_node_id) if n.parent_node_id else None
        )  # fmt: skip
        assert topic_id is not None
        siblings = Node.parent_id == parent.id if parent else Node.parent_id.is_(None)
        last = await s.scalar(
            select(func.max(Node.position)).where(Node.topic_id == topic_id, siblings)
        )
        node = Node(
            topic_id=topic_id, parent_id=parent.id if parent else None,
            position=(last + 1) if last is not None else 0, depth=parent.depth + 1 if parent else 0,
            title=n.title, summary=n.summary or None, origin=NodeOrigin.IMPORT,
        )  # fmt: skip
        s.add(node)
        await s.flush()
        built[n.key] = node
    convs = {
        c.id: c for c in await s.scalars(
            select(ImportConversation).where(
                ImportConversation.id.in_({g.conversation_id for g in segments})
            )
        )
    } if segments else {}  # fmt: skip
    touched: dict[uuid.UUID, uuid.UUID] = {}  # node → topic
    placed: dict[uuid.UUID, Node] = {}  # segment → node
    done: dict[uuid.UUID, int] = {}  # conversation → turns covered by this run
    for g in segments:
        done[g.conversation_id] = max(done.get(g.conversation_id, 0), g.turn_to + 1)
        kind = _kind(g)
        if kind not in ("node", "draft"):
            continue
        assert g.placement is not None
        node = built[g.placement["key"]] if kind == "draft" else await s.get_one(
            Node, uuid.UUID(g.placement["node_id"])
        )  # fmt: skip
        touched[node.id] = node.topic_id
        placed[g.id] = node
        g.branch_id = await _branch(s, run, convs[g.conversation_id], g, node)
    # Cards of what was not built go; the rest wait for review under their node (I3).
    unplaced = [g.id for g in segments if g.id not in placed]
    if unplaced:
        await s.execute(delete(ImportCard).where(ImportCard.segment_id.in_(unplaced)))
    if placed:
        for card in await s.scalars(select(ImportCard).where(ImportCard.segment_id.in_(placed))):
            node = placed[card.segment_id]
            card.status, card.topic_id, card.node_id = (
                ImportCardStatus.PENDING, node.topic_id, node.id,
            )  # fmt: skip
    for node_id in touched:
        await enqueue(
            s, JobKind.NOTES_UPDATE, key=f"notes_update:import:{run.id}:{node_id}",
            payload={"node_id": str(node_id)}, dedupe_key=f"notes:{node_id}",
        )  # fmt: skip
    for conv_id, conv in convs.items():
        conv.turns_imported = max(conv.turns_imported, done[conv_id])
        conv.prefix_hash = turns_hash(_turns(conv.turns[: conv.turns_imported]))
    run.status = ImportRunStatus.DONE
    await s.commit()


def _turns(stored: list[dict[str, Any]]) -> list[Turn]:
    return [Turn(t["role"], t["content_md"], None) for t in stored]


async def _branch(
    s: AsyncSession, run: ImportRun, conv: ImportConversation, g: ImportSegment, node: Node
) -> uuid.UUID:
    """The segment as an `imported` branch: one message per turn, the learner's as questions,
    the assistant's as `imported` answers with their provenance."""
    branch = Branch(
        id=uuid7(),
        node_id=node.id,
        kind=BranchKind.IMPORTED,
        title=g.title[:300],
        import_segment_id=g.id,
    )
    s.add(branch)
    await s.flush()
    path = [{
        "step": "import", "status": "ok",
        "detail": {"provider": run.provider.value, "external_id": conv.external_id,
                   "turns": [g.turn_from, g.turn_to]},
    }]  # fmt: skip
    last: Message | None = None
    for turn in conv.turns[g.turn_from : g.turn_to + 1]:
        assistant = turn["role"] == MessageRole.ASSISTANT.value
        model = turn.get("model") or "unknown"
        last = Message(
            id=uuid7(), branch_id=branch.id, role=MessageRole(turn["role"]),
            status=MessageStatus.DONE, content_md=turn["content_md"],
            source=Source.IMPORTED if assistant else None, path=path if assistant else [],
            provenance=f"import:{run.provider.value}:{model}" if assistant else None,
            citations=[],
        )  # fmt: skip
        if turn.get("created_at"):
            last.created_at = datetime.fromisoformat(turn["created_at"])
        s.add(last)
    await s.flush()
    branch.episode_through = last.id if last else None
    return branch.id
