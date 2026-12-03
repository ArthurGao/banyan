"""LaTeX's \\( \\) and \\[ \\] delimiters become the $ / $$ the Markdown parsers read (the same
cases as the frontend's `math.test.ts`)."""

import pytest

from banyan.export.math import normalize_math
from banyan.export.render import markdown


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("is continuous at \\(0\\), but as \\(h\\to0\\).",
         "is continuous at $0$, but as $h\\to0$."),
        ("For instance,\n\n\\[ f(x)=x^{2/3} \\]\n\nis continuous",
         "For instance,\n\n$$\nf(x)=x^{2/3}\n$$\n\nis continuous"),
        ("\\[\n\\frac{f(h)-f(0)}{h}=h^{-1/3},\n\\]", "$$\n\\frac{f(h)-f(0)}{h}=h^{-1/3},\n$$"),
        ("- item\n  \\[ x \\]\n- next", "- item\n  $$\n  x\n  $$\n- next"),
        ("so \\[x^2\\] holds", "so $x^2$ holds"),
    ],
)  # fmt: skip
def test_latex_delimiters_become_dollars(text: str, expected: str) -> None:
    assert normalize_math(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "```latex\n\\(x\\) and \\[y\\]\n```",
        "use `\\(x\\)` in LaTeX",
        "use ``\\(x\\)`` or `` a ` \\[y\\] `` in LaTeX",
        "$$\na \\\\[2pt] b\n$$",
        "a literal \\\\(not math\\\\)",
        "```\nstill streaming \\(x\\)",
        "\\(a\n\nb\\)",
    ],
)
def test_code_dollar_math_and_escapes_are_left_alone(text: str) -> None:
    assert normalize_math(text) == text


def test_the_study_guide_renders_latex_delimiters_as_math() -> None:
    html = markdown("at \\(0\\):\n\n\\[ f(x)=x^{2/3} \\]")
    assert '<span class="math inline">0</span>' in html
    assert '<div class="math block">' in html and "f(x)=x^{2/3}" in html
    assert "\\(" not in html and "\\[" not in html
