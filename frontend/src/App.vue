<script setup lang="ts">
import { computed, shallowRef } from 'vue'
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
import { formatDate, sourceLabel, type Vacancy } from './search'

const {
  keyword, company, filters, age, data, loading, refreshing, searchProgress, error, activeFilters, reportQuery,
  submit, refresh, reload, setAge, setPage, applyFilters, resetFilters,
} = useVacancies()
const {
  items: applications, byVacancy, loading: applicationsLoading, error: applicationsError,
  load: loadApplications, record, remove,
} = useApplications()
const draftJob = shallowRef<Vacancy | null>(null)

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
        <span>Вакансии<small>Поиск по открытым источникам</small></span>
      </a>

      <nav aria-label="Разделы дашборда">
        <a href="#main" class="nav-primary"><span aria-hidden="true">⌕</span> Поиск вакансий</a>
        <a href="#results"><span aria-hidden="true">▤</span> Результаты</a>
        <a href="#applications"><span aria-hidden="true">✓</span> Отклики</a>
        <a href="#mail"><span aria-hidden="true">✉</span> Отправка</a>
        <a href="#filters"><span aria-hidden="true">≡</span> Фильтры</a>
        <a href="#sources"><span aria-hidden="true">◈</span> Источники</a>
      </nav>

      <div class="sidebar-cache">
        <span class="cache-indicator" aria-hidden="true"></span>
        <div>
          <strong>Локальный кэш</strong>
          <span v-if="snapshot">Данные от {{ formatDate(snapshot.fetched_at, true) }}</span>
          <span v-else>Обновление раз в 24 часа</span>
        </div>
      </div>
    </aside>

    <main id="main" class="dashboard" tabindex="-1">
      <div class="topbar">
        <span class="topbar-path">Рабочая панель <span aria-hidden="true">/</span> <b>Поиск</b></span>
        <div class="topbar-actions">
          <ThemeToggle />
          <button class="button refresh" type="button" :disabled="loading" @click="refresh"><span aria-hidden="true">↻</span> Обновить источники</button>
        </div>
      </div>

      <div class="content">
        <header class="intro">
          <h1>Поиск вакансий</h1>
          <p>Открытые вакансии с сайтов компаний, площадок и Telegram.</p>
        </header>

        <form class="search-panel panel" @submit.prevent="submit">
          <div class="search-field">
            <label for="keyword">Вакансия или навык</label>
            <div class="input-with-icon">
              <span aria-hidden="true">⌕</span>
              <input id="keyword" v-model="keyword" type="search" maxlength="160" placeholder="Например, Python или frontend" />
            </div>
          </div>
          <div class="search-field">
            <label for="company">Компания</label>
            <input id="company" v-model="company" type="search" maxlength="100" placeholder="Любая компания" />
          </div>
          <button class="button primary" :disabled="loading" type="submit">
            {{ refreshing ? 'Ищем вакансии…' : 'Найти вакансии' }} <span v-if="!refreshing" aria-hidden="true">→</span>
          </button>
        </form>

        <SearchProgress v-if="refreshing" :progress="searchProgress" />

        <OverviewStats :counts="data?.counts" :active="age" @select="setAge" />

        <p v-if="error" class="notice notice-error" role="alert">{{ error }}</p>
        <p v-else-if="data?.cache_status === 'stale'" class="notice" role="status">Источники не ответили. Показаны сохранённые результаты.</p>

        <div class="results-layout">
          <div class="results-column">
            <VacancyResults :data="data" :busy="loading" :refreshing="refreshing" :error="error" :report="reportQuery"
              :applications="byVacancy" :applications-unavailable="applicationsLoading || !!applicationsError"
              :record-application="recordApplication"
              @page="setPage" @reset="resetFilters" @compose="draftJob = $event" />
            <ApplicationJournal :items="applications" :groups="byVacancy" :loading="applicationsLoading"
              :error="applicationsError" :remove="removeApplication" @retry="loadApplications" />
            <ApplicationMail v-model:job="draftJob" :query="reportQuery" :search-busy="loading"
              :snapshot-at="snapshot?.fetched_at"
              @sent="mailSent" />
          </div>
          <div class="controls">
            <SearchFilters v-model="filters" :facets="data?.facets" :busy="loading" :count="activeFilters"
              @apply="applyFilters" @reset="resetFilters" />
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
        </div>
      </div>
    </main>
  </div>
</template>
