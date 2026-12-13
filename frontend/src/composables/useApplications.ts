import { computed, onActivated, onDeactivated, shallowRef } from 'vue'
import { groupApplications, type Application, type Channel } from '../applications'
import type { SearchKind, Vacancy } from '../search'

export function useApplications(kind: SearchKind) {
  const items = shallowRef<Application[]>([])
  const loading = shallowRef(true)
  const error = shallowRef('')
  const byVacancy = computed(() => groupApplications(items.value))
  const journal = computed(() => items.value.filter(item => item.kind === kind))
  let changes = 0

  async function load(quiet = false) {
    const requestedAt = changes
    if (!quiet) {
      loading.value = true
      error.value = ''
    }
    try {
      const response = await fetch('/api/applications')
      if (!response.ok) throw new Error()
      const entries: Application[] = await response.json()
      if (requestedAt === changes) items.value = entries
      error.value = ''
    } catch {
      if (!quiet) error.value = 'Не удалось загрузить журнал откликов.'
    } finally {
      if (!quiet) loading.value = false
    }
  }

  async function record(job: Vacancy, channel: Channel) {
    const { url, title, company, source } = job
    const response = await fetch('/api/applications', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, title, company, source, channel }),
    })
    if (!response.ok) throw new Error('Не удалось сохранить отклик.')
    const item: Application = await response.json()
    changes++
    items.value = [...items.value.filter(entry => entry.id !== item.id), item].sort((a, b) => b.id - a.id)
  }

  async function remove(id: number) {
    const response = await fetch('/api/applications/' + id, { method: 'DELETE' })
    if (!response.ok) throw new Error('Не удалось удалить запись.')
    changes++
    items.value = items.value.filter(item => item.id !== id)
  }

  const refreshOnFocus = () => { if (!loading.value) void load(true) }
  onActivated(() => {
    void load(!loading.value && !error.value)
    window.addEventListener('focus', refreshOnFocus)
  })
  onDeactivated(() => window.removeEventListener('focus', refreshOnFocus))

  return { journal, byVacancy, loading, error, load, record, remove }
}
