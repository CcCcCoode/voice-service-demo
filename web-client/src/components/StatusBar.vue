<script setup>
import { computed } from 'vue'

const props = defineProps({
  status: { type: Object, default: () => ({ kind: 'idle', text: '准备就绪', detail: '' }) },
  modeLabel: { type: String, default: '真实模式' },
  providers: { type: String, default: '' },
  timings: { type: Object, default: null },
  health: { type: Object, default: null },
})

const isMock = computed(() => (props.modeLabel || '').includes('Mock'))
const timingText = computed(() => {
  if (!props.timings?.total_ms) return ''
  return `总耗时 ${(props.timings.total_ms / 1000).toFixed(2)}s`
})
const serviceText = computed(() => {
  if (!props.health) return '后端未连接'
  return props.health.status === 'ok' ? '服务正常' : '服务异常'
})
</script>

<template>
  <div class="status-area">
    <span class="panel-tag">系统状态</span>
    <div class="status-box">
      <span class="status-dot" :class="status.kind" aria-hidden="true"></span>
      <span class="status-text">{{ status.text }}</span>
      <span v-if="status.detail" class="status-detail" :title="status.detail">{{ status.detail }}</span>
      <span class="status-spacer"></span>
      <span v-if="timingText" class="status-chip">{{ timingText }}</span>
      <span class="status-chip" :class="{ mock: isMock }" :title="providers || modeLabel">{{ modeLabel }}</span>
      <span class="status-chip" :class="{ 'error-chip': status.kind === 'error' }">{{ serviceText }}</span>
    </div>
  </div>
</template>

<style scoped>
.status-detail {
  max-width: 46%;
}
</style>
