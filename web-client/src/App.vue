<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import ChatHistory from './components/ChatHistory.vue'
import ReplyPanel from './components/ReplyPanel.vue'
import StatusBar from './components/StatusBar.vue'
import {
  askStream,
  createId,
  deleteSession,
  getApiKey,
  getHealth,
  getSession,
  setApiKey,
  transcribe,
} from './api'
import { useRecorder } from './useRecorder'

const SESSION_KEY = 'xz_session_id'
const MIN_AUDIO_SECONDS = 0.4
const MAX_RECORD_SECONDS = 60

function loadSessionId() {
  // 支持通过 ?session=xxx 打开指定会话（便于演示与问题排查），否则复用本地会话
  const fromUrl = new URLSearchParams(window.location.search).get('session')
  if (fromUrl && /^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$/.test(fromUrl)) {
    window.localStorage.setItem(SESSION_KEY, fromUrl)
    return fromUrl
  }
  const stored = window.localStorage.getItem(SESSION_KEY)
  if (stored && /^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$/.test(stored)) return stored
  const created = createId()
  window.localStorage.setItem(SESSION_KEY, created)
  return created
}

const health = ref(null)
const sessionId = ref(loadSessionId())
const messages = ref([])
const draft = ref('')
const voiceEnabled = ref(true)
const busy = ref(false)
const micStarting = ref(false)
const streamingId = ref('')
const historyLoading = ref(false)
const status = ref({ kind: 'idle', text: '正在连接服务…', detail: '' })
const replyAudio = ref('')
const autoPlayReply = ref(false)
const lastTimings = ref(null)
const toasts = ref([])
const drawerOpen = ref(false)
const apiKeyInput = ref(getApiKey())

let toastSeq = 0
let streamController = null
const lastRecording = ref(null)
const lastText = ref('')

// 用户录音的本地 objectURL：只在本页会话内有效，刷新后历史里只保留识别文本。
const voiceUrls = new Set()

function createVoiceUrl(blob) {
  const url = URL.createObjectURL(blob)
  voiceUrls.add(url)
  return url
}

function revokeVoiceUrls() {
  for (const url of voiceUrls) URL.revokeObjectURL(url)
  voiceUrls.clear()
}

const recorder = useRecorder({
  maxSeconds: () => MAX_RECORD_SECONDS,
  onAutoStop: (result) => onAutoStopped(result),
})

const {
  supported,
  devices,
  selectedDeviceId,
  isRecording,
  level,
  elapsedMs,
  error: recorderError,
  init: initRecorder,
  start: startRecording,
  stop: stopRecording,
  cancel: cancelRecording,
  setDevice,
} = recorder

const versionLabel = computed(() => (health.value?.version ? `v${health.value.version}` : ''))
const asrLabel = computed(() => {
  const asr = health.value?.asr
  if (!asr) return '-'
  return `${asr.model || 'SenseVoiceSmall'} · ${asr.ready ? '就绪' : '加载中'}`
})
const llmLabel = computed(() => health.value?.llm?.model || '-')
const ttsLabel = computed(() => health.value?.tts?.voice || '-')
const turns = computed(() => messages.value.filter((message) => message.role === 'assistant').length)

const elapsedLabel = computed(() => {
  const seconds = Math.floor((elapsedMs.value || 0) / 1000)
  return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`
})

const levelWidth = computed(() =>
  isRecording.value ? `${Math.max(4, Math.round(level.value * 100))}%` : undefined,
)

const composerHint = computed(() => {
  if (!supported.value) return '当前浏览器不支持录音，可直接输入文字提问。'
  if (isRecording.value) return '再次点击麦克风结束并发送；按 Esc 取消。'
  if (busy.value) return '正在生成回答，可随时停止。'
  return 'Enter 发送 · Shift+Enter 换行 · 点击麦克风说话（最长 60 秒）。'
})

function setStatus(kind, text, detail = '') {
  status.value = { kind, text, detail }
}

function pushToast(message, options = {}) {
  const { type = 'info', action = '', onAction = null, timeout = 6000 } = options
  const id = ++toastSeq
  toasts.value.push({ id, message, type, action, onAction })
  if (timeout) window.setTimeout(() => dismissToast(id), timeout)
}

function dismissToast(id) {
  toasts.value = toasts.value.filter((toast) => toast.id !== id)
}

function runToastAction(toast) {
  dismissToast(toast.id)
  toast.onAction?.()
}

function makeMessage(role, text, extra = {}) {
  return {
    id: `local-${createId()}`,
    role,
    text,
    created_at: new Date().toISOString(),
    audio_url: '',
    timings: null,
    ...extra,
  }
}

function patchMessage(id, patch) {
  messages.value = messages.value.map((message) => (message.id === id ? { ...message, ...patch } : message))
}

function appendDelta(id, piece) {
  messages.value = messages.value.map((message) =>
    message.id === id ? { ...message, text: message.text + piece } : message,
  )
}

function persistSession(id) {
  sessionId.value = id
  try {
    window.localStorage.setItem(SESSION_KEY, id)
  } catch {
    // 隐私模式下忽略
  }
}

/* --------------------------------------------------------------- 播放器 */
// 音频元素固定挂在页面根节点，不随抽屉开合卸载，回答生成后无论抽屉开没开都能自动播放。
const audioEl = ref(null)
const audioPlaying = ref(false)
const audioTime = ref(0)
const audioDuration = ref(0)
const audioBlocked = ref(false)

const audioProgress = computed(() => {
  if (!audioDuration.value || !Number.isFinite(audioDuration.value)) return 0
  return Math.min(100, Math.max(0, (audioTime.value / audioDuration.value) * 100))
})

function formatClock(seconds) {
  const total = Math.max(0, Math.round(seconds || 0))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

async function attemptPlay() {
  const element = audioEl.value
  if (!element || !replyAudio.value) return
  try {
    await element.play()
    audioBlocked.value = false
  } catch (error) {
    if (error?.name === 'NotAllowedError') {
      audioBlocked.value = true
      pushToast('浏览器拦截了自动播放，点一下播放条上的播放键即可听到回答。', { type: 'warn' })
    } else {
      pushToast('语音播放失败，可以点击重新播放。', { type: 'error' })
    }
  }
}

function togglePlay() {
  const element = audioEl.value
  if (!element || !replyAudio.value) return
  if (audioPlaying.value) {
    element.pause()
    return
  }
  element.play().catch(() => {
    pushToast('语音播放失败，可以点击消息里的「重播语音」重试。', { type: 'error' })
  })
}

function seekTo(seconds) {
  const element = audioEl.value
  if (!element || !Number.isFinite(element.duration)) return
  element.currentTime = Math.min(element.duration, Math.max(0, seconds))
  audioTime.value = element.currentTime
}

function seekRatio(ratio) {
  const element = audioEl.value
  if (!element || !Number.isFinite(element.duration)) return
  seekTo(ratio * element.duration)
}

function onAudioPlay() {
  audioPlaying.value = true
  setStatus('playing', '正在播放语音', '')
}

function onAudioPause() {
  audioPlaying.value = false
}

function onAudioEnded() {
  audioPlaying.value = false
  audioTime.value = audioDuration.value
  setStatus('idle', '准备就绪', '')
}

function onAudioTimeUpdate() {
  const element = audioEl.value
  if (element) audioTime.value = element.currentTime
}

function onAudioLoaded() {
  const element = audioEl.value
  if (element && Number.isFinite(element.duration)) audioDuration.value = element.duration
}

function onAudioError() {
  audioPlaying.value = false
  pushToast('语音加载失败，可以点击消息里的「重播语音」重试。', { type: 'error' })
}

watch(replyAudio, async (url) => {
  audioPlaying.value = false
  audioTime.value = 0
  audioDuration.value = 0
  audioBlocked.value = false
  if (!url) return
  await nextTick()
  const element = audioEl.value
  if (!element) return
  element.load()
  if (autoPlayReply.value) await attemptPlay()
})

/* --------------------------------------------------------------- 服务状态 */
async function refreshHealth() {
  try {
    const payload = await getHealth()
    health.value = payload
    setStatus(
      'idle',
      '服务已连接',
      payload.llm?.api_key_configured ? '大模型与语音链路就绪' : '未配置 LLM Key，回答由规则引擎兜底',
    )
  } catch (error) {
    health.value = null
    setStatus('error', '服务未连接', error.message)
    pushToast(error.message || '语音问答服务连接失败', { type: 'error' })
  }
}

/* --------------------------------------------------------------- 会话管理 */
async function loadHistory() {
  historyLoading.value = true
  try {
    const payload = await getSession(sessionId.value)
    if (!payload) {
      messages.value = []
      return
    }
    const list = []
    for (const turn of payload.turns || []) {
      list.push(makeMessage('user', turn.user, { created_at: turn.ts }))
      list.push(makeMessage('assistant', turn.assistant, { created_at: turn.ts }))
    }
    messages.value = list
    revokeVoiceUrls()
    const lastAssistant = [...list].reverse().find((message) => message.role === 'assistant')
    lastTimings.value = lastAssistant?.timings || null
  } catch (error) {
    pushToast(`加载会话历史失败：${error.message}`, { type: 'warn' })
  } finally {
    historyLoading.value = false
  }
}

async function startNewSession() {
  if (busy.value || isRecording.value) return
  stopStreaming()
  const previous = sessionId.value
  try {
    await deleteSession(previous)
  } catch {
    // 服务端会话已过期时忽略，继续新建
  }
  persistSession(createId())
  messages.value = []
  revokeVoiceUrls()
  replyAudio.value = ''
  autoPlayReply.value = false
  lastTimings.value = null
  lastRecording.value = null
  lastText.value = ''
  draft.value = ''
  setStatus('idle', '已开启新对话', '')
  pushToast('已开启新对话。')
}

/* --------------------------------------------------------------- 问答主流程 */
async function sendText() {
  const text = draft.value.trim()
  if (!text || busy.value || isRecording.value) return
  draft.value = ''
  lastText.value = text
  await runAsk(text, { restoreDraftOnError: true })
}

/**
 * 统一的流式问答：先把用户消息与 AI 占位消息插入列表，再逐字追加模型输出。
 */
async function runAsk(text, { userMessage = null, restoreDraftOnError = false } = {}) {
  const userMsg = userMessage || makeMessage('user', text)
  if (!userMessage) messages.value = [...messages.value, userMsg]

  const assistantMsg = makeMessage('assistant', '', { streaming: true })
  messages.value = [...messages.value, assistantMsg]
  streamingId.value = assistantMsg.id
  busy.value = true
  setStatus('processing', '正在生成回答', 'SSE 流式输出，可随时停止')

  streamController = new AbortController()
  try {
    const result = await askStream({
      text,
      sessionId: sessionId.value,
      wantAudio: voiceEnabled.value,
      onDelta: (piece) => appendDelta(assistantMsg.id, piece),
      onAudio: (audio) => {
        patchMessage(assistantMsg.id, { audio_url: audio.url })
        if (audio.url) {
          replyAudio.value = audio.url
          autoPlayReply.value = true
        }
      },
      signal: streamController.signal,
    })

    if (result.sessionId) persistSession(result.sessionId)
    const timings = { ...(userMsg.timings || {}), ...(result.timings || {}) }
    lastTimings.value = timings
    patchMessage(assistantMsg.id, {
      streaming: false,
      text: result.text || '',
      timings,
    })
    setStatus('idle', '准备就绪', '')

    if (result.degraded) {
      pushToast(`当前为规则引擎兜底回答：${result.fallbackReason || '大模型调用失败'}`, {
        type: 'warn',
        timeout: 8000,
      })
    }
  } catch (error) {
    if (error.code === 'ABORTED') {
      patchMessage(assistantMsg.id, { streaming: false })
      setStatus('idle', '已停止生成', '')
      return
    }
    messages.value = messages.value.filter((message) => message.id !== assistantMsg.id)
    if (!userMessage) messages.value = messages.value.filter((message) => message.id !== userMsg.id)
    if (restoreDraftOnError && !draft.value) draft.value = text
    failWithRetry(error, restoreDraftOnError ? 'text' : 'voice')
  } finally {
    busy.value = false
    streamingId.value = ''
    streamController = null
  }
}

function stopStreaming() {
  if (streamController) streamController.abort()
}

/* --------------------------------------------------------------- 语音问答 */
async function toggleRecording() {
  if (busy.value || micStarting.value) return
  if (isRecording.value) {
    await finishRecording()
    return
  }
  micStarting.value = true
  try {
    const started = await startRecording()
    if (started) setStatus('recording', '正在录音…', '再次点击结束并发送，按 Esc 取消')
  } catch (error) {
    setStatus('error', '录音失败', error.message)
    pushToast(error.message || '无法开始录音，请检查麦克风权限。', { type: 'error' })
  } finally {
    micStarting.value = false
  }
}

async function finishRecording() {
  setStatus('processing', '正在处理语音', '上传录音并等待识别结果')
  const result = await stopRecording()
  if (!result) {
    setStatus('error', '没有录到声音', '请检查麦克风后重试')
    pushToast('没有录到声音，请检查麦克风后重试。', { type: 'warn' })
    return
  }
  await submitRecording(result)
}

async function onAutoStopped(result) {
  if (!result) return
  pushToast('录音达到上限，已自动结束。', { type: 'warn' })
  await submitRecording(result)
}

function cancelRecordingSession(reason = '已取消录音') {
  cancelRecording()
  setStatus('idle', reason, '')
}

async function submitRecording(result) {
  if (!result?.blob) return
  const seconds = (result.durationMs || 0) / 1000
  if (seconds < MIN_AUDIO_SECONDS) {
    setStatus('error', '录音太短', '请点击麦克风后说完整一句话')
    pushToast(`录音太短（${seconds.toFixed(1)} 秒），请说完整一句话后再停止。`, { type: 'warn' })
    return
  }

  lastRecording.value = result
  const placeholder = makeMessage('user', '（正在识别语音…）', { pending: true })
  messages.value = [...messages.value, placeholder]
  busy.value = true
  setStatus('processing', '正在识别语音', 'SenseVoiceSmall')

  try {
    const asr = await transcribe({
      blob: result.blob,
      filename: `recording.${(result.blob.type || '').includes('ogg') ? 'ogg' : 'webm'}`,
    })
    const text = (asr.text || '').trim()
    if (!text) {
      messages.value = messages.value.filter((message) => message.id !== placeholder.id)
      setStatus('error', '没有识别到内容', '请靠近麦克风后重试')
      pushToast('没有识别到内容，请靠近麦克风后重试。', { type: 'warn' })
      return
    }
    patchMessage(placeholder.id, {
      text,
      pending: false,
      voice: true,
      audio_url: createVoiceUrl(result.blob),
      duration_ms: result.durationMs || 0,
      timings: { asr_ms: asr.latencyMs || 0 },
    })
    await runAsk(text, { userMessage: { ...placeholder, text } })
  } catch (error) {
    messages.value = messages.value.filter((message) => message.id !== placeholder.id)
    failWithRetry(error, 'voice')
  } finally {
    if (!streamingId.value) busy.value = false
  }
}

/* --------------------------------------------------------------- 失败重试 */
function failWithRetry(error, kind) {
  const message = error?.message || '处理失败，请重试。'
  setStatus('error', '处理失败', message)
  pushToast(message, {
    type: 'error',
    action: '重试',
    onAction: () => retryLast(kind),
    timeout: 9000,
  })
}

async function retryLast(kind = 'text') {
  if (busy.value || isRecording.value) return
  if (kind === 'voice' && lastRecording.value) {
    await submitRecording(lastRecording.value)
    return
  }
  if (kind === 'text' && lastText.value) {
    draft.value = lastText.value
    await sendText()
  }
}

/* --------------------------------------------------------------- 消息操作 */
function replayMessage(message) {
  if (!message?.audio_url) return
  const url = message.audio_url
  autoPlayReply.value = true
  if (replyAudio.value === url) {
    replyAudio.value = ''
    nextTick(() => {
      replyAudio.value = url
    })
  } else {
    replyAudio.value = url
  }
  setStatus('playing', '正在播放语音', '')
}

/* --------------------------------------------------------------- 设置 */
function applyApiKey() {
  setApiKey(apiKeyInput.value)
  pushToast(apiKeyInput.value.trim() ? '已保存 API Key。' : '已清空 API Key。')
  refreshHealth()
}

async function copySessionId() {
  try {
    await navigator.clipboard.writeText(sessionId.value)
    pushToast('会话 ID 已复制。')
  } catch {
    pushToast(`会话 ID：${sessionId.value}`, { timeout: 8000 })
  }
}

/* --------------------------------------------------------------- 全局事件 */
function onGlobalKeyDown(event) {
  if (event.key !== 'Escape') return
  if (isRecording.value) {
    cancelRecordingSession()
    pushToast('已取消本次录音。')
  }
}

function onVisibilityChange() {
  if (document.hidden && isRecording.value) {
    cancelRecordingSession('页面已隐藏，自动取消录音')
    pushToast('页面切到后台，已取消本次录音。', { type: 'warn' })
  }
}

watch(recorderError, (message) => {
  if (message) pushToast(message, { type: 'error' })
})

onMounted(async () => {
  window.addEventListener('keydown', onGlobalKeyDown)
  document.addEventListener('visibilitychange', onVisibilityChange)
  if (supported.value) initRecorder()
  await Promise.all([refreshHealth(), loadHistory()])
})

onBeforeUnmount(() => {
  stopStreaming()
  revokeVoiceUrls()
  window.removeEventListener('keydown', onGlobalKeyDown)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <main class="page">
    <header class="page-header">
      <div class="brand-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
          <path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3" />
        </svg>
      </div>
      <div class="title-wrap">
        <h1 class="page-title">智能语音问答助手</h1>
        <span v-if="versionLabel" class="version-badge">{{ versionLabel }}</span>
      </div>
    </header>

    <p class="page-subtitle">
      输入文字或点击麦克风提问，服务端完成语音识别 → 大模型问答 → 语音合成，回答逐字流式输出，语音来自本地部署的独立问答服务。
    </p>

    <div class="layout">
      <div class="main-column">
        <ChatHistory
          :messages="messages"
          :loading="historyLoading"
          :busy="busy"
          @new="startNewSession"
          @replay="replayMessage"
          @notice="(message) => pushToast(message, { type: 'warn' })"
        />

        <!-- 常驻播放条：抽屉关着也能听、能暂停、能拖动 -->
        <section v-if="replyAudio" class="panel mini-player" aria-label="语音播放">
          <button class="mini-play" type="button" :aria-label="audioPlaying ? '暂停' : '播放'" @click="togglePlay">
            <svg v-if="!audioPlaying" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M8 5.5v13a1 1 0 0 0 1.5.86l10-6.5a1 1 0 0 0 0-1.72l-10-6.5A1 1 0 0 0 8 5.5Z" />
            </svg>
            <svg v-else viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <rect x="7" y="5" width="3.5" height="14" rx="1.2" />
              <rect x="13.5" y="5" width="3.5" height="14" rx="1.2" />
            </svg>
          </button>
          <input
            class="mini-range"
            type="range"
            min="0"
            :max="audioDuration || 0"
            step="0.05"
            :value="audioTime"
            :disabled="!audioDuration"
            aria-label="播放进度"
            @input="seekTo(Number($event.target.value))"
          />
          <span class="mini-time">{{ formatClock(audioTime) }} / {{ formatClock(audioDuration) }}</span>
          <a class="icon-btn mini-download" :href="replyAudio" download title="下载语音">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14" />
            </svg>
          </a>
        </section>

        <form class="panel composer" @submit.prevent="sendText">
          <div class="composer-input">
            <textarea
              v-model="draft"
              class="composer-textarea"
              rows="2"
              maxlength="2000"
              :disabled="busy"
              placeholder="输入问题，Enter 发送，Shift+Enter 换行"
              aria-label="输入问题"
              @keydown.enter.exact.prevent="sendText"
            ></textarea>
            <div class="composer-tools">
              <label class="switch" title="开启后回答会同时合成为语音">
                <input v-model="voiceEnabled" type="checkbox" :disabled="busy || isRecording" />
                <span class="switch-track" aria-hidden="true"></span>
                <span class="switch-label">语音回复</span>
              </label>
              <span class="composer-hint">{{ composerHint }}</span>
            </div>
          </div>
          <div class="composer-actions">
            <button
              class="mic-btn"
              type="button"
              :class="{ recording: isRecording }"
              :disabled="busy || !supported || micStarting"
              :aria-label="isRecording ? '结束录音并发送' : '点击说话'"
              :aria-pressed="isRecording"
              @click="toggleRecording"
              @contextmenu.prevent
            >
              <span class="mic-dot" aria-hidden="true"></span>
              <span class="mic-text">
                {{ micStarting ? '正在打开麦克风…' : isRecording ? `录音中 ${elapsedLabel} · 点击结束` : '点击说话' }}
              </span>
            </button>
            <button
              v-if="!busy"
              class="send-btn"
              type="submit"
              :disabled="!draft.trim()"
            >
              发送
            </button>
            <button v-else class="send-btn stop" type="button" @click="stopStreaming">
              停止
            </button>
          </div>
        </form>

        <div
          class="level-bar"
          :class="{ recording: isRecording, processing: busy && !isRecording }"
          role="progressbar"
          aria-label="录音电平"
          :aria-valuenow="Math.round(level * 100)"
          aria-valuemin="0"
          aria-valuemax="100"
        >
          <span class="level-fill" :style="{ width: levelWidth }"></span>
        </div>

        <StatusBar :status="status" :timings="lastTimings" :health="health" />
      </div>

      <!-- 右侧可展开/收起的抽屉：始终占一条窄边，展开后挤压主区，不遮挡、不需要关闭按钮 -->
      <aside class="drawer" :class="{ open: drawerOpen }" aria-label="语音与连接设置">
        <button
          class="drawer-rail"
          type="button"
          :aria-expanded="drawerOpen"
          :title="drawerOpen ? '收起设置面板' : '展开设置面板'"
          @click="drawerOpen = !drawerOpen"
        >
          <span class="rail-chevron-wrap">
            <svg class="rail-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M15 18l-6-6 6-6" />
            </svg>
          </span>
          <svg class="rail-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M4 7h9M17 7h3M4 17h3M11 17h9" />
            <circle cx="15" cy="7" r="2.2" />
            <circle cx="9" cy="17" r="2.2" />
          </svg>
          <span class="rail-label">语音与设置</span>
          <span class="rail-hint">点击展开</span>
        </button>

        <div v-show="drawerOpen" class="drawer-panel">
          <header class="drawer-header">
            <div>
              <h2 class="drawer-title">语音与连接设置</h2>
              <p class="drawer-subtitle">回答语音、服务状态与麦克风</p>
            </div>
            <button class="icon-btn" type="button" aria-label="收起设置面板" @click="drawerOpen = false">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
          </header>

          <div class="drawer-body">
            <ReplyPanel
              :audio-url="replyAudio"
              :playing="audioPlaying"
              :current-time="audioTime"
              :duration="audioDuration"
              @toggle="togglePlay"
              @seek="seekRatio"
            />

            <section class="panel settings-panel">
              <header class="panel-header">
                <span class="panel-tag">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M5 12h14M12 5v14" />
                  </svg>
                  连接与设置
                </span>
                <button class="ghost-btn" type="button" :disabled="busy" @click="refreshHealth">重新检测</button>
              </header>

              <div class="settings-body">
                <div class="kv"><span>接口地址</span><span>127.0.0.1:8020</span></div>
                <div class="kv"><span>语音识别</span><span>{{ asrLabel }}</span></div>
                <div class="kv"><span>问答模型</span><span>{{ llmLabel }}</span></div>
                <div class="kv"><span>语音合成</span><span>{{ ttsLabel }}</span></div>
                <div class="kv">
                  <span>会话</span>
                  <span class="kv-actions">
                    <button class="link-btn" type="button" :disabled="busy" @click="copySessionId">
                      {{ turns }} 轮 · {{ sessionId.slice(0, 8) }}…
                    </button>
                  </span>
                </div>

                <label v-if="devices.length" class="field">
                  <span>麦克风设备</span>
                  <select :value="selectedDeviceId" :disabled="isRecording" @change="setDevice($event.target.value)">
                    <option value="">默认设备</option>
                    <option v-for="device in devices" :key="device.deviceId" :value="device.deviceId">
                      {{ device.label }}
                    </option>
                  </select>
                </label>

                <label class="field">
                  <span>X-API-Key（服务开启鉴权时填写，留空表示不鉴权）</span>
                  <span class="field-row">
                    <input v-model="apiKeyInput" type="password" autocomplete="off" placeholder="留空表示不鉴权" />
                    <button class="ghost-btn" type="button" @click="applyApiKey">保存</button>
                  </span>
                </label>

                <p class="settings-note">
                  页面通过 Vite 代理访问 <code>/api</code> 与 <code>/media</code>；服务需先启动，否则会提示“服务未连接”。
                </p>
              </div>
            </section>
          </div>
        </div>
      </aside>
    </div>

    <audio
      ref="audioEl"
      class="reply-audio"
      :src="replyAudio || undefined"
      preload="auto"
      @play="onAudioPlay"
      @pause="onAudioPause"
      @ended="onAudioEnded"
      @timeupdate="onAudioTimeUpdate"
      @loadedmetadata="onAudioLoaded"
      @error="onAudioError"
    ></audio>

    <div class="toast-stack">
      <TransitionGroup name="toast">
        <div v-for="toast in toasts" :key="toast.id" class="toast" :class="toast.type" role="status">
          <span class="toast-message">{{ toast.message }}</span>
          <button v-if="toast.action" class="toast-action" type="button" @click="runToastAction(toast)">
            {{ toast.action }}
          </button>
          <button class="toast-close" type="button" aria-label="关闭提示" @click="dismissToast(toast.id)">×</button>
        </div>
      </TransitionGroup>
    </div>
  </main>
</template>

<style scoped>
.layout {
  display: flex;
  flex: 1;
  gap: 16px;
  align-items: stretch;
  min-height: 0;
}

.main-column {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  min-height: 0;
}

.main-column > .mini-player,
.main-column > .composer,
.main-column > .level-bar,
.main-column > .status-area {
  flex: none;
}

/* ------------------------------------------------------------ 右侧抽屉 */
.drawer {
  display: flex;
  flex: none;
  align-self: stretch;
  height: auto;
  max-height: none;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: var(--card);
  box-shadow: 0 12px 32px rgba(76, 66, 150, 0.1);
  overflow: hidden;
  transition: width 0.28s cubic-bezier(0.22, 0.61, 0.36, 1);
  width: 54px;
}

.drawer.open {
  width: min(400px, 40vw);
}

.drawer-rail {
  display: flex;
  flex: none;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  width: 54px;
  padding: 14px 0 18px;
  border: 0;
  border-right: 1px dashed rgba(124, 108, 255, 0.28);
  background: linear-gradient(180deg, #faf8ff 0%, #f2edff 52%, #faf8ff 100%);
  color: var(--primary-dark);
  cursor: pointer;
  transition: background 0.2s ease;
}

.drawer-rail:hover {
  background: linear-gradient(180deg, #f4f0ff 0%, #e9e2ff 52%, #f4f0ff 100%);
}

.rail-chevron-wrap {
  display: grid;
  flex: none;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: #fff;
  color: var(--primary);
  box-shadow: 0 2px 8px rgba(108, 92, 231, 0.2);
}

.rail-chevron {
  width: 15px;
  height: 15px;
  transition: transform 0.28s ease;
}

.drawer.open .rail-chevron {
  transform: rotate(180deg);
}

.rail-icon {
  flex: none;
  width: 18px;
  height: 18px;
  opacity: 0.75;
}

.rail-label {
  writing-mode: vertical-rl;
  letter-spacing: 0.3em;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--primary-dark);
}

.rail-hint {
  writing-mode: vertical-rl;
  letter-spacing: 0.12em;
  font-size: 10px;
  color: var(--muted);
}

.drawer.open .rail-hint {
  opacity: 0;
}

.drawer-panel {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
}

.drawer-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 16px 12px;
  border-bottom: 1px solid var(--line);
}

.drawer-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.drawer-subtitle {
  margin: 3px 0 0;
  color: var(--muted);
  font-size: 11px;
}

.drawer-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 14px;
  padding: 16px;
  overflow-y: auto;
}

/* 抽屉关着也常驻、可操作的播放条 */
.mini-player {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
}

.mini-play {
  display: grid;
  flex: none;
  place-items: center;
  width: 36px;
  height: 36px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--primary);
  color: #fff;
  cursor: pointer;
  box-shadow: 0 4px 10px rgba(108, 92, 231, 0.26);
}

.mini-play svg {
  width: 15px;
  height: 15px;
}

.mini-range {
  flex: 1;
  min-width: 0;
  height: 4px;
  accent-color: var(--primary);
  cursor: pointer;
}

.mini-time {
  flex: none;
  color: var(--muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.mini-download {
  flex: none;
  color: var(--text-secondary);
}

.mini-download svg {
  width: 17px;
  height: 17px;
}

.reply-audio {
  display: none;
}

.send-btn.stop {
  background: #3b4252;
  box-shadow: 0 4px 12px rgba(59, 66, 82, 0.26);
}

.send-btn.stop:hover {
  background: #2b303c;
}

@media (max-width: 900px) {
  .page {
    height: auto;
    min-height: 100vh;
    overflow: visible;
  }

  .layout {
    flex-direction: column;
    flex: none;
  }

  .chat-panel {
    flex: none;
  }

  .drawer {
    position: static;
    width: 100% !important;
    height: auto;
    max-height: none;
    flex-direction: column;
  }

  .drawer-rail {
    flex-direction: row;
    width: 100%;
    padding: 10px 14px;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .rail-chevron-wrap {
    width: 24px;
    height: 24px;
  }

  .rail-label {
    writing-mode: horizontal-tb;
    letter-spacing: 0.12em;
  }

  .rail-hint {
    display: none;
  }

  .drawer-panel {
    width: 100%;
  }
}
</style>
