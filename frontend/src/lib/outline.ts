// The outline as a tree (design §4: at most BANYAN_OUTLINE_MAX_LEVELS levels, 3 or 4), numbered 1 / 1.2 / 1.2.3 in position
// order (the swiss-grid numbering of the visual direction).
import type { NodeOut } from '@/api/generated'

/** A node's explanation while a generation run makes it in the background. */
export type ExplanationState = 'generating' | 'failed'

export interface TreeNode {
  node: NodeOut
  number: string
  children: TreeNode[]
}

const byPosition = (a: NodeOut, b: NodeOut) => a.position - b.position

export function buildTree(nodes: NodeOut[]): TreeNode[] {
  const children = new Map<string | null, NodeOut[]>()
  for (const n of nodes) {
    const list = children.get(n.parent_id) ?? []
    list.push(n)
    children.set(n.parent_id, list)
  }
  const build = (parent: string | null, prefix: string): TreeNode[] =>
    (children.get(parent) ?? []).sort(byPosition).map((node, i) => {
      const number = prefix ? `${prefix}.${i + 1}` : String(i + 1)
      return { node, number, children: build(node.id, number) }
    })
  return build(null, '')
}

export function flatten(tree: TreeNode[]): TreeNode[] {
  return tree.flatMap((t) => [t, ...flatten(t.children)])
}

const childrenOf = (nodes: NodeOut[], parent: string | null) => nodes.filter((n) => n.parent_id === parent).sort(byPosition)

export const siblingsOf = (nodes: NodeOut[], id: string): NodeOut[] =>
  childrenOf(nodes, nodes.find((n) => n.id === id)?.parent_id ?? null)

/** The outline in reading order, each node with its number. */
export const readingOrder = (nodes: NodeOut[]): TreeNode[] => flatten(buildTree(nodes))

/** Where a node goes: its new parent and its index among that parent's children without it. */
export interface Placement {
  parentId: string | null
  position: number
}

/** The node's subtree, without the node, in reading order. */
export function descendants(nodes: NodeOut[], id: string): NodeOut[] {
  const below = childrenOf(nodes, id)
  return below.flatMap((n) => [n, ...descendants(nodes, n.id)])
}

/** How many levels the node's subtree reaches below the node itself. */
export function subtreeHeight(nodes: NodeOut[], id: string): number {
  const self = nodes.find((n) => n.id === id)
  if (!self) return 0
  return Math.max(0, ...descendants(nodes, id).map((n) => n.depth - self.depth))
}

/** One level up, right after its parent; its later siblings stay where they are (owner 2026-12-03). */
export function promoteTarget(nodes: NodeOut[], id: string): Placement | null {
  const parentId = nodes.find((n) => n.id === id)?.parent_id
  const parent = parentId ? nodes.find((n) => n.id === parentId) : undefined
  return parent ? { parentId: parent.parent_id, position: parent.position + 1 } : null
}

/** One level down, as the last child of the sibling before it; null when there is none or the
 * subtree would pass the level limit. */
export function demoteTarget(nodes: NodeOut[], id: string, maxLevels: number): Placement | null {
  const self = nodes.find((n) => n.id === id)
  if (!self) return null
  const before = siblingsOf(nodes, id).filter((n) => n.position < self.position).at(-1)
  if (!before || self.depth + 1 + subtreeHeight(nodes, id) >= maxLevels) return null
  return { parentId: before.id, position: childrenOf(nodes, before.id).length }
}

/** The outline after the server's move (`POST /nodes/{id}/move`): the subtree goes along, depths
 * shift, and both sibling lists are renumbered. For the optimistic update. */
export function applyMove(nodes: NodeOut[], id: string, parentId: string | null, position: number): NodeOut[] {
  const self = nodes.find((n) => n.id === id)
  if (!self) return nodes
  const parentDepth = parentId === null ? -1 : (nodes.find((n) => n.id === parentId)?.depth ?? -1)
  const shift = parentDepth + 1 - self.depth
  const moved = new Set([id, ...descendants(nodes, id).map((n) => n.id)])
  const placed = new Map<string, Pick<NodeOut, 'parent_id' | 'position'>>()
  const renumber = (list: NodeOut[]) => { list.forEach((n, i) => placed.set(n.id, { parent_id: n.parent_id, position: i })) }
  renumber(childrenOf(nodes, self.parent_id).filter((n) => n.id !== id))
  const target = childrenOf(nodes, parentId).filter((n) => n.id !== id)
  target.splice(Math.max(0, Math.min(position, target.length)), 0, { ...self, parent_id: parentId })
  renumber(target)
  return nodes.map((n) => ({ ...n, ...placed.get(n.id), depth: moved.has(n.id) ? n.depth + shift : n.depth }))
}

/** Where a dragged node lands (the dnd-kit SortableTree projection): over `overId` in reading
 * order, as deep as the sideways drag says, within what the rows above and below allow and the
 * level limit leaves for its subtree. Null for a drop onto its own subtree or nowhere legal. */
export function projectDrop(
  nodes: NodeOut[], activeId: string, overId: string, offsetX: number, indentPx: number, maxLevels: number,
): (Placement & { depth: number }) | null {
  const hidden = new Set(descendants(nodes, activeId).map((n) => n.id))
  const flat = readingOrder(nodes).map((t) => t.node).filter((n) => !hidden.has(n.id))
  const from = flat.findIndex((n) => n.id === activeId)
  const to = flat.findIndex((n) => n.id === overId)
  const active = flat[from]
  if (!active || to < 0) return null
  const order = flat.filter((n) => n.id !== activeId)
  order.splice(to, 0, active)
  const prev = order[to - 1]
  const next = order[to + 1]
  const max = Math.min(prev ? prev.depth + 1 : 0, maxLevels - 1 - subtreeHeight(nodes, activeId))
  const min = next ? next.depth : 0
  if (max < min) return null
  const depth = Math.max(min, Math.min(max, active.depth + Math.round(offsetX / indentPx)))
  const parentId = !prev || depth === 0 ? null
    : depth > prev.depth ? prev.id
    : (order.slice(0, to).findLast((n) => n.depth === depth)?.parent_id ?? null)
  const position = order.slice(0, to).filter((n) => n.parent_id === parentId).length
  return { depth, parentId, position }
}
