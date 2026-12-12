<script setup lang="ts">
import { computed } from 'vue'
import type { Application, Channel } from '../applications'
import { formatDate, modeLabels, sourceLabel, type SearchResponse, type Vacancy } from '../search'
import ApplicationControl from './ApplicationControl.vue'

const props = defineProps<{
  data: SearchResponse | null
  busy: boolean
  refreshing: boolean
  error: string
  report: string
  applications: Map<string, Application[]>
  applicationsUnavailable: boolean
  recordApplication: (job: Vacancy, channel: Channel) => Promise<void>
}>()
const emit = defineEmits<{ page: [value: number]; reset: []; compose: [job: Vacancy] }>()
const pages = computed(() => Math.max(1, Math.ceil((props.data?.total ?? 0) / (props.data?.page_size ?? 12))))

function applicationsFor(job: Vacancy) {
  return [job.key, ...(job.aliases ?? [])]
    .flatMap(key => props.applications.get(key) ?? [])
}
</script>

<template>
  <section id="results" class="results panel" aria-labelledby="results-title" :aria-busy="props.busy">
    <header class="results-header">
      <div>
        <h2 id="results-title">Вакансии <span v-if="props.data" class="results-total">{{ props.data.total.toLocaleString('ru') }}</span></h2>
        <p v-if="props.data" role="status">В этой выдаче с откликом · {{ props.data.applied_total }} из {{ props.data.total }}</p>
        <p v-else>Сначала свежие публикации</p>
      </div>
      <a v-if="props.report && props.data?.total && !props.busy" :href="'/api/report.md?' + props.report"
        class="button download" download="vacancies.md"><span aria-hidden="true">↓</span> Markdown</a>
    </header>

    <div v-if="props.busy && !props.refreshing" class="loading-line" role="status">Загружаем результаты…</div>
    <div v-if="!props.busy && !props.error && !props.data?.jobs.length" class="empty-state">
      <h3>Совпадений нет</h3>
      <p>Измените запрос или выберите более широкий период.</p>
      <button type="button" class="button" @click="emit('reset')">Сбросить фильтры</button>
    </div>
    <ul v-if="props.data?.jobs.length" class="vacancy-list">
      <li v-for="job in props.data.jobs" :key="job.key" class="vacancy">
        <div class="monogram" aria-hidden="true">{{ (job.company || job.title).slice(0, 2).toUpperCase() }}</div>
        <div class="vacancy-main">
          <h3><a :href="job.url" target="_blank" rel="noopener noreferrer">{{ job.title }} <span aria-hidden="true">↗</span></a></h3>
          <div class="vacancy-company">
            <strong v-if="job.company">{{ job.company }}</strong>
            <span>{{ sourceLabel(job.source) }}</span>
          </div>
          <p v-if="job.summary" class="description">{{ job.summary }}</p>
          <ul v-if="job.tags.length" class="tags" aria-label="Теги вакансии">
            <li v-for="tag in [...new Set(job.tags)].slice(0, 4)" :key="tag">{{ tag }}</li>
          </ul>
          <ApplicationControl :job="job" :entries="applicationsFor(job)"
            :unavailable="props.applicationsUnavailable" :save="props.recordApplication" @compose="emit('compose', $event)" />
        </div>
        <div class="vacancy-details">
          <span v-for="mode in job.work_modes.length ? job.work_modes : [job.work_mode]" :key="mode"
            class="mode" :class="'mode-' + mode">{{ modeLabels[mode] }}</span>
          <span class="vacancy-place">{{ job.geography || 'Без географии' }}</span>
          <time v-if="job.published_at" :datetime="job.published_at">{{
            formatDate(job.published_at, false, job.publication_day_only ? 'Europe/Moscow' : undefined)
          }}</time>
          <span v-else>Без даты</span>
        </div>
      </li>
    </ul>

    <footer v-if="props.data && pages > 1" class="pagination">
      <button class="button" type="button" :disabled="props.busy || props.data.page <= 1"
        @click="emit('page', props.data.page - 1)">← Назад</button>
      <span>Страница {{ props.data.page }} из {{ pages }}</span>
      <button class="button" type="button" :disabled="props.busy || props.data.page >= pages"
        @click="emit('page', props.data.page + 1)">Дальше →</button>
    </footer>
  </section>
</template>
