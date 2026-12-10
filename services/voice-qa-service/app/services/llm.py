"""LLM 问答 provider 层。

设计目标：问答逻辑与具体模型解耦，任何 OpenAI 兼容服务（DeepSeek / 通义 / 豆包 /
智谱 / Ollama / vLLM）都只需改环境变量；无 Key / 断网时自动降级为规则引擎，
保证服务链路始终可用。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, AsyncIterator, Protocol

import httpx

from app.core.errors import ErrorCode, ServiceError

Message = dict[str, str]


@dataclass
class StreamEvent:
    """流式事件：kind 为 delta（增量文本）或 end（携带最终 provider 信息）。"""

    kind: str
    text: str = ""
    provider: str = ""
    model: str = ""
    degraded: bool = False
    fallback_reason: str | None = None


class ChatProvider(Protocol):
    name: str
    model: str

    async def chat(self, messages: list[Message]) -> str: ...

    def astream(self, messages: list[Message]) -> AsyncIterator[StreamEvent]: ...


@dataclass
class ProviderResult:
    text: str
    provider: str
    model: str
    latency_ms: float
    degraded: bool = False
    fallback_reason: str | None = None


class OpenAICompatProvider:
    """标准 /chat/completions 协议，兼容 DeepSeek、通义、豆包、智谱、Ollama 等。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.6,
        max_tokens: int = 400,
        timeout_s: float = 30.0,
        name: str = "openai",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.name = name

    async def chat(self, messages: list[Message]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise ServiceError(ErrorCode.LLM_FAILED, f"LLM 请求失败：{exc}", 502) from exc

        if resp.status_code == 401:
            raise ServiceError(
                ErrorCode.LLM_FAILED,
                "LLM 鉴权失败（401），请检查 LLM_API_KEY",
                502,
                extra={"provider": self.name},
            )
        if resp.status_code >= 400:
            raise ServiceError(
                ErrorCode.LLM_FAILED,
                f"LLM 返回 HTTP {resp.status_code}：{resp.text[:200]}",
                502,
                extra={"provider": self.name},
            )

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ServiceError(ErrorCode.LLM_FAILED, "LLM 响应格式异常", 502) from exc

        text = (content or "").strip()
        if not text:
            raise ServiceError(ErrorCode.LLM_FAILED, "LLM 返回空内容", 502)
        return text

    async def astream(self, messages: list[Message]) -> AsyncIterator[StreamEvent]:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": True,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", "replace")[:300]
                        raise ServiceError(
                            ErrorCode.LLM_FAILED,
                            f"LLM 流式请求 HTTP {resp.status_code}：{body}",
                            502,
                            extra={"provider": self.name},
                        )
                    async for raw in resp.aiter_lines():
                        line = raw.strip()
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            yield StreamEvent("delta", text=piece)
        except httpx.HTTPError as exc:
            raise ServiceError(
                ErrorCode.LLM_FAILED,
                f"LLM 流式请求失败：{exc}",
                502,
                extra={"provider": self.name},
            ) from exc

        yield StreamEvent("end", provider=self.name, model=self.model)


class RuleProvider:
    """离线规则引擎：无 Key / 断网时的兜底，保证接口可用、可演示。"""

    name = "rule"
    model = "rule-engine-v1"

    GREETINGS = ("你好", "您好", "嗨", "hi", "hello", "在吗", "早上好", "晚上好")
    THANKS = ("谢谢", "感谢", "thanks", "thank you")
    BYES = ("再见", "拜拜", "bye")

    def __init__(self, system_prompt: str = "") -> None:
        self.system_prompt = system_prompt

    async def chat(self, messages: list[Message]) -> str:
        user_text = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                user_text = str(message.get("content", "")).strip()
                break

        await asyncio.sleep(0.01)  # 保持异步语义
        return self.answer(user_text)

    async def astream(self, messages: list[Message]) -> AsyncIterator[StreamEvent]:
        text = await self.chat(messages)
        for index in range(0, len(text), 6):
            await asyncio.sleep(0.02)
            yield StreamEvent("delta", text=text[index : index + 6])
        yield StreamEvent("end", provider=self.name, model=self.model)

    def answer(self, text: str) -> str:
        lower = text.lower()
        now = datetime.now()

        if any(word in lower for word in self.GREETINGS):
            return "你好呀，我是小智。现在可以问我问题，也可以直接说话，我会用语音回答你。"
        if any(word in lower for word in self.THANKS):
            return "不客气，还有别的想问的吗？"
        if any(word in lower for word in self.BYES):
            return "好的，再见，需要我的时候随时叫我。"
        if re.search(r"(你是谁|你叫什么|介绍一下你|你的名字)", text):
            return "我是小智，一个跑在本机的语音问答助手，能听、能答、也能说。"
        if re.search(r"(现在|当前)?(几点|时间)", text):
            return f"现在是{now.strftime('%H点%M分')}。"
        if re.search(r"(今天|今日)(是)?(几号|日期|星期)", text):
            weekday = "一二三四五六日"[now.weekday()]
            return f"今天是{now.strftime('%Y年%m月%d日')}，星期{weekday}。"
        if re.search(r"(能做什么|会什么|有什么功能|怎么用)", text):
            return "我可以回答你的问题、记住当前会话的上下文，还能把回答合成语音。你也可以直接发语音给我。"
        if re.search(r"(天气|气温)", text):
            return "我暂时没有接天气数据源，接入天气插件后就能回答具体城市的天气了。"
        if re.search(r"(笑话|讲个笑话)", text):
            return "我问服务器为什么很冷静，它说因为它从来不掉线。"

        snippet = text if len(text) <= 40 else text[:40] + "……"
        return (
            f"我听到的是「{snippet}」。当前运行在离线规则模式，"
            "配置 LLM_API_KEY 后，我就能回答更复杂的问题了。"
        )


class FallbackProvider:
    """主 provider 失败时自动切换到兜底 provider，并在响应中标记 degraded。"""

    def __init__(self, primary: ChatProvider, fallback: ChatProvider) -> None:
        self.primary = primary
        self.fallback = fallback
        self.name = primary.name
        self.model = primary.model

    async def chat(self, messages: list[Message]) -> ProviderResult:
        started = time.perf_counter()
        try:
            text = await self.primary.chat(messages)
            return ProviderResult(
                text=text,
                provider=self.primary.name,
                model=self.primary.model,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
            )
        except Exception as exc:  # noqa: BLE001
            reason = getattr(exc, "message", None) or str(exc)
            text = await self.fallback.chat(messages)
            return ProviderResult(
                text=text,
                provider=self.fallback.name,
                model=self.fallback.model,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                degraded=True,
                fallback_reason=reason[:300],
            )


    async def astream(self, messages: list[Message]) -> AsyncIterator[StreamEvent]:
        produced = False
        try:
            async for event in _stream_provider(self.primary, messages):
                if event.kind == "end":
                    yield event
                    return
                produced = True
                yield event
        except Exception as exc:  # noqa: BLE001
            if produced:
                raise
            reason = getattr(exc, "message", None) or str(exc)
            async for event in _stream_provider(self.fallback, messages):
                if event.kind == "end":
                    event.degraded = True
                    event.fallback_reason = reason[:300]
                yield event


async def _stream_provider(
    provider: ChatProvider, messages: list[Message]
) -> AsyncIterator[StreamEvent]:
    """统一流式入口：provider 没有 astream 时退化为一次性生成再切片。"""
    stream = getattr(provider, "astream", None)
    if stream is not None:
        async for event in stream(messages):
            yield event
        return
    text = await provider.chat(messages)
    for index in range(0, len(text), 6):
        yield StreamEvent("delta", text=text[index : index + 6])
    yield StreamEvent("end", provider=provider.name, model=provider.model)


def build_provider(settings: Any) -> ChatProvider:
    """按配置组装 provider 链：主 provider + 规则兜底。"""
    kind = (settings.llm_provider or "auto").lower()
    rule = RuleProvider(settings.system_prompt)

    if kind == "rule":
        return rule

    if kind == "ollama":
        primary: ChatProvider = OpenAICompatProvider(
            base_url=settings.llm_base_url if "11434" in settings.llm_base_url else "http://127.0.0.1:11434/v1",
            api_key="ollama",
            model=settings.llm_model if settings.llm_model != "deepseek-flash" else "qwen2.5",
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout_s=settings.llm_timeout_s,
            name="ollama",
        )
        return FallbackProvider(primary, rule)

    if kind == "openai":
        if not settings.llm_api_key:
            return rule
        primary = OpenAICompatProvider(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout_s=settings.llm_timeout_s,
            name="openai",
        )
        return FallbackProvider(primary, rule)

    # auto：有 Key 走在线模型，否则规则引擎
    if settings.llm_api_key:
        primary = OpenAICompatProvider(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout_s=settings.llm_timeout_s,
            name="openai",
        )
        return FallbackProvider(primary, rule)
    return rule


def clean_for_speech(text: str, max_chars: int = 300) -> str:
    """去掉 Markdown / 表情等不适合朗读的符号，并限制朗读长度。"""
    cleaned = text or ""
    cleaned = re.sub(r"```.*?```", "。", cleaned, flags=re.S)
    cleaned = re.sub(r"[*_#>`~|]", "", cleaned)
    cleaned = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", cleaned)  # 链接保留文字
    cleaned = re.sub(r"[（(][^）)]{0,40}[）)]", "", cleaned)  # 括号注释不朗读
    cleaned = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", cleaned)  # emoji
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip("，,。.、；; ") + "……"
    return cleaned
