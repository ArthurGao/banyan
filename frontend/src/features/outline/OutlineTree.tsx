// The outline tree (design §11.2): numbered 1 / 1.2 / 1.2.3, progress marks, explanation state;
// arrow keys move between nodes (frontend rule 6). In edit mode each node has a menu (rename, add
// child, insert prerequisite, move up / down, promote / demote, delete), Alt+Shift+arrows do the
// moves (OneNote), and a drag handle moves it anywhere: sideways to change its level (Notion).
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors, type DragMoveEvent, type DragStartEvent } from '@dnd-kit/core'
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CornerDownRight, GripVertical, Loader2, MoreHorizontal } from 'lucide-react'
import { useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { BranchOut, NodeOut, NodeStatus, TopicDetail } from '@/api/generated'
import { api } from '@/api/endpoints'
import { QueryError } from '@/components/QueryState'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { applyMove, buildTree, demoteTarget, descendants, flatten, projectDrop, promoteTarget, siblingsOf, type ExplanationState, type Placement, type TreeNode } from '@/lib/outline'
import { toastError } from '@/lib/errors'
import { keys, refreshTopic } from '@/lib/queries'
import { cn } from '@/lib/utils'


// Progress as a 10px dot (comp A): empty, half green while learning, solid green when done.
const DOT: Record<NodeStatus, string> = {
  not_started: 'border-muted-foreground/50',
  learning: 'border-kb bg-[linear-gradient(90deg,var(--kb)_50%,transparent_50%)]',
  done: 'border-kb bg-kb',
}

interface Props {
  topicId: string
  nodes: NodeOut[]
  activeNodeId?: string | undefined
  /** The topic's question branches, listed under their nodes (design §11.2); not while editing. */
  branches?: BranchOut[] | undefined
  activeBranchId?: string | undefined
  editable?: boolean
  /** Background generation state per node (generation runs, design §11.2). */
  explanation?: Record<string, ExplanationState>
  onRetry?: ((nodeId: string) => void) | undefined
  /** How many levels the outline may have (`TopicDetail.max_levels`). */
  maxLevels: number
}

/** One level of indentation, in rem; the drag turns sideways pixels into levels with it. */
const INDENT_REM = 1.125
const INDENT_PX = INDENT_REM * 16

interface Drag {
  id: string
  overId: string
  /** Whole indents dragged sideways: the drag re-renders only when this or `overId` changes. */
  levels: number
}

type Editing =
  | { kind: 'rename'; node: NodeOut }
  | { kind: 'add'; parentId: string | null; position: number | null; origin: 'user' | 'prerequisite' }
  | { kind: 'delete'; node: NodeOut }

export function OutlineTree({ topicId, nodes, activeNodeId, branches = [], activeBranchId, editable = false, explanation = {}, onRetry, maxLevels }: Props) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<Editing | null>(null)
  const [drag, setDrag] = useState<Drag | null>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const tree = buildTree(nodes)
  const active = nodes.find((n) => n.id === activeNodeId)
  const refresh = () => refreshTopic(queryClient, topicId).then(() => undefined)

  const move = useMutation({
    mutationFn: ({ id, parentId, position }: Placement & { id: string }) => api.moveNode(id, { parent_id: parentId, position }),
    // The move shows at once in the topic's cache; the server's outline replaces it when it settles.
    // A failure is not rolled back to a snapshot, which would also undo a later move still on its
    // way: the refresh brings the server's outline.
    onMutate: async ({ id, parentId, position }) => {
      await queryClient.cancelQueries({ queryKey: keys.topic(topicId) })
      queryClient.setQueryData<TopicDetail>(keys.topic(topicId), (d) => d && { ...d, nodes: applyMove(d.nodes, id, parentId, position) })
    },
    onError: toastError,
    onSettled: refresh,
  })
  const moveTo = (id: string, to: Placement | null) => {
    const node = nodes.find((n) => n.id === id)
    if (to && node && (to.parentId !== node.parent_id || to.position !== node.position)) move.mutate({ id, ...to })
  }
  const step = (id: string, delta: number) => {
    const node = nodes.find((n) => n.id === id)
    if (!node) return
    const position = node.position + delta
    if (position >= 0 && position < siblingsOf(nodes, id).length) moveTo(id, { parentId: node.parent_id, position })
  }

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )
  const onDragStart = ({ active }: DragStartEvent) => { setDrag({ id: String(active.id), overId: String(active.id), levels: 0 }) }
  const onDrag = ({ active, over, delta }: DragMoveEvent) => {
    const next = { id: String(active.id), overId: String(over?.id ?? active.id), levels: Math.round(delta.x / INDENT_PX) }
    setDrag((d) => (d?.id === next.id && d.overId === next.overId && d.levels === next.levels ? d : next))
  }
  const projection = drag && projectDrop(nodes, drag.id, drag.overId, drag.levels, 1, maxLevels)
  const onDragEnd = () => {
    if (drag) moveTo(drag.id, projection)
    setDrag(null)
  }

  // Arrow keys move focus between the links, nodes and their branches (a flat list in reading order).
  // In edit mode Alt+Shift+arrows move the focused node: left / right a level, up / down a place.
  const onKeyDown = (e: KeyboardEvent<HTMLUListElement>) => {
    const focused = (document.activeElement as HTMLElement | null)?.dataset.nodeId
    if (editable && e.altKey && e.shiftKey && focused) {
      const moves: Record<string, () => void> = {
        ArrowLeft: () => { moveTo(focused, promoteTarget(nodes, focused)) },
        ArrowRight: () => { moveTo(focused, demoteTarget(nodes, focused, maxLevels)) },
        ArrowUp: () => { step(focused, -1) },
        ArrowDown: () => { step(focused, 1) },
      }
      const run = moves[e.key]
      if (run) {
        run()
        e.preventDefault()
      }
      return
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
    const links = [...(listRef.current?.querySelectorAll<HTMLAnchorElement>('a[data-node-link]') ?? [])]
    const i = links.indexOf(document.activeElement as HTMLAnchorElement)
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? links.length - 1 : e.key === 'ArrowDown' ? Math.min(i + 1, links.length - 1) : Math.max(i - 1, 0)
    links[next]?.focus()
    e.preventDefault()
  }

  const row = (item: TreeNode, children: ReactNode = null) => (
    <Row
      key={item.node.id}
      item={item}
      topicId={topicId}
      active={item.node.id === activeNodeId}
      branches={editable ? [] : branches.filter((b) => b.node_id === item.node.id)}
      activeBranchId={activeBranchId}
      editable={editable}
      state={explanation[item.node.id]}
      onRetry={onRetry}
      onEdit={setEditing}
      onMove={(delta) => { step(item.node.id, delta) }}
      // While dragged, the row sits at the level it would land on (dimmed where it cannot land).
      depth={drag?.id === item.node.id ? (projection?.depth ?? item.node.depth) : item.node.depth}
      dropRefused={drag?.id === item.node.id && !projection}
      // Only the edit menu offers them.
      promote={editable ? promoteTarget(nodes, item.node.id) : null}
      demote={editable ? demoteTarget(nodes, item.node.id, maxLevels) : null}
      canAddChild={item.node.depth < maxLevels - 1}
      onPlace={(to) => { moveTo(item.node.id, to) }}
    >
      {children}
    </Row>
  )
  const renderLevel = (level: TreeNode[]): ReactNode =>
    level.map((item) => row(item, item.children.length > 0 && <ul role="group">{renderLevel(item.children)}</ul>))
  // Editing: one flat sortable list in reading order, so a node can be dropped on any level; the
  // dragged node's subtree is hidden while it moves with it.
  const hidden = new Set(drag ? descendants(nodes, drag.id).map((n) => n.id) : [])
  const flat = editable ? flatten(tree).filter((t) => !hidden.has(t.node.id)) : []

  return (
    <nav aria-label={t('outline.title')}>
      {nodes.length === 0 && <p className="text-sm text-muted-foreground">{t('outline.empty')}</p>}
      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragStart={onDragStart} onDragMove={onDrag} onDragEnd={onDragEnd} onDragCancel={() => { setDrag(null) }}>
        <ul ref={listRef} role="tree" aria-label={t('outline.title')} onKeyDown={onKeyDown} className="text-sm">
          {editable ? (
            <SortableContext items={flat.map((item) => item.node.id)} strategy={verticalListSortingStrategy}>
              {flat.map((item) => row(item))}
            </SortableContext>
          ) : (
            renderLevel(tree)
          )}
        </ul>
      </DndContext>
      {editable && (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => { setEditing({ kind: 'add', parentId: null, position: null, origin: 'user' }); }}>
          + {t('outline.addNode')}
        </Button>
      )}
      {!editable && active && (
        <Button
          variant="outline"
          className="mt-4 w-full"
          onClick={() => {
            setEditing({ kind: 'add', parentId: active.parent_id, position: active.position, origin: 'prerequisite' })
          }}
        >
          + {t('outline.insertPrerequisite')}
        </Button>
      )}
      <EditDialog topicId={topicId} editing={editing} onClose={() => { setEditing(null); }} onDone={refresh} />
    </nav>
  )
}

function Row({
  item,
  topicId,
  active,
  branches,
  activeBranchId,
  editable,
  state,
  onRetry,
  onEdit,
  onMove,
  depth,
  dropRefused,
  promote,
  demote,
  canAddChild,
  onPlace,
  children,
}: {
  item: TreeNode
  topicId: string
  active: boolean
  branches: BranchOut[]
  activeBranchId: string | undefined
  editable: boolean
  state: ExplanationState | undefined
  onRetry: ((nodeId: string) => void) | undefined
  onEdit: (e: Editing) => void
  onMove: (delta: number) => void
  depth: number
  dropRefused: boolean
  promote: Placement | null
  demote: Placement | null
  canAddChild: boolean
  onPlace: (to: Placement | null) => void
  children: ReactNode
}) {
  const { t } = useTranslation()
  const { node } = item
  const { setNodeRef, transform, transition, isDragging, attributes, listeners } = useSortable({ id: node.id, disabled: !editable })
  const style = { transform: CSS.Transform.toString(transform), transition }
  // On a branch's page the branch is the current page; its node stays highlighted as where it is.
  const onBranch = branches.some((b) => b.id === activeBranchId)
  const indent = 0.375 + depth * INDENT_REM
  return (
    <li ref={setNodeRef} style={style} role="treeitem" aria-level={node.depth + 1} aria-selected={active} aria-current={active && !onBranch ? 'page' : undefined}>
      <div
        className={cn('group flex items-center gap-1 rounded-md pr-1', active && 'font-semibold text-foreground', active && !onBranch && 'bg-kb-soft', isDragging && 'opacity-60 outline-1 outline-dashed outline-kb', dropRefused && 'opacity-30')}
        style={{ paddingLeft: `${indent}rem` }}
      >
        {editable && (
          <button type="button" aria-label={t('outline.dragHandle')} className="cursor-grab touch-none p-1 text-muted-foreground pointer-coarse:hidden" {...attributes} {...listeners}>
            <GripVertical className="size-3.5" aria-hidden />
          </button>
        )}
        <Link
          data-node-link
          data-node-id={node.id}
          to={`/topics/${topicId}/nodes/${node.id}`}
          className="flex min-h-9 min-w-0 flex-1 items-center gap-2.5 px-1 py-1 pointer-coarse:min-h-11"
          title={node.summary ?? undefined}
        >
          <span className="min-w-7 shrink-0 text-xs text-muted-foreground tabular-nums">{item.number}</span>
          <span aria-hidden data-status={node.status} className={cn('size-2.5 shrink-0 rounded-full border-[1.5px]', DOT[node.status])} />
          <span className="min-w-0 flex-1 truncate">{node.title}</span>
          <span className="sr-only">{t(`outline.status.${node.status}`)}</span>
          {state === 'generating' && (
            <Badge variant="muted" className="h-5 text-[11px]">
              <Loader2 className="animate-spin" aria-hidden />
              {t('outline.explanation.generating')}
            </Badge>
          )}
        </Link>
        {state === 'failed' && (
          <button
            type="button"
            onClick={() => onRetry?.(node.id)}
            className="inline-flex min-h-9 shrink-0 items-center pointer-coarse:min-h-11"
            title={t('outline.explanation.failed')}
          >
            <Badge variant="warn" className="h-5 text-[11px]">
              {t('outline.explanation.failed')}
            </Badge>
          </button>
        )}
        {editable && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label={`${t('app.edit')}: ${node.title}`}>
                <MoreHorizontal aria-hidden />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => { onEdit({ kind: 'rename', node }); }}>{t('outline.rename')}</DropdownMenuItem>
              {canAddChild && (
                <DropdownMenuItem onSelect={() => { onEdit({ kind: 'add', parentId: node.id, position: null, origin: 'user' }); }}>{t('outline.addChild')}</DropdownMenuItem>
              )}
              <DropdownMenuItem onSelect={() => { onEdit({ kind: 'add', parentId: node.parent_id, position: node.position, origin: 'prerequisite' }); }}>
                {t('outline.addPrerequisite')}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => { onMove(-1); }}>{t('outline.moveUp')}</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => { onMove(1); }}>{t('outline.moveDown')}</DropdownMenuItem>
              <DropdownMenuItem disabled={!promote} onSelect={() => { onPlace(promote); }}>{t('outline.promote')}</DropdownMenuItem>
              <DropdownMenuItem disabled={!demote} onSelect={() => { onPlace(demote); }}>{t('outline.demote')}</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={() => { onEdit({ kind: 'delete', node }); }}>
                {t('outline.deleteNode')}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
      {branches.length > 0 && (
        <ul role="group" aria-label={t('outline.branchesOf', { title: node.title })}>
          {branches.map((b) => {
            const current = b.id === activeBranchId
            return (
              <li key={b.id} role="treeitem" aria-level={node.depth + 2} aria-selected={current} aria-current={current ? 'page' : undefined}>
                <Link
                  data-node-link
                  to={`/topics/${topicId}/nodes/${node.id}/branches/${b.id}`}
                  // Under the node's title: past its number and its dot.
                  style={{ paddingLeft: `${indent + 2.875}rem` }}
                  className={cn(
                    'flex min-h-8 items-center gap-1.5 rounded-md py-1 pr-2 text-[13px] text-muted-foreground hover:text-foreground pointer-coarse:min-h-11',
                    current && 'bg-kb-soft font-semibold text-foreground',
                    b.closed_at && !current && 'opacity-70',
                  )}
                  title={b.title}
                >
                  <CornerDownRight className="size-3 shrink-0" aria-hidden />
                  <span className="min-w-0 flex-1 truncate">{b.title}</span>
                  {b.closed_at && <span className="sr-only">{t('node.closed')}</span>}
                </Link>
              </li>
            )
          })}
        </ul>
      )}
      {children}
    </li>
  )
}

function EditDialog({ topicId, editing, onClose, onDone }: { topicId: string; editing: Editing | null; onClose: () => void; onDone: () => Promise<void> }) {
  const { t } = useTranslation()
  const [title, setTitle] = useState('')
  const [summary, setSummary] = useState('')
  const [deprecate, setDeprecate] = useState(false)
  const [shown, setShown] = useState<Editing | null>(null)
  if (editing !== shown) {
    setShown(editing)
    setTitle(editing?.kind === 'rename' ? editing.node.title : '')
    setSummary(editing?.kind === 'rename' ? (editing.node.summary ?? '') : '')
    setDeprecate(false)
  }
  const save = useMutation({
    mutationFn: async () => {
      if (!editing) return
      if (editing.kind === 'rename') await api.updateNode(editing.node.id, { title: title.trim(), summary: summary.trim() || null })
      else if (editing.kind === 'add')
        await api.addNode(topicId, { title: title.trim(), summary: summary.trim() || null, parent_id: editing.parentId, position: editing.position, origin: editing.origin })
      else await api.deleteNode(editing.node.id, deprecate)
    },
    onSuccess: async () => {
      await onDone()
      onClose()
    },
  })
  const heading =
    editing?.kind === 'rename' ? t('outline.rename') : editing?.kind === 'delete' ? t('outline.deleteNode') : editing?.origin === 'prerequisite' ? t('outline.addPrerequisite') : t('outline.addNode')
  return (
    <Dialog open={editing !== null} onOpenChange={(o) => {
        if (!o) onClose()
      }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{heading}</DialogTitle>
          <DialogDescription className={editing?.kind === 'delete' ? '' : 'sr-only'}>
            {editing?.kind === 'delete' ? t('outline.deleteConfirm', { title: editing.node.title }) : heading}
          </DialogDescription>
        </DialogHeader>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate()
          }}
        >
          {editing?.kind === 'delete' ? (
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={deprecate} onCheckedChange={(v) => { setDeprecate(v === true); }} />
              {t('outline.deprecateEntries')}
            </label>
          ) : (
            <>
              <Label htmlFor="node-title">{t('outline.newTitle')}</Label>
              <Input id="node-title" autoFocus required value={title} onChange={(e) => { setTitle(e.target.value); }} maxLength={200} />
              <Label htmlFor="node-summary">{t('outline.summary')}</Label>
              <Input id="node-summary" value={summary} onChange={(e) => { setSummary(e.target.value); }} />
            </>
          )}
          {save.error && <QueryError error={save.error} />}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {t('app.cancel')}
            </Button>
            <Button type="submit" variant={editing?.kind === 'delete' ? 'destructive' : 'default'} disabled={save.isPending || (editing?.kind !== 'delete' && !title.trim())}>
              {editing?.kind === 'delete' ? t('app.delete') : t('app.save')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

