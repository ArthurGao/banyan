import { expect, test } from 'vitest'
import { normalizeMath } from './mathDelimiters'

test('inline \\( \\) becomes $ $', () => {
  expect(normalizeMath('Let \\(f:\\mathbb{R}^n\\to\\mathbb{R}\\) and \\(a\\).')).toBe(
    'Let $f:\\mathbb{R}^n\\to\\mathbb{R}$ and $a$.',
  )
})

test('a \\[ \\] block on its own lines becomes a $$ block', () => {
  expect(normalizeMath('is\n\n\\[\nf(a+h)\n=\nf(a)\n\\]\n\nHere')).toBe('is\n\n$$\nf(a+h)\n=\nf(a)\n$$\n\nHere')
})

test('a one-line \\[ \\] at the start of a line still becomes a block', () => {
  expect(normalizeMath('\\[ x=a+h \\]')).toBe('$$\nx=a+h\n$$')
})

test('\\[ \\] inside a sentence stays inline', () => {
  expect(normalizeMath('so \\[ D^2f \\] is bilinear')).toBe('so $D^2f$ is bilinear')
})

test('code is left alone', () => {
  const code = '```latex\n\\(x\\) and \\[y\\]\n```\nand `\\(z\\)` here'
  expect(normalizeMath(code)).toBe(code)
})

test('escaped brackets around a citation are not math', () => {
  expect(normalizeMath('as shown \\[S1\\]')).toBe('as shown \\[S1\\]')
})

test('text without these delimiters is unchanged', () => {
  const t = 'Price is $5 and $$x$$ stays; [S2] too.'
  expect(normalizeMath(t)).toBe(t)
})

test('a delimiter whose backslash is itself escaped is text', () => {
  const t = 'Literal \\\\(x\\\\) here'
  expect(normalizeMath(t)).toBe(t)
})

test('display math in a list item keeps the item indentation', () => {
  expect(normalizeMath('- formula:\n  \\[\n  x=1\n  \\]\n- next')).toBe('- formula:\n  \n  $$\n  x=1\n  $$\n- next')
})

test('CRLF text treats a line-start \\[ as a block, like the export', () => {
  expect(normalizeMath('text\r\n\\[x\\]\r\n')).toBe('text\r\n\n$$\nx\n$$\r\n')
})
