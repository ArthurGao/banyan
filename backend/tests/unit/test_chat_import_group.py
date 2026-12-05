"""Chat import grouping (design §15): the model's labels and new refs are mapped back to ids by
code; unknown labels are unsorted, never errors. Pure, no model."""

import itertools
import uuid
from collections.abc import Callable

from banyan.services.chat_import_group import (
    Anchor,
    Grouping,
    Labels,
    NewNode,
    NewTopic,
    Place,
    resolve,
)

from banyan.models import Language

TOPIC = uuid.uuid4()
N1, N2, N3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
G1, G2, G3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def labels() -> Labels:
    """T1 with N1 (depth 0) > N2 (depth 1) > N3 (depth 2); one earlier draft D1 with E1."""
    return Labels(
        segments={"G1": G1, "G2": G2, "G3": G3},
        topics={"T1": TOPIC},
        drafts={"D1": "d1"},
        anchors={
            "N1": Anchor(("node", str(N1)), ("topic", str(TOPIC)), None, 0),
            "N2": Anchor(("node", str(N2)), ("topic", str(TOPIC)), "N1", 1),
            "N3": Anchor(("node", str(N3)), ("topic", str(TOPIC)), "N2", 2),
            "E1": Anchor(("draft", "e1"), ("draft", "d1"), None, 0),
        },
    )


def keys() -> Callable[[str], str]:
    counters = {"d": itertools.count(2), "e": itertools.count(2)}
    return lambda prefix: f"{prefix}{next(counters[prefix])}"


def node(ref: str, *, parent: str | None = None, topic: str | None = None) -> NewNode:
    return NewNode(ref=ref, title=ref.upper(), parent=parent, topic=topic)


def test_resolve_maps_labels_and_new_refs() -> None:
    grouping = Grouping(
        new_topics=[NewTopic(ref="x", title="Async", goal="g", language=Language.EN)],
        new_nodes=[node("y", topic="x"), node("z", parent="N1"), node("w", parent="E1")],
        placements=[Place(segment="G1", target="y"), Place(segment="G2", target="z"),
                    Place(segment="G3", target="N1")],
    )  # fmt: skip
    got = resolve(grouping, labels(), next_key=keys(), max_levels=3)
    assert [(d.key, d.title, d.language) for d in got.drafts] == [("d2", "Async", Language.EN)]
    assert [(n.key, n.title, n.topic, n.parent, n.depth) for n in got.draft_nodes] == [
        ("e2", "Y", ("draft", "d2"), None, 0),
        ("e3", "Z", ("topic", str(TOPIC)), ("node", str(N1)), 1),
        ("e4", "W", ("draft", "d1"), ("draft", "e1"), 1),
    ]
    assert got.placements == {
        G1: {"kind": "draft", "key": "e2"},
        G2: {"kind": "draft", "key": "e3"},
        G3: {"kind": "node", "node_id": str(N1)},
    }


def test_resolve_first_placement_wins_and_unknown_labels_are_unsorted() -> None:
    grouping = Grouping(
        placements=[Place(segment="G1", target="N1"), Place(segment="G1", target="skip"),
                    Place(segment="G2", target="N99"), Place(segment="G9", target="N1")],
    )  # fmt: skip
    got = resolve(grouping, labels(), next_key=keys(), max_levels=3)
    assert got.placements == {
        G1: {"kind": "node", "node_id": str(N1)},
        G2: {"kind": "unsorted"},
        G3: {"kind": "unsorted"},  # not placed at all
    }
    skipped = resolve(
        Grouping(placements=[Place(segment="G1", target="skip")]), labels(), next_key=keys(),
        max_levels=3,
    )  # fmt: skip
    assert skipped.placements[G1] == {"kind": "skip"}


def test_resolve_clamps_depth() -> None:
    # Under N3 (depth 2) with three levels allowed: re-parented to N2, at depth 2.
    deep = Grouping(
        new_nodes=[node("a", parent="N3")], placements=[Place(segment="G1", target="a")]
    )
    got = resolve(deep, labels(), next_key=keys(), max_levels=3)
    assert [(n.parent, n.depth) for n in got.draft_nodes] == [(("node", str(N2)), 2)]
    four = resolve(deep, labels(), next_key=keys(), max_levels=4)
    assert [(n.parent, n.depth) for n in four.draft_nodes] == [(("node", str(N3)), 3)]
    # A four-deep chain in a draft topic: the fourth goes up to the third's parent.
    chain = Grouping(
        new_topics=[NewTopic(ref="t", title="T", language=Language.EN)],
        new_nodes=[node("a", topic="t"), node("b", parent="a"), node("c", parent="b"),
                   node("d", parent="c")],
        placements=[],
    )  # fmt: skip
    got = resolve(chain, labels(), next_key=keys(), max_levels=4)
    assert [(n.title, n.depth, n.parent) for n in got.draft_nodes] == [
        ("A", 0, None),
        ("B", 1, ("draft", "e2")),
        ("C", 2, ("draft", "e3")),
        ("D", 2, ("draft", "e3")),
    ]


def test_resolve_drops_a_node_with_no_topic() -> None:
    grouping = Grouping(
        new_nodes=[node("lost"), node("orphan", parent="nowhere")],
        placements=[Place(segment="G1", target="lost"), Place(segment="G2", target="orphan")],
    )
    got = resolve(grouping, labels(), next_key=keys(), max_levels=3)
    assert got.draft_nodes == []
    assert got.drafts == []
    assert got.placements[G1] == {"kind": "unsorted"}
    assert got.placements[G2] == {"kind": "unsorted"}


def test_a_proposed_topic_without_nodes_is_dropped() -> None:
    grouping = Grouping(
        new_topics=[NewTopic(ref="x", title="Empty", language=Language.EN)], placements=[]
    )
    assert resolve(grouping, labels(), next_key=keys(), max_levels=3).drafts == []
