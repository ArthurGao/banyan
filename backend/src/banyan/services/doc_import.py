"""An imported document becomes a topic in one transaction (design §5.6): its sections are the
outline, each section's text the node's explanation. No model is called and no job but the
topic's collection is queued: nothing is spent until the learner asks."""

import uuid
from pathlib import PurePath

from sqlalchemy.ext.asyncio import AsyncSession

from banyan.ids import uuid7
from banyan.importing import ParsedDocument, Section
from banyan.models import (
    Branch,
    BranchKind,
    ExplainMode,
    Language,
    Level,
    Message,
    MessageRole,
    MessageStatus,
    Node,
    NodeOrigin,
    OutlineStatus,
    Source,
    Topic,
)
from banyan.services.topics import add_topic


async def import_document(
    s: AsyncSession,
    doc: ParsedDocument,
    *,
    filename: str,
    title: str | None,
    project_id: uuid.UUID | None,
) -> Topic:
    topic = await add_topic(
        s, title=title or doc.title, goal=doc.goal, level=Level.BEGINNER,
        language=Language(doc.language), instructions=None, project_id=project_id,
    )  # fmt: skip
    topic.outline_status = OutlineStatus.CONFIRMED
    topic.explain_mode = ExplainMode.MANUAL
    name = PurePath(filename).name
    path = [{"step": "import", "status": "ok", "detail": {
        "file": name, "format": doc.format, "sha256": doc.sha256, "language": doc.language,
    }}]  # fmt: skip
    provenance = f"import:{doc.format}:{name}"

    # Ids set up front (as outline.replace_outline does), so the tree is written table by table:
    # one flush for the nodes, one for their branches, the messages with the commit. There are no
    # ORM relationships to order inserts across tables.
    nodes: list[Node] = []
    branches: list[Branch] = []
    messages: list[Message] = []

    def add(sections: tuple[Section, ...], parent: Node | None, depth: int) -> None:
        for position, section in enumerate(sections):
            node = Node(
                id=uuid7(), topic_id=topic.id, parent_id=parent.id if parent else None,
                position=position, depth=depth, title=section.title, origin=NodeOrigin.OUTLINE,
            )  # fmt: skip
            nodes.append(node)
            if section.body_md:
                branch = Branch(id=uuid7(), node_id=node.id, kind=BranchKind.MAIN, title=node.title)
                branches.append(branch)
                messages.append(Message(
                    branch_id=branch.id, role=MessageRole.ASSISTANT, status=MessageStatus.DONE,
                    content_md=section.body_md, source=Source.IMPORTED, path=path,
                    provenance=provenance, citations=[],
                ))  # fmt: skip
            add(section.children, node, depth + 1)

    add(doc.sections, None, 0)
    for rows in (nodes, branches, messages):
        s.add_all(rows)
        await s.flush()
    await s.commit()
    return topic
