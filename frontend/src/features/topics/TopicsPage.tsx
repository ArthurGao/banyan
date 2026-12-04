// The topic list (design §11.2), grouped by project once there is one; topics in no project come
// last. Deleting a project keeps its topics (design §4).
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FileUp, MoreHorizontal, Plus } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { toast } from 'sonner'
import type { ProjectOut, TopicSummary } from '@/api/generated'
import { api } from '@/api/endpoints'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { QueryError, QueryLoading } from '@/components/QueryState'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { ImportDocumentDialog } from '@/features/topics/ImportDocumentDialog'
import { NewTopicDialog } from '@/features/topics/NewTopicDialog'
import { ProjectDialog } from '@/features/topics/projects'
import { toastError } from '@/lib/errors'
import { keys, useProjects, useTopics } from '@/lib/queries'

type Naming = { project?: ProjectOut } | null

export function TopicsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const topics = useTopics()
  const projects = useProjects()
  const [creating, setCreating] = useState<{ projectId: string | null } | null>(null)
  const [importing, setImporting] = useState<{ projectId: string | null } | null>(null)
  const [naming, setNaming] = useState<Naming>(null)
  const [deleting, setDeleting] = useState<ProjectOut | null>(null)
  const remove = useMutation({
    mutationFn: (id: string) => api.deleteProject(id),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.projects }),
        queryClient.invalidateQueries({ queryKey: keys.topics }),
      ])
      toast.success(t('projects.deleted'))
    },
    onError: toastError,
  })

  const error = topics.error ?? projects.error
  const grouped = projects.data && projects.data.length > 0
  // Topics by project; a topic whose project is not (or no longer) listed counts as ungrouped.
  const byProject = useMemo(() => {
    const known = new Set(projects.data?.map((p) => p.id))
    const groups = new Map<string | null, TopicSummary[]>()
    for (const topic of topics.data ?? []) {
      const key = topic.project_id !== null && known.has(topic.project_id) ? topic.project_id : null
      groups.set(key, [...(groups.get(key) ?? []), topic])
    }
    return groups
  }, [topics.data, projects.data])
  const inProject = (id: string | null) => byProject.get(id) ?? []
  const ungrouped = inProject(null)

  return (
    <div className="mx-auto max-w-3xl p-4 md:p-8">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="font-serif text-2xl font-medium">{t('topics.title')}</h1>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => { setNaming({}) }}>
            <Plus aria-hidden />
            {t('projects.new')}
          </Button>
          <Button variant="outline" onClick={() => { setImporting({ projectId: null }) }}>
            <FileUp aria-hidden />
            {t('topics.import')}
          </Button>
          <Button onClick={() => { setCreating({ projectId: null }) }}>
            <Plus aria-hidden />
            {t('topics.new')}
          </Button>
        </div>
      </div>
      {(topics.isPending || projects.isPending) && <QueryLoading />}
      {error && <QueryError error={error} onRetry={() => { void topics.refetch(); void projects.refetch() }} />}
      {topics.data && projects.data && !grouped && topics.data.length === 0 && <p className="text-muted-foreground">{t('topics.empty')}</p>}
      {topics.data && projects.data && !grouped && topics.data.length > 0 && <TopicList topics={topics.data} />}
      {topics.data && grouped && (
        <div className="flex flex-col gap-8">
          {projects.data.map((p) => {
            const list = inProject(p.id)
            return (
              <Group key={p.id} title={p.title} count={list.length}
                menu={<ProjectMenu project={p} onNewTopic={() => { setCreating({ projectId: p.id }) }} onImport={() => { setImporting({ projectId: p.id }) }} onRename={() => { setNaming({ project: p }) }} onDelete={() => { setDeleting(p) }} />}
              >
                {list.length > 0 ? <TopicList topics={list} /> : <p className="border-y px-1 py-4 text-sm text-muted-foreground">{t('projects.empty')}</p>}
              </Group>
            )
          })}
          {ungrouped.length > 0 && (
            <Group title={t('projects.none')} count={ungrouped.length}>
              <TopicList topics={ungrouped} />
            </Group>
          )}
        </div>
      )}
      <NewTopicDialog key={creating?.projectId ?? 'none'} open={creating !== null} projectId={creating?.projectId ?? null} onOpenChange={(open) => { if (!open) setCreating(null) }} />
      <ImportDocumentDialog key={`import-${importing?.projectId ?? 'none'}-${importing ? 'open' : 'closed'}`} open={importing !== null} projectId={importing?.projectId ?? null} onOpenChange={(open) => { if (!open) setImporting(null) }} />
      {naming && <ProjectDialog project={naming.project} onClose={() => { setNaming(null) }} />}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => { if (!open) setDeleting(null) }}
        title={t('projects.delete')}
        body={deleting ? t('projects.deleteConfirm', { title: deleting.title, count: inProject(deleting.id).length }) : ''}
        confirmLabel={t('app.delete')}
        destructive
        onConfirm={() => { if (deleting) remove.mutate(deleting.id) }}
      />
    </div>
  )
}

function ProjectMenu({ project, onNewTopic, onImport, onRename, onDelete }: { project: ProjectOut; onNewTopic: () => void; onImport: () => void; onRename: () => void; onDelete: () => void }) {
  const { t } = useTranslation()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={t('projects.actions', { title: project.title })}>
          <MoreHorizontal aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={onNewTopic}>{t('projects.newTopicHere')}</DropdownMenuItem>
        <DropdownMenuItem onSelect={onImport}>{t('projects.importHere')}</DropdownMenuItem>
        <DropdownMenuItem onSelect={onRename}>{t('projects.rename')}</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="destructive" onSelect={onDelete}>{t('projects.delete')}</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function Group({ title, count, menu, children }: { title: string; count: number; menu?: React.ReactNode; children: React.ReactNode }) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <section aria-labelledby={id}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 id={id} className="eyebrow">{title}</h2>
        <div className="flex items-center gap-1 text-xs text-muted-foreground">
          <span className="tabular-nums">{t('projects.count', { count })}</span>
          {menu}
        </div>
      </div>
      {children}
    </section>
  )
}

function TopicList({ topics }: { topics: TopicSummary[] }) {
  const { t } = useTranslation()
  return (
    <ul className="divide-y border-y">
      {topics.map((topic) => (
        <li key={topic.id}>
          <Link to={`/topics/${topic.id}`} className="flex flex-col gap-1 px-1 py-4 hover:bg-accent/50 sm:flex-row sm:items-baseline sm:justify-between">
            <span className="font-serif text-lg">{topic.title}</span>
            <span className="text-sm text-muted-foreground">
              {topic.status === 'archived'
                ? t('topics.archived')
                : topic.outline_status === 'draft'
                  ? t('topics.draft')
                  : t('topics.progress', { done: topic.done, total: topic.nodes })}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}
