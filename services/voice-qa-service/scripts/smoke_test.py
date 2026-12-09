"""端到端冒烟测试：对已启动的服务逐项验证接口，并输出通过率报表。

用法：
    python scripts/smoke_test.py
    python scripts/smoke_test.py --base-url http://127.0.0.1:8020 --audio path\to\zh.mp3
    python scripts/smoke_test.py --api-key xxx

退出码 0 = 全部通过；1 = 存在失败项。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "smoke"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> bool:
    RESULTS.append((name, ok, note))
    flag = "PASS" if ok else "FAIL"
    color = "\033[32m" if ok else "\033[31m"
    print(f"  {color}[{flag}]\033[0m {name}" + (f" —— {note}" if note else ""))
    return ok


def ms(t0: float) -> str:
    return f"{round((time.perf_counter() - t0) * 1000)}ms"


def headers(api_key: str | None) -> dict[str, str]:
    return {"X-API-Key": api_key} if api_key else {}


def main() -> int:
    parser = argparse.ArgumentParser(description="小智语音问答服务冒烟测试")
    parser.add_argument("--base-url", default="http://127.0.0.1:8020")
    parser.add_argument("--audio", default="", help="测试音频路径（wav/mp3/m4a/ogg）")
    parser.add_argument("--api-key", default="", help="服务启用鉴权时传入")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    api_key = args.api_key or None
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    client = httpx.Client(base_url=base, timeout=args.timeout, headers=headers(api_key))

    print(f"\n目标服务：{base}\n")

    # 1. 健康检查
    print("[1/8] 健康检查")
    t0 = time.perf_counter()
    try:
        h = client.get("/api/v1/health")
    except httpx.HTTPError as exc:
        print(f"  \033[31m无法连接服务：{exc}\033[0m")
        return 1
    data = h.json()
    check("GET /api/v1/health 返回 200", h.status_code == 200, f"{ms(t0)}")
    check("ASR 就绪", bool(data.get("asr", {}).get("ready")), data.get("asr", {}).get("model", ""))
    check("ffmpeg 可用", bool(data.get("ffmpeg")), data.get("asr", {}).get("device", ""))
    llm = data.get("llm", {})
    print(f"        LLM={llm.get('provider')}/{llm.get('model')} key={llm.get('api_key_configured')}")

    # 2. 文本问答
    print("[2/8] 文本问答")
    t0 = time.perf_counter()
    r = client.post("/api/v1/ask", json={"text": "用一句话介绍一下你自己", "want_audio": False})
    body = r.json()
    ok = r.status_code == 200 and body.get("answer", {}).get("text")
    check("POST /api/v1/ask 返回回答", bool(ok), f"{ms(t0)} provider={body.get('answer', {}).get('provider')}")
    session_id = body.get("session_id", "")
    if ok:
        print(f"        回答：{body['answer']['text'][:60]}")
        print(f"        provider={body['answer']['provider']} model={body['answer']['model']} "
              f"degraded={body['answer']['degraded']}")

    # 3. 多轮上下文
    print("[3/8] 多轮上下文")
    t0 = time.perf_counter()
    r2 = client.post("/api/v1/ask", json={"text": "我刚才问了你什么？", "session_id": session_id, "want_audio": False})
    b2 = r2.json()
    check("同一 session_id 第二轮成功", r2.status_code == 200 and b2.get("answer", {}).get("turn_index") == 2,
          f"{ms(t0)} turn={b2.get('answer', {}).get('turn_index')}")

    # 4. 会话查询
    print("[4/8] 会话查询")
    r3 = client.get(f"/api/v1/sessions/{session_id}")
    s = r3.json()
    check("GET /api/v1/sessions/{id} 返回轮次", r3.status_code == 200 and len(s.get("turns", [])) >= 2,
          f"turns={len(s.get('turns', []))}")

    # 5. TTS
    print("[5/8] 语音合成")
    t0 = time.perf_counter()
    r4 = client.post("/api/v1/tts", data={"text": "你好，我是小智，很高兴认识你。"})
    tts_path = OUT_DIR / "tts.mp3"
    if r4.status_code == 200:
        tts_path.write_bytes(r4.content)
    check("POST /api/v1/tts 返回 mp3", r4.status_code == 200 and len(r4.content) > 2000,
          f"{ms(t0)} {len(r4.content)} bytes -> {tts_path.name}")

    # 6. 文本问答 + 语音
    print("[6/8] 文本问答（含语音回复）")
    t0 = time.perf_counter()
    r5 = client.post("/api/v1/ask", json={"text": "说一句欢迎词", "want_audio": True})
    b5 = r5.json()
    audio_url = (b5.get("audio") or {}).get("url", "")
    check("返回 audio.url", r5.status_code == 200 and bool(audio_url), f"{ms(t0)}")
    if audio_url:
        r6 = client.get(audio_url.replace(base, ""))
        check("音频 URL 可下载", r6.status_code == 200 and len(r6.content) > 2000, f"{len(r6.content)} bytes")

    # 7. ASR / 语音问答
    print("[7/8] 语音识别与语音问答")
    audio = Path(args.audio) if args.audio else None
    if audio and audio.exists():
        r7 = client.post("/api/v1/asr", files={"file": (audio.name, audio.read_bytes(), "audio/mpeg")})
        a7 = r7.json()
        check("POST /api/v1/asr 识别出文本", r7.status_code == 200 and bool(a7.get("text")),
              f"{a7.get('text', '')[:40]} lang={a7.get('language')} {a7.get('asr_latency_ms')}ms")

        t0 = time.perf_counter()
        r8 = client.post(
            "/api/v1/ask/voice",
            files={"file": (audio.name, audio.read_bytes(), "audio/mpeg")},
            data={"session_id": "smoke-voice", "want_audio": "true"},
        )
        v8 = r8.json()
        ok8 = r8.status_code == 200 and v8.get("asr", {}).get("text") and v8.get("answer", {}).get("text")
        check("POST /api/v1/ask/voice 全链路", bool(ok8), f"{ms(t0)}")
        if ok8:
            print(f"        ASR：{v8['asr']['text']}")
            print(f"        回答：{v8['answer']['text'][:60]}")
            print(f"        耗时：{json.dumps(v8['timings'], ensure_ascii=False)}")
    else:
        check("语音用例（跳过：未提供 --audio）", True, "如需要请加 --audio 参数")

    # 8. 异常与指标
    print("[8/8] 异常处理与指标")
    r9 = client.post("/api/v1/ask", json={"text": ""})
    check("空文本返回 422 统一错误信封", r9.status_code == 422 and r9.json().get("error", {}).get("code"),
          r9.json().get("error", {}).get("code", ""))
    r10 = client.get("/api/v1/sessions/not-exist-id")
    check("未知会话返回 404", r10.status_code == 404)
    r11 = client.get("/api/v1/metrics")
    m = r11.json()
    check("GET /api/v1/metrics 有聚合数据", r11.status_code == 200 and m.get("total_requests", 0) > 0,
          f"total={m.get('total_requests')} endpoints={list(m.get('by_endpoint', {}).keys())}")

    total = len(RESULTS)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n结果：{passed}/{total} 通过，耗时输出见上。产物目录：{OUT_DIR}")
    if passed != total:
        print("失败项：")
        for name, ok, note in RESULTS:
            if not ok:
                print(f"  - {name} {note}")
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
