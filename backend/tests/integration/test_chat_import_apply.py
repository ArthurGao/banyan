"""Chat import, stage I2 (design §15, spec §5.4): applying a reviewed run builds topics, nodes,
imported branches and their messages in one transaction, advances the watermarks, and builds
nothing twice; a target deleted since the review sends its segments back to review."""

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import delete

from banyan.importing.chats import Turn, turns_hash
from banyan.models import (
    Branch,
    BranchKind,
    ExplainMode,
    ImportCard,
    ImportCardStatus,
    ImportConversation,
    ImportDraftNode,
    ImportProvider,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Job,
    JobKind,
    Message,
    Node,
    NodeOrigin,
    OutlineStatus,
    Project,
    Topic,
)
from banyan.services import chat_import_apply
from tests.conftest import API_TOKEN, Sessions, client_for, rows
from tests.integration.chat_import_seed import Review, seed_review


@pytest.fixture
async def chats(migrated_url: str) -> AsyncIterator[httpx.AsyncClient]:
    settings = {"chat_import_enabled": True}
    async with client_for(migrated_url, token=API_TOKEN, settings=settings) as client:
        yield client


async def apply(db: Sessions, review: Review, body: dict[str, Any] | None = None,
                chats: httpx.AsyncClient | None = None) -> None:  # fmt: skip
    if chats is not None:
        response = await chats.post(f"/v1/imports/chats/{review.run.id}/apply", json=body or {})
        assert response.status_code == 202, response.text
        assert response.json()["status"] == "applying"
    else:
        async with db() as s:
            await chat_import_apply.request_apply(s, review.run.id, project_id=None)
    async with db() as s:
        await chat_import_apply.apply_run(s, review.run.id)


def as_turns(stored: list[dict[str, Any]]) -> list[Turn]:
    return [Turn(t["role"], t["content_md"], None) for t in stored]


async def test_apply_builds_the_trees(chats: httpx.AsyncClient, db: Sessions) -> None:
    review = await seed_review(db)
    async with db() as s, s.begin():
        project = Project(title="Imports")
        s.add(project)
    await apply(db, review, {"project_id": str(project.id)}, chats)
    new = [t for t in await rows(db, Topic) if t.id != review.topic.id]
    assert [(t.title, t.outline_status, t.explain_mode, t.project_id) for t in new] == [
        ("Async", OutlineStatus.CONFIRMED, ExplainMode.MANUAL, project.id)
    ]
    imported = [n for n in await rows(db, Node) if n.origin == NodeOrigin.IMPORT]
    assert [(n.topic_id, n.title, n.depth, n.parent_id) for n in imported] == [
        (new[0].id, "Loop", 0, None)
    ]
    branches = sorted(await rows(db, Branch), key=lambda b: b.title)
    assert [(b.kind, b.title, b.node_id) for b in branches] == [
        (BranchKind.IMPORTED, "Seg 0", imported[0].id),
        (BranchKind.IMPORTED, "Seg 1", review.node.id),
    ]
    messages = sorted(await rows(db, Message), key=lambda m: m.created_at)
    assert [(m.branch_id, m.role.value, m.content_md, m.source) for m in messages] == [
        (branches[0].id, "user", "turn 0 text", None),
        (branches[0].id, "assistant", "turn 1 text", "imported"),
        (branches[1].id, "user", "turn 2 text", None),
    ]
    answer = messages[1]
    assert answer.provenance == "import:chatgpt:gpt-4o"
    assert answer.citations == []
    assert answer.path == [{
        "step": "import", "status": "ok",
        "detail": {"provider": "chatgpt", "external_id": review.conv.external_id, "turns": [0, 1]},
    }]  # fmt: skip
    assert answer.created_at == datetime.fromisoformat(review.conv.turns[1]["created_at"])
    assert [b.episode_through for b in branches] == [messages[1].id, messages[2].id]
    assert {s.branch_id for s in await rows(db, ImportSegment) if s.seq < 2} == {
        b.id for b in branches
    }
    jobs = [j for j in await rows(db, Job) if j.kind != JobKind.IMPORT_APPLY]
    assert sorted(j.kind for j in jobs) == [
        JobKind.COLLECTION_ENSURE, JobKind.NOTES_UPDATE, JobKind.NOTES_UPDATE,
    ]  # fmt: skip
    assert {j.payload["node_id"] for j in jobs if j.kind == JobKind.NOTES_UPDATE} == {
        str(imported[0].id), str(review.node.id),
    }  # fmt: skip
    cards = sorted(await rows(db, ImportCard), key=lambda c: c.title)
    assert [(c.title, c.status, c.topic_id, c.node_id) for c in cards] == [
        ("Card 0", ImportCardStatus.PENDING, new[0].id, imported[0].id),
        ("Card 1", ImportCardStatus.PENDING, review.topic.id, review.node.id),
    ]
    (conv,) = await rows(db, ImportConversation)
    assert (conv.turns_imported, conv.prefix_hash) == (4, turns_hash(as_turns(conv.turns)))
    (run,) = await rows(db, ImportRun)
    assert (run.status, run.finished) == (ImportRunStatus.DONE, True)


async def test_a_claude_answer_without_a_model_is_unknown(db: Sessions) -> None:
    review = await seed_review(db, provider=ImportProvider.CLAUDE)
    await apply(db, review)
    answers = [m for m in await rows(db, Message) if m.role.value == "assistant"]
    assert [m.provenance for m in answers] == ["import:claude:unknown"]


async def test_apply_twice_builds_nothing_twice(chats: httpx.AsyncClient, db: Sessions) -> None:
    review = await seed_review(db)
    await apply(db, review)
    counts = [len(await rows(db, m)) for m in (Topic, Node, Branch, Message, Job, ImportCard)]
    async with db() as s:
        await chat_import_apply.apply_run(s, review.run.id)
    response = await chats.post(f"/v1/imports/chats/{review.run.id}/apply", json={})
    assert response.status_code == 409
    again = [len(await rows(db, m)) for m in (Topic, Node, Branch, Message, Job, ImportCard)]
    assert again == counts


@pytest.mark.parametrize("deleted", ["node", "node-under-draft", "topic"])
async def test_a_deleted_target_sends_its_segments_back_to_review(
    chats: httpx.AsyncClient, db: Sessions, deleted: str
) -> None:
    review = await seed_review(db)
    seg = review.segments[1]
    if deleted != "node":  # on a draft node under the existing node, with a draft child
        async with db() as s, s.begin():
            s.add(ImportDraftNode(
                run_id=review.run.id, key="e2", topic_id=review.topic.id,
                parent_node_id=review.node.id, title="Under", summary="", position=0,
            ))  # fmt: skip
            (await s.get_one(ImportSegment, seg.id)).placement = {"kind": "draft", "key": "e2"}
            s.add(ImportDraftNode(
                run_id=review.run.id, key="e3", topic_id=review.topic.id, parent_key="e2",
                title="Below", summary="", position=0,
            ))  # fmt: skip
    async with db() as s:
        await chat_import_apply.request_apply(s, review.run.id, project_id=None)
    async with db() as s, s.begin():
        target = Topic if deleted == "topic" else Node
        target_id = review.topic.id if deleted == "topic" else review.node.id
        await s.execute(delete(target).where(target.id == target_id))
    async with db() as s:
        await chat_import_apply.apply_run(s, review.run.id)
    assert [t.id for t in await rows(db, Topic) if t.id != review.topic.id] == []
    assert await rows(db, Branch) == []
    assert await rows(db, Message) == []
    placements = {g.id: g.placement for g in await rows(db, ImportSegment)}
    assert placements[seg.id] == {"kind": "unsorted"}
    assert placements[review.segments[0].id] == {"kind": "draft", "key": "e1"}
    assert [n.key for n in await rows(db, ImportDraftNode)] == ["e1"]
    (run,) = await rows(db, ImportRun)
    assert (run.status, run.stats["stale"]) == (ImportRunStatus.REVIEW, 1)
    assert (await chats.get(f"/v1/imports/chats/{review.run.id}/review")).json()["stale"] == 1
    async with db() as s:  # a new apply clears the count
        await chat_import_apply.request_apply(s, review.run.id, project_id=None)
    assert (await rows(db, ImportRun))[0].stats.get("stale") is None


async def test_skipped_turns_still_advance_the_watermark(db: Sessions) -> None:
    review = await seed_review(db)
    async with db() as s, s.begin():
        for g in review.segments:
            (await s.get_one(ImportSegment, g.id)).placement = {"kind": "skip"}
    await apply(db, review)
    (conv,) = await rows(db, ImportConversation)
    assert (conv.turns_imported, conv.prefix_hash) == (4, turns_hash(as_turns(conv.turns)))
    assert await rows(db, Branch) == []
    assert await rows(db, ImportCard) == []


async def test_imported_branches_are_listed_and_count_as_questions(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    from banyan.services import learning_state

    review = await seed_review(db)
    await apply(db, review)
    body = (await chats.get(f"/v1/topics/{review.topic.id}")).json()
    assert [(b["kind"], b["title"]) for b in body["branches"]] == [("imported", "Seg 1")]
    async with db() as s:
        state = await learning_state.describe(s, review.node.id)
    assert "questions asked on this node: 1" in state


async def test_branch_import_origin(chats: httpx.AsyncClient, db: Sessions) -> None:
    """An imported branch names its conversation and links to the other branches cut from it."""
    review = await seed_review(db)
    await apply(db, review)
    by_title = {b.title: b for b in await rows(db, Branch)}
    first, second = by_title["Seg 0"], by_title["Seg 1"]
    body = (await chats.get(f"/v1/branches/{first.id}")).json()
    assert body["import_origin"] == {
        "provider": "chatgpt",
        "conversation_title": "Chat 0",
        "started_at": "2026-11-01T09:00:00Z",  # T0
        "others": [{
            "branch_id": str(second.id), "node_id": str(review.node.id),
            "topic_id": str(review.topic.id), "title": "Seg 1",
        }],
    }  # fmt: skip
    question = (
        await chats.post(f"/v1/nodes/{review.node.id}/branches", json={"title": "Q"})
    ).json()
    assert (await chats.get(f"/v1/branches/{question['id']}")).json()["import_origin"] is None
