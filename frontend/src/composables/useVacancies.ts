import { computed, onMounted, onUnmounted, reactive, shallowRef } from 'vue'
import { emptyFilters, type Age, type Filters, type SearchProgress, type SearchResponse } from '../search'

const streamType = 'application/x-ndjson'
type SearchFrame = ({ type: 'progress' } & SearchProgress)
  | { type: 'result'; payload: SearchResponse }
  | { type: 'error'; error: string }

async function readSearch(response: Response, onProgress: (progress: SearchProgress) => void) {
  if (!response.body || !response.headers.get('content-type')?.startsWith(streamType)) {
    return response.json()
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let remainder = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      const lines = (remainder + value).split('\n')
      remainder = lines.pop() ?? ''
      for (const line of lines) {
        const frame: SearchFrame = JSON.parse(line)
        if (frame.type === 'result') return frame.payload
        if (frame.type === 'error') throw new Error(frame.error)
        onProgress(frame)
      }
    }
  } finally {
    reader.releaseLock()
  }
  throw new Error('Поиск прервался. Попробуйте ещё раз.')
}

export function useVacancies() {
  const keyword = shallowRef('Python')
  const company = shallowRef('')
  const filters = reactive(emptyFilters())
  const age = shallowRef<Age>('all')
  const page = shallowRef(1)
  const data = shallowRef<SearchResponse | null>(null)
  const loading = shallowRef(false)
  const refreshing = shallowRef(false)
  const searchProgress = shallowRef<SearchProgress | null>(null)
  const error = shallowRef('')
  const reportQuery = shallowRef('')
  let appliedQuery = { keyword: 'Python', company: '' }
  let appliedFilters: Filters = emptyFilters()
  let controller: AbortController | undefined

  const activeFilters = computed(() => Number(filters.mode !== 'any')
    + Number(filters.english !== 'any') + filters.locations.length
    + Number(!!filters.tag) + Number(!!filters.source))

  async function load(refresh = false, quiet = false) {
    if (quiet && loading.value) return
    controller?.abort()
    const current = new AbortController()
    controller = current
    const params = new URLSearchParams({ age: age.value, page: String(page.value) })
    for (const word of appliedQuery.keyword.split(/\s+/).filter(Boolean)) params.append('keyword', word)
    if (appliedQuery.company) params.set('company', appliedQuery.company)
    for (const place of appliedFilters.locations) params.append('location', place)
    if (appliedFilters.mode !== 'any') params.set('work_mode', appliedFilters.mode)
    if (appliedFilters.english !== 'any') params.set('english', appliedFilters.english)
    if (appliedFilters.tag) params.set('tag', appliedFilters.tag)
    if (appliedFilters.source) params.set('source_filter', appliedFilters.source)
    if (!quiet) {
      loading.value = true
      refreshing.value = refresh
      searchProgress.value = null
      error.value = ''
    }
    try {
      const path = refresh ? '/api/refresh' : '/api/search'
      const response = await fetch(path + '?' + params, {
        method: refresh ? 'POST' : 'GET', signal: current.signal,
        headers: refresh ? { Accept: streamType } : undefined,
      })
      const payload = await readSearch(response, (progress) => {
        if (!current.signal.aborted) searchProgress.value = progress
      })
      if (current.signal.aborted) return
      if ((response.status === 502 || payload.cache_status === 'unavailable') && payload.source_errors) {
        if (quiet) return
        data.value = payload
        reportQuery.value = ''
        error.value = 'Источники не ответили. Повторите поиск позже.'
        return
      }
      if (!response.ok) throw new Error(payload.error || 'Поиск недоступен. Попробуйте ещё раз.')
      data.value = payload
      params.delete('page')
      reportQuery.value = params.toString()
    } catch (reason) {
      if (!quiet && !current.signal.aborted) {
        reportQuery.value = ''
        error.value = reason instanceof TypeError
          ? 'Нет связи с локальным сервером. Проверьте запуск FastAPI.'
          : reason instanceof Error ? reason.message : 'Поиск недоступен.'
      }
    } finally {
      if (controller === current) {
        loading.value = false
        refreshing.value = false
      }
    }
  }

  function submit() {
    appliedQuery = { keyword: keyword.value.trim(), company: company.value.trim() }
    return applyFilters(true)
  }

  function applyFilters(refresh = false) {
    appliedFilters = { ...filters, locations: [...filters.locations] }
    page.value = 1
    return load(refresh)
  }

  function resetFilters() {
    Object.assign(filters, emptyFilters())
    age.value = 'all'
    return applyFilters()
  }

  function setAge(value: Age) {
    age.value = value
    return applyFilters()
  }

  function setPage(value: number) {
    page.value = value
    return load()
  }

  onMounted(() => { void load() })
  onUnmounted(() => controller?.abort())

  return {
    keyword, company, filters, age, data, loading, refreshing, searchProgress, error, activeFilters, reportQuery,
    submit, applyFilters, resetFilters, setAge, setPage, reload: (quiet = false) => load(false, quiet), refresh: () => load(true),
  }
}
