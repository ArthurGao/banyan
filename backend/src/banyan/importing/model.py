"""What a parsed document is: an outline of sections, plus what the import page shows before
anything is written (doc-import spec §5). Plain data: no database, no model calls."""

from dataclasses import dataclass
from typing import Literal

Lang = Literal["zh", "en"]
Format = Literal["html", "md"]
WarningKind = Literal["deep_heading", "image", "mermaid"]


CJK_SHARE = 0.3  # above this share of letters, a text is Chinese
# What an image becomes: a line of text, so opening the node fetches nothing (spec §5.4).
IMAGE_LABEL: dict["Lang", str] = {"zh": "[图片：{}]", "en": "[image: {}]"}


def detect_language(text: str) -> Lang:
    letters = [c for c in text if c.isalpha()]
    cjk = sum(1 for c in letters if "\u4e00" <= c <= "\u9fff")
    return "zh" if letters and cjk / len(letters) > CJK_SHARE else "en"


class DocumentRejected(Exception):
    """The file cannot become a topic; `reason` is shown to the learner (HTTP 422)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Section:
    title: str
    body_md: str  # this section's own text, not its children's; "" when it has none
    children: tuple["Section", ...] = ()


@dataclass(frozen=True)
class ImportWarning:
    kind: WarningKind
    count: int


@dataclass(frozen=True)
class ParsedDocument:
    title: str
    goal: str | None
    format: Format
    language: Lang
    languages_found: tuple[Lang, ...]  # both when the document is bilingual, else empty
    sections: tuple[Section, ...]
    warnings: tuple[ImportWarning, ...]
    sha256: str
