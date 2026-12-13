<script setup lang="ts">
import { shallowRef } from 'vue'

type Theme = 'auto' | 'light' | 'dark'
const root = document.documentElement
const saved = root.dataset.theme
const preference = shallowRef<Theme>(saved === 'dark' || saved === 'light' ? saved : 'auto')

function selectTheme(event: Event) {
  const theme = (event.target as HTMLSelectElement).value as Theme
  preference.value = theme
  if (theme === 'auto') delete root.dataset.theme
  else root.dataset.theme = theme
  try {
    localStorage.setItem('vacancies-theme', theme)
  } catch {
    // The chosen theme remains active for the current page.
  }
}
</script>

<template>
  <span class="select-control theme-control">
    <select :value="preference" aria-label="Тема оформления" @change="selectTheme">
      <option value="auto">Тема системы</option>
      <option value="light">Светлая тема</option>
      <option value="dark">Тёмная тема</option>
    </select>
  </span>
</template>
