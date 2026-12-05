"""Chat import, stage I2 (design §15): the review of a grouped run — the proposed forest, a
segment's turns, moving segments, editing proposed topics and nodes (rename, add a child, delete:
owner decision 2026-12-05), retrying a conversation whose segmenting gave up. Every change is
refused (409) unless the run is in `review`."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from banyan.errors import Conflict, NotFound, Unprocessable
from banyan.ids import uuid7
from banyan.models import (
    Branch,
    ImportCard,
    ImportConversation,
    ImportDraft,
    ImportDraftNode,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    JobKind,
    Language,
    Node,
    Topic,
    enqueue,
)
from banyan.services import chat_import_runs, outline
from banyan.services.chat_import_group import DRAFT_LEVELS
from banyan.services.lookup import get_or_404

# A conversation without its turns, for lists and headers.
_HEADER = load_only(
    ImportConversation.provider, ImportConversation.title, ImportConversation.started_at,
    ImportConversation.last_message_at,
)  # fmt: skip


@dataclass(frozen=True)
class ReviewView:
    topics: list[tuple[Topic, list[Node]]]
    drafts: list[ImportDraft]
    draft_nodes: list[tuple[ImportDraftNode, int]]  # with its depth
    segments: list[tuple[ImportSegment, str, int]]  # with its conversation's title, card count
    failed_conversations: list[ImportConversation]
    retrying: list[ImportConversation]  # retried, being segmented again
    stale: int  # segments the last apply sent back to unsorted: their target was deleted
    apply_failed: bool  # the last apply gave up; nothing of it was built


async def _editable(s: AsyncSession, run_id: uuid.UUID) -> ImportRun:
    run = await get_or_404(s, ImportRun, run_id)
    if run.status != ImportRunStatus.REVIEW:
        raise Conflict(f"import {run.id} is {run.status}; only an import in review can be edited")
    return run


async def _draft_nodes(s: AsyncSession, run_id: uuid.UUID) -> dict[str, ImportDraftNode]:
    query = (
        select(ImportDraftNode)
        .where(ImportDraftNode.run_id == run_id)
        .order_by(ImportDraftNode.position, ImportDraftNode.created_at)
    )
    return {n.key: n for n in await s.scalars(query)}


async def _depths(s: AsyncSession, nodes: dict[str, ImportDraftNode]) -> dict[str, int]:
    """Each draft node's depth: under an existing node one more than it, under a draft node one
    more than that one's."""
    parent_ids = {n.parent_node_id for n in nodes.values() if n.parent_node_id}
    existing: dict[uuid.UUID, int] = {}
    if parent_ids:
        query = select(Node.id, Node.depth).where(Node.id.in_(parent_ids))
        existing = {node_id: depth for node_id, depth in await s.execute(query)}
    out: dict[str, int] = {}

    def depth(key: str, seen: frozenset[str] = frozenset()) -> int:
        if key in out:
            return out[key]
        n = nodes[key]
        if n.parent_key and n.parent_key in nodes and n.parent_key not in seen:
            value = depth(n.parent_key, seen | {key}) + 1
        elif n.parent_node_id:
            value = existing.get(n.parent_node_id, -1) + 1
        else:
            value = 0
        out[key] = value
        return value

    for key in nodes:
        depth(key)
    return out


async def failed_conversations(s: AsyncSession, run_id: uuid.UUID) -> list[ImportConversation]:
    return await _headers(s, await chat_import_runs.failed_conversations(s, run_id))


async def _headers(s: AsyncSession, ids: set[uuid.UUID]) -> list[ImportConversation]:
    if not ids:
        return []
    query = (
        select(ImportConversation)
        .options(_HEADER)
        .where(ImportConversation.id.in_(ids))
        .order_by(ImportConversation.last_message_at, ImportConversation.id)
    )
    return list(await s.scalars(query))


async def review_view(s: AsyncSession, run_id: uuid.UUID) -> ReviewView:
    run = await get_or_404(s, ImportRun, run_id)
    topics = []
    for topic in await s.scalars(select(Topic).order_by(Topic.created_at, Topic.id)):
        topics.append((topic, await outline.ordered_nodes(s, topic.id)))
    drafts = list(await s.scalars(
        select(ImportDraft).where(ImportDraft.run_id == run.id).order_by(ImportDraft.created_at)
    ))  # fmt: skip
    nodes = await _draft_nodes(s, run.id)
    depths = await _depths(s, nodes)
    query = (
        select(ImportSegment, ImportConversation.title)
        .join(ImportConversation, ImportConversation.id == ImportSegment.conversation_id)
        .where(ImportSegment.run_id == run.id)
        .order_by(ImportConversation.last_message_at, ImportConversation.id, ImportSegment.seq)
    )
    found = [(g, title) for g, title in await s.execute(query)]
    counts = await _card_counts(s, select(ImportSegment.id).where(ImportSegment.run_id == run.id))
    return ReviewView(
        topics=topics, drafts=drafts, draft_nodes=[(n, depths[n.key]) for n in nodes.values()],
        segments=[(g, title, counts.get(g.id, 0)) for g, title in found],
        failed_conversations=await failed_conversations(s, run.id),
        retrying=await _headers(s, await chat_import_runs.segmenting(s, run.id)),
        stale=int(run.stats.get("stale", 0)),
        apply_failed=bool(run.stats.get("apply_failed")),
    )  # fmt: skip


async def segment_text(
    s: AsyncSession, run_id: uuid.UUID, segment_id: uuid.UUID
) -> tuple[ImportSegment, list[dict[str, Any]]]:
    segment = await _segment(s, run_id, segment_id)
    conv = await s.get_one(ImportConversation, segment.conversation_id)
    return segment, conv.turns[segment.turn_from : segment.turn_to + 1]


async def _card_counts(s: AsyncSession, segment_ids: Any) -> dict[uuid.UUID, int]:
    """Cards per segment, for the segments `segment_ids` (a list or a subquery) selects."""
    query = (
        select(ImportCard.segment_id, func.count())
        .where(ImportCard.segment_id.in_(segment_ids))
        .group_by(ImportCard.segment_id)
    )
    return {segment_id: n for segment_id, n in await s.execute(query)}


async def _segment(s: AsyncSession, run_id: uuid.UUID, segment_id: uuid.UUID) -> ImportSegment:
    segment = await s.get(ImportSegment, segment_id)
    if segment is None or segment.run_id != run_id:
        raise NotFound(f"segment {segment_id} not found in import {run_id}")
    return segment


async def place_segment(
    s: AsyncSession, run_id: uuid.UUID, segment_id: uuid.UUID, placement: dict[str, Any]
) -> tuple[ImportSegment, str, int]:
    """Move a segment (the "Move to…" picker): onto an existing node, a draft node, skip or
    unsorted. 422 when the node or draft node does not exist. Commits. The segment with its
    conversation's title and its card count, as the review lists it."""
    await _editable(s, run_id)
    segment = await _segment(s, run_id, segment_id)
    if placement["kind"] == "node" and await s.get(Node, uuid.UUID(placement["node_id"])) is None:
        raise Unprocessable(f"node {placement['node_id']} does not exist")
    if placement["kind"] == "draft" and placement["key"] not in await _draft_nodes(s, run_id):
        raise Unprocessable(f"no proposed node {placement['key']} in this import")
    segment.placement = placement
    await s.commit()
    title = await s.scalar(
        select(ImportConversation.title).where(ImportConversation.id == segment.conversation_id)
    )
    cards = (await _card_counts(s, [segment.id])).get(segment.id, 0)
    return segment, title or "", cards


async def put_draft(
    s: AsyncSession, run_id: uuid.UUID, key: str, *, title: str, goal: str, language: Language
) -> ImportDraft:
    """Create or rename a proposed topic. Commits."""
    await _editable(s, run_id)
    draft = await s.scalar(
        select(ImportDraft).where(ImportDraft.run_id == run_id, ImportDraft.key == key)
    )
    if draft is None:
        draft = ImportDraft(run_id=run_id, key=key, title=title, goal=goal, language=language)
        s.add(draft)
    else:
        draft.title, draft.goal, draft.language = title, goal, language
    await s.commit()
    return draft


async def _unsort(s: AsyncSession, run_id: uuid.UUID, keys: set[str]) -> None:
    """Segments placed on the given draft nodes go back to unsorted."""
    if not keys:
        return
    for segment in await s.scalars(select(ImportSegment).where(ImportSegment.run_id == run_id)):
        placement = segment.placement or {}
        if placement.get("kind") == "draft" and placement.get("key") in keys:
            segment.placement = {"kind": "unsorted"}


def _subtree(nodes: dict[str, ImportDraftNode], roots: set[str]) -> set[str]:
    found = set(roots)
    grew = True
    while grew:
        more = {k for k, n in nodes.items() if n.parent_key in found and k not in found}
        found |= more
        grew = bool(more)
    return found


async def delete_draft(s: AsyncSession, run_id: uuid.UUID, key: str) -> None:
    """A proposed topic and its proposed nodes go; their segments go back to unsorted. Commits."""
    await _editable(s, run_id)
    draft = await s.scalar(
        select(ImportDraft).where(ImportDraft.run_id == run_id, ImportDraft.key == key)
    )
    if draft is None:
        raise NotFound(f"no proposed topic {key} in import {run_id}")
    nodes = await _draft_nodes(s, run_id)
    gone = {k for k, n in nodes.items() if n.draft_topic_key == key}
    await _unsort(s, run_id, gone)
    for k in gone:
        await s.delete(nodes[k])
    await s.delete(draft)
    await s.commit()


async def put_draft_node(
    s: AsyncSession, run_id: uuid.UUID, key: str, *, max_levels: int, title: str, summary: str,
    draft_topic_key: str | None, topic_id: uuid.UUID | None, parent_key: str | None,
    parent_node_id: uuid.UUID | None, position: int,
) -> tuple[ImportDraftNode, int]:  # fmt: skip
    """Create or update a proposed node. 422 on an unknown topic or parent, a parent in another
    topic, a parent among its own descendants, or a depth past the limit (three levels in a
    proposed topic, `max_levels` in an existing one). Commits."""
    await _editable(s, run_id)
    nodes = await _draft_nodes(s, run_id)
    if draft_topic_key is not None:
        known = await s.scalar(
            select(ImportDraft.id).where(
                ImportDraft.run_id == run_id, ImportDraft.key == draft_topic_key
            )
        )
        if known is None:
            raise Unprocessable(f"no proposed topic {draft_topic_key} in this import")
        if parent_node_id is not None:
            raise Unprocessable("an existing node cannot be the parent in a proposed topic")
        limit = DRAFT_LEVELS
    else:
        assert topic_id is not None  # the schema requires one of the two
        if await s.get(Topic, topic_id) is None:
            raise Unprocessable(f"topic {topic_id} does not exist")
        limit = max_levels
    depth = 0
    if parent_key is not None:
        parent = nodes.get(parent_key)
        if parent is None:
            raise Unprocessable(f"no proposed node {parent_key} in this import")
        if (parent.draft_topic_key, parent.topic_id) != (draft_topic_key, topic_id):
            raise Unprocessable(f"proposed node {parent_key} is in another topic")
        if key in nodes and parent_key in _subtree(nodes, {key}):
            raise Unprocessable("a node cannot move under its own descendant")
        depth = (await _depths(s, nodes))[parent_key] + 1
    elif parent_node_id is not None:
        node = await s.get(Node, parent_node_id)
        if node is None:
            raise Unprocessable(f"node {parent_node_id} does not exist")
        if node.topic_id != topic_id:
            raise Unprocessable(f"node {parent_node_id} is in another topic")
        depth = node.depth + 1
    if depth > limit - 1:
        raise Unprocessable(f"the topic is limited to {limit} levels")
    row = nodes.get(key)
    if row is None:
        row = ImportDraftNode(run_id=run_id, key=key)
        s.add(row)
    row.title, row.summary, row.position = title, summary, position
    row.draft_topic_key, row.topic_id = draft_topic_key, topic_id
    row.parent_key, row.parent_node_id = parent_key, parent_node_id
    await s.commit()
    return row, depth


async def delete_draft_node(s: AsyncSession, run_id: uuid.UUID, key: str) -> None:
    """A proposed node and everything under it go; their segments go back to unsorted. Commits."""
    await _editable(s, run_id)
    nodes = await _draft_nodes(s, run_id)
    if key not in nodes:
        raise NotFound(f"no proposed node {key} in import {run_id}")
    gone = _subtree(nodes, {key})
    await _unsort(s, run_id, gone)
    for k in gone:
        await s.delete(nodes[k])
    await s.commit()


async def retry_conversation(
    s: AsyncSession, run_id: uuid.UUID, conversation_id: uuid.UUID
) -> None:
    """Segment a failed conversation again; its new segments land in unsorted (the run is in
    review). 422 unless it is a failed conversation of the run. Commits."""
    await _editable(s, run_id)
    if conversation_id not in await chat_import_runs.failed_conversations(s, run_id):
        raise Unprocessable(f"conversation {conversation_id} did not fail in this import")
    await enqueue(
        s, JobKind.IMPORT_SEGMENT, key=f"import_segment:{run_id}:{conversation_id}:{uuid7()}",
        payload={"run_id": str(run_id), "conversation_id": str(conversation_id)},
    )  # fmt: skip
    await s.commit()


@dataclass(frozen=True)
class ImportOrigin:
    provider: str
    conversation_title: str
    started_at: datetime | None
    others: list[dict[str, Any]]  # branch_id, node_id, topic_id, title


async def import_origin(s: AsyncSession, branch: Branch) -> ImportOrigin | None:
    """The chat an imported branch was cut from, and the other branches cut from it (any run)."""
    if branch.import_segment_id is None:
        return None
    segment = await s.get(ImportSegment, branch.import_segment_id)
    if segment is None:
        return None
    conv = await s.get_one(ImportConversation, segment.conversation_id, options=[_HEADER])
    query = (
        select(Branch.id, Branch.node_id, Node.topic_id, Branch.title)
        .join(ImportSegment, ImportSegment.branch_id == Branch.id)
        .join(Node, Node.id == Branch.node_id)
        .where(ImportSegment.conversation_id == conv.id, Branch.id != branch.id)
        .order_by(ImportSegment.turn_from)
    )
    others = [
        {"branch_id": b, "node_id": n, "topic_id": tp, "title": title}
        for b, n, tp, title in await s.execute(query)
    ]
    return ImportOrigin(conv.provider.value, conv.title, conv.started_at, others)
