<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import { channelLabels, groupApplications, type Application, type Channel } from '../applications'
import { formatDate, sourceLabel, type SearchKind } from '../search'

const props = defineProps<{
  items: Application[]
  kind: SearchKind
  loading: boolean
  error: string
  remove: (id: number) => Promise<void>
}>()
const emit = defineEmits<{ retry: [] }>()
const removing = shallowRef<number | null>(null)
const removalError = shallowRef('')
const freelance = computed(() => props.kind === 'freelance')
const groups = computed(() => groupApplications(props.items))
const counts = computed(() => (Object.keys(channelLabels) as Channel[])
  .filter(channel => !freelance.value || channel !== 'hh')
  .map(channel => ({
    label: channelLabels[channel],
    count: props.items.filter(item => item.channel === channel).length,
  })))

async function remove(item: Application) {
  removing.value = item.id
  removalError.value = ''
  try {
    await props.remove(item.id)
  } catch {
    removalError.value = 'Не удалось удалить запись. Попробуйте ещё раз.'
  } finally {
    removing.value = null
  }
}
</script>

<template>
  <section id="applications" class="panel journal" aria-labelledby="journal-title">
    <header class="results-header">
      <div>
        <h2 id="journal-title">Журнал откликов</h2>
        <p v-if="!props.loading && !props.error" role="status">{{ freelance ? 'Заказов с откликом' : 'Вакансий с откликом' }} · {{ groups.size }}</p>
      </div>
    </header>
    <p v-if="props.loading" class="loading-line" role="status">Загружаем журнал…</p>
    <div v-else-if="props.error" class="journal-message">
      <p role="alert">{{ props.error }}</p>
      <button class="button" type="button" @click="emit('retry')">Повторить</button>
    </div>
    <template v-else>
      <dl class="journal-counts">
        <div v-for="entry in counts" :key="entry.label">
          <dt>{{ entry.label }}</dt>
          <dd>{{ entry.count }}</dd>
        </div>
      </dl>
      <p v-if="!groups.size" class="journal-message">После отклика нажмите «Записать отклик» в карточке и выберите канал.</p>
      <p v-if="removalError" class="journal-message application-error" role="alert">{{ removalError }}</p>
      <details v-if="groups.size" class="application-list" open>
        <summary>{{ freelance ? 'Заказы с откликом' : 'Вакансии с откликом' }}</summary>
        <ul class="journal-list">
          <li v-for="[key, entries] in groups" :key="key" class="journal-vacancy">
            <h3><a :href="entries[0].url" target="_blank" rel="noopener noreferrer">{{ entries[0].title }}</a></h3>
            <p>{{ [entries[0].company, sourceLabel(entries[0].source)].filter(Boolean).join(' · ') }}</p>
            <ul class="journal-entries">
              <li v-for="item in entries" :key="item.id">
                <span>{{ channelLabels[item.channel] }}{{ item.automatic ? ' · Автоотклик' : '' }}</span>
                <time :datetime="item.recorded_at">{{ formatDate(item.recorded_at, true) }}</time>
                <button type="button" class="text-button" :disabled="removing !== null"
                  :aria-label="'Удалить запись: ' + item.title + ', ' + channelLabels[item.channel]"
                  @click="remove(item)">Удалить</button>
              </li>
            </ul>
          </li>
        </ul>
      </details>
    </template>
  </section>
</template>
