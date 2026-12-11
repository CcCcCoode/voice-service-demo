# 小智语音问答服务

从 `xiaozhi-esp32-server` 中拆解出来的**独立语音问答服务**：只保留“语音进、语音出”的核心能力，用 FastAPI 暴露标准 REST 接口，**不依赖 ESP32、WebSocket、VAD 等实时链路**，可单独部署、单独扩容、单独联调。

> 交付物：独立服务源代码 + FastAPI 部署指南（含系统结构图）+ 接口文档 + Postman 集合 + 端到端验证脚本。

## 能力一览

| 能力 | 接口 | 说明 |
| --- | --- | --- |
| 文本问答 | `POST /api/v1/ask` | 大模型回答，可同时返回语音 |
| 流式问答 | `POST /api/v1/ask/stream` | SSE 逐字输出（start → delta → audio → done） |
| 语音问答 | `POST /api/v1/ask/voice` | 一次请求完成 ASR → LLM → TTS |
| 语音识别 | `POST /api/v1/asr` | FunASR + SenseVoiceSmall，本地 CPU 推理 |
| 语音合成 | `POST /api/v1/tts` | Edge TTS，返回 mp3 二进制 |
| 会话管理 | `GET/DELETE /api/v1/sessions/{id}` | 多轮上下文，30 分钟 TTL |
| 健康检查 | `GET /api/v1/health` | ASR/LLM/TTS/ffmpeg 就绪状态 |
| 运行指标 | `GET /api/v1/metrics` | 调用次数、成功率、P50/P95 |
| 服务信息 | `GET /api/v1/info` | 版本、模型、已注册路由 |
| 接口文档 | `GET /docs` | Swagger UI（含全部示例） |

> 浏览器界面在仓库根目录 `web-client/`（Vue 3），本服务只提供 REST 接口。

## 回答长度策略

| 场景 | 长度约束 | 实现方式 |
| --- | --- | --- |
| 文字问答（`/ask`、`/ask/stream`） | 一般 200~300 字，用户明确要求时最多 600 字 | 内置 system prompt；`want_audio` 只决定是否合成语音，不影响回答长短 |
| 语音提问（`/ask/voice`） | 默认 80 字以内、口语化；明确要求背诵/列举/展开时可写到 600 字 | system prompt 末尾追加 `VOICE_PROMPT_SUFFIX` |
| 语音只播报前 N 字 | 300 字 | `TTS_SPEAK_MAX_CHARS`（超出部分只显示文字，不朗读） |

`LLM_MAX_TOKENS` 默认 2000，用于保证 600 字回答不被截断（模型内部推理也会消耗输出 token）。

## 系统结构

```mermaid
flowchart LR
    subgraph svc["voice-qa-service · FastAPI · :8020"]
        R["REST 层<br/>/ask /ask/stream /ask/voice /asr /tts<br/>/health /metrics /sessions /media"]
        D["会话管理<br/>TTL 1800s · 8 轮上下文"]
        P["LLM Provider<br/>OpenAI 兼容 + 规则兜底"]
        A1["ASR 适配<br/>ffmpeg → 16k PCM → FunASR"]
        T1["TTS 适配<br/>Edge TTS → mp3"]
    end
    subgraph ext["外部依赖"]
        M["大模型 API（DeepSeek 等）"]
        ET["Edge TTS（在线）"]
        MD["SenseVoiceSmall model.pt"]
        FF["ffmpeg"]
    end
    U["web-client / Postman / 业务系统"] --> R
    R --> D
    R --> P --> M
    R --> A1 --> MD
    A1 --> FF
    R --> T1 --> ET
```

> 矢量源文件（可放大查看细节）：[docs/architecture.svg](docs/architecture.svg)

## 快速开始（3 步）

```powershell
# 1. 安装依赖（建议单独虚拟环境；请使用 Python 3.10 / 3.11，torch 对更高版本支持有限）
python -m venv .venv
.venv\Scripts\pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\pip install -r requirements.txt

# 2. 准备配置（填入大模型 key；不填则自动降级为规则引擎）
copy .env.example .env

# 3. 启动
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

> 已经在本仓库里（`xiaozhi-esp32-server\.venv` 已包含全部依赖）时，可跳过第 1 步，`start.ps1` 会自动优先使用该虚拟环境。

> `scripts\*.ps1` 保存为 **UTF-8 with BOM**：Windows PowerShell 5.1 对无 BOM 的中文脚本会按 GBK 解析并报“字符串缺少终止符”。用编辑器修改后请保留该编码（或用 PowerShell 7 的 `pwsh` 运行）。

启动后访问 <http://127.0.0.1:8020/docs> 查看接口文档；浏览器界面在仓库根目录 `web-client/`，`npm run dev` 后打开 <http://localhost:5173>。

```powershell
# 端到端自检（服务启动后另开一个终端；在仓库内执行时用仓库虚拟环境）
..\..\xiaozhi-esp32-server\.venv\Scripts\python.exe scripts\smoke_test.py --audio "<音频文件路径>"
# 独立部署（按上面 3 步自建 .venv）时用：.venv\Scripts\python.exe scripts\smoke_test.py --audio "<音频文件路径>"
```

> 只想要文本问答？不装 `funasr/torch` 也能启动，`/api/v1/ask` 与 `/api/v1/tts` 可正常使用，语音相关接口会返回明确的 `ASR_NOT_READY` 提示。

## 目录结构

```
services/voice-qa-service/
├─ app/
│  ├─ main.py              # FastAPI 应用装配、日志、异常处理、静态资源
│  ├─ config.py            # 环境变量配置（无硬编码密钥）
│  ├─ schemas.py           # Pydantic 请求/响应模型
│  ├─ api/routes.py        # 全部 REST 路由
│  ├─ core/                # 错误码、指标、媒体文件管理
│  └─ services/
│     ├─ asr.py            # FunASR 适配（含中文路径兼容）
│     ├─ tts.py            # Edge TTS 适配（音色校验、超时、重试）
│     ├─ llm.py            # OpenAI 兼容协议 + 规则兜底
│     ├─ dialogue.py       # 会话、多轮上下文、口语化裁剪
│     └─ audio.py          # ffmpeg 解码
├─ scripts/                # start.ps1 / stop.ps1 / smoke_test.py
├─ docs/                   # 接口文档、部署指南、系统结构图（architecture.svg）
├─ postman/                # Postman Collection + Environment
├─ data/                   # 运行产物（日志、指标、音频，已 gitignore）
├─ .env.example            # 配置模板
└─ requirements.txt
```

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/deployment.md](docs/deployment.md) | 环境要求、安装、配置项全表、启动方式、反向代理、FAQ |
| [docs/api-reference.md](docs/api-reference.md) | 每个接口的参数、响应、示例、错误码、性能实测 |
| [docs/architecture.svg](docs/architecture.svg) | 系统结构图源文件（可缩放矢量图，README 中另有 Mermaid 版） |
| `GET /docs` | Swagger 在线调试 |
| [postman/](postman) | Postman 集合与环境变量 |

## 与原始项目的解耦

| 原项目模块 | 本服务处理方式 |
| --- | --- |
| `core/providers/asr/fun_local.py` | 重写为 `app/services/asr.py`，只保留 AutoModel 调用与标签解析，去掉 opus/重试/日志依赖 |
| `core/providers/tts/edge.py` | 重写为 `app/services/tts.py`，音色校验 + 超时 + 单次重试 |
| `core/providers/llm/*` | 统一为 OpenAI 兼容协议，一套代码切换 DeepSeek/通义/豆包/Ollama |
| `core/handle/*`（WebSocket、VAD、打断） | 全部移除，改为 HTTP 请求-响应模型 |
| ESP32 音频编解码、OTA、MCP | 全部移除 |
| `config.yaml` + 多级继承配置 | 改为环境变量 / `.env`，无硬编码密钥 |

## 验证结果

本机（Windows 11 / CPU）实测 `scripts/smoke_test.py`：**14/14 通过**（2026-12-10）。

| 场景 | 实测耗时 |
| --- | --- |
| 文本问答（DeepSeek） | 5.5 ~ 6.5s |
| ASR（5.6s 音频） | 0.8 ~ 1.0s |
| TTS（一句 12 字） | 7 ~ 12s（Edge TTS 在线合成，受跨境网络影响） |
| 语音问答端到端 | 约 14s |
| 服务冷启动（加载 SenseVoiceSmall） | 约 17.6s |

## 许可

本服务为独立部署的语音问答服务源码，可自由修改与二次分发；使用的第三方依赖遵循各自许可证（FunASR、Edge TTS、FastAPI 等）。
