<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, shallowRef } from 'vue'
import type { Channel } from './applications'
import ApplicationJournal from './components/ApplicationJournal.vue'
import ApplicationMail from './components/ApplicationMail.vue'
import OverviewStats from './components/OverviewStats.vue'
import SearchFilters from './components/SearchFilters.vue'
import SearchProgress from './components/SearchProgress.vue'
import ThemeToggle from './components/ThemeToggle.vue'
import VacancyResults from './components/VacancyResults.vue'
import { useVacancies } from './composables/useVacancies'
import { useApplications } from './composables/useApplications'
import { formatDate, sourceLabel, type SearchKind, type Vacancy } from './search'

const props = defineProps<{ kind: SearchKind }>()
const emit = defineEmits<{ kind: [value: SearchKind] }>()
const freelance = props.kind === 'freelance'

const {
  keyword, company, filters, age, data, loading, refreshing, searchProgress, error, activeFilters, reportQuery,
  submit, refresh, reload, setAge, setPage, applyFilters, resetFilters,
} = useVacancies(props.kind)
const {
  journal: applications, byVacancy, loading: applicationsLoading, error: applicationsError,
  load: loadApplications, record, remove,
} = useApplications(props.kind)
const draftJob = shallowRef<Vacancy | null>(null)
const filtersOpen = shallowRef(window.location.hash === '#filters')
const navigation = [
  { id: 'main', label: freelance ? 'Поиск заказов' : 'Поиск вакансий', icon: '⌕' },
  { id: 'results', label: 'Результаты', icon: '▤' },
  { id: 'applications', label: 'Отклики', icon: '✓' },
  { id: 'mail', label: 'Отправка', icon: '✉' },
  { id: 'filters', label: 'Фильтры', icon: '≡' },
  { id: 'sources', label: 'Источники', icon: '◈' },
]
const currentSection = shallowRef(window.location.hash.slice(1) || 'main')

function updateSection() {
  currentSection.value = window.location.hash.slice(1) || 'main'
  if (currentSection.value === 'filters') filtersOpen.value = true
}

onActivated(updateSection)
onActivated(() => { if (data.value) void reload(true) })
onMounted(() => window.addEventListener('hashchange', updateSection))
onUnmounted(() => window.removeEventListener('hashchange', updateSection))

function mailSent() {
  void loadApplications(true)
  void reload(true)
}

async function recordApplication(job: Vacancy, channel: Channel) {
  await record(job, channel)
  void reload()
}

async function removeApplication(id: number) {
  await remove(id)
  void reload()
}

const failures = computed(() => Object.entries(data.value?.source_errors ?? {}))
const snapshot = computed(() => data.value && data.value.cache_status !== 'unavailable' ? data.value : null)
</script>

<template>
  <a class="skip-link" href="#main">К поиску</a>
  <div class="workspace">
    <aside class="sidebar">
      <a class="brand" href="#main">
        <span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>
        <span>Вакансии</span>
      </a>

      <nav aria-label="Разделы дашборда">
        <a v-for="item in navigation" :key="item.id" :href="'#' + item.id"
          :aria-current="currentSection === item.id ? 'location' : undefined"
          @click="item.id === 'filters' && (filtersOpen = true)">
          <span aria-hidden="true">{{ item.icon }}</span>{{ item.label }}
        </a>
      </nav>

      <div class="sidebar-cache">
        <span class="cache-indicator" :class="{ 'is-ready': snapshot }" aria-hidden="true"></span>
        <div>
          <strong>Локальный кэш</strong>
          <span v-if="snapshot">Данные от {{ formatDate(snapshot.fetched_at, true) }}</span>
          <span v-else>Обновление раз в 24 часа</span>
        </div>
      </div>
    </aside>

    <main id="main" class="dashboard" tabindex="-1">
      <header class="topbar">
        <h1>{{ freelance ? 'Фриланс и подработки' : 'Поиск вакансий' }}</h1>
        <div class="search-modes" role="group" aria-label="Вид поиска">
          <button type="button" class="button" :aria-pressed="!freelance" @click="emit('kind', 'vacancies')">Вакансии</button>
          <button type="button" class="button" :aria-pressed="freelance" @click="emit('kind', 'freelance')">Фриланс</button>
        </div>
        <div class="topbar-actions">
          <ThemeToggle />
          <button class="button refresh" type="button" :disabled="loading" @click="refresh"><span aria-hidden="true">↻</span> Обновить источники</button>
        </div>
      </header>

      <div class="content">
        <form class="search-panel panel" @submit.prevent="submit">
          <div class="search-field">
            <label for="keyword">{{ freelance ? 'Заказ или навык' : 'Вакансия или навык' }}</label>
            <div class="input-with-icon">
              <span aria-hidden="true">⌕</span>
              <input id="keyword" v-model="keyword" type="search" maxlength="160" placeholder="Например, Python или frontend" />
            </div>
          </div>
          <div class="search-field">
            <label for="company">{{ freelance ? 'Заказчик' : 'Компания' }}</label>
            <input id="company" v-model="company" type="search" maxlength="100" :placeholder="freelance ? 'Любой заказчик' : 'Любая компания'" />
          </div>
          <button class="button primary" :disabled="loading" type="submit">
            {{ freelance ? (refreshing ? 'Ищем заказы…' : 'Найти заказы') : (refreshing ? 'Ищем вакансии…' : 'Найти вакансии') }}
          </button>
        </form>

        <SearchProgress v-if="refreshing" :progress="searchProgress" :freelance="freelance" />

        <OverviewStats :counts="data?.counts" :active="age" @select="setAge" />

        <p v-if="error" class="notice notice-error" role="alert">{{ error }}</p>
        <p v-else-if="data?.cache_status === 'stale'" class="notice" role="status">Источники не ответили. Показаны сохранённые результаты.</p>

        <div class="results-layout">
          <div class="controls">
            <section id="filters" class="filter-disclosure">
              <button class="button filter-toggle" type="button" aria-controls="vacancy-filters"
                :aria-expanded="filtersOpen" @click="filtersOpen = !filtersOpen">
                Фильтры <span v-if="activeFilters" class="filter-count">{{ activeFilters }}</span>
                <span class="filter-chevron" aria-hidden="true">⌄</span>
              </button>
              <SearchFilters v-model="filters" :freelance="freelance" :facets="data?.facets" :busy="loading" :count="activeFilters"
                :class="{ 'is-expanded': filtersOpen }" @apply="applyFilters" @reset="resetFilters" />
            </section>
            <details id="sources" class="panel source-panel" :open="failures.length > 0">
              <summary>Источники <span v-if="data">{{ data.sources_succeeded.length }} ответили</span></summary>
              <p v-if="snapshot">Обновлено {{ formatDate(snapshot.fetched_at, true) }}.</p>
              <p v-if="failures.length">Не удалось загрузить {{ failures.length }}.</p>
              <ul v-if="failures.length" class="source-failures">
                <li v-for="[name, detail] in failures" :key="name">{{ sourceLabel(name) }} · {{ detail }}</li>
              </ul>
              <ul v-if="data?.sources_succeeded.length" class="source-list">
                <li v-for="name in data.sources_succeeded" :key="name">{{ sourceLabel(name) }}</li>
              </ul>
            </details>
          </div>
          <div class="results-column">
            <VacancyResults :kind="props.kind" :data="data" :busy="loading" :refreshing="refreshing" :error="error" :report="reportQuery"
              :applications="byVacancy" :applications-unavailable="applicationsLoading || !!applicationsError"
              :record-application="recordApplication"
              @page="setPage" @reset="resetFilters" @compose="draftJob = $event" />
            <ApplicationJournal :items="applications" :kind="props.kind" :loading="applicationsLoading"
              :error="applicationsError" :remove="removeApplication" @retry="loadApplications" />
            <ApplicationMail v-model:job="draftJob" :kind="props.kind" :query="reportQuery" :search-busy="loading"
              :snapshot-at="snapshot?.fetched_at"
              @sent="mailSent" />
          </div>
        </div>
      </div>
    </main>
  </div>
</template>
