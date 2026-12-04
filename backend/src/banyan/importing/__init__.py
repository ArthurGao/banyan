"""Import a document as an outline (design §5.6, doc-import spec): bytes in, `ParsedDocument` out.
Pure functions: nothing here touches the database or calls a model."""

import hashlib
from pathlib import PurePath

from banyan.importing.html import decode, parse_html
from banyan.importing.markdown import parse_markdown, replace_images
from banyan.importing.model import (
    IMAGE_LABEL,
    DocumentRejected,
    Format,
    ImportWarning,
    Lang,
    ParsedDocument,
    Section,
    WarningKind,
    detect_language,
)
from banyan.importing.tree import TOPIC_TITLE_MAX, Heading, build_tree, clean_title

__all__ = [
    "DocumentRejected",
    "Lang",
    "ParsedDocument",
    "Section",
    "parse_document",
]

_FORMATS: dict[str, Format] = {".html": "html", ".htm": "html", ".md": "md", ".markdown": "md"}
GOAL_MAX = 2000  # TopicCreate.goal


def parse_document(
    data: bytes,
    filename: str,
    *,
    language: Lang | None,
    max_levels: int,
    max_bytes: int,
    max_nodes: int,
) -> ParsedDocument:
    if len(data) > max_bytes:
        raise DocumentRejected(f"the file is larger than {max_bytes} bytes")
    path = PurePath(filename)
    fmt = _FORMATS.get(path.suffix.lower())
    if fmt is None:
        raise DocumentRejected(
            f"{path.suffix or 'this file type'} cannot be imported:"
            " use .html, .htm, .md or .markdown"
        )
    counts: dict[WarningKind, int] = {}
    languages_found: tuple[Lang, ...] = ()
    if fmt == "md":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise DocumentRejected("the file is not UTF-8 text") from e
        language = language or detect_language(text)
        text, counts["image"] = replace_images(text, IMAGE_LABEL[language])
        named, goal, headings = parse_markdown(text)  # named: the front matter's title
    else:
        page = parse_html(decode(data), language=language)
        # <img> became placeholders while converting; text that reads as image syntax goes too.
        markdown, _ = replace_images(page.markdown, IMAGE_LABEL[page.language])
        _, _, headings = parse_markdown(markdown)
        named, goal = page.title, page.goal or ""  # named: the <title> element
        language, languages_found = page.language, page.languages_found
        counts.update(page.counts)
    h1, sections, counts["deep_heading"] = build_tree(
        headings, max_levels=max_levels, max_nodes=max_nodes
    )
    if fmt == "md" and h1 is not None:
        goal = "\n\n".join(p for p in (goal, _h1_body(headings)) if p)
    named = clean_title(named, TOPIC_TITLE_MAX) if named else None
    # A Markdown front matter title wins over the h1; an HTML h1 wins over <title>.
    title = (named or h1) if fmt == "md" else (h1 or named)
    return ParsedDocument(
        title=title or path.stem[:TOPIC_TITLE_MAX],
        goal=_plain(goal)[:GOAL_MAX] or None,
        format=fmt,
        language=language or detect_language(" ".join(_all_text(sections))),
        languages_found=languages_found,
        sections=sections,
        warnings=tuple(
            ImportWarning(k, counts[k])
            for k in ("deep_heading", "image", "mermaid")
            if counts.get(k)
        ),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def _h1_body(headings: list[Heading]) -> str:
    return next(h.body_md for h in headings if h.level == 1)


def _plain(text: str) -> str:
    return " ".join(text.split())


def _all_text(sections: tuple[Section, ...]) -> list[str]:
    out: list[str] = []
    for s in sections:
        out += [s.title, s.body_md, *_all_text(s.children)]
    return out
