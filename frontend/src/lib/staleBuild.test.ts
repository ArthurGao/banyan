import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { reloadOnStaleBuild } from './staleBuild'

let stop: () => void
const reload = vi.fn()
const chunkMissing = () => {
  const event = new Event('vite:preloadError', { cancelable: true })
  window.dispatchEvent(event)
  return event
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date('2026-12-01T09:00:00Z') })
  sessionStorage.clear()
  reload.mockClear()
  stop = reloadOnStaleBuild(reload)
})
afterEach(() => {
  stop()
  vi.useRealTimers()
})

test('a chunk the server no longer has reloads the page once, without surfacing the error', () => {
  const event = chunkMissing()
  expect(reload).toHaveBeenCalledTimes(1)
  expect(event.defaultPrevented).toBe(true)
})

test('a chunk still missing right after the reload is a real failure: no reload loop', () => {
  chunkMissing()
  vi.advanceTimersByTime(5_000)
  const again = chunkMissing()
  expect(reload).toHaveBeenCalledTimes(1)
  expect(again.defaultPrevented).toBe(false)
})

test('a later deploy reloads again', () => {
  chunkMissing()
  vi.advanceTimersByTime(61_000)
  chunkMissing()
  expect(reload).toHaveBeenCalledTimes(2)
})
