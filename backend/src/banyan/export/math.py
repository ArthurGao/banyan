"""LaTeX's `\\( \\)` and `\\[ \\]` math delimiters as the `$ $` and `$$ $$` that the Markdown parser
reads (models write both). The frontend's `lib/math.ts` does the same for the app: keep the two in
step. Code, existing `$$` math and an escaped backslash (`\\\\(`) are left as they are."""

import re

# One pass, leftmost first: what is protected comes back unchanged. No match crosses a blank line.
_BODY = r"(?:(?!\n[ \t]*\n)[\s\S])+?"
_PATTERN = re.compile(
    r"(?P<fence>^[ \t]{0,3}(?P<mark>```|~~~)[\s\S]*?(?:^[ \t]{0,3}(?P=mark)|\Z))"
    rf"|(?P<code>(?<!`)(?P<ticks>`+)(?!`){_BODY}(?<!`)(?P=ticks)(?!`))"
    r"|(?P<dollars>\$\$[\s\S]+?\$\$)"
    rf"|(?<!\\)\\\[(?P<display>{_BODY})(?<!\\)\\\]"
    rf"|(?<!\\)\\\((?P<inline>{_BODY})(?<!\\)\\\)",
    re.MULTILINE,
)
# Answers cite [S1] / [W1]; "\\[S1\\]" is a citation whose brackets were escaped, not math.
_CITATION = re.compile(r"\s*[SW]\d+\s*")


def normalize_math(text: str) -> str:
    def replace(m: re.Match[str]) -> str:
        if m.group("inline") is not None:
            return f"${m.group('inline').strip()}$"
        body = m.group("display")
        if body is None or _CITATION.fullmatch(body):
            return m.group(0)
        line_start = text.rfind("\n", 0, m.start()) + 1
        indent = text[line_start : m.start()]
        line_end = text.find("\n", m.end())
        rest = text[m.end() : None if line_end < 0 else line_end]
        if indent.strip() or rest.strip():  # inside a sentence: inline math
            return f"${body.strip()}$"
        return f"$$\n{indent}{body.strip()}\n{indent}$$"

    return _PATTERN.sub(replace, text)
