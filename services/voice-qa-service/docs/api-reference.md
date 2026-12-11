# 小智语音问答服务 · 接口文档

> 版本：v1.0.0
> 服务地址：`http://127.0.0.1:8020`　交互式文档：`/docs`（Swagger UI）、`/redoc`
> 所有接口均为标准 HTTP/REST，不依赖 ESP32、WebSocket、VAD 或原项目任何内部模块。

## 1. 通用约定

### 1.1 基础信息

| 项目 | 说明 |
| --- | --- |
| Base URL | `http://<host>:<port>/api/v1` |
| 传输 | HTTP/1.1，UTF-8 |
| 请求类型 | `application/json`（问答）、`multipart/form-data`（音频上传）、`application/x-www-form-urlencoded`（TTS） |
| 响应类型 | `application/json; charset=utf-8`；`POST /tts` 返回 `audio/mpeg` 二进制 |
| 鉴权 | 默认关闭。若服务端配置了 `API_KEY`，需在请求头带 `X-API-Key: <key>` |

### 1.2 统一错误信封

所有 4xx / 5xx 响应体结构一致，便于客户端统一处理：

```json
{
  "ok": false,
  "error": {
    "code": "INVALID_REQUEST",
    "message": "请求参数校验失败",
    "details": [{"field": "body.text", "message": "Field required"}]
  }
}
```

| 错误码 | HTTP | 含义 |
| --- | --- | --- |
| `INVALID_REQUEST` | 400/422 | 参数缺失、格式错误、session_id 不合法 |
| `TEXT_EMPTY` | 422 | 提问内容为空 |
| `AUDIO_EMPTY` | 422 | 上传音频为空 |
| `AUDIO_TOO_LARGE` | 413 | 超过 `MAX_UPLOAD_MB`（默认 25MB） |
| `AUDIO_DECODE_FAILED` | 422 | ffmpeg 无法解码（格式不支持/文件损坏） |
| `ASR_NOT_READY` | 503 | ASR 模型尚未加载完成 |
| `ASR_FAILED` | 422/502 | 识别失败或未识别到有效文本 |
| `TTS_FAILED` | 502 | 语音合成失败（网络/音色非法） |
| `LLM_FAILED` | 502 | 大模型调用失败且兜底也失败 |
| `SESSION_NOT_FOUND` | 404 | 会话不存在或已过期 |
| `UNAUTHORIZED` | 401 | 缺少或错误的 `X-API-Key` |
| `INTERNAL_ERROR` | 500 | 未预期的服务端异常 |

### 1.3 音频格式

上传音频支持浏览器录音（webm/ogg）、wav、mp3、m4a、flac、aac，服务端统一用 ffmpeg 解码为 16kHz 单声道 PCM 后送 ASR。TTS 输出固定为 **mp3**。

### 1.4 响应头

| 头 | 说明 |
| --- | --- |
| `X-Response-Time-Ms` | 服务端处理耗时（所有接口） |
| `X-Latency-Ms` | TTS 合成耗时（仅 `/tts`） |
| `X-Audio-Url` | 合成音频的可访问地址（仅 `/tts`） |
| `X-Voice` | 实际使用的音色（仅 `/tts`） |

---

## 2. POST /api/v1/ask —— 文本问答

输入文本，返回回答；可选同步返回语音地址。支持多轮会话（同一 `session_id` 自动带上历史）。

### 请求体（JSON）

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `text` | string | 是 | - | 提问内容，1~2000 字 |
| `session_id` | string | 否 | 自动生成 | 6~64 位字母/数字/`_`/`-`；不传则新建会话 |
| `want_audio` | bool | 否 | `true` | 是否同时合成语音 |
| `voice` | string | 否 | 服务默认 | 覆盖 TTS 音色，如 `zh-CN-YunxiNeural` |
| `language` | string | 否 | `auto` | 预留给 ASR，本接口不使用 |

### 响应体

```json
{
  "ok": true,
  "session_id": "3f5b1c0d9e7a4c6ab2d1f0e9a8b7c6d5",
  "answer": {
    "text": "我是小智，部署在服务器上的中文语音助手，可以陪你聊天、回答问题。",
    "provider": "openai",
    "model": "deepseek-flash",
    "degraded": false,
    "fallback_reason": null,
    "latency_ms": 2800.9,
    "turn_index": 1
  },
  "audio": {
    "url": "http://127.0.0.1:8020/media/tts-20261207-220139-807d1d65.mp3",
    "format": "mp3",
    "size_bytes": 42480,
    "voice": "zh-CN-XiaoxiaoNeural",
    "latency_ms": 6119.3
  },
  "timings": {"llm_ms": 2800.9, "tts_ms": 6119.3, "total_ms": 8475.7}
}
```

> `audio` 在 `want_audio=false` 时为 `null`。
> `want_audio` 只决定是否合成语音，**不影响回答长短**：文字回答按 200~300 字、明确要求时最多 600 字生成；朗读只取前 `TTS_SPEAK_MAX_CHARS`（默认 300）字。
> `degraded=true` 表示大模型不可用、已由规则引擎兜底，`fallback_reason` 给出原因（如 `api_key_missing`、`llm_timeout`）。

### 示例

```bash
curl -X POST http://127.0.0.1:8020/api/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"text":"现在几点了？","session_id":"demo-001","want_audio":false}'
```

```js
const res = await fetch("/api/v1/ask", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ text: "讲个笑话", session_id: "demo-001" }),
});
const data = await res.json();
new Audio(data.audio.url).play();
```

---

## 3. POST /api/v1/ask/stream —— 流式问答（SSE）

与 `POST /ask` 相同的请求体与鉴权，但回答以 **Server-Sent Events** 逐字推送，前端无需等待整段生成完成即可开始渲染；生产环境建议使用本接口。

- 响应头：`Content-Type: text/event-stream`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`
- 事件顺序：`start` → `delta`（0~N 个）→ `audio`（可选）→ `done`；出错时推送单个 `error` 事件后关闭
- 每个事件格式为 `event: <名称>` + `data: <JSON>`，事件之间以空行分隔

### 请求体（JSON）

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `text` | string | 是 | - | 提问内容，1~2000 字 |
| `session_id` | string | 否 | 自动生成 | 同 `/ask`，用于多轮上下文 |
| `want_audio` | bool | 否 | `true` | 为 `true` 时在文字结束后合成语音并推送 `audio` 事件（不影响回答长短） |
| `voice` | string | 否 | 服务默认 | 覆盖 TTS 音色 |

### 事件说明

| 事件 | 数据字段 | 说明 |
| --- | --- | --- |
| `start` | `session_id`、`turn_index` | 会话已就绪，开始生成 |
| `delta` | `text` | 本次新增的文本片段，前端按顺序追加 |
| `audio` | `url`、`format`、`size_bytes`、`voice`、`latency_ms` | 语音合成完成；`url` 为 `/media/...` 可播放地址 |
| `done` | `text`、`provider`、`model`、`degraded`、`fallback_reason`、`turn_index`、`timings` | 完整回答与耗时（`first_token_ms`、`llm_ms`、`tts_ms`、`total_ms`） |
| `error` | `error.code`、`error.message` | 生成失败，已按统一错误信封返回 |

### 示例（curl）

```bash
curl -N -X POST http://127.0.0.1:8020/api/v1/ask/stream \
  -H "Content-Type: application/json" \
  -d '{"text":"用一句话介绍你自己","want_audio":false}'
```

```text
event: start
data: {"session_id": "9ae7b3dc4a594fc7a2ab87387ad975f3", "turn_index": 1}

event: delta
data: {"text": "我是"}

event: delta
data: {"text": "小智"}
...

event: done
data: {"session_id": "9ae7...", "text": "你好呀，我在呢，有什么想聊的？", "provider": "openai", "model": "deepseek-flash", "degraded": false, "fallback_reason": null, "turn_index": 1, "timings": {"first_token_ms": 2059.4, "llm_ms": 2095.2, "tts_ms": 0, "total_ms": 2095.2}}
```

### 示例（浏览器，fetch + ReadableStream）

```js
const res = await fetch("/api/v1/ask/stream", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ text: "讲个笑话", session_id: "demo-001", want_audio: true }),
});
const reader = res.body.getReader();
const decoder = new TextDecoder();
let buffer = "";
while (true) {
  const { value, done } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });
  let index;
  while ((index = buffer.indexOf("\n\n")) >= 0) {
    const frame = buffer.slice(0, index);
    buffer = buffer.slice(index + 2);
    const event = /^event: (.+)$/m.exec(frame)?.[1];
    const data = JSON.parse(/^data: (.+)$/m.exec(frame)?.[1] || "{}");
    if (event === "delta") appendText(data.text);
    if (event === "audio") playAudio(data.url);
    if (event === "done") finish(data.timings);
  }
}
```

> 前端 `web-client/src/api.js` 已封装同样的解析逻辑（`askStream()`），可直接参考。
> 无缓冲代理（如 Nginx）需关闭对该接口的响应缓冲，否则 `delta` 会被攒成一批到达。

---

## 4. POST /api/v1/ask/voice —— 语音问答（语音进、语音出）

一次请求完成 **ASR → 问答 → TTS**，返回识别文本、回答文本与合成语音地址。

> 语音提问默认按 80 字以内口语化回答；用户明确要求背诵、列举或详细展开时最多 600 字，语音只朗读前 `TTS_SPEAK_MAX_CHARS`（默认 300）字。

### 请求体（multipart/form-data）

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `file` | file | 是 | - | 音频文件（wav/mp3/m4a/ogg/webm/flac） |
| `session_id` | string | 否 | 自动生成 | 会话 ID，用于多轮 |
| `want_audio` | bool | 否 | `true` | 是否返回合成语音 |
| `voice` | string | 否 | 服务默认 | 覆盖音色 |
| `language` | string | 否 | `auto` | ASR 语言：`auto`/`zh`/`en`/`ja`/`ko`/`yue` |

### 响应体

```json
{
  "ok": true,
  "session_id": "smoke-voice",
  "asr": {
    "text": "开饭时间早上9点至下午5点。",
    "language": "zh",
    "emotion": "平静",
    "latency_ms": 822.5
  },
  "answer": {
    "text": "好的，我记下了，开饭时间是早上9点到下午5点。",
    "provider": "openai",
    "model": "deepseek-flash",
    "degraded": false,
    "fallback_reason": null,
    "latency_ms": 2416.0,
    "turn_index": 1
  },
  "audio": {
    "url": "http://127.0.0.1:8020/media/tts-20261207-2205xx-ab12cd34.mp3",
    "format": "mp3",
    "size_bytes": 31250,
    "voice": "zh-CN-XiaoxiaoNeural",
    "latency_ms": 2182.0
  },
  "timings": {"asr_ms": 822.5, "llm_ms": 2416.0, "tts_ms": 2182.0, "total_ms": 5500.6}
}
```

### 示例

```bash
curl -X POST http://127.0.0.1:8020/api/v1/ask/voice \
  -F "file=@test.mp3" \
  -F "session_id=demo-001" \
  -F "want_audio=true"
```

```python
import httpx

with open("test.mp3", "rb") as fh:
    r = httpx.post(
        "http://127.0.0.1:8020/api/v1/ask/voice",
        files={"file": ("test.mp3", fh, "audio/mpeg")},
        data={"session_id": "demo-001"},
        timeout=60,
    )
data = r.json()
print(data["asr"]["text"], "->", data["answer"]["text"])
```

---

## 5. POST /api/v1/asr —— 语音识别（原子能力）

### 请求体（multipart/form-data）

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `file` | file | 是 | - | 音频文件 |
| `language` | string | 否 | `auto` | `auto`/`zh`/`en`/`ja`/`ko`/`yue` |

### 响应体

```json
{
  "ok": true,
  "text": "开饭时间早上9点至下午5点。",
  "language": "zh",
  "emotion": "平静",
  "audio_duration_s": 4.015,
  "asr_latency_ms": 1040.4,
  "latency_ms": 1102.3
}
```

`emotion` 来自 SenseVoice 的情感标签（平静/开心/悲伤/生气/害怕/厌恶/惊讶/未知）。

```bash
curl -X POST http://127.0.0.1:8020/api/v1/asr -F "file=@test.wav" -F "language=zh"
```

---

## 6. POST /api/v1/tts —— 语音合成（原子能力）

### 请求体（application/x-www-form-urlencoded 或 multipart）

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `text` | string | 是 | - | 待合成文本，建议 ≤300 字 |
| `voice` | string | 否 | `zh-CN-XiaoxiaoNeural` | Edge TTS 音色名 |

### 响应

`200 OK`，`Content-Type: audio/mpeg`，响应体为 mp3 二进制；同时返回 `X-Latency-Ms`、`X-Audio-Url`、`X-Voice` 头。

```bash
curl -X POST http://127.0.0.1:8020/api/v1/tts \
  -d "text=你好，我是小智" -o hello.mp3
```

常用中文音色：`zh-CN-XiaoxiaoNeural`（女·温柔）、`zh-CN-YunxiNeural`（男·活泼）、`zh-CN-YunjianNeural`（男·沉稳）、`zh-CN-XiaoyiNeural`（女·甜）、`zh-HK-HiuMaanNeural`（粤语）。

---

## 7. GET /api/v1/health —— 健康检查

无需鉴权，可用于存活探针 / 首页状态面板。

```json
{
  "status": "ok",
  "version": "1.0.0",
  "uptime_s": 29.8,
  "asr": {
    "provider": "funasr",
    "model": "SenseVoiceSmall",
    "model_dir": "D:\\models\\SenseVoiceSmall",
    "device": "cpu",
    "ready": true,
    "error": null
  },
  "tts": {"provider": "edge-tts", "voice": "zh-CN-XiaoxiaoNeural", "rate": 0, "volume": 0},
  "llm": {
    "provider": "openai",
    "model": "deepseek-flash",
    "api_key_configured": true,
    "fallback": "rule",
    "has_fallback": true
  },
  "ffmpeg": true,
  "sessions": {"active_sessions": 0, "max_sessions": 500},
  "python": "3.11.5",
  "time": "2026-12-07T22:04:15+08:00"
}
```

`status`：`ok`（ASR 就绪）/ `starting`（模型加载中，此时语音接口返回 503）。

> `asr.model_dir` 示例中的路径会随部署机器变化：未设置 `ASR_MODEL_DIR` 时自动探测 `./models/SenseVoiceSmall`，其次探测仓库内 `xiaozhi-esp32-server/main/xiaozhi-server/models/SenseVoiceSmall`。

---

## 8. GET /api/v1/metrics —— 运行指标

按接口聚合调用次数、成功率与延迟分位（数据来自 `data/metrics.jsonl`）。

```json
{
  "total_requests": 16,
  "by_endpoint": {
    "ask": {
      "count": 3, "ok": 3, "success_rate": 1.0,
      "avg_ms": 2900.1, "p50_ms": 2800.9, "p95_ms": 4800.2,
      "min_ms": 2100.0, "max_ms": 4800.2, "last_error": null
    },
    "ask_voice": {"count": 1, "ok": 1, "success_rate": 1.0, "avg_ms": 5500.6, "p50_ms": 5500.6, "p95_ms": 5500.6, "min_ms": 5500.6, "max_ms": 5500.6, "last_error": null},
    "asr": {"count": 1, "ok": 1, "success_rate": 1.0, "avg_ms": 1102.3, "p50_ms": 1102.3, "p95_ms": 1102.3, "min_ms": 1102.3, "max_ms": 1102.3, "last_error": null},
    "tts": {"count": 3, "ok": 3, "success_rate": 1.0, "avg_ms": 5209.0, "p50_ms": 5209.0, "p95_ms": 6100.0, "min_ms": 3027.0, "max_ms": 6100.0, "last_error": null}
  }
}
```

---

## 9. GET /api/v1/info —— 服务信息与接口清单

用于客户端自检与接口发现，返回服务名、版本、在线文档地址和已挂载接口列表。

```json
{
  "service": "小智语音问答服务",
  "version": "1.0.0",
  "docs": "http://127.0.0.1:8020/docs",
  "endpoints": [
    "POST /api/v1/ask",
    "POST /api/v1/ask/voice",
    "POST /api/v1/asr",
    "POST /api/v1/tts",
    "GET  /api/v1/health",
    "GET  /api/v1/metrics",
    "GET  /api/v1/info",
    "GET  /api/v1/sessions/{session_id}",
    "DELETE /api/v1/sessions/{session_id}",
    "GET  /media/{filename}"
  ]
}
```

```bash
curl http://127.0.0.1:8020/api/v1/info
```

---

## 10. 会话管理

### GET /api/v1/sessions/{session_id}

```json
{
  "ok": true,
  "session_id": "demo-001",
  "created_at": "2026-12-07T22:00:23+08:00",
  "updated_at": "2026-12-07T22:00:25+08:00",
  "turns": [
    {"user": "你好", "assistant": "你好呀，我是小智。", "ts": "2026-12-07T22:00:23+08:00"},
    {"user": "讲个笑话", "assistant": "我问服务器为什么很冷静……", "ts": "2026-12-07T22:00:25+08:00"}
  ]
}
```

不存在或已过期返回 `404 SESSION_NOT_FOUND`。

### DELETE /api/v1/sessions/{session_id}

```json
{"ok": true, "session_id": "demo-001", "deleted": true}
```

会话默认保留 30 分钟（`SESSION_TTL_S=1800`），最多 500 个（`MAX_SESSIONS`），超出按最久未使用淘汰。

---

## 11. GET /media/{filename} —— 音频回放

下载 TTS 生成的 mp3。文件默认保留 1 小时（`MEDIA_TTL_S=3600`），最多 200 个（`MEDIA_MAX_FILES`），过期自动清理。文件名带时间戳与随机串，不可枚举。

---

## 12. 性能参考（本机实测，CPU / Windows 11，2026-12-11）

| 环节 | 耗时 | 说明 |
| --- | --- | --- |
| ASR（SenseVoiceSmall，CPU） | 0.5 ~ 1.0s | 5.6s 音频，RTF≈0.18 |
| LLM（DeepSeek `deepseek-flash`） | 5 ~ 11s | 文字回答 200~300 字；语音提问 ≤80 字，约 6~7s |
| TTS（Edge TTS 在线） | 7 ~ 12s | 受跨境网络影响，波动最大；字数越多越长 |
| 语音问答端到端 | 约 14~18s | ASR+LLM+TTS 串行 |
| 文本问答（不合成） | 6 ~ 11s | 仅 LLM，随回答字数增长 |
| 服务冷启动 | 约 17.6s | 主要花在 import funasr/torch 与加载模型；`ASR_WARMUP=false` 可提前提供服务 |

优化建议：TTS 波动较大时可换更低延迟的在线音色或本地 TTS；对话场景可对固定话术做音频缓存。

---

## 13. 最小调用闭环

```text
1) POST /api/v1/ask          {"text": "你好"}                      → 回答 + mp3 URL
2) POST /api/v1/ask/voice    multipart(file=录音)                  → 识别 + 回答 + mp3
3) POST /api/v1/asr          multipart(file=录音)                  → 文本
4) POST /api/v1/tts          text=...                              → mp3 二进制
5) GET  /api/v1/health                                              → 就绪状态
```

Postman 集合见 `postman/voice-qa-service.postman_collection.json`（导入后设置 `baseUrl` 变量即可运行）。
