// A chat import's segment, read before it is moved (design §15): its turns, and Move to… / Skip /
// Unsorted. Beside the list on a wide screen, in a bottom sheet otherwise.
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, type ImportPlacement } from '@/api/endpoints'
import type { ImportSegmentOut } from '@/api/generated'
import { Markdown } from '@/components/Markdown'
import { QueryError, QueryLoading } from '@/components/QueryState'
import { Button } from '@/components/ui/button'
import { keys } from '@/lib/queries'

export function SegmentPreview({
  runId,
  segment,
  onMove,
  onPlace,
}: {
  runId: string
  segment: ImportSegmentOut
  onMove: () => void
  onPlace: (placement: ImportPlacement) => void
}) {
  const { t } = useTranslation()
  const text = useQuery({
    queryKey: keys.chatImportSegment(runId, segment.id),
    queryFn: () => api.chatImportSegment(runId, segment.id),
  })
  const kind = segment.placement?.kind
  return (
    <div className="flex min-h-0 flex-col gap-3">
      <p className="text-xs text-muted-foreground">{segment.conversation_title}</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={onMove}>
          {t('chatImport.review.moveTo')}
        </Button>
        {kind !== 'skip' && (
          <Button size="sm" variant="outline" onClick={() => { onPlace({ kind: 'skip' }) }}>
            {t('chatImport.review.skip')}
          </Button>
        )}
        {kind !== 'unsorted' && (
          <Button size="sm" variant="outline" onClick={() => { onPlace({ kind: 'unsorted' }) }}>
            {t('chatImport.review.unsorted')}
          </Button>
        )}
      </div>
      {text.isPending ? (
        <QueryLoading />
      ) : text.error ? (
        <QueryError error={text.error} onRetry={() => void text.refetch()} />
      ) : (
        <ol className="flex flex-col gap-3 overflow-y-auto">
          {text.data.turns.map((turn, i) => (
            <li key={i} className={turn.role === 'user' ? 'rounded-md bg-muted px-3 py-2' : 'px-1'}>
              <p className="mb-1 text-xs text-muted-foreground">{t(`chatImport.review.role.${turn.role === 'user' ? 'user' : 'assistant'}`)}</p>
              <Markdown text={turn.content_md} />
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
