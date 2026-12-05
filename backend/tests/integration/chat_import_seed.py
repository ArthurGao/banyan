"""Rows for chat import tests from stage I2 on (design §15): a run, its conversations, an existing
topic, written straight through the models. Synthetic data only."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from banyan.importing.chats import Turn, turns_hash
from banyan.models import (
    ImportCard,
    ImportCardStatus,
    ImportConversation,
    ImportDraft,
    ImportDraftNode,
    ImportProvider,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Language,
    Node,
    Topic,
)
from tests.conftest import Sessions

T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
STATS = {
    "total": 0, "new": 0, "continued": 0, "edited": 0, "unchanged": 0, "unparseable": [],
}  # fmt: skip


def turns(n: int, *, model: str | None = "gpt-4o", start: int = 0) -> list[dict[str, Any]]:
    """`n` alternating turns, user first, one minute apart, as stored on a conversation."""
    out = []
    for i in range(start, start + n):
        role = "user" if i % 2 == 0 else "assistant"
        out.append({
            "role": role,
            "content_md": f"turn {i} text",
            "created_at": (T0 + timedelta(minutes=i)).isoformat(),
            "model": model if role == "assistant" else None,
        })  # fmt: skip
    return out


def hash_of(stored: list[dict[str, Any]]) -> str:
    return turns_hash([Turn(t["role"], t["content_md"], None) for t in stored])


async def seed_run(
    db: Sessions,
    *,
    status: ImportRunStatus = ImportRunStatus.PARSED,
    conversations: int = 1,
    n_turns: int = 4,
    provider: ImportProvider = ImportProvider.CHATGPT,
    budget: int = 1_000_000,
) -> tuple[ImportRun, list[ImportConversation]]:
    """A run over `conversations` new conversations of `n_turns` turns each, all selected."""
    async with db() as s, s.begin():
        run = ImportRun(
            provider=provider, status=status, conversation_ids=[], items=[],
            token_budget=budget, estimate={"tokens": 0, "basis": "chars"}, stats=STATS,
        )  # fmt: skip
        s.add(run)
        await s.flush()
        convs = []
        for i in range(conversations):
            stored = turns(n_turns, model="gpt-4o" if provider == ImportProvider.CHATGPT else None)
            conv = ImportConversation(
                provider=provider, external_id=f"c-{uuid.uuid4().hex[:8]}", title=f"Chat {i}",
                started_at=T0, last_message_at=T0 + timedelta(minutes=n_turns, days=i),
                turns=stored, content_hash=hash_of(stored), prefix_hash=None, turns_imported=0,
                last_run_id=run.id,
            )  # fmt: skip
            s.add(conv)
            convs.append(conv)
        await s.flush()
        run.conversation_ids = [c.id for c in convs]
        run.items = [
            {"id": str(c.id), "state": "new", "pending_turns": n_turns, "pending_chars": 60}
            for c in convs
        ]
    return run, convs


async def seed_topic(
    db: Sessions, *, title: str = "Rust", depth: int = 2
) -> tuple[Topic, list[Node]]:
    """A topic with one chain of nodes `depth` deep (depth 0 … depth-1)."""
    async with db() as s, s.begin():
        topic = Topic(title=title)
        s.add(topic)
        await s.flush()
        nodes: list[Node] = []
        for d in range(depth):
            node = Node(
                topic_id=topic.id, parent_id=nodes[-1].id if nodes else None, position=0,
                depth=d, title=f"{title} level {d}",
            )  # fmt: skip
            s.add(node)
            await s.flush()
            nodes.append(node)
    return topic, nodes


async def seed_segments(
    db: Sessions,
    run: ImportRun,
    conv: ImportConversation,
    n: int,
    *,
    placement: dict[str, Any] | None = None,
    learning: bool = True,
) -> list[ImportSegment]:
    """`n` one-turn segments of `conv` in `run`, titled "Seg <seq>"."""
    async with db() as s, s.begin():
        segs = [
            ImportSegment(
                run_id=run.id,
                conversation_id=conv.id,
                seq=i,
                turn_from=i,
                turn_to=i,
                title=f"Seg {i}",
                summary=f"Summary {i}",
                learning=learning,
                segment_failed=False,
                placement=placement,
            )
            for i in range(n)
        ]
        s.add_all(segs)
    return segs


@dataclass
class Review:
    run: ImportRun
    conv: ImportConversation
    topic: Topic
    node: Node
    segments: list[ImportSegment]  # placed on: draft node e1, the existing node, skip


async def seed_review(db: Sessions, *, provider: ImportProvider = ImportProvider.CHATGPT) -> Review:
    """A run in review over one 4-turn conversation: draft topic d1 with draft node e1, an existing
    topic with one node, segments turns 0-1 → e1, turn 2 → the existing node, turn 3 → skip, one
    draft card each."""
    topic, (node,) = await seed_topic(db, depth=1)
    run, (conv,) = await seed_run(db, status=ImportRunStatus.REVIEW, provider=provider)
    async with db() as s, s.begin():
        s.add(ImportDraft(run_id=run.id, key="d1", title="Async", goal="g", language=Language.EN))
        s.add(ImportDraftNode(
            run_id=run.id, key="e1", draft_topic_key="d1", title="Loop", summary="s", position=0,
        ))  # fmt: skip
        places = [
            ((0, 1), {"kind": "draft", "key": "e1"}),
            ((2, 2), {"kind": "node", "node_id": str(node.id)}),
            ((3, 3), {"kind": "skip"}),
        ]
        segments = []
        for seq, ((start, end), placement) in enumerate(places):
            seg = ImportSegment(
                run_id=run.id, conversation_id=conv.id, seq=seq, turn_from=start, turn_to=end,
                title=f"Seg {seq}", summary="", learning=True, segment_failed=False,
                placement=placement,
            )  # fmt: skip
            s.add(seg)
            await s.flush()
            s.add(ImportCard(
                segment_id=seg.id, title=f"Card {seq}", content_md="x",
                status=ImportCardStatus.DRAFT, edited=False,
            ))  # fmt: skip
            segments.append(seg)
    return Review(run, conv, topic, node, segments)
