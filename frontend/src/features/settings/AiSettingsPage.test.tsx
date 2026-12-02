import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import { AiSettingsPage } from '@/features/settings/AiSettingsPage'
import { json, mockApi, renderWithApp } from '@/test/api'

afterEach(() => vi.restoreAllMocks())

const WARNING = "Gemini runs through Antigravity CLI, whose terms forbid using it as a model backend for other software, which is what Banyan does; your Antigravity access may be suspended for it (your Google account is not affected). Choose Gemini only if you accept that."
const option = (id: string, label: string, ready = true, problems: string[] = []) => ({
  id, label, strong_model: `${id}-strong`, cheap_model: `${id}-cheap`, ready, problems,
  warning: id === 'gemini' ? WARNING : null,
})
const view = (chosen = 'claude', accepted = false, codexReady = true) => ({
  chosen,
  gemini_warning_accepted: accepted,
  options: [
    option('claude', 'Claude'),
    option('codex', 'ChatGPT (Codex)', codexReady, codexReady ? [] : ['not signed in: run `codex login`']),
    option('gemini', 'Gemini'),
  ],
})

test('lists each AI with its models; one that is not ready says why and cannot be chosen', async () => {
  mockApi({ 'GET /v1/settings/llm': () => json(view('claude', false, false)) })
  renderWithApp(<AiSettingsPage />)

  const claude = await screen.findByRole('radio', { name: /Claude/ })
  expect(claude).toBeChecked()
  expect(screen.getByText('claude-strong')).toBeInTheDocument()
  expect(screen.getByText('claude-cheap')).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /ChatGPT \(Codex\)/ })).toBeDisabled()
  expect(screen.getByText('not signed in: run `codex login`')).toBeInTheDocument()
})

test('a ready AI is chosen at once', async () => {
  const calls = mockApi({
    'GET /v1/settings/llm': () => json(view()),
    'PUT /v1/settings/llm': () => json(view('codex')),
  })
  renderWithApp(<AiSettingsPage />)

  await userEvent.click(await screen.findByRole('radio', { name: /ChatGPT \(Codex\)/ }))

  await waitFor(() => { expect(calls).toContainEqual({ method: 'PUT', path: '/v1/settings/llm', body: { cli: 'codex', accept_gemini_warning: false } }) })
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('Gemini shows the warning first; cancelling keeps the choice', async () => {
  const calls = mockApi({ 'GET /v1/settings/llm': () => json(view()) })
  renderWithApp(<AiSettingsPage />)

  await userEvent.click(await screen.findByRole('radio', { name: /Gemini/ }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('suspended')
  expect(dialog).toHaveTextContent('Use Gemini at the risk of your Antigravity access?')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))

  expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  expect(screen.getByRole('radio', { name: /Claude/ })).toBeChecked()
})

test('Gemini is chosen once the warning is accepted', async () => {
  const calls = mockApi({
    'GET /v1/settings/llm': () => json(view()),
    'PUT /v1/settings/llm': () => json(view('gemini', true)),
  })
  renderWithApp(<AiSettingsPage />)

  await userEvent.click(await screen.findByRole('radio', { name: /Gemini/ }))
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'I accept the risk' }))

  await waitFor(() => { expect(calls).toContainEqual({ method: 'PUT', path: '/v1/settings/llm', body: { cli: 'gemini', accept_gemini_warning: true } }) })
})

test('Gemini accepted before is chosen without asking again', async () => {
  const calls = mockApi({
    'GET /v1/settings/llm': () => json(view('claude', true)),
    'PUT /v1/settings/llm': () => json(view('gemini', true)),
  })
  renderWithApp(<AiSettingsPage />)

  await userEvent.click(await screen.findByRole('radio', { name: /Gemini/ }))

  await waitFor(() => { expect(calls).toContainEqual({ method: 'PUT', path: '/v1/settings/llm', body: { cli: 'gemini', accept_gemini_warning: false } }) })
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a refused switch is reported, not hidden', async () => {
  mockApi({
    'GET /v1/settings/llm': () => json(view()),
    'PUT /v1/settings/llm': () => json({ title: 'cli_not_ready', detail: 'ChatGPT (Codex) is not ready: not found on PATH' }, 409),
  })
  renderWithApp(<AiSettingsPage />)

  await userEvent.click(await screen.findByRole('radio', { name: /ChatGPT \(Codex\)/ }))

  expect(await screen.findByText(/not found on PATH/)).toBeInTheDocument()
})
