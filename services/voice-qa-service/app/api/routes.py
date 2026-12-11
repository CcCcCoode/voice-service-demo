"""HTTP 路由：文本问答 / 语音问答 / 独立 ASR / 独立 TTS / 健康检查 / 指标 / 会话。"""

from __future__ import annotations

import json
import time
from typing import AsyncIterator

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.config import VERSION
from app.core.errors import ErrorCode, ServiceError
from app.core.metrics import now_iso
from app.schemas import (
    AnswerInfo,
    AsrInfo,
    AsrResponse,
    AskRequest,
    AskResponse,
    AskStreamRequest,
    AudioInfo,
    HealthResponse,
    SessionResponse,
    Timings,
    VoiceAskResponse,
)

router = APIRouter()


def _sse(event: str, data: dict) -> str:
    """把一条 SSE 消息编码为 `event: ...\\ndata: ...\\n\\n`。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# ---------------------------------------------------------------- 依赖 / 工具
def verify_api_key(request: Request) -> None:
    settings = request.app.state.settings
    if not settings.api_key:
        return
    provided = request.headers.get("X-API-Key", "")
    if provided != settings.api_key:
        raise ServiceError(ErrorCode.UNAUTHORIZED, "缺少或错误的 X-API-Key", 401)


def _audio_url(request: Request, filename: str) -> str:
    return str(request.base_url).rstrip("/") + "/media/" + filename


async def _synthesize(request: Request, text: str, voice: str | None) -> AudioInfo:
    state = request.app.state
    result = await state.tts.synthesize(text, voice)
    filename = state.media.save(result["audio"])
    return AudioInfo(
        url=_audio_url(request, filename),
        format="mp3",
        size_bytes=len(result["audio"]),
        voice=result["voice"],
        latency_ms=round(result["latency_ms"], 1),
    )


async def _ask(request: Request, text: str, session_id: str | None, speech: bool = False) -> dict:
    state = request.app.state
    session = state.engine.get_or_create(session_id)
    return await state.engine.answer(session, text, speech=speech)


# ---------------------------------------------------------------- 问答
@router.post(
    "/ask",
    response_model=AskResponse,
    summary="文本问答（可返回语音）",
    tags=["问答"],
    dependencies=[Depends(verify_api_key)],
)
async def ask_text(payload: AskRequest, request: Request) -> AskResponse:
    """输入文本，返回回答；`want_audio=true` 时同时返回合成语音地址。

    回答长度按文字策略（200~300 字，最多 600），`want_audio` 只影响是否合成语音，
    不影响回答长短；朗读内容会被截到 `TTS_SPEAK_MAX_CHARS` 字。
    """
    state = request.app.state
    started = time.perf_counter()
    try:
        result = await _ask(request, payload.text, payload.session_id, speech=False)
        audio = None
        if payload.want_audio:
            audio = await _synthesize(request, result["speech_text"], payload.voice)
        total_ms = round((time.perf_counter() - started) * 1000, 1)
        state.metrics.record(
            "ask",
            True,
            total_ms,
            {
                "session_id": result["session_id"],
                "provider": result["provider"],
                "degraded": result["degraded"],
                "audio": audio is not None,
            },
        )
        return AskResponse(
            session_id=result["session_id"],
            answer=AnswerInfo(
                text=result["text"],
                provider=result["provider"],
                model=result["model"],
                degraded=result["degraded"],
                fallback_reason=result["fallback_reason"],
                latency_ms=result["latency_ms"],
                turn_index=result["turn_index"],
            ),
            audio=audio,
            timings=Timings(
                llm_ms=result["latency_ms"],
                tts_ms=audio.latency_ms if audio else 0,
                total_ms=total_ms,
            ),
        )
    except ServiceError as exc:
        state.metrics.record("ask", False, (time.perf_counter() - started) * 1000, error=exc.code)
        raise


@router.post(
    "/ask/stream",
    summary="文本问答（SSE 流式输出）",
    tags=["问答"],
    dependencies=[Depends(verify_api_key)],
    response_class=StreamingResponse,
)
async def ask_stream(payload: AskStreamRequest, request: Request) -> StreamingResponse:
    """以 SSE 逐字推送回答：`start` → `delta`* → `audio`? → `done`；失败时推送 `error`。

    - `start`：`{"session_id", "turn_index"}`
    - `delta`：`{"text"}` 增量片段
    - `audio`：`{"url", "format", "size_bytes", "voice", "latency_ms"}`（want_audio=true 时）
    - `done`：完整回答、provider/model、`timings{first_token_ms, llm_ms, tts_ms, total_ms}`

    回答长度按文字策略（200~300 字，最多 600），`want_audio` 只决定是否返回语音。
    """
    state = request.app.state
    started = time.perf_counter()

    async def event_stream() -> AsyncIterator[str]:
        try:
            session = state.engine.get_or_create(payload.session_id)
            async for item in state.engine.stream_answer(
                session, payload.text, speech=False
            ):
                kind = item["event"]
                if kind == "start":
                    yield _sse(
                        "start",
                        {
                            "session_id": item["session_id"],
                            "turn_index": item["turn_index"],
                        },
                    )
                elif kind == "delta":
                    yield _sse("delta", {"text": item["text"]})
                elif kind == "done":
                    audio = None
                    if payload.want_audio and item["speech_text"]:
                        try:
                            audio = await _synthesize(request, item["speech_text"], payload.voice)
                        except ServiceError:
                            audio = None
                    if audio is not None:
                        yield _sse("audio", audio.model_dump())
                    total_ms = round((time.perf_counter() - started) * 1000, 1)
                    state.metrics.record(
                        "ask_stream",
                        True,
                        total_ms,
                        {
                            "session_id": item["session_id"],
                            "provider": item["provider"],
                            "degraded": item["degraded"],
                            "audio": audio is not None,
                            "first_token_ms": item["first_token_ms"],
                        },
                    )
                    yield _sse(
                        "done",
                        {
                            "session_id": item["session_id"],
                            "text": item["text"],
                            "provider": item["provider"],
                            "model": item["model"],
                            "degraded": item["degraded"],
                            "fallback_reason": item["fallback_reason"],
                            "turn_index": item["turn_index"],
                            "timings": {
                                "first_token_ms": item["first_token_ms"],
                                "llm_ms": item["latency_ms"],
                                "tts_ms": audio.latency_ms if audio else 0,
                                "total_ms": total_ms,
                            },
                        },
                    )
        except ServiceError as exc:
            state.metrics.record(
                "ask_stream",
                False,
                (time.perf_counter() - started) * 1000,
                error=exc.code,
            )
            yield _sse("error", exc.to_payload()["error"])
        except Exception as exc:  # noqa: BLE001
            state.metrics.record(
                "ask_stream",
                False,
                (time.perf_counter() - started) * 1000,
                error=ErrorCode.INTERNAL_ERROR,
            )
            yield _sse("error", {"code": ErrorCode.INTERNAL_ERROR, "message": str(exc)[:200]})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/ask/voice",
    response_model=VoiceAskResponse,
    summary="语音问答（语音进，语音出）",
    tags=["问答"],
    dependencies=[Depends(verify_api_key)],
)
async def ask_voice(
    request: Request,
    file: UploadFile = File(..., description="音频文件：wav/mp3/m4a/ogg/webm/flac"),
    session_id: str | None = Form(None, description="会话 ID，用于多轮上下文"),
    want_audio: bool = Form(True, description="是否返回合成语音"),
    voice: str | None = Form(None, description="覆盖默认 TTS 音色"),
    language: str | None = Form(None, description="ASR 语言提示，默认 auto"),
) -> VoiceAskResponse:
    """上传一句话音频，完成 ASR → 问答 → TTS 全链路，返回识别文本、回答文本与语音地址。"""
    state = request.app.state
    started = time.perf_counter()
    try:
        data = await file.read()
        max_bytes = state.settings.max_upload_mb * 1024 * 1024
        if len(data) > max_bytes:
            raise ServiceError(
                ErrorCode.AUDIO_TOO_LARGE,
                f"音频超过 {state.settings.max_upload_mb}MB 上限",
                413,
            )

        pcm, duration = await state.decode_audio(data, file.filename or "audio.webm")
        asr_result = await state.asr.transcribe(pcm, language)
        result = await _ask(request, asr_result["text"], session_id, speech=want_audio)

        audio = None
        if want_audio:
            audio = await _synthesize(request, result["speech_text"], voice)

        total_ms = round((time.perf_counter() - started) * 1000, 1)
        state.metrics.record(
            "ask_voice",
            True,
            total_ms,
            {
                "session_id": result["session_id"],
                "provider": result["provider"],
                "audio_s": round(duration, 2),
                "degraded": result["degraded"],
            },
        )
        return VoiceAskResponse(
            session_id=result["session_id"],
            asr=AsrInfo(
                text=asr_result["text"],
                language=asr_result["language"],
                emotion=asr_result["emotion"],
                latency_ms=asr_result["latency_ms"],
            ),
            answer=AnswerInfo(
                text=result["text"],
                provider=result["provider"],
                model=result["model"],
                degraded=result["degraded"],
                fallback_reason=result["fallback_reason"],
                latency_ms=result["latency_ms"],
                turn_index=result["turn_index"],
            ),
            audio=audio,
            timings=Timings(
                asr_ms=asr_result["latency_ms"],
                llm_ms=result["latency_ms"],
                tts_ms=audio.latency_ms if audio else 0,
                total_ms=total_ms,
            ),
        )
    except ServiceError as exc:
        state.metrics.record("ask_voice", False, (time.perf_counter() - started) * 1000, error=exc.code)
        raise


# ---------------------------------------------------------------- 原子能力
@router.post(
    "/asr",
    response_model=AsrResponse,
    summary="语音识别（音频转文本）",
    tags=["原子能力"],
    dependencies=[Depends(verify_api_key)],
)
async def asr_endpoint(
    request: Request,
    file: UploadFile = File(..., description="音频文件：wav/mp3/m4a/ogg/webm/flac"),
    language: str = Form("auto", description="auto / zh / en / ja / ko / yue"),
) -> AsrResponse:
    state = request.app.state
    started = time.perf_counter()
    try:
        data = await file.read()
        pcm, duration = await state.decode_audio(data, file.filename or "audio.wav")
        result = await state.asr.transcribe(pcm, language)
        total_ms = round((time.perf_counter() - started) * 1000, 1)
        state.metrics.record("asr", True, total_ms, {"audio_s": round(duration, 2)})
        return AsrResponse(
            text=result["text"],
            language=result["language"],
            emotion=result["emotion"],
            audio_duration_s=round(duration, 3),
            asr_latency_ms=result["latency_ms"],
            latency_ms=total_ms,
        )
    except ServiceError as exc:
        state.metrics.record("asr", False, (time.perf_counter() - started) * 1000, error=exc.code)
        raise


@router.post(
    "/tts",
    summary="语音合成（文本转 mp3）",
    tags=["原子能力"],
    dependencies=[Depends(verify_api_key)],
    responses={200: {"content": {"audio/mpeg": {}}, "description": "mp3 音频二进制"}},
)
async def tts_endpoint(
    request: Request,
    text: str = Form(..., description="待合成文本"),
    voice: str | None = Form(None, description="覆盖默认音色"),
) -> FileResponse:
    state = request.app.state
    started = time.perf_counter()
    try:
        result = await state.tts.synthesize(text, voice)
        filename = state.media.save(result["audio"])
        state.metrics.record("tts", True, (time.perf_counter() - started) * 1000, {"chars": len(text)})
        return FileResponse(
            state.media.path(filename),
            media_type="audio/mpeg",
            filename=filename,
            headers={
                "X-Latency-Ms": str(result["latency_ms"]),
                "X-Audio-Url": _audio_url(request, filename),
                "X-Voice": result["voice"],
            },
        )
    except ServiceError as exc:
        state.metrics.record("tts", False, (time.perf_counter() - started) * 1000, error=exc.code)
        raise


# ---------------------------------------------------------------- 系统
@router.get("/health", response_model=HealthResponse, summary="健康检查", tags=["系统"])
async def health(request: Request) -> HealthResponse:
    state = request.app.state
    settings = state.settings
    provider = state.provider
    primary = getattr(provider, "primary", provider)
    asr_ready = bool(state.asr.ready)
    status = "ok" if asr_ready else "starting"
    return HealthResponse(
        status=status,
        version=VERSION,
        uptime_s=round(time.time() - state.started_at, 1),
        asr={
            "provider": "funasr",
            "model": "SenseVoiceSmall",
            "model_dir": str(settings.asr_model_dir),
            "device": "cpu",
            "ready": asr_ready,
            "error": state.asr.load_error,
        },
        tts={
            "provider": "edge-tts",
            "voice": settings.tts_voice,
            "rate": settings.tts_rate,
            "volume": settings.tts_volume,
        },
        llm={
            "provider": primary.name,
            "model": primary.model,
            "api_key_configured": bool(settings.llm_api_key),
            "fallback": "rule",
            "has_fallback": hasattr(provider, "fallback"),
        },
        ffmpeg=state.ffmpeg_ok,
        sessions=state.engine.sessions_info(),
        python=state.python_version,
        time=now_iso(),
    )


@router.get("/metrics", summary="指标聚合（调用次数 / 成功率 / 延迟分位）", tags=["系统"])
async def metrics(request: Request) -> dict:
    return request.app.state.metrics.summary()


@router.get("/info", summary="服务信息与接口列表", tags=["系统"])
async def info(request: Request) -> dict:
    return {
        "service": "小智语音问答服务",
        "version": VERSION,
        "docs": str(request.base_url).rstrip("/") + "/docs",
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
            "GET  /media/{filename}",
        ],
    }


# ---------------------------------------------------------------- 会话
@router.get(
    "/sessions/{session_id}",
    response_model=SessionResponse,
    summary="查询会话历史",
    tags=["会话"],
    dependencies=[Depends(verify_api_key)],
)
async def get_session(session_id: str, request: Request) -> SessionResponse:
    session = request.app.state.engine.get_session(session_id)
    if session is None:
        raise ServiceError(ErrorCode.SESSION_NOT_FOUND, "会话不存在或已过期", 404)
    return SessionResponse(
        session_id=session.id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        turns=[{"user": t.user, "assistant": t.assistant, "ts": t.ts} for t in session.turns],
    )


@router.delete(
    "/sessions/{session_id}",
    summary="删除会话",
    tags=["会话"],
    dependencies=[Depends(verify_api_key)],
)
async def delete_session(session_id: str, request: Request) -> dict:
    deleted = request.app.state.engine.delete_session(session_id)
    if not deleted:
        raise ServiceError(ErrorCode.SESSION_NOT_FOUND, "会话不存在或已过期", 404)
    return {"ok": True, "session_id": session_id, "deleted": True}


@router.get("/media/{filename}", include_in_schema=False)
async def get_media(filename: str, request: Request) -> FileResponse:
    if "/" in filename or "\\" in filename or ".." in filename:
        raise ServiceError(ErrorCode.INVALID_REQUEST, "非法文件名", 400)
    path = request.app.state.media.path(filename)
    if not path.exists():
        raise ServiceError(ErrorCode.INVALID_REQUEST, "文件不存在或已过期", 404)
    return FileResponse(path, media_type="audio/mpeg", filename=filename)
