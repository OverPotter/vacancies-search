<script setup lang="ts">
import { computed } from 'vue'
import type { Age, SearchResponse } from '../search'

const props = defineProps<{ counts?: SearchResponse['counts']; active: Age }>()
const emit = defineEmits<{ select: [age: Age] }>()
const stats = computed(() => {
  const counts = props.counts
  const recent = counts?.last_24_hours ?? 0
  const threeDays = recent + (counts?.last_3_days ?? 0)
  const sevenDays = threeDays + (counts?.last_7_days ?? 0)
  const total = sevenDays + (counts?.older ?? 0) + (counts?.unknown ?? 0)
  return [
    { key: 'all', label: 'Всего найдено', icon: '▤', value: total },
    { key: '24h', label: 'За 24 часа', icon: '◷', value: recent },
    { key: '3d', label: 'За 3 дня', icon: '▦', value: threeDays },
    { key: '7d', label: 'За 7 дней', icon: '▦', value: sevenDays },
  ] as const
})
</script>

<template>
  <section id="overview" class="stats-grid" aria-label="Фильтр по дате публикации">
    <button v-for="stat in stats" :key="stat.key" class="stat-card"
      :aria-pressed="props.active === stat.key" type="button" @click="emit('select', stat.key)">
      <span class="stat-label">{{ stat.label }}</span>
      <span class="stat-icon" aria-hidden="true">{{ stat.icon }}</span>
      <strong>{{ props.counts ? stat.value.toLocaleString('ru') : '—' }}</strong>
      <span v-if="stat.key !== 'all' && props.counts && stats[0].value" class="stat-track" aria-hidden="true">
        <span :style="{ width: (100 * stat.value / stats[0].value) + '%' }"></span>
      </span>
    </button>
  </section>
</template>
