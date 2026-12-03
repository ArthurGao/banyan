import { expect, test } from 'vitest'
import { normalizeMath } from './math'

test('inline \\( \\) becomes $ $', () => {
  expect(normalizeMath('is continuous at \\(0\\), but as \\(h\\to0\\).')).toBe(
    'is continuous at $0$, but as $h\\to0$.',
  )
})

test('a \\[ \\] paragraph becomes a $$ block', () => {
  expect(normalizeMath('For instance,\n\n\\[ f(x)=x^{2/3} \\]\n\nis continuous')).toBe(
    'For instance,\n\n$$\nf(x)=x^{2/3}\n$$\n\nis continuous',
  )
  expect(normalizeMath('\\[\n\\frac{f(h)-f(0)}{h}=h^{-1/3},\n\\]')).toBe('$$\n\\frac{f(h)-f(0)}{h}=h^{-1/3},\n$$')
})

test('a block inside a list item keeps its indent', () => {
  expect(normalizeMath('- item\n  \\[ x \\]\n- next')).toBe('- item\n  $$\n  x\n  $$\n- next')
})

test('\\[ \\] inside a sentence stays inline', () => {
  expect(normalizeMath('so \\[x^2\\] holds')).toBe('so $x^2$ holds')
})

test('code, existing $$ math and escaped backslashes are left alone', () => {
  const kept = [
    '```latex\n\\(x\\) and \\[y\\]\n```',
    'use `\\(x\\)` in LaTeX',
    'use ``\\(x\\)`` or `` a ` \\[y\\] `` in LaTeX',
    '$$\na \\\\[2pt] b\n$$',
    'a literal \\\\(not math\\\\)',
    '```\nstill streaming \\(x\\)',
  ]
  for (const text of kept) expect(normalizeMath(text)).toBe(text)
})

test('math does not run across a blank line', () => {
  expect(normalizeMath('\\(a\n\nb\\)')).toBe('\\(a\n\nb\\)')
})

test('an escaped citation is not math', () => {
  for (const text of ['as shown \\[S1\\]', 'from the web \\[W2\\] and \\[ S3 \\]']) expect(normalizeMath(text)).toBe(text)
})
