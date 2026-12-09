"""媒体文件存储：保存 TTS 产物，按 TTL / 数量上限清理。"""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from pathlib import Path


class MediaStore:
    def __init__(self, media_dir: Path, ttl_s: int = 3600, max_files: int = 200) -> None:
        self.dir = media_dir
        self.ttl_s = ttl_s
        self.max_files = max_files
        self.dir.mkdir(parents=True, exist_ok=True)

    def save(self, data: bytes, suffix: str = ".mp3") -> str:
        name = f"tts-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{suffix}"
        (self.dir / name).write_bytes(data)
        return name

    def path(self, name: str) -> Path:
        return self.dir / name

    def cleanup(self) -> int:
        """删除过期文件；超过数量上限时按修改时间删除最旧的。返回删除数量。"""
        removed = 0
        now = time.time()
        files: list[tuple[float, Path]] = []
        for entry in self.dir.glob("*"):
            if not entry.is_file():
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            files.append((mtime, entry))
            if now - mtime > self.ttl_s:
                try:
                    entry.unlink()
                    removed += 1
                except OSError:
                    pass

        alive = [(m, p) for m, p in files if p.exists()]
        if len(alive) > self.max_files:
            alive.sort(key=lambda item: item[0])
            for _, path in alive[: len(alive) - self.max_files]:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed
