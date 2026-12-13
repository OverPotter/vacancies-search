<script setup lang="ts">
import { computed, onMounted, onUnmounted, shallowRef } from 'vue'
import type { SearchProgress } from '../search'

const props = defineProps<{ progress: SearchProgress | null; freelance?: boolean }>()
const started = performance.now()
const seconds = shallowRef(0)
let timer: number | undefined

const elapsed = computed(() => {
  const minutes = Math.floor(seconds.value / 60)
  return minutes ? `${minutes} мин ${seconds.value % 60} сек` : `${seconds.value} сек`
})
const title = computed(() => props.progress && props.progress.completed === props.progress.total
  ? 'Собираем результаты…' : props.freelance ? 'Ищем заказы…' : 'Ищем вакансии…')

onMounted(() => {
  timer = window.setInterval(() => { seconds.value = Math.floor((performance.now() - started) / 1000) }, 1000)
})
onUnmounted(() => window.clearInterval(timer))
</script>

<template>
  <div class="panel search-progress">
    <div class="search-progress-heading">
      <strong role="status">{{ title }}</strong>
      <span>Прошло {{ elapsed }}</span>
    </div>
    <progress v-if="props.progress?.total" :value="props.progress.completed" :max="props.progress.total"
      aria-label="Обработанные источники поиска" />
    <progress v-else aria-label="Подготовка поиска" />
    <p v-if="props.progress?.total">Источники · {{ props.progress.completed }} из {{ props.progress.total }}</p>
    <p v-else>Запрашиваем источники</p>
  </div>
</template>

<style scoped>
.search-progress {
  display: grid;
  gap: 10px;
  margin-bottom: 16px;
  padding: 14px 18px;
  border-inline-start: 3px solid var(--accent);
  background: var(--accent-hover);
}

.search-progress-heading {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 4px 12px;
}

.search-progress strong {
  font-size: 14px;
  font-weight: 520;
}

.search-progress span,
.search-progress p {
  color: var(--secondary-text);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

progress {
  display: block;
  width: 100%;
  height: 8px;
  accent-color: var(--accent);
}

@media (prefers-reduced-motion: reduce) {
  progress:indeterminate {
    appearance: none;
    border-radius: 6px;
    background: var(--line);
  }

  progress:indeterminate::-webkit-progress-bar {
    background: var(--line);
  }
}
</style>
