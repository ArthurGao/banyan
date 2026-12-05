// Progress of a chat import (design §15): conversations segmented, grouping batches, tokens against
// the budget; pause, resume, add budget, cancel. Not `RunProgress`: a generation run counts nodes,
// an import counts conversations and batches.
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/endpoints'
import type { ImportControl, ImportRunOut } from '@/api/generated'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Progress } from '@/components/ui/progress'
import { toastError } from '@/lib/errors'
import { useFormatNumber } from '@/lib/format'
import { useSettleChatImport } from '@/lib/queries'

const WORKING: ImportRunOut['status'][] = ['segmenting', 'grouping']
const HELD: ImportRunOut['status'][] = ['paused', 'budget_exhausted']

export function ImportProgress({ run }: { run: ImportRunOut }) {
  const { t } = useTranslation()
  const fmt = useFormatNumber()
  const [adding, setAdding] = useState(false)
  const [amount, setAmount] = useState('')
  const [confirming, setConfirming] = useState(false)
  const change = useMutation({
    mutationFn: (body: ImportControl) => api.changeChatImport(run.id, body),
    onSuccess: useSettleChatImport(),
    onError: toastError,
  })
  const p = run.progress ?? { conversations: run.conversation_ids.length, segmented: 0, failed: 0, batches: 0, grouped: 0 }
  const grouping = p.batches > 0
  const done = grouping ? p.grouped : p.segmented + p.failed
  const total = grouping ? p.batches : p.conversations
  const counted = grouping
    ? t('chatImport.progress.grouped', { done: p.grouped, total: p.batches })
    : t('chatImport.progress.segmented', { done: p.segmented, total: p.conversations })
  const steerable = WORKING.includes(run.status) || HELD.includes(run.status)
  const toggle = WORKING.includes(run.status) ? 'pause' : run.status === 'paused' ? 'resume' : null
  return (
    <section aria-label={t('chatImport.progress.title')} data-import-status={run.status} className="flex flex-col gap-2 border-y py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
        <span className={run.status === 'budget_exhausted' ? 'text-warn' : 'font-medium'}>{t(`chatImport.status.${run.status}`)}</span>
        <span className="text-muted-foreground tabular-nums">
          {t('chatImport.progress.tokens', { used: fmt(run.tokens_used ?? 0), budget: fmt(run.token_budget) })}
        </span>
      </div>
      <Progress value={total ? (done / total) * 100 : 0} aria-label={counted} />
      <p className="text-sm">{counted}</p>
      {p.failed > 0 && <p className="text-sm text-warn">{t('chatImport.progress.failed', { count: p.failed })}</p>}
      {steerable && (
        <div className="mt-1 flex flex-wrap gap-2">
          {toggle && (
            <Button variant="outline" size="sm" disabled={change.isPending} onClick={() => { change.mutate({ action: toggle }) }}>
              {t(`chatImport.${toggle}`)}
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => { setAdding(!adding) }}>
            {t('chatImport.addBudget')}
          </Button>
          <Button variant="ghost" size="sm" disabled={change.isPending} onClick={() => { setConfirming(true) }}>
            {t('chatImport.cancel')}
          </Button>
        </div>
      )}
      {adding && (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (Number(amount) > 0)
              change.mutate({ add_budget: Number(amount) }, {
                onSuccess: () => {
                  setAdding(false)
                  setAmount('')
                },
              })
          }}
        >
          <Input type="number" inputMode="numeric" min={1} aria-label={t('chatImport.addAmount')} placeholder={t('chatImport.addAmount')} value={amount} onChange={(e) => { setAmount(e.target.value) }} />
          <Button type="submit" disabled={!(Number(amount) > 0) || change.isPending}>
            {t('chatImport.add')}
          </Button>
        </form>
      )}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('chatImport.cancelTitle')}
        body={t('chatImport.cancelRunningBody')}
        confirmLabel={t('chatImport.cancel')}
        destructive
        onConfirm={() => { change.mutate({ action: 'cancel' }) }}
      />
    </section>
  )
}
