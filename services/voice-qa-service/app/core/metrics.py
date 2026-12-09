"""请求指标：逐条追加 JSONL，提供聚合视图（次数、成功率、延迟分位）。"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class MetricsStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        endpoint: str,
        ok: bool,
        latency_ms: float,
        detail: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        row: dict[str, Any] = {
            "ts": now_iso(),
            "endpoint": endpoint,
            "ok": ok,
            "latency_ms": round(latency_ms, 1),
        }
        if detail:
            row["detail"] = detail
        if error:
            row["error"] = error
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _rows(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def summary(self) -> dict[str, Any]:
        rows = self._rows()
        buckets: dict[str, dict[str, Any]] = {}
        for row in rows:
            endpoint = str(row.get("endpoint", "unknown"))
            bucket = buckets.setdefault(
                endpoint, {"count": 0, "ok": 0, "total_ms": 0.0, "latencies": [], "last_error": None}
            )
            bucket["count"] += 1
            if row.get("ok"):
                bucket["ok"] += 1
            latency = float(row.get("latency_ms", 0) or 0)
            bucket["total_ms"] += latency
            bucket["latencies"].append(latency)
            if row.get("error"):
                bucket["last_error"] = row["error"]

        result: dict[str, Any] = {}
        for endpoint, bucket in buckets.items():
            latencies = sorted(bucket.pop("latencies"))
            count = len(latencies)
            if not count:
                continue

            def pct(p: float) -> float:
                idx = min(count - 1, max(0, int(round((count - 1) * p))))
                return round(latencies[idx], 1)

            result[endpoint] = {
                "count": bucket["count"],
                "ok": bucket["ok"],
                "success_rate": round(bucket["ok"] / bucket["count"], 4),
                "avg_ms": round(bucket["total_ms"] / count, 1),
                "p50_ms": pct(0.5),
                "p95_ms": pct(0.95),
                "min_ms": latencies[0],
                "max_ms": latencies[-1],
                "last_error": bucket["last_error"],
            }
        return {"total_requests": len(rows), "by_endpoint": result}
