<script setup>
import { nextTick, ref, watch } from 'vue'

const props = defineProps({
  messages: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
})

const emit = defineEmits(['replay', 'notice', 'suggest'])

const listRef = ref(null)
const voiceAudio = ref(null)
const voiceSrc = ref('')
const playingVoiceId = ref('')

const suggestions = ['做一个自我介绍', '现在几点？', '用三句话解释 REST API', '讲个冷笑话']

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
  // 还没有选中任何录音时绑定空 src 也会触发 error，这里忽略
  if (!voiceSrc.value) return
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

async function copyText(message) {
  try {
    await navigator.clipboard.writeText(message.text || '')
    emit('notice', '已复制回答内容')
  } catch {
    emit('notice', '当前浏览器不允许写入剪贴板')
  }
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
  <section class="chat-panel">
    <div ref="listRef" class="chat-list">
      <div v-if="loading && !messages.length" class="empty">
        <p class="empty-hint">正在加载历史对话…</p>
      </div>

      <!-- 空状态：品牌 + 建议问题 -->
      <div v-else-if="!messages.length" class="empty">
        <div class="empty-logo" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
            <path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3" />
          </svg>
        </div>
        <h2 class="empty-title">我是小智，有什么可以帮你？</h2>
        <p class="empty-sub">可以直接打字，也可以点麦克风说话，回答会逐字流式输出</p>
        <div class="suggestions">
          <button
            v-for="item in suggestions"
            :key="item"
            class="suggestion"
            type="button"
            :disabled="busy"
            @click="emit('suggest', item)"
          >
            {{ item }}
          </button>
        </div>
      </div>

      <div v-for="message in messages" :key="message.id" class="msg" :class="message.role">
        <!-- 语音提问：原声气泡，点一下就能听到自己刚才说的话 -->
        <div
          v-if="message.voice && message.audio_url"
          class="voice-bubble"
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

        <template v-else-if="message.role === 'user'">
          <p class="user-bubble">{{ message.text }}</p>
        </template>

        <!-- 助手：无气泡纯文本 -->
        <template v-else>
          <p class="assistant-text" :class="{ pending: message.pending }">
            <span v-if="message.streaming && !message.text" class="thinking">正在思考…</span>
            <template v-else>{{ message.text }}</template>
            <span v-if="message.streaming" class="caret" aria-hidden="true"></span>
          </p>
          <div class="assistant-meta">
            <button v-if="message.text" class="meta-btn" type="button" title="复制回答" @click="copyText(message)">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="9" y="9" width="11" height="11" rx="2.4" />
                <path d="M15 5.5A1.5 1.5 0 0 0 13.5 4h-7A2.5 2.5 0 0 0 4 6.5v7A1.5 1.5 0 0 0 5.5 15" />
              </svg>
            </button>
            <button
              v-if="message.audio_url"
              class="meta-btn"
              type="button"
              title="重播语音"
              @click="emit('replay', message)"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M11 5 6 9H3v6h3l5 4V5Z" />
                <path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 6a8.5 8.5 0 0 1 0 12" />
              </svg>
            </button>
            <span v-if="timingText(message.timings)" class="meta-timing">{{ timingText(message.timings) }}</span>
          </div>
        </template>

        <p v-if="message.voice && message.text && !message.pending" class="voice-caption">
          {{ message.text }}
          <span v-if="message.timings?.asr_ms" class="voice-asr">
            · 识别 {{ (Number(message.timings.asr_ms) / 1000).toFixed(1) }}s
          </span>
        </p>
      </div>
    </div>

    <audio
      ref="voiceAudio"
      :src="voiceSrc || undefined"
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
  flex: none;
  flex-direction: column;
  min-height: clamp(480px, calc(100vh - 360px), 760px);
}

.chat-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 26px;
  min-height: 0;
  padding: 8px 4px 20px;
  overflow-y: auto;
  scroll-behavior: smooth;
}

.chat-list::-webkit-scrollbar {
  width: 6px;
}

.chat-list::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: #e2e3ea;
}

.chat-list::-webkit-scrollbar-track {
  background: transparent;
}

/* ------------------------------------------------------------ 空状态 */
.empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 40px 20px;
  text-align: center;
}

.empty-logo {
  display: grid;
  place-items: center;
  width: 60px;
  height: 60px;
  margin-bottom: 2px;
  border-radius: 20px;
  background: linear-gradient(135deg, #7c6cf0, #a99cff);
  color: #fff;
  box-shadow: 0 10px 24px rgba(108, 92, 231, 0.25);
}

.empty-logo svg {
  width: 28px;
  height: 28px;
}

.empty-title {
  margin: 6px 0 0;
  color: var(--text);
  font-size: 22px;
  font-weight: 650;
  letter-spacing: 0.2px;
}

.empty-sub {
  margin: 0;
  color: var(--muted);
  font-size: 13px;
}

.empty-hint {
  margin: 0;
  color: var(--muted);
  font-size: 13px;
}

.suggestions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 220px));
  gap: 10px;
  margin-top: 18px;
}

.suggestion {
  padding: 12px 16px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--card);
  color: var(--text-secondary);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.18s ease, color 0.18s ease, transform 0.18s ease, box-shadow 0.18s ease;
}

.suggestion:hover:not(:disabled) {
  border-color: #cfc6ff;
  color: var(--primary-dark);
  transform: translateY(-1px);
  box-shadow: 0 6px 16px rgba(108, 92, 231, 0.1);
}

.suggestion:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

/* ------------------------------------------------------------ 消息 */
.msg {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 100%;
}

.msg.user {
  align-items: flex-end;
}

.msg.assistant {
  align-items: flex-start;
}

.user-bubble {
  max-width: 78%;
  margin: 0;
  padding: 11px 16px;
  border-radius: 16px;
  background: var(--primary-soft);
  color: #362f6b;
  font-size: 15px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.assistant-text {
  max-width: 100%;
  margin: 0;
  color: var(--text);
  font-size: 15.5px;
  line-height: 1.78;
  white-space: pre-wrap;
  word-break: break-word;
}

.assistant-text.pending,
.assistant-text .thinking {
  color: var(--muted);
}

.caret {
  display: inline-block;
  width: 2px;
  height: 1.05em;
  margin-left: 2px;
  vertical-align: -0.16em;
  border-radius: 2px;
  background: var(--primary);
  animation: caret-blink 1s steps(2, start) infinite;
}

@keyframes caret-blink {
  50% {
    opacity: 0;
  }
}

.assistant-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--muted);
  font-size: 12px;
}

.meta-btn {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: #b3b7c2;
  cursor: pointer;
  transition: color 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
}

.meta-btn svg {
  width: 15px;
  height: 15px;
}

.meta-btn:hover {
  border-color: var(--line);
  background: var(--card-soft);
  color: var(--primary);
}

.meta-timing {
  margin-left: 2px;
  color: #a7abba;
}

/* ------------------------------------------------------ 语音提问气泡 */
.voice-bubble {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 150px;
  padding: 7px 14px 7px 7px;
  border-radius: 16px;
  background: var(--primary-soft);
}

.voice-bubble.playing {
  box-shadow: 0 0 0 2px rgb(124 106 245 / 22%);
}

.voice-play {
  display: grid;
  flex: none;
  place-items: center;
  width: 32px;
  height: 32px;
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
  font-size: 12.5px;
  font-weight: 600;
  color: #4c4390;
}

.voice-caption {
  max-width: 78%;
  margin: 0;
  color: var(--muted);
  font-size: 12.5px;
  line-height: 1.5;
  text-align: right;
  word-break: break-word;
}

.voice-asr {
  color: #b3b7c2;
}

.voice-audio {
  display: none;
}

@media (max-width: 960px) {
  .chat-panel {
    min-height: 380px;
  }

  .suggestions {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
