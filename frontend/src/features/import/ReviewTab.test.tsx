import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import type { ImportReviewOut, ImportRunOut, ImportSegmentOut } from '@/api/generated'
import { ReviewTab } from '@/features/import/ReviewTab'
import { json, mockApi, renderWithApp } from '@/test/api'

afterEach(() => vi.restoreAllMocks())

const RUN: ImportRunOut = {
  id: 'run-1',
  provider: 'chatgpt',
  status: 'review',
  finished: false,
  created_at: '2026-12-05T10:00:00Z',
  token_budget: 80000,
  estimate: { tokens: 50000, basis: 'chars' },
  stats: { total: 3, new: 3, continued: 0, edited: 0, unchanged: 0, unparseable: [] },
  conversation_ids: ['c1', 'c2', 'c9'],
}

const seg = (id: string, title: string, placement: ImportSegmentOut['placement'], extra: Partial<ImportSegmentOut> = {}): ImportSegmentOut => ({
  id, conversation_id: 'c1', conversation_title: 'Rust chat', seq: 0, title, summary: '', learning: true,
  segment_failed: false, placement, turns: [0, 1], card_count: 0, ...extra,
})  // prettier-ignore

const REVIEW: ImportReviewOut = {
  topics: [
    {
      id: 't1',
      title: 'Rust',
      nodes: [
        { id: 'n1', parent_id: null, depth: 0, position: 0, title: 'Ownership' },
        { id: 'n2', parent_id: 'n1', depth: 1, position: 0, title: 'Borrowing' },
      ],
    },
    { id: 't2', title: 'Gardening', nodes: [{ id: 'n9', parent_id: null, depth: 0, position: 0, title: 'Roses' }] },
  ],
  drafts: [{ key: 'd1', title: 'Async', goal: '', language: 'en' }],
  draft_nodes: [
    { key: 'e1', draft_topic_key: 'd1', topic_id: null, parent_key: null, parent_node_id: null, title: 'Event loop', summary: '', position: 0, depth: 0 },
  ],
  segments: [
    seg('s1', 'Futures', { kind: 'draft', key: 'e1' }),
    seg('s2', 'Lifetimes', { kind: 'node', node_id: 'n2' }, { segment_failed: true }),
    seg('s3', 'Misc', { kind: 'unsorted' }),
    seg('s4', 'Email', { kind: 'skip' }),
  ],
  failed_conversations: [{ id: 'c9', title: 'Broken chat' }],
  retrying: [],
  stale: 0,
  apply_failed: false,
}

const titles = (section: HTMLElement) => within(section).queryAllByTestId('segment').map((r) => r.dataset.title)

function section(name: string) {
  return screen.getByRole('region', { name })
}

test('segments are listed under their nodes', async () => {
  mockApi({ 'GET /v1/imports/chats/run-1/review': () => json(REVIEW) })
  renderWithApp(<ReviewTab run={RUN} />)
  const draft = await screen.findByRole('region', { name: 'Async' })
  expect(within(draft).getByText('New topic')).toBeInTheDocument()
  expect(titles(draft)).toEqual(['Futures'])
  expect(titles(section('Rust'))).toEqual(['Lifetimes'])
  expect(within(section('Rust')).getByText('1.1 Borrowing')).toBeInTheDocument()
  expect(within(section('Rust')).queryByText('1 Ownership')).toBeNull() // receives nothing
  expect(screen.queryByRole('region', { name: 'Gardening' })).toBeNull()
  expect(titles(section('Unsorted'))).toEqual(['Misc'])
  expect(titles(section('Skipped'))).toEqual(['Email'])
  expect(within(section('Could not be segmented')).getByText('Broken chat')).toBeInTheDocument()
  expect(within(section('Rust')).getByText('Not split by topic')).toBeInTheDocument()
})

test('moving a segment sends the placement', async () => {
  let moved = false
  const calls = mockApi({
    'GET /v1/imports/chats/run-1/review': () =>
      json(moved ? { ...REVIEW, segments: REVIEW.segments.map((g) => (g.id === 's3' ? { ...g, placement: { kind: 'node', node_id: 'n2' } } : g)) } : REVIEW),
    'GET /v1/imports/chats/run-1/segments/s3': () =>
      json({ id: 's3', title: 'Misc', turns: [{ role: 'user', content_md: 'What is **Pin**?', created_at: null }] }),
    'PATCH /v1/imports/chats/run-1/segments/s3': () => {
      moved = true
      return json(seg('s3', 'Misc', { kind: 'node', node_id: 'n2' }))
    },
  })
  renderWithApp(<ReviewTab run={RUN} />)
  await userEvent.click(await screen.findByRole('button', { name: /Misc/ }))
  const preview = await screen.findByRole('dialog', { name: 'Misc' })
  expect(await within(preview).findByText('Pin')).toBeInTheDocument()
  await userEvent.click(within(preview).getByRole('button', { name: 'Move to…' }))
  const picker = await screen.findByRole('dialog', { name: 'Move to…' })
  await userEvent.click(within(picker).getByRole('button', { name: '1.1 Borrowing' }))
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ kind: 'node', node_id: 'n2' }])
  })
  await waitFor(() => {
    expect(titles(section('Rust'))).toEqual(['Lifetimes', 'Misc'])
  })
})

test('deleting a draft asks first and sends DELETE', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats/run-1/review': () => json(REVIEW),
    'DELETE /v1/imports/chats/run-1/drafts/d1': () => new Response(null, { status: 204 }),
  })
  renderWithApp(<ReviewTab run={RUN} />)
  const draft = await screen.findByRole('region', { name: 'Async' })
  await userEvent.click(within(draft).getByRole('button', { name: 'Delete topic' }))
  const dialog = await screen.findByRole('dialog')
  expect(calls.filter((c) => c.method === 'DELETE')).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/v1/imports/chats/run-1/drafts/d1'])
  })
})

test('renaming a draft node saves on Enter', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats/run-1/review': () => json(REVIEW),
    'PUT /v1/imports/chats/run-1/draft-nodes/e1': () => json({ ...REVIEW.draft_nodes[0], title: 'Executors' }),
  })
  renderWithApp(<ReviewTab run={RUN} />)
  const name = await screen.findByRole('textbox', { name: 'Rename Event loop' })
  await userEvent.clear(name)
  await userEvent.type(name, 'Executors{Enter}')
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'PUT').map((c) => c.body)).toEqual([
      { title: 'Executors', summary: '', draft_topic_key: 'd1', topic_id: null, parent_key: null, parent_node_id: null, position: 0 },
    ])
  })
})

test('build trees sends the project', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats/run-1/review': () => json(REVIEW),
    'GET /v1/projects': () => json([{ id: 'p1', title: 'Work', created_at: '2026-12-01T00:00:00Z', topic_count: 0 }]),
    'POST /v1/imports/chats/run-1/apply': () => json({ ...RUN, status: 'applying' }, 202),
  })
  renderWithApp(<ReviewTab run={RUN} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Build trees' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.click(within(dialog).getByRole('combobox', { name: 'Project for new topics' }))
  await userEvent.click(await screen.findByRole('option', { name: 'Work' }))
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Build trees' }))
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([{ project_id: 'p1' }])
  })
})

test('stale placements are announced', async () => {
  mockApi({ 'GET /v1/imports/chats/run-1/review': () => json({ ...REVIEW, stale: 2 }) })
  renderWithApp(<ReviewTab run={RUN} />)
  expect(await screen.findByText('2 segments lost their place because the outline changed; they are in Unsorted.')).toBeInTheDocument()
})

test('retry a failed conversation', async () => {
  const calls = mockApi({
    'GET /v1/imports/chats/run-1/review': () => json(REVIEW),
    'POST /v1/imports/chats/run-1/conversations/c9/retry': () => json(null, 202),
  })
  renderWithApp(<ReviewTab run={RUN} />)
  await userEvent.click(await screen.findByRole('button', { name: 'Retry Broken chat' }))
  await waitFor(() => {
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual(['/v1/imports/chats/run-1/conversations/c9/retry'])
  })
})

/** The run as the page polls it: its status changes while the review tab stays open. */
function Polled({ from, to }: { from: ImportRunOut['status']; to: ImportRunOut['status'] }) {
  const [status, setStatus] = useState(from)
  return (
    <>
      <button type="button" onClick={() => { setStatus(to) }}>poll</button>
      <ReviewTab run={{ ...RUN, status }} />
    </>
  )
}

test('a build sent back to review refetches the review and shows why', async () => {
  let applied = false
  mockApi({ 'GET /v1/imports/chats/run-1/review': () => json({ ...REVIEW, stale: applied ? 2 : 0 }) })
  renderWithApp(<Polled from="applying" to="review" />)
  await screen.findByRole('region', { name: 'Async' })
  applied = true // the apply found a deleted target
  await userEvent.click(screen.getByRole('button', { name: 'poll' }))
  expect(await screen.findByText('2 segments lost their place because the outline changed; they are in Unsorted.')).toBeInTheDocument()
})

test('a failed build is announced', async () => {
  mockApi({ 'GET /v1/imports/chats/run-1/review': () => json({ ...REVIEW, apply_failed: true }) })
  renderWithApp(<ReviewTab run={RUN} />)
  expect(await screen.findByText('Building the trees failed; nothing was built. Try again.')).toBeInTheDocument()
})

test('a conversation being retried is listed, and the build waits for it', async () => {
  mockApi({
    'GET /v1/imports/chats/run-1/review': () => json({ ...REVIEW, failed_conversations: [], retrying: [{ id: 'c9', title: 'Broken chat' }] }),
  })
  renderWithApp(<ReviewTab run={RUN} />)
  expect(await screen.findByText('Segmenting again: Broken chat')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry Broken chat' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Build trees' })).toBeDisabled()
})
