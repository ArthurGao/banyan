import { screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { SourceBadge } from '@/components/SourceBadge'
import { renderWithApp } from '@/test/api'

test('an answer imported from a chat names its provider', () => {
  renderWithApp(<SourceBadge source="imported" provenance="import:chatgpt:gpt-4o" />)
  expect(screen.getByText('Imported · ChatGPT')).toBeInTheDocument()
})

test('a Claude chat with no model still names Claude', () => {
  renderWithApp(<SourceBadge source="imported" provenance="import:claude:unknown" />)
  expect(screen.getByText('Imported · Claude')).toBeInTheDocument()
})

test('an imported document keeps its file name', () => {
  renderWithApp(<SourceBadge source="imported" file="x.md" provenance="import:md:x.md" />)
  expect(screen.getByText('Imported · x.md')).toBeInTheDocument()
})
