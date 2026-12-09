"""问答核心：会话管理 + 多轮上下文 + provider 调用。

这一层不关心“语音”，只处理文本对话，便于单独复用与测试。
"""

from __future__ import annotations

import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime

from app.core.errors import ErrorCode, ServiceError
from app.services.llm import ChatProvider, FallbackProvider, ProviderResult, clean_for_speech

SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


@dataclass
class Turn:
    user: str
    assistant: str
    ts: str


@dataclass
class Session:
    id: str
    created_at: str
    updated_at: str = ""
    turns: list[Turn] = field(default_factory=list)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _now_text() -> str:
    now = datetime.now()
    weekday = "一二三四五六日"[now.weekday()]
    return now.strftime("%Y-%m-%d %H:%M") + f" 星期{weekday}"


class DialogueEngine:
    def __init__(
        self,
        provider: ChatProvider,
        system_prompt: str,
        max_history_turns: int = 8,
        session_ttl_s: int = 1800,
        max_sessions: int = 500,
        speak_max_chars: int = 300,
    ) -> None:
        self.provider = provider
        self.system_prompt = system_prompt
        self.max_history_turns = max(1, max_history_turns)
        self.session_ttl_s = session_ttl_s
        self.max_sessions = max_sessions
        self.speak_max_chars = speak_max_chars
        self._sessions: OrderedDict[str, Session] = OrderedDict()

    # ---- 会话 ----
    def create_session(self) -> Session:
        self._evict()
        sid = uuid.uuid4().hex
        session = Session(id=sid, created_at=_now_iso(), updated_at=_now_iso())
        self._sessions[sid] = session
        return session

    def get_session(self, session_id: str) -> Session | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        if self._age(session) > self.session_ttl_s:
            self._sessions.pop(session_id, None)
            return None
        self._sessions.move_to_end(session_id)
        return session

    def get_or_create(self, session_id: str | None) -> Session:
        if session_id:
            if not SESSION_ID_PATTERN.match(session_id):
                raise ServiceError(
                    ErrorCode.INVALID_REQUEST,
                    "session_id 需为 6~64 位字母、数字、下划线或中划线",
                    422,
                )
            existing = self.get_session(session_id)
            if existing:
                return existing
            session = Session(id=session_id, created_at=_now_iso(), updated_at=_now_iso())
            self._evict()
            self._sessions[session_id] = session
            return session
        return self.create_session()

    def delete_session(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def sessions_info(self) -> dict:
        return {"active_sessions": len(self._sessions), "max_sessions": self.max_sessions}

    def _age(self, session: Session) -> float:
        """返回距最近一次对话的秒数；时间戳异常时视为新会话。"""
        for stamp in (session.updated_at, session.created_at):
            try:
                return max(0.0, time.time() - datetime.fromisoformat(stamp).timestamp())
            except (ValueError, TypeError):
                continue
        return 0.0

    def _evict(self) -> None:
        expired = [sid for sid, s in self._sessions.items() if self._age(s) > self.session_ttl_s]
        for sid in expired:
            self._sessions.pop(sid, None)
        while len(self._sessions) >= self.max_sessions:
            self._sessions.popitem(last=False)

    # ---- 对话 ----
    async def answer(self, session: Session, text: str) -> dict:
        content = (text or "").strip()
        if not content:
            raise ServiceError(ErrorCode.TEXT_EMPTY, "提问内容不能为空", 422)
        if len(content) > 2000:
            raise ServiceError(ErrorCode.INVALID_REQUEST, "提问内容过长（上限 2000 字）", 422)

        messages = self._build_messages(session, content)
        started = time.perf_counter()
        result = await self._call(messages)
        total_ms = (time.perf_counter() - started) * 1000

        session.turns.append(Turn(user=content, assistant=result.text, ts=_now_iso()))
        session.updated_at = _now_iso()
        if len(session.turns) > self.max_history_turns * 2:
            del session.turns[: len(session.turns) - self.max_history_turns * 2]

        return {
            "session_id": session.id,
            "text": result.text,
            "speech_text": clean_for_speech(result.text, self.speak_max_chars),
            "provider": result.provider,
            "model": result.model,
            "degraded": result.degraded,
            "fallback_reason": result.fallback_reason,
            "latency_ms": round(result.latency_ms, 1),
            "roundtrip_ms": round(total_ms, 1),
            "turn_index": len(session.turns),
        }

    async def _call(self, messages: list[dict]) -> ProviderResult:
        provider = self.provider
        if isinstance(provider, FallbackProvider):
            return await provider.chat(messages)
        started = time.perf_counter()
        text = await provider.chat(messages)
        return ProviderResult(
            text=text,
            provider=provider.name,
            model=provider.model,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )

    def _build_messages(self, session: Session, user_text: str) -> list[dict]:
        system = (
            f"{self.system_prompt}\n当前时间：{_now_text()}。"
            if self.system_prompt
            else f"当前时间：{_now_text()}。"
        )
        messages: list[dict] = [{"role": "system", "content": system}]
        for turn in session.turns[-self.max_history_turns :]:
            messages.append({"role": "user", "content": turn.user})
            messages.append({"role": "assistant", "content": turn.assistant})
        messages.append({"role": "user", "content": user_text})
        return messages
