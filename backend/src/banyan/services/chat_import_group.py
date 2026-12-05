"""Chat import, stage I2 (design §15): place the run's segments into the learner's forest through
`import.group`, in batches; each batch sees the topics and nodes proposed by the earlier ones.

The model sees labels only — segments `G…`, topics `T…`, nodes `N…`, proposed topics `D…` and
nodes `E…` — and invents refs for what it proposes; `resolve` maps all of them back in code. An
unknown label is "unsorted", never an error; an invalid reply (twice) leaves its batch unsorted."""

import math
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import count
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from banyan.config import Settings
from banyan.llm import CallContext, Role, RoleClient, RoleError, UsageCollector
from banyan.models import (
    ImportConversation,
    ImportDraft,
    ImportDraftNode,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Language,
    Topic,
)
from banyan.pipeline.record import add_usage, save_usage
from banyan.pipeline.sources import SourceText, Wrapper
from banyan.prompts import render
from banyan.services import chat_import_runs, outline
from banyan.services.chat_imports import OUTPUT_PER_BATCH, estimate_tokens

DRAFT_LEVELS = 3  # a proposed topic's outline, as outline.generate's

# -- the model's answer ----------------------------------------------------------------------------


class NewTopic(BaseModel):
    ref: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=500)
    language: Language


class NewNode(BaseModel):
    ref: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=500)
    parent: str | None = None
    topic: str | None = None


class Place(BaseModel):
    segment: str
    target: str  # a node label (N…, E…), a new node's ref, or "skip"


class Grouping(BaseModel):
    new_topics: list[NewTopic] = Field(default_factory=list)
    new_nodes: list[NewNode] = Field(default_factory=list)
    placements: list[Place]


# -- labels and their resolution ---------------------------------------------------------------

Ident = tuple[Literal["node", "draft"], str]  # an existing node id / a draft node key
TopicRef = tuple[Literal["topic", "draft"], str]  # an existing topic id / a draft topic key


@dataclass(frozen=True)
class Anchor:
    """A place a segment or a new node can hang from: an existing node or a draft node."""

    ident: Ident
    topic: TopicRef
    parent: str | None  # the parent's label, None at the top level
    depth: int


@dataclass
class Labels:
    segments: dict[str, uuid.UUID]
    topics: dict[str, uuid.UUID]
    drafts: dict[str, str]  # D… → draft key
    anchors: dict[str, Anchor]  # N…, E… (and, while resolving, new refs)


@dataclass(frozen=True)
class NewDraft:
    key: str
    title: str
    goal: str
    language: Language


@dataclass(frozen=True)
class NewDraftNode:
    key: str
    title: str
    summary: str
    topic: TopicRef
    parent: Ident | None
    depth: int


@dataclass
class Resolved:
    drafts: list[NewDraft] = field(default_factory=list)
    draft_nodes: list[NewDraftNode] = field(default_factory=list)
    placements: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)


def _clamp(anchors: dict[str, Anchor], parent: str | None, limit: int) -> tuple[str | None, int]:
    """The deepest allowed parent at or above `parent` for a node of a topic `limit` levels deep."""
    while parent is not None and anchors[parent].depth + 1 > limit - 1:
        parent = anchors[parent].parent
    return parent, (anchors[parent].depth + 1 if parent is not None else 0)


def resolve(
    grouping: Grouping, labels: Labels, *, next_key: Callable[[str], str], max_levels: int
) -> Resolved:
    """Map the model's labels and refs back to ids and keys (pure)."""
    out = Resolved()
    anchors = dict(labels.anchors)
    new_topics: dict[str, NewDraft] = {}
    for t in grouping.new_topics:
        if t.ref not in new_topics and t.ref not in labels.topics and t.ref not in labels.drafts:
            new_topics[t.ref] = NewDraft(next_key("d"), t.title, t.goal, t.language)

    def topic_of(label: str | None) -> TopicRef | None:
        if label in labels.topics:
            return ("topic", str(labels.topics[label]))
        if label in labels.drafts:
            return ("draft", labels.drafts[label])
        if label in new_topics:
            return ("draft", new_topics[label].key)
        return None

    pending = list(grouping.new_nodes)
    progress = True
    while pending and progress:  # a new node may hang from another new node, in any order
        progress, waiting = False, []
        for n in pending:
            if n.ref in anchors:
                continue  # a repeated ref: the first one stands
            if n.parent is not None:
                if n.parent not in anchors:
                    waiting.append(n)
                    continue
                topic = anchors[n.parent].topic
            else:
                found = topic_of(n.topic)
                if found is None:
                    continue  # nowhere to go: dropped, its segments unsorted
                topic = found
            limit = DRAFT_LEVELS if topic[0] == "draft" else max_levels
            parent, depth = _clamp(anchors, n.parent, limit)
            key = next_key("e")
            anchors[n.ref] = Anchor(("draft", key), topic, parent, depth)
            out.draft_nodes.append(
                NewDraftNode(
                    key,
                    n.title,
                    n.summary,
                    topic,
                    anchors[parent].ident if parent is not None else None,
                    depth,
                )
            )
            progress = True
        pending = waiting
    used = {n.topic[1] for n in out.draft_nodes if n.topic[0] == "draft"}
    out.drafts = [d for d in new_topics.values() if d.key in used]
    for p in grouping.placements:
        segment = labels.segments.get(p.segment)
        if segment is None or segment in out.placements:
            continue  # unknown, or placed already: the first placement wins
        if p.target == "skip":
            out.placements[segment] = {"kind": "skip"}
        elif (anchor := anchors.get(p.target)) is None:
            out.placements[segment] = {"kind": "unsorted"}
        elif anchor.ident[0] == "node":
            out.placements[segment] = {"kind": "node", "node_id": anchor.ident[1]}
        else:
            out.placements[segment] = {"kind": "draft", "key": anchor.ident[1]}
    for segment in labels.segments.values():
        out.placements.setdefault(segment, {"kind": "unsorted"})
    return out


# -- the job ------------------------------------------------------------------------------------


@dataclass
class _Forest:
    labels: Labels
    text: str
    draft_keys: list[str]  # the run's proposed topics and nodes, for new keys
    node_keys: list[str]


async def _forest(s: AsyncSession, run_id: uuid.UUID, batch: list[ImportSegment]) -> _Forest:
    labels = Labels(segments={}, topics={}, drafts={}, anchors={})
    lines: list[str] = []
    node_labels: dict[uuid.UUID, str] = {}
    topics = await s.scalars(select(Topic).order_by(Topic.created_at, Topic.id))
    for t_i, existing in enumerate(topics, 1):
        t_label = f"T{t_i}"
        labels.topics[t_label] = existing.id
        lines.append(f"{t_label} {existing.title}")
        for node in await outline.ordered_nodes(s, existing.id):
            n_label = node_labels[node.id] = f"N{len(node_labels) + 1}"
            parent = node_labels.get(node.parent_id) if node.parent_id else None
            labels.anchors[n_label] = Anchor(
                ("node", str(node.id)), ("topic", str(existing.id)), parent, node.depth
            )
            lines.append(f"{'  ' * (node.depth + 1)}{n_label} {node.title}")
    drafts = list(await s.scalars(
        select(ImportDraft).where(ImportDraft.run_id == run_id).order_by(ImportDraft.created_at)
    ))  # fmt: skip
    draft_labels = {d.key: f"D{i}" for i, d in enumerate(drafts, 1)}
    for d in drafts:
        labels.drafts[draft_labels[d.key]] = d.key
        lines.append(f"{draft_labels[d.key]} {d.title} (proposed)")
    nodes = list(await s.scalars(
        select(ImportDraftNode).where(ImportDraftNode.run_id == run_id)
        .order_by(ImportDraftNode.position, ImportDraftNode.created_at)
    ))  # fmt: skip
    e_labels = {n.key: f"E{i}" for i, n in enumerate(nodes, 1)}
    for n in nodes:  # parents come first: positions are given in creation order
        parent = (
            e_labels.get(n.parent_key) if n.parent_key
            else node_labels.get(n.parent_node_id) if n.parent_node_id else None
        )  # fmt: skip
        topic: TopicRef = (
            ("draft", n.draft_topic_key) if n.draft_topic_key else ("topic", str(n.topic_id))
        )
        depth = labels.anchors[parent].depth + 1 if parent in labels.anchors else 0
        labels.anchors[e_labels[n.key]] = Anchor(("draft", n.key), topic, parent, depth)
        where = parent or (
            draft_labels.get(n.draft_topic_key or "")
            or next((k for k, v in labels.topics.items() if v == n.topic_id), "?")
        )
        lines.append(f"  {e_labels[n.key]} {n.title} (under {where})")
    for i, seg in enumerate(batch, 1):
        labels.segments[f"G{i}"] = seg.id
    return _Forest(labels, "\n".join(lines), [d.key for d in drafts], [n.key for n in nodes])


def _keys(existing: list[str], prefix: str) -> Iterator[int]:
    taken = [int(k[1:]) for k in existing if k.startswith(prefix) and k[1:].isdigit()]
    return count(max(taken, default=0) + 1)


def _key_maker(draft_keys: list[str], node_keys: list[str]) -> Callable[[str], str]:
    """New draft keys (`d…`) and draft node keys (`e…`), after the run's existing ones."""
    counters = {"d": _keys(draft_keys, "d"), "e": _keys(node_keys, "e")}
    return lambda prefix: f"{prefix}{next(counters[prefix])}"


async def group_run(
    sessions: async_sessionmaker[AsyncSession], llm: RoleClient, settings: Settings,
    *, run_id: uuid.UUID,
) -> Literal["done", "wait"]:  # fmt: skip
    """Place every learning segment not placed yet, batch by batch; then the run is in review.
    `wait`: held or out of budget. A retry starts from the segments still unplaced."""
    while True:
        async with sessions() as s:
            batch, remaining, titles = await _next_batch(
                s, run_id, settings.chat_import_group_batch
            )
            run = await s.get_one(ImportRun, run_id)
            groups = dict(run.stats.get("groups", {"done": 0}))
            if not batch:
                held = run.status in (ImportRunStatus.PAUSED, ImportRunStatus.BUDGET_EXHAUSTED)
                if run.status == ImportRunStatus.GROUPING:
                    run.status = ImportRunStatus.REVIEW
                await s.commit()
                return "wait" if held else "done"  # a held run reaches review on its resume
            groups["total"] = groups["done"] + math.ceil(
                remaining / settings.chat_import_group_batch
            )
            run.stats = {**run.stats, "groups": groups}
            await s.commit()
            forest = await _forest(s, run_id, batch)
            wrapper = Wrapper()
            segments = wrapper.wrap(
                SourceText(
                    label, "imported", f"{seg.title} — {seg.summary} (chat: {titles[seg.id]})"
                )
                for label, seg in zip(forest.labels.segments, batch, strict=True)
            )
            chars = len(forest.text) + len(segments)
            need = estimate_tokens(chars, OUTPUT_PER_BATCH)
            admission = await chat_import_runs.admit(s, run_id, need)
        if admission == "over":
            return "done"
        if admission == "wait":
            return "wait"
        prompt = render(
            "import_group", forest=forest.text, segments=segments, sources_rule=wrapper.rule
        )
        usage = UsageCollector()
        try:
            grouping = await llm.structured(
                Role.IMPORT_GROUP, Grouping, instructions=prompt.instructions, prompt=prompt.prompt,
                context=CallContext(import_run_id=run_id, path_kind="import_group"), usage=usage,
            )  # fmt: skip
        except RoleError as exc:
            if exc.kind != "validation":
                await save_usage(sessions, usage)
                raise
            grouping = Grouping(placements=[])  # every segment of the batch unsorted
        resolved = resolve(
            grouping, forest.labels, next_key=_key_maker(forest.draft_keys, forest.node_keys),
            max_levels=settings.outline_max_levels,
        )  # fmt: skip
        await _write(sessions, run_id, resolved, usage, len(forest.node_keys))


async def _next_batch(
    s: AsyncSession, run_id: uuid.UUID, size: int
) -> tuple[list[ImportSegment], int, dict[uuid.UUID, str]]:
    unplaced = (ImportSegment.run_id == run_id, ImportSegment.placement.is_(None))
    query = (
        select(ImportSegment, ImportConversation.title)
        .join(ImportConversation, ImportConversation.id == ImportSegment.conversation_id)
        .where(*unplaced)
        .order_by(ImportConversation.last_message_at, ImportConversation.id, ImportSegment.seq)
        .limit(size)
    )
    found = [(g, t) for g, t in await s.execute(query)]
    remaining = await s.scalar(select(func.count()).select_from(ImportSegment).where(*unplaced))
    return [g for g, _ in found], remaining or 0, {g.id: t for g, t in found}


async def _write(
    sessions: async_sessionmaker[AsyncSession], run_id: uuid.UUID, resolved: Resolved,
    usage: UsageCollector, positions: int,
) -> None:  # fmt: skip
    async with sessions() as s:
        s.add_all(
            ImportDraft(
                run_id=run_id, key=d.key, title=d.title[:300], goal=d.goal, language=d.language
            )
            for d in resolved.drafts
        )
        s.add_all(
            ImportDraftNode(
                run_id=run_id,
                key=n.key,
                title=n.title[:300],
                summary=n.summary,
                draft_topic_key=n.topic[1] if n.topic[0] == "draft" else None,
                topic_id=uuid.UUID(n.topic[1]) if n.topic[0] == "topic" else None,
                parent_key=n.parent[1] if n.parent and n.parent[0] == "draft" else None,
                parent_node_id=uuid.UUID(n.parent[1])
                if n.parent and n.parent[0] == "node"
                else None,
                position=positions + i,
            )
            for i, n in enumerate(resolved.draft_nodes)
        )
        for seg in await s.scalars(
            select(ImportSegment).where(ImportSegment.id.in_(list(resolved.placements)))
        ):
            seg.placement = resolved.placements[seg.id]
        run = await s.get_one(ImportRun, run_id)
        groups = dict(run.stats.get("groups", {}))
        groups["done"] = int(groups.get("done", 0)) + 1
        run.stats = {**run.stats, "groups": groups}
        add_usage(s, usage)
        await s.commit()
