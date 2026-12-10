"""Pydantic 请求 / 响应模型：既是运行时校验，也是 OpenAPI 文档来源。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "text": "你好，请用一句话介绍你自己",
                "session_id": "demo-session-001",
                "want_audio": True,
                "voice": "zh-CN-XiaoxiaoNeural",
            }
        }
    )

    text: str = Field(..., min_length=1, max_length=2000, description="用户提问文本（UTF-8）")
    session_id: str | None = Field(None, description="会话 ID，用于多轮上下文；不传则自动新建")
    want_audio: bool = Field(True, description="是否把回答合成为语音")
    voice: str | None = Field(None, description="覆盖默认 TTS 音色，如 zh-CN-XiaoxiaoNeural")
    language: str | None = Field(None, description="语音识别语言提示，仅语音入口使用")


class AskStreamRequest(BaseModel):
    """流式问答请求：响应为 SSE（text/event-stream），逐字推送模型输出。"""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "text": "你好，用一句话介绍一下你自己",
                "want_audio": True,
            }
        }
    )

    text: str = Field(..., min_length=1, max_length=2000, description="用户输入的文本（UTF-8）")
    session_id: str | None = Field(None, description="会话 ID，用于多轮上下文；不传则自动新建")
    want_audio: bool = Field(True, description="回答结束后是否合成语音（audio 事件）")
    voice: str | None = Field(None, description="覆盖默认 TTS 音色，如 zh-CN-XiaoxiaoNeural")


class AnswerInfo(BaseModel):
    text: str = Field(..., description="回答文本（可能含 Markdown，完整保留模型输出）")
    provider: str = Field(..., description="实际使用的问答 provider：openai / ollama / rule")
    model: str = Field(..., description="实际使用的模型名")
    degraded: bool = Field(False, description="是否发生降级（主模型失败，改用规则引擎）")
    fallback_reason: str | None = Field(None, description="降级原因")
    latency_ms: float = Field(..., description="问答耗时（毫秒）")
    turn_index: int = Field(..., description="该会话中的第几轮（从 1 开始）")


class AudioInfo(BaseModel):
    url: str = Field(..., description="合成音频的可访问地址")
    format: str = Field("mp3", description="音频格式")
    size_bytes: int = Field(..., description="音频字节数")
    voice: str = Field(..., description="使用的音色")
    latency_ms: float = Field(..., description="语音合成耗时（毫秒）")


class Timings(BaseModel):
    asr_ms: float | None = Field(None, description="语音识别耗时（仅语音入口）")
    llm_ms: float = Field(..., description="问答耗时")
    tts_ms: float = Field(0, description="语音合成耗时，未合成语音时为 0")
    total_ms: float = Field(..., description="本次请求端到端总耗时")


class AskResponse(BaseModel):
    ok: bool = True
    session_id: str
    answer: AnswerInfo
    audio: AudioInfo | None = None
    timings: Timings


class AsrInfo(BaseModel):
    text: str
    language: str = Field(..., description="识别出的语种，如 zh / en / ja")
    emotion: str = Field(..., description="情绪标签（SenseVoice 输出）")
    latency_ms: float


class VoiceAskResponse(BaseModel):
    ok: bool = True
    session_id: str
    asr: AsrInfo
    answer: AnswerInfo
    audio: AudioInfo | None = None
    timings: Timings


class AsrResponse(BaseModel):
    ok: bool = True
    text: str
    language: str
    emotion: str
    audio_duration_s: float
    asr_latency_ms: float
    latency_ms: float
    model: str = "SenseVoiceSmall"


class ErrorBody(BaseModel):
    code: str
    message: str
    detail: str | None = None


class ErrorResponse(BaseModel):
    ok: bool = False
    error: ErrorBody


class HealthResponse(BaseModel):
    status: str
    version: str
    uptime_s: float
    asr: dict[str, Any]
    tts: dict[str, Any]
    llm: dict[str, Any]
    ffmpeg: bool
    sessions: dict[str, Any]
    python: str
    time: str


class SessionTurn(BaseModel):
    user: str
    assistant: str
    ts: str


class SessionResponse(BaseModel):
    ok: bool = True
    session_id: str
    created_at: str
    updated_at: str
    turns: list[SessionTurn]
