import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { ImportConversationOut, ImportRunOut } from '@/api/generated'
import { ImportPage } from '@/features/import/ImportPage'
import { json, mockApi, renderWithApp } from '@/test/api'

afterEach(() => vi.restoreAllMocks())

const conv = (id: string, title: string, state: ImportConversationOut['state'], pending: number): ImportConversationOut => ({
  id, title, state, last_message_at: '2025-03-01T10:00:00Z', pending_turns: pending, pending_chars: pending * 100, selected: pending > 0,
})  // prettier-ignore

const CONVERSATIONS = [
  conv('c1', 'Thread pools', 'new', 4),
  conv('c2', 'Borrow checker', 'new', 2),
  conv('c3', 'Async Rust', 'continued', 2),
  conv('c4', 'Email draft', 'unchanged', 0),
]

const RUN: ImportRunOut = {
  id: 'run-1',
  provider: 'chatgpt',
  status: 'parsed',
  finished: false,
  created_at: '2026-12-05T10:00:00Z',
  token_budget: 500000,
  estimate: { tokens: 12345, basis: 'chars' },
  stats: { total: 4, new: 2, continued: 1, edited: 0, unchanged: 1, unparseable: [{ title: 'Broken one', reason: 'no visible messages' }] },
  conversation_ids: ['c1', 'c2', 'c3'],
  conversations: CONVERSATIONS,
}

const file = (name: string) => new File(['{}'], name)

/** The Content-Type the POST was sent with (the mock records bodies, not headers). */
function postedType(): string | null {
  const post = vi.mocked(globalThis.fetch).mock.calls.find(([, init]) => init?.method === 'POST')
  return new Headers(post?.[1]?.headers).get('Content-Type')
}

async function upload(name: string) {
  await userEvent.upload(await screen.findByLabelText('Export file (zip or conversations.json)'), file(name))
}

test('uploading sends the file itself with its type, then shows the counts, the estimate and the list', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats': () => json([]),
    'POST /v1/imports/chats': () => json(RUN, 201),
    'GET /v1/imports/chats/run-1': () => json(RUN),
  })
  renderWithApp(<ImportPage />, '/import')
  await upload('export.zip')
  expect(await screen.findByText('2 new · 1 continued · 1 unchanged')).toBeInTheDocument()
  const post = calls.find((c) => c.method === 'POST')
  expect(post).toMatchObject({ path: '/v1/imports/chats', body: 'export.zip' })
  expect(postedType()).toBe('application/zip')
  expect(screen.getByText('About 12,345 tokens to process the selected conversations')).toBeInTheDocument()
  const rows = screen.getAllByRole('listitem').filter((li) => li.dataset.conversation)
  expect(rows.map((li) => li.dataset.conversation)).toEqual(['c1', 'c2', 'c3', 'c4'])
  expect(within(rows[2]!).getByText('Continued')).toBeInTheDocument()
  expect(within(rows[3]!).getByText('Unchanged')).toBeInTheDocument()
  expect(within(rows[3]!).queryByRole('checkbox')).toBeNull()
  expect(within(rows[0]!).getByRole('checkbox')).toBeChecked()
})

test('a conversations.json is sent as JSON', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats': () => json([]),
    'POST /v1/imports/chats': () => json(RUN, 201),
    'GET /v1/imports/chats/run-1': () => json(RUN),
  })
  renderWithApp(<ImportPage />, '/import')
  await upload('conversations.json')
  await screen.findByText('2 new · 1 continued · 1 unchanged')
  expect(calls.find((c) => c.method === 'POST')?.body).toBe('conversations.json')
  expect(postedType()).toBe('application/json')
})

test('unticking a row and saving sends the remaining selection', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats': () => json([{ ...RUN, conversations: null }]),
    'GET /v1/imports/chats/run-1': () => json(RUN),
    'PATCH /v1/imports/chats/run-1': (call) => json({ ...RUN, conversation_ids: (call.body as { conversation_ids: string[] }).conversation_ids }),
  })
  renderWithApp(<ImportPage />, '/import')
  const save = await screen.findByRole('button', { name: 'Save selection' })
  expect(save).toBeDisabled()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Borrow checker' }))
  await userEvent.click(save)
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ conversation_ids: ['c1', 'c3'] }])
  })
})

test('cancelling asks first, then cancels and returns to the upload', async () => {
  let cancelled = false
  const calls = mockApi({
    'GET /v1/imports/chats': () => json(cancelled ? [{ ...RUN, status: 'cancelled', finished: true, conversations: null }] : [{ ...RUN, conversations: null }]),
    'GET /v1/imports/chats/run-1': () => json(cancelled ? { ...RUN, status: 'cancelled', finished: true } : RUN),
    'PATCH /v1/imports/chats/run-1': () => {
      cancelled = true
      return json({ ...RUN, status: 'cancelled', finished: true })
    },
  })
  renderWithApp(<ImportPage />, '/import')
  await userEvent.click(await screen.findByRole('button', { name: 'Cancel import' }))
  const dialog = await screen.findByRole('dialog')
  expect(calls.filter((c) => c.method === 'PATCH')).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel import' }))
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ action: 'cancel' }])
  })
  expect(await screen.findByLabelText('Export file (zip or conversations.json)')).toBeInTheDocument()
})

test('an upload while another import is unfinished opens that import instead', async () => {
  // Started elsewhere (another tab, the CLI) after this page listed the imports.
  let started = false
  // Its own counts, so the summary below can only come from run-9.
  const other = { ...RUN, id: 'run-9', stats: { ...RUN.stats, new: 7 } }
  mockApi({
    'GET /v1/imports/chats': () => json(started ? [{ ...other, conversations: null }] : []),
    'GET /v1/imports/chats/run-9': () => json(other),
    'POST /v1/imports/chats': () => {
      started = true
      return json({ title: 'import_active', status: 409, detail: 'import run-9 is not finished' }, 409)
    },
  })
  renderWithApp(<ImportPage />, '/import')
  await upload('export.zip')
  expect(await screen.findByText('7 new · 1 continued · 1 unchanged')).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Thread pools' })).toBeChecked()
})

test('a file that is not an export says so', async () => {
  mockApi({
    'GET /v1/imports/chats': () => json([]),
    'POST /v1/imports/chats': () => json({ title: 'unsupported_export', status: 422, detail: 'the zip holds no conversations.json' }, 422),
  })
  renderWithApp(<ImportPage />, '/import')
  await upload('photos.zip')
  expect(await screen.findByText('This file is not a Claude or ChatGPT export.')).toBeInTheDocument()
})

test('conversations that could not be read are listed, folded', async () => {
  mockApi({ 'GET /v1/imports/chats': () => json([]), 'GET /v1/imports/chats/run-1': () => json(RUN) })
  renderWithApp(<ImportPage />, '/import?run=run-1')
  const summary = await screen.findByText('1 could not be read')
  const details = summary.closest('details')!
  expect(details.open).toBe(false)
  expect(within(details).getByText('Broken one — no visible messages')).toBeInTheDocument()
})

test('start sends the budget and shows progress', async () => {
  let started = false
  const running: ImportRunOut = {
    ...RUN, status: 'segmenting', token_budget: 80000, tokens_used: 0,
    progress: { conversations: 2, segmented: 1, failed: 0, batches: 0, grouped: 0 },
  }  // prettier-ignore
  const calls = mockApi({
    'GET /v1/imports/chats': () => json([{ ...RUN, conversations: null }]),
    'GET /v1/imports/chats/run-1': () => json(started ? running : RUN),
    'PATCH /v1/imports/chats/run-1': () => {
      started = true
      return json(running)
    },
  })
  renderWithApp(<ImportPage />, '/import')
  const budget = await screen.findByLabelText('Token budget')
  expect(budget).toHaveValue(500000)
  await userEvent.clear(budget)
  await userEvent.type(budget, '80000')
  await userEvent.click(screen.getByRole('button', { name: 'Start' }))
  expect(await screen.findByText('1 of 2 conversations segmented')).toBeInTheDocument()
  expect(calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ action: 'start', token_budget: 80000 }])
})

test('a run in review opens the review tab', async () => {
  mockApi({
    'GET /v1/imports/chats': () => json([]),
    'GET /v1/imports/chats/run-1': () => json({ ...RUN, status: 'review' }),
    'GET /v1/imports/chats/run-1/review': () =>
      json({ topics: [], drafts: [], draft_nodes: [], segments: [], failed_conversations: [], retrying: [], stale: 0, apply_failed: false }),
  })
  renderWithApp(<ImportPage />, '/import?run=run-1')
  const review = await screen.findByRole('tab', { name: 'Review' })
  expect(review).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tab', { name: 'Selection and progress' })).toHaveAttribute('aria-selected', 'false')
})

test('the review tab is disabled before the run reaches review', async () => {
  mockApi({ 'GET /v1/imports/chats': () => json([]), 'GET /v1/imports/chats/run-1': () => json(RUN) })
  renderWithApp(<ImportPage />, '/import?run=run-1')
  expect(await screen.findByRole('tab', { name: 'Review' })).toBeDisabled()
})

test('a built run stays on the review tab, where its topics are linked', async () => {
  mockApi({
    'GET /v1/imports/chats': () => json([]),
    'GET /v1/imports/chats/run-1': () => json({ ...RUN, status: 'done', finished: true }),
    'GET /v1/imports/chats/run-1/review': () =>
      json({ topics: [], drafts: [], draft_nodes: [], segments: [], failed_conversations: [], retrying: [], stale: 0, apply_failed: false }),
  })
  renderWithApp(<ImportPage />, '/import?run=run-1')
  expect(await screen.findByRole('link', { name: 'Open your topics' })).toBeInTheDocument()
})
