"""A Markdown document's headings and sections (doc-import spec §5.5): each section is a slice of
the original text, not a re-rendering, so the learner's own way of writing is kept."""

import re
from bisect import bisect_right
from collections import defaultdict

from markdown_it import MarkdownIt

from banyan.importing.tree import Heading

_IMAGE = re.compile(r"!\[([^\]\n]*)\](?:\([^)\n]*\)|\[[^\]\n]*\])")
_BACKTICKS = re.compile(r"`+")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def replace_images(text: str, label: str) -> tuple[str, int]:
    """Image syntax outside code becomes `label` with its alt text: a rendered image would fetch
    its URL when the node opens. Line breaks are kept, so heading positions do not move."""
    count = 0

    def image(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return label.format(m.group(1))

    def outside_spans(line: str) -> str:
        parts, last = [], 0
        for start, end in _code_spans(line):
            parts += [_IMAGE.sub(image, line[last:start]), line[start:end]]
            last = end
        return "".join([*parts, _IMAGE.sub(image, line[last:])])

    out: list[str] = []
    fence = ""  # the open fence's marker, "" outside a code block
    for line in text.split("\n"):
        marker = m.group(1) if (m := _FENCE.match(line)) else ""
        if not fence and marker:
            fence = marker
        elif fence and marker.startswith(fence[0]) and len(marker) >= len(fence):
            fence = ""
        elif not fence:
            line = outside_spans(line)
        out.append(line)
    return "\n".join(out), count


def _code_spans(line: str) -> list[tuple[int, int]]:
    """CommonMark code spans: a backtick run closed by the next run of the same length. Found by
    indexing the runs by length, so a long line costs linear time (a backtracking regex took 69 s
    on 1.3 MB of runs of falling length)."""
    runs = [(m.start(), m.end()) for m in _BACKTICKS.finditer(line)]
    by_length: dict[int, list[int]] = defaultdict(list)
    for i, (start, end) in enumerate(runs):
        by_length[end - start].append(i)
    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(runs):
        start, end = runs[i]
        same = by_length[end - start]
        k = bisect_right(same, i)
        if k < len(same):  # closed: the span ends with that run
            spans.append((start, runs[same[k]][1]))
            i = same[k] + 1
        else:  # never closed: literal backticks
            i += 1
    return spans


_FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FM_TITLE = re.compile(r"^title:\s*(.+?)\s*$", re.MULTILINE)


def parse_markdown(text: str) -> tuple[str | None, str, list[Heading]]:
    """(front matter title, the text before the first heading, the headings)."""
    fm_title: str | None = None
    if m := _FRONT_MATTER.match(text):
        if t := _FM_TITLE.search(m.group(1)):
            fm_title = t.group(1).strip("'\"") or None
        text = text[m.end() :]
    lines = text.splitlines()
    tokens = MarkdownIt("commonmark").parse(text)
    marks: list[tuple[int, int, int, str]] = []  # (level, first line, line after, title)
    for i, tok in enumerate(tokens):
        if tok.type == "heading_open" and tok.map:
            marks.append((int(tok.tag[1]), tok.map[0], tok.map[1], tokens[i + 1].content))
    prelude = "\n".join(lines[: marks[0][1]] if marks else lines).strip()
    headings = [
        Heading(
            level,
            title,
            "\n".join(lines[end : marks[k + 1][1] if k + 1 < len(marks) else len(lines)]).strip(),
        )
        for k, (level, _, end, title) in enumerate(marks)
    ]
    return fm_title, prelude, headings
