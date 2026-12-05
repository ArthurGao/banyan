// Projects group topics (design §4, §11.2): the dialog that names one and the picker that puts a
// topic in one. Radix Select takes no empty value, so "no project" is NONE.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type SyntheticEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { ProjectOut } from '@/api/generated'
import { api } from '@/api/endpoints'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { toastError } from '@/lib/errors'
import { keys, useProjects } from '@/lib/queries'

const NONE = 'none'

/** New project (no `project`) or rename one. Mounted per open, so the name starts fresh. */
export function ProjectDialog({ project, onClose }: { project?: ProjectOut | undefined; onClose: () => void }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [title, setTitle] = useState(project?.title ?? '')
  const save = useMutation({
    mutationFn: () => (project ? api.renameProject(project.id, title.trim()) : api.createProject(title.trim())),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: keys.projects })
      onClose()
    },
    onError: toastError,
  })
  const submit = (e: SyntheticEvent) => {
    e.preventDefault()
    if (title.trim()) save.mutate()
  }
  const heading = project ? t('projects.renameTitle') : t('projects.new')
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="font-serif">{heading}</DialogTitle>
          <DialogDescription className="sr-only">{heading}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4">
          <Input autoFocus aria-label={t('projects.name')} placeholder={t('projects.name')} maxLength={200} value={title} onChange={(e) => { setTitle(e.target.value) }} />
          <DialogFooter>
            <Button type="submit" disabled={!title.trim() || save.isPending}>
              {project ? t('app.save') : t('projects.create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Which project a topic is in; `null` is none. Shows nothing until there is a project to pick;
 * with `labelled`, under a visible label (`label`, or "Project"). */
export function ProjectSelect({ value, onChange, labelled = false, label }: { value: string | null; onChange: (id: string | null) => void; labelled?: boolean; label?: string }) {
  const { t } = useTranslation()
  const projects = useProjects()
  const name = label ?? t('projects.field')
  if (!projects.data?.length) return null
  const select = (
    <Select value={value ?? NONE} onValueChange={(v) => { onChange(v === NONE ? null : v) }}>
      <SelectTrigger className="w-56" aria-label={name}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE}>{t('projects.none')}</SelectItem>
        {projects.data.map((p) => (
          <SelectItem key={p.id} value={p.id}>
            {p.title}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
  if (!labelled) return select
  return (
    <div className="flex flex-col gap-2">
      <Label>{name}</Label>
      {select}
    </div>
  )
}
