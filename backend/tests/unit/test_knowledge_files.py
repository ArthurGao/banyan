"""Knowledge files: YAML frontmatter + Markdown body, written atomically (design §14)."""

import os
from pathlib import Path

import pytest

from banyan.knowledge import files


def test_round_trip_keeps_unicode_and_order() -> None:
    text = files.render({"id": "a", "title": "三次握手", "tags": ["node:1"]}, "正文\n")
    assert text.startswith("---\nid: a\ntitle: 三次握手\n")  # readable, not \\u escapes
    doc = files.parse(text)
    assert (doc.id, doc.meta["title"], doc.meta["tags"], doc.body) == (
        "a", "三次握手", ["node:1"], "正文\n",
    )  # fmt: skip


def test_a_file_without_frontmatter_is_all_body() -> None:
    doc = files.parse("# 布隆过滤器\n可能误判存在\n")
    assert (doc.id, doc.meta, doc.body) == (None, {}, "# 布隆过滤器\n可能误判存在\n")


def test_frontmatter_that_is_not_a_mapping_is_a_bad_file() -> None:
    with pytest.raises(files.BadFile):
        files.parse("---\n- a\n- b\n---\nbody")


def test_unparseable_frontmatter_is_a_bad_file() -> None:
    with pytest.raises(files.BadFile):
        files.parse("---\n: [\n---\nbody")


def test_an_unclosed_frontmatter_is_a_bad_file() -> None:
    with pytest.raises(files.BadFile):
        files.parse("---\nid: a\nbody without a closing line")


def test_write_atomic_retries_a_locked_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "e.md"
    target.write_text("old", encoding="utf-8")
    real = os.replace
    failures = iter([PermissionError("locked"), PermissionError("locked")])

    def flaky(src: str, dst: str) -> None:
        error = next(failures, None)
        if error is not None:
            raise error
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    files.write_atomic(target, "new", pause_s=0)
    assert target.read_text(encoding="utf-8") == "new"


def test_write_atomic_gives_up_and_leaves_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "e.md"
    target.write_text("old", encoding="utf-8")

    def locked(src: str, dst: str) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(OSError):
        files.write_atomic(target, "new", pause_s=0)
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["e.md"]  # no temporary file left behind
