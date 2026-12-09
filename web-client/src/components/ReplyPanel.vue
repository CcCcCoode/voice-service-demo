<script setup>
import { computed, nextTick, ref, watch } from 'vue'

const props = defineProps({
  audioUrl: { type: String, default: '' },
  autoplay: { type: Boolean, default: false },
})

const emit = defineEmits(['playing', 'blocked', 'ended', 'error'])

const audioEl = ref(null)
const playing = ref(false)
const currentTime = ref(0)
const duration = ref(0)

const progress = computed(() => {
  if (!duration.value || !Number.isFinite(duration.value)) return 0
  return Math.min(100, Math.max(0, (currentTime.value / duration.value) * 100))
})

watch(
  () => props.audioUrl,
  async (url) => {
    playing.value = false
    currentTime.value = 0
    duration.value = 0
    await nextTick()
    const element = audioEl.value
    if (!url || !element) return
    element.load()
    if (!props.autoplay) return
    try {
      await element.play()
      playing.value = true
      emit('playing')
    } catch {
      // 浏览器自动播放策略可能拦截，交给用户点击播放
      emit('blocked')
    }
  },
)

function toggle() {
  const element = audioEl.value
  if (!element) return
  if (playing.value) {
    element.pause()
    return
  }
  element
    .play()
    .then(() => {
      playing.value = true
      emit('playing')
    })
    .catch(() => emit('error'))
}

function onPlay() {
  playing.value = true
}

function onPause() {
  playing.value = false
}

function onEnded() {
  playing.value = false
  currentTime.value = duration.value
  emit('ended')
}

function onTimeUpdate() {
  const element = audioEl.value
  if (element) currentTime.value = element.currentTime
}

function onLoadedMetadata() {
  const element = audioEl.value
  if (element && Number.isFinite(element.duration)) duration.value = element.duration
}

function onError() {
  playing.value = false
  emit('error')
}

function seek(event) {
  const element = audioEl.value
  if (!element || !Number.isFinite(element.duration)) return
  const rect = event.currentTarget.getBoundingClientRect()
  const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
  element.currentTime = ratio * element.duration
}

function formatClock(seconds) {
  const total = Math.max(0, Math.round(seconds || 0))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}
</script>

<template>
  <section class="panel reply-panel">
    <header class="panel-header">
      <span class="panel-tag">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M9 18V5l12-2v13" />
          <circle cx="6" cy="18" r="3" />
          <circle cx="18" cy="16" r="3" />
        </svg>
        语音回复
      </span>
      <span v-if="audioUrl" class="reply-state">语音已生成</span>
    </header>

    <div class="reply-body">
      <div v-if="!audioUrl" class="reply-empty">
        <div class="empty-note" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M9 18V5l12-2v13" />
            <circle cx="6" cy="18" r="3" />
            <circle cx="18" cy="16" r="3" />
          </svg>
        </div>
      </div>

      <div v-else class="player">
        <button class="play-btn" type="button" :aria-label="playing ? '暂停' : '播放'" @click="toggle">
          <svg v-if="!playing" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M8 5.5v13a1 1 0 0 0 1.5.86l10-6.5a1 1 0 0 0 0-1.72l-10-6.5A1 1 0 0 0 8 5.5Z" />
          </svg>
          <svg v-else viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <rect x="7" y="5" width="3.5" height="14" rx="1.2" />
            <rect x="13.5" y="5" width="3.5" height="14" rx="1.2" />
          </svg>
        </button>

        <div class="player-track">
          <div
            class="progress"
            role="slider"
            aria-label="播放进度"
            :aria-valuenow="Math.round(progress)"
            aria-valuemin="0"
            aria-valuemax="100"
            @click="seek"
          >
            <div class="progress-fill" :style="{ width: `${progress}%` }"></div>
          </div>
          <div class="player-time">
            <span>{{ formatClock(currentTime) }}</span>
            <span>{{ formatClock(duration) }}</span>
          </div>
        </div>

        <a class="icon-btn download-btn" :href="audioUrl" download title="下载语音">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14" />
          </svg>
        </a>
      </div>
    </div>

    <audio
      ref="audioEl"
      :src="audioUrl || undefined"
      preload="auto"
      @play="onPlay"
      @pause="onPause"
      @ended="onEnded"
      @timeupdate="onTimeUpdate"
      @loadedmetadata="onLoadedMetadata"
      @error="onError"
      hidden
    ></audio>
  </section>
</template>

<style scoped>
.reply-panel {
  padding-bottom: 16px;
}

.reply-state {
  color: var(--muted);
  font-size: 11px;
}

.reply-body {
  padding: 12px 16px 0;
}

.reply-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 84px;
  color: #b8b3d9;
}

.empty-note svg {
  width: 26px;
  height: 26px;
}

.player {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--card-soft);
}

.play-btn {
  display: grid;
  flex: none;
  place-items: center;
  width: 40px;
  height: 40px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--primary);
  color: #fff;
  cursor: pointer;
  box-shadow: 0 4px 10px rgba(108, 92, 231, 0.28);
  transition: background-color 0.15s ease, transform 0.15s ease;
}

.play-btn:hover {
  background: var(--primary-dark);
}

.play-btn:active {
  transform: scale(0.96);
}

.play-btn svg {
  width: 17px;
  height: 17px;
}

.player-track {
  flex: 1;
  min-width: 0;
}

.progress {
  height: 6px;
  border-radius: 999px;
  background: #e3e4eb;
  cursor: pointer;
}

.progress-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #a89cff, var(--primary));
  transition: width 0.1s linear;
}

.player-time {
  display: flex;
  justify-content: space-between;
  margin-top: 6px;
  color: var(--muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.download-btn {
  flex: none;
  color: var(--text-secondary);
}

.download-btn svg {
  width: 17px;
  height: 17px;
}
</style>
