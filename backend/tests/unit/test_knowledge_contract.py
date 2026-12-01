"""What Banyan relies on from a knowledge backend, run on both implementations of the StewardClient
Protocol: FakeSteward (the server edition's stand-in, itself checked against steward by
tests/contract/) and LocalKnowledge (the client edition, design §14). Only behaviour both promise is
compared here; each one's own edges are tested next to it."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from banyan.knowledge import LocalKnowledge
from banyan.steward import FakeSteward, StewardClient, StewardRejected
from banyan.steward.client import EpisodeMessage, MemoryEditor

USER = "owner"
POLICY = {"low": "auto", "medium": "auto"}


@pytest.fixture(params=["fake", "local"])
async def kb(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[StewardClient]:
    if request.param == "fake":
        yield FakeSteward()
        return
    local = LocalKnowledge(tmp_path / "kb")
    yield local
    await local.aclose()


async def _entry(kb: StewardClient, collection: str, key: str, **fields: object) -> str | None:
    values: dict[str, object] = {
        "title": "Kubernetes Service",
        "content": "A Service gives a stable virtual IP to a changing set of pods.",
        "tags": ["node:n1"],
        "risk_level": "low",
    } | fields
    proposed = await kb.create_entry(collection, idempotency_key=key, **values)  # type: ignore[arg-type]
    return proposed.entry_id


async def _titles(kb: StewardClient, query: str, **scope: object) -> list[str | None]:
    found = await kb.retrieve(query, user_id=USER, include_memory=False, **scope)  # type: ignore[arg-type]
    return [item.title for item in found.items]


async def test_an_entry_is_retrieved_from_its_collection_only(kb: StewardClient) -> None:
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    await kb.ensure_collection("topic-b", review_policy=POLICY, idempotency_key="c2")
    await _entry(kb, a, "e1")
    assert await _titles(kb, "kubernetes service", collections=["topic-a"]) == [
        "Kubernetes Service"
    ]
    assert await _titles(kb, "kubernetes service", collections=["topic-b"]) == []
    assert await _titles(kb, "kubernetes service", collections=["topic-unknown"]) == []


async def test_tags_are_all_required(kb: StewardClient) -> None:
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    await _entry(kb, a, "e1", tags=["node:n1", "author:ai"])
    query = "kubernetes service"
    assert await _titles(kb, query, collections=["topic-a"], tags=["node:n1"]) != []
    assert await _titles(kb, query, collections=["topic-a"], tags=["node:n1", "author:ai"]) != []
    assert await _titles(kb, query, collections=["topic-a"], tags=["node:n1", "node:n2"]) == []


async def test_a_deprecated_entry_is_not_retrieved(kb: StewardClient) -> None:
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    entry_id = await _entry(kb, a, "e1")
    assert entry_id is not None
    await kb.deprecate_entry(entry_id, idempotency_key="d1")
    assert await _titles(kb, "kubernetes service", collections=["topic-a"]) == []


async def test_high_risk_waits_as_a_candidate(kb: StewardClient) -> None:
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    proposed = await kb.create_entry(
        a, title="Kubernetes Service", content="stable virtual IP for pods", tags=[],
        risk_level="high", idempotency_key="e1",
    )  # fmt: skip
    assert proposed.entry_id is None and proposed.candidate_id is not None
    assert await _titles(kb, "kubernetes service", collections=["topic-a"]) == []


async def test_a_replayed_key_writes_once(kb: StewardClient) -> None:
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    first = await _entry(kb, a, "same")
    again = await _entry(kb, a, "same", title="Something else entirely")
    assert first is not None and again == first
    assert await _titles(kb, "kubernetes service", collections=["topic-a"]) == [
        "Kubernetes Service"
    ]


async def test_top_k_limits_the_items(kb: StewardClient) -> None:
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    for i in range(3):
        await _entry(kb, a, f"e{i}", title=f"Kubernetes Service {i}")
    assert len(await _titles(kb, "kubernetes service", collections=["topic-a"], top_k=2)) == 2


# Memories (Task 5): what the memory page and retrieval rely on ---------------------------------


async def test_memories_are_listed_newest_first_and_paged(kb: StewardClient) -> None:
    assert isinstance(kb, MemoryEditor)
    for text in ("first", "second", "third"):
        await kb.add_memory(USER, text, idempotency_key=f"m-{text}")
    page = await kb.list_memories(USER, limit=2)
    assert [m.content for m in page.items] == ["third", "second"]
    assert page.next_cursor == page.items[-1].id
    rest = await kb.list_memories(USER, cursor=page.next_cursor, limit=2)
    assert [m.content for m in rest.items] == ["first"] and rest.next_cursor is None


async def test_a_pinned_memory_comes_first_in_retrieval(kb: StewardClient) -> None:
    assert isinstance(kb, MemoryEditor)
    await kb.add_memory(USER, "prefers examples before theory", idempotency_key="m1")
    pinned = await kb.add_memory(USER, "studies in Chinese", idempotency_key="m2")
    assert (await kb.set_memory_pinned(pinned.id, True, idempotency_key="p")).pinned is True
    found = await kb.retrieve("anything at all", user_id=USER)
    memories = [item for item in found.items if item.kind == "memory"]
    assert memories[0].content == "studies in Chinese"
    without = await kb.retrieve("anything at all", user_id=USER, include_memory=False)
    assert [item for item in without.items if item.kind == "memory"] == []


async def test_deleting_a_memory_twice_is_a_conflict(kb: StewardClient) -> None:
    assert isinstance(kb, MemoryEditor)
    memory = await kb.add_memory(USER, "prefers examples", idempotency_key="m1")
    await kb.delete_memory(memory.id, idempotency_key="d1")
    assert (await kb.list_memories(USER)).items == []
    with pytest.raises(StewardRejected) as twice:
        await kb.delete_memory(memory.id, idempotency_key="d2")
    assert twice.value.status == 409
    with pytest.raises(StewardRejected) as unknown:
        await kb.delete_memory("0193a1b2-0000-7000-8000-000000000000", idempotency_key="d3")
    assert unknown.value.status == 404


async def test_an_episode_is_accepted_and_replayed(kb: StewardClient) -> None:
    messages = [EpisodeMessage("user", "why three handshakes"), EpisodeMessage("assistant", "…")]
    first = await kb.submit_episode(user_id=USER, messages=messages, idempotency_key="ep")
    assert await kb.submit_episode(user_id=USER, messages=messages, idempotency_key="ep") == first
