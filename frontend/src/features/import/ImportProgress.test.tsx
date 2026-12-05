import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { ImportRunOut } from '@/api/generated'
import { ImportProgress } from '@/features/import/ImportProgress'
import { json, mockApi, renderWithApp } from '@/test/api'

afterEach(() => vi.restoreAllMocks())

const RUN: ImportRunOut = {
  id: 'run-1',
  provider: 'chatgpt',
  status: 'segmenting',
  finished: false,
  created_at: '2026-12-05T10:00:00Z',
  token_budget: 80000,
  tokens_used: 12000,
  estimate: { tokens: 50000, basis: 'chars' },
  stats: { total: 2, new: 2, continued: 0, edited: 0, unchanged: 0, unparseable: [] },
  conversation_ids: ['c1', 'c2'],
  progress: { conversations: 2, segmented: 1, failed: 0, batches: 0, grouped: 0 },
}

function patches(calls: { method: string; body: unknown }[]) {
  return calls.filter((c) => c.method === 'PATCH').map((c) => c.body)
}

test('shows segmenting progress and tokens against the budget', () => {
  renderWithApp(<ImportProgress run={RUN} />)
  const panel = screen.getByRole('region', { name: 'Import progress' })
  expect(panel.dataset.importStatus).toBe('segmenting')
  expect(within(panel).getByText('1 of 2 conversations segmented')).toBeInTheDocument()
  expect(within(panel).getByText('12,000 of 80,000 tokens')).toBeInTheDocument()
})

test('grouping shows the batches, and failed conversations are counted', () => {
  const run = { ...RUN, status: 'grouping' as const, progress: { conversations: 2, segmented: 1, failed: 1, batches: 3, grouped: 1 } }
  renderWithApp(<ImportProgress run={run} />)
  expect(screen.getByText('1 of 3 batches grouped')).toBeInTheDocument()
  expect(screen.getByText('1 conversation could not be segmented')).toBeInTheDocument()
})

test('pause and resume toggle', async () => {
  const calls = mockApi({ 'PATCH /v1/imports/chats/run-1': () => json({ ...RUN, status: 'paused' }) })
  const { unmount } = renderWithApp(<ImportProgress run={RUN} />)
  expect(screen.queryByRole('button', { name: 'Resume' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Pause' }))
  await waitFor(() => {
    expect(patches(calls)).toEqual([{ action: 'pause' }])
  })
  unmount()
  renderWithApp(<ImportProgress run={{ ...RUN, status: 'paused' }} />)
  expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Resume' }))
  await waitFor(() => {
    expect(patches(calls)).toEqual([{ action: 'pause' }, { action: 'resume' }])
  })
})

test('budget exhausted offers add budget', async () => {
  const calls = mockApi({ 'PATCH /v1/imports/chats/run-1': () => json(RUN) })
  renderWithApp(<ImportProgress run={{ ...RUN, status: 'budget_exhausted', tokens_used: 80000 }} />)
  expect(screen.getByText('Budget used up')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Add budget' }))
  await userEvent.type(screen.getByLabelText('Tokens to add'), '20000')
  await userEvent.click(screen.getByRole('button', { name: 'Add' }))
  await waitFor(() => {
    expect(patches(calls)).toEqual([{ add_budget: 20000 }])
  })
})

test('cancel asks first', async () => {
  const calls = mockApi({ 'PATCH /v1/imports/chats/run-1': () => json({ ...RUN, status: 'cancelled', finished: true }) })
  renderWithApp(<ImportProgress run={RUN} />)
  await userEvent.click(screen.getByRole('button', { name: 'Cancel import' }))
  const dialog = await screen.findByRole('dialog')
  expect(patches(calls)).toEqual([])
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel import' }))
  await waitFor(() => {
    expect(patches(calls)).toEqual([{ action: 'cancel' }])
  })
})
