"""Importing a document as a topic (design §5.6, §9): a preview that writes nothing, then the
import. Both take the file again: nothing is kept between them."""

import asyncio
import uuid
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Form, Request, UploadFile, status

from banyan.api.deps import Session
from banyan.api.schemas import DocumentPreview, PreviewNode, PreviewWarning, TopicDetail
from banyan.api.v1.topics import get_topic
from banyan.errors import Unprocessable
from banyan.importing import DocumentRejected, Lang, ParsedDocument, Section, parse_document
from banyan.services import doc_import

router = APIRouter(tags=["imports"])

Language = Annotated[Lang | None, Form()]


async def _parse(request: Request, file: UploadFile, language: Lang | None) -> ParsedDocument:
    settings = request.app.state.settings
    # One byte past the limit is enough to refuse: a large upload is never read whole.
    data = await file.read(settings.import_max_bytes + 1)
    parse = partial(
        parse_document, data, file.filename or "", language=language,
        max_levels=settings.outline_max_levels, max_bytes=settings.import_max_bytes,
        max_nodes=settings.import_max_nodes,
    )  # fmt: skip
    try:
        # Parsing megabytes of HTML is CPU work: off the event loop (backend AGENTS.md rule 2).
        return await asyncio.to_thread(parse)
    except DocumentRejected as e:
        raise Unprocessable(e.reason) from e


def _nodes(sections: tuple[Section, ...]) -> list[PreviewNode]:
    return [
        PreviewNode(title=s.title, chars=len(s.body_md), children=_nodes(s.children))
        for s in sections
    ]


@router.post("/imports/document/preview")
async def preview_document(
    request: Request, file: UploadFile, language: Language = None
) -> DocumentPreview:
    doc = await _parse(request, file, language)
    return DocumentPreview(
        title=doc.title, goal=doc.goal, format=doc.format, language=doc.language,
        languages_found=list(doc.languages_found), nodes=_nodes(doc.sections),
        warnings=[PreviewWarning(kind=w.kind, count=w.count) for w in doc.warnings],
    )  # fmt: skip


@router.post("/imports/document", status_code=status.HTTP_201_CREATED)
async def import_document(
    request: Request,
    s: Session,
    file: UploadFile,
    language: Language = None,
    title: Annotated[str | None, Form(min_length=1, max_length=200)] = None,
    project_id: Annotated[uuid.UUID | None, Form()] = None,
) -> TopicDetail:
    doc = await _parse(request, file, language)
    topic = await doc_import.import_document(
        s, doc, filename=file.filename or "", title=title, project_id=project_id
    )
    return await get_topic(topic.id, s, request.app.state.settings.outline_max_levels)
