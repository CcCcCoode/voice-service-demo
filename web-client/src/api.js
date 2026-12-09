/**
 * 前端 API 封装：全部请求真实部署的语音对话服务（http://127.0.0.1:8010）。
 *
 * 开发环境下由 Vite 的 server.proxy 把 /api 与 /media 转发到 8010，
 * 因此页面与接口保持同源，不需要开启 CORS；生产部署时用 Nginx 做同样的反向代理即可。
 *
 * 不再有任何 Mock 数据：服务未启动时直接报错，由界面提示用户先启动服务。
 */

const API_BASE = '/api/v1'
const HISTORY_PREFIX = 'xz_history_'
const REQUEST_TIMEOUT_MS = 120000
const HISTORY_LIMIT = 60

const SERVICE_DOWN_MESSAGE =
  '无法连接语音服务（127.0.0.1:8010）。请先运行 services\\voice-dialog-service\\start_services.ps1 启动服务，再刷新页面。'

function createId() {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID()
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

function serviceDownError(cause) {
  const error = new Error(SERVICE_DOWN_MESSAGE)
  error.code = 'SERVICE_DOWN'
  error.cause = cause
  return error
}

function extensionFor(blobType = '') {
  if (blobType.includes('mp4')) return 'm4a'
  if (blobType.includes('ogg')) return 'ogg'
  if (blobType.includes('wav')) return 'wav'
  if (blobType.includes('mpeg')) return 'mp3'
  return 'webm'
}

/**
 * 把后端返回的绝对音频地址（http://127.0.0.1:8010/media/x.mp3）转成同源相对路径，
 * 这样音频与下载链接也走 Vite/Nginx 代理，局域网访问时同样可用。
 */
function normalizeAudioUrl(url) {
  if (!url) return ''
  try {
    const parsed = new URL(url, window.location.origin)
    return `${parsed.pathname}${parsed.search}`
  } catch {
    return url
  }
}

async function request(path, options = {}) {
  const { timeoutMs = REQUEST_TIMEOUT_MS, ...fetchOptions } = options
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)

  try {
    let response
    try {
      response = await fetch(`${API_BASE}${path}`, { ...fetchOptions, signal: controller.signal })
    } catch (error) {
      // fetch 直接抛错：网络不通、服务未启动、代理目标拒绝连接
      throw serviceDownError(error)
    }

    const contentType = response.headers.get('content-type') || ''
    const isJson = contentType.includes('application/json')
    const payload = isJson ? await response.json() : await response.text()

    if (!response.ok) {
      // Vite 代理在后端未启动时返回 500 + HTML，这里统一提示“先启动服务”
      if (response.status >= 500 && !isJson) throw serviceDownError(payload)

      const detail = typeof payload?.detail === 'string' ? payload.detail : ''
      const error = new Error(detail || `语音服务返回异常（HTTP ${response.status}）`)
      error.code = payload?.code || 'HTTP_ERROR'
      error.status = response.status
      throw error
    }

    return payload
  } catch (error) {
    if (error.name === 'AbortError') {
      const timeoutError = new Error('请求超时（语音合成较慢时请稍候重试）。')
      timeoutError.code = 'TIMEOUT'
      throw timeoutError
    }
    throw error
  } finally {
    window.clearTimeout(timer)
  }
}

/* ------------------------------------------------------------ 服务与配置 */

export async function getHealth() {
  return request('/health', { timeoutMs: 15000 })
}

/**
 * 页面展示需要的配置。真实模式没有独立的后端配置接口，
 * 这里用 /health 返回的模块信息推导，避免再维护一套假配置。
 */
export async function getConfig(healthPayload = null) {
  const health = healthPayload || (await getHealth())
  return {
    app_name: '智能语音聊天助手',
    version: '2.0.0',
    language: 'zh',
    max_record_seconds: 60,
    max_upload_mb: 15,
    supported_formats: ['webm', 'ogg', 'wav', 'mp3', 'm4a'],
    mock_mode: false,
    local_mock: false,
    providers: {
      asr: health?.asr?.module || 'FunASR',
      llm: '未接入（回显识别文本）',
      tts: health?.tts?.module || 'EdgeTTS',
    },
  }
}

/* ---------------------------------------------------------------- 会话历史 */

function historyKey(sessionId) {
  return `${HISTORY_PREFIX}${sessionId}`
}

function readHistory(sessionId) {
  try {
    const raw = window.localStorage.getItem(historyKey(sessionId))
    const list = raw ? JSON.parse(raw) : []
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

function writeHistory(sessionId, list) {
  try {
    window.localStorage.setItem(historyKey(sessionId), JSON.stringify(list.slice(-HISTORY_LIMIT)))
  } catch {
    // 隐私模式或容量不足时忽略，不影响当次对话
  }
}

export async function getMessages(sessionId) {
  return readHistory(sessionId)
}

export async function deleteSession(sessionId) {
  try {
    window.localStorage.removeItem(historyKey(sessionId))
  } catch {
    // ignore
  }
  return { session_id: sessionId, deleted: true }
}

/**
 * 上传录音到真实服务：POST /api/v1/voice/chat
 * 服务端完成 ASR（FunASR SenseVoiceSmall）与 TTS（EdgeTTS），返回识别文本、回复文本和合成音频地址。
 */
export async function sendVoice({ blob, sessionId, durationMs, language = 'zh' }) {
  const form = new FormData()
  form.append('file', blob, `recording.${extensionFor(blob.type)}`)
  // reply 留空：由服务端按识别结果生成回复文本（当前为回显，接入 LLM 后自动变成真实对话）
  form.append('reply', '')
  form.append('language', language)

  const payload = await request('/voice/chat', { method: 'POST', body: form })

  const asrText = payload?.asr?.text || ''
  const replyText = payload?.reply?.text || (asrText ? `你说的是：${asrText}` : '')
  const audioUrl = normalizeAudioUrl(payload?.tts?.audio_url || '')
  const timings = {
    asr_ms: Number(payload?.timings?.asr_ms) || 0,
    tts_ms: Number(payload?.timings?.tts_ms) || 0,
    total_ms: Number(payload?.timings?.total_ms) || 0,
  }

  const recordedMs = Number(durationMs) || 0
  const createdAt = new Date().toISOString()
  const userMessage = {
    id: `msg-${createId()}`,
    session_id: sessionId,
    role: 'user',
    text: asrText,
    audio_url: '',
    timings: { asr_ms: timings.asr_ms, duration_ms: recordedMs },
    created_at: createdAt,
  }
  const assistantMessage = {
    id: `msg-${createId()}`,
    session_id: sessionId,
    role: 'assistant',
    text: replyText,
    audio_url: audioUrl,
    timings: { asr_ms: timings.asr_ms, tts_ms: timings.tts_ms, total_ms: timings.total_ms },
    created_at: createdAt,
  }
  writeHistory(sessionId, [...readHistory(sessionId), userMessage, assistantMessage])

  return {
    ok: true,
    request_id: payload?.request_id || '',
    session_id: payload?.session_id || sessionId,
    is_mock: false,
    asr: {
      text: asrText,
      language: payload?.asr?.language || language,
      duration_ms: Math.round((Number(payload?.input?.audio_duration_s) || 0) * 1000) || recordedMs,
    },
    reply: { text: replyText },
    tts: { audio_url: audioUrl, format: payload?.tts?.format || 'mp3' },
    timings,
    warnings: Array.isArray(payload?.warnings) ? payload.warnings : [],
  }
}
