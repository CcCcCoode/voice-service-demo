"""TTS 适配层：直接使用 edge-tts，不依赖原项目 core / WebSocket 代码。"""

from __future__ import annotations

import asyncio
import re
import time

from app.core.errors import ErrorCode, ServiceError

VOICE_PATTERN = re.compile(r"^[a-z]{2,3}-[A-Z]{2,4}-[A-Za-z]{2,30}Neural$")


class TTSService:
    def __init__(
        self,
        default_voice: str = "zh-CN-XiaoxiaoNeural",
        rate: int = 0,
        volume: int = 0,
        timeout_s: float = 60.0,
    ) -> None:
        self.default_voice = default_voice
        self.rate = max(-100, min(100, int(rate)))
        self.volume = max(-100, min(100, int(volume)))
        self.timeout_s = timeout_s

    def resolve_voice(self, voice: str | None) -> str:
        candidate = (voice or "").strip()
        if not candidate:
            return self.default_voice
        if not VOICE_PATTERN.match(candidate):
            raise ServiceError(
                ErrorCode.INVALID_REQUEST,
                f"音色格式不合法：{candidate}（示例：zh-CN-XiaoxiaoNeural）",
                422,
            )
        return candidate

    async def synthesize(self, text: str, voice: str | None = None) -> dict:
        """文本 -> mp3 字节，返回 {audio, voice, latency_ms}。"""
        content = (text or "").strip()
        if not content:
            raise ServiceError(ErrorCode.TEXT_EMPTY, "待合成文本不能为空", 422)

        selected = self.resolve_voice(voice)
        started = time.perf_counter()
        audio = await self._stream(content, selected)
        if not audio:
            raise ServiceError(ErrorCode.TTS_FAILED, "TTS 未生成音频", 502)
        return {
            "audio": audio,
            "voice": selected,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    async def _stream(self, text: str, voice: str) -> bytes:
        import edge_tts

        last_error: Exception | None = None
        for attempt in range(2):  # 在线合成偶发失败，重试一次
            buffer = bytearray()
            try:
                communicate = edge_tts.Communicate(
                    text=text,
                    voice=voice,
                    rate=f"{self.rate:+d}%",
                    volume=f"{self.volume:+d}%",
                )
                async with asyncio.timeout(self.timeout_s):
                    async for chunk in communicate.stream():
                        if chunk.get("type") == "audio" and chunk.get("data"):
                            buffer.extend(chunk["data"])
                if buffer:
                    return bytes(buffer)
                last_error = RuntimeError("Edge TTS 返回空音频")
            except Exception as exc:  # noqa: BLE001
                last_error = exc
            if attempt == 0:
                await asyncio.sleep(1.0)

        raise ServiceError(
            ErrorCode.TTS_FAILED,
            f"TTS 合成失败：{last_error}（Edge TTS 需要联网，请检查网络后重试）",
            502,
        )
