"""Простое хранилище настроек в JSON (%APPDATA%\\LEDStrip\\settings.json)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


def default_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "LEDStrip" / "settings.json"


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else default_path()
        self._lock = threading.Lock()
        self._data: dict = {}
        try:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self._data, dict):
                self._data = {}
        except Exception:
            self._data = {}
        self._timer: threading.Timer | None = None

    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value) -> None:
        with self._lock:
            self._data[key] = value
        self._schedule_save()

    def _schedule_save(self) -> None:
        # Сохраняем с задержкой, чтобы не писать файл на каждый сдвиг ползунка.
        with self._lock:
            if self._timer and self._timer.is_alive():
                return  # уже запланировано: сохранится актуальное состояние
            self._timer = threading.Timer(0.5, self.save)
            self._timer.daemon = True
            self._timer.start()

    def save(self) -> None:
        with self._lock:
            data = json.dumps(self._data, ensure_ascii=False, indent=2)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            pass
