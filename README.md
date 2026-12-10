# 智能语音交互服务

- **前端** `web-client/`：Vue 3 + Vite，负责录音、提问、展示回答与播放语音（端口 5173）
- **问答服务** `services/voice-qa-service/`：独立部署的 FastAPI 服务，一次请求完成 **ASR → 大模型 → TTS**（端口 8020）
- **语音对话服务** `services/voice-dialog-service/`： ASR/TTS/语音对话 REST 服务（端口 8010，保留供对比与复用）
- **上游服务端** `xiaozhi-esp32-server/`：ESP32 语音助手项目源码，仅作为模型文件与 Python 依赖来源（已 gitignore，不纳入仓库）

前端只对接 `services/voice-qa-service`，不依赖 ESP32、WebSocket、VAD 等实时链路；ASR 模型、TTS、大模型都从独立服务走标准 HTTP。

## 交互流程

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户（浏览器）
    participant W as web-client（:5173）
    participant S as voice-qa-service（:8020）
    participant M as 大模型 API
    participant T as Edge TTS

    U->>W: 输入文字，或点击麦克风说话
    alt 文字提问
        W->>S: POST /api/v1/ask/stream（text、want_audio）
    else 语音提问
        W->>S: POST /api/v1/asr（multipart 音频）
        S-->>W: 识别文本（SenseVoiceSmall）
        W->>S: POST /api/v1/ask/stream（识别文本、want_audio）
    end
    S->>M: 携带上下文发起流式对话补全
    M-->>S: 逐 token 返回
    S-->>W: SSE：start → delta… → done（边生成边推送）
    opt 需要语音
        S->>T: 文本转语音（mp3）
        T-->>S: 音频文件，落盘到 /media
        S-->>W: audio 事件（音频 URL 与合成耗时）
    end
    W->>U: 逐字展示回答，完成后自动播放语音
```

## 系统结构

```mermaid
flowchart LR
    subgraph callers["调用方"]
        A["浏览器前端<br/>web-client :5173"]
        B["Postman / curl"]
        C["业务系统 / 设备"]
    end

    subgraph svc["voice-qa-service · FastAPI · 127.0.0.1:8020"]
        R["REST 层<br/>/ask /ask/stream /ask/voice /asr /tts<br/>/health /metrics /sessions /media"]
        D["会话管理<br/>TTL 1800s · 最多 8 轮上下文"]
        E["问答引擎<br/>系统提示 + 历史"]
        P["LLM Provider<br/>OpenAI 兼容：DeepSeek / 通义 / 豆包 / Ollama<br/>RuleProvider 兜底"]
        A1["ASR 适配<br/>ffmpeg → 16k PCM → FunASR"]
        T1["TTS 适配<br/>Edge TTS → mp3"]
    end

    subgraph ext["外部依赖"]
        M["大模型 API（HTTPS）"]
        ET["Edge TTS（在线）"]
        MD["SenseVoiceSmall 模型<br/>model.pt"]
        FF["ffmpeg"]
    end

    A --> R
    B --> R
    C --> R
    R --> D
    R --> E
    E --> P
    R --> A1
    R --> T1
    P --> M
    T1 --> ET
    A1 --> MD
    A1 --> FF
```

## 项目结构

```
智能语音交互服务/
├─ README.md                            # 项目总览与使用方式（本文件）
├─ services/
│  ├─ voice-qa-service/                 # 语音问答服务（端口 8020，前端唯一后端依赖）
│  │  ├─ app/
│  │  │  ├─ main.py                     # FastAPI 入口：生命周期、异常处理、CORS、静态音频
│  │  │  ├─ config.py                   # 环境变量与默认值（模型目录、ffmpeg、TTS/LLM 参数）
│  │  │  ├─ schemas.py                  # Pydantic 请求/响应模型
│  │  │  ├─ api/routes.py               # REST 路由：/ask、/ask/voice、/asr、/tts、/sessions、/health、/metrics、/info
│  │  │  ├─ core/errors.py              # 统一错误体 {ok,error:{code,message}}
│  │  │  ├─ core/metrics.py             # 指标记录（JSONL）与成功率、P50/P95 聚合
│  │  │  ├─ core/media.py               # 合成音频落盘、数量上限与 TTL 清理
│  │  │  └─ services/
│  │  │     ├─ asr.py                   # FunASR + SenseVoiceSmall 推理（全局锁串行）
│  │  │     ├─ audio.py                 # ffmpeg 解码、重采样 16k mono、时长
│  │  │     ├─ dialogue.py              # 多轮会话存储（TTL 1800s、最多 8 轮）
│  │  │     ├─ llm.py                   # LLM Provider 抽象：OpenAI 兼容 + 规则引擎兜底
│  │  │     └─ tts.py                   # Edge TTS 合成，输出 mp3
│  │  ├─ scripts/
│  │  │  ├─ start.ps1                   # 启动服务（自动定位 venv、检查端口）
│  │  │  ├─ stop.ps1                    # 按启动记录停止服务
│  │  │  └─ smoke_test.py               # 端到端自检（文本问答 / ASR / TTS / 语音问答）
│  │  ├─ docs/
│  │  │  ├─ api-reference.md            # 接口文档（参数、响应、示例、错误码）
│  │  │  ├─ deployment.md               # 部署指南（含系统结构图、反向代理、FAQ）
│  │  │  └─ architecture.svg            # 系统结构图源文件（可缩放）
│  │  ├─ postman/                       # Postman Collection + Environment
│  │  ├─ requirements.txt / .env.example
│  │  ├─ .gitignore / .gitattributes
│  │  └─ README.md                      # 服务说明（能力、快速开始、验证结果）
│  └─ voice-dialog-service/             # 阶段二：语音对话服务（端口 8010）
│     ├─ voice_service.py               # /api/v1/asr、/tts、/voice/chat、/health、/metrics
│     ├─ verify_api.py                  # 接口验证脚本（生成 verification_report.json）
│     ├─ start_services.ps1             # 一键启动/停止上游服务（8000/8003）与本服务（8010）
│     ├─ docs/api.md                    # 接口文档
│     └─ logs/、metrics.jsonl、verification_report.json   # 运行时产物
├─ web-client/                          # 前端页面（Vue 3 + Vite，端口 5173）
│  ├─ index.html
│  ├─ package.json / package-lock.json
│  ├─ vite.config.js                    # /api、/media 代理到 127.0.0.1:8020
│  └─ src/
│     ├─ main.js                        # 应用入口
│     ├─ api.js                         # 问答服务调用、SSE 流式解析、X-API-Key、错误提示
│     ├─ App.vue                        # 页面：输入、点击说话、流式回答、会话、内联设置抽屉
│     ├─ useRecorder.js                 # 麦克风录音（点击开始/结束、电平、自动停止、设备选择）
│     ├─ styles.css                     # 页面样式
│     └─ components/                    # ChatHistory / ReplyPanel / StatusBar
├─ reference/                           # 部署参考文件（上游依赖清单、配置模板、部署说明）
└─ xiaozhi-esp32-server/                # 上游语音服务端（本地部署；已 gitignore，不纳入仓库）
   └─ main/xiaozhi-server/              # 上游源码与 ASR 模型（含 .venv，均已 gitignore）
```

> 说明：`data/`、`logs/`、`dist/`、`node_modules/`、`__pycache__/` 为运行时或构建产物，未逐项展开；`app/` 各包内另有 `__init__.py`。

## 运行环境

- Windows 10/11，PowerShell 5.1 或 PowerShell 7
- Python 3.11.5：位于 `xiaozhi-esp32-server/.venv`（torch 2.2.2+cpu、funasr 1.4.16、edge-tts 7.3.1、fastapi 0.165.1 等已装好，约 2.5GB）
- Node.js 18+ / npm（前端 `npm install` 用）
- ffmpeg、libopus 已放入 venv（`.venv/Scripts/ffmpeg.exe`、`.venv/Scripts/opus.dll`）
- ASR 模型 `SenseVoiceSmall/model.pt`（892.9MB）在 `xiaozhi-esp32-server/main/xiaozhi-server/models/SenseVoiceSmall/`

## 快速开始

### 1. 启动问答服务（8020）

```powershell
cd services\voice-qa-service
copy .env.example .env            # 首次：填入 LLM_API_KEY；不填则自动降级为规则引擎
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

启动后：服务地址 <http://127.0.0.1:8020>、Swagger <http://127.0.0.1:8020/docs>、健康检查 <http://127.0.0.1:8020/api/v1/health>。

> `start.ps1` 会依次尝试服务自己的 `.venv`、仓库里的 `xiaozhi-esp32-server\.venv`、系统 Python；首次启动要加载 SenseVoiceSmall，约 15~20 秒。停止用 `scripts\stop.ps1`（或前台窗口 Ctrl+C）。

### 2. 启动前端页面（5173）

```powershell
cd web-client
npm install        # 首次运行需要
npm run dev        # 打开 http://localhost:5173
```

> Vite 开发服务器默认只绑定 `localhost`（IPv6 `::1`），请用 `http://localhost:5173` 访问；写成 `127.0.0.1:5173` 可能连不上。
>
> 麦克风只在 `localhost / 127.0.0.1 / HTTPS` 等安全上下文可用。页面通过 Vite 代理把 `/api`、`/media` 转发到 `http://127.0.0.1:8020`，所以**必须先启动第 1 步的服务**，否则页面会提示“无法连接语音问答服务”。

### 3. 验证

```powershell
# 端到端自检（服务已启动；14 项断言，含文本问答、ASR、TTS、语音问答）
.\xiaozhi-esp32-server\.venv\Scripts\python.exe services\voice-qa-service\scripts\smoke_test.py --audio "<音频文件路径>"

# 直接调接口
curl.exe -s -X POST http://127.0.0.1:8020/api/v1/ask -H "Content-Type: application/json" -d "{\"text\":\"你好，介绍一下你自己\",\"want_audio\":false}"
```

## 前端功能

- **文字提问**：输入框回车发送、`Shift+Enter` 换行；空输入不可发送
- **语音提问**：点击麦克风开始录音、再次点击结束并发送（最长 60 秒）；`Esc` 取消本次录音。录音以原声气泡留在对话里（播放键 + 波形 + 时长），可随时回放自己刚才说的话，下方附识别文字与识别耗时
- **语音回答**：回答流式显示结束后自动播放合成语音，回答气泡与播放条都能重播；语音由服务端 Edge TTS 生成
- **流式回答**：回答通过 SSE 逐字显示，生成过程中可点「停止」中断；回答结束后语音自动播放
- **播放条**：对话区与输入框之间有一条常驻迷你播放条，支持播放/暂停、进度拖动、下载 mp3，抽屉收起时也能收听
- **多轮上下文**：会话保存在服务端（TTL 30 分钟、最多 8 轮），刷新页面后按 `session_id` 恢复历史；「新对话」会清空服务端会话
- **耗时展示**：每条回答标注识别、回答、合成、总耗时
- **内联设置抽屉**：页面右侧竖条「语音与设置」点击即展开、再点收起（非弹窗、无遮罩），包含语音回复开关、连接状态、模型/音色、麦克风设备、当前语音回复的播放器与 `X-API-Key`
- **鉴权**：服务端配置 `API_KEY` 后，在抽屉里填写 `X-API-Key` 即可

## 接口一览（voice-qa-service）

| 能力 | 接口 | 说明 |
| --- | --- | --- |
| 文本问答 | `POST /api/v1/ask` | 大模型回答，可同时返回语音 |
| 流式问答 | `POST /api/v1/ask/stream` | SSE 逐字输出（start → delta → audio → done），前端默认使用 |
| 语音问答 | `POST /api/v1/ask/voice` | 一次请求完成 ASR → LLM → TTS（非流式） |
| 语音识别 | `POST /api/v1/asr` | FunASR + SenseVoiceSmall，本地 CPU |
| 语音合成 | `POST /api/v1/tts` | Edge TTS，返回 mp3 |
| 会话管理 | `GET/DELETE /api/v1/sessions/{id}` | 多轮上下文，30 分钟 TTL |
| 健康/指标 | `GET /api/v1/health`、`/api/v1/metrics` | 就绪状态、成功率、P50/P95 |
| 服务信息 | `GET /api/v1/info` | 版本、模型、已注册路由 |
| 接口文档 | `GET /docs` | Swagger 在线调试 |

完整参数、响应字段与错误码见 [services/voice-qa-service/docs/api-reference.md](services/voice-qa-service/docs/api-reference.md)。

## 阶段二：语音对话服务（8010，保留）

阶段二交付的 ASR/TTS/语音对话 REST 服务，前端已不再依赖它，保留用于对比、复用或按需部署。

```powershell
powershell -File .\services/voice-dialog-service/start_services.ps1          # 启动 8000/8003/8010
powershell -File .\services\voice-dialog-service\start_services.ps1 -Stop   # 停止
.\xiaozhi-esp32-server\.venv\Scripts\python.exe .\services\voice-dialog-service\verify_api.py
```

| 服务 | 地址 |
| --- | --- |
| ASR/TTS REST 服务 | <http://127.0.0.1:8010> |
| 健康检查 / 指标 | <http://127.0.0.1:8010/api/v1/health>、`/api/v1/metrics` |
| 原项目 WebSocket | `ws://127.0.0.1:8000/xiaozhi/v1/` |
| 原项目 HTTP/OTA | <http://127.0.0.1:8003/xiaozhi/ota/> |

接口文档见 [services/voice-dialog-service/docs/api.md](services/voice-dialog-service/docs/api.md)。

## 已知限制

- `services/voice-dialog-service` 的 `voice/chat` 回复文本仍为服务端回显（`你说的是：<识别文本>`），**真实大模型问答在 `services/voice-qa-service`**（`/api/v1/ask`，默认 DeepSeek，无 key 时规则引擎兜底）。
- ASR 为全局锁串行推理（单句约 1 秒），高并发需多实例 + 负载均衡；Edge TTS 走外网，跨境网络波动时单句 7~12 秒。
- 现成环境实测（2026-12-10，Windows 11 / CPU）：文本问答约 6 秒、ASR 约 0.9 秒、TTS 7~12 秒、语音问答端到端约 14 秒、冷启动约 17.6 秒。
- 原项目完整实时语音链路（VAD 断句、流式 ASR/LLM/TTS、实时打断）需真实 WebSocket 客户端持续推流，目前只验证了 hello 握手与独立 REST 接口。
- 语音提问的原声只保存在当前页面的内存里（`blob:` URL），刷新页面后历史会话只保留识别文字；回答语音是服务端 mp3，持久可回放。
- REST 服务默认无鉴权（仅监听 `127.0.0.1`）；对外部署请配置 `API_KEY` 并配合反向代理与 HTTPS。
- 仓库内 README 的架构图使用 Mermaid 绘制，GitHub 原生渲染；`docs/architecture.svg` 为可缩放的矢量源文件，可在本地打开查看。

## 部署复现（更换机器时参考）

1. 上游源码：下载 xinnan-tech/xiaozhi-esp32-server，取 `main/xiaozhi-server` 放入 `xiaozhi-esp32-server/main/xiaozhi-server`。
2. Python 环境：`py -3.11 -m venv xiaozhi-esp32-server\.venv`；`pip install -r reference\requirements.txt`（清华源）；`pip install fastapi imageio-ffmpeg`。
3. ffmpeg：把 `site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-*.exe` 复制为 `.venv\Scripts\ffmpeg.exe`。
4. libopus：下载 conda-forge 的 libopus，把 `Library/bin/opus.dll` 复制到 `.venv\Scripts\opus.dll` 与 `.venv\Lib\site-packages\opus.dll`。
5. `sitecustomize.py`：在 `.venv\Lib\site-packages\sitecustomize.py` 中把 `.venv\Scripts` 加入 PATH/DLL 目录，保证 opus 与 ffmpeg 能被找到。
6. 模型：下载 `https://modelscope.cn/models/iic/SenseVoiceSmall/resolve/master/model.pt` 到 `main/xiaozhi-server/models/SenseVoiceSmall/model.pt`。
7. 配置：在 `main/xiaozhi-server/data/.config.yaml` 配置 `server.ip=127.0.0.1`、`port=8000`、`http_port=8003`，`selected_module` 选择 ASR=FunASR、VAD=SileroVAD、TTS=EdgeTTS（仅阶段二 8010 服务需要）。
8. 问答服务：`cd services\voice-qa-service` → `copy .env.example .env`（填 `LLM_API_KEY`）→ `powershell -File scripts\start.ps1`；模型目录会自动查找，也可用 `ASR_MODEL_DIR` 指定。完整步骤见 [部署指南](services/voice-qa-service/docs/deployment.md)。
9. 前端：`cd web-client` → `npm install` → `npm run dev`（或 `npm run build` 后用 Nginx 托管 `dist`，并把 `/api`、`/media` 反代到 8020）。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [services/voice-qa-service/README.md](services/voice-qa-service/README.md) | 问答服务的安装、启动、目录结构与验证结果 |
| [接口文档（问答服务）](services/voice-qa-service/docs/api-reference.md) | 参数、响应、示例、错误码、性能实测 |
| [部署指南](services/voice-qa-service/docs/deployment.md) | 环境要求、配置项全表、启动方式、反向代理、FAQ |
| [Postman 集合](services/voice-qa-service/postman) | 导入即可调试全部接口 |
| [接口文档（阶段二 8010）](services/voice-dialog-service/docs/api.md) | ASR/TTS/语音对话接口 |
