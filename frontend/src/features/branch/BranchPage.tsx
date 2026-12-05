// A branch thread (design §5.3, §9): questions and answers with their provenance, the composer,
// stop, re-answers after feedback, moving the branch to another node, closing it.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, MoreHorizontal } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import type { BranchPatch, ImportOriginOut, MessageOut } from '@/api/generated'
import { api } from '@/api/endpoints'
import { QueryError, QueryLoading } from '@/components/QueryState'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { AskComposer, type PendingAsk } from '@/features/message/AskComposer'
import { AssistantMessage, type Reanswer } from '@/features/message/AssistantMessage'
import { StreamingMessage } from '@/features/message/StreamingMessage'
import { Busy } from '@/components/StatusLine'
import { useTopicContext } from '@/features/topic/context'
import { toastError } from '@/lib/errors'
import { useFormatDay } from '@/lib/format'
import { cn } from '@/lib/utils'
import { refreshAfterAnswer, useBranch, useLatestAnswer } from '@/lib/queries'
import { runStream, useStream, type StreamRunner } from '@/lib/useStream'

export function BranchPage() {
  const { branchId = '', nodeId = '' } = useParams()
  return <BranchView key={branchId} branchId={branchId} nodeId={nodeId} />
}

function BranchView({ branchId, nodeId }: { branchId: string; nodeId: string }) {
  const { t } = useTranslation()
  const { detail } = useTopicContext()
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const branch = useBranch(branchId)
  const { state, start, stop } = useStream()
  const latest = useLatestAnswer(branchId, state.phase === 'streaming')
  const [lastAsk, setLastAsk] = useState<PendingAsk | null>(null)
  const [moving, setMoving] = useState(false)
  const topicId = detail.topic.id

  // The node comes from the route: known before the branch has loaded.
  const refresh = () => refreshAfterAnswer(queryClient, { nodeId, branchId })
  const run = async (runner: StreamRunner) => {
    // A lost stream may still have committed (design §9): the refresh fetches it.
    await runStream(start, runner)
    await refresh()
  }
  const ask = (pending: PendingAsk) => {
    setLastAsk(pending)
    void run((on, signal) => api.ask(branchId, { question: pending.question, allow_web: pending.allowWeb }, on, signal))
  }
  const reanswer =
    (message: MessageOut): Reanswer =>
    (feedback, note) =>
      void run((on, signal) => api.feedbackReanswer(message.id, { feedback, note, reanswer: true }, on, signal))

  // Arriving from "ask here" with the question: ask it once and drop it from the history entry.
  const started = useRef(false)
  useEffect(() => {
    const pending = (location.state as { ask?: PendingAsk } | null)?.ask
    if (!pending || started.current) return
    started.current = true
    void navigate(location.pathname, { replace: true, state: null })
    ask(pending)
  })

  const update = useMutation({
    mutationFn: (body: BranchPatch) => api.updateBranch(branchId, body),
    onSuccess: async (b, body) => {
      // The topic too: its outline lists the branch (renamed, moved or closed).
      await refreshAfterAnswer(queryClient, { topicId, nodeId: b.node_id, branchId })
      if (body.node_id) {
        // The node it left lists one branch fewer.
        await refreshAfterAnswer(queryClient, { nodeId })
        const title = detail.nodes.find((n) => n.id === b.node_id)?.title ?? ''
        toast.success(t('branch.moved', { title }))
        void navigate(`/topics/${topicId}/nodes/${b.node_id}/branches/${b.id}`, { replace: true })
      }
    },
    onError: toastError,
  })

  // An answer this page is not streaming (the learner left and came back, another tab): stop it there.
  const stopBackground = useMutation({
    mutationFn: (messageId: string) => api.stopMessage(messageId),
    onSuccess: refresh,
    onError: toastError,
  })

  if (branch.isPending) return <QueryLoading />
  if (branch.error) return <QueryError error={branch.error} onRetry={() => void branch.refetch()} />
  const b = branch.data.branch
  const node = detail.nodes.find((n) => n.id === b.node_id)
  const messages = branch.data.messages.filter((m) => m.status === 'done')
  const live = state.phase !== 'idle' && !(state.phase === 'done' && messages.some((m) => m.id === state.messageId))
  const newest = latest.data
  const unanswered = messages.at(-1)?.role === 'user'

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6" data-branch={branchId}>
      <header className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <Link to={`/topics/${topicId}/nodes/${b.node_id}`} className="inline-flex min-h-9 items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
            <ArrowLeft className="size-4" aria-hidden />
            {node?.title}
          </Link>
          <h1 className="mt-1 font-serif text-2xl leading-snug font-medium">{b.title}</h1>
          {branch.data.import_origin && <ImportOrigin origin={branch.data.import_origin} />}
          {b.closed_at && (
            <p className="text-xs text-muted-foreground">
              {t('node.closed')} · {t('branch.reopen')}
            </p>
          )}
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" aria-label={t('app.edit')}>
              <MoreHorizontal aria-hidden />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => { setMoving(true) }}>{t('branch.move')}</DropdownMenuItem>
            {!b.closed_at && <DropdownMenuItem onSelect={() => { update.mutate({ closed: true }) }}>{t('branch.close')}</DropdownMenuItem>}
          </DropdownMenuContent>
        </DropdownMenu>
      </header>

      <ol className="flex flex-col gap-6">
        {messages.map((m) => {
          if (m.role === 'user') {
            return (
              <li key={m.id} className="bubble-you self-end md:max-w-[85%]">
                {m.content_md}
              </li>
            )
          }
          const message = <AssistantMessage message={m} onReanswer={reanswer(m)} onChanged={() => void refresh()} />
          return (
            <li key={m.id}>
              {m.superseded_by ? (
                <details className="text-sm text-muted-foreground">
                  <summary className="cursor-pointer">{t('branch.superseded')}</summary>
                  {message}
                </details>
              ) : (
                message
              )}
            </li>
          )
        })}
        {live && (
          <li>
            {lastAsk && !messages.some((m) => m.role === 'user' && m.content_md === lastAsk.question) && (
              <p className="bubble-you mb-4 ml-auto w-fit md:max-w-[85%]">{lastAsk.question}</p>
            )}
            <StreamingMessage state={state} onStop={stop} onRetry={lastAsk ? () => { ask(lastAsk) } : undefined} />
          </li>
        )}
      </ol>
      {!live && newest?.status === 'streaming' && (
        <div className="flex flex-wrap items-center gap-3">
          <Busy text={t('branch.writing')} />
          <Button variant="outline" size="sm" disabled={stopBackground.isPending} onClick={() => { stopBackground.mutate(newest.id) }}>
            {t('branch.stop')}
          </Button>
        </div>
      )}
      {/* The last question has no answer and none is coming: say why (a stop, a failure) and offer it again. */}
      {!live && unanswered && (newest?.status === 'aborted' || newest?.status === 'failed') && (
        <div className="flex flex-wrap items-center gap-3">
          <p className={cn('text-sm', newest.status === 'failed' ? 'text-destructive' : 'text-muted-foreground')}>{t(`branch.${newest.status}`)}</p>
          {!b.closed_at && (
            <Button variant="outline" size="sm" onClick={() => void run((on, signal) => api.retryAnswer(newest.id, on, signal))}>
              {t('app.retry')}
            </Button>
          )}
        </div>
      )}

      <AskComposer
        className="sticky -bottom-4 border-t bg-background pt-3 pb-4 md:-bottom-6 md:pb-6"
        label={t('branch.composer')}
        placeholder={t('branch.composer')}
        submitLabel={t('branch.send')}
        disabled={state.phase === 'streaming'}
        onAsk={ask}
      />

      <Dialog open={moving} onOpenChange={setMoving}>
        <DialogContent className="max-h-[80vh] overflow-auto">
          <DialogHeader>
            <DialogTitle>{t('branch.moveTitle')}</DialogTitle>
            <DialogDescription className="sr-only">{t('branch.moveTitle')}</DialogDescription>
          </DialogHeader>
          <ul className="text-sm">
            {detail.order.map((item) => (
              <li key={item.node.id}>
                <button
                  type="button"
                  disabled={item.node.id === b.node_id}
                  onClick={() => {
                    setMoving(false)
                    update.mutate({ node_id: item.node.id })
                  }}
                  className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left hover:bg-accent disabled:opacity-50"
                  style={{ paddingLeft: `${0.5 + item.node.depth * 0.9}rem` }}
                >
                  <span className="w-10 shrink-0 font-mono text-xs text-muted-foreground">{item.number}</span>
                  {item.node.title}
                </button>
              </li>
            ))}
          </ul>
        </DialogContent>
      </Dialog>
    </div>
  )
}

/** Where an imported branch came from (design §15): the chat, when it started, the rest of it. */
function ImportOrigin({ origin }: { origin: ImportOriginOut }) {
  const { t } = useTranslation()
  const day = useFormatDay()
  return (
    <div className="mt-1 flex flex-col gap-1 text-xs text-muted-foreground">
      <p>
        {t('branch.importedFrom', { provider: t(`chatImport.provider.${origin.provider}`), title: origin.conversation_title })}
        {origin.started_at && ` · ${day(origin.started_at)}`}
      </p>
      {origin.others.length > 0 && (
        <p className="flex flex-wrap gap-x-2">
          <span>{t('branch.sameChat')}</span>
          {origin.others.map((o) => (
            <Link key={o.branch_id} to={`/topics/${o.topic_id}/nodes/${o.node_id}/branches/${o.branch_id}`} className="underline hover:text-foreground">
              {o.title}
            </Link>
          ))}
        </p>
      )}
    </div>
  )
}
