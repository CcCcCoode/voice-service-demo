"""ASR 适配层：直接调用 FunASR + SenseVoiceSmall，不依赖原项目 core / ESP32 代码。

原始识别结果形如 ``<|zh|><|NEUTRAL|><|Speech|><|withitn|>你好``，
这里解析为 {"text", "language", "emotion"}。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

from app.core.errors import ErrorCode, ServiceError

TAG_PATTERN = re.compile(r"<\|([^|]+)\|>")

EMOTION_MAP = {
    "HAPPY": "开心",
    "SAD": "悲伤",
    "ANGRY": "生气",
    "NEUTRAL": "平静",
    "FEARFUL": "害怕",
    "DISGUSTED": "厌恶",
    "SURPRISED": "惊讶",
    "EMO_UNKNOWN": "未知",
}


def parse_asr_result(raw: str) -> dict[str, str]:
    """解析 SenseVoice 带标签输出，去掉标签与中日文之间的多余空格。"""
    text = raw or ""
    tags = TAG_PATTERN.findall(text)
    clean = TAG_PATTERN.sub("", text).strip()
    # SenseVoice 对日文偶尔按词输出空格；去掉中日文字符之间的空格，英文/韩文保留
    clean = re.sub(
        r"(?<=[\u3000-\u303f\u3040-\u30ff\u4e00-\u9fff\uff01-\uff60])\s+"
        r"(?=[\u3000-\u303f\u3040-\u30ff\u4e00-\u9fff\uff01-\uff60])",
        "",
        clean,
    )
    language = tags[0] if tags else "unknown"
    emotion = tags[1] if len(tags) > 1 else "NEUTRAL"
    return {"text": clean, "language": language, "emotion": EMOTION_MAP.get(emotion, "未知")}


def _is_ascii(text: str) -> bool:
    try:
        text.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _open_model(model_dir: Path):
    """加载 AutoModel。

    sentencepiece 在 Windows 上用窄字符打开文件，中文路径会报 “NOT_FOUND”，
    因此当路径含非 ASCII 字符时，临时切换工作目录并以相对路径加载。
    """
    from funasr import AutoModel  # 延迟导入，纯文本问答不装 funasr 也能启动

    resolved = model_dir.resolve()
    if _is_ascii(str(resolved)):
        return AutoModel(
            model=str(resolved),
            vad_kwargs={"max_single_segment_time": 30000},
            disable_update=True,
        )

    previous = os.getcwd()
    os.chdir(resolved.parent)
    try:
        return AutoModel(
            model=resolved.name,
            vad_kwargs={"max_single_segment_time": 30000},
            disable_update=True,
        )
    finally:
        os.chdir(previous)


class ASRService:
    """CPU 推理单实例，内部加锁串行，避免并发打爆内存。"""

    def __init__(self, model_dir: Path, language: str = "auto") -> None:
        self.model_dir = Path(model_dir)
        self.language = language
        self._model: Any = None
        self._lock = asyncio.Lock()
        self.loaded_at: float | None = None
        self.load_error: str | None = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        """同步加载模型（约 3~10s，调用方应放到线程里）。"""
        if self._model is not None:
            return
        if not (self.model_dir / "model.pt").exists():
            self.load_error = f"模型文件不存在：{self.model_dir / 'model.pt'}"
            raise ServiceError(
                ErrorCode.ASR_NOT_READY,
                "ASR 模型未就绪：" + self.load_error + "（请设置 ASR_MODEL_DIR 或下载 SenseVoiceSmall）",
                503,
            )
        from funasr import AutoModel  # noqa: F401  确认依赖已安装，否则给出明确报错

        self._model = _open_model(self.model_dir)
        self.loaded_at = time.time()
        self.load_error = None

    async def load_async(self) -> None:
        await asyncio.to_thread(self.load)

    async def transcribe(self, pcm: bytes, language: str | None = None) -> dict[str, Any]:
        if not pcm:
            raise ServiceError(ErrorCode.AUDIO_EMPTY, "音频为空", 422)
        if self._model is None:
            raise ServiceError(
                ErrorCode.ASR_NOT_READY,
                "ASR 模型尚未加载完成，请稍后重试或检查 /api/v1/health",
                503,
            )

        lang = (language or self.language or "auto").strip()
        async with self._lock:
            started = time.perf_counter()
            try:
                result = await asyncio.to_thread(
                    self._model.generate,
                    input=pcm,
                    cache={},
                    language=lang,
                    use_itn=True,
                    batch_size_s=60,
                )
            except Exception as exc:  # noqa: BLE001
                raise ServiceError(ErrorCode.ASR_FAILED, f"ASR 推理失败：{exc}", 502) from exc
            cost_ms = (time.perf_counter() - started) * 1000

        if not result or "text" not in result[0]:
            raise ServiceError(ErrorCode.ASR_FAILED, "ASR 未返回结果", 502)

        parsed = parse_asr_result(str(result[0]["text"]))
        if not parsed["text"]:
            raise ServiceError(ErrorCode.ASR_FAILED, "未识别到有效文本，请靠近麦克风重试", 422)
        parsed["latency_ms"] = round(cost_ms, 1)
        return parsed
