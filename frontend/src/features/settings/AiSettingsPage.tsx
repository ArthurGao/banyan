// Settings › AI (client edition, design §14, C5): which signed-in AI CLI answers. One choice for
// every role; a CLI that is not installed or not signed in shows why and cannot be chosen. Gemini
// asks first, in the app's own dialog: Antigravity's terms forbid this use of its sign-in.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '@/api/endpoints'
import type { CliOptionOut, LlmChoiceIn } from '@/api/generated'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { QueryError } from '@/components/QueryState'
import { keys, useLlmChoice } from '@/lib/queries'

export function AiSettingsPage() {
  const { t } = useTranslation()
  const choice = useLlmChoice()
  const client = useQueryClient()
  const [asking, setAsking] = useState(false)
  const choose = useMutation({
    mutationFn: (body: LlmChoiceIn) => api.chooseLlm(body),
    onSuccess: (view) => client.setQueryData(keys.llmChoice, view),
  })

  // Its own words while loading: checking the CLIs on this computer can take a few seconds.
  if (choice.isPending) return <p className="p-6 text-sm text-muted-foreground">{t('aiSettings.loading')}</p>
  if (choice.isError) return <div className="p-6"><QueryError error={choice.error} onRetry={() => void choice.refetch()} /></div>
  const view = choice.data
  const gemini = view.options.find((o) => o.id === 'gemini')

  const pick = (option: CliOptionOut) => {
    if (option.id === view.chosen || choose.isPending) return
    if (option.id === 'gemini' && !view.gemini_warning_accepted) {
      setAsking(true)
      return
    }
    choose.mutate({ cli: option.id, accept_gemini_warning: false })
  }

  return (
    <div className="mx-auto max-w-2xl space-y-5 p-4 md:p-8">
      <header className="space-y-1">
        <h1 className="font-serif text-2xl">{t('aiSettings.title')}</h1>
        <p className="text-sm text-muted-foreground">{t('aiSettings.intro')}</p>
      </header>
      <fieldset className="space-y-3" disabled={choose.isPending}>
        <legend className="sr-only">{t('aiSettings.title')}</legend>
        {view.options.map((option) => (
          <label
            key={option.id}
            className={`flex cursor-pointer gap-3 rounded-lg border bg-card p-4 has-checked:border-primary has-disabled:cursor-not-allowed has-disabled:opacity-70 pointer-coarse:min-h-11`}
          >
            <input
              type="radio"
              name="ai"
              value={option.id}
              className="mt-1 size-4 accent-primary"
              checked={option.id === view.chosen}
              disabled={!option.ready && option.id !== view.chosen}
              onChange={() => { pick(option) }}
            />
            <span className="min-w-0 flex-1 space-y-1">
              <span className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{option.label}</span>
                <span className={`text-xs ${option.ready ? 'text-kb' : 'text-warn'}`}>
                  {option.ready ? t('aiSettings.ready') : t('aiSettings.notReady')}
                </span>
                {option.warning && <span className="text-xs text-warn">{t('aiSettings.riskBadge')}</span>}
              </span>
              <span className="block text-sm text-muted-foreground">
                {t('aiSettings.strong')} <code>{option.strong_model}</code> · {t('aiSettings.cheap')}{' '}
                <code>{option.cheap_model}</code>
              </span>
              {option.problems.map((problem) => (
                <span key={problem} className="block text-sm text-warn">
                  {problem}
                </span>
              ))}
            </span>
          </label>
        ))}
      </fieldset>
      {choose.isError && <QueryError error={choose.error} />}
      <p className="text-xs text-muted-foreground">{t('aiSettings.models')}</p>
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('aiSettings.geminiTitle')}
        body={gemini?.warning ?? ''}
        confirmLabel={t('aiSettings.geminiAccept')}
        destructive
        onConfirm={() => { choose.mutate({ cli: 'gemini', accept_gemini_warning: true }) }}
      />
    </div>
  )
}
