"""LocalKnowledge's own behaviour (design §14): Chinese retrieval, files people can read and edit,
expiry, and failures that must stay retryable."""

import asyncio
import os
from pathlib import Path

import pytest

from banyan.knowledge import LocalKnowledge, files
from banyan.knowledge.local import INDEX_FILE
from banyan.steward import StewardRejected, StewardUnavailable
from banyan.steward.client import EpisodeMessage

USER = "owner"
POLICY = {"low": "auto", "medium": "auto"}


@pytest.fixture
async def kb(tmp_path: Path) -> LocalKnowledge:
    local = LocalKnowledge(tmp_path / "kb")
    await local.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c")
    return local


async def _add(kb: LocalKnowledge, title: str, content: str, *tags: str, key: str = "e") -> str:
    proposed = await kb.create_entry(
        "topic-a", title=title, content=content, tags=list(tags), risk_level="low",
        idempotency_key=key,
    )  # fmt: skip
    assert proposed.entry_id is not None
    return proposed.entry_id


async def _titles(kb: LocalKnowledge, query: str) -> list[str | None]:
    found = await kb.retrieve(query, user_id=USER, collections=["topic-a"], include_memory=False)
    return [item.title for item in found.items]


async def test_a_chinese_question_finds_the_entry(kb: LocalKnowledge) -> None:
    await _add(kb, "TCP 三次握手为何不是两次", "两次握手无法确认双方的收发能力。", key="1")
    await _add(kb, "布隆过滤器", "可能误判存在, 但不会漏判。", key="2")
    assert (await _titles(kb, "为什么 TCP 要三次握手？"))[0] == "TCP 三次握手为何不是两次"


async def test_a_two_character_word_still_finds_the_entry(kb: LocalKnowledge) -> None:
    await _add(kb, "TLS 握手过程", "协商密钥与证书校验。")
    assert await _titles(kb, "握手") == ["TLS 握手过程"]


async def test_a_question_without_usable_words_finds_nothing(kb: LocalKnowledge) -> None:
    await _add(kb, "Kubernetes Service", "stable virtual IP")
    assert await _titles(kb, "? !") == []


async def test_scores_are_ordered_and_within_zero_and_one(kb: LocalKnowledge) -> None:
    await _add(kb, "Kubernetes Service", "virtual IP for pods", key="1")
    await _add(kb, "Kubernetes", "an orchestrator", key="2")
    found = await kb.retrieve("kubernetes service pods", user_id=USER, collections=["topic-a"])
    scores = [item.score for item in found.items]
    assert scores == sorted(scores, reverse=True) and all(0 < s <= 1 for s in scores)
    assert found.items[0].title == "Kubernetes Service"
    assert {item.kind for item in found.items} == {"entry"}


async def test_an_expired_web_entry_is_not_retrieved(kb: LocalKnowledge) -> None:
    await _add(kb, "Old release notes", "kubernetes 1.20", "valid_to:2020-01-01", key="1")
    await _add(kb, "New release notes", "kubernetes 1.40", "valid_to:2999-01-01", key="2")
    assert await _titles(kb, "kubernetes release notes") == ["New release notes"]


async def test_the_entry_is_a_readable_markdown_file(kb: LocalKnowledge) -> None:
    entry_id = await _add(kb, "Kubernetes Service", "virtual IP\n", "node:n1", "author:ai")
    path = kb.root / "topic-a" / f"{entry_id}.md"
    doc = files.parse(path.read_text(encoding="utf-8"))
    assert doc.id == entry_id
    assert doc.meta["title"] == "Kubernetes Service"
    assert doc.meta["status"] == "active"
    assert doc.meta["tags"] == ["node:n1", "author:ai"]
    assert doc.body == "virtual IP\n"


async def test_a_candidate_is_a_file_waiting_aside(kb: LocalKnowledge) -> None:
    proposed = await kb.create_entry(
        "topic-a", title="Risky", content="unchecked claim", tags=[], risk_level="high",
        idempotency_key="h",
    )  # fmt: skip
    path = kb.root / "_candidates" / f"{proposed.candidate_id}.md"
    assert files.parse(path.read_text(encoding="utf-8")).meta["collection"] == "topic-a"


async def test_a_locked_file_makes_the_write_retryable(
    kb: LocalKnowledge, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(src: str, dst: str) -> None:
        raise PermissionError("locked by an editor")

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(StewardUnavailable):
        await _add(kb, "Kubernetes Service", "virtual IP")
    monkeypatch.undo()
    assert await _titles(kb, "kubernetes service") == []  # nothing half-written
    assert list((kb.root / "topic-a").iterdir()) == []  # no .md, no .tmp left behind


async def test_deprecating_an_unknown_entry_is_a_no_op(kb: LocalKnowledge) -> None:
    await kb.deprecate_entry("0193a1b2-0000-7000-8000-000000000000", idempotency_key="d")


async def test_a_bad_collection_name_is_rejected(kb: LocalKnowledge) -> None:
    with pytest.raises(StewardRejected) as raised:
        await kb.ensure_collection("../outside", review_policy=POLICY, idempotency_key="x")
    assert raised.value.status == 400


async def test_feedback_is_counted_once_per_key(kb: LocalKnowledge) -> None:
    entry_id = await _add(kb, "Kubernetes Service", "virtual IP")
    for key in ("f1", "f1", "f2"):
        await kb.feedback("r", entry_id, helpful=False, idempotency_key=key)
    assert await kb.feedback_counts(entry_id) == (0, 2)


# Files edited, added or deleted by hand (Task 4) ---------------------------------------------


def _fresh(root: Path) -> LocalKnowledge:
    """Another process start on the same folder, scanning on every retrieval."""
    return LocalKnowledge(root, rescan_s=0)


async def test_a_hand_edited_entry_is_found_by_its_new_words(kb: LocalKnowledge) -> None:
    entry_id = await _add(kb, "Kubernetes Service", "virtual IP")
    path = kb.root / "topic-a" / f"{entry_id}.md"
    doc = files.parse(path.read_text(encoding="utf-8"))
    path.write_text(files.render(doc.meta, "布隆过滤器 可能误判存在\n"), encoding="utf-8")
    edited = _fresh(kb.root)
    assert await _titles(edited, "布隆过滤器") == ["Kubernetes Service"]
    assert await _titles(edited, "virtual") == []


async def test_a_new_file_without_frontmatter_is_adopted_once(kb: LocalKnowledge) -> None:
    path = kb.root / "topic-a" / "notes.md"
    path.write_text("# 布隆过滤器\n可能误判存在, 但不会漏判\n", encoding="utf-8")
    first = _fresh(kb.root)
    assert await _titles(first, "布隆过滤器") == ["布隆过滤器"]
    doc = files.parse(path.read_text(encoding="utf-8"))
    assert doc.id is not None and doc.body == "# 布隆过滤器\n可能误判存在, 但不会漏判\n"
    second = _fresh(kb.root)
    found = await second.retrieve("布隆过滤器", user_id=USER, collections=["topic-a"])
    assert [item.id for item in found.items] == [doc.id]


async def test_a_broken_file_is_skipped_and_reported(kb: LocalKnowledge) -> None:
    await _add(kb, "Kubernetes Service", "virtual IP")
    (kb.root / "topic-a" / "bad.md").write_text("---\n: [\n---\nbroken\n", encoding="utf-8")
    scanned = _fresh(kb.root)
    assert await _titles(scanned, "kubernetes service") == ["Kubernetes Service"]
    assert await scanned.health() == "degraded"
    (kb.root / "topic-a" / "bad.md").unlink()
    await _titles(scanned, "kubernetes service")
    assert await scanned.health() == "ok"


async def test_a_deleted_file_leaves_the_index(kb: LocalKnowledge) -> None:
    entry_id = await _add(kb, "Kubernetes Service", "virtual IP")
    (kb.root / "topic-a" / f"{entry_id}.md").unlink()
    assert await _titles(_fresh(kb.root), "kubernetes service") == []


async def test_a_deleted_index_is_rebuilt_from_the_files(kb: LocalKnowledge) -> None:
    await _add(kb, "Kubernetes Service", "virtual IP")
    await kb.aclose()
    (kb.root / INDEX_FILE).unlink()
    assert await _titles(_fresh(kb.root), "kubernetes service") == ["Kubernetes Service"]


async def test_a_corrupt_index_is_rebuilt(kb: LocalKnowledge) -> None:
    await _add(kb, "Kubernetes Service", "virtual IP")
    await kb.aclose()
    for leftover in kb.root.glob(f"{INDEX_FILE}*"):
        leftover.unlink()
    (kb.root / INDEX_FILE).write_bytes(b"not a database at all" * 100)
    assert await _titles(_fresh(kb.root), "kubernetes service") == ["Kubernetes Service"]


async def test_scans_are_throttled(kb: LocalKnowledge) -> None:
    # The default waits rescan_s between scans: a file added by hand right after a scan is
    # picked up on a later one, not on every retrieval.
    slow = LocalKnowledge(kb.root, rescan_s=3600)
    await _titles(slow, "anything")
    (kb.root / "topic-a" / "late.md").write_text("# Kubernetes\nlate\n", encoding="utf-8")
    assert await _titles(slow, "kubernetes") == []


# Memories and cards (Task 5) -----------------------------------------------------------------


async def test_an_episode_writes_no_memory(kb: LocalKnowledge) -> None:
    # The client edition does not extract memories (spec D5): only the learner adds them.
    await kb.submit_episode(
        user_id=USER, messages=[EpisodeMessage("user", "x")], idempotency_key="e"
    )
    assert (await kb.list_memories(USER)).items == []


async def test_an_unpinned_memory_is_retrieved_when_it_matches(kb: LocalKnowledge) -> None:
    await kb.add_memory(USER, "学习时喜欢先看例子", idempotency_key="m1")
    await kb.add_memory(USER, "unrelated preference", idempotency_key="m2")
    found = await kb.retrieve("先看例子再讲原理", user_id=USER, collections=["topic-a"])
    assert [i.content for i in found.items if i.kind == "memory"] == ["学习时喜欢先看例子"]


async def test_a_memory_is_a_file(kb: LocalKnowledge) -> None:
    memory = await kb.add_memory(USER, "studies in Chinese", pinned=True, idempotency_key="m")
    doc = files.parse((kb.root / "_memory" / f"{memory.id}.md").read_text(encoding="utf-8"))
    assert (doc.meta["pinned"], doc.body) == (True, "studies in Chinese")
    await kb.delete_memory(memory.id, idempotency_key="d")
    assert not (kb.root / "_memory" / f"{memory.id}.md").exists()


async def _card(kb: LocalKnowledge) -> str:
    proposed = await kb.create_entry(
        "topic-a", title="TCP 三次握手", content="三次握手确认双方收发", tags=["node:n1"],
        risk_level="high", idempotency_key="h",
    )  # fmt: skip
    assert proposed.candidate_id is not None
    return proposed.candidate_id


async def test_an_accepted_card_becomes_knowledge(kb: LocalKnowledge) -> None:
    card = await _card(kb)
    listed = (await kb.list_candidates(USER)).items
    assert [(c.id, c.title, c.risk_level) for c in listed] == [(card, "TCP 三次握手", "high")]
    await kb.decide_candidate(card, accept=True, user_id=USER, idempotency_key="a")
    assert (await kb.list_candidates(USER)).items == []
    assert await _titles(kb, "三次握手") == ["TCP 三次握手"]
    assert (kb.root / "topic-a" / f"{card}.md").exists()
    assert not (kb.root / "_candidates" / f"{card}.md").exists()


async def test_a_rejected_card_is_gone_and_cannot_be_decided_again(kb: LocalKnowledge) -> None:
    card = await _card(kb)
    await kb.decide_candidate(card, accept=False, user_id=USER, idempotency_key="r")
    assert await _titles(kb, "三次握手") == []
    with pytest.raises(StewardRejected) as twice:
        await kb.decide_candidate(card, accept=True, user_id=USER, idempotency_key="r2")
    assert twice.value.status == 409
    with pytest.raises(StewardRejected) as unknown:
        await kb.decide_candidate(
            "0193a1b2-0000-7000-8000-000000000000", accept=True, user_id=USER, idempotency_key="x"
        )
    assert unknown.value.status == 404


async def test_pinning_a_memory_whose_file_was_broken_by_hand_is_retryable(
    kb: LocalKnowledge,
) -> None:
    # A file the learner broke is a temporary failure naming the file (503), not an error (500).
    memory = await kb.add_memory(USER, "studies in Chinese", idempotency_key="m")
    (kb.root / "_memory" / f"{memory.id}.md").write_text("---\n: [\n---\nx\n", encoding="utf-8")
    with pytest.raises(StewardUnavailable, match=f"{memory.id}.md"):
        await kb.set_memory_pinned(memory.id, True, idempotency_key="p")


# Crash windows and hand-written fields (Codex review of C2) ----------------------------------


async def test_a_retry_after_a_crash_before_the_reply_writes_once(
    kb: LocalKnowledge, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The file and the index are written, then the process dies before the key's reply is kept:
    # the worker's retry under the same key must find the entry, not write a second one.
    from banyan.knowledge.index import Index

    def crash(self: Index, key: str, value: object) -> None:
        raise OSError("the process died here")

    monkeypatch.setattr(Index, "remember", crash)
    with pytest.raises(StewardUnavailable):
        await _add(kb, "Kubernetes Service", "virtual IP", key="once")
    monkeypatch.undo()
    entry_id = await _add(kb, "Kubernetes Service", "virtual IP", key="once")
    assert [p.stem for p in (kb.root / "topic-a").glob("*.md")] == [entry_id]
    assert await _titles(_fresh(kb.root), "kubernetes service") == ["Kubernetes Service"]


async def test_an_accepted_card_left_behind_by_a_crash_does_not_come_back(
    kb: LocalKnowledge,
) -> None:
    card = await _card(kb)
    card_file = kb.root / "_candidates" / f"{card}.md"
    left_behind = card_file.read_text(encoding="utf-8")
    await kb.decide_candidate(card, accept=True, user_id=USER, idempotency_key="a")
    card_file.write_text(left_behind, encoding="utf-8")  # as if the process died before unlinking
    after = _fresh(kb.root)
    assert (await after.list_candidates(USER)).items == []
    assert await _titles(after, "三次握手") == ["TCP 三次握手"]
    assert not card_file.exists()


async def test_a_valid_to_field_written_by_hand_expires_the_entry(kb: LocalKnowledge) -> None:
    (kb.root / "topic-a" / "old.md").write_text(
        files.render({"id": "0193a1b2-0000-7000-8000-0000000000aa", "title": "Old release",
                      "status": "active", "valid_to": "2020-01-01"}, "kubernetes 1.20\n"),
        encoding="utf-8",
    )  # fmt: skip
    assert await _titles(_fresh(kb.root), "kubernetes") == []


# Final review of C2 --------------------------------------------------------------------------


async def test_a_long_note_comes_back_as_an_excerpt_within_the_budget(kb: LocalKnowledge) -> None:
    # The pipeline drops an item larger than its context budget; steward returns chunks, so a
    # long hand-written note must come back as the part around the hit, inside token_budget.
    filler = "无关的段落。" * 3000  # ~18k characters
    await _add(kb, "长笔记", filler + "布隆过滤器可能误判存在, 但不会漏判。" + filler)
    found = await kb.retrieve("布隆过滤器", user_id=USER, collections=["topic-a"],
                              include_memory=False, token_budget=500)  # fmt: skip
    (item,) = found.items
    assert len(item.content) <= 500 * 4
    assert "布隆过滤器可能误判存在" in item.content


async def test_folders_outside_topics_are_left_alone(kb: LocalKnowledge) -> None:
    drafts = kb.root / "drafts"
    drafts.mkdir()
    (drafts / "idea.md").write_text("# Kubernetes idea\nnot ready\n", encoding="utf-8")
    assert await _titles(_fresh(kb.root), "kubernetes") == []
    assert (drafts / "idea.md").read_text(encoding="utf-8") == "# Kubernetes idea\nnot ready\n"


async def test_a_note_that_cannot_be_adopted_does_not_stop_retrieval(
    kb: LocalKnowledge, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _add(kb, "Kubernetes Service", "virtual IP")
    (kb.root / "topic-a" / "locked.md").write_text("# Kubernetes notes\nmine\n", encoding="utf-8")

    def locked(src: str, dst: str) -> None:
        raise PermissionError("open in an editor")

    monkeypatch.setattr(os, "replace", locked)
    scanned = _fresh(kb.root)
    assert await _titles(scanned, "kubernetes service") == ["Kubernetes Service"]
    assert await scanned.health() == "degraded"


async def test_two_letter_words_are_searched(kb: LocalKnowledge) -> None:
    await _add(kb, "什么是 AI agent", "能自己调用工具的程序")
    assert await _titles(kb, "AI") == ["什么是 AI agent"]


async def test_japanese_is_searched(kb: LocalKnowledge) -> None:
    await _add(kb, "メモリの種類", "エピソード記憶と意味記憶")
    assert await _titles(kb, "エピソードとは") == ["メモリの種類"]


async def test_a_single_tag_written_as_text_is_one_tag(kb: LocalKnowledge) -> None:
    (kb.root / "topic-a" / "n.md").write_text(
        files.render({"id": "0193a1b2-0000-7000-8000-0000000000bb", "title": "Rust 所有权",
                      "tags": "rust"}, "每个值有唯一所有者\n"),
        encoding="utf-8",
    )  # fmt: skip
    found = await _fresh(kb.root).retrieve(
        "所有权", user_id=USER, collections=["topic-a"], tags=["rust"], include_memory=False
    )
    assert [i.title for i in found.items] == ["Rust 所有权"]


async def test_a_copied_file_with_the_same_id_is_reported_not_flipped(kb: LocalKnowledge) -> None:
    entry_id = await _add(kb, "Kubernetes Service", "virtual IP")
    original = kb.root / "topic-a" / f"{entry_id}.md"
    (kb.root / "topic-a" / "copy.md").write_text(
        original.read_text(encoding="utf-8"), encoding="utf-8"
    )
    scanned = _fresh(kb.root)
    found = await scanned.retrieve("kubernetes", user_id=USER, collections=["topic-a"])
    assert [i.id for i in found.items] == [entry_id]
    assert await scanned.health() == "degraded"


async def test_health_sees_a_broken_file_before_any_retrieval(kb: LocalKnowledge) -> None:
    (kb.root / "topic-a" / "bad.md").write_text("---\n: [\n---\n", encoding="utf-8")
    assert await _fresh(kb.root).health() == "degraded"


async def test_a_late_file_is_picked_up_after_the_throttle_window(kb: LocalKnowledge) -> None:
    quick = LocalKnowledge(kb.root, rescan_s=0.05)
    await _titles(quick, "anything")
    (kb.root / "topic-a" / "late.md").write_text("# Kubernetes\nlate\n", encoding="utf-8")
    await asyncio.sleep(0.1)
    assert await _titles(quick, "kubernetes") == ["Kubernetes"]
