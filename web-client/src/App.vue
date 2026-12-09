<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import ChatHistory from './components/ChatHistory.vue'
import RecordPanel from './components/RecordPanel.vue'
import ReplyPanel from './components/ReplyPanel.vue'
import StatusBar from './components/StatusBar.vue'
import { deleteSession, getConfig, getHealth, getMessages, sendVoice } from './api'
import { useRecorder } from './useRecorder'

const SESSION_KEY = 'xz_session_id'
const DEVICE_KEY = 'xz_device_id'
const TAP_LOCK_MS = 260
const MIN_AUDIO_SECONDS = 0.4

function createId() {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID()
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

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

const config = ref(null)
const health = ref(null)
const sessionId = ref(loadSessionId())
const messages = ref([])
const historyLoading = ref(false)
const busy = ref(false)
const status = ref({ kind: 'idle', text: '准备就绪', detail: '' })
const replyAudio = ref('')
const autoPlayReply = ref(false)
const lastTimings = ref(null)
const toasts = ref([])
const mode = ref('hold')

let toastSeq = 0
let pressActive = false
let pressStartedAt = 0
const lastRecording = ref(null)

const recorder = useRecorder({
  maxSeconds: () => maxSeconds.value,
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

const maxSeconds = computed(() => Number(config.value?.max_record_seconds) || 60)
const maxUploadMb = computed(() => Number(config.value?.max_upload_mb) || 15)

// 页面只对接真实部署的服务，不存在 Mock 模式
const modeLabel = computed(() => '真实模式')
const providersLabel = computed(() => {
  const providers = config.value?.providers || {}
  return `ASR ${providers.asr || '-'} · LLM ${providers.llm || '-'} · TTS ${providers.tts || '-'}`
})

const recordHint = computed(() => {
  if (!supported.value) {
    return '当前环境不支持录音：请用 Chrome/Edge 并通过 http://localhost 或 HTTPS 访问。'
  }
  if (busy.value) return '正在识别并生成回复，请稍候…'
  if (mode.value === 'locked') return '已锁定录音，再次点击「录制」结束并发送；按 Esc 取消。'
  return `按住「录制」说话，松开发送；快速点按可锁定录音（最长 ${maxSeconds.value} 秒，单次上传 ≤ ${maxUploadMb.value}MB）。`
})

const levelWidth = computed(() =>
  isRecording.value ? `${Math.max(4, Math.round(level.value * 100))}%` : undefined,
)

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

/* --------------------------------------------------------------- 录音交互 */
async function onRecordPress() {
  if (busy.value) return
  if (isRecording.value) {
    if (mode.value === 'locked') await finishRecording()
    return
  }
  mode.value = 'hold'
  pressActive = true
  pressStartedAt = performance.now()
  try {
    const started = await startRecording()
    if (!started) return
    if (!pressActive) {
      // 用户在授权/启动过程中已松手
      if (performance.now() - pressStartedAt < TAP_LOCK_MS) {
        mode.value = 'locked'
        setStatus('recording', '已锁定录音', '再次点击「录制」结束并发送')
      } else {
        await finishRecording()
      }
      return
    }
    setStatus('recording', '正在录音…', '松开按钮自动发送')
  } catch (error) {
    pressActive = false
    mode.value = 'hold'
    setStatus('error', '录音失败', error.message)
    pushToast(error.message || '无法开始录音，请检查麦克风权限。', { type: 'error' })
  }
}

function onWindowPointerUp() {
  if (!pressActive) return
  pressActive = false
  if (!isRecording.value) return
  if (mode.value !== 'hold') return
  if (performance.now() - pressStartedAt < TAP_LOCK_MS) {
    mode.value = 'locked'
    setStatus('recording', '已锁定录音', '再次点击「录制」结束并发送')
    return
  }
  finishRecording()
}

async function finishRecording() {
  mode.value = 'hold'
  setStatus('processing', '正在处理语音', '正在上传录音并等待识别结果')
  const result = await stopRecording()
  if (!result) {
    setStatus('error', '没有录到声音', '请检查麦克风后重试')
    pushToast('没有录到声音，请检查麦克风后重试。', { type: 'warn' })
    return
  }
  await submitRecording(result)
}

async function onAutoStopped(result) {
  mode.value = 'hold'
  if (!result) return
  pushToast('录音达到上限，已自动结束。', { type: 'warn' })
  await submitRecording(result)
}

function cancelRecordingSession(reason = '已取消录音') {
  cancelRecording()
  pressActive = false
  mode.value = 'hold'
  setStatus('idle', reason, '')
}

/* --------------------------------------------------------------- 提交与对话 */
async function submitRecording(result) {
  if (!result?.blob) return
  const seconds = (result.durationMs || 0) / 1000
  if (seconds < MIN_AUDIO_SECONDS) {
    setStatus('error', '录音太短', '请按住按钮说完整一句话')
    pushToast(`录音太短（${seconds.toFixed(1)} 秒），请按住按钮说完整一句话。`, { type: 'warn' })
    return
  }

  lastRecording.value = result
  const requestId = createId()
  const optimisticId = `local-${createId()}`
  const userMessage = {
    id: optimisticId,
    role: 'user',
    text: '（正在识别语音…）',
    pending: true,
    created_at: new Date().toISOString(),
  }
  messages.value = [...messages.value, userMessage]
  busy.value = true
  setStatus('processing', '正在处理语音', '语音识别 → 生成回复 → 合成语音')

  try {
    const response = await sendVoice({
      blob: result.blob,
      sessionId: sessionId.value,
      requestId,
      durationMs: result.durationMs,
    })

    const asrText = response.asr?.text || '（未识别到内容）'
    messages.value = messages.value.map((message) =>
      message.id === optimisticId ? { ...message, text: asrText, pending: false } : message,
    )

    if (response.reply?.text) {
      messages.value.push({
        id: `local-${createId()}`,
        role: 'assistant',
        text: response.reply.text,
        created_at: new Date().toISOString(),
        audio_url: response.tts?.audio_url || '',
        timings: response.timings,
      })
    }

    lastTimings.value = response.timings || null
    if (response.tts?.audio_url) {
      autoPlayReply.value = true
      replyAudio.value = response.tts.audio_url
    }

    const warnings = Array.isArray(response.warnings) ? response.warnings : []
    warnings.forEach((warning) => pushToast(warning, { type: 'warn' }))

    setStatus('idle', '准备就绪', '')
  } catch (error) {
    messages.value = messages.value.filter((message) => message.id !== optimisticId)
    setStatus('error', '处理失败', error.message)
    pushToast(error.message || '处理失败，请重试。', {
      type: 'error',
      action: lastRecording.value ? '重试' : '',
      onAction: () => retryLast(),
    })
  } finally {
    busy.value = false
  }
}

async function retryLast() {
  if (busy.value || isRecording.value || !lastRecording.value) return
  await submitRecording(lastRecording.value)
}

/* --------------------------------------------------------------- 会话管理 */
async function loadConfig() {
  try {
    const healthPayload = await getHealth()
    health.value = healthPayload
    config.value = await getConfig(healthPayload)
    const providers = config.value?.providers || {}
    setStatus('idle', '准备就绪', `语音服务已连接：ASR ${providers.asr} · TTS ${providers.tts}`)
  } catch (error) {
    config.value = null
    health.value = null
    setStatus('error', '语音服务未连接', error.message)
    pushToast(error.message || '语音服务连接失败', { type: 'error' })
  }
}

async function loadHistory() {
  historyLoading.value = true
  try {
    const payload = await getMessages(sessionId.value)
    const list = Array.isArray(payload) ? payload : payload?.messages || []
    messages.value = list.map((message) => ({ ...message, timings: message.timings || null }))
    const lastAssistant = [...messages.value]
      .reverse()
      .find((message) => message.role === 'assistant' && message.audio_url)
    if (lastAssistant) {
      // 恢复历史会话时不自动播放旧语音，避免页面一打开就出声
      autoPlayReply.value = false
      replyAudio.value = lastAssistant.audio_url
    }
  } catch (error) {
    if (error.status !== 404) {
      pushToast(`加载历史对话失败：${error.message}`, { type: 'warn' })
    }
  } finally {
    historyLoading.value = false
  }
}

async function startNewSession() {
  if (busy.value || isRecording.value) return
  const previous = sessionId.value
  try {
    if (previous) await deleteSession(previous)
  } catch {
    // 删除失败不阻断新会话：服务端会按新 session_id 重新累积
  }
  sessionId.value = createId()
  window.localStorage.setItem(SESSION_KEY, sessionId.value)
  messages.value = []
  replyAudio.value = ''
  autoPlayReply.value = false
  lastTimings.value = null
  lastRecording.value = null
  mode.value = 'hold'
  setStatus('idle', '准备就绪', '已开启新对话')
  pushToast('已开启新对话。')
}

function replayMessage(message) {
  if (!message?.audio_url) return
  const url = message.audio_url
  autoPlayReply.value = true
  if (replyAudio.value === url) {
    // 同一地址重复点击也要重新播放：先清空再赋值，触发 ReplyPanel 的 watch
    replyAudio.value = ''
    nextTick(() => {
      replyAudio.value = url
    })
  } else {
    replyAudio.value = url
  }
  setStatus('playing', '正在播放语音', '')
}

function onReplyPlaying() {
  setStatus('playing', '正在播放语音', '')
}

function onReplyEnded() {
  setStatus('idle', '准备就绪', '')
}

function onReplyBlocked() {
  pushToast('浏览器拦截了自动播放，请点击「语音回复」里的播放按钮。', { type: 'warn' })
}

function onReplyError() {
  pushToast('语音播放失败，可以点击重新播放或重试本次对话。', { type: 'error' })
}

/* --------------------------------------------------------------- 全局事件 */
function onGlobalKeyDown(event) {
  if (event.key === 'Escape' && isRecording.value) {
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
  window.addEventListener('pointerup', onWindowPointerUp)
  window.addEventListener('pointercancel', onWindowPointerUp)
  window.addEventListener('keydown', onGlobalKeyDown)
  document.addEventListener('visibilitychange', onVisibilityChange)
  if (supported.value) initRecorder()
  await Promise.all([loadConfig(), loadHistory()])
})

onBeforeUnmount(() => {
  window.removeEventListener('pointerup', onWindowPointerUp)
  window.removeEventListener('pointercancel', onWindowPointerUp)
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
      <h1 class="page-title">智能语音聊天助手</h1>
    </header>

    <p class="page-subtitle">点击下方按钮开始录音，松开按钮后系统会自动处理：语音识别 → 服务端回复 → 语音合成。</p>

    <div class="layout">
      <div class="main-column">
        <ChatHistory
          :messages="messages"
          :loading="historyLoading"
          @new="startNewSession"
          @replay="replayMessage"
        />

        <StatusBar
          :status="status"
          :mode-label="modeLabel"
          :providers="providersLabel"
          :timings="lastTimings"
          :health="health"
        />
      </div>

      <div class="side-column">
        <RecordPanel
          :is-recording="isRecording"
          :elapsed-ms="elapsedMs"
          :devices="devices"
          :device-id="selectedDeviceId"
          :disabled="busy || !supported"
          :hint="recordHint"
          @press="onRecordPress"
          @select-device="setDevice"
        />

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

        <ReplyPanel
          :audio-url="replyAudio"
          :autoplay="autoPlayReply"
          @playing="onReplyPlaying"
          @blocked="onReplyBlocked"
          @ended="onReplyEnded"
          @error="onReplyError"
        />
      </div>
    </div>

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
