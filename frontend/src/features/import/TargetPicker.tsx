// "Move to…" for a chat import's segment (design §15, owner 2026-12-05: a picker on every screen
// size): every existing topic's nodes, numbered and indented, every proposed node, Unsorted, Skip.
import { useTranslation } from 'react-i18next'
import type { ImportPlacement } from '@/api/endpoints'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { type ForestTopic, placementKey } from '@/features/import/reviewForest'

export function TargetPicker({
  topics,
  current,
  open,
  onOpenChange,
  onPick,
}: {
  topics: ForestTopic[]
  current: ImportPlacement | null
  open: boolean
  onOpenChange: (open: boolean) => void
  onPick: (placement: ImportPlacement) => void
}) {
  const { t } = useTranslation()
  const here = placementKey(current)
  const row = (key: string, label: string, placement: ImportPlacement, depth = 0) => (
    <li key={key}>
      <button
        type="button"
        disabled={key === here}
        style={{ paddingLeft: `${0.75 + depth * 1.25}rem` }}
        className="flex min-h-11 w-full items-center rounded-sm pr-3 text-left text-sm hover:bg-muted disabled:text-muted-foreground"
        onClick={() => {
          onPick(placement)
          onOpenChange(false)
        }}
      >
        {label}
      </button>
    </li>
  )
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t('chatImport.review.moveTo')}</DialogTitle>
        </DialogHeader>
        <ul className="flex flex-col">
          {row('unsorted', t('chatImport.review.unsorted'), { kind: 'unsorted' })}
          {row('skip', t('chatImport.review.skip'), { kind: 'skip' })}
        </ul>
        {topics.map((topic) => (
          <section key={topic.id} aria-label={topic.title}>
            <h3 className="mt-2 px-3 text-xs font-medium tracking-wide text-muted-foreground uppercase">
              {topic.title}
              {topic.draftKey && ` · ${t('chatImport.review.newTopic')}`}
            </h3>
            <ul className="flex flex-col">
              {topic.nodes.map((n) => row(n.id, `${n.number} ${n.title}`, n.placement, n.depth))}
            </ul>
          </section>
        ))}
      </DialogContent>
    </Dialog>
  )
}
