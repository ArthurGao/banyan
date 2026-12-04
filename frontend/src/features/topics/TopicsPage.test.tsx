import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { ProjectOut, TopicSummary } from '@/api/generated'
import { TopicsPage } from '@/features/topics/TopicsPage'
import { json, mockApi, renderWithApp } from '@/test/api'
import { SUMMARY } from '@/test/fixtures'

afterEach(() => vi.restoreAllMocks())

const project = (id: string, title: string): ProjectOut => ({ id, title, created_at: '2026-12-03T00:00:00Z' })
const topic = (id: string, title: string, projectId: string | null): TopicSummary => ({ ...SUMMARY, id, title, project_id: projectId })

const headings = () => screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
const titlesIn = (name: string) =>
  within(screen.getByRole('region', { name })).getAllByRole('link').map((a) => a.firstElementChild?.textContent)  // the title, not the progress

test('topics are grouped by project, in project order, with the ungrouped ones last', async () => {
  mockApi({
    'GET /v1/projects': () => json([project('p1', 'Databases'), project('p2', 'Languages')]),
    'GET /v1/topics': () => json([topic('t1', 'Rust', null), topic('t2', 'RLS', 'p1'), topic('t3', 'Indexes', 'p1')]),
  })
  renderWithApp(<TopicsPage />)
  expect(await screen.findByRole('region', { name: 'Databases' })).toBeInTheDocument()
  expect(headings()).toEqual(['Databases', 'Languages', 'Not in a project'])
  expect(titlesIn('Databases')).toEqual(['RLS', 'Indexes'])
  expect(within(screen.getByRole('region', { name: 'Languages' })).getByText('No topics in this project yet.')).toBeInTheDocument()
  expect(titlesIn('Not in a project')).toEqual(['Rust'])
})

test('without projects the topics are one plain list', async () => {
  mockApi({ 'GET /v1/projects': () => json([]), 'GET /v1/topics': () => json([topic('t1', 'Rust', null)]) })
  renderWithApp(<TopicsPage />)
  expect(await screen.findByRole('link', { name: /Rust/ })).toBeInTheDocument()
  expect(screen.queryAllByRole('heading', { level: 2 })).toEqual([])
})

test('a new project is created and shows up as a group', async () => {
  let projects: ProjectOut[] = []
  const calls = mockApi({
    'GET /v1/projects': () => json(projects),
    'GET /v1/topics': () => json([topic('t1', 'Rust', null)]),
    'POST /v1/projects': () => {
      projects = [project('p1', 'Databases')]
      return json(projects[0], 201)
    },
  })
  renderWithApp(<TopicsPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'New project' }))
  await userEvent.type(screen.getByRole('textbox', { name: 'Project name' }), 'Databases')
  await userEvent.click(screen.getByRole('button', { name: 'Create' }))
  await waitFor(() => { expect(calls).toContainEqual({ method: 'POST', path: '/v1/projects', body: { title: 'Databases' } }) })
  expect(await screen.findByRole('region', { name: 'Databases' })).toBeInTheDocument()
})

test('deleting a project asks first, says the topics stay, then shows them ungrouped', async () => {
  let projects = [project('p1', 'Databases')]
  let topics = [topic('t2', 'RLS', 'p1')]
  const calls = mockApi({
    'GET /v1/projects': () => json(projects),
    'GET /v1/topics': () => json(topics),
    'DELETE /v1/projects/p1': () => {
      projects = []
      topics = [topic('t2', 'RLS', null)]
      return new Response(null, { status: 204 })
    },
  })
  renderWithApp(<TopicsPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Project actions: Databases' }))
  await userEvent.click(screen.getByRole('menuitem', { name: 'Delete project' }))
  expect(screen.getByRole('dialog')).toHaveTextContent('Its 1 topic(s) are kept')
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  await waitFor(() => { expect(calls).toContainEqual({ method: 'DELETE', path: '/v1/projects/p1', body: undefined }) })
  await waitFor(() => { expect(screen.queryByRole('region', { name: 'Databases' })).toBeNull() })
  expect(screen.getByRole('link', { name: /RLS/ })).toBeInTheDocument()
})

test('a project is renamed from its menu', async () => {
  const calls = mockApi({
    'GET /v1/projects': () => json([project('p1', 'Databases')]),
    'GET /v1/topics': () => json([]),
    'PATCH /v1/projects/p1': () => json(project('p1', 'Storage')),
  })
  renderWithApp(<TopicsPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Project actions: Databases' }))
  await userEvent.click(screen.getByRole('menuitem', { name: 'Rename' }))
  const name = screen.getByRole('textbox', { name: 'Project name' })
  expect(name).toHaveValue('Databases')
  await userEvent.clear(name)
  await userEvent.type(name, 'Storage')
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => { expect(calls).toContainEqual({ method: 'PATCH', path: '/v1/projects/p1', body: { title: 'Storage' } }) })
})

test('"New topic here" creates the topic in that project', async () => {
  const calls = mockApi({
    'GET /v1/projects': () => json([project('p1', 'Databases')]),
    'GET /v1/topics': () => json([]),
    'POST /v1/topics': () => json({ ...SUMMARY, id: 't9', project_id: 'p1' }, 201),
  })
  renderWithApp(<TopicsPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Project actions: Databases' }))
  await userEvent.click(screen.getByRole('menuitem', { name: 'New topic here' }))
  await userEvent.type(screen.getByRole('textbox', { name: 'What do you want to learn?' }), 'Indexes{Enter}')
  await userEvent.click(screen.getByRole('button', { name: 'Skip' }))
  await userEvent.click(screen.getByRole('button', { name: 'Beginner' }))
  await userEvent.click(screen.getByRole('button', { name: 'English' }))
  await userEvent.click(screen.getByRole('button', { name: 'Generate the outline' }))
  await waitFor(() => { expect(calls.find((c) => c.method === 'POST' && c.path === '/v1/topics')?.body).toMatchObject({ title: 'Indexes', project_id: 'p1' }) })
})

test('import document opens the import dialog, from the top and from a project', async () => {
  mockApi({ 'GET /v1/projects': () => json([project('p1', 'Databases')]), 'GET /v1/topics': () => json([]) })
  renderWithApp(<TopicsPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Import document' }))
  expect(await screen.findByRole('dialog', { name: 'Import a document' })).toBeInTheDocument()
  await userEvent.keyboard('{Escape}')
  await userEvent.click(screen.getByRole('button', { name: 'Project actions: Databases' }))
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Import a document here' }))
  expect(await screen.findByRole('dialog', { name: 'Import a document' })).toBeInTheDocument()
})
