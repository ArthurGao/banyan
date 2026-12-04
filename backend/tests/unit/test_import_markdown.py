"""A Markdown document parsed into an outline (doc-import spec §5.1, §5.5)."""

import hashlib

import pytest

from banyan.importing import DocumentRejected, ParsedDocument, parse_document

LIMITS = {"max_levels": 3, "max_bytes": 5_242_880, "max_nodes": 200}


def md(text: str, filename: str = "notes.md", **kw: object) -> ParsedDocument:
    return parse_document(text.encode(), filename, language=None, **{**LIMITS, **kw})  # type: ignore[arg-type]


DOC = """# T

intro para

## A

text a

```py
# not a heading
```

## B
"""


def test_md_tree_and_bodies() -> None:
    doc = md(DOC)
    assert doc.format == "md"
    assert doc.title == "T"
    assert doc.goal == "intro para"
    assert [s.title for s in doc.sections] == ["A", "B"]
    assert doc.sections[0].body_md == "text a\n\n```py\n# not a heading\n```"
    assert doc.sections[1].body_md == ""
    assert doc.sha256 == hashlib.sha256(DOC.encode()).hexdigest()
    assert doc.warnings == ()


def test_front_matter_title_wins() -> None:
    doc = md("---\ntitle: FM\ntags: [x]\n---\n# H\n## A\nbody\n")
    assert doc.title == "FM"
    assert [s.title for s in doc.sections] == ["A"]
    assert "tags" not in doc.sections[0].body_md


def test_title_falls_back_to_file_name() -> None:
    doc = md("## A\n\nx\n## B\n", filename="My Guide.markdown")
    assert doc.title == "My Guide"


def test_setext_heading() -> None:
    doc = md("Title\n=====\n\nSub\n---\n\nbody\n")
    assert doc.title == "Title"
    assert [s.title for s in doc.sections] == ["Sub"]
    assert doc.sections[0].body_md == "body"


def test_deep_heading_warning() -> None:
    doc = md("# T\n## a\n### b\n#### c\n##### d\ntext\n")
    assert [(w.kind, w.count) for w in doc.warnings] == [("deep_heading", 1)]


def test_undecodable_rejected() -> None:
    with pytest.raises(DocumentRejected):
        parse_document(b"\xff\xfe\x00\xd8", "x.md", language=None, **LIMITS)


def test_extension_rejected() -> None:
    with pytest.raises(DocumentRejected, match="pdf"):
        parse_document(b"# x\n## y\n", "x.pdf", language=None, **LIMITS)


def test_too_large_rejected() -> None:
    with pytest.raises(DocumentRejected):
        md(DOC, max_bytes=10)


def test_language_detected() -> None:
    assert md("# 标题\n## 第一节\n这是一段中文说明讲解治理层\n").language == "zh"
    assert md("# Title\n## One\nAn English paragraph.\n").language == "en"
    assert md("# Title\n## One\nAn English paragraph.\n").languages_found == ()


def test_images_become_placeholders_outside_code() -> None:
    # An image would make the browser fetch its URL when the node opens (Codex P2, 2026-12-05).
    doc = md(
        '# T\n## A\n\nsee ![tracker](https://example.com/pixel.png "t") and ![ref][logo]\n\n'
        "[logo]: https://example.com/logo.png\n\n"
        "```md\n![kept](https://example.com/in-code.png)\n```\n\n`![inline](x.png)`\n"
    )
    body = doc.sections[0].body_md
    assert "[image: tracker]" in body
    assert "[image: ref]" in body
    assert "![tracker]" not in body and "![ref]" not in body
    assert "![kept](https://example.com/in-code.png)" in body
    assert "`![inline](x.png)`" in body
    assert [(w.kind, w.count) for w in doc.warnings] == [("image", 2)]


def test_long_line_of_backticks_parses_in_linear_time() -> None:
    import time

    started = time.monotonic()
    # Backtick runs of falling length: a backtracking code-span regex took 69 s on 1.3 MB.
    line = "".join("`" * k + "a" for k in range(800, 0, -1))
    md("# T\n## A\nx " + line + "\n")  # text first: a line opening with ``` is a fence
    assert time.monotonic() - started < 1.0
