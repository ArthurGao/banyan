// Models write TeX with \( \) and \[ \]; remark-math reads only $ and $$, and Markdown turns "\(" into a
// bare "(" (design §10.2 has the export side). Rewrite the delimiters outside code before parsing.

// Fenced blocks first, then inline code spans: what they hold is never math.
const CODE = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/
// "\[S1\]" is an escaped citation, not math.
const CITATION = /^\s*S\d+\s*$/
// A backslash before the delimiter's own escapes it: "\\(" is a literal backslash and "(".
const DISPLAY = /(?<!\\)\\\[([\s\S]+?)\\\]/g
const INLINE = /(?<!\\)\\\(([\s\S]+?)\\\)/g

// A block opens and closes on lines of its own, or remark-math reads the rest as its meta; every line
// keeps the indentation, so a formula in a list item stays in the item. A line of text right above gets
// a blank line between, as the export needs (dollarmath cannot interrupt a paragraph).
function display(match: string, body: string, offset: number, all: string): string {
  if (CITATION.test(body)) return match
  const start = all.lastIndexOf('\n', offset - 1) + 1
  const indent = all.slice(start, offset)
  if (!/^[ \t]*$/.test(indent)) return `$${body.trim()}$`
  const end = Math.max(start - 1, 0)
  const previous = all.slice(all.lastIndexOf('\n', end - 1) + 1, end)
  const lines = body
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
  const out = ['$$', ...lines.map((l) => indent + l), indent + '$$'].join('\n')
  return previous.trim() ? `\n${indent}${out}` : out
}

function rewrite(text: string): string {
  return text
    .replace(DISPLAY, display)
    .replace(INLINE, (_match: string, body: string) => `$${body.trim()}$`)
}

export function normalizeMath(text: string): string {
  return text
    .split(CODE)
    .map((part, i) => (i % 2 === 1 ? part : rewrite(part)))
    .join('')
}
