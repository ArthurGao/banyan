// The forest a chat import's review shows (design §15): existing topics with their numbered nodes,
// proposed topics and proposed nodes (in a proposed topic, or under an existing topic or node),
// and where each segment is placed.
import type { ImportDraftNodeOut, ImportDraftOut, ImportReviewOut, ImportSegmentOut } from '@/api/generated'
import type { ImportPlacement } from '@/api/endpoints'

export interface ForestNode {
  /** `node:<id>` or `draft:<key>`: also the key segments are grouped under. */
  id: string
  title: string
  number: string
  depth: number
  draft: ImportDraftNodeOut | null
  placement: ImportPlacement
}

export interface ForestTopic {
  id: string
  title: string
  draftKey: string | null
  draft: ImportDraftOut | null
  nodes: ForestNode[]
}

export const placementKey = (p: ImportSegmentOut['placement']): string =>
  !p ? 'unsorted' : p.kind === 'node' ? `node:${p.node_id}` : p.kind === 'draft' ? `draft:${p.key}` : p.kind

interface Item {
  id: string
  parent: string | null
  position: number
  title: string
  draft: ImportDraftNodeOut | null
  placement: ImportPlacement
}

/** Items in reading order, numbered 1 / 1.2 / 1.2.3 by position (proposed after existing). */
function numbered(items: Item[]): ForestNode[] {
  const ids = new Set(items.map((i) => i.id))
  const children = new Map<string | null, Item[]>()
  for (const item of items) {
    const parent = item.parent && ids.has(item.parent) ? item.parent : null
    const list = children.get(parent)
    if (list) list.push(item)
    else children.set(parent, [item])
  }
  const out: ForestNode[] = []
  const walk = (parent: string | null, prefix: string, depth: number) => {
    const list = (children.get(parent) ?? []).sort((a, b) => Number(a.draft !== null) - Number(b.draft !== null) || a.position - b.position)
    list.forEach((item, i) => {
      const number = prefix ? `${prefix}.${i + 1}` : String(i + 1)
      out.push({ id: item.id, title: item.title, number, depth, draft: item.draft, placement: item.placement })
      walk(item.id, number, depth + 1)
    })
  }
  walk(null, '', 0)
  return out
}

const draftItem = (n: ImportDraftNodeOut): Item => ({
  id: `draft:${n.key}`,
  parent: n.parent_key ? `draft:${n.parent_key}` : n.parent_node_id ? `node:${n.parent_node_id}` : null,
  position: n.position,
  title: n.title,
  draft: n,
  placement: { kind: 'draft', key: n.key },
})

export function forest(review: ImportReviewOut): ForestTopic[] {
  const proposed = review.drafts.map((d) => ({
    id: `draft-topic:${d.key}`,
    title: d.title,
    draftKey: d.key,
    draft: d,
    nodes: numbered(review.draft_nodes.filter((n) => n.draft_topic_key === d.key).map(draftItem)),
  }))
  const existing = review.topics.map((t) => ({
    id: t.id,
    title: t.title,
    draftKey: null,
    draft: null,
    nodes: numbered([
      ...t.nodes.map((n) => ({
        id: `node:${n.id}`,
        parent: n.parent_id ? `node:${n.parent_id}` : null,
        position: n.position,
        title: n.title,
        draft: null,
        placement: { kind: 'node', node_id: n.id } as const,
      })),
      ...review.draft_nodes.filter((n) => n.topic_id === t.id).map(draftItem),
    ]),
  }))
  return [...proposed, ...existing]
}

/** Segments by placement key (`node:<id>`, `draft:<key>`, `unsorted`, `skip`). */
export function segmentsByPlace(review: ImportReviewOut): Map<string, ImportSegmentOut[]> {
  const out = new Map<string, ImportSegmentOut[]>()
  for (const g of review.segments) {
    const key = placementKey(g.placement)
    const list = out.get(key)
    if (list) list.push(g)
    else out.set(key, [g])
  }
  return out
}
