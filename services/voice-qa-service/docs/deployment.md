# 部署指南 · 小智语音问答服务

本文档面向“拿到源码后从零部署”的场景，覆盖环境准备、安装、配置、启动、验证、反向代理与常见问题。

- 服务名称：小智语音问答服务
- 版本：v1.0.0
- 默认地址：`http://127.0.0.1:8020`
- 技术栈：Python 3.10 / 3.11（已验证）/ FastAPI / Uvicorn / FunASR / Edge TTS / ffmpeg

---

## 1. 系统结构图

```mermaid
flowchart LR
    U["web-client / Postman / 业务系统"] --> R["REST 层<br/>/ask /ask/stream /ask/voice /asr /tts<br/>/health /metrics /sessions /media"]
    subgraph svc["voice-qa-service · FastAPI · :8020"]
        R
        D["会话管理<br/>TTL 1800s · 8 轮上下文"]
        P["LLM Provider<br/>OpenAI 兼容 + 规则兜底"]
        A1["ASR 适配<br/>ffmpeg → 16k PCM → FunASR"]
        T1["TTS 适配<br/>Edge TTS → mp3"]
    end
    R --> D
    R --> P
    R --> A1
    R --> T1
    P --> M["大模型 API（DeepSeek 等）"]
    A1 --> MD["SenseVoiceSmall model.pt"]
    A1 --> FF["ffmpeg"]
    T1 --> ET["Edge TTS（在线）"]
```

> 矢量源文件：[architecture.svg](architecture.svg)

请求链路（语音问答）：

```text
浏览器/客户端
   │  POST /api/v1/ask/voice  (multipart: webm/mp3/wav…)
   ▼
FastAPI 路由层 ──► ffmpeg 解码为 16kHz 单声道 PCM
   │
   ├─► ASR 适配层（FunASR + SenseVoiceSmall，本地 CPU）──► 文本 + 语种 + 情感
   ├─► 问答引擎（会话历史 + 系统提示词）──► LLM Provider（OpenAI 兼容协议）
   │                                          ├─ 在线：DeepSeek / 通义 / 豆包
   │                                          └─ 兜底：规则引擎（无 key/超时）
   └─► TTS 适配层（Edge TTS）──► mp3 落盘 data/media ──► 返回 audio.url
```

---

## 2. 环境要求

| 项目 | 要求 | 说明 |
| --- | --- | --- |
| 操作系统 | Windows 10/11、Linux、macOS | 本文以 Windows 为例，Linux 命令等价 |
| Python | 3.10 ~ 3.12 | 开发验证使用 3.11.5 |
| 内存 | ≥ 4GB 可用 | SenseVoiceSmall 加载后常驻约 1GB |
| 磁盘 | ≥ 3GB | 依赖（含 torch CPU 版）约 1.5GB + 模型约 900MB |
| ffmpeg | 任意较新版本 | 语音输入解码依赖；纯文本问答不需要 |
| 网络 | 可访问大模型 API 与 Edge TTS | 语音问答需要外网 |

> 不需要 GPU，ASR 在本机 CPU 上约 1 秒识别一句话。

---

## 3. 安装

### 3.1 获取代码并创建虚拟环境

```powershell
cd services/voice-qa-service
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
python -m pip install -U pip
```

### 3.2 安装 PyTorch（CPU 版）

```powershell
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
```

> 已有 GPU 环境可安装对应 CUDA 版本，但本服务默认按 CPU 推理（`device: "cpu"`）。

### 3.3 安装其余依赖

```powershell
pip install -r requirements.txt
```

只部署文本问答时，可只安装：

```powershell
pip install fastapi uvicorn python-multipart httpx edge-tts pydantic
```

### 3.4 准备 SenseVoiceSmall 模型（ASR 必填）

模型目录需包含 `model.pt`、`config.yaml`、`chn_jpn_yue_eng_ko_spectok.bpe.model` 等文件。三选一：

**方式 A：从已有部署复制（最快）**

```powershell
# 例如从 xiaozhi-esp32-server 复制到本服务的 models 目录
xcopy /E /I ..\..\xiaozhi-esp32-server\main\xiaozhi-server\models\SenseVoiceSmall models\SenseVoiceSmall
```

**方式 B：ModelScope 下载**

```powershell
pip install modelscope
python -c "from modelscope import snapshot_download; print(snapshot_download('iic/SenseVoiceSmall', local_dir='models/SenseVoiceSmall'))"
```

**方式 C：已有的其他目录**，通过环境变量指向：

```powershell
$env:ASR_MODEL_DIR = "D:\models\SenseVoiceSmall"
```

查找顺序：`ASR_MODEL_DIR` → `./models/SenseVoiceSmall` → 仓库根目录的 `xiaozhi-esp32-server/.../SenseVoiceSmall`。

### 3.5 安装 ffmpeg

- Windows：下载 <https://www.gyan.dev/ffmpeg/builds/> 解压，把 `bin` 加入 PATH；或把 `ffmpeg.exe` 放到虚拟环境 `Scripts\` 目录下。
- Linux：`sudo apt install ffmpeg`
- 校验：`ffmpeg -version`，或在 `/api/v1/health` 中确认 `"ffmpeg": true`。

---

## 4. 配置

复制模板并按需修改：

```powershell
copy .env.example .env
```

`app/config.py` 会读取 `.env`（真实环境变量优先，不会被 `.env` 覆盖）。

### 4.1 配置项全表

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | 监听地址；需要局域网访问改为 `0.0.0.0` |
| `PORT` | `8020` | 监听端口 |
| `API_KEY` | 空 | 设置后所有业务接口需带 `X-API-Key` 头 |
| `MAX_UPLOAD_MB` | `25` | 上传音频大小上限 |
| `ASR_MODEL_DIR` | 自动探测 | SenseVoiceSmall 目录 |
| `ASR_LANGUAGE` | `auto` | 默认识别语种 |
| `ASR_WARMUP` | `true` | 启动时预加载模型（含模型加载，冷启动约 17.6s；首个语音请求更快） |
| `FFMPEG_BIN` | 自动探测 | ffmpeg 可执行文件路径 |
| `TTS_VOICE` | `zh-CN-XiaoxiaoNeural` | 默认音色 |
| `TTS_RATE` | `0` | 语速百分比，-100 ~ +100 |
| `TTS_VOLUME` | `0` | 音量百分比，-100 ~ +100 |
| `TTS_TIMEOUT_S` | `60` | 单次合成超时 |
| `TTS_SPEAK_MAX_CHARS` | `300` | 回复超过该字数时只播报前 N 字 |
| `LLM_PROVIDER` | `auto` | `auto` / `openai` / `ollama` / `rule` |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容端点 |
| `LLM_API_KEY` | 空 | 为空时自动走规则引擎（`degraded=true`） |
| `LLM_MODEL` | `deepseek-flash` | 模型 id，需与服务商一致 |
| `LLM_TEMPERATURE` | `0.6` | 采样温度 |
| `LLM_MAX_TOKENS` | `2000` | 输出 token 上限（约 600 汉字，含推理 token 余量） |
| `LLM_TIMEOUT_S` | `30` | 大模型请求超时 |
| `MAX_HISTORY_TURNS` | `8` | 每个会话带入的历史轮数 |
| `SESSION_TTL_S` | `1800` | 会话闲置过期秒数 |
| `MAX_SESSIONS` | `500` | 内存中最大会话数 |
| `MEDIA_TTL_S` | `3600` | 合成音频保留秒数 |
| `MEDIA_MAX_FILES` | `200` | 音频文件数量上限 |
| `SYSTEM_PROMPT` | 内置 | 覆盖“小智”人设提示词 |

### 4.2 切换大模型服务商

只要兼容 OpenAI `POST /chat/completions`，改三个变量即可，无需改代码：

| 服务商 | `LLM_BASE_URL` | `LLM_MODEL` 示例 |
| --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat`、`deepseek-flash` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| 豆包（火山方舟） | `https://ark.cn-beijing.volces.com/api/v3` | 接入点 ID |
| 智谱 | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| 本地 Ollama | `http://127.0.0.1:11434/v1` | `qwen2.5:7b`（key 随便填） |

> 注意：模型名必须与服务商实际提供的 id 完全一致，否则会返回 404 并触发兜底。

---

## 5. 启动与停止

### 5.1 一键启动（Windows）

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
# 自定义端口
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -Port 8030
# 开发模式（热重载 + debug 日志）
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -Dev
```

脚本会依次尝试 `.venv`、仓库根目录 `xiaozhi-esp32-server\.venv`、系统 `python`。

### 5.2 手动启动

```powershell
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8020
```

Linux：

```bash
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8020
```

生产环境加 `--workers 1`（ASR 模型是进程内单例，不建议多 worker；需要并发时用多实例 + 负载均衡）。

### 5.3 停止

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1 -Port 8020
```

### 5.4 注册为系统服务（可选）

**Windows（NSSM）**

```powershell
nssm install XiaozhiQA "C:\path\to\voice-qa-service\.venv\Scripts\python.exe" "-m uvicorn app.main:app --host 0.0.0.0 --port 8020"
nssm set XiaozhiQA AppDirectory "C:\path\to\voice-qa-service"
nssm start XiaozhiQA
```

**Linux（systemd）**

```ini
# /etc/systemd/system/xiaozhi-qa.service
[Unit]
Description=Xiaozhi Voice QA Service
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/voice-qa-service
ExecStart=/opt/voice-qa-service/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8020
Restart=always
Environment=PYTHONIOENCODING=utf-8

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now xiaozhi-qa
```

### 5.5 Nginx 反向代理（可选）

```nginx
server {
    listen 80;
    server_name voice.example.com;

    client_max_body_size 30m;

    location / {
        proxy_pass http://127.0.0.1:8020;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 180s;
        proxy_send_timeout 180s;
    }
}
```

> 语音问答端到端可能超过 60 秒（网络差时 TTS 较慢），务必调大 `proxy_read_timeout`。

---

## 6. 验证部署

### 6.1 健康检查

```powershell
curl http://127.0.0.1:8020/api/v1/health
```

关注三个字段：`asr.ready=true`、`llm.api_key_configured`、`ffmpeg=true`。

### 6.2 前端页面（web-client）

本服务只提供 REST 接口，浏览器界面在仓库根目录 `web-client/`：

```powershell
cd web-client
npm install
npm run dev        # http://localhost:5173
```

页面会把 `/api`、`/media` 代理到 `http://127.0.0.1:8020`。打开后：点右侧竖条「语音与设置」可展开/收起设置抽屉（非弹窗、无遮罩），看到服务与模型状态；输入问题回车即可得到逐字流式回答，回答结束后语音自动播放（对话区下方有常驻播放条，抽屉收起也能收听）；点击麦克风说话、再次点击结束，会自动走 ASR → 流式问答链路。

### 6.3 端到端脚本

```powershell
.venv\Scripts\python scripts\smoke_test.py --audio test.mp3
```

覆盖健康检查、文本问答、多轮上下文、会话查询、TTS、带语音的问答、音频下载、ASR、语音问答、异常处理、指标共 14 项断言，全部通过时退出码为 0。产物写入 `data/smoke/`。

### 6.4 Swagger 手工调试

打开 <http://127.0.0.1:8020/docs>，直接点 “Try it out” 调用任意接口；`/redoc` 为只读文档视图。

---

## 7. 运行产物

| 路径 | 内容 | 清理策略 |
| --- | --- | --- |
| `data/logs/service.log` | 运行日志（5MB 轮转，保留 3 份） | 自动轮转 |
| `data/metrics.jsonl` | 每次调用的接口、耗时、错误码 | 按需手工归档 |
| `data/media/*.mp3` | TTS 合成音频 | 1 小时 / 200 个上限，后台每 5 分钟清理 |
| `data/smoke/` | 冒烟测试产物 | 可随时删除 |

---

## 8. 常见问题（FAQ）

**Q1：启动报 `RuntimeError: NOT_FOUND: "...chn_jpn_yue_eng_ko_spectok.bpe.model"`**
sentencepiece 在 Windows 上用窄字符打开文件，**绝对路径含中文时会失败**。本服务已做兼容（检测到非 ASCII 路径时临时切到模型父目录用相对路径加载）。若仍失败，把模型放到纯英文路径并用 `ASR_MODEL_DIR` 指过去。

**Q2：`/api/v1/health` 显示 `asr.ready=false`**
模型未加载完或加载失败。看 `data/logs/service.log` 中 `asr warmup failed` 的具体原因；常见是模型文件缺失或内存不足。此时语音接口返回 503 `ASR_NOT_READY`，文本问答仍可用。

**Q3：语音接口报 `AUDIO_DECODE_FAILED`**
ffmpeg 未安装或不在 PATH。确认 `/api/v1/health` 的 `ffmpeg` 为 `true`；或设置 `FFMPEG_BIN` 指向可执行文件。

**Q4：回答很快返回但 `degraded=true`**
没有配置 `LLM_API_KEY`（或 key 无效/超时），已由规则引擎兜底。检查 `/api/v1/health` 的 `llm` 段与日志中的 `llm failed` 记录。

**Q5：大模型返回 404 / `model not found`**
`LLM_MODEL` 与服务商实际模型 id 不一致。可用 `curl https://api.deepseek.com/v1/models -H "Authorization: Bearer $KEY"` 查询可用列表。

**Q6：TTS 偶发失败或很慢**
Edge TTS 依赖外网，跨境网络抖动会导致 5~15 秒。服务已内置 60 秒超时 + 1 次重试；可将 `TTS_VOICE` 换成其他神经音色多试几个，或在生产环境替换为本地 TTS（改 `app/services/tts.py` 一个类即可）。

**Q7：上传录音报 413**
默认 25MB 上限，调大 `MAX_UPLOAD_MB`；若走 Nginx，同时调大 `client_max_body_size`。

**Q8：前端跨域被拦**
服务已开启 CORS（默认 `*`）。若用 `API_KEY`，跨域请求需要在 `Access-Control-Allow-Headers` 中包含 `X-API-Key`（当前为 `*`，已覆盖）。

**Q9：端口被占用**
`netstat -ano | findstr :8020` 找到 PID 后结束进程，或用 `-Port` 换端口。

**Q10：多个用户并发说话会不会把 CPU 打满**
ASR 推理有全局锁串行执行，单句约 1 秒；高并发请部署多个实例并用 Nginx 负载均衡，同时各自加载一份模型（每实例约 1GB 内存）。

**Q11：运行 `scripts\start.ps1` 报“字符串缺少终止符”或“缺少右 }”**
Windows PowerShell 5.1 读取**无 BOM 的 UTF-8** 脚本时，会按系统代码页（中文系统为 GBK）解析，中文注释/字符串被打乱，导致语法错误。本仓库的两个 `.ps1` 已保存为 **UTF-8 with BOM**（文件首行有说明），用编辑器另存时请保留 BOM：VS Code 右下角编码处选择 “Save with Encoding → UTF-8 with BOM”。也可以改用 PowerShell 7（`pwsh`，默认 UTF-8）执行。同类问题还会导致中文日志在控制台显示成乱码，`start.ps1` 已把控制台输出统一为 UTF-8。

---

## 9. 交付清单

- [x] 独立服务源码（`app/` 全部模块，无原项目 import）
- [x] 统一 REST API（文本问答 / 语音问答 / ASR / TTS / 会话 / 健康 / 指标）
- [x] 浏览器前端（仓库根目录 `web-client/`，Vue 3 + Vite，独立于本服务部署）
- [x] 接口文档（本目录 `api-reference.md` + Swagger `/docs`）
- [x] Postman 集合与环境（`postman/`）
- [x] 部署指南（本文档，含系统结构图）
- [x] 端到端冒烟脚本（`scripts/smoke_test.py`，14 项断言）
- [x] 启动/停止脚本（`scripts/start.ps1`、`scripts/stop.ps1`）
- [x] 配置模板与忽略规则（`.env.example`、`.gitignore`）
