// The review of a chat import (design §15): proposed topics (new), existing topics that receive
// segments, then Unsorted, Skipped and the conversations that could not be segmented. Segments are
// moved with a picker; proposed topics and nodes can be renamed, given a child, or deleted (owner
// 2026-12-05); "Build trees" applies it.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, type ImportPlacement } from '@/api/endpoints'
import type { ImportDraftNodeOut, ImportDraftOut, ImportRunOut, ImportSegmentOut } from '@/api/generated'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { QueryError, QueryLoading } from '@/components/QueryState'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ProjectSelect } from '@/features/topics/projects'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { SegmentPreview } from '@/features/import/SegmentPreview'
import { TargetPicker } from '@/features/import/TargetPicker'
import { type ForestNode, type ForestTopic, forest, segmentsByPlace } from '@/features/import/reviewForest'
import { toastError } from '@/lib/errors'
import { useLayout } from '@/lib/layout'
import { keys, useSettleChatImport } from '@/lib/queries'
import { cn } from '@/lib/utils'

type Pending = { kind: 'topic'; key: string; title: string } | { kind: 'node'; key: string; title: string }

export function ReviewTab({ run }: { run: ImportRunOut }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const layout = useLayout()
  const review = useQuery({
    queryKey: keys.chatImportReview(run.id),
    queryFn: () => api.chatImportReview(run.id),
    // A retried conversation's segments land in Unsorted when its job ends.
    refetchInterval: (q) => ((q.state.data?.retrying.length ?? 0) > 0 ? 2000 : false),
  })
  // The run's status moved (a build sent back to review, a build done): what it shows changed.
  useEffect(() => {
    void qc.invalidateQueries({ queryKey: keys.chatImportReview(run.id) })
  }, [qc, run.id, run.status])
  const [selected, setSelected] = useState<string | null>(null)
  const [picking, setPicking] = useState(false)
  const [deleting, setDeleting] = useState<Pending | null>(null)
  const editable = run.status === 'review'
  const refresh = () => void qc.invalidateQueries({ queryKey: keys.chatImportReview(run.id) })
  const wide = layout === 'three'
  const place = useMutation({
    mutationFn: ({ id, placement }: { id: string; placement: ImportPlacement }) => api.placeSegment(run.id, id, placement),
    onSuccess: () => {
      refresh()
      if (!wide) setSelected(null) // the sheet covers the list: show where it went
    },
    onError: toastError,
  })
  const remove = useMutation({
    mutationFn: (p: Pending) => (p.kind === 'topic' ? api.deleteDraft(run.id, p.key) : api.deleteDraftNode(run.id, p.key)),
    onSuccess: refresh,
    onError: toastError,
  })
  const retry = useMutation({
    mutationFn: (conversationId: string) => api.retryConversation(run.id, conversationId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.chatImport(run.id) })
      refresh()
    },
    onError: toastError,
  })
  // Built once per fetch, not per render: a run can hold thousands of segments.
  const topics = useMemo(() => (review.data ? forest(review.data) : []), [review.data])
  const byPlace = useMemo(() => (review.data ? segmentsByPlace(review.data) : new Map<string, ImportSegmentOut[]>()), [review.data])
  if (review.isPending) return <QueryLoading />
  if (review.error) return <QueryError error={review.error} onRetry={() => void review.refetch()} />
  const data = review.data
  const segment = data.segments.find((g) => g.id === selected) ?? null
  const shown = topics.filter((topic) => topic.draftKey !== null || topic.nodes.some((n) => n.draft !== null || byPlace.has(n.id)))
  const rows = (key: string) => (byPlace.get(key) ?? []).map((g) => (
    <SegmentRow key={g.id} segment={g} active={g.id === selected} onOpen={() => { setSelected(g.id) }} />
  ))
  const preview = segment && (
    <SegmentPreview
      runId={run.id}
      segment={segment}
      onMove={() => { setPicking(true) }}
      onPlace={(placement) => { place.mutate({ id: segment.id, placement }) }}
    />
  )
  return (
    <div className="flex flex-col gap-6">
      {data.stale > 0 && (
        <p role="status" className="rounded-md border border-warn/40 px-3 py-2 text-sm text-warn">
          {t('chatImport.review.stale', { count: data.stale })}
        </p>
      )}
      {data.apply_failed && (
        <p role="status" className="rounded-md border border-warn/40 px-3 py-2 text-sm text-warn">
          {t('chatImport.review.applyFailed')}
        </p>
      )}
      <Footer run={run} waiting={data.retrying.length > 0} />
      <div className={cn('grid gap-6', wide && segment && 'grid-cols-[minmax(0,1fr)_minmax(0,1fr)]')}>
        <div className="flex min-w-0 flex-col gap-6">
          {shown.map((topic) => (
            <TopicSection
              key={topic.id}
              runId={run.id}
              topic={topic}
              editable={editable}
              hasSegments={(n) => byPlace.has(n.id)}
              rows={rows}
              onDelete={setDeleting}
              onSaved={refresh}
            />
          ))}
          <Bucket title={t('chatImport.review.unsorted')} empty={t('chatImport.review.noneUnsorted')}>{rows('unsorted')}</Bucket>
          {byPlace.has('skip') && <Bucket title={t('chatImport.review.skipped')}>{rows('skip')}</Bucket>}
          {data.retrying.map((c) => (
            <p key={c.id} role="status" className="text-sm text-muted-foreground">
              {t('chatImport.review.retrying', { title: c.title })}
            </p>
          ))}
          {data.failed_conversations.length > 0 && (
            <Bucket title={t('chatImport.review.failed')}>
              {data.failed_conversations.map((c) => (
                <li key={c.id} className="flex min-h-11 items-center justify-between gap-3 py-1 text-sm">
                  <span className="min-w-0 truncate">{c.title}</span>
                  {editable && (
                    <Button size="sm" variant="outline" aria-label={t('chatImport.review.retryOne', { title: c.title })} disabled={retry.isPending} onClick={() => { retry.mutate(c.id) }}>
                      {t('chatImport.review.retry')}
                    </Button>
                  )}
                </li>
              ))}
            </Bucket>
          )}
        </div>
        {wide && segment && (
          <aside aria-label={segment.title} className="sticky top-4 flex max-h-[85vh] min-w-0 flex-col gap-2 self-start border-l pl-6">
            <h2 className="font-medium">{segment.title}</h2>
            {preview}
          </aside>
        )}
      </div>
      {!wide && (
        <Sheet open={segment !== null} onOpenChange={(open) => { if (!open) setSelected(null) }}>
          <SheetContent side="bottom" className="max-h-[85vh] gap-2 px-4 pb-6">
            <SheetHeader className="px-0">
              <SheetTitle>{segment?.title}</SheetTitle>
            </SheetHeader>
            {preview}
          </SheetContent>
        </Sheet>
      )}
      {segment && (
        <TargetPicker
          topics={topics}
          current={segment.placement ?? null}
          open={picking}
          onOpenChange={setPicking}
          onPick={(placement) => { place.mutate({ id: segment.id, placement }) }}
        />
      )}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => { if (!open) setDeleting(null) }}
        title={t(deleting?.kind === 'topic' ? 'chatImport.review.deleteTopicTitle' : 'chatImport.review.deleteNodeTitle', { title: deleting?.title })}
        body={t('chatImport.review.deleteBody')}
        confirmLabel={t('chatImport.review.delete')}
        destructive
        onConfirm={() => { if (deleting) remove.mutate(deleting) }}
      />
    </div>
  )
}

function Bucket({ title, empty, children }: { title: string; empty?: string; children: React.ReactNode[] }) {
  return (
    <section aria-label={title} className="flex flex-col gap-1">
      <h2 className="text-sm font-medium text-muted-foreground">{title}</h2>
      {children.length > 0 ? <ul className="flex flex-col divide-y border-y">{children}</ul> : empty && <p className="text-sm text-muted-foreground">{empty}</p>}
    </section>
  )
}

function SegmentRow({ segment: g, active, onOpen }: { segment: ImportSegmentOut; active: boolean; onOpen: () => void }) {
  const { t } = useTranslation()
  return (
    <li data-testid="segment" data-title={g.title}>
      <button type="button" onClick={onOpen} className={cn('flex min-h-11 w-full flex-col items-start gap-0.5 px-2 py-1.5 text-left hover:bg-muted', active && 'bg-muted')}>
        <span className="text-sm">{g.title}</span>
        <span className="flex flex-wrap gap-2 text-xs text-muted-foreground">
          <span>{g.conversation_title}</span>
          {g.card_count > 0 && <span>{t('chatImport.review.cards', { count: g.card_count })}</span>}
          {g.segment_failed && <span className="text-warn">{t('chatImport.review.notSplit')}</span>}
        </span>
      </button>
    </li>
  )
}

function TopicSection({
  runId,
  topic,
  editable,
  hasSegments,
  rows,
  onDelete,
  onSaved,
}: {
  runId: string
  topic: ForestTopic
  editable: boolean
  hasSegments: (n: ForestNode) => boolean
  rows: (key: string) => React.ReactNode[]
  onDelete: (p: Pending) => void
  onSaved: () => void
}) {
  const { t } = useTranslation()
  const add = useAddNode(runId, onSaved)
  const rename = useMutation({
    mutationFn: ({ draft: d, title }: { draft: ImportDraftOut; title: string }) =>
      api.putDraft(runId, d.key, { title, goal: d.goal, language: d.language }),
    onSuccess: onSaved,
    onError: toastError,
  })
  // An existing topic shows only the nodes that receive something, and what is proposed in it.
  const nodes = topic.draftKey ? topic.nodes : topic.nodes.filter((n) => n.draft !== null || hasSegments(n))
  return (
    <section aria-label={topic.title} className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {topic.draftKey ? <Badge variant="kb">{t('chatImport.review.newTopic')}</Badge> : <Badge variant="secondary">{t('chatImport.review.existingTopic')}</Badge>}
        {topic.draft && editable ? (
          <InlineName label={t('chatImport.review.rename', { title: topic.title })} value={topic.title} onSave={(title) => { if (topic.draft) rename.mutate({ draft: topic.draft, title }) }} className="font-serif text-lg" />
        ) : (
          <h2 className="font-serif text-lg">{topic.title}</h2>
        )}
        {topic.draftKey && editable && (
          <div className="ml-auto flex gap-1">
            <Button size="sm" variant="ghost" onClick={() => { add.mutate({ topic, parent: null }) }}>
              {t('chatImport.review.addNode')}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => { onDelete({ kind: 'topic', key: topic.draftKey ?? '', title: topic.title }) }}>
              {t('chatImport.review.deleteTopic')}
            </Button>
          </div>
        )}
      </div>
      <ul className="flex flex-col gap-2">
        {nodes.map((n) => (
          <li key={n.id} style={{ paddingLeft: `${n.depth * 1.25}rem` }} className="flex flex-col gap-1">
            <NodeHeader runId={runId} topic={topic} node={n} editable={editable} onDelete={onDelete} onSaved={onSaved} onAdd={() => { add.mutate({ topic, parent: n }) }} />
            {hasSegments(n) && <ul className="flex flex-col divide-y border-y">{rows(n.id)}</ul>}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** The body of a draft node's PUT, from what it is now. */
const nodeBody = (d: ImportDraftNodeOut) => ({
  title: d.title,
  summary: d.summary,
  draft_topic_key: d.draft_topic_key,
  topic_id: d.topic_id,
  parent_key: d.parent_key,
  parent_node_id: d.parent_node_id,
  position: d.position,
})

function useAddNode(runId: string, onSaved: () => void) {
  const { t } = useTranslation()
  return useMutation({
    mutationFn: ({ topic, parent }: { topic: ForestTopic; parent: ForestNode | null }) => {
      const key = `u-${crypto.randomUUID().slice(0, 8)}`
      const inTopic = topic.draftKey ? { draft_topic_key: topic.draftKey, topic_id: null } : { draft_topic_key: null, topic_id: topic.id }
      const under = !parent
        ? { parent_key: null, parent_node_id: null }
        : parent.draft
          ? { parent_key: parent.draft.key, parent_node_id: null }
          : { parent_key: null, parent_node_id: parent.id.slice('node:'.length) }
      return api.putDraftNode(runId, key, { title: t('chatImport.review.newNode'), summary: '', position: 1000, ...inTopic, ...under })
    },
    onSuccess: onSaved,
    onError: toastError,
  })
}

function NodeHeader({
  runId,
  topic,
  node: n,
  editable,
  onDelete,
  onSaved,
  onAdd,
}: {
  runId: string
  topic: ForestTopic
  node: ForestNode
  editable: boolean
  onDelete: (p: Pending) => void
  onSaved: () => void
  onAdd: () => void
}) {
  const { t } = useTranslation()
  const rename = useMutation({
    mutationFn: ({ draft, title }: { draft: ImportDraftNodeOut; title: string }) =>
      api.putDraftNode(runId, draft.key, { ...nodeBody(draft), title }),
    onSuccess: onSaved,
    onError: toastError,
  })
  const canAdd = editable && (n.draft !== null || topic.draftKey === null)
  return (
    <div className="flex min-h-9 flex-wrap items-center gap-2 text-sm">
      {n.draft && editable ? (
        <>
          <span className="text-muted-foreground tabular-nums">{n.number}</span>
          <InlineName label={t('chatImport.review.rename', { title: n.title })} value={n.title} onSave={(title) => { if (n.draft) rename.mutate({ draft: n.draft, title }) }} />
        </>
      ) : (
        <span className={cn(n.draft === null && 'text-muted-foreground')}>{`${n.number} ${n.title}`}</span>
      )}
      {n.draft && <Badge variant="outline">{t('chatImport.review.newNode')}</Badge>}
      {canAdd && (
        <Button size="sm" variant="ghost" onClick={onAdd}>
          {t('chatImport.review.addChild')}
        </Button>
      )}
      {n.draft && editable && (
        <Button size="sm" variant="ghost" onClick={() => { onDelete({ kind: 'node', key: n.draft?.key ?? '', title: n.title }) }}>
          {t('chatImport.review.deleteNode')}
        </Button>
      )}
    </div>
  )
}

function InlineName({ label, value, onSave, className }: { label: string; value: string; onSave: (v: string) => void; className?: string }) {
  const [text, setText] = useState(value)
  const save = () => {
    const next = text.trim()
    if (next && next !== value) onSave(next)
    else setText(value)
  }
  return (
    <Input
      aria-label={label}
      value={text}
      className={cn('h-9 max-w-sm', className)}
      onChange={(e) => { setText(e.target.value) }}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault()
          save()
        }
      }}
    />
  )
}

/** `waiting`: a retried conversation is still being segmented; building now would skip it. */
function Footer({ run, waiting }: { run: ImportRunOut; waiting: boolean }) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  const [project, setProject] = useState<string | null>(null)
  const apply = useMutation({
    mutationFn: () => api.applyChatImport(run.id, { project_id: project }),
    onSuccess: useSettleChatImport(),
    onError: toastError,
  })
  if (run.status === 'applying') return <p className="text-sm">{t('chatImport.status.applying')}</p>
  if (run.status === 'done')
    return (
      <p className="text-sm">
        {t('chatImport.review.built')} <Link to="/" className="underline">{t('chatImport.review.openTopics')}</Link>
      </p>
    )
  if (run.status !== 'review') return null
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button onClick={() => { setConfirming(true) }} disabled={apply.isPending || waiting}>
        {t('chatImport.review.build')}
      </Button>
      <p className="text-sm text-muted-foreground">{t('chatImport.review.buildHint')}</p>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('chatImport.review.buildTitle')}
        body={t('chatImport.review.buildBody')}
        confirmLabel={t('chatImport.review.build')}
        onConfirm={() => { apply.mutate() }}
      >
        <ProjectSelect value={project} onChange={setProject} labelled label={t('chatImport.review.project')} />
      </ConfirmDialog>
    </div>
  )
}

