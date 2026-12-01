import { afterEach, expect, test } from 'vitest'
import { ApiError } from '@/api/http'
import i18n from '@/i18n'
import { errorMessage, failureText } from '@/lib/errors'

afterEach(async () => {
  await i18n.changeLanguage('en') // the suite reads English (test/setup.ts)
})

// A role on the owner's subscription through lite-aicli (design §7.1, §9): the server's fixed
// English text is replaced by what the learner can do about it, in their language.
const OFFLINE = 'node.explain failed (provider): the subscription connector is offline'

test('an offline connector tells the learner to start liteaicli connect', async () => {
  expect(failureText('connector_offline', OFFLINE)).toBe(
    'Your computer is offline: start liteaicli connect on it, then retry.',
  )
  await i18n.changeLanguage('zh')
  expect(failureText('connector_offline', OFFLINE)).toBe('你的电脑离线：在电脑上启动 liteaicli connect 后重试。')
})

test('a reached daily limit says so', () => {
  expect(failureText('aicli_over_limit', 'x')).toBe("The subscription's daily limit is reached: try again tomorrow.")
  expect(failureText('aicli_busy', 'x')).toBe('The subscription is busy with other answers: try again in a moment.')
})

test('any other code keeps the server message', () => {
  expect(failureText('role_provider', 'provider down')).toBe('provider down')
  expect(failureText(null, 'provider down')).toBe('provider down')
})

test('a JSON request refused for the same reason reads the same', () => {
  expect(errorMessage(new ApiError(502, 'connector_offline', OFFLINE))).toBe(
    'Your computer is offline: start liteaicli connect on it, then retry.',
  )
  expect(errorMessage(new ApiError(502, 'role_provider', 'provider down'))).toBe('provider down')
  expect(errorMessage(new Error('plain'))).toBe('plain')
})
