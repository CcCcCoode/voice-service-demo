<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import ChatHistory from './components/ChatHistory.vue'
import ReplyPanel from './components/ReplyPanel.vue'
import StatusBar from './components/StatusBar.vue'
import {
  askText,
  askVoice,
  createId,
  deleteSession,
  getApiKey,
  getHealth,
  getSession,
  setApiKey,
} from './api'
import { useRecorder } from './useRecorder'

const SESSION_KEY = 'xz_session_id'
const TAP_LOCK_MS = 260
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
const historyLoading = ref(false)
const status = ref({ kind: 'idle', text: '正在连接服务…', detail: '' })
const replyAudio = ref('')
const autoPlayReply = ref(false)
const lastTimings = ref(null)
const toasts = ref([])
const mode = ref('hold')
const apiKeyInput = ref(getApiKey())

let toastSeq = 0
let pressActive = false
let pressStartedAt = 0
const lastRecording = ref(null)
const lastText = ref('')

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
const modeLabel = computed(() => {
  if (!health.value) return '未连接'
  const llm = health.value.llm || {}
  return llm.api_key_configured ? `${llm.provider} · ${llm.model}` : '规则引擎兜底'
})
const providersLabel = computed(() => {
  const asr = health.value?.asr || {}
  const tts = health.value?.tts || {}
  return `ASR ${asr.model || 'SenseVoiceSmall'} · TTS ${tts.voice || '-'}`
})
const asrLabel = computed(() => {
  const asr = health.value?.asr
  if (!asr) return '-'
  return `${asr.model || 'SenseVoiceSmall'} · ${asr.ready ? '就绪' : '加载中'}`
})
const llmLabel = computed(() => {
  const llm = health.value?.llm
  if (!llm) return '-'
  return `${llm.provider} · ${llm.model}`
})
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
  if (busy.value) return '正在生成回答，请稍候…'
  if (isRecording.value) {
    return mode.value === 'locked' ? '已锁定录音，再次点击麦克风结束并发送；按 Esc 取消。' : '正在录音，松开后发送。'
  }
  return 'Enter 发送 · Shift+Enter 换行 · 可按住麦克风说话（最长 60 秒）。'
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

function persistSession(id) {
  sessionId.value = id
  try {
    window.localStorage.setItem(SESSION_KEY, id)
  } catch {
    // 隐私模式下忽略
  }
}

/* --------------------------------------------------------------- 服务状态 */
async function refreshHealth() {
  try {
    const payload = await getHealth()
    health.value = payload
    setStatus(
      'idle',
      '服务已连接',
      payload.llm?.api_key_configured ? `LLM ${payload.llm.model}` : '未配置 LLM Key，回答由规则引擎兜底',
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
  const previous = sessionId.value
  try {
    await deleteSession(previous)
  } catch {
    // 服务端会话已过期时忽略，继续新建
  }
  persistSession(createId())
  messages.value = []
  replyAudio.value = ''
  autoPlayReply.value = false
  lastTimings.value = null
  lastRecording.value = null
  lastText.value = ''
  draft.value = ''
  mode.value = 'hold'
  setStatus('idle', '已开启新对话', '')
  pushToast('已开启新对话。')
}

/* --------------------------------------------------------------- 文本问答 */
async function sendText() {
  const text = draft.value.trim()
  if (!text || busy.value || isRecording.value) return
  draft.value = ''
  lastText.value = text
  messages.value = [...messages.value, makeMessage('user', text)]
  busy.value = true
  setStatus('processing', '正在生成回答', voiceEnabled.value ? '大模型回答 → 语音合成' : '大模型回答')

  try {
    const response = await askText({
      text,
      sessionId: sessionId.value,
      wantAudio: voiceEnabled.value,
    })
    applyAnswer(response, {})
    setStatus('idle', '准备就绪', '')
  } catch (error) {
    messages.value = messages.value.slice(0, -1)
    draft.value = text
    failWithRetry(error, 'text')
  } finally {
    busy.value = false
  }
}

/* --------------------------------------------------------------- 语音问答 */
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
        setStatus('recording', '已锁定录音', '再次点击麦克风结束并发送')
      } else {
        await finishRecording()
      }
      return
    }
    setStatus('recording', '正在录音…', '松开后自动发送')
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
    setStatus('recording', '已锁定录音', '再次点击麦克风结束并发送')
    return
  }
  finishRecording()
}

async function finishRecording() {
  mode.value = 'hold'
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

async function submitRecording(result) {
  if (!result?.blob) return
  const seconds = (result.durationMs || 0) / 1000
  if (seconds < MIN_AUDIO_SECONDS) {
    setStatus('error', '录音太短', '请按住麦克风说完整一句话')
    pushToast(`录音太短（${seconds.toFixed(1)} 秒），请按住麦克风说完整一句话。`, { type: 'warn' })
    return
  }

  lastRecording.value = result
  const optimisticId = `local-${createId()}`
  messages.value = [
    ...messages.value,
    { id: optimisticId, role: 'user', text: '（正在识别语音…）', pending: true, created_at: new Date().toISOString() },
  ]
  busy.value = true
  setStatus('processing', '正在处理语音', '语音识别 → 大模型回答 → 语音合成')

  try {
    const response = await askVoice({
      blob: result.blob,
      sessionId: sessionId.value,
      wantAudio: voiceEnabled.value,
      filename: `recording.${(result.blob.type || '').includes('ogg') ? 'ogg' : 'webm'}`,
    })

    const asrText = response.asr?.text || '（未识别到内容）'
    messages.value = messages.value.map((message) =>
      message.id === optimisticId
        ? { ...message, text: asrText, pending: false, timings: { asr_ms: response.timings?.asr_ms || 0 } }
        : message,
    )
    applyAnswer(response, {})
    setStatus('idle', '准备就绪', '')
  } catch (error) {
    messages.value = messages.value.filter((message) => message.id !== optimisticId)
    failWithRetry(error, 'voice')
  } finally {
    busy.value = false
  }
}

/* --------------------------------------------------------------- 统一处理 */
function applyAnswer(response, extraTimings) {
  if (response.sessionId) persistSession(response.sessionId)

  const timings = { ...(response.timings || {}), ...extraTimings }
  lastTimings.value = timings

  const assistant = makeMessage('assistant', response.answer?.text || '（服务端没有返回回答）', {
    timings,
    audio_url: response.audioUrl || '',
    provider: response.answer?.provider || '',
    model: response.answer?.model || '',
  })
  messages.value = [...messages.value, assistant]

  if (response.audioUrl) {
    replyAudio.value = response.audioUrl
    autoPlayReply.value = true
  } else {
    replyAudio.value = ''
    autoPlayReply.value = false
  }

  if (response.answer?.degraded) {
    pushToast(`当前为规则引擎兜底回答：${response.answer.fallbackReason || '大模型调用失败'}`, {
      type: 'warn',
      timeout: 8000,
    })
  }
}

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

/* --------------------------------------------------------------- 播放控制 */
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
  pushToast('浏览器拦截了自动播放，请点击右侧「语音回复」里的播放按钮。', { type: 'warn' })
}

function onReplyError() {
  pushToast('语音播放失败，可以点击重新播放或重试本次对话。', { type: 'error' })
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
  await Promise.all([refreshHealth(), loadHistory()])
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
      <div class="title-wrap">
        <h1 class="page-title">智能语音问答助手</h1>
        <span v-if="versionLabel" class="version-badge">{{ versionLabel }}</span>
      </div>
      <div class="header-status">
        <span class="status-chip">{{ modeLabel }}</span>
        <span class="status-chip" :class="{ 'error-chip': !health }">{{ health ? '服务正常' : '服务未连接' }}</span>
      </div>
    </header>

    <p class="page-subtitle">
      输入文字或按住麦克风提问，服务端完成语音识别 → 大模型问答 → 语音合成，回答与语音都来自本地部署的独立问答服务。
    </p>

    <div class="layout">
      <div class="main-column">
        <ChatHistory
          :messages="messages"
          :loading="historyLoading"
          :busy="busy"
          @new="startNewSession"
          @replay="replayMessage"
        />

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
              :disabled="busy || !supported"
              :aria-label="isRecording ? '结束录音' : '按住说话'"
              @pointerdown.prevent="onRecordPress"
              @contextmenu.prevent
            >
              <span class="mic-dot" aria-hidden="true"></span>
              <span class="mic-text">{{ isRecording ? elapsedLabel : '按住说话' }}</span>
            </button>
            <button class="send-btn" type="submit" :disabled="busy || !draft.trim()">
              {{ busy ? '处理中…' : '发送' }}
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

        <StatusBar
          :status="status"
          :mode-label="modeLabel"
          :providers="providersLabel"
          :timings="lastTimings"
          :health="health"
        />
      </div>

      <div class="side-column">
        <ReplyPanel
          :audio-url="replyAudio"
          :autoplay="autoPlayReply"
          @playing="onReplyPlaying"
          @blocked="onReplyBlocked"
          @ended="onReplyEnded"
          @error="onReplyError"
        />

        <section class="panel settings-panel">
          <header class="panel-header">
            <span class="panel-tag">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z" />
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
