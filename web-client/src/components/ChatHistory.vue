<script setup>
import { nextTick, ref, watch } from 'vue'

const props = defineProps({
  messages: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
})

const emit = defineEmits(['new', 'replay', 'notice'])

const listRef = ref(null)
const voiceAudio = ref(null)
const voiceSrc = ref('')
const playingVoiceId = ref('')

function formatDuration(ms) {
  const seconds = Math.max(1, Math.round((Number(ms) || 0) / 1000))
  return `${seconds}″`
}

function onVoiceEnded() {
  playingVoiceId.value = ''
}

function onVoicePause() {
  playingVoiceId.value = ''
}

function onVoiceError() {
  playingVoiceId.value = ''
  emit('notice', '录音回放失败，可能已被浏览器释放，重新录一次即可。')
}

async function toggleVoice(message) {
  const url = message.audio_url
  if (!url) return
  const element = voiceAudio.value
  if (!element) return
  if (playingVoiceId.value === message.id && !element.paused) {
    element.pause()
    return
  }
  if (voiceSrc.value !== url) {
    voiceSrc.value = url
    await nextTick()
    element.load()
  }
  if (element.ended) element.currentTime = 0
  playingVoiceId.value = message.id
  try {
    await element.play()
  } catch {
    playingVoiceId.value = ''
    emit('notice', '浏览器拦截了录音回放，请再点一次播放。')
  }
}

function formatTime(iso) {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString('zh-CN', { hour12: false })
}

function timingText(timings) {
  if (!timings) return ''
  const seconds = (value) => (Number(value || 0) / 1000).toFixed(1)
  const parts = []
  if (timings.asr_ms) parts.push(`识别 ${seconds(timings.asr_ms)}s`)
  if (timings.llm_ms) parts.push(`回答 ${seconds(timings.llm_ms)}s`)
  if (timings.tts_ms) parts.push(`合成 ${seconds(timings.tts_ms)}s`)
  return parts.join(' · ')
}

watch(
  () => [props.messages.length, props.messages.at(-1)?.text?.length ?? 0],
  async () => {
    await nextTick()
    const element = listRef.value
    if (element) element.scrollTop = element.scrollHeight
  },
  { immediate: true },
)
</script>

<template>
  <section class="panel chat-panel">
    <header class="panel-header">
      <span class="panel-tag">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5Z" />
        </svg>
        对话历史
      </span>
      <div class="header-actions">
        <span v-if="messages.length" class="message-count">{{ messages.length }} 条</span>
        <button class="ghost-btn" type="button" :disabled="loading || busy" @click="$emit('new')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
            <path d="M12 5v14M5 12h14" />
          </svg>
          新对话
        </button>
      </div>
    </header>

    <div ref="listRef" class="chat-list">
      <div v-if="loading && !messages.length" class="empty">
        <span class="empty-hint">正在加载历史对话…</span>
      </div>

      <div v-else-if="!messages.length" class="empty">
        <div class="empty-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
            <path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3" />
          </svg>
        </div>
        <p class="empty-title">还没有对话</p>
        <p class="empty-hint">在下方输入问题，或点击麦克风说话，AI 会逐字流式回答</p>
      </div>

      <div v-for="message in messages" :key="message.id" class="msg" :class="message.role">
        <div class="avatar">{{ message.role === 'assistant' ? '智' : '我' }}</div>
        <div class="msg-body">
          <!-- 语音提问：原声气泡，点一下就能听到自己刚才说的话 -->
          <div
            v-if="message.voice && message.audio_url"
            class="bubble voice-bubble"
            :class="{ playing: playingVoiceId === message.id }"
          >
            <button
              class="voice-play"
              type="button"
              :aria-label="playingVoiceId === message.id ? '暂停原声' : '播放原声'"
              @click="toggleVoice(message)"
            >
              <svg v-if="playingVoiceId !== message.id" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <path d="M8 5.5v13a1 1 0 0 0 1.5.86l10-6.5a1 1 0 0 0 0-1.72l-10-6.5A1 1 0 0 0 8 5.5Z" />
              </svg>
              <svg v-else viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <rect x="7" y="5" width="3.5" height="14" rx="1.2" />
                <rect x="13.5" y="5" width="3.5" height="14" rx="1.2" />
              </svg>
            </button>
            <span class="voice-wave" aria-hidden="true">
              <i v-for="n in 14" :key="n" :style="{ height: `${30 + ((n * 37) % 60)}%` }"></i>
            </span>
            <span class="voice-dur">{{ formatDuration(message.duration_ms) }}</span>
          </div>
          <div v-else class="bubble" :class="{ pending: message.pending, streaming: message.streaming }">
            <span v-if="message.streaming && !message.text" class="thinking">正在思考…</span>
            <template v-else>{{ message.text }}</template>
            <span v-if="message.streaming" class="caret" aria-hidden="true"></span>
          </div>
          <p v-if="message.voice && message.text && !message.pending" class="voice-caption">{{ message.text }}</p>
          <div class="msg-meta">
            <span>{{ formatTime(message.created_at) }}</span>
            <span v-if="timingText(message.timings)">{{ timingText(message.timings) }}</span>
            <button
              v-if="message.role === 'assistant' && message.audio_url"
              class="link-btn"
              type="button"
              @click="$emit('replay', message)"
            >
              重播语音
            </button>
          </div>
        </div>
      </div>
    </div>

    <audio
      ref="voiceAudio"
      :src="voiceSrc"
      preload="metadata"
      class="voice-audio"
      @ended="onVoiceEnded"
      @pause="onVoicePause"
      @error="onVoiceError"
    ></audio>
  </section>
</template>

<style scoped>
.chat-panel {
  display: flex;
  flex-direction: column;
  min-height: 420px;
  max-height: calc(100vh - 430px);
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.message-count {
  font-size: 11px;
  color: var(--muted);
}

.ghost-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 9px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--card);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.ghost-btn svg {
  width: 12px;
  height: 12px;
}

.ghost-btn:hover:not(:disabled) {
  border-color: #cfc8ff;
  background: var(--primary-softer);
  color: var(--primary-dark);
}

.ghost-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.chat-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  padding: 16px;
  overflow-y: auto;
  scroll-behavior: smooth;
}

.chat-list::-webkit-scrollbar {
  width: 6px;
}

.chat-list::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: #dfe1e8;
}

.chat-list::-webkit-scrollbar-track {
  background: transparent;
}

.empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px 20px;
  text-align: center;
}

.empty-icon {
  display: grid;
  place-items: center;
  width: 56px;
  height: 56px;
  margin-bottom: 4px;
  border-radius: 50%;
  background: var(--primary-softer);
  color: var(--primary);
}

.empty-icon svg {
  width: 26px;
  height: 26px;
}

.empty-title {
  margin: 0;
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 600;
}

.empty-hint {
  margin: 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}

.msg {
  display: flex;
  gap: 10px;
  max-width: 88%;
}

.msg.user {
  align-self: flex-end;
  flex-direction: row-reverse;
}

.avatar {
  display: grid;
  flex: none;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  font-size: 12px;
  font-weight: 600;
}

.msg.assistant .avatar {
  background: var(--primary-soft);
  color: var(--primary-dark);
}

.msg.user .avatar {
  background: #e8f0ff;
  color: #3b6fd4;
}

.msg-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.msg.user .msg-body {
  align-items: flex-end;
}

.bubble {
  padding: 10px 13px;
  border-radius: 12px;
  font-size: 14px;
  line-height: 1.62;
  white-space: pre-wrap;
  word-break: break-word;
}

.msg.assistant .bubble {
  border: 1px solid var(--line);
  border-top-left-radius: 4px;
  background: var(--card-soft);
}

.msg.user .bubble {
  border-top-right-radius: 4px;
  background: var(--primary-soft);
  color: #312c5e;
}

.bubble.pending {
  color: var(--muted);
}

.bubble .thinking {
  color: var(--muted);
}

.caret {
  display: inline-block;
  width: 2px;
  height: 1em;
  margin-left: 2px;
  vertical-align: -0.12em;
  background: var(--primary);
  border-radius: 1px;
  animation: caret-blink 1s steps(2, start) infinite;
}

@keyframes caret-blink {
  50% {
    opacity: 0;
  }
}

.msg-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  color: var(--muted);
  font-size: 11px;
}

.link-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--primary);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.link-btn:hover {
  text-decoration: underline;
}

/* 语音提问气泡：原声可回放 */
.voice-bubble {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 150px;
  padding: 8px 14px 8px 8px;
}

.voice-bubble.playing {
  box-shadow: 0 0 0 2px rgb(124 106 245 / 22%);
}

.voice-play {
  display: grid;
  flex: none;
  place-items: center;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--primary);
  color: #fff;
  cursor: pointer;
}

.voice-play svg {
  width: 14px;
  height: 14px;
}

.voice-wave {
  display: inline-flex;
  align-items: center;
  gap: 2.5px;
  height: 22px;
}

.voice-wave i {
  display: block;
  width: 2.5px;
  border-radius: 2px;
  background: rgb(89 76 190 / 55%);
}

.voice-bubble.playing .voice-wave i {
  animation: voice-pulse 0.9s ease-in-out infinite alternate;
}

.voice-bubble.playing .voice-wave i:nth-child(2n) {
  animation-delay: 0.15s;
}

.voice-bubble.playing .voice-wave i:nth-child(3n) {
  animation-delay: 0.3s;
}

@keyframes voice-pulse {
  from {
    opacity: 0.45;
  }

  to {
    opacity: 1;
  }
}

.voice-dur {
  font-size: 12px;
  font-weight: 600;
  color: #4c4390;
}

.voice-caption {
  max-width: 100%;
  margin: 4px 2px 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
  text-align: right;
  word-break: break-word;
}

.voice-audio {
  display: none;
}

@media (max-width: 960px) {
  .chat-panel {
    min-height: 360px;
    max-height: none;
  }
}
</style>
