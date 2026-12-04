"""Headings to an outline tree, the same for every format (doc-import spec §5.2)."""

import re
from dataclasses import dataclass, field

from banyan.importing.model import DocumentRejected, Section

TOPIC_TITLE_MAX = 200  # topics.title
NODE_TITLE_MAX = 300  # nodes.title
UNTITLED = "(untitled)"

# A section number the document wrote itself ("2.1 ", "12. "): Banyan numbers the outline, so it
# would show twice. Bare years and the like ("2024 年") are kept: a dotted number, or one or two
# digits, followed by white space.
_NUMBER = re.compile(r"^(?:\d+(?:\.\d+)+\.?|\d{1,2}\.?)(?:\s+|$)")


@dataclass(frozen=True)
class Heading:
    level: int  # 1..6
    title: str
    body_md: str  # the text between this heading and the next one


@dataclass
class _Node:
    title: str
    body: list[str]
    children: list["_Node"] = field(default_factory=list)

    def freeze(self) -> Section:
        body = "\n\n".join(b for b in self.body if b)
        return Section(self.title, body, tuple(c.freeze() for c in self.children))


def clean_title(raw: str, limit: int = NODE_TITLE_MAX) -> str:
    title = " ".join(_NUMBER.sub("", raw.strip(), count=1).split())
    return (title or UNTITLED)[:limit]


def build_tree(
    headings: list[Heading], *, max_levels: int, max_nodes: int
) -> tuple[str | None, tuple[Section, ...], int]:
    """(title from the document's only h1 or None, the sections, headings folded into a parent's
    text because they are deeper than `max_levels`)."""
    title: str | None = None
    h1s = [h for h in headings if h.level == 1]
    if len(h1s) == 1:
        title = clean_title(h1s[0].title, TOPIC_TITLE_MAX)
        headings = [h for h in headings if h is not h1s[0]]
    if not headings:
        raise DocumentRejected(
            "the document has no headings below its title to build an outline from"
        )

    roots: list[_Node] = []
    stack: list[tuple[int, _Node]] = []  # (heading level, node) from the root down
    folded = count = 0
    for h in headings:
        while stack and stack[-1][0] >= h.level:
            stack.pop()
        if len(stack) >= max_levels:
            parent = stack[-1][1]
            parent.body += [f"**{' '.join(h.title.split())}**", h.body_md.strip()]
            folded += 1
            continue
        count += 1
        if count > max_nodes:
            raise DocumentRejected(f"the document has more than {max_nodes} sections")
        node = _Node(clean_title(h.title), [h.body_md.strip()])
        (stack[-1][1].children if stack else roots).append(node)
        stack.append((h.level, node))
    return title, tuple(n.freeze() for n in roots), folded
