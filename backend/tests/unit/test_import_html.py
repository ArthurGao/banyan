"""An HTML document parsed into an outline: cleaned, one language kept (doc-import spec §5.3, §5.4).
The fixture is trimmed from the owner's "llm-steward 学习手册" artifact."""

import re
from pathlib import Path

from banyan.importing import Lang, ParsedDocument, parse_document

FIXTURE = Path(__file__).parents[1] / "fixtures" / "import" / "handbook_sample.html"
LIMITS = {"max_levels": 3, "max_bytes": 5_242_880, "max_nodes": 200}


def handbook(language: Lang | None = None) -> ParsedDocument:
    return parse_document(FIXTURE.read_bytes(), FIXTURE.name, language=language, **LIMITS)


def html(body: str, language: Lang | None = None) -> ParsedDocument:
    return parse_document(body.encode(), "x.html", language=language, **LIMITS)


def all_bodies(doc: ParsedDocument) -> str:
    out: list[str] = []
    stack = list(doc.sections)
    while stack:
        s = stack.pop()
        out.append(s.body_md)
        stack.extend(s.children)
    return "\n".join(out)


def test_handbook_tree() -> None:
    doc = handbook()
    assert doc.format == "html"
    assert doc.title == "llm-steward 学习手册"
    assert doc.language == "zh"
    assert doc.languages_found == ("zh", "en")
    assert [s.title for s in doc.sections] == [
        "它是什么，解决什么问题",  # noqa: RUF001
        "总体架构：治理层 + adapter",
    ]
    assert [c.title for c in doc.sections[1].children] == ["三条架构规则", "三种部署组合"]
    assert doc.sections[0].children == ()


def test_bilingual_keeps_chosen() -> None:
    en = handbook("en")
    assert en.title == "llm-steward Field Guide"
    assert en.language == "en"
    assert en.sections[0].title == "What it is and what it solves"
    assert re.search(r"[一-鿿]", all_bodies(en)) is None
    zh = handbook("zh")
    assert "The name comes from" not in all_bodies(zh)
    assert "名字来自数据治理里的" in zh.sections[0].body_md


def test_goal_from_lede_paragraphs_only() -> None:
    doc = handbook()
    assert doc.goal == "一个 AI 记忆与知识的治理层（governance layer）：它决定 agent 可以记住什么。"


def test_dangerous_content_removed() -> None:
    bodies = all_bodies(handbook())
    for needle in (
        "window.evil",
        "onclick",
        "javascript:",
        "steal()",
        "fonts.googleapis",
        "Contents",
    ):
        assert needle not in bodies
    assert "[文档](https://example.com/doc)" in bodies
    assert "点这里" in bodies
    outside_code = re.sub(r"```.*?```", "", bodies, flags=re.DOTALL)
    assert re.search(r"<[a-zA-Z/]", outside_code) is None


def test_mermaid_kept_as_code() -> None:
    doc = handbook()
    assert "```mermaid\nflowchart TB\n  A[Callers] --> B[Access]\n```" in doc.sections[1].body_md
    assert ("mermaid", 1) in [(w.kind, w.count) for w in doc.warnings]


def test_code_language_kept() -> None:
    profiles = handbook().sections[1].children[1].body_md
    assert '```python\nprint("hello")\n```' in profiles


def test_table_to_gfm() -> None:
    profiles = handbook().sections[1].children[1].body_md
    assert "| profile | Own DB | 适用 |" in profiles
    assert "| --- | --- | --- |" in profiles
    assert "| native | SQLite | 开发、测试 |" in profiles


def test_image_placeholder() -> None:
    doc = handbook()
    assert "[图片：arch]" in doc.sections[0].body_md
    assert "data:image" not in all_bodies(doc)
    assert ("image", 1) in [(w.kind, w.count) for w in doc.warnings]


def test_image_placeholder_in_english() -> None:
    doc = html('<h2>A</h2><p>x <img alt="chart"></p>')
    assert "[image: chart]" in doc.sections[0].body_md


def test_section_number_span_removed() -> None:
    assert not handbook().sections[0].title.startswith("1")


def test_class_substring_is_not_bilingual() -> None:
    doc = html('<h2>A</h2><p class="content hidden-xs">kept</p><p class="center">also</p>')
    assert doc.languages_found == ()
    assert "kept" in doc.sections[0].body_md
    assert "also" in doc.sections[0].body_md


def test_charset_meta() -> None:
    page = '<meta charset="gbk"><h1>标题</h1><h2>第一节</h2><p>正文</p>'
    doc = parse_document(page.encode("gbk"), "g.html", language=None, **LIMITS)
    assert doc.title == "标题"
    assert doc.sections[0].title == "第一节"


def test_title_tag_when_no_single_h1() -> None:
    doc = html("<title>Page</title><h2>A</h2><p>a</p><h2>B</h2>")
    assert doc.title == "Page"
    assert [s.title for s in doc.sections] == ["A", "B"]


def test_bold_ending_in_punctuation_still_renders_bold() -> None:
    # `**非目标。**llm` is not bold in CommonMark: a closing `**` after punctuation must be
    # followed by white space or punctuation. The converter adds the space.
    from markdown_it import MarkdownIt

    body = handbook().sections[0].body_md
    rendered = MarkdownIt("commonmark").render(body)
    assert "<strong>非目标。</strong>" in rendered
    assert "**" not in rendered


def test_image_syntax_in_text_becomes_placeholder() -> None:
    # Text that reads as Markdown image syntax would fetch its URL once rendered (security review).
    doc = html("<h2>A</h2><p>see ![x](https://example.com/p.png) here</p>", language="en")
    assert "![x]" not in doc.sections[0].body_md
    assert "[image: x]" in doc.sections[0].body_md
