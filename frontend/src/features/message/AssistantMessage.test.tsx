import { screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { MessageOut } from '@/api/generated'
import { AssistantMessage } from '@/features/message/AssistantMessage'
import { renderWithApp } from '@/test/api'

const message = (fields: Partial<MessageOut>): MessageOut => ({
  id: 'm1', branch_id: 'b1', role: 'assistant', status: 'done', content_md: 'Section text.',
  source: 'llm', path: [], provenance: 'node.explain:gateway:claude-sub', citations: [],
  feedback: 'none', superseded_by: null, created_at: '2026-12-05T00:00:00Z',
  ...fields,
})

test('an imported explanation names its file and takes no feedback', () => {
  renderWithApp(
    <AssistantMessage
      message={message({
        source: 'imported', provenance: 'import:html:handbook.html',
        path: [{ step: 'import', status: 'ok', detail: { file: 'handbook.html' } }],
      })}
      onReanswer={() => undefined} onChanged={() => undefined}
    />,
  )
  const badge = screen.getByText(/Imported/)
  expect(badge.closest('[data-source]')).toHaveAttribute('data-source', 'imported')
  expect(badge).toHaveTextContent('Imported · handbook.html')
  expect(screen.queryByRole('button', { name: 'Helpful' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Wrong' })).toBeNull()
})

test('a model answer keeps its feedback buttons', () => {
  renderWithApp(<AssistantMessage message={message({})} onReanswer={() => undefined} onChanged={() => undefined} />)
  expect(screen.getByRole('button', { name: 'Helpful' })).toBeInTheDocument()
})

test('an answer from an imported chat shows its provider', () => {
  renderWithApp(
    <AssistantMessage
      message={message({
        source: 'imported', provenance: 'import:chatgpt:gpt-4o',
        path: [{ step: 'import', status: 'ok', detail: { provider: 'chatgpt', external_id: 'x', turns: [0, 1] } }],
      })}
      onReanswer={() => undefined}
      onChanged={() => undefined}
    />,
  )
  expect(screen.getByText('Imported · ChatGPT')).toBeInTheDocument()
})
