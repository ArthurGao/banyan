// Import a document as a topic (design §5.6): pick a file, see the outline it would make, import.
// The server parses both times (preview and import), so nothing is kept between them.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { DocumentPreview, PreviewNode, TopicDetail } from '@/api/generated'
import { api, type DocLanguage } from '@/api/endpoints'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { errorMessage } from '@/lib/errors'
import { buildTree } from '@/lib/outline'
import { keys } from '@/lib/queries'
import { cn } from '@/lib/utils'

const LANGUAGES: DocLanguage[] = ['zh', 'en']

/** The node to open after the import: the outline's first node. */
const firstNode = (detail: TopicDetail): string | null => buildTree(detail.nodes)[0]?.node.id ?? null

function Tree({ nodes, depth = 0 }: { nodes: PreviewNode[]; depth?: number }) {
  const { t } = useTranslation()
  return (
    <ul className={cn('space-y-1', depth > 0 && 'mt-1 pl-5')}>
      {nodes.map((n, i) => (
        <li key={`${n.title}-${i}`} data-depth={depth}>
          <span className="text-sm">{n.title}</span>{' '}
          <span className="text-xs text-muted-foreground">{n.chars > 0 ? t('importDoc.chars', { count: n.chars }) : t('importDoc.noBody')}</span>
          {n.children.length > 0 && <Tree nodes={n.children} depth={depth + 1} />}
        </li>
      ))}
    </ul>
  )
}

/** `projectId`: the project the topic goes in (the caller keys the dialog by it). */
export function ImportDocumentDialog({ open, onOpenChange, projectId = null }: { open: boolean; onOpenChange: (open: boolean) => void; projectId?: string | null }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')

  const preview = useMutation({
    mutationFn: ({ file, language }: { file: File; language: DocLanguage | null }) => api.previewDocument(file, language),
    onSuccess: (p: DocumentPreview) => { setTitle(p.title) },
  })
  const shown = preview.data
  // Only a bilingual document has a language to choose; the pending choice shows while it loads.
  const language = preview.variables?.language ?? (shown?.languages_found.length ? shown.language : null)
  const doImport = useMutation({
    mutationFn: () => {
      if (!file) throw new Error('no file')
      return api.importDocument(file, { language, title: title.trim() || null, projectId })
    },
    onSuccess: async (detail) => {
      await queryClient.invalidateQueries({ queryKey: keys.topics })
      onOpenChange(false)
      const node = firstNode(detail)
      void navigate(node ? `/topics/${detail.topic.id}/nodes/${node}` : `/topics/${detail.topic.id}`)
    },
  })

  const choose = (f: File | null) => {
    setFile(f)
    doImport.reset()
    if (f) preview.mutate({ file: f, language: null })
    else preview.reset()
  }
  const pick = (l: DocLanguage) => {
    if (file) preview.mutate({ file, language: l })
  }
  const error = preview.error ?? doImport.error

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-auto">
        <DialogHeader>
          <DialogTitle className="font-serif">{t('importDoc.title')}</DialogTitle>
          <DialogDescription>{t('importDoc.description')}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="import-file">{t('importDoc.file')}</Label>
            <Input id="import-file" type="file" accept=".html,.htm,.md,.markdown" onChange={(e) => { choose(e.target.files?.[0] ?? null) }} />
          </div>
          {preview.isPending && <p className="text-sm text-muted-foreground">{t('importDoc.reading')}</p>}
          {error && <p role="alert" className="text-sm text-destructive">{errorMessage(error)}</p>}
          {shown && !preview.isPending && (
            <>
              {shown.languages_found.length > 0 && (
                <div className="flex flex-col gap-1.5">
                  <p className="text-sm font-medium">{t('importDoc.language')}</p>
                  <p className="text-xs text-muted-foreground">{t('importDoc.languageHint')}</p>
                  <div role="radiogroup" aria-label={t('importDoc.language')} className="flex gap-2">
                    {LANGUAGES.map((l) => (
                      <button
                        key={l}
                        type="button"
                        role="radio"
                        aria-checked={language === l}
                        onClick={() => { pick(l) }}
                        className={cn('min-h-11 rounded-md border px-4 text-sm', language === l ? 'border-foreground' : 'border-border hover:bg-accent/50')}
                      >
                        {t(`importDoc.${l}`)}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="import-title">{t('importDoc.topicTitle')}</Label>
                <Input id="import-title" value={title} maxLength={200} onChange={(e) => { setTitle(e.target.value) }} />
              </div>
              <div>
                <p className="eyebrow mb-1.5">{t('importDoc.tree')}</p>
                <Tree nodes={shown.nodes} />
              </div>
              {shown.warnings.length > 0 && (
                <ul className="space-y-0.5 text-xs text-warn">
                  {shown.warnings.map((w) => <li key={w.kind}>{t(`importDoc.warnings.${w.kind}`, { count: w.count })}</li>)}
                </ul>
              )}
            </>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => { onOpenChange(false) }}>{t('app.cancel')}</Button>
          <Button disabled={!shown || preview.isPending || doImport.isPending || !title.trim()} onClick={() => { doImport.mutate() }}>
            {doImport.isPending ? t('importDoc.importing') : t('importDoc.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
