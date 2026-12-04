import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router'
import { afterEach, expect, test, vi } from 'vitest'
import type { DocumentPreview, TopicDetail } from '@/api/generated'
import { ImportDocumentDialog } from '@/features/topics/ImportDocumentDialog'
import { json, mockApi, renderWithApp } from '@/test/api'
import { TOPIC, node } from '@/test/fixtures'

afterEach(() => vi.restoreAllMocks())

const preview = (language: 'zh' | 'en'): DocumentPreview => ({
  title: language === 'zh' ? 'llm-steward 学习手册' : 'llm-steward Field Guide',
  goal: 'A governance layer',
  format: 'html',
  language,
  languages_found: ['zh', 'en'],
  nodes: [
    { title: language === 'zh' ? '它是什么' : 'What it is', chars: 120, children: [] },
    {
      title: language === 'zh' ? '总体架构' : 'Architecture', chars: 0,
      children: [{ title: language === 'zh' ? '三条架构规则' : 'Three rules', chars: 40, children: [] }],
    },
  ],
  warnings: [{ kind: 'image', count: 1 }, { kind: 'mermaid', count: 1 }],
})

const IMPORTED: TopicDetail = {
  ...TOPIC,
  topic: { ...TOPIC.topic, id: 't9' },
  nodes: [node('second', 'Architecture', null, 1, 0), node('first', 'What it is', null, 0, 0)],
}

function renderDialog(projectId: string | null = null) {
  return renderWithApp(
    <Routes>
      <Route path="/" element={<ImportDocumentDialog open onOpenChange={() => undefined} projectId={projectId} />} />
      <Route path="/topics/:topicId/nodes/:nodeId" element={<p>node page</p>} />
    </Routes>,
  )
}

const file = () => new File(['<h1>x</h1>'], 'handbook.html', { type: 'text/html' })

test('a chosen file is previewed as a tree with its warnings, in the other language on request', async () => {
  const calls = mockApi({
    'POST /v1/imports/document/preview': ({ body }) => json(preview((body as { language?: string }).language === 'en' ? 'en' : 'zh')),
  })
  renderDialog()
  await userEvent.upload(screen.getByLabelText('Document file'), file())

  expect(await screen.findByText('它是什么')).toBeInTheDocument()
  expect(screen.getByText('三条架构规则').closest('[data-depth]')).toHaveAttribute('data-depth', '1')
  expect(screen.getByText('总体架构').closest('li')).toHaveTextContent('no text, written when opened')
  expect(screen.getByText('1 image left out')).toBeInTheDocument()
  expect(screen.getByText('1 Mermaid diagram kept as code')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Topic title' })).toHaveValue('llm-steward 学习手册')
  expect(calls).toContainEqual({ method: 'POST', path: '/v1/imports/document/preview', body: { file: 'handbook.html' } })

  await userEvent.click(screen.getByRole('radio', { name: 'English' }))
  expect(await screen.findByText('What it is')).toBeInTheDocument()
  expect(calls).toContainEqual({ method: 'POST', path: '/v1/imports/document/preview', body: { file: 'handbook.html', language: 'en' } })
  expect(screen.getByRole('textbox', { name: 'Topic title' })).toHaveValue('llm-steward Field Guide')
})

test('importing sends the file, language, title and project, then opens the first node', async () => {
  const calls = mockApi({
    'POST /v1/imports/document/preview': () => json(preview('zh')),
    'POST /v1/imports/document': () => json(IMPORTED, 201),
  })
  renderDialog('p1')
  await userEvent.upload(screen.getByLabelText('Document file'), file())
  const title = await screen.findByRole('textbox', { name: 'Topic title' })
  await userEvent.clear(title)
  await userEvent.type(title, 'Steward')
  await userEvent.click(screen.getByRole('button', { name: 'Import' }))

  expect(await screen.findByText('node page')).toBeInTheDocument()
  expect(calls).toContainEqual({
    method: 'POST', path: '/v1/imports/document',
    body: { file: 'handbook.html', language: 'zh', title: 'Steward', project_id: 'p1' },
  })
})

test('a refused file shows the reason and keeps the dialog open', async () => {
  mockApi({
    'POST /v1/imports/document/preview': () => json({ title: 'Unprocessable', detail: 'the document has no headings below its title to build an outline' }, 422),
  })
  renderDialog()
  await userEvent.upload(screen.getByLabelText('Document file'), file())
  expect(await screen.findByText(/no headings below its title/)).toBeInTheDocument()
  expect(screen.getByLabelText('Document file')).toBeInTheDocument()
  await waitFor(() => { expect(screen.queryByRole('button', { name: 'Import' })).toBeDisabled() })
})
