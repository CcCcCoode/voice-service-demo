"""FastAPI 应用入口：装配 ASR / TTS / 问答引擎，提供 REST 接口与内置演示页。"""

from __future__ import annotations

import asyncio
import logging
import logging.handlers
import sys
import time
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import router
from app.config import (
    LOG_DIR,
    MEDIA_DIR,
    METRICS_FILE,
    SERVICE_DIR,
    SERVICE_NAME,
    VERSION,
    ensure_dirs,
    load_settings,
)
from app.core.errors import ErrorCode, ServiceError
from app.core.media import MediaStore
from app.core.metrics import MetricsStore, now_iso
from app.services.asr import ASRService
from app.services.audio import decode_to_pcm, probe_ffmpeg
from app.services.dialogue import DialogueEngine
from app.services.llm import build_provider
from app.services.tts import TTSService

ensure_dirs()
logger = logging.getLogger("voice-qa")


def setup_logging() -> None:
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / "service.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(stream)
    logger.addHandler(file_handler)
    logger.propagate = False


async def _cleanup_loop(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(300)
        try:
            removed = app.state.media.cleanup()
            if removed:
                logger.info("media cleanup removed %s files", removed)
        except Exception:  # noqa: BLE001
            logger.exception("media cleanup failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    settings = load_settings()

    app.state.settings = settings
    app.state.started_at = time.time()
    app.state.python_version = sys.version.split()[0]
    app.state.ffmpeg_ok = probe_ffmpeg(settings.ffmpeg_bin)
    app.state.decode_audio = partial(decode_to_pcm, ffmpeg_bin=settings.ffmpeg_bin)
    app.state.metrics = MetricsStore(METRICS_FILE)
    app.state.media = MediaStore(MEDIA_DIR, settings.media_ttl_s, settings.media_max_files)

    app.state.asr = ASRService(settings.asr_model_dir, settings.asr_language)
    app.state.tts = TTSService(
        default_voice=settings.tts_voice,
        rate=settings.tts_rate,
        volume=settings.tts_volume,
        timeout_s=settings.tts_timeout_s,
    )
    app.state.provider = build_provider(settings)
    app.state.engine = DialogueEngine(
        provider=app.state.provider,
        system_prompt=settings.system_prompt,
        max_history_turns=settings.max_history_turns,
        session_ttl_s=settings.session_ttl_s,
        max_sessions=settings.max_sessions,
        speak_max_chars=settings.tts_speak_max_chars,
    )

    logger.info("service starting: %s v%s", SERVICE_NAME, VERSION)
    logger.info("asr model dir: %s", settings.asr_model_dir)
    logger.info(
        "llm provider: %s (model=%s, key=%s)",
        getattr(app.state.provider, "name", "?"),
        getattr(app.state.provider, "model", "?"),
        "configured" if settings.llm_api_key else "missing -> rule fallback",
    )

    if not app.state.ffmpeg_ok:
        logger.warning("ffmpeg not found: %s（语音输入将不可用）", settings.ffmpeg_bin)

    if settings.asr_warmup:
        started_at = time.time()
        try:
            await app.state.asr.load_async()
            logger.info("asr model loaded in %.1fs", time.time() - started_at)
        except ServiceError as exc:
            logger.error("asr warmup failed: %s", exc.message)
        except Exception:  # noqa: BLE001
            logger.exception("asr warmup failed")

    cleanup_task = asyncio.create_task(_cleanup_loop(app))
    logger.info("service ready on http://%s:%s", settings.host, settings.port)
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
        logger.info("service stopped")


class UTF8JSONResponse(JSONResponse):
    """显式声明 charset=utf-8，避免部分客户端（如 Windows PowerShell）把中文按 Latin-1 解码。"""

    media_type = "application/json; charset=utf-8"


app = FastAPI(
    title="小智语音问答服务",
    version=VERSION,
    description=(
        "从 xiaozhi-esp32-server 拆解出的独立语音问答服务：\n\n"
        "- 文本问答：`POST /api/v1/ask`\n"
        "- 语音问答：`POST /api/v1/ask/voice`（ASR → LLM → TTS）\n"
        "- 原子能力：`POST /api/v1/asr`、`POST /api/v1/tts`\n"
        "- 运维：`GET /api/v1/health`、`GET /api/v1/metrics`\n\n"
        "已移除 ESP32 / WebSocket / VAD 实时链路依赖，可独立部署。"
    ),
    lifespan=lifespan,
    default_response_class=UTF8JSONResponse,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_tags=[
        {"name": "问答", "description": "文本 / 语音问答（核心接口）"},
        {"name": "原子能力", "description": "单独调用 ASR 或 TTS"},
        {"name": "会话", "description": "多轮会话查询与删除"},
        {"name": "系统", "description": "健康检查与指标"},
    ],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Latency-Ms", "X-Audio-Url", "X-Voice", "Content-Disposition"],
)

app.include_router(router, prefix="/api/v1")
app.mount("/media", StaticFiles(directory=str(MEDIA_DIR)), name="media")

WEB_INDEX = SERVICE_DIR / "web" / "index.html"


@app.middleware("http")
async def access_log(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    cost_ms = (time.perf_counter() - started) * 1000
    if request.url.path.startswith("/api/") or request.url.path.startswith("/media/"):
        logger.info("%s %s -> %s (%.1fms)", request.method, request.url.path, response.status_code, cost_ms)
    response.headers["X-Response-Time-Ms"] = f"{cost_ms:.1f}"
    return response


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    logger.warning("%s %s failed: [%s] %s", request.method, request.url.path, exc.code, exc.message)
    return UTF8JSONResponse(status_code=exc.status_code, content=exc.to_payload())


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        {"field": ".".join(str(p) for p in err.get("loc", [])), "message": err.get("msg", "")}
        for err in exc.errors()
    ]
    return UTF8JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "error": {
                "code": ErrorCode.INVALID_REQUEST,
                "message": "请求参数校验失败",
                "details": details,
            },
        },
    )


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = "NOT_FOUND" if exc.status_code == 404 else f"HTTP_{exc.status_code}"
    return UTF8JSONResponse(
        status_code=exc.status_code,
        content={"ok": False, "error": {"code": code, "message": str(exc.detail)}},
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return UTF8JSONResponse(
        status_code=500,
        content={
            "ok": False,
            "error": {"code": ErrorCode.INTERNAL_ERROR, "message": f"服务内部错误：{exc}"},
        },
    )


@app.get("/", include_in_schema=False)
async def index():
    if WEB_INDEX.exists():
        return FileResponse(WEB_INDEX, media_type="text/html; charset=utf-8")
    return UTF8JSONResponse(
        {
            "service": SERVICE_NAME,
            "version": VERSION,
            "docs": "/docs",
            "health": "/api/v1/health",
            "time": now_iso(),
        }
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


def main() -> None:
    import uvicorn

    settings = load_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
