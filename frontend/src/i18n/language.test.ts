import { afterEach, expect, test, vi } from 'vitest'
import i18n, { setLanguage, storedLanguage } from '@/i18n'

afterEach(async () => {
  vi.restoreAllMocks()
  await i18n.changeLanguage('en') // the suite reads English (test/setup.ts)
})

// English is the default whatever the browser says (owner 2026-12-01); Chinese only by choice.
test('a Chinese browser with nothing stored gets English', () => {
  vi.spyOn(navigator, 'language', 'get').mockReturnValue('zh-CN')
  vi.spyOn(navigator, 'languages', 'get').mockReturnValue(['zh-CN'])
  expect(storedLanguage()).toBe('en')
})

test('the value the old detector cached on its own is ignored', () => {
  localStorage.setItem('banyan.lang', 'zh')
  expect(storedLanguage()).toBe('en')
})

test('choosing English switches and remembers it', async () => {
  await setLanguage('en')
  expect(i18n.resolvedLanguage).toBe('en')
  expect(localStorage.getItem('banyan.language')).toBe('en')
  expect(storedLanguage()).toBe('en')
  await setLanguage('zh')
  expect(i18n.resolvedLanguage).toBe('zh')
  expect(storedLanguage()).toBe('zh')
})
