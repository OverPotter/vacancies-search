<script setup lang="ts">
import { computed, onMounted, onUnmounted, shallowRef } from 'vue'

const root = document.documentElement
const system = window.matchMedia('(prefers-color-scheme: dark)')
const preference = shallowRef(root.dataset.theme)
const systemDark = shallowRef(system.matches)
const isDark = computed(() => preference.value ? preference.value === 'dark' : systemDark.value)

function updateSystem(event: MediaQueryListEvent) {
  systemDark.value = event.matches
}

function toggle() {
  const theme = isDark.value ? 'light' : 'dark'
  preference.value = theme
  root.dataset.theme = theme
  try {
    localStorage.setItem('vacancies-theme', theme)
  } catch {
    // The chosen theme remains active for the current page.
  }
}

onMounted(() => system.addEventListener('change', updateSystem))
onUnmounted(() => system.removeEventListener('change', updateSystem))
</script>

<template>
  <button class="button theme-toggle" type="button" aria-label="Тёмная тема"
    :aria-pressed="isDark" @click="toggle">
    <span aria-hidden="true">{{ isDark ? '☀' : '☾' }}</span>
    <span class="theme-label">Тёмная тема</span>
  </button>
</template>
