<script setup lang="ts">
import { shallowRef } from 'vue'
import { engagementLabels, paymentLabels, sourceLabel, type Filters, type SearchResponse } from '../search'

const props = defineProps<{ facets?: SearchResponse['facets']; busy: boolean; count: number; freelance: boolean }>()
const filters = defineModel<Filters>({ required: true })
const emit = defineEmits<{ apply: []; reset: [] }>()
const place = shallowRef('')

function apply() {
  const value = place.value.trim()
  if (value && !filters.value.locations.some(location => location.toLowerCase() === value.toLowerCase())) {
    filters.value.locations.push(value)
  }
  place.value = ''
  emit('apply')
}

function removePlace(value: string) {
  filters.value.locations = filters.value.locations.filter(location => location !== value)
  emit('apply')
}

function reset() {
  place.value = ''
  emit('reset')
}
</script>

<template>
  <form id="vacancy-filters" class="filter-panel panel" :aria-label="props.freelance ? 'Фильтры заказов' : 'Фильтры вакансий'" @submit.prevent="apply">
    <div class="filter-heading">
      <h2>Фильтры <span v-if="props.count" class="filter-count">{{ props.count }}</span></h2>
      <button class="text-button" type="button" :disabled="props.busy" @click="reset">Сбросить</button>
    </div>

    <label for="place">Страна или город</label>
    <div class="place-entry">
      <input id="place" v-model="place" list="location-options" maxlength="100" placeholder="Например, Польша" />
      <button class="button add-place" type="submit" :disabled="!place.trim() || props.busy" aria-label="Добавить локацию">+</button>
    </div>
    <datalist id="location-options">
      <option value="worldwide">Весь мир</option>
      <option value="unknown">География не указана</option>
      <option v-for="name in props.facets?.locations" :key="name" :value="name" />
    </datalist>
    <button class="text-button unknown-place" type="button" :disabled="props.busy || filters.locations.includes('unknown')"
      @click="place = 'unknown'; apply()">+ Без географии</button>
    <div v-if="filters.locations.length" class="filter-chips">
      <button v-for="value in filters.locations" :key="value" class="filter-chip" type="button"
        :disabled="props.busy" :aria-label="'Убрать локацию ' + value" @click="removePlace(value)">
        {{ value === 'unknown' ? 'Без географии' : value === 'worldwide' ? 'Весь мир' : value }} ×
      </button>
    </div>

    <fieldset>
      <legend>Формат работы</legend>
      <div class="format-options">
        <label v-for="[value, label] in [['any', 'Любой'], ['remote', 'Удалённо'], ['hybrid', 'Гибрид'], ['office', 'Офис']]"
          :key="value">
          <input v-model="filters.mode" type="radio" name="mode" :value="value" @change="emit('apply')" />
          <span>{{ label }}</span>
        </label>
      </div>
    </fieldset>

    <template v-if="props.freelance">
      <label for="engagement">Тип объявления</label>
      <span class="select-control">
        <select id="engagement" v-model="filters.engagement" @change="emit('apply')">
          <option value="any">Все типы</option>
          <option v-for="(label, value) in engagementLabels" :key="value" :value="value">{{ label }}</option>
        </select>
      </span>
      <label for="payment">Оплата</label>
      <span class="select-control">
        <select id="payment" v-model="filters.payment" @change="emit('apply')">
          <option value="any">Любая оплата</option>
          <option v-for="(label, value) in paymentLabels" :key="value" :value="value">{{ label }}</option>
        </select>
      </span>
    </template>

    <label for="english">Английский</label>
    <span class="select-control">
      <select id="english" v-model="filters.english" @change="emit('apply')">
        <option value="any">Любые требования</option>
        <option value="required">Требуется</option>
        <option value="not-required">Необязателен</option>
        <option value="unknown">Не указан</option>
      </select>
    </span>
    <label for="tag">Тег</label>
    <span class="select-control">
      <select id="tag" v-model="filters.tag" @change="emit('apply')">
        <option value="">Все теги</option>
        <option v-if="filters.tag && !props.facets?.tags.includes(filters.tag)" :value="filters.tag">{{ filters.tag }}</option>
        <option v-for="tag in props.facets?.tags" :key="tag">{{ tag }}</option>
      </select>
    </span>
    <label for="source">Источник</label>
    <span class="select-control">
      <select id="source" v-model="filters.source" @change="emit('apply')">
        <option value="">Все источники</option>
        <option v-if="filters.source && !props.facets?.sources.includes(filters.source)" :value="filters.source">{{ sourceLabel(filters.source) }}</option>
        <option v-for="name in props.facets?.sources" :key="name" :value="name">{{ sourceLabel(name) }}</option>
      </select>
    </span>
  </form>
</template>
