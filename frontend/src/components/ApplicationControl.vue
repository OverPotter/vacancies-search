<script setup lang="ts">
import { computed, nextTick, shallowRef } from 'vue'
import { channelLabels, type Application, type Channel } from '../applications'
import { inspectVacancy, type ApplyOptions, type SearchKind, type Vacancy } from '../search'

const props = defineProps<{
  job: Vacancy
  kind: SearchKind
  entries?: Application[]
  unavailable: boolean
  save: (job: Vacancy, channel: Channel) => Promise<void>
}>()
const emit = defineEmits<{ compose: [job: Vacancy] }>()
const editing = shallowRef(false)
const choice = shallowRef<Channel | ''>('')
const saving = shallowRef(false)
const error = shallowRef('')
const launch = shallowRef<HTMLButtonElement | null>(null)
const select = shallowRef<HTMLSelectElement | null>(null)
const showOptions = shallowRef(false)
const inspecting = shallowRef(false)
const optionsError = shallowRef('')
const options = shallowRef<ApplyOptions | null>(null)
const site = computed(() => options.value?.site_url || props.job.apply_url)
const telegram = computed(() => props.job.telegram_url || options.value?.telegram_url)
const provider = computed(() => options.value?.provider || props.job.apply_provider)
const headHunter = computed(() => props.kind === 'vacancies' && props.job.source === 'hh')
const hhCommand = computed(() => {
  if (!headHunter.value) return ''
  const vacancy = props.job.url.match(/^https:\/\/(?:www\.)?(hh\.ru|rabota\.by)\/vacancy\/[0-9]+\/?(?:[?#]|$)/)
  const quote = (value: string) => "'" + value.replaceAll("'", "'\\''") + "'"
  return vacancy && {
    login: `vacancies-search hh-login --site ${vacancy[1]}`,
    send: `vacancies-search apply ${quote(props.job.url)} --send --dashboard ${quote(window.location.origin)}`,
  }
})
const compose = () => emit('compose', {
  ...props.job, application_email: options.value?.email || props.job.application_email,
  telegram_url: telegram.value || '',
})
const choices = computed(() => (Object.keys(channelLabels) as Channel[])
  .filter(channel => channel !== 'hh' || headHunter.value)
  .filter(channel => !props.entries?.some(item => item.channel === channel)))

async function open() {
  editing.value = true
  await nextTick()
  select.value?.focus()
}

async function close() {
  editing.value = false
  choice.value = ''
  error.value = ''
  await nextTick()
  launch.value?.focus()
}

function cancel() {
  if (!saving.value) void close()
}

async function submit() {
  if (!choice.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    await props.save(props.job, choice.value)
    await close()
  } catch {
    error.value = 'Не удалось сохранить запись. Попробуйте ещё раз.'
  } finally {
    saving.value = false
  }
}

async function toggleOptions() {
  showOptions.value = !showOptions.value
  if (!showOptions.value || options.value || inspecting.value) return
  inspecting.value = true
  optionsError.value = ''
  try {
    options.value = await inspectVacancy(props.job)
  } catch {
    optionsError.value = 'Не удалось проверить страницу объявления.'
  } finally {
    inspecting.value = false
  }
}
</script>

<template>
  <div class="application-control">
    <p v-if="props.entries?.length" class="application-mark" role="status">
      Отклик записан · {{ props.entries.map(item => channelLabels[item.channel]).join(', ') }}
    </p>
    <button v-if="!editing && choices.length" ref="launch" class="button" type="button" :disabled="props.unavailable"
      @click="open">{{ props.entries?.length ? 'Записать ещё канал' : 'Записать отклик' }}</button>
    <button v-if="!editing" class="text-button compose-link" type="button" @click="compose">Подготовить отклик</button>
    <button v-if="!editing" class="text-button compose-link" type="button" :aria-expanded="showOptions"
      @click="toggleOptions">Способы отклика</button>
    <div v-if="showOptions && !editing" class="application-options">
      <a v-if="site && (site !== job.url || !job.source.startsWith('telegram:'))"
        :href="site" target="_blank" rel="noopener noreferrer">
        {{ provider ? 'Открыть форму отклика' : 'Открыть страницу отклика' }} ↗
      </a>
      <a v-if="telegram" :href="telegram" target="_blank" rel="noopener noreferrer">Открыть контакт Telegram ↗</a>
      <p v-if="provider === 'habr'">Гостевую форму, если она доступна, заполняет <code>vacancies-search apply-form</code>.</p>
      <p v-else-if="['greenhouse', 'lever'].includes(provider)">Для автозаполнения формы используйте <code>vacancies-search apply-form</code>.</p>
      <details v-if="hhCommand">
        <summary>Отклик из терминала</summary>
        <p>Первый вход: <code>{{ hhCommand.login }}</code>. После подтверждения отклик появится в журнале.</p>
        <code>{{ hhCommand.send }}</code>
      </details>
      <p v-if="options?.email">{{ options.email }}</p>
      <p v-else-if="inspecting" role="status">Проверяем страницу объявления…</p>
      <p v-else-if="options?.status === 'unavailable'">Страница источника недоступна для проверки.</p>
      <p v-else-if="options && !options.email">Открытый адрес для отклика не найден.</p>
      <p v-if="optionsError" class="application-error" role="alert">{{ optionsError }}</p>
    </div>
    <form v-if="editing" class="application-form" @submit.prevent="submit" @keydown.esc="cancel">
      <label class="application-channel">
        <span>Канал отклика</span>
        <span class="select-control">
          <select ref="select" v-model="choice" required :disabled="saving">
            <option value="" disabled>Выберите канал</option>
            <option v-for="channel in choices" :key="channel" :value="channel">{{ channelLabels[channel] }}</option>
          </select>
        </span>
      </label>
      <button class="button" type="submit" :disabled="!choice || saving">{{ saving ? 'Сохраняем…' : 'Сохранить' }}</button>
      <button class="text-button" type="button" :disabled="saving" @click="close">Отмена</button>
      <p v-if="error" class="application-error" role="alert">{{ error }}</p>
    </form>
  </div>
</template>
