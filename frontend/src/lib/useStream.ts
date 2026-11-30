// One SSE stream at a time per component: progressive state from the events. `stop()` tells the
// server to stop the answer (it becomes `aborted`) and lets go of the request; unmount only lets go:
// the answer is finished and saved on the server and the page shows it on return (design §9).
import { useCallback, useEffect, useReducer, useRef } from 'react'
import { api } from '@/api/endpoints'
import { answerOf, initialStream, reduceStream, type StreamEvent, type StreamState } from '@/api/sse'
import i18n from '@/i18n'
import { isStatus, toastError } from '@/lib/errors'

type Action = { type: 'start' } | { type: 'event'; e: StreamEvent } | { type: 'end'; phase: 'aborted' | 'lost' }

function reduce(state: StreamState, a: Action): StreamState {
  switch (a.type) {
    case 'start':
      return { ...initialStream, phase: 'streaming' }
    case 'event':
      return reduceStream(state, a.e)
    case 'end':
      // A stream that ended without `done` or `error` was lost: the caller fetches the latest message.
      return state.phase === 'streaming' ? { ...state, phase: a.phase === 'aborted' ? 'aborted' : 'error' } : state
  }
}

export type Outcome = 'done' | 'error' | 'aborted' | 'lost'
export type StreamRunner = (onEvent: (e: StreamEvent) => void, signal: AbortSignal) => Promise<void>

export function useStream() {
  const [state, dispatch] = useReducer(reduce, initialStream)
  const controller = useRef<AbortController | null>(null)

  // The answer being streamed, once its first event named it: what `stop()` stops. A ref beside
  // `state.messageId`, because a stop can come before the render that would show it.
  const messageId = useRef<string | null>(null)

  // Leaving the page lets go of the request. StrictMode's simulated unmount remounts synchronously,
  // so the abort waits a microtask and is skipped when the component is back.
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      queueMicrotask(() => {
        if (!mounted.current) controller.current?.abort()
      })
    }
  }, [])

  /** Runs a stream to its end. HTTP errors before the stream opens (404, 409, 422) are thrown. */
  const start = useCallback(async (run: StreamRunner): Promise<Outcome> => {
    controller.current?.abort()
    const ctrl = new AbortController()
    controller.current = ctrl
    messageId.current = null
    dispatch({ type: 'start' })
    let last: StreamEvent['event'] | null = null
    const onEvent = (e: StreamEvent) => {
      last = e.event
      messageId.current = answerOf(e) ?? messageId.current
      dispatch({ type: 'event', e })
    }
    try {
      await run(onEvent, ctrl.signal)
    } catch (err) {
      if (ctrl.signal.aborted) {
        dispatch({ type: 'end', phase: 'aborted' })
        return 'aborted'
      }
      if (last === null) {
        dispatch({ type: 'end', phase: 'lost' })
        throw err
      }
    } finally {
      if (controller.current === ctrl) controller.current = null
    }
    if (last === 'done') return 'done'
    if (last === 'error') return 'error'
    dispatch({ type: 'end', phase: 'lost' })
    return 'lost'
  }, [])

  const stop = useCallback(() => {
    if (!controller.current) return
    // Not an answer (the outline), or stopped before its first event: letting go is all there is.
    if (messageId.current) void api.stopMessage(messageId.current).catch(toastError)
    controller.current.abort()
  }, [])

  return { state, start, stop }
}

/** Runs a stream and reports what the page does not show: a lost stream (it may still have
 * committed: refresh after this) and an HTTP error before the stream opened. A 409 goes to
 * `onConflict` when given (another answer is already streaming there). */
export async function runStream(
  start: (run: StreamRunner) => Promise<Outcome>,
  runner: StreamRunner,
  onConflict?: () => void,
): Promise<Outcome | null> {
  try {
    const outcome = await start(runner)
    if (outcome === 'lost') toastError(i18n.t('branch.failed'))
    return outcome
  } catch (e) {
    if (onConflict && isStatus(e, 409)) onConflict()
    else toastError(e)
    return null
  }
}
