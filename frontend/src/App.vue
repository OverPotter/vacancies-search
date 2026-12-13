<script setup lang="ts">
import { nextTick, shallowRef } from 'vue'
import SearchWorkspace from './SearchWorkspace.vue'
import type { SearchKind } from './search'

const kind = shallowRef<SearchKind>(
  new URLSearchParams(location.search).get('kind') === 'freelance' ? 'freelance' : 'vacancies',
)

async function switchKind(value: SearchKind) {
  if (kind.value === value) return
  const url = new URL(location.href)
  if (value === 'freelance') url.searchParams.set('kind', value)
  else url.searchParams.delete('kind')
  url.hash = ''
  history.replaceState(history.state, '', url)
  kind.value = value
  await nextTick()
  window.scrollTo(0, 0)
  document.querySelector<HTMLButtonElement>('.search-modes button[aria-pressed="true"]')?.focus()
}
</script>

<template>
  <KeepAlive>
    <SearchWorkspace :key="kind" :kind="kind" @kind="switchKind" />
  </KeepAlive>
</template>
