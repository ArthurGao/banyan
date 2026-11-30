import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { initialStream, type StreamState } from '@/api/sse'
import { StreamingMessage } from '@/features/message/StreamingMessage'

const failed = (code: string, message: string): StreamState => ({ ...initialStream, phase: 'error', error: { code, message } })

test('an offline connector shows what to do instead of the raw error, and Retry stays', async () => {
  const retry = vi.fn()
  const raw = 'node.explain failed (provider): the subscription connector is offline'
  render(<StreamingMessage state={failed('connector_offline', raw)} onStop={() => undefined} onRetry={retry} />)
  expect(
    screen.getByText('The answer failed. Your computer is offline: start liteaicli connect on it, then retry.'),
  ).toBeInTheDocument()
  expect(screen.queryByText(raw, { exact: false })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(retry).toHaveBeenCalledTimes(1)
})

test('another failure still shows the server message', () => {
  render(<StreamingMessage state={failed('role_timeout', 'answer.compose failed (timeout): ')} onStop={() => undefined} />)
  expect(screen.getByText('The answer failed. answer.compose failed (timeout):')).toBeInTheDocument()
})

const streaming = (text: string): StreamState => ({ ...initialStream, phase: 'streaming', step: 'answer', text })

test('before the first token, the step is named and a placeholder stands where the answer will be', () => {
  render(<StreamingMessage state={streaming('')} onStop={() => undefined} />)
  expect(screen.getByRole('status')).toHaveTextContent('Writing the answer…')
  expect(screen.getByTestId('stream-placeholder')).toBeInTheDocument()
  expect(screen.queryByText('Still writing…')).toBeNull()
})

test('while tokens arrive, the end of the text says more is coming', () => {
  render(<StreamingMessage state={streaming('Pods are the unit.')} onStop={() => undefined} />)
  expect(screen.getByText('Pods are the unit.')).toBeInTheDocument()
  expect(screen.getByText('Still writing…')).toBeInTheDocument()
  expect(screen.queryByTestId('stream-placeholder')).toBeNull()
})

test('a stopped stream no longer says it is writing', () => {
  render(<StreamingMessage state={{ ...streaming('Pods are'), phase: 'aborted' }} onStop={() => undefined} />)
  expect(screen.getByText('Stopped; this answer was not saved.')).toBeInTheDocument()
  expect(screen.queryByText('Still writing…')).toBeNull()
  expect(screen.queryByRole('status')).toBeNull()
})
