"""Chat import, stage I2 (design §15, §4): the review tables and the new enum members hold on
both dialects."""

import uuid

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import IntegrityError

from banyan.models import (
    Branch,
    BranchKind,
    ImportCard,
    ImportCardStatus,
    ImportConversation,
    ImportDraft,
    ImportDraftNode,
    ImportRun,
    ImportRunStatus,
    ImportSegment,
    Job,
    JobKind,
    Language,
    Node,
    NodeOrigin,
)
from tests.conftest import Sessions, rows
from tests.integration.chat_import_seed import seed_run, seed_topic


def _draft_node(run_id: uuid.UUID, key: str, **where: object) -> ImportDraftNode:
    return ImportDraftNode(run_id=run_id, key=key, title="Node", summary="", position=0, **where)


async def test_a_draft_node_belongs_to_exactly_one_topic_kind(db: Sessions) -> None:
    run, _ = await seed_run(db, status=ImportRunStatus.REVIEW)
    topic, _ = await seed_topic(db)
    for bad in ({"draft_topic_key": "d1", "topic_id": topic.id}, {}):
        with pytest.raises(IntegrityError):
            async with db() as s, s.begin():
                s.add(_draft_node(run.id, "e1", **bad))
    async with db() as s, s.begin():
        s.add(_draft_node(run.id, "e1", draft_topic_key="d1"))
        s.add(_draft_node(run.id, "e2", topic_id=topic.id))
    assert sorted(n.key for n in await rows(db, ImportDraftNode)) == ["e1", "e2"]


async def test_a_draft_node_has_at_most_one_parent_kind(db: Sessions) -> None:
    run, _ = await seed_run(db, status=ImportRunStatus.REVIEW)
    topic, nodes = await seed_topic(db)
    with pytest.raises(IntegrityError):
        async with db() as s, s.begin():
            s.add(
                _draft_node(
                    run.id, "e1", topic_id=topic.id, parent_key="e0", parent_node_id=nodes[0].id
                )
            )


async def _segment(db: Sessions) -> tuple[ImportRun, ImportSegment]:
    run, convs = await seed_run(db, status=ImportRunStatus.REVIEW)
    async with db() as s, s.begin():
        seg = ImportSegment(
            run_id=run.id, conversation_id=convs[0].id, seq=0, turn_from=0, turn_to=3,
            title="Ownership", summary="", learning=True, segment_failed=False, placement=None,
        )  # fmt: skip
        s.add(seg)
    return run, seg


async def test_new_enum_members_are_accepted(db: Sessions) -> None:
    _, seg = await _segment(db)
    topic, _ = await seed_topic(db)
    async with db() as s, s.begin():
        node = Node(
            topic_id=topic.id, parent_id=None, position=1, depth=0, title="Imported",
            origin=NodeOrigin.IMPORT,
        )  # fmt: skip
        s.add(node)
        await s.flush()
        s.add(
            Branch(node_id=node.id, kind=BranchKind.IMPORTED, title="x", import_segment_id=seg.id)
        )
        s.add(Job(kind=JobKind.IMPORT_GROUP, idempotency_key="import_group:x", payload={}))
        s.add(ImportCard(segment_id=seg.id, title="t", content_md="c",
                         status=ImportCardStatus.DRAFT, edited=False))  # fmt: skip
    assert [b.kind for b in await rows(db, Branch)] == [BranchKind.IMPORTED]
    with pytest.raises(IntegrityError):
        async with db() as s, s.begin():
            await s.execute(text("UPDATE nodes SET origin = 'importx'"))
    with pytest.raises(IntegrityError):
        async with db() as s, s.begin():
            await s.execute(text("UPDATE branches SET kind = 'importedx'"))
    with pytest.raises(IntegrityError):
        async with db() as s, s.begin():
            await s.execute(text("UPDATE import_cards SET status = 'drafty'"))


async def test_deleting_a_run_deletes_its_review_rows(db: Sessions) -> None:
    run, seg = await _segment(db)
    _, nodes = await seed_topic(db)
    async with db() as s, s.begin():
        s.add(ImportDraft(run_id=run.id, key="d1", title="Draft", goal="", language=Language.EN))
        s.add(_draft_node(run.id, "e1", draft_topic_key="d1"))
        s.add(ImportCard(segment_id=seg.id, title="t", content_md="c",
                         status=ImportCardStatus.DRAFT, edited=False))  # fmt: skip
        s.add(Branch(node_id=nodes[0].id, kind=BranchKind.IMPORTED, title="x",
                     import_segment_id=seg.id))  # fmt: skip
    async with db() as s, s.begin():
        await s.execute(delete(ImportRun).where(ImportRun.id == run.id))
    for model in (ImportSegment, ImportDraft, ImportDraftNode, ImportCard):
        assert await rows(db, model) == []
    assert len(await rows(db, ImportConversation)) == 1
    assert [b.import_segment_id for b in await rows(db, Branch)] == [None]


async def test_usage_rows_carry_the_import_run(db: Sessions) -> None:
    from banyan.llm import CallContext, Role, UsageCollector
    from banyan.llm.fakes import FakeLLM
    from banyan.models import UsageLog
    from banyan.pipeline.record import add_usage
    from banyan.services.compress import Compressed  # any structured output model

    run, _ = await seed_run(db)
    fake = FakeLLM({Role.IMPORT_SEGMENT: ['{"summary": "s"}']})
    usage = UsageCollector()
    await fake.client().structured(
        Role.IMPORT_SEGMENT, Compressed, instructions="i", prompt="p",
        context=CallContext(import_run_id=run.id, path_kind="import_segment"), usage=usage,
    )  # fmt: skip
    async with db() as s, s.begin():
        add_usage(s, usage)
    assert [(u.import_run_id, u.path_kind, u.ok) for u in await rows(db, UsageLog)] == [
        (run.id, "import_segment", True)
    ]


async def test_an_ungrouped_segment_has_a_sql_null_placement(db: Sessions) -> None:
    """Grouping selects `placement IS NULL`: None must not be stored as JSON `null`."""
    from sqlalchemy import func, select

    from banyan.models import ImportSegment
    from tests.integration.chat_import_seed import seed_run, seed_segments

    run, convs = await seed_run(db)
    await seed_segments(db, run, convs[0], 2)
    async with db() as s:
        ungrouped = select(func.count()).where(ImportSegment.placement.is_(None))
        assert await s.scalar(ungrouped) == 2
