"""Headings to an outline tree, shared by both formats (doc-import spec §5.2)."""

import pytest

from banyan.importing import DocumentRejected, Section
from banyan.importing.tree import Heading, build_tree


def h(level: int, title: str, body: str = "") -> Heading:
    return Heading(level=level, title=title, body_md=body)


def titles(sections: tuple[Section, ...]) -> list[str]:
    return [s.title for s in sections]


def test_single_h1_is_title() -> None:
    title, sections, folded = build_tree(
        [h(1, "T"), h(2, "A", "a"), h(3, "A1", "a1"), h(2, "B")], max_levels=3, max_nodes=200
    )
    assert title == "T"
    assert titles(sections) == ["A", "B"]
    assert titles(sections[0].children) == ["A1"]
    assert sections[0].body_md == "a"
    assert sections[0].children[0].body_md == "a1"
    assert folded == 0


def test_multiple_h1_become_nodes() -> None:
    title, sections, _ = build_tree([h(1, "X"), h(2, "x1"), h(1, "Y")], max_levels=3, max_nodes=200)
    assert title is None
    assert titles(sections) == ["X", "Y"]
    assert titles(sections[0].children) == ["x1"]


def test_no_h1_starts_at_shallowest_level() -> None:
    title, sections, _ = build_tree([h(2, "A"), h(3, "A1"), h(2, "B")], max_levels=3, max_nodes=200)
    assert title is None
    assert titles(sections) == ["A", "B"]
    assert titles(sections[0].children) == ["A1"]


def test_skipped_level() -> None:
    _, sections, _ = build_tree([h(1, "T"), h(2, "A"), h(4, "x")], max_levels=3, max_nodes=200)
    assert titles(sections[0].children) == ["x"]


def test_deeper_than_max_folded() -> None:
    headings = [h(1, "T"), h(2, "L1"), h(3, "L2"), h(4, "L3", "three"), h(5, "Deep", "deep text")]
    _, sections, folded = build_tree(headings, max_levels=3, max_nodes=200)
    third = sections[0].children[0].children[0]
    assert third.title == "L3"
    assert third.children == ()
    assert third.body_md == "three\n\n**Deep**\n\ndeep text"
    assert folded == 1


def test_four_levels_allowed_when_configured() -> None:
    headings = [h(1, "T"), h(2, "L1"), h(3, "L2"), h(4, "L3"), h(5, "L4")]
    _, sections, folded = build_tree(headings, max_levels=4, max_nodes=200)
    assert sections[0].children[0].children[0].children[0].title == "L4"
    assert folded == 0


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("2.1 三条架构规则", "三条架构规则"),
        ("1 它是什么", "它是什么"),
        ("12. Glossary", "Glossary"),
        ("2024 年回顾", "2024 年回顾"),
        ("3D printing", "3D printing"),
    ],
)
def test_numbering_stripped(raw: str, clean: str) -> None:
    _, sections, _ = build_tree([h(2, raw)], max_levels=3, max_nodes=200)
    assert sections[0].title == clean


def test_empty_heading_title_gets_placeholder() -> None:
    _, sections, _ = build_tree([h(2, "2.1"), h(2, "  ")], max_levels=3, max_nodes=200)
    assert titles(sections) == ["(untitled)", "(untitled)"]


def test_long_titles_cut_to_column_length() -> None:
    title, sections, _ = build_tree([h(1, "t" * 250), h(2, "n" * 350)], max_levels=3, max_nodes=200)
    assert title is not None and len(title) == 200
    assert len(sections[0].title) == 300


def test_too_many_nodes_rejected() -> None:
    with pytest.raises(DocumentRejected, match="200"):
        build_tree([h(2, f"n{i}") for i in range(201)], max_levels=3, max_nodes=200)


def test_no_headings_rejected() -> None:
    with pytest.raises(DocumentRejected):
        build_tree([], max_levels=3, max_nodes=200)


def test_only_h1_rejected() -> None:
    with pytest.raises(DocumentRejected):
        build_tree([h(1, "Only a title", "text")], max_levels=3, max_nodes=200)
