r"""对语音对话服务（voice-dialog-service）的 ASR/TTS/端到端接口做自动化验证并生成指标报告。

用法（在项目任意位置，需用 xiaozhi-esp32-server\.venv 的 python）:
  <repo>\xiaozhi-esp32-server\.venv\Scripts\python.exe services\voice-dialog-service\verify_api.py

输出:
  - 控制台打印每项结果（UTF-8）
  - verification_report.json（指标汇总）
  - samples_output\*.mp3（TTS 生成的音频样本）
"""

import json
import statistics
import subprocess
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8010"
SERVICE_DIR = Path(__file__).resolve().parent
SAMPLES_DIR = SERVICE_DIR / "samples_output"
SERVER_DIR = (SERVICE_DIR.parent.parent / "xiaozhi-esp32-server" / "main" / "xiaozhi-server").resolve()
EXAMPLES = SERVER_DIR / "models" / "SenseVoiceSmall" / "example"
REPORT = SERVICE_DIR / "verification_report.json"

SAMPLES_DIR.mkdir(exist_ok=True)
client = httpx.Client(timeout=180.0)


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    idx = min(len(values) - 1, max(0, int(round((len(values) - 1) * p))))
    return round(values[idx], 1)


def stats(values: list[float]) -> dict:
    return {
        "count": len(values),
        "avg_ms": round(statistics.mean(values), 1),
        "p50_ms": pct(values, 0.5),
        "p95_ms": pct(values, 0.95),
        "min_ms": round(min(values), 1),
        "max_ms": round(max(values), 1),
    }


def probe_audio(path: Path) -> dict:
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = out.stderr or ""
    info = {}
    for line in text.splitlines():
        line = line.strip()
        if "Duration:" in line:
            info["duration"] = line.split("Duration:")[1].split(",")[0].strip()
        if "Audio:" in line:
            info["audio"] = line.split("Audio:")[1].strip()
        if "Stream #" in line and "Audio" in line:
            info["stream"] = line
    if not info:
        info["error"] = text[-300:]
    return info


def main() -> None:
    report = {}
    print("=" * 70)
    print("1) GET /api/v1/health")
    health = client.get(f"{BASE}/api/v1/health").json()
    print(json.dumps(health, ensure_ascii=False, indent=2))
    report["health"] = health

    print("=" * 70)
    print("2) POST /api/v1/asr（中文/英文/日文样本各 1 次 + 中文重复 5 次）")
    asr_results = []
    asr_latencies = []
    for lang_file in ["zh.mp3", "en.mp3", "ja.mp3"]:
        path = EXAMPLES / lang_file
        with path.open("rb") as f:
            r = client.post(f"{BASE}/api/v1/asr", files={"file": (lang_file, f, "audio/mpeg")}, data={"language": "auto"})
        body = r.json()
        print(f"  {lang_file}: HTTP {r.status_code} ->", json.dumps(body, ensure_ascii=False))
        asr_results.append({"sample": lang_file, "status": r.status_code, **body})
        if r.status_code == 200:
            asr_latencies.append(body["latency_ms"])
    for i in range(5):
        with (EXAMPLES / "zh.mp3").open("rb") as f:
            r = client.post(f"{BASE}/api/v1/asr", files={"file": ("zh.mp3", f, "audio/mpeg")}, data={"language": "auto"})
        body = r.json()
        if r.status_code == 200:
            asr_latencies.append(body["latency_ms"])
    report["asr"] = {"samples": asr_results, "latency": stats(asr_latencies)}
    print("  ASR 耗时(毫秒):", json.dumps(stats(asr_latencies), ensure_ascii=False))

    print("=" * 70)
    print("3) POST /api/v1/tts（中文/英文各 2 次 + 长文本 1 次）")
    tts_results = []
    tts_latencies = []
    texts = [
        "你好，我是小智，这是语音合成接口验证。",
        "今天天气怎么样？适合出门散步吗？",
        "Hello, this is the xiaozhi text to speech verification.",
        "一二三四五，上山打老虎。",
        "这是一段较长的测试文本，用于验证微软 Edge TTS 在服务器端的合成耗时与稳定性。",
    ]
    for idx, text in enumerate(texts):
        r = client.post(f"{BASE}/api/v1/tts", data={"text": text})
        latency = float(r.headers.get("X-Latency-Ms", "0"))
        out = SAMPLES_DIR / f"tts_{idx}.mp3"
        out.write_bytes(r.content)
        print(f"  text[{idx}] HTTP {r.status_code} bytes={len(r.content)} latency={latency}ms -> {out.name}")
        tts_results.append(
            {
                "text": text,
                "status": r.status_code,
                "size_bytes": len(r.content),
                "latency_ms": latency,
                "audio_url": r.headers.get("X-Audio-Url"),
                "voice": r.headers.get("X-Voice"),
                "audio_info": probe_audio(out),
            }
        )
        if r.status_code == 200:
            tts_latencies.append(latency)
    report["tts"] = {"samples": tts_results, "latency": stats(tts_latencies)}
    print("  TTS 耗时(毫秒):", json.dumps(stats(tts_latencies), ensure_ascii=False))

    print("=" * 70)
    print("4) POST /api/v1/voice/chat（模拟语音输入 -> ASR -> 回复 -> TTS）")
    chat_rounds = []
    for idx in range(2):
        with (EXAMPLES / "zh.mp3").open("rb") as f:
            r = client.post(
                f"{BASE}/api/v1/voice/chat",
                files={"file": ("zh.mp3", f, "audio/mpeg")},
                data={"reply": "好的，我在。这是服务器模拟的语音回复。"},
            )
        body = r.json()
        print(f"  round[{idx}] HTTP {r.status_code} ->", json.dumps(body, ensure_ascii=False))
        chat_rounds.append({"status": r.status_code, **body})
    report["voice_chat"] = chat_rounds

    print("=" * 70)
    print("5) GET /api/v1/metrics（服务端聚合指标）")
    metrics = client.get(f"{BASE}/api/v1/metrics").json()
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    report["metrics"] = metrics

    report["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=" * 70)
    print(f"报告已写入: {REPORT}")


if __name__ == "__main__":
    main()
