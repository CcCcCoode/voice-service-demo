r"""xiaozhi-esp32-server 本地 ASR/TTS REST 验证服务。

复用原项目 main/xiaozhi-server 的配置加载与 ASR / TTS provider：
  - ASR: FunASR(SenseVoiceSmall)  -> core.providers.asr.fun_local.ASRProvider
  - TTS: EdgeTTS(zh-CN-XiaoxiaoNeural) -> core.providers.tts.edge.TTSProvider

启动（工作目录任意，脚本内部会切到原项目目录）:
  <repo>\xiaozhi-esp32-server\.venv\Scripts\python.exe -m uvicorn voice_service:app --host 127.0.0.1 --port 8010
或:
  <repo>\xiaozhi-esp32-server\.venv\Scripts\python.exe voice_service.py
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVICE_DIR.parent.parent
XIAOZHI_SERVER = (REPO_ROOT / "xiaozhi-esp32-server" / "main" / "xiaozhi-server").resolve()
TMP_DIR = XIAOZHI_SERVER / "tmp"
METRICS_FILE = SERVICE_DIR / "metrics.jsonl"

# 原项目内部大量使用相对路径（models/、tmp/、data/），必须切到其根目录
os.chdir(XIAOZHI_SERVER)
sys.path.insert(0, str(XIAOZHI_SERVER))

import uvicorn  # noqa: E402
from fastapi import FastAPI, File, Form, HTTPException, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from config.settings import load_config  # noqa: E402
from core.utils.modules_initialize import initialize_asr, initialize_tts  # noqa: E402

HOST = os.environ.get("XZ_REST_HOST", "127.0.0.1")
PORT = int(os.environ.get("XZ_REST_PORT", "8010"))
START_TIME = time.time()

_asr_lock = asyncio.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def record_metric(endpoint: str, ok: bool, latency_ms: float, detail: dict | None = None) -> None:
    row = {
        "ts": _now(),
        "endpoint": endpoint,
        "ok": ok,
        "latency_ms": round(latency_ms, 1),
        "detail": detail or {},
    }
    try:
        with METRICS_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def ffmpeg_to_pcm16k(data: bytes, filename: str) -> tuple[bytes, float]:
    """任意常见音频 -> 16kHz/单声道/16bit PCM，返回 PCM 与时长（秒）。"""
    suffix = Path(filename or "audio.wav").suffix or ".wav"
    fd, src = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", src, "-f", "s16le",
             "-ac", "1", "-ar", "16000", "-acodec", "pcm_s16le", "-"],
            capture_output=True,
            timeout=180,
        )
        if proc.returncode != 0:
            raise HTTPException(
                status_code=422,
                detail="音频解码失败，请上传 wav/mp3/m4a/ogg/webm 文件：" + proc.stderr.decode("utf-8", "ignore")[-300:],
            )
        pcm = proc.stdout
        if not pcm:
            raise HTTPException(status_code=422, detail="音频为空或无法解码")
        return pcm, len(pcm) / (16000 * 2)
    finally:
        try:
            os.unlink(src)
        except OSError:
            pass


async def transcribe(pcm: bytes, language: str = "auto") -> dict:
    async with _asr_lock:
        t0 = time.perf_counter()
        text, _file = await app.state.asr.speech_to_text_wrapper(
            [pcm], session_id="rest-" + uuid.uuid4().hex[:8]
        )
        latency = (time.perf_counter() - t0) * 1000
    if text is None or text == "":
        raise HTTPException(status_code=502, detail="ASR 识别失败或未识别到文本")
    if isinstance(text, dict):
        # fun_local 返回 {"content": ..., "language": ..., "emotion": ...}，对外主字段用 content
        text = text.get("content") or json.dumps(text, ensure_ascii=False)
    return {"text": text, "language": language, "latency_ms": round(latency, 1)}


async def synthesize(text: str) -> dict:
    out_name = f"tts-rest-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:10]}.mp3"
    out_path = TMP_DIR / out_name
    t0 = time.perf_counter()
    try:
        await app.state.tts.text_to_speak(text, str(out_path))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"TTS 合成失败: {exc}") from exc
    latency = (time.perf_counter() - t0) * 1000
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise HTTPException(status_code=502, detail="TTS 未生成音频文件")
    return {
        "audio_url": f"http://{HOST}:{PORT}/media/{out_name}",
        "audio_path": str(out_path),
        "format": "mp3",
        "size_bytes": out_path.stat().st_size,
        "latency_ms": round(latency, 1),
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    config = await load_config()
    app.state.config = config
    app.state.model_dir = config["ASR"][config["selected_module"]["ASR"]].get("model_dir")
    app.state.voice = config["TTS"][config["selected_module"]["TTS"]].get("voice")
    app.state.asr = initialize_asr(config)
    app.state.tts = initialize_tts(config)
    app.state.ready = True
    yield
    app.state.ready = False


app = FastAPI(
    title="xiaozhi-esp32-server ASR/TTS 验证服务",
    version="1.0.0",
    description="复用 xiaozhi-esp32-server 的 FunASR(SenseVoiceSmall) 与 EdgeTTS，提供 HTTP 语音输入/输出接口，用于服务器侧模拟语音交互验证。",
    lifespan=lifespan,
)

# 允许前端直连（开发时走 Vite 代理，此配置用于静态页面直接访问 8010 或局域网调试）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Latency-Ms", "X-Audio-Url", "X-Voice", "Content-Disposition"],
)
app.mount("/media", StaticFiles(directory=str(TMP_DIR)), name="media")


@app.get("/", include_in_schema=False)
async def index():
    return {
        "service": "xiaozhi-esp32-server ASR/TTS REST 验证服务",
        "version": "1.0.0",
        "docs": f"http://{HOST}:{PORT}/docs",
        "endpoints": ["/api/v1/health", "/api/v1/asr", "/api/v1/tts", "/api/v1/voice/chat", "/api/v1/metrics"],
    }


@app.get("/api/v1/health", tags=["system"])
async def health():
    cfg = app.state.config
    ffmpeg_ok = subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode == 0
    return {
        "status": "ok" if getattr(app.state, "ready", False) else "starting",
        "uptime_s": round(time.time() - START_TIME, 1),
        "asr": {
            "provider": "fun_local",
            "module": cfg["selected_module"]["ASR"],
            "model_dir": app.state.model_dir,
            "device": "cpu",
        },
        "tts": {"provider": "edge", "module": cfg["selected_module"]["TTS"], "voice": app.state.voice},
        "ffmpeg": ffmpeg_ok,
        "python": sys.version.split()[0],
        "time": _now(),
    }


@app.post("/api/v1/asr", tags=["asr"])
async def asr_api(
    file: UploadFile = File(..., description="音频文件：wav/mp3/m4a/ogg/webm"),
    language: str = Form("auto", description="auto / zh / en / ja / ko / yue"),
):
    """语音识别：上传音频，返回识别文本与耗时。"""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="上传的音频为空")
    t0 = time.perf_counter()
    pcm, duration = ffmpeg_to_pcm16k(data, file.filename or "audio.wav")
    result = await transcribe(pcm, language)
    total_ms = (time.perf_counter() - t0) * 1000
    record_metric("asr", True, total_ms, {"duration_s": round(duration, 2), "chars": len(result["text"])})
    return {
        "ok": True,
        "text": result["text"],
        "language": language,
        "audio_duration_s": round(duration, 3),
        "latency_ms": round(total_ms, 1),
        "asr_latency_ms": result["latency_ms"],
        "model": "SenseVoiceSmall",
    }


@app.post("/api/v1/tts", tags=["tts"])
async def tts_api(
    text: str = Form(..., description="待合成文本，UTF-8"),
    voice: str = Form("", description="可选：覆盖默认音色，如 zh-CN-XiaoxiaoNeural / zh-CN-YunxiNeural"),
):
    """语音合成：返回 mp3 音频（binary），响应头带耗时与音频 URL。"""
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="text 不能为空")
    t0 = time.perf_counter()
    if voice and voice != app.state.voice:
        cfg = json.loads(json.dumps(app.state.config))
        cfg["TTS"]["EdgeTTS"]["voice"] = voice
        from core.utils.modules_initialize import initialize_tts as _init_tts

        tts_provider = _init_tts(cfg)
    else:
        tts_provider = app.state.tts
    out_name = f"tts-rest-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:10]}.mp3"
    out_path = TMP_DIR / out_name
    try:
        await tts_provider.text_to_speak(text, str(out_path))
    except Exception as exc:  # noqa: BLE001
        record_metric("tts", False, (time.perf_counter() - t0) * 1000, {"error": str(exc)[:200]})
        raise HTTPException(status_code=502, detail=f"TTS 合成失败: {exc}") from exc
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise HTTPException(status_code=502, detail="TTS 未生成音频文件")
    total_ms = (time.perf_counter() - t0) * 1000
    record_metric("tts", True, total_ms, {"chars": len(text)})
    return FileResponse(
        str(out_path),
        media_type="audio/mpeg",
        filename=out_name,
        headers={
            "X-Latency-Ms": str(round(total_ms, 1)),
            "X-Audio-Url": f"http://{HOST}:{PORT}/media/{out_name}",
            "X-Voice": voice or app.state.voice,
        },
    )


@app.post("/api/v1/voice/chat", tags=["end-to-end"])
async def voice_chat(
    file: UploadFile = File(..., description="语音输入音频文件（模拟麦克风输入）"),
    reply: str = Form("", description="可选：指定回复文本；留空则回显“你说的是：<识别文本>”"),
    language: str = Form("auto"),
):
    """端到端模拟：语音输入 -> ASR -> 文本回复 -> TTS -> 返回识别文本与语音地址。"""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="上传的音频为空")
    t0 = time.perf_counter()
    pcm, duration = ffmpeg_to_pcm16k(data, file.filename or "audio.wav")
    asr_result = await transcribe(pcm, language)
    reply_text = (reply or "").strip() or f"你说的是：{asr_result['text']}"
    tts_result = await synthesize(reply_text)
    total_ms = (time.perf_counter() - t0) * 1000
    record_metric("voice_chat", True, total_ms, {"audio_s": round(duration, 2)})
    return {
        "ok": True,
        "input": {"audio_duration_s": round(duration, 3)},
        "asr": {"text": asr_result["text"], "language": language, "latency_ms": asr_result["latency_ms"]},
        "reply": {"text": reply_text},
        "tts": {
            "audio_url": tts_result["audio_url"],
            "format": "mp3",
            "size_bytes": tts_result["size_bytes"],
            "latency_ms": tts_result["latency_ms"],
        },
        "timings": {
            "asr_ms": asr_result["latency_ms"],
            "tts_ms": tts_result["latency_ms"],
            "total_ms": round(total_ms, 1),
        },
    }


@app.get("/api/v1/metrics", tags=["system"])
async def metrics():
    """聚合已记录请求的耗时指标（按 endpoint 分组）。"""
    rows = []
    if METRICS_FILE.exists():
        for line in METRICS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    summary = {}
    for row in rows:
        ep = row["endpoint"]
        bucket = summary.setdefault(ep, {"count": 0, "ok": 0, "latencies": []})
        bucket["count"] += 1
        if row.get("ok"):
            bucket["ok"] += 1
        bucket["latencies"].append(row["latency_ms"])
    result = {}
    for ep, bucket in summary.items():
        lat = sorted(bucket.pop("latencies"))
        n = len(lat)

        def pct(p: float) -> float:
            idx = min(n - 1, max(0, int(round((n - 1) * p))))
            return round(lat[idx], 1)

        result[ep] = {
            **bucket,
            "avg_ms": round(sum(lat) / n, 1),
            "p50_ms": pct(0.5),
            "p95_ms": pct(0.95),
            "max_ms": lat[-1],
            "min_ms": lat[0],
        }
    return {"total_requests": len(rows), "by_endpoint": result}


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
