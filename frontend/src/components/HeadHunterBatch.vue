<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'

interface Preview {
  id: string | null
  items: Array<{ title: string; company: string; url: string }>
  skipped: number
  source_error: string
}

const props = defineProps<{ query: string; searchBusy: boolean; snapshotAt?: string }>()
const preview = shallowRef<Preview | null>(null)
const busy = shallowRef(false)
const error = shallowRef('')
const copied = shallowRef(false)
const sites = computed(() => [...new Set(preview.value?.items.map(item => new URL(item.url).hostname.replace(/^www\./, '')))])
const command = computed(() => preview.value?.id
  ? `vacancies-search hh-apply-batch ${preview.value.id} --dashboard '${window.location.origin}'` : '')

watch(() => [props.query, props.searchBusy, props.snapshotAt] as const, async ([query, searching], _, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  preview.value = null
  error.value = ''
  copied.value = false
  busy.value = Boolean(query && !searching)
  if (!busy.value) return
  try {
    const response = await fetch('/api/hh/batch/preview?' + query, {
      method: 'POST', signal: controller.signal,
    })
    const data = await response.json()
    if (controller.signal.aborted) return
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Не удалось подготовить список HH.')
    preview.value = data
  } catch (reason) {
    if (!controller.signal.aborted) error.value = reason instanceof Error ? reason.message : 'Не удалось подготовить список HH.'
  } finally {
    if (!controller.signal.aborted) busy.value = false
  }
}, { immediate: true })

async function copyCommand() {
  try {
    await navigator.clipboard.writeText(command.value)
    copied.value = true
  } catch {
    error.value = 'Не удалось скопировать. Команду можно выделить вручную.'
  }
}
</script>

<template>
  <section id="hh-batch" class="mail-form mail-batch" aria-labelledby="hh-batch-title" :aria-busy="busy || props.searchBusy">
    <h3 id="hh-batch-title">Откликнуться на все вакансии HH</h3>
    <p>В список входят вакансии HH со всех страниц текущей выдачи. Для отклика используется резюме по умолчанию в аккаунте HH.</p>
    <p v-if="busy || props.searchBusy" role="status">Готовим список вакансий HH…</p>
    <p v-else-if="!props.query">Сначала выполните поиск вакансий.</p>
    <p v-if="error" class="application-error" role="alert">{{ error }}</p>
    <template v-if="preview">
      <p role="status">Вакансий для отклика: {{ preview.items.length }}. Уже в журнале или очереди: {{ preview.skipped }}.</p>
      <p v-if="preview.source_error" role="status">Выдача HH может быть неполной. {{ preview.source_error }}</p>
      <template v-if="command">
        <details class="application-list batch-recipients">
          <summary>Список вакансий</summary>
          <ul class="mail-batch-list">
            <li v-for="item in preview.items" :key="item.url">
              <a :href="item.url" target="_blank" rel="noopener noreferrer">{{ item.title }}</a>
              <span v-if="item.company"> · {{ item.company }}</span>
            </li>
          </ul>
        </details>
        <p>При первом запуске войдите в аккаунт через <code v-for="site in sites" :key="site" class="hh-login-command">vacancies-search hh-login --site {{ site }}</code>.</p>
        <p>Запуск команды в терминале подтверждает отправку по всему списку.</p>
        <code>{{ command }}</code>
        <div class="mail-actions">
          <button type="button" class="button primary" @click="copyCommand">Скопировать команду отклика</button>
          <span v-if="copied" role="status">Скопировано</span>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
code { overflow-wrap: anywhere; }
.hh-login-command { margin-inline-start: .4em; }
</style>
