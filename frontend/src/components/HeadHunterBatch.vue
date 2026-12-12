<script setup lang="ts">
import { computed, onMounted, onUnmounted, shallowRef, watch } from 'vue'
import type { Age } from '../search'
import OperationProgress from './OperationProgress.vue'

interface Preview {
  id: string | null
  items: Array<{ title: string; company: string; url: string }>
  skipped: number
  source_error: string
  letter: string
}
interface Task {
  id: string
  kind: 'send' | 'connect'
  state: 'queued' | 'running' | 'verification' | 'done' | 'failed'
  sent: number
  skipped: number
  processed: number
  total: number
  error: string
}

const props = defineProps<{ open: boolean; query: string; searchBusy: boolean; snapshotAt?: string }>()
const emit = defineEmits<{ sent: [] }>()
const api = '/api/hh/batch'
const period = shallowRef<Age>('24h')
const preview = shallowRef<Preview | null>(null)
const letter = shallowRef<string | null>(null)
const task = shallowRef<Task | null>(null)
const online = shallowRef<boolean | null>(null)
const preparing = shallowRef(false)
const starting = shallowRef(false)
const previewError = shallowRef('')
const actionError = shallowRef('')
const submittedId = shallowRef('')
const active = computed(() => task.value?.state === 'queued' || task.value?.state === 'running' || task.value?.state === 'verification')
const sites = computed(() => [...new Set(preview.value?.items.map(item => new URL(item.url).hostname.replace(/^www\./, '')))])
const previewQuery = computed(() => {
  if (!props.query) return ''
  const query = new URLSearchParams(props.query)
  query.set('age', period.value)
  return query.toString()
})
let timer: number | undefined
let mounted = false
let previewRequest: AbortController | undefined

async function json<T>(path: string, method = 'GET', signal?: AbortSignal, body?: { letter: string }): Promise<T> {
  const response = await fetch(api + path, {
    method, signal, cache: 'no-store',
    ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Не удалось выполнить действие HH.')
  return data
}

watch([() => props.open, previewQuery, () => props.snapshotAt, () => props.searchBusy], () => {
  previewRequest?.abort()
  preview.value = null
  preparing.value = false
  previewError.value = ''
  void prepare()
}, { immediate: true })

async function prepare() {
  if (!props.open || !previewQuery.value || preparing.value || props.searchBusy) return
  const controller = new AbortController()
  previewRequest?.abort()
  previewRequest = controller
  preparing.value = true
  previewError.value = ''
  actionError.value = ''
  try {
    const result = await json<Preview>('/preview?' + previewQuery.value, 'POST', controller.signal)
    if (!controller.signal.aborted) {
      preview.value = result
      letter.value ??= result.letter
    }
  } catch (reason) {
    if (!controller.signal.aborted) previewError.value = reason instanceof Error ? reason.message : 'Не удалось подготовить список HH.'
  } finally {
    if (!controller.signal.aborted) preparing.value = false
  }
}

async function refreshStatus() {
  try {
    const result = await json<{ online: boolean; task: Task | null }>('/status')
    if (!mounted) return
    online.value = result.online
    const previous = task.value
    task.value = result.task
    if (result.task?.kind === 'send') {
      const sameBatch = previous?.id === result.task.id
      const completed = sameBatch && (previous.state === 'queued' || previous.state === 'running' || previous.state === 'verification') &&
        (result.task.state === 'done' || result.task.state === 'failed')
      if (result.task.sent > (sameBatch ? previous.sent : 0) || (completed && result.task.processed > 0)) emit('sent')
    }
    if (result.task?.kind === 'send' && result.task.state === 'failed' && result.task.id === preview.value?.id &&
        (previous?.id !== result.task.id || previous.state !== 'failed')) void prepare()
  } catch {
    if (mounted) online.value = false
  }
}

async function poll() {
  await refreshStatus()
  if (mounted) timer = window.setTimeout(poll, props.open || active.value ? 1800 : 5000)
}

async function start(path: string) {
  if (!online.value || active.value || starting.value) return
  starting.value = true
  actionError.value = ''
  try {
    const sending = path.endsWith('/send')
    const result = await json<{ id: string }>(path, 'POST', undefined, sending ? { letter: letter.value?.trim() ?? '' } : undefined)
    if (sending) submittedId.value = result.id
    await refreshStatus()
  } catch (reason) {
    actionError.value = reason instanceof Error ? reason.message : 'Не удалось запустить действие HH.'
  } finally {
    starting.value = false
  }
}

onMounted(() => { mounted = true; void poll() })
onUnmounted(() => {
  mounted = false
  previewRequest?.abort()
  window.clearTimeout(timer)
})
</script>

<template>
  <section v-show="props.open" id="hh-batch" class="mail-form mail-batch" aria-labelledby="hh-batch-title" :aria-busy="preparing || starting">
    <h3 id="hh-batch-title">Отклики на вакансии HH</h3>
    <p>Вакансии со всех страниц поиска. Используется резюме по умолчанию в аккаунте HH.</p>
    <label>Период публикации
      <span class="select-control">
        <select v-model="period" :disabled="active || starting">
          <option value="24h">Последние 24 часа</option>
          <option value="3d">Последние 3 дня</option>
          <option value="7d">Последние 7 дней</option>
          <option value="all">За всё время</option>
        </select>
      </span>
    </label>
    <p v-if="preparing" role="status">Готовим список вакансий…</p>
    <OperationProgress v-if="preparing" label="Собираем вакансии HH…" />
    <p v-else-if="!props.query && !props.searchBusy">Сначала выполните поиск вакансий.</p>
    <div v-if="previewError">
      <p class="application-error" role="alert">{{ previewError }}</p>
      <button class="button" type="button" @click="prepare">Повторить</button>
    </div>
    <template v-if="preview">
      <p role="status">Вакансий для отклика: {{ preview.items.length }}. Уже в журнале или очереди: {{ preview.skipped }}.</p>
      <p v-if="preview.source_error" role="status">Выдача HH может быть неполной. {{ preview.source_error }}</p>
      <details v-if="preview.items.length" class="application-list batch-recipients">
        <summary>Список вакансий</summary>
        <ul class="mail-batch-list">
          <li v-for="item in preview.items" :key="item.url">
            <a :href="item.url" target="_blank" rel="noopener noreferrer">{{ item.title }}</a>
            <span v-if="item.company"> · {{ item.company }}</span>
          </li>
        </ul>
      </details>
      <label v-if="preview.id">Сопроводительное письмо
        <small>Дашборд подставит название вместо <code v-text="'{vacancy}'" />. Если у HH нет поля письма, уйдёт отклик с резюме.</small>
        <textarea v-model="letter" rows="6" maxlength="1800" required :disabled="active || starting" />
      </label>
      <div v-if="preview.id" class="mail-actions">
        <button class="button primary" type="button" :disabled="!online || active || starting || preparing || props.searchBusy || !letter?.trim() || submittedId === preview.id"
          @click="start('/' + preview.id + '/send')">Отправить · {{ preview.items.length }}</button>
        <button v-for="site in sites" :key="site" class="button" type="button" :disabled="!online || active || starting"
          @click="start('/connect/' + site)">Войти на {{ site }}</button>
      </div>
    </template>
    <p v-if="online === false" role="status">Локальный обработчик HH отключён.</p>
    <p v-if="actionError || task?.error" class="application-error" role="alert">{{ actionError || task?.error }}</p>
    <p v-if="task?.kind === 'connect' && active" role="status">Войдите в аккаунт в открывшемся окне браузера.</p>
    <p v-else-if="task?.kind === 'connect' && task.state === 'done'" role="status">
      Вход в HH подтверждён. Оставьте окно Chromium открытым до завершения отправки.
    </p>
    <p v-else-if="task?.kind === 'send'" role="status">
      <template v-if="task.state === 'verification'">
        Ждём проверку HH. Пройдите CAPTCHA в открытом Chromium. Отправка продолжится после ответа сайта.
      </template>
      <template v-else>{{ active ? 'Отправляем отклики.' : task.state === 'done' ? 'Отправка завершена.' : 'Отправка остановлена.' }}</template>
      Обработано: {{ task.processed }} из {{ task.total }}. Отправлено: {{ task.sent }}. Пропущено: {{ task.skipped }}.
    </p>
    <OperationProgress v-if="task?.kind === 'send' && active" label="Обрабатываем отклики HH"
      :value="task.processed" :total="task.total" />
  </section>
</template>
