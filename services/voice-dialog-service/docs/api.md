# 语音服务接口文档（ASR / TTS / 端到端模拟）

| 项 | 值 |
| --- | --- |
| 服务名称 | xiaozhi-esp32-server ASR/TTS REST 验证服务 |
| 服务版本 | 1.0.0 |
| Base URL | `http://127.0.0.1:8010` |
| 数据格式 | 请求：`multipart/form-data` 或 `application/x-www-form-urlencoded`；响应：`application/json`（TTS 返回音频二进制） |
| 字符编码 | UTF-8 |
| 鉴权 | 无（仅监听 `127.0.0.1`，供本机/服务器侧模拟验证使用） |
| 在线文档 | `http://127.0.0.1:8010/docs`（Swagger UI）、`http://127.0.0.1:8010/openapi.json` |
| 实现来源 | 复用 xiaozhi-esp32-server 的 `FunASR(SenseVoiceSmall)` 与 `EdgeTTS`，代码见 `services/voice-dialog-service/voice_service.py` |

## 1. 接口总览

| # | 方法 | 路径 | 说明 | 返回类型 |
| --- | --- | --- | --- | --- |
| 1 | GET | `/api/v1/health` | 健康检查：服务状态、ASR/TTS provider、ffmpeg、Python 版本 | JSON |
| 2 | POST | `/api/v1/asr` | 语音识别（音频 → 文本） | JSON |
| 3 | POST | `/api/v1/tts` | 语音合成（文本 → mp3 音频） | `audio/mpeg` |
| 4 | POST | `/api/v1/voice/chat` | 端到端模拟：音频 → ASR → 文本回复 → TTS | JSON |
| 5 | GET | `/api/v1/metrics` | 指标聚合：调用次数、成功率、延迟分位 | JSON |
| 6 | GET | `/media/{filename}` | 访问已合成的 mp3 文件（由 TTS/voice_chat 返回） | `audio/mpeg` |
| 7 | GET | `/` | 服务信息与接口列表 | JSON |

通用约定：

- 所有 JSON 响应字段固定，不会因调用顺序变化；错误统一为 FastAPI 风格 `{"detail": "<错误描述>"}`，并带相应 HTTP 状态码。
- 音频输入格式：wav / mp3 / m4a / ogg / webm / flac 等常见格式，服务内部用 ffmpeg 转为 16kHz 单声道 16bit PCM 后再送入 ASR。
- ASR 为单实例串行推理（服务内部加锁），并发请求会排队；TTS 走 Edge 在线合成。
- TTS/voice_chat 生成的音频文件保存在原项目 `main/xiaozhi-server/tmp/` 目录，通过 `/media/{filename}` 访问，文件名形如 `tts-rest-20261204-<hex10>.mp3`。

## 2. 接口详情

### 2.1 GET /api/v1/health —— 健康检查

请求参数：无。

响应字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `status` | string | `ok`（就绪）/ `starting`（服务加载中） |
| `uptime_s` | number | 服务已运行秒数 |
| `asr.provider` | string | 固定 `fun_local` |
| `asr.module` | string | ASR 模块名，`FunASR` |
| `asr.model_dir` | string | ASR 模型目录，`models/SenseVoiceSmall` |
| `asr.device` | string | `cpu` |
| `tts.provider` | string | 固定 `edge` |
| `tts.module` | string | TTS 模块名，`EdgeTTS` |
| `tts.voice` | string | 默认音色，`zh-CN-XiaoxiaoNeural` |
| `ffmpeg` | bool | 服务能否发现 ffmpeg（音频转码依赖） |
| `python` | string | 当前 Python 版本，`3.11.5` |
| `time` | string | 服务器时间（ISO 8601，带时区） |

响应示例：

```json
{
  "status": "ok",
  "uptime_s": 31.1,
  "asr": {"provider": "fun_local", "module": "FunASR", "model_dir": "models/SenseVoiceSmall", "device": "cpu"},
  "tts": {"provider": "edge", "module": "EdgeTTS", "voice": "zh-CN-XiaoxiaoNeural"},
  "ffmpeg": true,
  "python": "3.11.5",
  "time": "2026-12-04T18:27:07+08:00"
}
```

```powershell
curl.exe -s http://127.0.0.1:8010/api/v1/health
```

### 2.2 POST /api/v1/asr —— 语音识别

请求参数（`multipart/form-data`）：

| 参数 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `file` | 是 | 文件 | 音频文件：wav/mp3/m4a/ogg/webm/flac 等 |
| `language` | 否 | string | 语言提示，默认 `auto`；可传 `zh`、`en`、`ja`、`ko`、`yue` 等（SenseVoice 以自动识别为主，该参数仅回显与提示） |

响应字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 是否成功，成功为 `true` |
| `text` | string | 识别出的文本 |
| `language` | string | 请求传入的语言提示 |
| `audio_duration_s` | number | 音频时长（秒，保留 3 位小数） |
| `latency_ms` | number | 本次请求总耗时（含 ffmpeg 转码 + 推理，毫秒） |
| `asr_latency_ms` | number | 纯 ASR 推理耗时（毫秒） |
| `model` | string | 模型名，`SenseVoiceSmall` |

响应示例：

```json
{
  "ok": true,
  "text": "开饭时间早上9点至下午5点。",
  "language": "auto",
  "audio_duration_s": 5.616,
  "latency_ms": 948.6,
  "asr_latency_ms": 880.3,
  "model": "SenseVoiceSmall"
}
```

示例请求：

```powershell
curl.exe -s -X POST "http://127.0.0.1:8010/api/v1/asr" `
  -F "file=@C:\Users\IKUN\Desktop\智能语音交互服务（xiaozhi）\xiaozhi-esp32-server\main\xiaozhi-server\models\SenseVoiceSmall\example\zh.mp3" `
  -F "language=auto"
```

错误：音频为空 → 422 `上传的音频为空`；无法解码 → 422 `音频解码失败，请上传 wav/mp3/...`；未识别到文本 → 502 `ASR 识别失败或未识别到文本`。

### 2.3 POST /api/v1/tts —— 语音合成

请求参数（`multipart/form-data` 或 `application/x-www-form-urlencoded`）：

| 参数 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `text` | 是 | string | 待合成文本（UTF-8，中文/英文均可，不能为空） |
| `voice` | 否 | string | 覆盖默认音色，例如 `zh-CN-XiaoxiaoNeural`、`zh-CN-YunxiNeural`；不传或与默认相同时复用已初始化的 TTS 实例 |

响应：`audio/mpeg`（mp3 二进制），响应头：

| 响应头 | 说明 |
| --- | --- |
| `X-Latency-Ms` | 本次合成耗时（毫秒） |
| `X-Audio-Url` | 生成文件的可访问地址，形如 `http://127.0.0.1:8010/media/tts-rest-20261204-xxxxxxxxxx.mp3` |
| `X-Voice` | 实际使用的音色 |
| `Content-Disposition` | `attachment; filename="tts-rest-....mp3"` |

示例请求：

```powershell
curl.exe -s -X POST "http://127.0.0.1:8010/api/v1/tts" `
  -d "text=你好，我是小智，这是语音合成接口验证" `
  -d "voice=zh-CN-XiaoxiaoNeural" `
  -D - -o tts_test.mp3
```

错误：`text` 为空字符串或纯空白 → 422 `text 不能为空`（字段完全缺失时由 FastAPI 返回字段校验错误）；合成异常 → 502 `TTS 合成失败: ...`；未生成文件 → 502 `TTS 未生成音频文件`。

### 2.4 POST /api/v1/voice/chat —— 端到端模拟（语音输入 → 语音输出）

请求参数（`multipart/form-data`）：

| 参数 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `file` | 是 | 文件 | 模拟麦克风输入的音频文件（格式同 ASR） |
| `reply` | 否 | string | 指定回复文本；留空则回复 `你说的是：<识别文本>`（用于在无 LLM 时模拟对话） |
| `language` | 否 | string | 同 ASR，默认 `auto` |

响应字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 成功为 `true` |
| `input.audio_duration_s` | number | 输入音频时长（秒） |
| `asr.text` | string | 识别文本 |
| `asr.language` | string | 语言提示 |
| `asr.latency_ms` | number | ASR 推理耗时（毫秒） |
| `reply.text` | string | 实际使用的回复文本 |
| `tts.audio_url` | string | 合成音频 URL（`/media/...`） |
| `tts.format` | string | `mp3` |
| `tts.size_bytes` | int | 音频文件大小（字节） |
| `tts.latency_ms` | number | TTS 合成耗时（毫秒） |
| `timings.asr_ms` | number | 同 `asr.latency_ms` |
| `timings.tts_ms` | number | 同 `tts.latency_ms` |
| `timings.total_ms` | number | 本次请求端到端总耗时（毫秒） |

响应示例：

```json
{
  "ok": true,
  "input": {"audio_duration_s": 5.616},
  "asr": {"text": "开饭时间早上9点至下午5点。", "language": "auto", "latency_ms": 667.0},
  "reply": {"text": "你好，语音链路验证成功。"},
  "tts": {"audio_url": "http://127.0.0.1:8010/media/tts-rest-20261204-96c5cd8444.mp3", "format": "mp3", "size_bytes": 28224, "latency_ms": 7123.4},
  "timings": {"asr_ms": 667.0, "tts_ms": 7123.4, "total_ms": 7857.0}
}
```

示例请求：

```powershell
curl.exe -s -X POST "http://127.0.0.1:8010/api/v1/voice/chat" `
  -F "file=@.\xiaozhi-esp32-server\main\xiaozhi-server\models\SenseVoiceSmall\example\zh.mp3" `
  -F "reply=你好，语音链路验证成功。"
```

错误：同 ASR/TTS 的错误码。

### 2.5 GET /api/v1/metrics —— 指标聚合

请求参数：无。

响应字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `total_requests` | int | 已记录请求总数（重启服务不重置，追加在 `metrics.jsonl`） |
| `by_endpoint` | object | 按 `asr` / `tts` / `voice_chat` 分组 |
| `by_endpoint.<ep>.count` | int | 调用次数 |
| `by_endpoint.<ep>.ok` | int | 成功次数 |
| `by_endpoint.<ep>.avg_ms` | number | 平均耗时（毫秒） |
| `by_endpoint.<ep>.p50_ms` | number | 中位数耗时 |
| `by_endpoint.<ep>.p95_ms` | number | P95 耗时 |
| `by_endpoint.<ep>.min_ms` / `max_ms` | number | 最小 / 最大耗时 |

响应示例：

```json
{
  "total_requests": 15,
  "by_endpoint": {
    "asr": {"count": 8, "ok": 8, "avg_ms": 849.1, "p50_ms": 840.9, "p95_ms": 948.6, "max_ms": 948.6, "min_ms": 750.7},
    "tts": {"count": 5, "ok": 5, "avg_ms": 7191.4, "p50_ms": 7270.2, "p95_ms": 7430.7, "max_ms": 7430.7, "min_ms": 6959.8},
    "voice_chat": {"count": 2, "ok": 2, "avg_ms": 7842.0, "p50_ms": 7842.0, "p95_ms": 7857.0, "max_ms": 7857.0, "min_ms": 7826.9}
  }
}
```

### 2.6 GET /media/{filename} —— 合成音频访问

请求参数：路径参数 `filename`，例如 `tts-rest-20261204-96c5cd8444.mp3`。返回 `audio/mpeg`。TTS / voice_chat 响应中已给出完整 `audio_url`，可直接播放或下载。

### 2.7 GET / —— 服务信息

```json
{
  "service": "xiaozhi-esp32-server ASR/TTS REST 验证服务",
  "version": "1.0.0",
  "docs": "http://127.0.0.1:8010/docs",
  "endpoints": ["/api/v1/health", "/api/v1/asr", "/api/v1/tts", "/api/v1/voice/chat", "/api/v1/metrics"]
}
```

## 3. 错误码

| HTTP | `detail` 示例 | 场景 |
| --- | --- | --- |
| 422 | `上传的音频为空` | ASR/voice_chat 上传的文件为空 |
| 422 | `音频解码失败，请上传 wav/mp3/m4a/ogg/webm 文件：...` | ffmpeg 解码失败 |
| 422 | `text 不能为空` | TTS 文本为空 |
| 502 | `ASR 识别失败或未识别到文本` | ASR 返回空文本或异常 |
| 502 | `TTS 合成失败: ...` / `TTS 未生成音频文件` | EdgeTTS 调用失败 |
| 500 | 未捕获异常 | 服务内部错误（日志见控制台） |

## 4. 性能参考（2026-12-04 实测，CPU）

| 接口 | 样本 | 成功率 | avg | p50 | p95 | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| `/api/v1/asr` | 中文/英文/日文，5.6~7.2s 音频 | 8/8 | 849.1ms | 840.9ms | 948.6ms | SenseVoiceSmall，CPU |
| `/api/v1/tts` | 短文本 5 次 | 5/5 | 7191.4ms | 7270.2ms | 7430.7ms | 延迟主要来自 EdgeTTS 跨境网络 |
| `/api/v1/voice/chat` | 1 轮 | 2/2 | ~7.84s | — | — | ASR ~0.7s + TTS ~7.1s |

完整原始数据见 `verification_report.json`；指标可通过 `/api/v1/metrics` 实时获取。

## 5. 调用示例（Python，httpx）

```python
import httpx

base = "http://127.0.0.1:8010"

# 健康检查
print(httpx.get(f"{base}/api/v1/health").json())

# ASR
with open("zh.mp3", "rb") as f:
    r = httpx.post(f"{base}/api/v1/asr", files={"file": ("zh.mp3", f, "audio/mpeg")})
print(r.json())

# TTS：直接保存 mp3
r = httpx.post(f"{base}/api/v1/tts", data={"text": "你好，我是小智"})
open("reply.mp3", "wb").write(r.content)
print(r.headers["x-latency-ms"], r.headers["x-audio-url"])
```

## 6. 使用限制与说明

- **鉴权**：无鉴权，仅监听 `127.0.0.1`；如对外开放需自行加反向代理与鉴权。
- **并发**：ASR 为单实例串行（内部锁），高并发需部署多个实例或改为异步调度。
- **TTS 延迟**：EdgeTTS 走微软在线服务，本机实测约 7s（跨境网络），不是本地 CPU 瓶颈；对时延敏感可换本地 TTS。
- **模型**：ASR 使用 `models/SenseVoiceSmall/model.pt`（892.9MB）；首次启动需加载模型（约 20~60s）。
- **短音频**：极短音频（<0.5s）可能识别为空并返回 502。

## 7. 前端联调说明

前端（`web-client/`）只访问同源地址，由 Vite 把 `/api`、`/media` 代理到本服务：

| 前端请求 | 实际转发 | 用途 |
| --- | --- | --- |
| `GET /api/v1/health` | `http://127.0.0.1:8010/api/v1/health` | 连接状态与 Provider 展示 |
| `POST /api/v1/voice/chat` | 同上 | 上传录音 `file`，返回 ASR 文本、回复文本、TTS 音频 |
| `GET /media/{filename}` | 同上 | 播放/下载合成音频（响应中的 `audio_url` 会被前端转成相对路径） |

- 代理配置见 `web-client/vite.config.js`；`npm run dev`（5173，仅绑定 localhost）与 `npm run preview`（4173）都已配置。
- 服务端已开启 CORS（`allow_origins=["*"]`，仅限本机使用），因此静态页面直接请求 8010 也可用。
- `voice/chat` 的 `reply` 字段留空时，服务端返回 `你说的是：<识别文本>`；接入 LLM 后修改该处即可变成真实对话。

