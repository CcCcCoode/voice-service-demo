"""统一错误模型与错误码。

对外响应统一为：{"ok": false, "error": {"code": "...", "message": "..."}}
"""

from __future__ import annotations

from typing import Any


class ServiceError(Exception):
    """业务错误：带稳定错误码、HTTP 状态码与可选附加字段。"""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.extra = extra or {}

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": {"code": self.code, "message": self.message},
        }
        if self.extra:
            payload["error"].update(self.extra)
        return payload


class ErrorCode:
    INVALID_REQUEST = "INVALID_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    AUDIO_EMPTY = "AUDIO_EMPTY"
    AUDIO_TOO_LARGE = "AUDIO_TOO_LARGE"
    AUDIO_DECODE_FAILED = "AUDIO_DECODE_FAILED"
    TEXT_EMPTY = "TEXT_EMPTY"
    ASR_NOT_READY = "ASR_NOT_READY"
    ASR_FAILED = "ASR_FAILED"
    TTS_FAILED = "TTS_FAILED"
    LLM_FAILED = "LLM_FAILED"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"
