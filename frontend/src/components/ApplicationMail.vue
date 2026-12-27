<script setup lang="ts">
import { computed, nextTick, onActivated, onDeactivated, shallowRef, watch } from 'vue'
import { formatDate, inspectVacancy, type Age, type ApplicationLanguage, type SearchKind, type SearchProgress, type Vacancy } from '../search'
import { progressStream, readProgress } from '../progress'
import { telegramContact } from '../telegram'
import HeadHunterBatch from './HeadHunterBatch.vue'
import OperationProgress from './OperationProgress.vue'
import TelegramConnection from './TelegramConnection.vue'

type Status = 'queued' | 'sending' | 'sent' | 'failed' | 'uncertain' | 'cancelled'
type DeliveryChannel = 'mail' | 'telegram'
type BatchMode = DeliveryChannel | 'auto'
type Action = 'template' | 'enqueue' | 'upload' | 'prepare' | 'confirm' | 'cancel'
type TemplateKey = `${DeliveryChannel}:${ApplicationLanguage}`
interface Message {
  id: string
  url: string
  title: string
  recipient: string
  subject: string
  send_at: string
  updated_at: string
  status: Status
  error: string
}
interface Resume { id: number; filename: string; size: number }
interface Mailbox {
  sender: string | null
  config_error: string
  ready: boolean
  items: Message[]
  resumes: Partial<Record<ApplicationLanguage, Resume>>
}
interface MailTemplate { subject: string; body: string }
interface BatchPreview {
  id: string | null
  fetched_at: string
  items: Array<MailTemplate & {
    title: string; company: string; url: string; recipient: string; channel: 'email' | 'telegram'
    language: ApplicationLanguage; resume_filename: string
  }>
  skipped: {
    no_contact?: number; no_email?: number; no_telegram?: number; already_applied: number; duplicate_recipient: number
    caption_too_long?: number; missing_resume_ru?: number; missing_resume_en?: number
  }
  scan: { checked: number; pending: number; unavailable: number; found: number }
  telegram_forms: Array<{ title: string; url: string; telegram_url: string }>
  failed_sources: string[]
}
const labels: Record<Status, string> = {
  queued: 'В очереди', sending: 'Отправляется', sent: 'Отправлено',
  failed: 'Ошибка', uncertain: 'Отправка не подтверждена', cancelled: 'Отменено',
}

const props = defineProps<{ query: string; searchBusy: boolean; kind: SearchKind; snapshotAt?: string }>()
const freelance = computed(() => props.kind === 'freelance')
const job = defineModel<Vacancy | null>('job', { required: true })
const emit = defineEmits<{ sent: [] }>()
const panel = shallowRef<HTMLElement | null>(null)
const recipientField = shallowRef<HTMLInputElement | null>(null)
const subjectField = shallowRef<HTMLInputElement | null>(null)
const resumeField = shallowRef<HTMLInputElement | null>(null)
const uploadLanguage = shallowRef<ApplicationLanguage>('ru')
const language = shallowRef<ApplicationLanguage>('ru')
const languages = { ru: 'Русский (RU)', en: 'Английский (EN)' } as const
const mailbox = shallowRef<Mailbox | null>(null)
const telegramBox = shallowRef<Mailbox | null>(null)
const channel = shallowRef<DeliveryChannel>('mail')
const inTelegram = computed(() => channel.value === 'telegram')
const connected = computed(() => inTelegram.value ? telegramBox.value?.ready : mailbox.value?.ready)
const resumes = computed(() => mailbox.value?.resumes ?? telegramBox.value?.resumes ?? {})
const resume = computed(() => resumes.value[language.value])
const hasResume = computed(() => Object.keys(resumes.value).length > 0)
const outbox = computed(() => [
  ...(mailbox.value?.items ?? []).map(item => ({ ...item, channel: 'mail' as const })),
  ...(telegramBox.value?.items ?? []).map(item => ({ ...item, channel: 'telegram' as const })),
].sort((a, b) => b.updated_at.localeCompare(a.updated_at)))
const mailboxError = shallowRef('')
const loadingMailbox = shallowRef(true)
const subject = shallowRef('')
const body = shallowRef('')
const recipient = shallowRef('')
const checkingContact = shallowRef(false)
const foundContact = shallowRef<{ email: string; telegram_url: string } | null>(null)
const contactHint = shallowRef('')
const when = shallowRef('')
const action = shallowRef<Action | null>(null)
const working = computed(() => action.value !== null)
const message = shallowRef('')
const error = shallowRef('')
const templates = shallowRef<Partial<Record<TemplateKey, MailTemplate>>>({})
const templateKey = computed<TemplateKey>(() => `${channel.value}:${language.value}`)
const template = computed(() => templates.value[templateKey.value])
const editingTemplate = shallowRef(false)
const batchOpen = shallowRef(false)
const hhBatchOpen = shallowRef(false)
const batchMode = shallowRef<BatchMode>('mail')
const batchEndpoint = computed(() => ({
  mail: '/api/mail/batch',
  telegram: '/api/telegram/batch',
  auto: '/api/mail/batch/auto',
})[batchMode.value])
const batchReady = computed(() => batchMode.value === 'telegram' ? telegramBox.value?.ready
  : mailbox.value?.ready || (batchMode.value === 'auto' && telegramBox.value?.ready))
const canPrepareBatch = computed(() => batchMode.value === 'telegram' || batchReady.value)
const batchTitles = { mail: 'Рассылка по SMTP', telegram: 'Отклики в Telegram', auto: 'Отклики по доступным контактам' }
const missingContacts = { mail: 'Без адреса', telegram: 'Без контакта Telegram', auto: 'Без контакта для отклика' }
const period = shallowRef<Exclude<Age, 'all'>>('24h')
const preview = shallowRef<BatchPreview | null>(null)
const batchProgress = shallowRef<SearchProgress | null>(null)
const batchElapsed = shallowRef(0)
const batchEstimate = shallowRef<number | null>(null)
const batchProgressLabel = computed(() => {
  const progress = batchProgress.value
  if (!progress?.total) return 'Готовим список получателей…'
  return progress.completed < progress.total ? 'Проверяем страницы объявлений' : 'Собираем список получателей…'
})
const batchTiming = computed(() => {
  const elapsed = `Прошло ${formatDuration(batchElapsed.value)}`
  return batchEstimate.value ? `${elapsed} · Осталось примерно ${formatDuration(batchEstimate.value)}` : elapsed
})
const queue = computed(() => {
  const now = Date.now()
  const sending = outbox.value.filter(item => item.status === 'sending')
  const waiting = outbox.value.filter(item => item.status === 'queued' && Date.parse(item.send_at) <= now)
  const scheduled = outbox.value.filter(item => item.status === 'queued' && Date.parse(item.send_at) > now)
    .sort((a, b) => a.send_at.localeCompare(b.send_at))
  const ready = waiting.some(item => item.channel === 'mail' ? mailbox.value?.ready : telegramBox.value?.ready)
  return { sending, waiting, scheduled, ready }
})
const operationLabels: Record<Action, string> = {
  template: 'Сохраняем шаблон…', enqueue: 'Ставим отклик в очередь…', upload: 'Загружаем PDF…',
  prepare: 'Проверяем страницы объявлений…', confirm: 'Добавляем отклики в очередь…', cancel: 'Отменяем отправку…',
}
const operationLabel = computed(() => action.value ? operationLabels[action.value] : 'Выполняем операцию…')
const batchQuery = computed(() => {
  if (!props.query) return ''
  const query = new URLSearchParams(props.query)
  query.set('age', period.value)
  return query.toString()
})
let poll: number | undefined
let batchRequest: AbortController | undefined

function formatDuration(seconds: number) {
  return seconds < 60 ? `${seconds} сек` : `${Math.floor(seconds / 60)} мин ${seconds % 60} сек`
}

const telegramTarget = computed(() => {
  const current = telegramContact(recipient.value)
  const advertised = telegramContact(foundContact.value?.telegram_url || job.value?.telegram_url || '')
  return current && advertised?.handle === current.handle && advertised.start && !current.start ? advertised : current
})
const telegramLink = computed(() => telegramTarget.value?.url || '')

function selectChannel(value: DeliveryChannel) {
  const changed = channel.value !== value
  channel.value = value
  const vacancy = job.value
  const telegram = telegramContact(foundContact.value?.telegram_url || vacancy?.telegram_url || '')
  recipient.value = value === 'telegram'
    ? (telegram ? (telegram.start ? telegram.url : '@' + telegram.handle) : '')
    : foundContact.value?.email || vacancy?.application_email || ''
  if (changed) showTemplate()
}

function selectLanguage(value: ApplicationLanguage) {
  language.value = value
  error.value = ''
  showTemplate()
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.value = 'Текст отклика скопирован.'
  } catch {
    error.value = 'Не удалось скопировать текст. Выделите его в поле сообщения.'
  }
}

function render(text: string, vacancy: Vacancy) {
  const company = vacancy.company.trim() || (language.value === 'en' ? 'hiring' : 'по подбору персонала')
  return text.replace(/\{vacancy\}|\{company\}/g, token =>
    token === '{vacancy}' ? vacancy.title : company)
}

async function requireSuccess(response: Response, fallback: string) {
  if (response.ok) return response
  const payload = await response.json().catch(() => null)
  throw new Error(typeof payload?.detail === 'string' ? payload.detail : fallback)
}

function feedback(reason: unknown, fallback: string) {
  error.value = reason instanceof Error && !(reason instanceof TypeError) ? reason.message : fallback
}

async function refreshChannel(path: DeliveryChannel, box: typeof mailbox) {
  const response = await fetch(`/api/${path}?kind=${props.kind}`, { cache: 'no-store' })
  if (!response.ok) throw new Error()
  const result: Mailbox = await response.json()
  const sent = new Set(box.value?.items.filter(item => item.status === 'sent').map(item => item.id))
  if (box.value && result.items.some(item => item.status === 'sent' && !sent.has(item.id))) emit('sent')
  box.value = result
}

async function refreshMailbox() {
  try {
    const results = await Promise.allSettled([
      refreshChannel('mail', mailbox), refreshChannel('telegram', telegramBox),
    ])
    mailboxError.value = results.some(result => result.status === 'rejected') ? 'Не удалось загрузить очередь откликов.' : ''
  } catch {
    mailboxError.value = 'Не удалось загрузить очередь откликов.'
  }
}

function fillEditor() {
  const current = job.value
  if (!template.value) {
    subject.value = ''
    body.value = ''
    return
  }
  subject.value = current
    ? render(template.value.subject, current).trim().replace(/\s+/g, ' ')
    : template.value.subject
  body.value = current ? render(template.value.body, current) : template.value.body
}

function showTemplate() {
  fillEditor()
  if (!template.value) void loadTemplate()
}

async function loadTemplate() {
  const key = templateKey.value
  const path = `/api/${channel.value}/template?language=${language.value}`
  try {
    const response = await requireSuccess(await fetch(path), 'Не удалось загрузить шаблон.')
    const data: MailTemplate = await response.json()
    if (templates.value[key]) return
    templates.value = { ...templates.value, [key]: data }
    if (templateKey.value === key && (job.value || editingTemplate.value)) fillEditor()
  } catch {
    if (templateKey.value === key) error.value = 'Не удалось загрузить сохранённый шаблон.'
  }
}

async function startEditor() {
  const vacancy = job.value
  foundContact.value = null
  if (vacancy) {
    language.value = vacancy.application_language
    channel.value = vacancy.telegram_url && !vacancy.application_email ? 'telegram' : 'mail'
    selectChannel(channel.value)
  }
  checkingContact.value = !!vacancy && !vacancy.source.startsWith('telegram:')
  contactHint.value = ''
  when.value = ''
  error.value = ''
  message.value = ''
  editingTemplate.value = !job.value
  batchOpen.value = false
  hhBatchOpen.value = false
  preview.value = null
  showTemplate()
  await nextTick()
  panel.value?.scrollIntoView({ block: 'start' })
  const field = job.value && (!recipient.value || inTelegram.value) ? recipientField : subjectField
  field.value?.focus({ preventScroll: true })
  if (vacancy && job.value === vacancy && checkingContact.value) {
    try {
      const options = await inspectVacancy(vacancy)
      if (job.value !== vacancy) return
      foundContact.value = options
      if (!recipient.value) {
        selectChannel(!inTelegram.value && !options.email && options.telegram_url ? 'telegram' : channel.value)
      }
      if (options.status === 'unavailable') contactHint.value = 'Не удалось прочитать страницу источника.'
    } catch {
      if (job.value === vacancy) contactHint.value = 'Не удалось проверить страницу источника.'
    } finally {
      if (job.value === vacancy) checkingContact.value = false
    }
  }
}

watch(job, (value) => { if (value) void startEditor() })
watch([batchQuery, () => props.snapshotAt], () => { preview.value = null })
watch([batchOpen, batchQuery, () => props.snapshotAt, () => props.searchBusy], () => { batchRequest?.abort() })
onActivated(async () => {
  if (!job.value && !editingTemplate.value) templates.value = {}
  poll = window.setInterval(() => {
    if (outbox.value.some(item => item.status === 'queued' || item.status === 'sending') ||
        (inTelegram.value && (batchOpen.value || job.value))) {
      void refreshMailbox()
    }
  }, 4000)
  try {
    await refreshMailbox()
  } finally {
    loadingMailbox.value = false
  }
})
onDeactivated(() => {
  if (poll !== undefined) window.clearInterval(poll)
  batchRequest?.abort()
})

async function saveTemplate() {
  action.value = 'template'
  error.value = ''
  message.value = ''
  try {
    const key = templateKey.value
    const data = { subject: subject.value, body: body.value }
    await requireSuccess(await fetch(`/api/${channel.value}/template?language=${language.value}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    }), 'Не удалось сохранить шаблон.')
    templates.value = { ...templates.value, [key]: data }
    message.value = 'Шаблон сохранён.'
  } catch (reason) {
    feedback(reason, 'Не удалось сохранить шаблон.')
  } finally {
    action.value = null
  }
}

async function enqueue() {
  const vacancy = job.value
  if (!vacancy || !connected.value || !resume.value || working.value ||
      (inTelegram.value && (checkingContact.value || !telegramTarget.value || telegramTarget.value.manual))) return
  action.value = 'enqueue'
  error.value = ''
  message.value = ''
  try {
    const { url, title, source, company } = vacancy
    await requireSuccess(await fetch('/api/' + channel.value, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url, title, source, company, recipient: recipient.value,
        subject: subject.value, body: body.value,
        language: language.value, resume_id: resume.value.id,
        send_at: when.value ? new Date(when.value).toISOString() : null,
      }),
    }), 'Проверьте поля письма.')
    await refreshMailbox()
    if (job.value === vacancy) job.value = null
    message.value = 'Отклик поставлен в очередь.'
  } catch (reason) {
    feedback(reason, 'Не удалось поставить письмо в очередь.')
    await refreshMailbox()
  } finally {
    action.value = null
  }
}

function chooseResume(value: ApplicationLanguage) {
  uploadLanguage.value = value
  resumeField.value?.click()
}

async function uploadResume(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || working.value) return
  error.value = ''
  message.value = ''
  if (file.size > 5 * 1024 * 1024) {
    error.value = 'Максимальный размер PDF — 5 МБ.'
    return
  }
  action.value = 'upload'
  try {
    const target = uploadLanguage.value
    await requireSuccess(await fetch('/api/mail/resume?' + new URLSearchParams({ filename: file.name, language: target }), {
      method: 'PUT', headers: { 'Content-Type': 'application/pdf' }, body: file,
    }), 'Не удалось загрузить резюме.')
    preview.value = null
    await refreshMailbox()
    message.value = `Резюме ${target.toUpperCase()} загружено.`
  } catch (reason) {
    feedback(reason, 'Не удалось загрузить резюме.')
  } finally {
    action.value = null
  }
}

function toggleHhBatch() {
  hhBatchOpen.value = !hhBatchOpen.value
  if (hhBatchOpen.value) {
    batchOpen.value = false
    job.value = null
    editingTemplate.value = false
  }
}

function toggleBatch(value: BatchMode) {
  hhBatchOpen.value = false
  batchOpen.value = !batchOpen.value || batchMode.value !== value
  batchMode.value = value
  if (value !== 'auto') channel.value = value
  preview.value = null
  if (batchOpen.value) {
    job.value = null
    editingTemplate.value = false
    error.value = ''
    message.value = ''
  }
}

async function prepareBatch() {
  const query = batchQuery.value
  const snapshotAt = props.snapshotAt
  const target = batchEndpoint.value
  if (!query || !canPrepareBatch.value || !hasResume.value || props.searchBusy || working.value) return
  error.value = ''
  message.value = ''
  preview.value = null
  batchProgress.value = null
  batchElapsed.value = 0
  batchEstimate.value = null
  action.value = 'prepare'
  const controller = new AbortController()
  batchRequest = controller
  const started = performance.now()
  const timer = window.setInterval(() => { batchElapsed.value = Math.floor((performance.now() - started) / 1000) }, 1000)
  let baseline: { progress: SearchProgress; time: number } | undefined

  function updateProgress(progress: SearchProgress) {
    if (controller.signal.aborted) return
    batchProgress.value = progress
    const now = performance.now()
    if (!baseline || baseline.progress.total !== progress.total || baseline.progress.completed > progress.completed) {
      baseline = { progress, time: now }
      batchEstimate.value = null
    }
    const processed = progress.completed - baseline.progress.completed
    const elapsed = (now - baseline.time) / 1000
    const remaining = progress.total - progress.completed
    if (!remaining) batchEstimate.value = null
    else if (processed >= 8 && elapsed >= 1) batchEstimate.value = Math.ceil(remaining * elapsed / processed / 5) * 5
  }

  try {
    let payload: BatchPreview
    do {
      const response = await requireSuccess(await fetch(target + '/preview?' + query, {
        method: 'POST', signal: controller.signal, headers: { Accept: progressStream },
      }), 'Не удалось подготовить список получателей.')
      payload = await readProgress<BatchPreview>(response, updateProgress, 'Проверка прервалась. Сформируйте список заново.')
      if (controller.signal.aborted || query !== batchQuery.value || props.snapshotAt !== snapshotAt) return
      const completed = payload.scan.checked + payload.scan.unavailable
      updateProgress({ completed, total: completed + payload.scan.pending })
    } while (payload.scan.pending > 0)
    preview.value = payload
  } catch (reason) {
    if (!controller.signal.aborted) feedback(reason, 'Не удалось подготовить список получателей.')
  } finally {
    window.clearInterval(timer)
    batchRequest = undefined
    action.value = null
  }
}

async function confirmBatch() {
  const id = preview.value?.id
  if (!id || !batchReady.value || props.searchBusy || working.value) return
  action.value = 'confirm'
  error.value = ''
  message.value = ''
  try {
    const response = await requireSuccess(await fetch(batchEndpoint.value + '/' + id + '/confirm', {
      method: 'POST',
    }), 'Не удалось поставить письма в очередь.')
    const result: { queued: number; skipped: number } = await response.json()
    preview.value = null
    batchOpen.value = false
    await refreshMailbox()
    message.value = `Откликов поставлено в очередь: ${result.queued}.`
    if (result.skipped) message.value += ` Уже обработано после предпросмотра: ${result.skipped}.`
  } catch (reason) {
    feedback(reason, 'Не удалось поставить письма в очередь.')
  } finally {
    action.value = null
  }
}

async function cancel(id: string, target: DeliveryChannel) {
  action.value = 'cancel'
  error.value = ''
  try {
    const response = await fetch('/api/' + target + '/' + id, { method: 'DELETE' })
    if (!response.ok) throw new Error()
  } catch {
    error.value = 'Не удалось отменить письмо. Проверьте его текущий статус.'
  } finally {
    await refreshMailbox()
    action.value = null
  }
}
</script>

<template>
  <section id="mail" ref="panel" class="panel journal" aria-labelledby="mail-title">
    <header class="results-header">
      <div>
        <h2 id="mail-title">Отправка откликов</h2>
        <p v-if="mailbox?.sender">Отправитель · {{ mailbox.sender }}</p>
        <p v-else-if="mailbox">{{ mailbox.config_error || 'Для отправки подключите SMTP в настройках запуска.' }}</p>
      </div>
      <div class="mail-actions">
        <button class="button" type="button" :disabled="working" @click="job = null; startEditor()">Редактировать шаблон</button>
        <button v-if="!freelance" class="button" type="button" :aria-expanded="hhBatchOpen" :disabled="working"
          :aria-controls="hhBatchOpen ? 'hh-batch' : undefined"
          @click="toggleHhBatch">Откликнуться на все вакансии HH</button>
        <button class="button" type="button" :aria-expanded="batchOpen && batchMode === 'mail'" :disabled="working"
          @click="toggleBatch('mail')">Откликнуться всем по SMTP</button>
        <button class="button" type="button" :aria-expanded="batchOpen && batchMode === 'telegram'" :disabled="working"
          @click="toggleBatch('telegram')">Откликнуться всем в Telegram</button>
        <button class="button" type="button" :aria-expanded="batchOpen && batchMode === 'auto'" :disabled="working"
          @click="toggleBatch('auto')">Откликнуться по доступным контактам</button>
      </div>
    </header>
    <HeadHunterBatch v-if="!freelance" :open="hhBatchOpen" :query="props.query" :search-busy="props.searchBusy" :snapshot-at="props.snapshotAt"
      @sent="emit('sent')" />
    <TelegramConnection :delivery-ready="telegramBox?.ready" @connected="refreshMailbox" />
    <div v-if="mailboxError" class="journal-message">
      <p role="alert">{{ mailboxError }}</p>
      <button class="button" type="button" @click="refreshMailbox">Повторить</button>
    </div>
    <OperationProgress v-if="loadingMailbox" label="Загружаем очередь и историю откликов…" />
    <OperationProgress v-if="working && action !== 'prepare' && action !== 'confirm'" :label="operationLabel" />
    <OperationProgress v-if="queue.sending.length || queue.waiting.length"
      :label="`Очередь отправки · сейчас ${queue.sending.length}, ожидают ${queue.waiting.length}`" />
    <div class="mail-resume">
      <input ref="resumeField" type="file" accept=".pdf,application/pdf" hidden @change="uploadResume" />
      <div v-for="(label, code) in languages" :key="code" class="mail-resume-option">
        <div>
          <strong>Резюме · {{ label }}</strong>
          <p>{{ resumes[code]?.filename || 'PDF до 5 МБ' }}</p>
        </div>
        <button class="button" type="button" :disabled="working" @click="chooseResume(code)">
          {{ resumes[code] ? 'Заменить' : 'Загрузить' }} {{ code.toUpperCase() }}
        </button>
      </div>
    </div>
    <form v-if="job || editingTemplate" class="mail-form" @submit.prevent="job ? enqueue() : saveTemplate()">
      <h3>{{ job ? job.title : 'Шаблон сопроводительного письма' }}</h3>
      <p v-if="editingTemplate"><code v-text="'{vacancy}'" /> — название объявления, <code v-text="'{company}'" /> — компания.</p>
      <label>Канал отправки
        <span class="select-control">
          <select :value="channel" :disabled="working"
            @change="selectChannel(($event.target as HTMLSelectElement).value as DeliveryChannel)">
            <option value="mail">Почта</option>
            <option value="telegram">Telegram</option>
          </select>
        </span>
      </label>
      <label>{{ job ? 'Язык письма и резюме' : 'Язык шаблона' }}
        <span class="select-control">
          <select :value="language" :disabled="working"
            @change="selectLanguage(($event.target as HTMLSelectElement).value as ApplicationLanguage)">
            <option v-for="(label, code) in languages" :key="code" :value="code">{{ label }}</option>
          </select>
        </span>
      </label>
      <label v-if="job">
        Получатель
        <small v-if="checkingContact" role="status">Проверяем страницу объявления…</small>
        <small v-else-if="!recipient">{{ contactHint || 'Открытый контакт для отклика не найден. Его можно указать вручную.' }}</small>
        <input ref="recipientField" v-model="recipient" :type="inTelegram ? 'text' : 'email'"
          :placeholder="inTelegram ? '@recruiter' : 'hr@example.org'" required maxlength="254" />
      </label>
      <p v-if="job && inTelegram && telegramTarget?.manual" class="journal-message">
        Этот адрес ведёт на Telegram-бота. Личный аккаунт не может отправить ему PDF от своего имени.
        Откройте ссылку и нажмите Start, чтобы заполнить анкету бота.
      </p>
      <label v-if="!job || !inTelegram">Тема<input ref="subjectField" v-model="subject" :disabled="!template || working" required maxlength="500" /></label>
      <label>{{ job && inTelegram ? 'Сообщение Telegram' : 'Сопроводительное письмо' }}
        <small v-if="job && inTelegram">{{ body.length }} из 1024 символов для подписи к PDF</small>
        <textarea v-model="body" :disabled="!template || working" required rows="11" maxlength="20000" />
      </label>
      <label v-if="job">
        Время отправки <small>Оставьте пустым для отправки сейчас. Время местное.</small>
        <input v-model="when" type="datetime-local" />
      </label>
      <p v-if="job" role="status">{{ resume ? 'Приложение · ' + resume.filename : `Загрузите резюме ${language.toUpperCase()} в PDF.` }}</p>
      <div class="mail-actions">
        <button v-if="job" class="button primary" type="submit"
          :disabled="working || !template || !connected || !resume || (inTelegram && (!telegramLink || telegramTarget?.manual || body.length > 1024))">
          {{ when ? 'Запланировать отправку' : 'Поставить в очередь' }}
        </button>
        <button v-else class="button primary" type="submit" :disabled="working || !template">Сохранить шаблон</button>
        <button v-if="job && inTelegram && body" class="button" type="button" @click="copyText(body)">Скопировать текст</button>
        <a v-if="job && inTelegram && telegramLink" :href="telegramLink" target="_blank" rel="noopener noreferrer">Открыть чат ↗</a>
        <button v-if="!template" class="button" type="button" @click="loadTemplate()">Загрузить шаблон</button>
        <button class="text-button" type="button" :disabled="working" @click="job = null; editingTemplate = false">Закрыть</button>
      </div>
    </form>
    <form v-if="batchOpen" class="mail-form mail-batch" @submit.prevent="prepareBatch">
      <h3>{{ batchTitles[batchMode] }}</h3>
      <p>Действуют фильтры последнего поиска. В список попадут объявления со всех страниц за выбранный период.</p>
      <label>
        Период публикации
        <span class="select-control">
          <select v-model="period" :disabled="working">
            <option value="24h">Последние 24 часа</option>
            <option value="3d">Последние 3 дня</option>
            <option value="7d">Последние 7 дней</option>
          </select>
        </span>
      </label>
      <p v-if="searchBusy" role="status">Ждём завершения поиска.</p>
      <p v-else-if="!hasResume">Загрузите PDF, чтобы подготовить рассылку.</p>
      <p v-else-if="!query">Выполните поиск, чтобы подготовить рассылку.</p>
      <p v-else-if="!canPrepareBatch">
        {{ batchMode === 'auto' ? 'Подключите SMTP или Telegram.' : 'Подключите SMTP, чтобы подготовить рассылку.' }}
      </p>
      <div class="mail-actions">
        <button class="button" type="submit"
          :disabled="working || searchBusy || !query || !canPrepareBatch || !hasResume">
          {{ action === 'prepare' ? 'Готовим список…' : 'Сформировать список получателей' }}
        </button>
      </div>
      <OperationProgress v-if="action === 'prepare'" class="batch-progress" :label="batchProgressLabel"
        :value="batchProgress?.completed" :total="batchProgress?.total" :detail="batchTiming" />
      <div v-if="preview" class="mail-batch-preview">
        <p role="status">Получателей · {{ preview.items.length }}</p>
        <p>Данные поиска · <time :datetime="preview.fetched_at">{{ formatDate(preview.fetched_at, true) }}</time></p>
        <p>{{ missingContacts[batchMode] }} ·
          {{ preview.skipped.no_contact ?? preview.skipped.no_telegram ?? preview.skipped.no_email ?? 0 }} · В журнале или очереди · {{ preview.skipped.already_applied }}</p>
        <p v-if="preview.skipped.duplicate_recipient">Повторных контактов · {{ preview.skipped.duplicate_recipient }}</p>
        <p v-if="preview.skipped.caption_too_long">Подпись к PDF длиннее 1024 символов · {{ preview.skipped.caption_too_long }}</p>
        <p v-if="preview.skipped.missing_resume_ru">Без резюме RU · {{ preview.skipped.missing_resume_ru }}</p>
        <p v-if="preview.skipped.missing_resume_en">Без резюме EN · {{ preview.skipped.missing_resume_en }}</p>
        <p v-if="preview.scan.checked">Найдено на страницах объявлений · {{ preview.scan.found }} из {{ preview.scan.checked }} проверенных</p>
        <p v-if="preview.scan.unavailable">Страниц недоступно · {{ preview.scan.unavailable }}</p>
        <p v-if="preview.failed_sources.length" role="status">Недоступных источников · {{ preview.failed_sources.length }}</p>
        <div v-if="preview.telegram_forms?.length" class="journal-message">
          <strong>Отклик через Telegram-бота</strong>
          <p>Эти контакты требуют ручного запуска анкеты. Личная рассылка PDF к ним не применяется.</p>
          <ul class="mail-batch-list">
            <li v-for="item in preview.telegram_forms" :key="item.url + item.telegram_url">
              <a :href="item.telegram_url" target="_blank" rel="noopener noreferrer">{{ item.title }} · Открыть бота ↗</a>
            </li>
          </ul>
        </div>
        <details v-if="preview.items.length" class="application-list batch-recipients" open>
          <summary>{{ freelance ? 'Заказы для отклика' : 'Вакансии для отклика' }}</summary>
          <ul class="mail-batch-list">
            <li v-for="item in preview.items" :key="item.url">
              <details class="mail-preview">
                <summary>{{ item.title }}{{ item.company ? ' · ' + item.company : '' }} · {{ item.recipient }} · {{ item.channel === 'telegram' ? 'Telegram' : 'SMTP' }} · {{ item.language.toUpperCase() }}</summary>
                <h3 v-if="item.channel === 'email'">{{ item.subject }}</h3>
                <p>Приложение · {{ item.resume_filename }}</p>
                <p>{{ item.body }}</p>
                <div class="mail-actions">
                  <a :href="item.url" target="_blank" rel="noopener noreferrer">Открыть объявление ↗</a>
                  <a v-if="item.channel === 'telegram'" :href="'https://t.me/' + item.recipient.slice(1)"
                    target="_blank" rel="noopener noreferrer">Открыть чат ↗</a>
                  <button v-if="item.channel === 'telegram'" class="text-button" type="button" @click="copyText(item.body)">Скопировать текст</button>
                </div>
              </details>
            </li>
          </ul>
        </details>
        <button v-if="preview.id" class="button primary" type="button" :disabled="working || searchBusy || !batchReady"
          @click="confirmBatch">Отправить всем · {{ preview.items.length }}</button>
        <p v-if="preview.id && !batchReady && batchMode === 'telegram'" role="status">Подключите Telegram для отправки.</p>
        <OperationProgress v-if="action === 'confirm'" class="batch-progress" :label="operationLabel" />
      </div>
      <p v-if="error" class="application-error" role="alert">{{ error }}</p>
    </form>
    <p v-if="error && !batchOpen" class="journal-message application-error" role="alert">{{ error }}</p>
    <p v-if="message" class="loading-line" role="status">{{ message }}</p>
    <details v-if="outbox.length" class="application-list" open>
      <summary>Очередь и история отправки · {{ outbox.length }}</summary>
      <ul class="journal-list">
        <li v-for="item in outbox" :key="item.id" class="journal-vacancy">
          <h3>{{ item.subject }}</h3>
          <p>{{ item.channel === 'telegram' ? 'Telegram' : 'Почта' }} · {{ item.recipient }} · {{ labels[item.status] }} · <time :datetime="item.send_at">{{ formatDate(item.send_at, true) }}</time></p>
          <p v-if="item.error" class="application-error">{{ item.error }}</p>
          <div v-if="item.url || item.status === 'queued'" class="mail-actions">
            <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer"
              :aria-label="'Открыть объявление «' + item.title + '»'">Открыть объявление ↗</a>
            <button v-if="item.status === 'queued'" type="button" class="text-button" :disabled="working"
              @click="cancel(item.id, item.channel)">Отменить отправку</button>
          </div>
        </li>
      </ul>
    </details>
    <p v-else-if="mailbox" class="journal-message">Очередь пуста.</p>
  </section>
</template>
