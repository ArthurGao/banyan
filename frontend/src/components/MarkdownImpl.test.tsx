import { render } from '@testing-library/react'
import { expect, test } from 'vitest'
import MarkdownImpl from './MarkdownImpl'

test('math written with \\( \\) and \\[ \\] is typeset, not shown as raw TeX', () => {
  const { container } = render(
    <MarkdownImpl text={'Let \\(h\\in\\mathbb{R}^n\\).\n\n\\[\nf(a+h)\n=\nf(a)\n\\]\n'} />,
  )
  expect(container.querySelectorAll('.katex')).toHaveLength(2)
  expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
  expect(container.querySelector('h1, h2')).toBeNull() // the lone "=" no longer makes a heading
  container.querySelectorAll('.katex').forEach((k) => {
    k.remove() // KaTeX keeps the TeX in its MathML
  })
  expect(container.textContent).not.toContain('\\mathbb')
})

test('display math right after a list item line stays a display inside the item', () => {
  const { container } = render(<MarkdownImpl text={'- formula:\n  \\[\n  x=1\n  \\]\n- next'} />)
  expect(container.querySelectorAll('li')).toHaveLength(2)
  expect(container.querySelectorAll('li')[0]?.querySelector('.katex-display')).not.toBeNull()
})
