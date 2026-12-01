"""Захват экрана/окна и системного звука на Windows.

Всё, что зависит от Windows, импортируется внутри функций, поэтому модуль безопасно
импортируется и на других системах (для тестов геометрии).
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass

import numpy as np

FRAME_W, FRAME_H = 64, 36
MIN_WINDOW = 120


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)


@dataclass(frozen=True)
class FrontWindow:
    hwnd: int
    pid: int
    title: str
    owner: str
    rect: Rect


def pick_monitor(monitors: list, point: tuple | None) -> Rect:
    """Монитор, в котором лежит точка; иначе первый (основной)."""
    if point is not None:
        for m in monitors:
            if m.left <= point[0] < m.right and m.top <= point[1] < m.bottom:
                return m
    return monitors[0]


def clip_to(rect: Rect, bounds: Rect) -> Rect | None:
    r = Rect(max(rect.left, bounds.left), max(rect.top, bounds.top),
             min(rect.right, bounds.right), min(rect.bottom, bounds.bottom))
    return r if r.width > 1 and r.height > 1 else None


# ---------------------------------------------------------------------------
# Передний план (только Windows)
# ---------------------------------------------------------------------------

_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def foreground_window() -> FrontWindow | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32, dwm, kernel32 = ctypes.windll.user32, ctypes.windll.dwmapi, ctypes.windll.kernel32
    hwnd = user32.GetForegroundWindow()
    if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None

    cls = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, cls, 128)
    if cls.value in _SHELL_CLASSES:
        return None

    rc = wintypes.RECT()
    # Реальные границы окна без невидимой тени; запасной вариант — GetWindowRect.
    if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rc), ctypes.sizeof(rc)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
    rect = Rect(rc.left, rc.top, rc.right, rc.bottom)
    if rect.width < MIN_WINDOW or rect.height < MIN_WINDOW:
        return None

    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    owner = ""
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        try:
            size = wintypes.DWORD(520)
            path = ctypes.create_unicode_buffer(520)
            if kernel32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
                owner = path.value.rsplit("\\", 1)[-1].removesuffix(".exe")
        finally:
            kernel32.CloseHandle(h)
    return FrontWindow(int(hwnd), pid.value, buf.value, owner, rect)


def exclude_from_capture(hwnd: int) -> bool:
    """Скрывает окно приложения от захвата экрана (Windows 10 2004+), чтобы подсветка
    самого окна не попадала в кадр и не создавала обратную связь."""
    if sys.platform != "win32":
        return False
    import ctypes
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11))  # WDA_EXCLUDEFROMCAPTURE
    except Exception:
        return False


def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Экран
# ---------------------------------------------------------------------------

class ScreenGrabber:
    """Берёт область экрана и сжимает до 64×36. Создавать и использовать в одном потоке."""

    def __init__(self) -> None:
        import mss
        self._sct = mss.mss()

    def monitors(self) -> list:
        return [Rect(m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"])
                for m in self._sct.monitors[1:]] or [Rect(0, 0, 1920, 1080)]

    def grab(self, region: Rect) -> np.ndarray:
        from PIL import Image
        shot = self._sct.grab({"left": region.left, "top": region.top,
                               "width": region.width, "height": region.height})
        img = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)
        img = img.resize((FRAME_W, FRAME_H), Image.Resampling.BOX, reducing_gap=2.0)
        return np.asarray(img, dtype=np.uint8)

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Звук (WASAPI loopback через soundcard)
# ---------------------------------------------------------------------------

class LoopbackAudio:
    """Читает всё, что играет в колонках по умолчанию. Блокирующий read() — вызывать из своего потока."""

    SAMPLE_RATE = 48000
    BLOCK = 512

    def __init__(self) -> None:
        import soundcard as sc
        self._sc = sc
        self._speaker_name = ""
        self._rec_ctx = None
        self._rec = None
        self.open()

    def open(self) -> None:
        self.close()
        speaker = self._sc.default_speaker()
        self._speaker_name = speaker.name
        mic = self._sc.get_microphone(speaker.name, include_loopback=True)
        self._rec_ctx = mic.recorder(samplerate=self.SAMPLE_RATE, channels=2, blocksize=self.BLOCK * 4)
        self._rec = self._rec_ctx.__enter__()

    def default_changed(self) -> bool:
        try:
            return self._sc.default_speaker().name != self._speaker_name
        except Exception:
            return False

    def read(self) -> list:
        data = self._rec.record(numframes=self.BLOCK)  # (n, ch) float32
        data = np.asarray(data, dtype=np.float32)
        if data.ndim == 1:
            return [data]
        return [np.ascontiguousarray(data[:, c]) for c in range(data.shape[1])]

    def close(self) -> None:
        if self._rec_ctx is not None:
            try:
                self._rec_ctx.__exit__(None, None, None)
            except Exception:
                pass
        self._rec_ctx = self._rec = None
