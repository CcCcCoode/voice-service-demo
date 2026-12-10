/**
 * 前端 API 封装：对接独立部署的「语音问答服务」（默认 http://127.0.0.1:8020）。
 *
 * 页面只有一个入口：文字或语音提问。语音会先调用 /asr 得到文本，再与文字走同一个
 * 流式问答接口 /ask/stream（SSE），逐字显示回答；回答结束后服务端合成语音。
 * 开发环境由 Vite 把 /api 与 /media 代理到 8020；生产部署时用 Nginx 做同样的反向代理即可。
 *
 * 没有任何 Mock 数据：服务未启动时直接报错，由界面提示用户先启动服务。
 */

const API_BASE = '/api/v1'
const API_KEY_STORAGE = 'xz_api_key'
const REQUEST_TIMEOUT_MS = 180000
const STREAM_TIMEOUT_MS = 180000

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

function authHeaders(extra = {}) {
  const headers = { ...extra }
  if (apiKey) headers['X-API-Key'] = apiKey
  return headers
}

async function request(path, options = {}) {
  const { timeoutMs = REQUEST_TIMEOUT_MS, ...fetchOptions } = options
  const headers = authHeaders(fetchOptions.headers || {})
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

/* ------------------------------------------------------------ 语音识别 */

/**
 * 语音识别：POST /api/v1/asr（multipart 上传一段录音，返回识别文本）。
 * 识别结果交给 askStream，与文字提问共用同一条流式问答链路。
 */
export async function transcribe({ blob, filename = '', language = 'auto' }) {
  const form = new FormData()
  form.append('file', blob, filename || `recording.${extensionFor(blob.type)}`)
  form.append('language', language)

  const payload = await request('/asr', { method: 'POST', body: form })

  return {
    text: payload.text || '',
    language: payload.language || '',
    emotion: payload.emotion || '',
    latencyMs: Number(payload.asr_latency_ms) || 0,
  }
}

/* ------------------------------------------------------------ 流式问答 */

/**
 * 解析 SSE 事件帧：形如 "event: delta\ndata: {...}\n\n"。
 */
function parseEventFrame(frame) {
  let event = 'message'
  const dataLines = []
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
  }
  if (!dataLines.length) return null
  try {
    return { event, data: JSON.parse(dataLines.join('\n')) }
  } catch {
    return null
  }
}

/**
 * 流式问答：POST /api/v1/ask/stream（SSE）。
 *
 * 服务端事件：
 * - start  {session_id, turn_index}
 * - delta  {text}         逐字增量
 * - audio  {url, ...}     回答结束后合成的语音
 * - done   {text, timings, ...}
 * - error  {code, message}
 *
 * @param {object} options
 * @param {string} options.text 提问文本
 * @param {string|null} [options.sessionId]
 * @param {boolean} [options.wantAudio]
 * @param {(delta: string) => void} [options.onDelta]
 * @param {(audio: object) => void} [options.onAudio]
 * @param {(start: object) => void} [options.onStart]
 * @param {AbortSignal} [options.signal] 用户取消时中断请求
 */
export async function askStream({
  text,
  sessionId = null,
  wantAudio = true,
  voice = null,
  onDelta,
  onAudio,
  onStart,
  signal,
}) {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), STREAM_TIMEOUT_MS)
  const onAbort = () => controller.abort()
  signal?.addEventListener('abort', onAbort, { once: true })

  let response
  try {
    response = await fetch(`${API_BASE}/ask/stream`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json', Accept: 'text/event-stream' }),
      body: JSON.stringify({
        text,
        session_id: sessionId || null,
        want_audio: wantAudio,
        voice: voice || null,
      }),
      signal: controller.signal,
    })
  } catch (error) {
    window.clearTimeout(timer)
    signal?.removeEventListener('abort', onAbort)
    throw serviceDownError(error)
  }

  if (!response.ok || !response.body) {
    window.clearTimeout(timer)
    signal?.removeEventListener('abort', onAbort)
    const contentType = response.headers.get('content-type') || ''
    const payload = contentType.includes('application/json') ? await response.json() : null
    const error = new Error(payload?.error?.message || `语音问答服务返回异常（HTTP ${response.status}）`)
    error.code = payload?.error?.code || 'HTTP_ERROR'
    error.status = response.status
    throw error
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let donePayload = null
  let streamError = null
  let answerText = ''

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      let boundary = buffer.indexOf('\n\n')
      while (boundary >= 0) {
        const frame = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        boundary = buffer.indexOf('\n\n')
        const parsed = parseEventFrame(frame)
        if (!parsed) continue

        if (parsed.event === 'start') {
          onStart?.(parsed.data)
        } else if (parsed.event === 'delta') {
          const piece = parsed.data?.text || ''
          answerText += piece
          onDelta?.(piece)
        } else if (parsed.event === 'audio') {
          onAudio?.({
            url: normalizeAudioUrl(parsed.data?.url || ''),
            voice: parsed.data?.voice || '',
            sizeBytes: Number(parsed.data?.size_bytes) || 0,
            latencyMs: Number(parsed.data?.latency_ms) || 0,
          })
        } else if (parsed.event === 'done') {
          donePayload = parsed.data
        } else if (parsed.event === 'error') {
          streamError = parsed.data
        }
      }
    }
  } catch (error) {
    if (error.name === 'AbortError') {
      const aborted = new Error('已取消本次请求。')
      aborted.code = 'ABORTED'
      throw aborted
    }
    throw serviceDownError(error)
  } finally {
    window.clearTimeout(timer)
    signal?.removeEventListener('abort', onAbort)
  }

  if (streamError) {
    const error = new Error(streamError.message || '生成回答失败，请重试。')
    error.code = streamError.code || 'STREAM_ERROR'
    throw error
  }

  const timings = donePayload?.timings || {}
  return {
    sessionId: donePayload?.session_id || sessionId,
    text: donePayload?.text || answerText,
    degraded: Boolean(donePayload?.degraded),
    fallbackReason: donePayload?.fallback_reason || '',
    timings: {
      first_token_ms: Number(timings.first_token_ms) || 0,
      llm_ms: Number(timings.llm_ms) || 0,
      tts_ms: Number(timings.tts_ms) || 0,
      total_ms: Number(timings.total_ms) || 0,
    },
  }
}

export { createId }
