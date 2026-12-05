"""Chat import segmenting (design §15): the coverage rule, chunking long conversations and merging
a segment continued across chunks. Pure functions, no model."""

import pytest
from pydantic import ValidationError

from banyan.services.chat_import_segment import Segment, SegmentCard, chunks, merge, segments_model


def _reply(*spans: tuple[int, int]) -> dict[str, object]:
    return {
        "segments": [
            {"turns": list(span), "title": "t", "summary": "s", "learning": True} for span in spans
        ]
    }


def test_segments_must_cover_every_turn_once() -> None:
    model = segments_model(4)
    assert [s.turns for s in model.model_validate(_reply((1, 2), (3, 4))).segments] == [
        (1, 2),
        (3, 4),
    ]
    for bad in ([(1, 2), (4, 4)], [(1, 3), (3, 4)], [(2, 4)], [(1, 5)], [(2, 1), (3, 4)], []):
        with pytest.raises(ValidationError):
            model.model_validate(_reply(*bad))


def test_chunks_break_at_turn_boundaries() -> None:
    assert chunks([10, 10, 10], max_chars=25) == [range(0, 2), range(2, 3)]
    assert chunks([10, 10, 10], max_chars=100) == [range(0, 3)]


def test_a_turn_longer_than_the_chunk_is_its_own_chunk() -> None:
    assert chunks([5, 100, 5], max_chars=20) == [range(0, 1), range(1, 2), range(2, 3)]
    assert chunks([100], max_chars=20) == [range(0, 1)]


def _seg(start: int, end: int, cards: int, *, cont: bool = False) -> Segment:
    return Segment(
        turn_from=start, turn_to=end, title=f"{start}-{end}", summary="", learning=True,
        cards=[SegmentCard(title=f"c{start}.{i}", content_md="x") for i in range(cards)],
        continues_previous=cont,
    )  # fmt: skip


def test_merge_folds_a_continuing_segment() -> None:
    merged = merge([_seg(0, 1, 0), _seg(2, 3, 1)], [_seg(4, 6, 1, cont=True), _seg(7, 7, 0)])
    assert [(s.turn_from, s.turn_to, s.title, len(s.cards)) for s in merged] == [
        (0, 1, "0-1", 0),
        (2, 6, "2-3", 2),
        (7, 7, "7-7", 0),
    ]
    separate = merge([_seg(0, 3, 0)], [_seg(4, 6, 0)])
    assert [(s.turn_from, s.turn_to) for s in separate] == [(0, 3), (4, 6)]
    assert [(s.turn_from, s.turn_to) for s in merge([], [_seg(0, 2, 0, cont=True)])] == [(0, 2)]
