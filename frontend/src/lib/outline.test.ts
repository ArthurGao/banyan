import { describe, expect, it } from 'vitest'
import type { NodeOut } from '@/api/generated'
import { applyMove, demoteTarget, projectDrop, promoteTarget, readingOrder, siblingsOf, subtreeHeight } from '@/lib/outline'

const node = (id: string, parent: string | null, position: number, depth: number): NodeOut => ({
  id, parent_id: parent, position, depth, title: id, summary: null, status: 'not_started', origin: 'outline',
})

// Stored out of order on purpose: the tree is ordered by `position`, not by array order.
const NODES = [
  node('b', null, 1, 0),
  node('b2', 'b', 1, 1),
  node('a', null, 0, 0),
  node('b1', 'b', 0, 1),
  node('b1x', 'b1', 0, 2),
]

describe('outline', () => {
  it('numbers nodes 1 / 1.2 / 1.2.3 in position order', () => {
    expect(readingOrder(NODES).map((n) => [n.node.id, n.number])).toEqual([
      ['a', '1'],
      ['b', '2'],
      ['b1', '2.1'],
      ['b1x', '2.1.1'],
      ['b2', '2.2'],
    ])
  })

  it('finds siblings ordered by position', () => {
    expect(siblingsOf(NODES, 'b2').map((n) => n.id)).toEqual(['b1', 'b2'])
    expect(siblingsOf(NODES, 'a').map((n) => n.id)).toEqual(['a', 'b'])
  })

  it('measures how many levels a subtree adds below its root', () => {
    expect([subtreeHeight(NODES, 'a'), subtreeHeight(NODES, 'b'), subtreeHeight(NODES, 'b1')]).toEqual([0, 2, 1])
  })
})

// a, b > (b1 > b1x, b2), in reading order: a, b, b1, b1x, b2
const tree = (nodes: NodeOut[]) => readingOrder(nodes).map((t) => [t.node.id, t.node.parent_id, t.node.position, t.node.depth])

describe('promote and demote', () => {
  it('promotes a node to just after its parent, leaving its later siblings where they are', () => {
    expect(promoteTarget(NODES, 'b1')).toEqual({ parentId: null, position: 2 })
    expect(tree(applyMove(NODES, 'b1', null, 2))).toEqual([
      ['a', null, 0, 0],
      ['b', null, 1, 0],
      ['b2', 'b', 0, 1],
      ['b1', null, 2, 0],
      ['b1x', 'b1', 0, 1],
    ])
  })

  it('cannot promote a top-level node', () => {
    expect(promoteTarget(NODES, 'a')).toBeNull()
  })

  it('demotes a node to the last child of the sibling before it', () => {
    expect(demoteTarget(NODES, 'b2', 3)).toEqual({ parentId: 'b1', position: 1 })
    expect(demoteTarget(NODES, 'b', 3)).toBeNull() // b would put b1x on a fourth level
    expect(demoteTarget(NODES, 'b', 4)).toEqual({ parentId: 'a', position: 0 })
  })

  it('cannot demote the first of its siblings', () => {
    expect(demoteTarget(NODES, 'a', 4)).toBeNull()
    expect(demoteTarget(NODES, 'b1', 4)).toBeNull()
  })
})

describe('moving a node', () => {
  it('carries its subtree, shifts its depth and renumbers both sibling lists, like the server', () => {
    expect(tree(applyMove(NODES, 'b', 'a', 0))).toEqual([
      ['a', null, 0, 0],
      ['b', 'a', 0, 1],
      ['b1', 'b', 0, 2],
      ['b1x', 'b1', 0, 3],
      ['b2', 'b', 1, 2],
    ])
  })

  it('reorders among siblings, counting positions without the node itself', () => {
    expect(tree(applyMove(NODES, 'a', null, 1))).toEqual([
      ['b', null, 0, 0],
      ['b1', 'b', 0, 1],
      ['b1x', 'b1', 0, 2],
      ['b2', 'b', 1, 1],
      ['a', null, 1, 0],
    ])
  })
})

describe('projecting a drop', () => {
  const INDENT = 20

  it('drops in place when the pointer does not move sideways', () => {
    // b2 over b1x: lands after b1 subtree start, at b1x's place; as deep as it was.
    expect(projectDrop(NODES, 'b2', 'b1', 0, INDENT, 3)).toEqual({ depth: 1, parentId: 'b', position: 0 })
  })

  it('a drag to the right nests the node under the row above', () => {
    expect(projectDrop(NODES, 'b2', 'b2', INDENT, INDENT, 3)).toEqual({ depth: 2, parentId: 'b1', position: 1 })
  })

  it('a drag to the left lifts the node out of its parent', () => {
    expect(projectDrop(NODES, 'b2', 'b2', -INDENT, INDENT, 3)).toEqual({ depth: 0, parentId: null, position: 2 })
  })

  it('cannot go deeper than one below the row above, nor than the level limit', () => {
    expect(projectDrop(NODES, 'b2', 'b2', 5 * INDENT, INDENT, 4)).toEqual({ depth: 3, parentId: 'b1x', position: 0 })
    expect(projectDrop(NODES, 'b2', 'b2', 5 * INDENT, INDENT, 3)).toEqual({ depth: 2, parentId: 'b1', position: 1 })
  })

  it('cannot leave the row below without a parent of its own depth', () => {
    // a dropped between b and b1 must be b's first child: b1 below it is on depth 1.
    expect(projectDrop(NODES, 'a', 'b', -INDENT, INDENT, 3)).toEqual({ depth: 1, parentId: 'b', position: 0 })
  })

  it('refuses a place where its subtree would pass the level limit', () => {
    // b (two levels below it) dropped after a and nested under it would need four levels.
    expect(projectDrop(NODES, 'b', 'b', INDENT, INDENT, 3)).toEqual({ depth: 0, parentId: null, position: 1 })
    expect(projectDrop(NODES, 'b', 'b', INDENT, INDENT, 4)).toEqual({ depth: 1, parentId: 'a', position: 0 })
  })

  it('ignores a drop onto its own subtree', () => {
    expect(projectDrop(NODES, 'b', 'b1x', 0, INDENT, 4)).toBeNull()
  })
})
