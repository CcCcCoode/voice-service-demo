# Postman 集合使用说明

| 文件 | 用途 |
| --- | --- |
| `voice-qa-service.postman_collection.json` | 全部接口（13 个请求）+ 断言脚本，按“问答 / 原子能力 / 会话 / 系统”分组 |
| `voice-qa-service.postman_environment.json` | 环境变量：`baseUrl`、`apiKey`、`sessionId` |

## 导入

1. Postman → Import → 选择上面两个 JSON 文件；
2. 右上角环境选择“小智语音问答服务 · 本地环境”；
3. 服务启动后（`scripts\start.ps1`）按目录顺序运行即可。

## 变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `baseUrl` | `http://127.0.0.1:8020` | 服务地址，部署到服务器后改这里 |
| `apiKey` | 空 | 服务端设置 `API_KEY` 后填写，请求头为 `X-API-Key` |
| `sessionId` | 空 | 由“文本问答”用例自动写入，供多轮追问/会话查询复用 |

## 注意

- **流式问答** `/ask/stream` 返回 `text/event-stream`，Postman 会实时显示 `start/delta/audio/done` 事件；把 Body 里的 `want_audio` 改成 `true` 才会推送 `audio` 事件。
- **语音相关用例**（`/ask/voice`、`/asr`）需要先在 Body → `file` 字段选择一段本地音频（wav/mp3/m4a/ogg/webm），集合里留空占位。
- `/tts` 返回 mp3 二进制，用 **Send and Download** 保存即可试听。
- 每个请求都带 `pm.test` 断言，可在 Test Results 里查看通过情况；建议用 Collection Runner 一次跑完（“空文本（异常用例）”预期 422）。
