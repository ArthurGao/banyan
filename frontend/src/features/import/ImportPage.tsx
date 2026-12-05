// Chat import (design §15): upload a Claude.ai / ChatGPT export, see what is new since the last import
// with a token estimate, narrow the selection, start it with a budget and follow its progress, then
// review what it proposes. Knowledge cards arrive in I3; the page is behind `chat_import_enabled`.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { memo, useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api } from '@/api/endpoints'
import type { ImportConversationOut, ImportRunOut } from '@/api/generated'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { QueryError, QueryLoading } from '@/components/QueryState'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ImportProgress } from '@/features/import/ImportProgress'
import { ReviewTab } from '@/features/import/ReviewTab'
import { errorMessage, isConflict, toastError } from '@/lib/errors'
import { useFormatDay, useFormatNumber } from '@/lib/format'
import { IMPORT_STATES } from '@/lib/enums'
import { keys, useSettleChatImport } from '@/lib/queries'


export function ImportPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const runs = useQuery({ queryKey: keys.chatImports, queryFn: api.chatImports })
  // `?run=` opens that run; otherwise the unfinished one, if any.
  const runId = params.get('run') ?? runs.data?.find((r) => !r.finished)?.id ?? null
  const open = (id: string | null) => {
    setParams(id ? { run: id } : {})
  }
  return (
    <div className="mx-auto max-w-3xl p-4 md:p-8">
      <h1 className="mb-2 font-serif text-2xl font-medium">{t('chatImport.title')}</h1>
      <p className="mb-6 text-sm text-muted-foreground">{t('chatImport.intro')}</p>
      {runs.isPending && !params.get('run') ? (
        <QueryLoading />
      ) : runId ? (
        <RunView key={runId} runId={runId} onClosed={() => {
          open(null)
        }} onUpload={open} />
      ) : (
        <Upload onDone={open} />
      )}
    </div>
  )
}

function Upload({ onDone }: { onDone: (runId: string) => void }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const settle = useSettleChatImport()
  const upload = useMutation({
    mutationFn: api.uploadChats,
    onSuccess: (run) => {
      settle(run)
      onDone(run.id)
    },
    // Another import is unfinished (another tab, the CLI): the refreshed list opens it here.
    onError: (e) => {
      if (isConflict(e)) void qc.invalidateQueries({ queryKey: keys.chatImports, exact: true })
    },
  })
  return (
    <div className="flex flex-col gap-3">
      <label className="flex flex-col gap-2 text-sm font-medium">
        {t('chatImport.file')}
        <Input
          type="file"
          accept=".zip,.json"
          disabled={upload.isPending}
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) upload.mutate(file)
            e.target.value = ''
          }}
        />
      </label>
      {upload.isPending && <p className="text-sm text-muted-foreground">{t('chatImport.uploading')}</p>}
      {upload.error && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(upload.error)}
        </p>
      )}
    </div>
  )
}

const POLLED: ImportRunOut['status'][] = ['segmenting', 'grouping', 'applying']
const REVIEWABLE: ImportRunOut['status'][] = ['review', 'applying', 'done']

function RunView({ runId, onClosed, onUpload }: { runId: string; onClosed: () => void; onUpload: (id: string) => void }) {
  const { t } = useTranslation()
  const run = useQuery({
    queryKey: keys.chatImport(runId),
    queryFn: () => api.chatImport(runId),
    refetchInterval: (q) => (POLLED.includes(q.state.data?.status ?? 'parsed') ? 2000 : false),
  })
  const [tab, setTab] = useState<string | null>(null)
  if (run.isPending) return <QueryLoading />
  if (run.error) return <QueryError error={run.error} onRetry={() => void run.refetch()} />
  const data = run.data
  const reviewable = REVIEWABLE.includes(data.status)
  const current = reviewable ? (tab ?? 'review') : 'upload'
  return (
    <Tabs value={current} onValueChange={setTab}>
      <TabsList>
        <TabsTrigger value="upload">{t('chatImport.tabs.upload')}</TabsTrigger>
        <TabsTrigger value="review" disabled={!reviewable}>{t('chatImport.tabs.review')}</TabsTrigger>
      </TabsList>
      <TabsContent value="upload" className="flex flex-col gap-6">
        <Summary run={data} />
        {data.status === 'parsed' ? (
          <Selection run={data} onCancelled={onClosed} />
        ) : data.finished ? (
          <>
            <p className="text-sm">{t(`chatImport.status.${data.status}`)}</p>
            <Upload onDone={onUpload} />
          </>
        ) : (
          <ImportProgress run={data} />
        )}
      </TabsContent>
      <TabsContent value="review">{reviewable && <ReviewTab run={data} />}</TabsContent>
    </Tabs>
  )
}

function Summary({ run }: { run: ImportRunOut }) {
  const { t } = useTranslation()
  const fmt = useFormatNumber()
  const { stats } = run
  const counts = IMPORT_STATES.filter((s) => stats[s] > 0).map((s) => t(`chatImport.counts.${s}`, { count: stats[s] }))
  return (
    <section className="flex flex-col gap-1 text-sm">
      <p className="text-muted-foreground">{t('chatImport.from', { provider: t(`chatImport.provider.${run.provider}`), total: stats.total })}</p>
      <p className="text-base font-medium">{counts.join(' · ')}</p>
      {run.status === 'parsed' && <p>{t('chatImport.estimate', { tokens: fmt(run.estimate.tokens) })}</p>}
      {stats.unparseable.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-muted-foreground">{t('chatImport.unparseable', { count: stats.unparseable.length })}</summary>
          <ul className="mt-2 list-disc pl-5 text-muted-foreground">
            {stats.unparseable.map((u, i) => (
              <li key={i}>{t('chatImport.unparseableItem', { title: u.title, reason: u.reason })}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

function Selection({ run, onCancelled }: { run: ImportRunOut; onCancelled: () => void }) {
  const { t } = useTranslation()
  const settle = useSettleChatImport()
  const conversations = run.conversations ?? []
  const [chosen, setChosen] = useState(() => new Set(run.conversation_ids))
  const [confirming, setConfirming] = useState(false)
  const [budget, setBudget] = useState(String(run.token_budget))
  const changed = chosen.size !== run.conversation_ids.length || run.conversation_ids.some((id) => !chosen.has(id))
  const save = useMutation({
    mutationFn: () => api.changeChatImport(run.id, { conversation_ids: [...chosen] }),
    onSuccess: settle,
    onError: toastError,
  })
  const start = useMutation({
    mutationFn: () => api.changeChatImport(run.id, { action: 'start', token_budget: Number(budget) }),
    onSuccess: settle,
    onError: toastError,
  })
  const cancel = useMutation({
    mutationFn: () => api.changeChatImport(run.id, { action: 'cancel' }),
    onSuccess: (next) => {
      settle(next)
      onCancelled()
    },
    onError: toastError,
  })
  // Stable, so a click re-renders one row, not the thousands of a large export.
  const toggle = useCallback((id: string, on: boolean) => {
    setChosen((prev) => {
      const next = new Set(prev)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })
  }, [])
  return (
    <section className="flex flex-col gap-4">
      {conversations.every((c) => c.pending_turns === 0) && <p className="text-sm text-muted-foreground">{t('chatImport.none')}</p>}
      <ul className="flex flex-col divide-y border-y">
        {conversations.map((c) => (
          <Row key={c.id} conversation={c} checked={chosen.has(c.id)} onToggle={toggle} />
        ))}
      </ul>
      <label className="flex max-w-xs flex-col gap-2 text-sm font-medium">
        {t('chatImport.budget')}
        <Input type="number" inputMode="numeric" min={1} value={budget} onChange={(e) => { setBudget(e.target.value) }} />
      </label>
      <div className="flex flex-wrap gap-3">
        <Button
          disabled={changed || run.conversation_ids.length === 0 || !(Number(budget) > 0) || start.isPending}
          onClick={() => {
            start.mutate()
          }}
        >
          {t('chatImport.start')}
        </Button>
        <Button
          variant="outline"
          disabled={!changed || save.isPending}
          onClick={() => {
            save.mutate()
          }}
        >
          {t('chatImport.save')}
        </Button>
        <Button
          variant="outline"
          disabled={cancel.isPending}
          onClick={() => {
            setConfirming(true)
          }}
        >
          {t('chatImport.cancel')}
        </Button>
      </div>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('chatImport.cancelTitle')}
        body={t('chatImport.cancelBody')}
        confirmLabel={t('chatImport.cancel')}
        destructive
        onConfirm={() => {
          cancel.mutate()
        }}
      />
    </section>
  )
}

const Row = memo(function Row({
  conversation: c,
  checked,
  onToggle,
}: {
  conversation: ImportConversationOut
  checked: boolean
  onToggle: (id: string, on: boolean) => void
}) {
  const { t } = useTranslation()
  const day = useFormatDay()
  const id = `conv-${c.id}`
  const selectable = c.pending_turns > 0
  return (
    <li data-conversation={c.id} className="flex min-h-11 items-center gap-3 py-2">
      {selectable ? (
        <Checkbox id={id} checked={checked} onCheckedChange={(v) => {
          onToggle(c.id, v === true)
        }} className="pointer-coarse:size-5" />
      ) : (
        <span className="size-4 shrink-0" aria-hidden />
      )}
      <label htmlFor={selectable ? id : undefined} className={`min-w-0 flex-1 truncate text-sm ${selectable ? '' : 'text-muted-foreground'}`}>
        {c.title}
      </label>
      <span className="shrink-0 text-xs text-muted-foreground">{t(`chatImport.state.${c.state}`)}</span>
      {c.last_message_at && <span className="hidden shrink-0 text-xs text-muted-foreground tabular-nums sm:inline">{day(c.last_message_at)}</span>}
    </li>
  )
})
