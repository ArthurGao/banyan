"""An HTML document as Markdown with ATX headings (doc-import spec §5.3, §5.4): cleaned of
everything that runs, styles or fetches, one language kept when it is bilingual. The Markdown then
goes through the same splitter as a Markdown file, so both formats build their tree one way."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup, Tag
from markdownify import ATX, MarkdownConverter

from banyan.importing.model import (
    IMAGE_LABEL,
    DocumentRejected,
    Lang,
    WarningKind,
    detect_language,
)

_DROP = (
    "script", "style", "link", "meta", "noscript", "template", "iframe", "object", "embed",
    "form", "button", "input", "select", "textarea", "svg", "canvas", "nav", "title", "head",
)  # fmt: skip
_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_-]+)""", re.IGNORECASE)
_SAFE_LINK = re.compile(r"^(https?:|mailto:)", re.IGNORECASE)
_HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
# markdownify's stubs name few of its converters; the rest are reached through an untyped alias.
_BASE: Any = MarkdownConverter


@dataclass(frozen=True)
class HtmlDocument:
    title: str | None  # the <title> element
    markdown: str
    goal: str | None
    language: Lang  # the one kept when the document is bilingual, else the one given or detected
    languages_found: tuple[Lang, ...]
    counts: dict[WarningKind, int]


def decode(data: bytes) -> str:
    """By the document's own <meta charset> when it names one, otherwise UTF-8."""
    m = _CHARSET.search(data[:4096])
    encoding = m.group(1).decode("ascii") if m else "utf-8"
    if encoding.lower().replace("-", "") in ("utf8", "utf8mb4"):
        encoding = "utf-8-sig"
    try:
        return data.decode(encoding)
    except (LookupError, UnicodeDecodeError) as e:
        raise DocumentRejected(f"the file cannot be read as {encoding} text") from e


def parse_html(text: str, *, language: Lang | None) -> HtmlDocument:
    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    for tag in soup.find_all(_DROP):
        tag.decompose()
    for tag in soup.select('[hidden], [aria-hidden="true"], span.n'):
        tag.decompose()
    languages_found: tuple[Lang, ...] = ()
    kept: Lang | None = None
    if soup.find(class_="zh") and soup.find(class_="en"):  # class tokens, not substrings
        languages_found, kept = ("zh", "en"), language or "zh"
        for tag in soup.find_all(class_="en" if kept == "zh" else "zh"):
            tag.decompose()
    goal = _goal(soup)
    lang = kept or language or detect_language(soup.get_text())
    converter = _Converter(image=IMAGE_LABEL[lang])
    markdown = converter.convert_soup(soup)
    counts: dict[WarningKind, int] = {"image": converter.images, "mermaid": converter.mermaid}
    return HtmlDocument(title, markdown, goal, lang, languages_found, counts)


def _goal(soup: BeautifulSoup) -> str | None:
    """The paragraphs before the first heading that becomes a node (not tables, lists or the
    page's header block): an only h1 is the title, so paragraphs right under it count."""
    single_h1 = len(soup.find_all("h1")) == 1
    paragraphs: list[str] = []
    for el in soup.find_all(["p", *_HEADINGS]):
        if el.name in _HEADINGS and not (single_h1 and el.name == "h1"):
            break
        if el.name == "p":
            paragraphs.append(el.get_text("", strip=True))
    return " ".join(p for p in paragraphs if p) or None


def _flanked(base: Any) -> Any:
    def convert(self: MarkdownConverter, el: Tag, text: str, parent_tags: set[str]) -> str:
        return _flank(el, base(self, el, text, parent_tags))

    return convert


class _Converter(MarkdownConverter):
    """Images become a line of text, unsafe links their text, Mermaid a fenced block."""

    def __init__(self, *, image: str) -> None:
        super().__init__(
            heading_style=ATX,
            bullets="-",
            code_language_callback=_code_language,
            escape_misc=False,
        )
        self.image_label = image
        self.images = 0
        self.mermaid = 0

    convert_b = _flanked(_BASE.convert_b)
    convert_strong = _flanked(_BASE.convert_strong)
    convert_em = _flanked(_BASE.convert_em)
    convert_i = _flanked(_BASE.convert_i)

    def convert_img(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        self.images += 1
        return self.image_label.format(el.get("alt") or "")

    def convert_a(self, el: Tag, text: str, parent_tags: set[str]) -> Any:
        href = el.get("href")
        if not isinstance(href, str) or not _SAFE_LINK.match(href):
            return text
        return _BASE.convert_a(self, el, text, parent_tags)

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str]) -> Any:
        if "mermaid" in (el.get("class") or []):
            self.mermaid += 1
            return f"\n\n```mermaid\n{el.get_text().strip()}\n```\n\n"
        return _BASE.convert_pre(self, el, text, parent_tags)


def _code_language(el: Tag) -> str | None:
    code = el.find("code")
    for cls in [
        *(el.get("class") or []),
        *((code.get("class") or []) if isinstance(code, Tag) else []),
    ]:
        if cls.startswith("language-"):
            return str(cls.removeprefix("language-"))
    return None


def _punct(ch: str) -> bool:
    return unicodedata.category(ch).startswith("P")


def _flank(el: Tag, md: str) -> str:
    """`**非目标。**llm` is not bold in CommonMark: a closing delimiter after punctuation
    needs white space or punctuation after it (an opening one before punctuation, the same
    before it). Chinese puts neither, so a space goes where the delimiter would not count."""
    inner = el.get_text()
    if not md or not inner:
        return md
    after, before = _edge(el.next_sibling, first=True), _edge(el.previous_sibling, first=False)
    if _punct(inner[-1]) and after and not (after.isspace() or _punct(after)):
        md += " "
    if _punct(inner[0]) and before and not (before.isspace() or _punct(before)):
        md = " " + md
    return md


def _edge(node: object, *, first: bool) -> str:
    """The first (or last) character of a sibling, without joining all of its text."""
    if node is None:
        return ""
    strings = [str(node)] if not isinstance(node, Tag) else node.strings
    if first:
        return next((t[0] for t in strings if t), "")
    last = ""
    for t in strings:
        if t:
            last = t[-1]
    return last
