"""Chat import, stage I2 (design §15): the review API — the proposed forest, a segment's turns,
moving segments, editing drafts, retrying a failed conversation."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from banyan.models import (
    ImportCard,
    ImportCardStatus,
    ImportDraft,
    ImportDraftNode,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Job,
    JobKind,
    JobStatus,
    Language,
    enqueue,
)
from tests.conftest import API_TOKEN, Sessions, client_for, rows
from tests.integration.chat_import_seed import seed_run, seed_segments, seed_topic


@pytest.fixture
async def chats(migrated_url: str) -> AsyncIterator[httpx.AsyncClient]:
    settings = {"chat_import_enabled": True}
    async with client_for(migrated_url, token=API_TOKEN, settings=settings) as client:
        yield client


async def in_review(db: Sessions, **seed: Any) -> tuple[ImportRun, Any]:
    run, convs = await seed_run(db, status=ImportRunStatus.REVIEW, **seed)
    async with db() as s, s.begin():
        s.add(ImportDraft(run_id=run.id, key="d1", title="Async", goal="g", language=Language.EN))
        s.add(ImportDraftNode(
            run_id=run.id, key="e1", draft_topic_key="d1", title="Loop", summary="", position=0,
        ))  # fmt: skip
    return run, convs


def url(run: ImportRun, rest: str = "") -> str:
    return f"/v1/imports/chats/{run.id}{rest}"


async def test_review_lists_the_forest_and_placements(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    topic, nodes = await seed_topic(db)
    run, convs = await in_review(db, conversations=2)
    segs = await seed_segments(db, run, convs[0], 2, placement={"kind": "draft", "key": "e1"})
    async with db() as s, s.begin():
        (await s.get_one(ImportSegment, segs[1].id)).placement = {
            "kind": "node", "node_id": str(nodes[1].id),
        }  # fmt: skip
        s.add(ImportCard(
            segment_id=segs[0].id, title="c", content_md="x", status=ImportCardStatus.DRAFT,
            edited=False,
        ))  # fmt: skip
        await enqueue(
            s, JobKind.IMPORT_SEGMENT, key=f"import_segment:{run.id}:{convs[1].id}",
            payload={"run_id": str(run.id), "conversation_id": str(convs[1].id)},
        )  # fmt: skip
    async with db() as s, s.begin():
        for j in await rows(db, Job):
            (await s.get_one(Job, j.id)).status = JobStatus.DEAD
    response = await chats.get(url(run, "/review"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(t["id"], [n["title"] for n in t["nodes"]]) for t in body["topics"]] == [
        (str(topic.id), ["Rust level 0", "Rust level 1"])
    ]
    assert [(d["key"], d["title"]) for d in body["drafts"]] == [("d1", "Async")]
    assert [(n["key"], n["draft_topic_key"], n["depth"]) for n in body["draft_nodes"]] == [
        ("e1", "d1", 0)
    ]
    assert [
        (g["title"], g["placement"], g["card_count"], g["turns"]) for g in body["segments"]
    ] == [
        ("Seg 0", {"kind": "draft", "key": "e1"}, 1, [0, 0]),
        ("Seg 1", {"kind": "node", "node_id": str(nodes[1].id)}, 0, [1, 1]),
    ]
    assert body["segments"][0]["conversation_title"] == "Chat 0"
    assert body["failed_conversations"] == [{"id": str(convs[1].id), "title": "Chat 1"}]


async def test_segment_preview_returns_only_its_turns(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, convs = await in_review(db)
    async with db() as s, s.begin():
        seg = ImportSegment(
            run_id=run.id, conversation_id=convs[0].id, seq=0, turn_from=1, turn_to=2,
            title="Mid", summary="", learning=True, segment_failed=False, placement=None,
        )  # fmt: skip
        s.add(seg)
    body = (await chats.get(url(run, f"/segments/{seg.id}"))).json()
    assert body["title"] == "Mid"
    assert [(t["role"], t["content_md"]) for t in body["turns"]] == [
        ("assistant", "turn 1 text"),
        ("user", "turn 2 text"),
    ]


async def test_placing_a_segment_validates_the_target(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    _, nodes = await seed_topic(db)
    run, convs = await in_review(db)
    (seg,) = await seed_segments(db, run, convs[0], 1, placement={"kind": "unsorted"})
    target = url(run, f"/segments/{seg.id}")
    on_node = {"kind": "node", "node_id": str(nodes[0].id)}
    assert (await chats.patch(target, json=on_node)).status_code == 200
    assert (await chats.patch(target, json={"kind": "draft", "key": "e1"})).status_code == 200
    assert [g.placement for g in await rows(db, ImportSegment)] == [{"kind": "draft", "key": "e1"}]
    missing = {"kind": "node", "node_id": str(uuid.uuid4())}
    assert (await chats.patch(target, json=missing)).status_code == 422
    assert (await chats.patch(target, json={"kind": "draft", "key": "e9"})).status_code == 422
    async with db() as s, s.begin():
        (await s.get_one(ImportRun, run.id)).status = ImportRunStatus.DONE
    assert (await chats.patch(target, json={"kind": "skip"})).status_code == 409


async def test_deleting_a_draft_sends_its_segments_to_unsorted(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, convs = await in_review(db)
    await seed_segments(db, run, convs[0], 2, placement={"kind": "draft", "key": "e1"})
    put = await chats.put(url(run, "/draft-nodes/e2"), json={
        "title": "Child", "summary": "", "draft_topic_key": "d1", "parent_key": "e1", "position": 0,
    })  # fmt: skip
    assert put.status_code == 200, put.text
    assert (await chats.delete(url(run, "/drafts/d1"))).status_code == 204
    assert await rows(db, ImportDraft) == []
    assert await rows(db, ImportDraftNode) == []
    assert [g.placement for g in await rows(db, ImportSegment)] == [{"kind": "unsorted"}] * 2


async def test_deleting_a_draft_node_takes_its_descendants(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, convs = await in_review(db)
    (seg,) = await seed_segments(db, run, convs[0], 1, placement={"kind": "draft", "key": "e2"})
    body = {"title": "Child", "summary": "", "draft_topic_key": "d1", "parent_key": "e1"}
    assert (await chats.put(url(run, "/draft-nodes/e2"), json=body)).status_code == 200
    assert (await chats.delete(url(run, "/draft-nodes/e1"))).status_code == 204
    assert await rows(db, ImportDraftNode) == []
    assert [g.placement for g in await rows(db, ImportSegment)] == [{"kind": "unsorted"}]
    assert seg.id


async def test_draft_node_depth_is_limited(chats: httpx.AsyncClient, db: Sessions) -> None:
    topic, nodes = await seed_topic(db, depth=3)  # depth 0..2, the default limit is 3 levels
    run, _ = await in_review(db)
    for key, parent in (("e2", "e1"), ("e3", "e2")):
        body = {"title": key, "summary": "", "draft_topic_key": "d1", "parent_key": parent}
        assert (await chats.put(url(run, f"/draft-nodes/{key}"), json=body)).status_code == 200
    fourth = {"title": "x", "summary": "", "draft_topic_key": "d1", "parent_key": "e3"}
    assert (await chats.put(url(run, "/draft-nodes/e4"), json=fourth)).status_code == 422
    under = {
        "title": "x",
        "summary": "",
        "topic_id": str(topic.id),
        "parent_node_id": str(nodes[2].id),
    }
    assert (await chats.put(url(run, "/draft-nodes/e5"), json=under)).status_code == 422
    ok = {
        "title": "x",
        "summary": "",
        "topic_id": str(topic.id),
        "parent_node_id": str(nodes[1].id),
    }
    assert (await chats.put(url(run, "/draft-nodes/e6"), json=ok)).status_code == 200
    elsewhere = {"title": "x", "summary": "", "topic_id": str(topic.id), "parent_key": "e1"}
    assert (await chats.put(url(run, "/draft-nodes/e7"), json=elsewhere)).status_code == 422
    unknown = {"title": "x", "summary": "", "draft_topic_key": "d9"}
    assert (await chats.put(url(run, "/draft-nodes/e8"), json=unknown)).status_code == 422


async def test_retry_a_failed_conversation_enqueues_a_fresh_job(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    run, convs = await in_review(db, conversations=2)
    async with db() as s, s.begin():
        for c in convs:
            await enqueue(
                s, JobKind.IMPORT_SEGMENT, key=f"import_segment:{run.id}:{c.id}",
                payload={"run_id": str(run.id), "conversation_id": str(c.id)},
            )  # fmt: skip
    async with db() as s, s.begin():
        for j in await rows(db, Job):
            if j.payload["conversation_id"] == str(convs[0].id):
                (await s.get_one(Job, j.id)).status = JobStatus.DEAD
            else:
                (await s.get_one(Job, j.id)).status = JobStatus.DONE
    response = await chats.post(url(run, f"/conversations/{convs[0].id}/retry"))
    assert response.status_code == 202, response.text
    fresh = [j for j in await rows(db, Job) if j.status == JobStatus.PENDING]
    assert len(fresh) == 1
    assert fresh[0].idempotency_key.startswith(f"import_segment:{run.id}:{convs[0].id}:")
    not_failed = await chats.post(url(run, f"/conversations/{convs[1].id}/retry"))
    assert not_failed.status_code == 422


async def test_draft_keys_are_checked(chats: httpx.AsyncClient, db: Sessions) -> None:
    run, _ = await in_review(db)
    body = {"title": "New", "goal": "", "language": "zh"}
    assert (await chats.put(url(run, "/drafts/d2"), json=body)).status_code == 200
    assert (await chats.put(url(run, "/drafts/Bad%20Key"), json=body)).status_code == 422
    assert sorted(d.key for d in await rows(db, ImportDraft)) == ["d1", "d2"]


async def test_a_retry_is_shown_and_blocks_the_build_until_it_lands(
    chats: httpx.AsyncClient, db: Sessions
) -> None:
    """While a retried conversation is being segmented: it is listed as retrying (not failed),
    it cannot be retried again, and the run cannot be built (its turns would be skipped)."""
    run, convs = await in_review(db, conversations=1)
    async with db() as s, s.begin():
        await enqueue(
            s, JobKind.IMPORT_SEGMENT, key=f"import_segment:{run.id}:{convs[0].id}",
            payload={"run_id": str(run.id), "conversation_id": str(convs[0].id)},
        )  # fmt: skip
    async with db() as s, s.begin():
        (await s.get_one(Job, (await rows(db, Job))[0].id)).status = JobStatus.DEAD
    assert (await chats.post(url(run, f"/conversations/{convs[0].id}/retry"))).status_code == 202
    review = (await chats.get(url(run, "/review"))).json()
    assert ([c["id"] for c in review["retrying"]], review["failed_conversations"]) == (
        [str(convs[0].id)], [],
    )  # fmt: skip
    again = await chats.post(url(run, f"/conversations/{convs[0].id}/retry"))
    assert again.status_code == 422
    build = await chats.post(url(run, "/apply"), json={})
    assert build.status_code == 409, build.text
