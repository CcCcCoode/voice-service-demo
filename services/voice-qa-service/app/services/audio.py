"""音频工具：任意常见格式 -> 16kHz/单声道/16bit PCM，用于送入 FunASR。"""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from app.core.errors import ErrorCode, ServiceError


async def decode_to_pcm(data: bytes, filename: str, ffmpeg_bin: str, timeout_s: float = 180.0) -> tuple[bytes, float]:
    """解码为 PCM，返回 (pcm_bytes, duration_seconds)。"""
    if not data:
        raise ServiceError(ErrorCode.AUDIO_EMPTY, "上传的音频为空", 422)

    suffix = Path(filename or "audio.wav").suffix or ".wav"
    fd, src = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)

        cmd = [
            ffmpeg_bin, "-v", "error", "-i", src,
            "-f", "s16le", "-ac", "1", "-ar", "16000", "-acodec", "pcm_s16le", "-",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            raise ServiceError(ErrorCode.AUDIO_DECODE_FAILED, "音频解码超时（文件可能过大）", 422)

        if proc.returncode != 0 or not stdout:
            detail = stderr.decode("utf-8", "ignore")[-300:]
            raise ServiceError(
                ErrorCode.AUDIO_DECODE_FAILED,
                "音频解码失败，请上传 wav/mp3/m4a/ogg/webm/flac 文件",
                422,
                extra={"detail": detail},
            )

        duration = len(stdout) / (16000 * 2)
        return stdout, duration
    finally:
        try:
            os.unlink(src)
        except OSError:
            pass


def probe_ffmpeg(ffmpeg_bin: str) -> bool:
    import shutil
    import subprocess

    path = shutil.which(ffmpeg_bin) or ffmpeg_bin
    try:
        return subprocess.run([path, "-version"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
