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


@pytest.mark.parametrize("text", ["as shown \\[S1\\]", "from the web \\[W2\\] and \\[ S3 \\]"])
def test_an_escaped_citation_is_not_math(text: str) -> None:
    # Answers cite [S1] / [W1]; a model that escapes the brackets still means a citation.
    assert normalize_math(text) == text


@pytest.mark.parametrize(
    "text",
    ["So\n\\[\ny=2\n\\]", "- formula:\n  \\[\n  x=1\n  \\]\n- next", "- item\n  \\[ x \\]\n- next"],
)
def test_a_display_right_under_a_line_of_text_is_a_block_in_the_guide(text: str) -> None:
    # dollarmath cannot interrupt a paragraph (remark-math can), so only the guide needs this.
    assert markdown(text).count('<div class="math block">') == 1


def test_a_display_inside_a_list_item_stays_in_that_item() -> None:
    html = markdown("- formula:\n  \\[\n  x=1\n  \\]\n- next")
    assert html.count("<ul>") == 1 and html.count("<li>") == 2
    first = html.split("</li>")[0]
    assert "formula:" in first and '<div class="math block">' in first
