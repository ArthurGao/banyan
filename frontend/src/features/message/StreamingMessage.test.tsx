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
