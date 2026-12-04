import { render } from '@testing-library/react'
import { expect, test } from 'vitest'
import MarkdownImpl from './MarkdownImpl'

test('LaTeX \\( \\) and \\[ \\] delimiters render as math', () => {
  const { container } = render(
    <MarkdownImpl text={'is continuous at \\(0\\), but\n\n\\[\n\\frac{f(h)-f(0)}{h}=h^{-1/3},\n\\]'} />,
  )
  expect(container.querySelectorAll('.katex')).toHaveLength(2)
  expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
  // No raw LaTeX left outside the math (KaTeX keeps the source in a hidden annotation)
  const outside = container.cloneNode(true) as HTMLElement
  outside.querySelectorAll('.katex').forEach((math) => {
    math.remove()
  })
  expect(outside.textContent?.trim()).toBe('is continuous at , but')
})

test('an image is never loaded: its alt text shows instead', () => {
  const { container } = render(
    <MarkdownImpl text={'see ![chart](https://example.com/p.png) and ![a [b]](https://example.com/q.png)'} />,
  )
  expect(container.querySelectorAll('img')).toHaveLength(0)
  expect(container.textContent).toBe('see [chart] and [a [b]]')
})
