# 智能语音交互服务

本地语音交互项目：浏览器语音交互页面 + 上游语音服务端（ESP32 语音助手项目）本地部署 + ASR/TTS 语音对话服务，以及**独立部署的语音问答 REST 服务**（`services/voice-qa-service/`，不依赖实时音频链路）。

## 项目结构

```
智能语音交互服务/
├─ README.md                            # 项目总览与使用方式（本文件）
├─ services/
│  ├─ voice-dialog-service/             # 语音对话服务：ASR / TTS / 端到端语音对话（端口 8010）
│  │  ├─ voice_service.py               # FastAPI 服务实现（/api/v1/asr、/tts、/voice/chat、/health、/metrics）
│  │  ├─ verify_api.py                  # 接口验证脚本（生成 verification_report.json）
│  │  ├─ start_services.ps1             # 一键启动/停止上游服务（8000/8003）与本服务（8010）
│  │  ├─ docs/api.md                    # 接口文档（请求参数、响应字段、示例、错误码）
│  │  ├─ verification_report.json       # 最近一次接口验证报告（成功率、延迟）
│  │  ├─ metrics.jsonl                  # 每次接口调用的指标记录
│  │  ├─ logs/                          # 服务运行日志（运行时生成）
│  │  └─ samples_output/                # 验证过程生成的 TTS 音频样本（运行时生成）
│  └─ voice-qa-service/                 # 语音问答服务：独立部署的问答 REST 服务（端口 8020）
│     ├─ app/
│     │  ├─ main.py                     # FastAPI 入口：生命周期、异常处理、Demo 页挂载
│     │  ├─ config.py                   # 环境变量与默认值（模型目录、ffmpeg、TTS/LLM 参数）
│     │  ├─ schemas.py                  # Pydantic 请求/响应模型
│     │  ├─ api/routes.py               # REST 路由：/ask、/ask/voice、/asr、/tts、/health、/metrics、/sessions、/media
│     │  ├─ core/errors.py              # 统一错误响应 {ok,error:{code,message}} 与异常处理
│     │  ├─ core/metrics.py             # 指标记录（JSONL）与成功率、P50/P95 聚合
│     │  ├─ core/media.py               # 合成音频落盘、数量上限与 TTL 清理
│     │  └─ services/
│     │     ├─ asr.py                   # FunASR + SenseVoiceSmall 推理（全局锁串行）
│     │     ├─ audio.py                 # ffmpeg 解码、重采样 16k mono、时长
│     │     ├─ dialogue.py              # 多轮会话存储（TTL 1800s、最多 8 轮）
│     │     ├─ llm.py                   # LLM Provider 抽象：OpenAI 兼容（DeepSeek 等）+ 规则引擎兜底
│     │     └─ tts.py                   # Edge TTS 合成，输出 mp3
│     ├─ web/index.html                 # 内置网页 Demo（打字 / 录音 / 播放 / 延迟展示）
│     ├─ scripts/
│     │  ├─ start.ps1                   # 启动服务（自动定位 venv、检查端口）
│     │  ├─ stop.ps1                    # 按启动记录停止服务
│     │  └─ smoke_test.py               # 端到端自检（文本问答 / ASR / TTS / 语音问答）
│     ├─ docs/
│     │  ├─ api-reference.md            # 接口文档（参数、响应、示例、错误码）
│     │  ├─ deployment.md               # 部署指南（系统结构图、反向代理、FAQ）
│     │  ├─ architecture.svg            # 系统结构图源文件
│     │  └─ screenshots/                # README 用截图（demo_page.png、architecture.png）
│     ├─ postman/
│     │  ├─ README.md                   # Postman 导入与调试说明
│     │  ├─ voice-qa-service.postman_collection.json
│     │  └─ voice-qa-service.postman_environment.json
│     ├─ requirements.txt               # 服务依赖
│     ├─ .env.example                   # 环境变量模板（复制为 .env 后填写 LLM_API_KEY）
│     ├─ .gitignore / .gitattributes    # 忽略运行时产物与密钥；统一换行符
│     └─ README.md                      # 服务说明（能力、快速开始、验证结果）
├─ web-client/                          # 前端页面（Vue 3 + Vite，端口 5173）
│  ├─ index.html
│  ├─ package.json / package-lock.json
│  ├─ vite.config.js                    # /api、/media 代理到 8010
│  └─ src/
│     ├─ main.js                        # 应用入口
│     ├─ App.vue                        # 页面入口：录音状态机、提交、会话、提示
│     ├─ api.js                         # 接口调用与错误提示
│     ├─ useRecorder.js                 # 麦克风录音（按压/锁定录音、电平、自动停止、设备选择）
│     ├─ styles.css                     # 页面样式
│     └─ components/                    # ChatHistory / RecordPanel / ReplyPanel / StatusBar
├─ reference/                           # 部署参考文件
│  ├─ requirements.txt                  # 上游依赖清单
│  ├─ config.yaml                       # 上游服务端配置模板
│  ├─ Deployment.md / Deployment_all.md # 上游部署说明
│  └─ jsdelivr-tree.json                # 模型/资源下载清单
└─ xiaozhi-esp32-server/                # 上游语音服务端（本地部署；已 gitignore，不纳入仓库）
   ├─ main/xiaozhi-server/              # 服务端源码
   │  ├─ app.py                         # WebSocket / HTTP 入口
   │  ├─ config.yaml                    # 服务端配置
   │  ├─ core/                          # 语音链路核心：ASR、TTS、LLM、VAD、音频编解码、WebSocket
   │  ├─ plugins_func/                  # 内置插件（音乐、天气等）
   │  ├─ models/SenseVoiceSmall/        # ASR 模型（model.pt，两个服务共用）
   │  ├─ data/                          # 运行数据与配置（.config.yaml 等）
   │  ├─ mcp_server_settings.json       # MCP 服务配置
   │  ├─ performance_tester.py          # 性能测试脚本
   │  └─ requirements.txt               # 上游依赖清单
   └─ .venv/                            # Python 3.11.5 独立环境（torch、funasr、edge-tts 等）
```

> 说明：`data/`、`logs/`、`samples_output/`、`web-client/dist/`、`__pycache__/` 为运行时或构建产物，未逐项展开；上游 `xiaozhi-server/` 还包含其自带的 `music/`、`test/`、`tests/`、`config/`、`docker-compose*.yml`、`agent-base-prompt.txt` 等目录与文件（原样保留，未改动）。`app/` 各包内另有 `__init__.py`。

## 运行环境

- Windows 10/11
- Python 3.11.5：位于 `xiaozhi-esp32-server/.venv`，无需全局安装
- Node.js + npm：用于前端
- Python 依赖已装好（site-packages 约 2.5GB）：torch 2.2.2+cpu、funasr 1.4.16、edge-tts 7.3.1、silero-vad、fastapi 0.165.1 等
- ffmpeg、libopus 已放入 venv（`.venv/Scripts/ffmpeg.exe`、`.venv/Scripts/opus.dll`），无需单独安装
- ASR 模型 `SenseVoiceSmall/model.pt`（892.9MB）已下载到 `xiaozhi-esp32-server/main/xiaozhi-server/models/SenseVoiceSmall/`

## 快速开始

### 1. 启动服务端（WebSocket 8000 / OTA 8003 / ASR-TTS REST 8010）

```powershell
powershell -File .\services/voice-dialog-service\start_services.ps1
```

启动后地址：

| 服务 | 地址 |
| --- | --- |
| ASR/TTS REST 验证服务 | <http://127.0.0.1:8010> |
| 接口在线文档（Swagger） | <http://127.0.0.1:8010/docs> |
| 健康检查 | <http://127.0.0.1:8010/api/v1/health> |
| 指标聚合 | <http://127.0.0.1:8010/api/v1/metrics> |
| 原项目 WebSocket | `ws://127.0.0.1:8000/xiaozhi/v1/` |
| 原项目 HTTP/OTA | <http://127.0.0.1:8003/xiaozhi/ota/> |

停止服务：

```powershell
powershell -File .\services/voice-dialog-service\start_services.ps1 -Stop
```

> 服务以后台方式运行（不弹控制台窗口），运行日志写入 `services/voice-dialog-service/logs/`：`xiaozhi-server.log` 为原项目日志，`rest-service.log` 为 REST 服务日志。

手动启动（可选）：

```powershell
# 原项目 WebSocket + OTA（工作目录必须是 main/xiaozhi-server）
cd .\xiaozhi-esp32-server\main\xiaozhi-server
..\..\.venv\Scripts\python.exe app.py

# ASR/TTS REST 验证服务
cd .\services/voice-dialog-service
..\..\xiaozhi-esp32-server\.venv\Scripts\python.exe -m uvicorn voice_service:app --host 127.0.0.1 --port 8010
```

### 2. 启动前端页面

```powershell
cd web-client
npm install         # 首次运行需要
npm run dev         # 打开 http://localhost:5173
npm run build       # 生产构建，产物在 web-client/dist
```

> Vite 开发服务器默认只绑定 `localhost`（IPv6 `::1`），请用 `http://localhost:5173` 访问；写成 `127.0.0.1:5173` 可能连不上。
>
> 麦克风只在 `localhost / 127.0.0.1 / HTTPS` 等安全上下文可用。页面上的识别、回复与语音全部来自本地部署的服务：Vite 开发服务器把 `/api` 与 `/media` 代理到 `http://127.0.0.1:8010`，因此必须先启动第 1 步的 REST 服务，否则页面会提示“语音服务未连接”。

### 3. 验证接口

```powershell
.\xiaozhi-esp32-server\.venv\Scripts\python.exe .\services\voice-dialog-service\verify_api.py
```

执行后更新 `services/voice-dialog-service/verification_report.json`（要求 REST 服务已启动）。

## 独立语音问答服务（services/voice-qa-service）

把 ASR、TTS、问答逻辑从原项目中拆出来**独立部署**：只保留“语音进、语音出”的核心能力，用 FastAPI 暴露标准 REST 接口，去掉 ESP32 音频编解码、WebSocket 双向通道、VAD 打断、OTA/MCP 等实时链路依赖。**不 import 原项目任何 `core/` 代码**，只复用已下载的模型文件。

![系统结构](services/voice-qa-service/docs/screenshots/architecture.png)

```powershell
# 终端 A：启动服务（前台运行、占用当前窗口；Ctrl+C 或 stop.ps1 停止）
cd services\voice-qa-service
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1      # 默认 http://127.0.0.1:8020

# 终端 B：自检与停止
powershell -ExecutionPolicy Bypass -File .\scripts\stop.ps1
..\..\xiaozhi-esp32-server\.venv\Scripts\python.exe .\scripts\smoke_test.py --audio "<音频路径>"
```

| 能力 | 接口 | 说明 |
| --- | --- | --- |
| 文本问答 | `POST /api/v1/ask` | DeepSeek 等大模型回答，可同时返回语音 |
| 语音问答 | `POST /api/v1/ask/voice` | 一次请求完成 ASR → LLM → TTS |
| 语音识别 | `POST /api/v1/asr` | FunASR + SenseVoiceSmall，本地 CPU |
| 语音合成 | `POST /api/v1/tts` | Edge TTS，返回 mp3 |
| 会话管理 | `GET/DELETE /api/v1/sessions/{id}` | 多轮上下文，30 分钟 TTL |
| 健康/指标 | `GET /api/v1/health`、`/api/v1/metrics` | 就绪状态、成功率、P50/P95 |
| 网页 Demo | `GET /` | 浏览器直接打字/录音验证 |
| Swagger | `GET /docs` | 在线调试全部接口 |

本机实测 `smoke_test.py` **14/14 通过**（2026-12-10，Windows 11 / CPU）：文本问答 5.5~6.5s、ASR 0.8~1.0s、TTS 7~12s、语音问答端到端 14s 左右、冷启动约 17.6s。耗时受跨境网络影响会有波动，TTS 延迟主要来自 Edge TTS 在线合成。

相关文档：[services/voice-qa-service/README.md](services/voice-qa-service/README.md)、[接口文档](services/voice-qa-service/docs/api-reference.md)、[部署指南](services/voice-qa-service/docs/deployment.md)、[Postman 集合](services/voice-qa-service/postman)。

![网页 Demo](services/voice-qa-service/docs/screenshots/demo_page.png)

## 功能说明

**前端页面（web-client/）**

- 按住「录制」按钮录音，松开发送；快速点按可锁定录音（最长 60s）；Esc 取消
- 真实识别与合成：录音以 `file` 字段上传 `/api/v1/voice/chat`，界面展示 FunASR 识别文本、识别/合成耗时，并自动播放 EdgeTTS 合成音频
- 对话历史：显示识别/合成耗时，支持重播语音（历史上限 60 条，保存在浏览器 localStorage）
- 语音回复卡片：播放/暂停、进度拖动、下载音频
- 系统状态：服务连接状态、ASR/TTS Provider、本轮总耗时

**服务端（xiaozhi-esp32-server/ + services/voice-dialog-service/）**

- ASR：FunASR SenseVoiceSmall（CPU 推理，支持中/英/日等）
- TTS：EdgeTTS 在线合成（默认音色 zh-CN-XiaoxiaoNeural）
- REST 接口：`/api/v1/asr`、`/api/v1/tts`、`/api/v1/voice/chat`、`/api/v1/health`、`/api/v1/metrics`
- 原项目 WebSocket 设备接入服务：`ws://127.0.0.1:8000/xiaozhi/v1/`（hello 握手已验证）
- 指标记录：`metrics.jsonl` 记录每次调用，`/api/v1/metrics` 聚合成功率与延迟分位

## 接口文档

完整请求参数、响应字段、示例与错误码见 [接口文档](services/voice-dialog-service/docs/api.md)；也可直接访问在线 Swagger：<http://127.0.0.1:8010/docs>。

## 已知限制

- 原项目 LLM（ChatGLMLLM）未配置智谱 API Key，启动日志有非致命告警（不影响 REST / 语音问答服务）；`services/voice-dialog-service` 的 `voice/chat` 回复文本仍为服务端回显（`你说的是：<识别文本>`）。**真实大模型问答已在 `services/voice-qa-service` 中实现**（`/api/v1/ask`，默认 DeepSeek，无 key 时规则引擎兜底）。
- `services/voice-qa-service` 的 ASR 为全局锁串行推理（单句约 1s），高并发需多实例 + 负载均衡；EdgeTTS 走外网，跨境约 7~12s。
- 前端没有离线 Mock：REST 服务（8010）未启动时页面只能提示连接失败，无法演示。需要演示时先执行 `start_services.ps1`。
- 页面通过 Vite 代理访问接口；若直接部署 `web-client/dist`，需用 Nginx 把 `/api`、`/media` 反代到 8010（`vite.config.js` 中已配置 preview 代理，`npm run preview` 可直接用）。
- 原项目完整语音对话链路（VAD 断句、流式 ASR/LLM/TTS、实时打断）需真实 WebSocket 客户端持续推流，目前只验证了 hello 握手与独立 REST 接口。
- ASR 为 CPU 推理（约 0.85s / 5.6s 音频）；TTS 依赖 Microsoft 在线服务，跨境网络波动大时会超过 10s。
- REST 服务无鉴权，仅监听 `127.0.0.1`。

## 部署复现（更换机器时参考）

1. 原项目源码：下载 xinnan-tech/xiaozhi-esp32-server，取 `main/xiaozhi-server` 放入 `xiaozhi-esp32-server/main/xiaozhi-server`。
2. Python 环境：`py -3.11 -m venv xiaozhi-esp32-server\.venv`；`pip install -r reference\requirements.txt`（清华源）；`pip install fastapi imageio-ffmpeg`。
3. ffmpeg：把 `site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v9.0.2.exe` 复制为 `.venv\Scripts\ffmpeg.exe`。
4. libopus：下载 conda-forge 的 libopus，把 `Library/bin/opus.dll` 复制到 `.venv\Scripts\opus.dll` 与 `.venv\Lib\site-packages\opus.dll`。
5. `sitecustomize.py`：在 `.venv\Lib\site-packages\sitecustomize.py` 中把 `.venv\Scripts` 加入 PATH/DLL 目录，保证 opus 与 ffmpeg 能被找到。
6. 模型：下载 `https://modelscope.cn/models/iic/SenseVoiceSmall/resolve/master/model.pt` 到 `main/xiaozhi-server/models/SenseVoiceSmall/model.pt`。
7. 配置：在 `main/xiaozhi-server/data/.config.yaml` 配置 `server.ip=127.0.0.1`、`port=8000`、`http_port=8003`，`selected_module` 选择 ASR=FunASR、VAD=SileroVAD、TTS=EdgeTTS。
8. 启动并验证：执行启动脚本或手动命令；运行 `verify_api.py` 重新生成验证报告。
9. 语音问答服务：`cd services\voice-qa-service` → `copy .env.example .env`（填 `LLM_API_KEY`，不填则规则引擎兜底）→ 用同一个 venv 执行 `powershell -File scripts\start.ps1`。模型目录会自动在 `models/SenseVoiceSmall` 与仓库根目录 `xiaozhi-esp32-server/...` 中查找，也可用 `ASR_MODEL_DIR` 指定；完整步骤与反向代理、FAQ 见 [services/voice-qa-service/docs/deployment.md](services/voice-qa-service/docs/deployment.md)。

