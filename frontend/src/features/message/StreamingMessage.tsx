// An answer while it streams: the status line, the tokens so far (uncommitted until `done`, design
// §9), then citations and provenance once done. Stop aborts; an error offers a retry. Until the first
// token a placeholder stands where the answer will be; after it, the end of the text says more is
// coming (the status line is out of sight once a long answer is being read).
import { useDeferredValue } from 'react'
import { useTranslation } from 'react-i18next'
import type { StreamState } from '@/api/sse'
import { Markdown } from '@/components/Markdown'
import { Busy, StatusLine } from '@/components/StatusLine'
import { Button } from '@/components/ui/button'
import { ProvenanceCard, SourceRow } from '@/features/message/AssistantMessage'
import { failureText } from '@/lib/errors'

export function StreamingMessage({ state, onStop, onRetry }: { state: StreamState; onStop: () => void; onRetry?: (() => void) | undefined }) {
  const { t } = useTranslation()
  // Re-parsing the whole answer on every token is quadratic: let React skip renders under load.
  const text = useDeferredValue(state.text)
  if (state.phase === 'idle') return null
  return (
    <article aria-busy={state.phase === 'streaming'} data-streaming={state.phase}>
      <StatusLine state={state} />
      {state.phase === 'done' && state.done && (
        <SourceRow source={state.done.source} citations={state.citations.length} usage={state.done.usage} />
      )}
      {text && <Markdown text={text} />}
      {state.phase === 'streaming' && !text && (
        <div data-testid="stream-placeholder" aria-hidden className="mt-4 space-y-2.5">
          <div className="h-3.5 w-11/12 animate-pulse rounded bg-muted" />
          <div className="h-3.5 w-4/5 animate-pulse rounded bg-muted" />
          <div className="h-3.5 w-3/5 animate-pulse rounded bg-muted" />
        </div>
      )}
      {state.phase === 'streaming' && (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <Button variant="outline" size="sm" onClick={onStop}>
            {t('branch.stop')}
          </Button>
          {/* Not a second live region: the status line above already announces the step. */}
          {text && <Busy quiet text={t('branch.stillWriting')} />}
        </div>
      )}
      {state.phase === 'done' && state.done && (
        <ProvenanceCard citations={state.citations} path={state.done.path} warnings={state.done.warnings} />
      )}
      {state.phase === 'aborted' && <p className="mt-2 text-sm text-muted-foreground">{t('branch.aborted')}</p>}
      {state.phase === 'error' && (
        <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-destructive">
          <span>
            {state.error ? `${t('branch.failed')} ${failureText(state.error.code, state.error.message)}` : t('branch.failed')}
          </span>
          {onRetry && (
            <Button variant="outline" size="sm" onClick={onRetry}>
              {t('app.retry')}
            </Button>
          )}
        </div>
      )}
    </article>
  )
}
