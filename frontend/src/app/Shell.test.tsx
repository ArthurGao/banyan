import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { Shell } from '@/app/Shell'
import { json, mockApi, renderWithApp } from '@/test/api'

afterEach(() => vi.restoreAllMocks())

const meta = (llm_choice: boolean, chat_import_enabled = false) => () =>
  json({ edition: llm_choice ? 'client' : 'server', memory_editing: llm_choice, web_search: false, llm_choice, chat_import_enabled })
const quiet = { 'GET /v1/memory/candidates': () => json({ items: [], next_cursor: null }), 'GET /health': () => json({ status: 'ok', components: {} }) }

test('the menu offers the AI choice in the client edition', async () => {
  mockApi({ ...quiet, 'GET /v1/meta': meta(true) })
  renderWithApp(<Shell />)
  await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(await screen.findByRole('menuitem', { name: 'AI' })).toBeInTheDocument()
})

test('the server edition has no AI choice in the menu', async () => {
  mockApi({ ...quiet, 'GET /v1/meta': meta(false) })
  renderWithApp(<Shell />)
  await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(await screen.findByRole('menuitem', { name: 'Usage' })).toBeInTheDocument()
  expect(screen.queryByRole('menuitem', { name: 'AI' })).toBeNull()
})

test('the menu offers chat import only when it is enabled', async () => {
  mockApi({ ...quiet, 'GET /v1/meta': meta(false, true) })
  const { unmount } = renderWithApp(<Shell />)
  await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(await screen.findByRole('menuitem', { name: 'Import chats' })).toBeInTheDocument()
  unmount()
  vi.restoreAllMocks()

  mockApi({ ...quiet, 'GET /v1/meta': meta(false, false) })
  renderWithApp(<Shell />)
  await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(await screen.findByRole('menuitem', { name: 'Usage' })).toBeInTheDocument()
  expect(screen.queryByRole('menuitem', { name: 'Import chats' })).toBeNull()
})
