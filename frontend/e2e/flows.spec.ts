import { readFileSync, writeFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

// The main flows of design §12 on the three viewports, against the real backend with fakes
// (e2e/serve.sh: FakeLLM, FakeSteward, no web). English UI so the selectors read the en strings.
const TOKEN = 'e2e-token-not-a-secret-0123'

test.beforeEach(async ({ page }) => {
  await page.addInitScript((token) => {
    localStorage.setItem('banyan.token', token)
    localStorage.setItem('banyan.language', 'en')
  }, TOKEN)
})

async function noHorizontalScroll(page: Page) {
  // On failure, name the elements that stick out past the right edge.
  const wide = await page.evaluate(() =>
    [...document.querySelectorAll('body *')]
      .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1)
      .slice(0, 5)
      .map((el) => `${el.tagName.toLowerCase()}.${(el.getAttribute('class') ?? '').slice(0, 60)}`),
  )
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow, wide.join('\n')).toBeLessThanOrEqual(0)
  // Nor up and down: panes scroll on their own, so the composer sticks to the bottom of its pane.
  const tall = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)
  expect(tall, 'the page itself scrolls vertically').toBeLessThanOrEqual(0)
}

async function createTopic(page: Page, title: string) {
  await page.goto('/')
  await page.getByRole('button', { name: 'New topic' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox', { name: 'What do you want to learn?' }).fill(title)
  await dialog.getByRole('button', { name: 'Next' }).click()
  await dialog.getByRole('button', { name: 'Skip' }).click()
  await dialog.getByRole('button', { name: 'Some background' }).click()
  await dialog.getByRole('button', { name: 'English' }).click()
  await dialog.getByRole('button', { name: 'Generate the outline' }).click()
  // The outline streams in, then the editor shows it.
  await expect(page.getByRole('button', { name: 'Confirm the outline' })).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('main [role=tree] [role=treeitem]')).toHaveCount(9)
  return page.url()
}

async function confirm(page: Page, mode: RegExp) {
  await page.getByRole('button', { name: 'Confirm the outline' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('radio', { name: mode }).click()
  await dialog.getByRole('button', { name: 'Confirm the outline' }).click()
}

test('topic → outline → explanation → branch → feedback → export', async ({ page }, info) => {
  const topicUrl = await createTopic(page, `Kubernetes networking (${info.project.name})`)
  await confirm(page, /Prefetch/)

  // The first node: its explanation streams on open.
  await page.getByRole('link', { name: /^1 Part 1/ }).first().click()
  const explanation = page.getByRole('region', { name: 'Explanation' })
  await expect(explanation.getByRole('button', { name: 'Helpful' })).toBeVisible({ timeout: 20_000 })
  await expect(explanation.locator('[data-source]').first()).toHaveAttribute('data-source', /kb|llm|web|mixed/)
  await noHorizontalScroll(page)

  // Ask here: a new branch, the answer streams with its source.
  await page.getByRole('textbox', { name: 'Ask here' }).fill('How is a ClusterIP assigned?')
  await page.getByRole('button', { name: 'Ask here' }).click()
  await expect(page).toHaveURL(/\/branches\//)
  const answer = page.locator('article[data-message]').last()
  await expect(answer.getByRole('button', { name: 'Wrong' })).toBeVisible({ timeout: 20_000 })
  const firstId = await answer.getAttribute('data-message')
  await expect(answer.locator('[aria-label^="Source:"]')).toBeVisible()

  // Wrong → re-answer: the old answer folds away, a new one replaces it.
  await answer.getByRole('button', { name: 'Wrong' }).click()
  await page.getByRole('dialog').getByRole('textbox').fill('It skipped the Service CIDR.')
  await page.getByRole('button', { name: 'Send and re-answer' }).click()
  await expect(page.getByText('Replaced by a re-answer')).toBeVisible({ timeout: 20_000 })
  const current = page.locator('ol > li > article[data-message]').last()
  await expect(current).not.toHaveAttribute('data-message', firstId ?? '')
  await noHorizontalScroll(page)
  await page.screenshot({ path: `test-results/branch-${info.project.name}.png`, fullPage: true })

  // Export: built by the backend, previewed in a sandboxed frame that fetches nothing.
  await page.goto(topicUrl)
  await expect(page.getByRole('button', { name: 'Build HTML' })).toBeVisible()
  const external: string[] = []
  page.on('request', (r) => {
    if (!r.url().startsWith('http://127.0.0.1:8812/v1/')) external.push(r.url())
  })
  await page.getByRole('button', { name: 'Build HTML' }).click()
  const frame = page.frameLocator('iframe[title="Preview"]')
  await expect(frame.getByText('Part 1: fake outline node').first()).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('link', { name: 'Download' })).toHaveAttribute('download', /\.html$/)
  expect(external).toEqual([])
  await noHorizontalScroll(page)
  await page.screenshot({ path: `test-results/export-${info.project.name}.png`, fullPage: true })
})

test('an answer goes on while the learner is elsewhere, and its branch is in the outline', async ({ page }, info) => {
  await createTopic(page, `Leaving mid-answer (${info.project.name})`)
  await confirm(page, /Outline only/)
  await page.getByRole('link', { name: /^1 Part 1/ }).first().click()
  const nodeUrl = page.url()
  await page.getByRole('textbox', { name: 'Ask here' }).fill('How is a ClusterIP assigned?')
  await page.getByRole('button', { name: 'Ask here' }).click()
  await expect(page).toHaveURL(/\/branches\//)
  const branchUrl = page.url()

  // Away as soon as the answer has started, back later: it was not stopped (design §9).
  await expect(page.locator('article[data-streaming]')).toBeVisible()
  await page.goto(nodeUrl)
  await page.goto(branchUrl)
  await expect(page.locator('article[data-message]').last().getByRole('button', { name: 'Wrong' })).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('Stopped; this answer was not saved.')).toHaveCount(0)

  // Three panes show the outline beside the page: the branch is listed under its node.
  if (info.project.name === 'tablet-landscape') {
    const branch = page.getByRole('tree').getByRole('link', { name: 'How is a ClusterIP assigned?' })
    await expect(branch).toHaveAttribute('href', new URL(branchUrl).pathname)
    await page.screenshot({ path: `test-results/outline-branch-${info.project.name}.png`, fullPage: true })
  }
  await noHorizontalScroll(page)
})

test('generate all with progress, then quick ask into a new node', async ({ page }, info) => {
  const topicUrl = await createTopic(page, `Generate all (${info.project.name})`)
  await confirm(page, /Generate all/)
  const estimate = page.getByRole('dialog')
  await expect(estimate.getByText(/9 nodes to generate/)).toBeVisible()
  await estimate.getByRole('button', { name: 'Start' }).click()
  // The progress bar shows while the run works, and goes away once it is done (no failed nodes).
  await expect(page.locator('[data-run-status]')).toBeVisible()
  await expect(page.locator('[data-run-status]')).toHaveCount(0, { timeout: 30_000 })
  const topicId = topicUrl.split('/topics/')[1]
  const nodes = await page.evaluate(
    async ([id, token]) => {
      // A failed request names itself (one unexplained 500 was seen once in this step, 2026-11-13).
      const get = async (path: string): Promise<unknown> => {
        const r = await fetch(path, { headers: { Authorization: `Bearer ${token}` } })
        if (!r.ok) throw new Error(`${path} → ${r.status}: ${(await r.text()).slice(0, 300)}`)
        return r.json()
      }
      const body = (await get(`/v1/topics/${id}`)) as { nodes: { id: string }[] }
      return Promise.all(body.nodes.map(async (n) => ((await get(`/v1/nodes/${n.id}`)) as { explanation_status: string }).explanation_status))
    },
    [topicId, TOKEN],
  )
  expect(nodes).toEqual(Array(9).fill('done'))

  // Quick ask: the fake classifier is not confident and suggests a node; add it and ask.
  await page.getByRole('button', { name: 'Quick ask' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox', { name: 'Quick ask' }).fill('NodePort or LoadBalancer?')
  await dialog.getByRole('button', { name: 'Ask', exact: true }).click()
  await dialog.getByRole('button', { name: 'Add the node and ask' }).click()
  await expect(dialog.getByRole('button', { name: 'Open the branch' })).toBeVisible({ timeout: 20_000 })
  await dialog.getByRole('button', { name: 'Open the branch' }).click()
  await expect(page).toHaveURL(/\/nodes\/.+\/branches\//)
  await expect(page.getByRole('heading', { name: 'NodePort or LoadBalancer?' })).toBeVisible()
  await noHorizontalScroll(page)
  await page.screenshot({ path: `test-results/quick-ask-${info.project.name}.png`, fullPage: true })
})

test('the outline editor moves a node a level down: by drag on a desktop, by its menu everywhere', async ({ page }, info) => {
  await createTopic(page, `Nesting (${info.project.name})`)
  const tree = page.locator('main [role=tree]')
  const part2 = tree.getByRole('treeitem').filter({ hasText: 'Part 2: fake outline node' })
  if (info.project.name === 'tablet-landscape') {
    // Sideways by one indent (18px) and a little more, so it lands one level deeper (Notion).
    const handle = part2.getByRole('button', { name: 'Drag to reorder' })
    const box = await handle.boundingBox()
    if (!box) throw new Error('the drag handle is not on screen')
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 + 10, box.y + box.height / 2, { steps: 5 })
    await page.mouse.move(box.x + box.width / 2 + 24, box.y + box.height / 2, { steps: 5 })
    await page.mouse.up()
  } else {
    await page.getByRole('button', { name: 'Edit: Part 2: fake outline node' }).click()
    await page.getByRole('menuitem', { name: 'Demote' }).click()
  }
  // Part 2 is now the third child of Part 1, and takes its own children along.
  await expect(tree.getByRole('link', { name: /^1\.3 Part 2: fake outline node/ })).toBeVisible()
  await expect(tree.getByRole('link', { name: /^1\.3\.1 Part 2\.1/ })).toBeVisible()
  await page.reload() // and the server kept it
  await expect(page.locator('main [role=tree]').getByRole('link', { name: /^1\.3 Part 2: fake outline node/ })).toBeVisible()
  await noHorizontalScroll(page)
})

test('a project groups topics on the list, and a topic made in it lands there', async ({ page }, info) => {
  const name = `Databases (${info.project.name})`
  await page.goto('/')
  await page.getByRole('button', { name: 'New project' }).click()
  await page.getByRole('dialog').getByRole('textbox', { name: 'Project name' }).fill(name)
  await page.getByRole('dialog').getByRole('button', { name: 'Create' }).click()
  const group = page.getByRole('region', { name })
  await expect(group).toContainText('No topics in this project yet.')

  await group.getByRole('button', { name: `Project actions: ${name}` }).click()
  await page.getByRole('menuitem', { name: 'New topic here' }).click()
  const dialog = page.getByRole('dialog')
  const title = `Row-level security (${info.project.name})`
  await dialog.getByRole('textbox', { name: 'What do you want to learn?' }).fill(title)
  await dialog.getByRole('button', { name: 'Next' }).click()
  await dialog.getByRole('button', { name: 'Skip' }).click()
  await dialog.getByRole('button', { name: 'Some background' }).click()
  await dialog.getByRole('button', { name: 'English' }).click()
  await expect(dialog.getByRole('combobox', { name: 'Project' })).toHaveText(name)
  await dialog.getByRole('button', { name: 'Generate the outline' }).click()
  await expect(page.getByRole('button', { name: 'Confirm the outline' })).toBeVisible({ timeout: 20_000 })

  await page.goto('/')
  await expect(page.getByRole('region', { name }).getByRole('link', { name: new RegExp(title.replace(/[()]/g, '\\$&')) })).toBeVisible()
  // The list grows with every test's topics, so it may scroll down; never sideways.
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  await page.screenshot({ path: `test-results/projects-${info.project.name}.png`, fullPage: true })
})

test('a document is imported as a topic: its headings the outline, its text the explanations', async ({ page }, info) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Import document' }).click()
  const dialog = page.getByRole('dialog', { name: 'Import a document' })
  await dialog.getByLabel('Document file').setInputFiles(new URL('./fixtures/handbook_sample.html', import.meta.url).pathname)
  await expect(dialog.getByText('三条架构规则')).toBeVisible()
  await expect(dialog.getByText('1 Mermaid diagram kept as code')).toBeVisible()
  await dialog.getByRole('textbox', { name: 'Topic title' }).fill(`Steward handbook (${info.project.name})`)
  // The topic list behind it grows with every test's topics, so it may scroll down; never sideways.
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  await page.screenshot({ path: `test-results/import-preview-${info.project.name}.png`, fullPage: true })
  await dialog.getByRole('button', { name: 'Import' }).click()

  // The first node opens: the section's own text, named as imported, no feedback on it.
  await expect(page).toHaveURL(/\/nodes\//)
  const explanation = page.getByRole('region', { name: 'Explanation' })
  await expect(explanation.getByText('名字来自数据治理里的')).toBeVisible()
  await expect(explanation.locator('[data-source="imported"]').first()).toContainText('Imported · handbook_sample.html')
  await expect(explanation.getByRole('button', { name: 'Helpful' })).toHaveCount(0)
  const nodeUrl = page.url()

  // Asking works as on any node.
  await page.getByRole('textbox', { name: 'Ask here' }).fill('What does a steward decide?')
  await page.getByRole('button', { name: 'Ask here' }).click()
  await expect(page).toHaveURL(/\/branches\//)
  await expect(page.locator('article[data-message]').last().getByRole('button', { name: 'Wrong' })).toBeVisible({ timeout: 20_000 })

  // The outline follows the headings, numbered by Banyan.
  await page.goto(nodeUrl.replace(/\/nodes\/.*$/, ''))
  await expect(page.getByRole('link', { name: /^1 它是什么/ }).first()).toBeVisible()
  await expect(page.getByRole('link', { name: /^2\.2 三种部署组合/ }).first()).toBeVisible()
  await noHorizontalScroll(page)
  await page.screenshot({ path: `test-results/import-outline-${info.project.name}.png`, fullPage: true })
})

test('chats are imported from an export: counted, narrowed, kept across a reload, then cancelled', async ({ page }, info) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('menuitem', { name: 'Import chats' }).click()
  await page.getByLabel('Export file (zip or conversations.json)').setInputFiles(new URL('./fixtures/chatgpt-conversations.json', import.meta.url).pathname)
  await expect(page.getByText('2 new', { exact: true })).toBeVisible()
  await expect(page.getByText('Export from ChatGPT · 2 conversations')).toBeVisible()
  await noHorizontalScroll(page)
  await page.screenshot({ path: info.outputPath('chat-import.png') })

  await page.getByRole('checkbox', { name: 'Thread pools' }).click()
  await page.getByRole('button', { name: 'Save selection' }).click()
  await expect(page.getByRole('button', { name: 'Save selection' })).toBeDisabled()
  await page.reload()
  await expect(page.getByRole('checkbox', { name: 'Borrow checker' })).toBeChecked()
  await expect(page.getByRole('checkbox', { name: 'Thread pools' })).not.toBeChecked()

  await page.getByRole('button', { name: 'Cancel import' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel import' }).click()
  await expect(page.getByLabel('Export file (zip or conversations.json)')).toBeVisible()
})

/** The fixture export with this viewport's own conversation ids: an applied import advances the
 * watermarks, so the same export would be "unchanged" on the next viewport. */
function ownExport(name: string, path: string): string {
  const source = readFileSync(new URL('./fixtures/chatgpt-conversations.json', import.meta.url), 'utf8')
  writeFileSync(path, source.replaceAll('"e2e-', `"${name}-e2e-`))
  return path
}

test('chats become learning trees: segmented, grouped, reviewed, built', async ({ page }, info) => {
  await page.goto('/import')
  await page.getByLabel('Export file (zip or conversations.json)').setInputFiles(ownExport(info.project.name, info.outputPath('conversations.json')))
  await expect(page.getByText('2 new', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Start' }).click()
  // The fake model cuts each chat into one segment and groups both under one new topic.
  await expect(page.locator('[data-import-status]')).toBeVisible()
  const review = page.getByRole('tab', { name: 'Review' })
  await expect(review).toHaveAttribute('aria-selected', 'true', { timeout: 30_000 })
  const topic = page.getByRole('region', { name: 'Imported chats' })
  await expect(topic.getByTestId('segment')).toHaveCount(2)
  await noHorizontalScroll(page)
  await page.screenshot({ path: `test-results/chat-review-${info.project.name}.png`, fullPage: true })

  // One segment back to Unsorted: it is not built.
  await topic.getByTestId('segment').first().getByRole('button').click()
  const preview = page.getByRole(info.project.name === 'tablet-landscape' ? 'complementary' : 'dialog', { name: 'Fake segment' })
  await preview.getByRole('button', { name: 'Unsorted' }).click()
  await expect(page.getByRole('region', { name: 'Unsorted' }).getByTestId('segment')).toHaveCount(1)
  await expect(topic.getByTestId('segment')).toHaveCount(1)

  await page.getByRole('button', { name: 'Build trees' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Build trees' }).click()
  await page.getByRole('link', { name: 'Open your topics' }).click({ timeout: 30_000 })
  await page.getByRole('link', { name: /Imported chats/ }).first().click()
  if (info.project.name === 'tablet-landscape') {
    await expect(page.getByRole('tree').getByRole('link', { name: 'Fake segment' })).toBeVisible()
  }
  await page.getByRole('link', { name: /^1 Fake group/ }).first().click()
  await page.getByRole('link', { name: /Fake segment/ }).last().click()
  await expect(page).toHaveURL(/\/branches\//)
  await expect(page.getByText(/Imported from ChatGPT/)).toBeVisible()
  await expect(page.locator('article[data-message] [data-source="imported"]').first()).toHaveText('Imported · ChatGPT')
  await noHorizontalScroll(page)
  await page.screenshot({ path: `test-results/chat-branch-${info.project.name}.png`, fullPage: true })
})
