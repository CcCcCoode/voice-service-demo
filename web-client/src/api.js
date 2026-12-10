/**
 * 前端 API 封装：对接独立部署的「语音问答服务」（默认 http://127.0.0.1:8020）。
 *
 * 页面只有一个入口：文字或语音提问，服务端完成 ASR → 大模型问答 → TTS，
 * 返回回答文本与合成语音。开发环境由 Vite 把 /api 与 /media 代理到 8020；
 * 生产部署时用 Nginx 做同样的反向代理即可，页面与接口保持同源。
 *
 * 不再有任何 Mock 数据：服务未启动时直接报错，由界面提示用户先启动服务。
 */

const API_BASE = '/api/v1'
const API_KEY_STORAGE = 'xz_api_key'
const REQUEST_TIMEOUT_MS = 180000

const SERVICE_DOWN_MESSAGE =
  '无法连接语音问答服务（127.0.0.1:8020）。请先运行 services\\voice-qa-service\\scripts\\start.ps1 启动服务，再刷新页面。'

let apiKey = readStoredApiKey()

function readStoredApiKey() {
  try {
    return window.localStorage.getItem(API_KEY_STORAGE) || ''
  } catch {
    return ''
  }
}

/** 服务启用 API_KEY 鉴权时，页面填写的密钥会随之发送。 */
export function setApiKey(value) {
  apiKey = (value || '').trim()
  try {
    if (apiKey) window.localStorage.setItem(API_KEY_STORAGE, apiKey)
    else window.localStorage.removeItem(API_KEY_STORAGE)
  } catch {
    // 隐私模式下忽略
  }
}

export function getApiKey() {
  return apiKey
}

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
 * 把服务端返回的绝对音频地址（http://127.0.0.1:8020/media/x.mp3）转成同源相对路径，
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
  const headers = { ...(fetchOptions.headers || {}) }
  if (apiKey) headers['X-API-Key'] = apiKey
  if (!(fetchOptions.body instanceof FormData) && fetchOptions.body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }

  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)

  try {
    let response
    try {
      response = await fetch(`${API_BASE}${path}`, { ...fetchOptions, headers, signal: controller.signal })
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

      const detail = payload?.error?.message || (typeof payload?.detail === 'string' ? payload.detail : '')
      const error = new Error(detail || `语音问答服务返回异常（HTTP ${response.status}）`)
      error.code = payload?.error?.code || 'HTTP_ERROR'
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

/* ------------------------------------------------------------ 服务状态 */

export async function getHealth() {
  return request('/health', { timeoutMs: 20000 })
}

/* ------------------------------------------------------------ 会话历史 */

/** 查询服务端会话；会话不存在或已过期时返回 null（不视为错误）。 */
export async function getSession(sessionId) {
  try {
    return await request(`/sessions/${encodeURIComponent(sessionId)}`, { timeoutMs: 15000 })
  } catch (error) {
    if (error.status === 404) return null
    throw error
  }
}

export async function deleteSession(sessionId) {
  try {
    return await request(`/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
      timeoutMs: 15000,
    })
  } catch (error) {
    if (error.status === 404) return { ok: false, session_id: sessionId, deleted: false }
    throw error
  }
}

/* ------------------------------------------------------------ 问答 */

/**
 * 文本问答：POST /api/v1/ask
 * wantAudio=true 时服务端同时合成语音，返回 audio.url。
 */
export async function askText({ text, sessionId, wantAudio = true, voice = null }) {
  const payload = await request('/ask', {
    method: 'POST',
    body: JSON.stringify({
      text,
      session_id: sessionId || null,
      want_audio: wantAudio,
      voice: voice || null,
    }),
  })

  return {
    sessionId: payload.session_id,
    answer: {
      text: payload.answer?.text || '',
      provider: payload.answer?.provider || '',
      model: payload.answer?.model || '',
      degraded: Boolean(payload.answer?.degraded),
      fallbackReason: payload.answer?.fallback_reason || '',
      turnIndex: Number(payload.answer?.turn_index) || 0,
    },
    audioUrl: normalizeAudioUrl(payload.audio?.url || ''),
    timings: {
      llm_ms: Number(payload.timings?.llm_ms) || 0,
      tts_ms: Number(payload.timings?.tts_ms) || 0,
      total_ms: Number(payload.timings?.total_ms) || 0,
    },
  }
}

/**
 * 语音问答：POST /api/v1/ask/voice
 * 上传一句话音频，服务端完成 ASR（SenseVoiceSmall）→ 大模型问答 → TTS。
 */
export async function askVoice({ blob, sessionId, wantAudio = true, filename = '', voice = null }) {
  const form = new FormData()
  form.append('file', blob, filename || `recording.${extensionFor(blob.type)}`)
  if (sessionId) form.append('session_id', sessionId)
  form.append('want_audio', wantAudio ? 'true' : 'false')
  if (voice) form.append('voice', voice)

  const payload = await request('/ask/voice', { method: 'POST', body: form })

  return {
    sessionId: payload.session_id,
    asr: {
      text: payload.asr?.text || '',
      language: payload.asr?.language || '',
      emotion: payload.asr?.emotion || '',
      latencyMs: Number(payload.asr?.latency_ms) || 0,
    },
    answer: {
      text: payload.answer?.text || '',
      provider: payload.answer?.provider || '',
      model: payload.answer?.model || '',
      degraded: Boolean(payload.answer?.degraded),
      fallbackReason: payload.answer?.fallback_reason || '',
      turnIndex: Number(payload.answer?.turn_index) || 0,
    },
    audioUrl: normalizeAudioUrl(payload.audio?.url || ''),
    timings: {
      asr_ms: Number(payload.timings?.asr_ms) || 0,
      llm_ms: Number(payload.timings?.llm_ms) || 0,
      tts_ms: Number(payload.timings?.tts_ms) || 0,
      total_ms: Number(payload.timings?.total_ms) || 0,
    },
  }
}

export { createId }
