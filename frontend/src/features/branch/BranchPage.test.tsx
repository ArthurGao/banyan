import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { Outlet, Route, Routes } from 'react-router'
import { BranchPage } from '@/features/branch/BranchPage'
import type { TopicContext } from '@/features/topic/context'
import { readingOrder } from '@/lib/outline'
import { json, mockApi, renderWithApp } from '@/test/api'
import { sse, TOPIC } from '@/test/fixtures'

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})

const context: TopicContext = { detail: { ...TOPIC, order: readingOrder(TOPIC.nodes) }, run: undefined }
const branch = { id: 'b1', node_id: 'n1', title: 'Why pods?', kind: 'question', created_at: '2026-11-01T00:00:00Z', closed_at: null }
const message = (id: string, role: 'user' | 'assistant', content: string, status = 'done') => ({
  id, branch_id: 'b1', role, content_md: content, status, source: role === 'assistant' ? 'llm' : null, path: [], citations: [],
  provenance: null, feedback: 'none', superseded_by: null, created_at: '2026-11-01T00:00:00Z',
})

test('an answer still being written (a dropped stream, another tab) appears once it is committed', async () => {
  const question = message('m1', 'user', 'Why pods?')
  let committed = false
  mockApi({
    'GET /v1/branches/b1': () => json({ branch, messages: committed ? [question, message('m2', 'assistant', 'Pods group containers.')] : [question] }),
    'GET /v1/branches/b1/messages/latest': () => {
      // Streaming on the first look; committed by the next poll.
      const latest = message('m2', 'assistant', committed ? 'Pods group containers.' : '', committed ? 'done' : 'streaming')
      committed = true
      return json(latest)
    },
  })
  renderWithApp(
    <Routes>
      <Route path="/topics/:topicId" element={<Outlet context={context} />}>
        <Route path="nodes/:nodeId/branches/:branchId" element={<BranchPage />} />
      </Route>
    </Routes>,
    '/topics/t1/nodes/n1/branches/b1',
  )
  expect(await screen.findByText('An answer is being written…')).toBeInTheDocument()
  expect(await screen.findByText('Pods group containers.', {}, { timeout: 5000 })).toBeInTheDocument()
  expect(screen.queryByText('An answer is being written…')).toBeNull()
})

const renderBranch = () =>
  renderWithApp(
    <Routes>
      <Route path="/topics/:topicId" element={<Outlet context={context} />}>
        <Route path="nodes/:nodeId/branches/:branchId" element={<BranchPage />} />
      </Route>
    </Routes>,
    '/topics/t1/nodes/n1/branches/b1',
  )

test('an answer being written in the background can be stopped from the page', async () => {
  let status = 'streaming'
  const calls = mockApi({
    'GET /v1/branches/b1': () => json({ branch, messages: [message('m1', 'user', 'Why pods?')] }),
    'GET /v1/branches/b1/messages/latest': () => json(message('m2', 'assistant', '', status)),
    'POST /v1/messages/m2/stop': () => {
      status = 'aborted'
      return new Response(null, { status: 204 })
    },
  })
  renderBranch()
  await userEvent.click(await screen.findByRole('button', { name: 'Stop' }))
  expect(await screen.findByText('Stopped; this answer was not saved.')).toBeInTheDocument()
  expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual(['/v1/messages/m2/stop'])
  expect(screen.queryByText('An answer is being written…')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
})

test('a question whose answer failed in the background says so', async () => {
  mockApi({
    'GET /v1/branches/b1': () => json({ branch, messages: [message('m1', 'user', 'Why pods?')] }),
    'GET /v1/branches/b1/messages/latest': () => json(message('m2', 'assistant', '', 'failed')),
  })
  renderBranch()
  expect(await screen.findByText('The answer failed.')).toBeInTheDocument()
})

test('an answered question shows no leftover status', async () => {
  mockApi({
    'GET /v1/branches/b1': () => json({ branch, messages: [message('m1', 'user', 'Why pods?'), message('m2', 'assistant', 'Pods group containers.')] }),
    'GET /v1/branches/b1/messages/latest': () => json(message('m2', 'assistant', 'Pods group containers.')),
  })
  renderBranch()
  expect(await screen.findByText('Pods group containers.')).toBeInTheDocument()
  expect(screen.queryByText('Stopped; this answer was not saved.')).toBeNull()
  expect(screen.queryByText('The answer failed.')).toBeNull()
})

test('an answer committed between the two first requests still appears', async () => {
  // The branch was read just before the commit, the latest answer just after: no poll will run.
  const question = message('m1', 'user', 'Why pods?')
  const answer = message('m2', 'assistant', 'Pods group containers.')
  let reads = 0
  mockApi({
    'GET /v1/branches/b1': () => json({ branch, messages: reads++ === 0 ? [question] : [question, answer] }),
    'GET /v1/branches/b1/messages/latest': () => json(answer),
  })
  renderBranch()
  expect(await screen.findByText('Pods group containers.')).toBeInTheDocument()
  expect(reads).toBe(2)
})

test('a question whose answer was stopped can be answered again from the page', async () => {
  const question = message('m1', 'user', 'Why pods?')
  const calls = mockApi({
    'GET /v1/branches/b1': () => json({ branch, messages: [question] }),
    'GET /v1/branches/b1/messages/latest': () => json(message('m2', 'assistant', '', 'aborted')),
    'POST /v1/messages/m2/retry': () =>
      sse([
        ['path', { step: 'scope', status: 'ok', detail: { message_id: 'm3' } }],
        ['token', { text: 'Pods group containers.' }],
        ['done', { message_id: 'm3', source: 'llm', usage: { input: 1, output: 2 }, path: [], warnings: [] }],
      ]),
  })
  renderBranch()
  expect(await screen.findByText('Stopped; this answer was not saved.')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Pods group containers.')).toBeInTheDocument()
  expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual(['/v1/messages/m2/retry'])
  // The question is not asked a second time.
  expect(screen.getAllByText('Why pods?', { selector: 'p, li, div' }).filter((el) => el.closest('ol'))).toHaveLength(1)
})

test('an imported branch names its chat and links to the rest of it', async () => {
  const origin = {
    provider: 'chatgpt', conversation_title: 'Rust chat', started_at: '2025-03-01T10:00:00Z',
    others: [{ branch_id: 'b7', node_id: 'n3', topic_id: 't1', title: 'Lifetimes' }],
  }  // prettier-ignore
  mockApi({
    'GET /v1/branches/b1': () => json({ branch: { ...branch, kind: 'imported' }, import_origin: origin, messages: [message('m1', 'user', 'Why pods?')] }),
    'GET /v1/branches/b1/messages/latest': () => json(null),
  })
  renderBranch()
  expect(await screen.findByText(/Imported from ChatGPT · “Rust chat”/)).toBeInTheDocument()
  const link = screen.getByRole('link', { name: 'Lifetimes' })
  expect(link).toHaveAttribute('href', '/topics/t1/nodes/n3/branches/b7')
})
