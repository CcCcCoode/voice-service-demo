import { computed, onBeforeUnmount, ref } from 'vue'

/**
 * 麦克风录音组合式函数：设备枚举、点击开始/结束、实时电平、自动停止、取消。
 * 组件卸载时自动释放麦克风与定时器。
 */
export function useRecorder(options = {}) {
  const getMaxSeconds = () => {
    const value = typeof options.maxSeconds === 'function' ? options.maxSeconds() : options.maxSeconds
    return Math.max(5, Number(value) || 60)
  }

  const devices = ref([])
  const selectedDeviceId = ref(window.localStorage.getItem('xz_device_id') || '')
  const isRecording = ref(false)
  const level = ref(0)
  const elapsedMs = ref(0)
  const error = ref('')

  let stream = null
  let recorder = null
  let chunks = []
  let audioContext = null
  let analyser = null
  let sourceNode = null
  let rafId = 0
  let tickTimer = 0
  let autoStopTimer = 0
  let startedAt = 0
  let stopResolve = null
  let cancelled = false

  const supported = computed(
    () =>
      Boolean(window.isSecureContext) &&
      Boolean(navigator.mediaDevices?.getUserMedia) &&
      Boolean(window.MediaRecorder),
  )

  function pickMimeType() {
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
    return candidates.find((type) => window.MediaRecorder.isTypeSupported(type)) || ''
  }

  async function refreshDevices() {
    if (!navigator.mediaDevices?.enumerateDevices) return
    try {
      const list = await navigator.mediaDevices.enumerateDevices()
      const inputs = list
        .filter((item) => item.kind === 'audioinput')
        .map((item, index) => ({
          deviceId: item.deviceId,
          label: item.label || `麦克风 ${index + 1}`,
        }))
      devices.value = inputs
      if (selectedDeviceId.value && !inputs.some((item) => item.deviceId === selectedDeviceId.value)) {
        setDevice('')
      }
    } catch {
      // 枚举失败不影响录制，继续使用系统默认设备
    }
  }

  function setDevice(deviceId) {
    selectedDeviceId.value = deviceId || ''
    window.localStorage.setItem('xz_device_id', selectedDeviceId.value)
  }

  function friendlyMediaError(err) {
    const name = err?.name || ''
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      return new Error('麦克风权限被拒绝。请在浏览器地址栏允许麦克风权限（需 localhost 或 HTTPS 访问）。')
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      return new Error('没有检测到麦克风设备，请连接麦克风后重试。')
    }
    if (name === 'NotReadableError' || name === 'TrackStartError') {
      return new Error('麦克风被其他程序占用，请关闭占用程序后重试。')
    }
    if (name === 'OverconstrainedError') {
      return new Error('所选麦克风不可用，请重新选择设备。')
    }
    return new Error(err?.message ? `无法访问麦克风：${err.message}` : '无法访问麦克风，请检查浏览器权限设置。')
  }

  async function ensureStream() {
    if (stream && stream.active && stream.getAudioTracks().some((track) => track.readyState === 'live')) {
      return stream
    }
    if (!window.isSecureContext) {
      throw new Error('当前页面不是安全上下文，浏览器禁止录音。请使用 http://localhost 或 HTTPS 访问。')
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      throw new Error('当前浏览器不支持录音，请使用最新版 Chrome 或 Edge。')
    }

    const constraints = { audio: { echoCancellation: true, noiseSuppression: true }, video: false }
    if (selectedDeviceId.value) constraints.audio.deviceId = { exact: selectedDeviceId.value }

    try {
      stream = await navigator.mediaDevices.getUserMedia(constraints)
    } catch (err) {
      if (err?.name === 'OverconstrainedError' && selectedDeviceId.value) {
        setDevice('')
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
          video: false,
        })
      } else {
        throw friendlyMediaError(err)
      }
    }
    await refreshDevices()
    return stream
  }

  function startMeter(mediaStream) {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext
      if (!AudioCtx) return
      audioContext = new AudioCtx()
      analyser = audioContext.createAnalyser()
      analyser.fftSize = 512
      analyser.smoothingTimeConstant = 0.55
      sourceNode = audioContext.createMediaStreamSource(mediaStream)
      sourceNode.connect(analyser)

      const data = new Uint8Array(analyser.fftSize)
      const loop = () => {
        if (!isRecording.value) {
          rafId = 0
          return
        }
        analyser.getByteTimeDomainData(data)
        let sum = 0
        for (let index = 0; index < data.length; index += 1) {
          const value = (data[index] - 128) / 128
          sum += value * value
        }
        const rms = Math.sqrt(sum / data.length)
        level.value = Math.min(1, rms * 7)
        rafId = window.requestAnimationFrame(loop)
      }
      loop()
    } catch {
      // 电平动画不可用不影响录音本身
    }
  }

  function stopMeter() {
    if (rafId) {
      window.cancelAnimationFrame(rafId)
      rafId = 0
    }
    try {
      sourceNode?.disconnect()
    } catch {
      // ignore
    }
    sourceNode = null
    analyser = null
    if (audioContext) {
      const context = audioContext
      audioContext = null
      if (context.state !== 'closed') context.close().catch(() => {})
    }
    level.value = 0
  }

  function clearTimers() {
    if (tickTimer) {
      window.clearInterval(tickTimer)
      tickTimer = 0
    }
    if (autoStopTimer) {
      window.clearTimeout(autoStopTimer)
      autoStopTimer = 0
    }
  }

  function releaseStream() {
    if (!stream) return
    stream.getTracks().forEach((track) => track.stop())
    stream = null
  }

  function finalize() {
    clearTimers()
    isRecording.value = false
    stopMeter()
    const durationMs = startedAt ? performance.now() - startedAt : 0
    const mimeType = recorder?.mimeType || 'audio/webm'
    const blob = cancelled ? null : new Blob(chunks, { type: mimeType })
    chunks = []
    recorder = null
    releaseStream()

    const resolve = stopResolve
    stopResolve = null
    if (resolve) {
      resolve(blob && blob.size > 0 ? { blob, durationMs, mimeType } : null)
    }
  }

  async function start() {
    if (isRecording.value) return null
    error.value = ''
    const mediaStream = await ensureStream()
    const mimeType = pickMimeType()
    chunks = []
    cancelled = false
    recorder = mimeType ? new MediaRecorder(mediaStream, { mimeType }) : new MediaRecorder(mediaStream)
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) chunks.push(event.data)
    }
    recorder.onstop = finalize
    recorder.onerror = () => {
      error.value = '录音过程出错，请重试。'
      try {
        recorder.stop()
      } catch {
        finalize()
      }
    }
    recorder.start(200)

    startedAt = performance.now()
    elapsedMs.value = 0
    isRecording.value = true
    startMeter(mediaStream)

    tickTimer = window.setInterval(() => {
      elapsedMs.value = performance.now() - startedAt
    }, 100)

    const maxMs = getMaxSeconds() * 1000
    autoStopTimer = window.setTimeout(async () => {
      const result = await stop()
      if (typeof options.onAutoStop === 'function') {
        try {
          await options.onAutoStop(result)
        } catch {
          // 自动停止后的处理失败由调用方提示，不在此处吞掉错误
        }
      }
    }, maxMs)

    return { maxMs }
  }

  function stop() {
    if (!isRecording.value || !recorder) return Promise.resolve(null)
    return new Promise((resolve) => {
      stopResolve = resolve
      try {
        recorder.stop()
      } catch {
        finalize()
      }
    })
  }

  function cancel() {
    if (!isRecording.value || !recorder) return
    cancelled = true
    try {
      recorder.stop()
    } catch {
      finalize()
    }
  }

  async function init() {
    await refreshDevices()
    navigator.mediaDevices?.addEventListener?.('devicechange', refreshDevices)
  }

  onBeforeUnmount(() => {
    navigator.mediaDevices?.removeEventListener?.('devicechange', refreshDevices)
    clearTimers()
    stopMeter()
    if (recorder && isRecording.value) {
      try {
        recorder.stop()
      } catch {
        // ignore
      }
    }
    const resolve = stopResolve
    stopResolve = null
    if (resolve) resolve(null)
    releaseStream()
  })

  return {
    supported,
    devices,
    selectedDeviceId,
    isRecording,
    level,
    elapsedMs,
    error,
    init,
    start,
    stop,
    cancel,
    setDevice,
    refreshDevices,
  }
}
