"""服务配置：全部通过环境变量 / .env 注入，不硬编码任何密钥。

配置项一览见 .env.example 与 docs/deployment.md。
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "1.0.0"
SERVICE_NAME = "小智语音问答服务"

SERVICE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = SERVICE_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"
LOG_DIR = DATA_DIR / "logs"
METRICS_FILE = DATA_DIR / "metrics.jsonl"


def load_env_file(path: Path | None = None) -> None:
    """极简 .env 解析：KEY=VALUE，支持 # 注释与引号。

    已存在的真实环境变量优先，不会被 .env 覆盖。
    """
    env_path = path or SERVICE_DIR / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def resolve_ffmpeg() -> str:
    """查找 ffmpeg：显式配置 > PATH > 当前 Python 解释器同目录。"""
    explicit = _env("FFMPEG_BIN")
    if explicit:
        return explicit
    found = shutil.which("ffmpeg")
    if found:
        return found
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    sibling = Path(sys.executable).resolve().parent / exe
    if sibling.exists():
        return str(sibling)
    return "ffmpeg"


def resolve_asr_model_dir() -> Path:
    """查找 SenseVoiceSmall 模型目录。

    优先级：ASR_MODEL_DIR > ./models/SenseVoiceSmall
            > 仓库根目录的 xiaozhi-esp32-server（便于本机复用，不构成代码依赖）
    """
    candidates: list[Path] = []
    explicit = _env("ASR_MODEL_DIR")
    if explicit:
        candidates.append(Path(explicit))
    candidates.append(SERVICE_DIR / "models" / "SenseVoiceSmall")
    candidates.append(
        SERVICE_DIR.parent.parent
        / "xiaozhi-esp32-server"
        / "main"
        / "xiaozhi-server"
        / "models"
        / "SenseVoiceSmall"
    )
    for candidate in candidates:
        if (candidate / "model.pt").exists():
            return candidate.resolve()
    return candidates[0]


DEFAULT_SYSTEM_PROMPT = (
    "你是「小智」，一个部署在服务器上的中文助手。"
    "先用 200 字以内把问题回答清楚，普通问题不要超过 300 字；"
    "只有用户明确要求详细展开时才写长，全文严格不超过 600 字。"
    "不要使用 Markdown 列表、表格、代码块或括号注释；"
    "遇到不确定的信息要直接说明不确定，不要编造。"
)

# 语音提问时追加到提示词末尾：默认短、口语化；用户明确要长内容时允许展开
VOICE_PROMPT_SUFFIX = (
    "\n本轮是语音提问：一般回答控制在 80 字以内，口语化，"
    "不要列表、Markdown、代码块或括号注释；"
    "如果用户明确要求背诵、列举或详细展开，可以写到 600 字，"
    "但系统只会朗读前 300 字。"
)


@dataclass(frozen=True)
class Settings:
    # 服务
    host: str = "127.0.0.1"
    port: int = 8020
    api_key: str = ""  # 为空表示不鉴权（仅本机演示）
    cors_origins: tuple[str, ...] = ("*",)
    max_upload_mb: int = 25

    # ASR（FunASR / SenseVoiceSmall，本地 CPU 推理）
    asr_model_dir: Path = field(default_factory=resolve_asr_model_dir)
    asr_language: str = "auto"
    asr_warmup: bool = True
    ffmpeg_bin: str = field(default_factory=resolve_ffmpeg)

    # TTS（Edge TTS 在线合成）
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_rate: int = 0     # 语速 -100 ~ +100（百分比）
    tts_volume: int = 0   # 音量 -100 ~ +100（百分比）
    tts_timeout_s: float = 60.0
    tts_speak_max_chars: int = 300

    # LLM 问答
    llm_provider: str = "auto"  # auto / openai / ollama / rule
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-flash"
    llm_temperature: float = 0.6
    llm_max_tokens: int = 400
    llm_timeout_s: float = 30.0
    system_prompt: str = DEFAULT_SYSTEM_PROMPT

    # 会话
    max_history_turns: int = 8
    session_ttl_s: int = 1800
    max_sessions: int = 500

    # 媒体文件
    media_ttl_s: int = 3600
    media_max_files: int = 200


def load_settings() -> Settings:
    load_env_file()
    settings = Settings(
        host=_env("HOST", "127.0.0.1"),
        port=_env_int("PORT", 8020),
        api_key=_env("API_KEY"),
        max_upload_mb=_env_int("MAX_UPLOAD_MB", 25),
        asr_model_dir=resolve_asr_model_dir(),
        asr_language=_env("ASR_LANGUAGE", "auto") or "auto",
        asr_warmup=_env_bool("ASR_WARMUP", True),
        ffmpeg_bin=resolve_ffmpeg(),
        tts_voice=_env("TTS_VOICE", "zh-CN-XiaoxiaoNeural"),
        tts_rate=_env_int("TTS_RATE", 0),
        tts_volume=_env_int("TTS_VOLUME", 0),
        tts_timeout_s=_env_float("TTS_TIMEOUT_S", 60.0),
        tts_speak_max_chars=_env_int("TTS_SPEAK_MAX_CHARS", 300),
        llm_provider=(_env("LLM_PROVIDER", "auto") or "auto").lower(),
        llm_base_url=_env("LLM_BASE_URL", "https://api.deepseek.com/v1"),
        llm_api_key=_env("LLM_API_KEY"),
        llm_model=_env("LLM_MODEL", "deepseek-flash"),
        llm_temperature=_env_float("LLM_TEMPERATURE", 0.6),
        llm_max_tokens=_env_int("LLM_MAX_TOKENS", 400),
        llm_timeout_s=_env_float("LLM_TIMEOUT_S", 30.0),
        system_prompt=_env("SYSTEM_PROMPT") or DEFAULT_SYSTEM_PROMPT,
        max_history_turns=_env_int("MAX_HISTORY_TURNS", 8),
        session_ttl_s=_env_int("SESSION_TTL_S", 1800),
        max_sessions=_env_int("MAX_SESSIONS", 500),
        media_ttl_s=_env_int("MEDIA_TTL_S", 3600),
        media_max_files=_env_int("MEDIA_MAX_FILES", 200),
    )
    return settings


def ensure_dirs() -> None:
    for path in (DATA_DIR, MEDIA_DIR, LOG_DIR):
        path.mkdir(parents=True, exist_ok=True)
