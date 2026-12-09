<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  isRecording: { type: Boolean, default: false },
  elapsedMs: { type: Number, default: 0 },
  devices: { type: Array, default: () => [] },
  deviceId: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
  hint: { type: String, default: '' },
})

const emit = defineEmits(['press', 'select-device'])

const collapsed = ref(false)

const elapsedLabel = computed(() => {
  const totalSeconds = Math.floor(props.elapsedMs / 1000)
  const minutes = String(Math.floor(totalSeconds / 60)).padStart(2, '0')
  const seconds = String(totalSeconds % 60).padStart(2, '0')
  return `${minutes}:${seconds}`
})

function onPointerDown() {
  if (props.disabled && !props.isRecording) return
  emit('press')
}

function onDeviceChange(event) {
  emit('select-device', event.target.value)
}
</script>

<template>
  <section class="panel record-panel" :class="{ collapsed }">
    <header class="panel-header">
      <span class="panel-tag">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M9 18V5l12-2v13" />
          <circle cx="6" cy="18" r="3" />
          <circle cx="18" cy="16" r="3" />
        </svg>
        点击录音
      </span>
      <button
        class="icon-btn"
        type="button"
        :title="collapsed ? '展开录音面板' : '收起录音面板'"
        :aria-expanded="!collapsed"
        @click="collapsed = !collapsed"
      >
        <svg v-if="!collapsed" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
          <path d="M18 6 6 18M6 6l12 12" />
        </svg>
        <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
    </header>

    <div v-if="!collapsed" class="record-body">
      <div class="record-row">
        <button
          class="record-button"
          :class="{ recording: isRecording }"
          type="button"
          :disabled="disabled && !isRecording"
          :aria-label="isRecording ? '结束录音' : '开始录音'"
          @pointerdown.prevent="onPointerDown"
          @contextmenu.prevent
        >
          <span class="record-dot" aria-hidden="true"></span>
          <span class="record-text">{{ isRecording ? elapsedLabel : '录制' }}</span>
        </button>

        <select
          class="device-select"
          :value="deviceId"
          :disabled="isRecording"
          title="选择麦克风设备"
          @change="onDeviceChange"
        >
          <option value="">默认值 · 麦克风阵列</option>
          <option v-for="device in devices" :key="device.deviceId" :value="device.deviceId">
            {{ device.label }}
          </option>
        </select>
      </div>
      <p class="record-hint">{{ hint }}</p>
    </div>
  </section>
</template>

<style scoped>
.record-panel {
  padding-bottom: 14px;
  transition: padding 0.2s ease;
}

.record-panel.collapsed {
  padding-bottom: 0;
}

.record-panel.collapsed .panel-header {
  padding-bottom: 14px;
}

.record-body {
  padding: 12px 16px 0;
}

.record-row {
  display: flex;
  gap: 10px;
}

.record-button {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-width: 96px;
  height: 40px;
  padding: 0 14px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(24, 28, 40, 0.05);
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  user-select: none;
  touch-action: none;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.record-button:hover:not(:disabled) {
  border-color: #cfc8ff;
  color: var(--primary-dark);
}

.record-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.record-button .record-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 92, 231, 0.14);
  transition: background-color 0.15s ease;
}

.record-button.recording {
  border-color: rgba(229, 72, 77, 0.45);
  background: #fff7f7;
  color: var(--danger);
}

.record-button.recording .record-dot {
  background: var(--danger);
  box-shadow: none;
  animation: record-pulse 1.1s ease-out infinite;
}

.record-text {
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.2px;
}

@keyframes record-pulse {
  0% {
    box-shadow: 0 0 0 0 rgba(229, 72, 77, 0.35);
  }
  70% {
    box-shadow: 0 0 0 7px rgba(229, 72, 77, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(229, 72, 77, 0);
  }
}

.device-select {
  flex: 1;
  min-width: 0;
  height: 40px;
  padding: 0 10px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: #fff;
  color: var(--text-secondary);
  font-size: 13px;
  cursor: pointer;
}

.device-select:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.record-hint {
  min-height: 18px;
  margin: 10px 2px 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.55;
}
</style>
