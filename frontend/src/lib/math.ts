// LaTeX's \( \) and \[ \] math delimiters as the $ $ and $$ $$ that remark-math reads (models write
// both). backend/src/banyan/export/math.py does the same for the study guide: keep the two in step.
// Code, existing $$ math and an escaped backslash (\\( ) are left as they are.

// One pass, leftmost first: what is protected comes back unchanged. No match crosses a blank line.
const BODY = String.raw`(?:(?!\n[ \t]*\n)[\s\S])+?`
const PATTERN = new RegExp(
  [
    String.raw`(?<fence>^[ \t]{0,3}(?<mark>\x60\x60\x60|~~~)[\s\S]*?(?:^[ \t]{0,3}\k<mark>|(?![\s\S])))`,
    String.raw`(?<code>(?<!\x60)(?<ticks>\x60+)(?!\x60)${BODY}(?<!\x60)\k<ticks>(?!\x60))`,
    String.raw`(?<dollars>\$\$[\s\S]+?\$\$)`,
    String.raw`(?<!\\)\\\[(?<display>${BODY})(?<!\\)\\\]`,
    String.raw`(?<!\\)\\\((?<inline>${BODY})(?<!\\)\\\)`,
  ].join('|'),
  'gm',
)

// Answers cite [S1] / [W1]; "\\[S1\\]" is a citation whose brackets were escaped, not math.
const CITATION = /^\s*[SW]\d+\s*$/

export function normalizeMath(text: string): string {
  return text.replace(PATTERN, (match: string, ...args: unknown[]) => {
    const offset = args[args.length - 3] as number
    const groups = args[args.length - 1] as Record<string, string | undefined>
    if (groups.inline !== undefined) return `$${groups.inline.trim()}$`
    const body = groups.display
    if (body === undefined || CITATION.test(body)) return match
    const lineStart = text.lastIndexOf('\n', offset - 1) + 1
    const indent = text.slice(lineStart, offset)
    const end = offset + match.length
    const lineEnd = text.indexOf('\n', end)
    const rest = text.slice(end, lineEnd < 0 ? undefined : lineEnd)
    if (indent.trim() || rest.trim()) return `$${body.trim()}$` // inside a sentence: inline math
    return `$$\n${indent}${body.trim()}\n${indent}$$`
  })
}
