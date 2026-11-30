import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/http'
import type { StreamEvent } from '@/api/sse'
import { useStream, type StreamRunner } from '@/lib/useStream'
import { mockApi } from '@/test/api'

afterEach(() => vi.restoreAllMocks())

const token = (id: string, text: string): StreamEvent => ({ id, event: 'token', data: { text } })
const done: StreamEvent = {
  id: '9', event: 'done', data: { message_id: 'm', source: 'llm', usage: { input: 1, output: 2 }, path: [], warnings: [] },
}

async function runWith(runner: StreamRunner) {
  const hook = renderHook(() => useStream())
  let outcome: unknown
  await act(async () => {
    outcome = await hook.result.current.start(runner).catch((e: unknown) => e)
  })
  return { outcome, state: hook.result.current.state, hook }
}

describe('useStream', () => {
  it('ends done with the streamed text', async () => {
    const { outcome, state } = await runWith((on) => {
      on(token('1', 'a'))
      on(token('2', 'b'))
      on(done)
      return Promise.resolve()
    })
    expect(outcome).toBe('done')
    expect(state).toMatchObject({ phase: 'done', text: 'ab' })
  })

  it('reports a stream that closed without done as lost', async () => {
    const { outcome, state } = await runWith((on) => {
      on(token('1', 'partial'))
      return Promise.resolve()
    })
    expect(outcome).toBe('lost')
    expect(state.phase).toBe('error')
  })

  it('reports a network failure mid-stream as lost', async () => {
    const { outcome } = await runWith((on) => {
      on(token('1', 'partial'))
      return Promise.reject(new TypeError('network error'))
    })
    expect(outcome).toBe('lost')
  })

  it('rethrows an HTTP error raised before the stream opened', async () => {
    const { outcome } = await runWith(() => Promise.reject(new ApiError(409, 'answer_streaming', null)))
    expect(outcome).toBeInstanceOf(ApiError)
  })

  it('stop() aborts the request', async () => {
    const hook = renderHook(() => useStream())
    let outcome: unknown
    await act(async () => {
      const running = hook.result.current.start(
        (on, signal) =>
          new Promise<void>((_, reject) => {
            on(token('1', 'x'))
            signal.addEventListener('abort', () => { reject(new DOMException('aborted', 'AbortError')); })
          }),
      )
      hook.result.current.stop()
      outcome = await running
    })
    expect(outcome).toBe('aborted')
    expect(hook.result.current.state.phase).toBe('aborted')
  })
})

describe('useStream lifetime', () => {
  const pending: StreamRunner = (on, signal) =>
    new Promise<void>((_, reject) => {
      on(token('1', 'x'))
      signal.addEventListener('abort', () => { reject(new DOMException('aborted', 'AbortError')); })
    })

  it('aborts the stream when the component unmounts', async () => {
    const hook = renderHook(() => useStream())
    let running!: Promise<unknown>
    act(() => {
      running = hook.result.current.start(pending)
    })
    hook.unmount()
    await expect(running).resolves.toBe('aborted')
  })

  const answering: StreamRunner = (on, signal) =>
    new Promise<void>((_, reject) => {
      on({ id: '1', event: 'path', data: { step: 'scope', status: 'ok', detail: { message_id: 'm1' } } })
      on(token('2', 'x'))
      signal.addEventListener('abort', () => { reject(new DOMException('aborted', 'AbortError')); })
    })

  it('stop() tells the server to stop the answer, then lets go of the request', async () => {
    const calls = mockApi({ 'POST /v1/messages/m1/stop': () => new Response(null, { status: 204 }) })
    const hook = renderHook(() => useStream())
    let outcome: unknown
    await act(async () => {
      const running = hook.result.current.start(answering)
      hook.result.current.stop()
      outcome = await running
    })
    expect(outcome).toBe('aborted')
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(['POST /v1/messages/m1/stop'])
    // It must outlive the page: the learner may leave right after stopping.
    expect(vi.mocked(fetch).mock.calls[0]?.[1]).toMatchObject({ method: 'POST', keepalive: true })
  })

  it('leaving the page lets go of the request without stopping the answer', async () => {
    const calls = mockApi({})
    const hook = renderHook(() => useStream())
    let running!: Promise<unknown>
    act(() => {
      running = hook.result.current.start(answering)
    })
    hook.unmount()
    await expect(running).resolves.toBe('aborted')
    expect(calls).toEqual([])
  })

  it('a stream started on mount survives StrictMode remounting', async () => {
    const { StrictMode, createElement, useEffect, useRef } = await import('react')
    const { render } = await import('@testing-library/react')
    let phase = ''
    let aborted = false
    // Like NodePage: start once from a mount effect, guarded by a ref.
    function Auto() {
      const { state, start } = useStream()
      const started = useRef(false)
      useEffect(() => {
        if (started.current) return
        started.current = true
        void start((on, signal) => {
          signal.addEventListener('abort', () => (aborted = true))
          return pending(on, signal)
        })
      })
      phase = state.phase
      return null
    }
    const view = render(createElement(StrictMode, null, createElement(Auto)))
    await act(() => new Promise((r) => setTimeout(r, 20)))
    expect(aborted).toBe(false)
    expect(phase).toBe('streaming')
    view.unmount()
    await act(() => new Promise((r) => setTimeout(r, 0)))
    expect(aborted).toBe(true)
  })
})
