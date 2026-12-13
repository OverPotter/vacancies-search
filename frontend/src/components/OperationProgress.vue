<script setup lang="ts">
const props = defineProps<{ label: string; value?: number; total?: number; detail?: string }>()
</script>

<template>
  <div class="operation-progress">
    <div role="status">
      <span>{{ props.label }}</span>
      <span v-if="props.total" class="progress-count">{{ props.value ?? 0 }} из {{ props.total }}</span>
    </div>
    <progress :value="props.total ? (props.value ?? 0) : undefined" :max="props.total || undefined"
      :aria-label="props.label" />
    <small v-if="props.detail" class="progress-detail">{{ props.detail }}</small>
  </div>
</template>

<style scoped>
.operation-progress {
  display: grid;
  width: 100%;
  gap: 7px;
  color: var(--secondary-text);
  font-size: 13px;
}
.operation-progress > div {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 3px 12px;
}
.progress-count { font-variant-numeric: tabular-nums; }
.progress-detail { font-size: 12px; font-variant-numeric: tabular-nums; }
progress {
  display: block;
  width: 100%;
  height: 7px;
  accent-color: var(--accent);
}
@media (prefers-reduced-motion: reduce) {
  progress:indeterminate { appearance: none; border-radius: 6px; background: var(--line); }
  progress:indeterminate::-webkit-progress-bar { background: var(--line); }
}
</style>
