import { Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { StreamState } from '@/api/sse'

/** Work in progress, said in words next to a spinner. `quiet`: not a live region, for a second
 * indicator next to one that already announces the work. */
export function Busy({ text, quiet = false }: { text: string; quiet?: boolean }) {
  return (
    <p {...(quiet ? {} : { role: 'status', 'aria-live': 'polite' })} className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden />
      {text}
    </p>
  )
}

// The pipeline's actual step while a stream runs (frontend/AGENTS.md rule 4); a tool call names what
// is being searched or read.
export function StatusLine({ state }: { state: StreamState }) {
  const { t } = useTranslation()
  if (state.phase !== 'streaming') return null
  const tool = state.tools.at(-1)
  const answering = state.step === 'answer' || state.step === null
  let text: string
  if (tool && answering && !state.text) text = t(`step.tool.${tool.name}`, { q: tool.query ?? tool.url ?? '', defaultValue: tool.name })
  else text = t(`step.${state.step ?? 'scope'}`, { defaultValue: state.step ?? '' })
  return <Busy text={text} />
}
