import { expect, test } from 'vitest'
import { answeredBy } from './provenance'

test('shows the step that wrote the answer, its provider and its model, not the whole chain', () => {
  expect(answeredBy('judge.freshness:gateway:claude-sub,judge.sufficiency:gateway:claude-sub,answer.from_kb:gateway:claude-sub')).toBe(
    'answer.from_kb · gateway · claude-sub',
  )
  expect(answeredBy('node.explain:ollama:qwen3:8b')).toBe('node.explain · ollama · qwen3:8b')
})

test('the provider tells a subscription CLI answer from an API one', () => {
  expect(answeredBy('node.explain:aicli:claude-sonnet-5-5')).toBe('node.explain · aicli · claude-sonnet-5-5')
  expect(answeredBy('node.explain:anthropic:claude-sonnet-5-5')).toBe('node.explain · anthropic · claude-sonnet-5-5')
})
