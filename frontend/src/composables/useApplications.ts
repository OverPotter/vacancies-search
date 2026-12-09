import { computed, onMounted, shallowRef } from 'vue'
import type { Application, Channel } from '../applications'
import type { Vacancy } from '../search'

export function useApplications() {
  const items = shallowRef<Application[]>([])
  const loading = shallowRef(true)
  const error = shallowRef('')
  const byVacancy = computed(() => {
    const groups = new Map<string, Application[]>()
    for (const item of items.value) {
      const group = groups.get(item.vacancy_key)
      if (group) group.push(item)
      else groups.set(item.vacancy_key, [item])
    }
    return groups
  })

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const response = await fetch('/api/applications')
      if (!response.ok) throw new Error()
      items.value = await response.json()
    } catch {
      error.value = 'Не удалось загрузить журнал откликов.'
    } finally {
      loading.value = false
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
    items.value = [...items.value.filter(entry => entry.id !== item.id), item].sort((a, b) => b.id - a.id)
  }

  async function remove(id: number) {
    const response = await fetch('/api/applications/' + id, { method: 'DELETE' })
    if (!response.ok) throw new Error('Не удалось удалить запись.')
    items.value = items.value.filter(item => item.id !== id)
  }

  onMounted(() => { void load() })

  return { items, byVacancy, loading, error, load, record, remove }
}
