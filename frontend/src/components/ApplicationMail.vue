<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, shallowRef, watch } from 'vue'
import { formatDate, inspectVacancy, type Age, type Vacancy } from '../search'
import HeadHunterBatch from './HeadHunterBatch.vue'
import TelegramConnection from './TelegramConnection.vue'

type Status = 'queued' | 'sending' | 'sent' | 'failed' | 'uncertain' | 'cancelled'
type DeliveryChannel = 'mail' | 'telegram'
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
interface Resume { filename: string; size: number }
interface Mailbox { sender: string | null; config_error: string; ready: boolean; items: Message[]; resume: Resume | null }
interface MailTemplate { subject: string; body: string }
interface BatchPreview {
  id: string | null
  fetched_at: string
  resume: Resume
  items: Array<MailTemplate & { title: string; company: string; url: string; recipient: string; channel: 'email' | 'telegram' }>
  skipped: { no_email?: number; no_telegram?: number; already_applied: number; duplicate_recipient: number; caption_too_long?: number }
  scan: { checked: number; pending: number; unavailable: number; found: number }
  failed_sources: string[]
}
const labels: Record<Status, string> = {
  queued: 'В очереди', sending: 'Отправляется', sent: 'Отправлено',
  failed: 'Ошибка', uncertain: 'Отправка не подтверждена', cancelled: 'Отменено',
}

const props = defineProps<{ query: string; searchBusy: boolean; snapshotAt?: string }>()
const job = defineModel<Vacancy | null>('job', { required: true })
const emit = defineEmits<{ sent: [] }>()
const panel = shallowRef<HTMLElement | null>(null)
const recipientField = shallowRef<HTMLInputElement | null>(null)
const subjectField = shallowRef<HTMLInputElement | null>(null)
const resumeField = shallowRef<HTMLInputElement | null>(null)
const mailbox = shallowRef<Mailbox | null>(null)
const telegramBox = shallowRef<Mailbox | null>(null)
const channel = shallowRef<DeliveryChannel>('mail')
const inTelegram = computed(() => channel.value === 'telegram')
const connected = computed(() => inTelegram.value ? telegramBox.value?.ready : mailbox.value?.ready)
const resume = computed(() => mailbox.value?.resume ?? telegramBox.value?.resume)
const outbox = computed(() => [
  ...(mailbox.value?.items ?? []).map(item => ({ ...item, channel: 'mail' as const })),
  ...(telegramBox.value?.items ?? []).map(item => ({ ...item, channel: 'telegram' as const })),
].sort((a, b) => b.updated_at.localeCompare(a.updated_at)))
const mailboxError = shallowRef('')
const subject = shallowRef('')
const body = shallowRef('')
const recipient = shallowRef('')
const checkingContact = shallowRef(false)
const foundContact = shallowRef<{ email: string; telegram_url: string } | null>(null)
const contactHint = shallowRef('')
const when = shallowRef('')
const working = shallowRef(false)
const message = shallowRef('')
const error = shallowRef('')
const templates = shallowRef<Partial<Record<DeliveryChannel, MailTemplate>>>({})
const template = computed(() => templates.value[channel.value])
const editingTemplate = shallowRef(false)
const batchOpen = shallowRef(false)
const hhBatchOpen = shallowRef(false)
const batchMode = shallowRef<DeliveryChannel>('mail')
const batchEndpoint = computed(() => '/api/' + batchMode.value + '/batch')
const period = shallowRef<Exclude<Age, 'all'>>('24h')
const preview = shallowRef<BatchPreview | null>(null)
const batchQuery = computed(() => {
  if (!props.query) return ''
  const query = new URLSearchParams(props.query)
  query.set('age', period.value)
  return query.toString()
})
let poll: number | undefined

function telegramHandle(value: string) {
  const username = value.trim().match(/^(?:@|https:\/\/t\.me\/)?([a-z][a-z0-9_]{4,31})\/?$/i)
  return username ? username[1] : ''
}

const telegramLink = computed(() => {
  const handle = telegramHandle(recipient.value)
  return handle ? 'https://t.me/' + handle : ''
})

function selectChannel(value: DeliveryChannel) {
  const changed = channel.value !== value
  channel.value = value
  const vacancy = job.value
  const telegram = telegramHandle(foundContact.value?.telegram_url || vacancy?.telegram_url || '')
  recipient.value = value === 'telegram'
    ? (telegram ? '@' + telegram : '')
    : foundContact.value?.email || vacancy?.application_email || ''
  if (changed) fillEditor()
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
  return text.replace(/\{vacancy\}|\{company\}/g, token =>
    token === '{vacancy}' ? vacancy.title : vacancy.company.trim() || 'по подбору персонала')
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
  const response = await fetch('/api/' + path, { cache: 'no-store' })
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
  if (!template.value) return
  subject.value = current
    ? render(template.value.subject, current).trim().replace(/\s+/g, ' ')
    : template.value.subject
  body.value = current ? render(template.value.body, current) : template.value.body
}

async function loadTemplate(target: DeliveryChannel = channel.value) {
  try {
    const response = await requireSuccess(await fetch('/api/' + target + '/template'), 'Не удалось загрузить шаблон.')
    const data: MailTemplate = await response.json()
    templates.value = { ...templates.value, [target]: data }
    if (channel.value === target) fillEditor()
  } catch {
    error.value = 'Не удалось загрузить сохранённый шаблон.'
  }
}

async function startEditor() {
  const vacancy = job.value
  foundContact.value = null
  if (vacancy) selectChannel(vacancy.telegram_url && !vacancy.application_email ? 'telegram' : 'mail')
  checkingContact.value = !!vacancy && !vacancy.source.startsWith('telegram:')
  contactHint.value = ''
  when.value = ''
  fillEditor()
  error.value = ''
  message.value = ''
  editingTemplate.value = !job.value
  batchOpen.value = false
  hhBatchOpen.value = false
  preview.value = null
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
onMounted(async () => {
  poll = window.setInterval(() => {
    if (outbox.value.some(item => item.status === 'queued' || item.status === 'sending') ||
        (inTelegram.value && (batchOpen.value || job.value))) {
      void refreshMailbox()
    }
  }, 4000)
  await Promise.all([refreshMailbox(), loadTemplate('mail'), loadTemplate('telegram')])
})
onUnmounted(() => { if (poll !== undefined) window.clearInterval(poll) })

async function saveTemplate() {
  working.value = true
  error.value = ''
  message.value = ''
  try {
    const target = channel.value
    const data = { subject: subject.value, body: body.value }
    await requireSuccess(await fetch('/api/' + target + '/template', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    }), 'Не удалось сохранить шаблон.')
    templates.value = { ...templates.value, [target]: data }
    message.value = 'Шаблон сохранён.'
  } catch (reason) {
    feedback(reason, 'Не удалось сохранить шаблон.')
  } finally {
    working.value = false
  }
}

async function enqueue() {
  const vacancy = job.value
  if (!vacancy || !connected.value || !resume.value || working.value) return
  working.value = true
  error.value = ''
  message.value = ''
  try {
    const { url, title, source, company } = vacancy
    await requireSuccess(await fetch('/api/' + channel.value, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url, title, source, company, recipient: recipient.value,
        subject: subject.value, body: body.value,
        send_at: when.value ? new Date(when.value).toISOString() : null,
      }),
    }), 'Проверьте поля письма.')
    await refreshMailbox()
    if (job.value === vacancy) job.value = null
    message.value = 'Отклик поставлен в очередь.'
  } catch (reason) {
    feedback(reason, 'Не удалось поставить письмо в очередь.')
  } finally {
    working.value = false
  }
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
  working.value = true
  try {
    await requireSuccess(await fetch('/api/mail/resume?' + new URLSearchParams({ filename: file.name }), {
      method: 'PUT', headers: { 'Content-Type': 'application/pdf' }, body: file,
    }), 'Не удалось загрузить резюме.')
    preview.value = null
    await refreshMailbox()
    message.value = 'Резюме загружено и будет прикреплено к новым письмам.'
  } catch (reason) {
    feedback(reason, 'Не удалось загрузить резюме.')
  } finally {
    working.value = false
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

function toggleBatch(value: DeliveryChannel) {
  hhBatchOpen.value = false
  batchOpen.value = !batchOpen.value || batchMode.value !== value
  batchMode.value = value
  channel.value = value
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
  if (!query || (batchMode.value !== 'telegram' && !connected.value) || !resume.value || props.searchBusy || working.value) return
  error.value = ''
  message.value = ''
  working.value = true
  try {
    do {
      const response = await requireSuccess(await fetch(target + '/preview?' + query, {
        method: 'POST',
      }), 'Не удалось подготовить список получателей.')
      const payload: BatchPreview = await response.json()
      if (!batchOpen.value || query !== batchQuery.value || batchEndpoint.value !== target || props.snapshotAt !== snapshotAt) return
      preview.value = payload
    } while (preview.value.scan.pending > 0)
  } catch (reason) {
    feedback(reason, 'Не удалось подготовить список получателей.')
  } finally {
    working.value = false
  }
}

async function confirmBatch() {
  const id = preview.value?.id
  if (!id || !connected.value || props.searchBusy || working.value) return
  working.value = true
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
    working.value = false
  }
}

async function cancel(id: string, target: DeliveryChannel) {
  working.value = true
  error.value = ''
  try {
    const response = await fetch('/api/' + target + '/' + id, { method: 'DELETE' })
    if (!response.ok) throw new Error()
  } catch {
    error.value = 'Не удалось отменить письмо. Проверьте его текущий статус.'
  } finally {
    await refreshMailbox()
    working.value = false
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
        <button class="button" type="button" :aria-expanded="hhBatchOpen" :disabled="working"
          :aria-controls="hhBatchOpen ? 'hh-batch' : undefined"
          @click="toggleHhBatch">Откликнуться на все вакансии HH</button>
        <button class="button" type="button" :aria-expanded="batchOpen && batchMode === 'mail'" :disabled="working"
          @click="toggleBatch('mail')">Откликнуться всем по SMTP</button>
        <button class="button" type="button" :aria-expanded="batchOpen && batchMode === 'telegram'" :disabled="working"
          @click="toggleBatch('telegram')">Откликнуться всем в Telegram</button>
      </div>
    </header>
    <HeadHunterBatch :open="hhBatchOpen" :query="props.query" :search-busy="props.searchBusy" :snapshot-at="props.snapshotAt"
      @sent="emit('sent')" />
    <TelegramConnection :delivery-ready="telegramBox?.ready" @connected="refreshMailbox" />
    <div v-if="mailboxError" class="journal-message">
      <p role="alert">{{ mailboxError }}</p>
      <button class="button" type="button" @click="refreshMailbox">Повторить</button>
    </div>
    <div class="mail-resume mail-actions">
      <input ref="resumeField" type="file" accept=".pdf,application/pdf" hidden @change="uploadResume" />
      <button class="button" type="button" :disabled="working" @click="resumeField?.click()">
        {{ resume ? 'Заменить резюме' : 'Загрузить резюме' }}
      </button>
      <span>{{ resume?.filename || 'PDF до 5 МБ' }}</span>
    </div>
    <form v-if="job || editingTemplate" class="mail-form" @submit.prevent="job ? enqueue() : saveTemplate()">
      <h3>{{ job ? job.title : 'Шаблон сопроводительного письма' }}</h3>
      <p v-if="editingTemplate">Подстановки в шаблоне <code v-text="'{vacancy}'" /> — вакансия, <code v-text="'{company}'" /> — компания.</p>
      <label>Канал отправки
        <span class="select-control">
          <select :value="channel" :disabled="working"
            @change="selectChannel(($event.target as HTMLSelectElement).value as DeliveryChannel)">
            <option value="mail">Почта</option>
            <option value="telegram">Telegram</option>
          </select>
        </span>
      </label>
      <label v-if="job">
        Получатель
        <small v-if="checkingContact" role="status">Проверяем страницу вакансии…</small>
        <small v-else-if="!recipient">{{ contactHint || 'Открытый контакт для отклика не найден. Его можно указать вручную.' }}</small>
        <input ref="recipientField" v-model="recipient" :type="inTelegram ? 'text' : 'email'"
          :placeholder="inTelegram ? '@recruiter' : 'hr@example.org'" required maxlength="254" />
      </label>
      <label v-if="!job || !inTelegram">Тема<input ref="subjectField" v-model="subject" :disabled="!template || working" required maxlength="500" /></label>
      <label>{{ job && inTelegram ? 'Сообщение Telegram' : 'Сопроводительное письмо' }}
        <small v-if="job && inTelegram">{{ body.length }} из 1024 символов для подписи к PDF</small>
        <textarea v-model="body" :disabled="!template || working" required rows="11" maxlength="20000" />
      </label>
      <label v-if="job">
        Время отправки <small>Оставьте пустым для отправки сейчас. Время местное.</small>
        <input v-model="when" type="datetime-local" />
      </label>
      <p v-if="job">{{ resume ? 'Приложение · ' + resume.filename : 'Загрузите PDF для отправки отклика.' }}</p>
      <div class="mail-actions">
        <button v-if="job" class="button primary" type="submit"
          :disabled="working || !template || !connected || !resume || (inTelegram && (!telegramLink || body.length > 1024))">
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
      <h3>{{ batchMode === 'telegram' ? 'Отклики в Telegram' : 'Рассылка по SMTP' }}</h3>
      <p>Действуют фильтры последнего поиска. В список попадут вакансии со всех страниц за выбранный период.</p>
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
      <p v-if="!resume">Загрузите PDF, чтобы подготовить рассылку.</p>
      <p v-else-if="!query && !searchBusy">Выполните поиск вакансий, чтобы подготовить рассылку.</p>
      <div class="mail-actions">
        <button class="button" type="submit"
          :disabled="working || searchBusy || !query || (batchMode !== 'telegram' && !connected) || !resume">
          {{ working ? 'Проверяем страницы…' : preview?.scan.pending ? 'Проверить ещё страницы' : 'Сформировать список получателей' }}
        </button>
      </div>
      <div v-if="preview" class="mail-batch-preview">
        <p role="status">Получателей · {{ preview.items.length }} · Резюме · {{ preview.resume.filename }}</p>
        <p>Данные поиска · <time :datetime="preview.fetched_at">{{ formatDate(preview.fetched_at, true) }}</time></p>
        <p>{{ batchMode === 'telegram' ? 'Без контакта Telegram' : 'Без адреса' }} ·
          {{ preview.skipped.no_telegram ?? preview.skipped.no_email }} · В журнале или очереди · {{ preview.skipped.already_applied }}</p>
        <p v-if="preview.skipped.duplicate_recipient">Повторных контактов · {{ preview.skipped.duplicate_recipient }}</p>
        <p v-if="preview.skipped.caption_too_long">Подпись к PDF длиннее 1024 символов · {{ preview.skipped.caption_too_long }}</p>
        <p v-if="preview.scan.checked">Дополнительно найдено на сайтах вакансий · {{ preview.scan.found }} из {{ preview.scan.checked }} проверенных</p>
        <p v-if="preview.scan.pending" role="status">Осталось проверить страниц · {{ preview.scan.pending }}</p>
        <p v-if="preview.scan.unavailable">Страниц недоступно · {{ preview.scan.unavailable }}</p>
        <p v-if="preview.failed_sources.length" role="status">Недоступных источников · {{ preview.failed_sources.length }}</p>
        <details v-if="preview.items.length" class="application-list batch-recipients" open>
          <summary>Вакансии для отклика</summary>
          <ul class="mail-batch-list">
            <li v-for="item in preview.items" :key="item.url">
              <details class="mail-preview">
                <summary>{{ item.title }}{{ item.company ? ' · ' + item.company : '' }} · {{ item.recipient }} · {{ item.channel === 'telegram' ? 'Telegram' : 'SMTP' }}</summary>
                <h3 v-if="item.channel === 'email'">{{ item.subject }}</h3>
                <p>{{ item.body }}</p>
                <div class="mail-actions">
                  <a :href="item.url" target="_blank" rel="noopener noreferrer">Открыть вакансию ↗</a>
                  <a v-if="item.channel === 'telegram'" :href="'https://t.me/' + item.recipient.slice(1)"
                    target="_blank" rel="noopener noreferrer">Открыть чат ↗</a>
                  <button v-if="item.channel === 'telegram'" class="text-button" type="button" @click="copyText(item.body)">Скопировать текст</button>
                </div>
              </details>
            </li>
          </ul>
        </details>
        <button v-if="preview.id" class="button primary" type="button" :disabled="working || searchBusy || !connected"
          @click="confirmBatch">Отправить всем · {{ preview.items.length }}</button>
      </div>
    </form>
    <p v-if="error" class="journal-message application-error" role="alert">{{ error }}</p>
    <p v-if="message" class="loading-line" role="status">{{ message }}</p>
    <details v-if="outbox.length" class="application-list">
      <summary>Очередь и история отправки · {{ outbox.length }}</summary>
      <ul class="journal-list">
        <li v-for="item in outbox" :key="item.id" class="journal-vacancy">
          <h3>{{ item.subject }}</h3>
          <p>{{ item.channel === 'telegram' ? 'Telegram' : 'Почта' }} · {{ item.recipient }} · {{ labels[item.status] }} · <time :datetime="item.send_at">{{ formatDate(item.send_at, true) }}</time></p>
          <p v-if="item.error" class="application-error">{{ item.error }}</p>
          <div v-if="item.url || item.status === 'queued'" class="mail-actions">
            <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer"
              :aria-label="'Открыть вакансию «' + item.title + '»'">Открыть вакансию ↗</a>
            <button v-if="item.status === 'queued'" type="button" class="text-button" :disabled="working"
              @click="cancel(item.id, item.channel)">Отменить отправку</button>
          </div>
        </li>
      </ul>
    </details>
    <p v-else-if="mailbox" class="journal-message">Очередь пуста.</p>
  </section>
</template>
