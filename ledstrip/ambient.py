"""Ambient: подсветка в стиле Hue Sync. Режим «Экран» берёт доминирующий яркий цвет экрана (или переднего окна)
и плавно подводит к нему ленты; режим «Музыка» управляет лентами по системному звуку."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

import numpy as np

from .audio import SIDES, AudioAnalyzer, MusicLight, MusicParams, Palette
from .color import RGB, dominant
from .protocol import Cmd

# Какую часть экрана повторяет лента в режиме «Сторона».
SIDE_COLUMNS = {"all": (0.0, 1.0), "left": (0.0, 0.5), "right": (0.5, 1.0)}

MODES = ("screen", "music")
SOURCES = ("window", "display")
PROFILES = ("video", "game")
LEVELS = ("subtle", "moderate", "high", "extreme")

TICK_RATE = 30.0


@dataclass(frozen=True)
class LevelParams:
    smoothing: float    # сглаживание экрана, 0 = мгновенно
    boost: float        # подъём насыщенности
    game_flash: float
    music: MusicParams


def level_params(level: str) -> LevelParams:
    i = LEVELS.index(level)
    return LevelParams(
        smoothing=(0.9, 0.72, 0.5, 0.25)[i],
        boost=(1.1, 1.3, 1.5, 1.8)[i],
        game_flash=(0.35, 0.55, 0.8, 1.0)[i],
        music=MusicParams(drift=(0.01, 0.025, 0.05, 0.08)[i], beat_jump=(0.04, 0.08, 0.15, 0.25)[i],
                          flash=(0.15, 0.35, 0.6, 1.0)[i], floor=(0.35, 0.2, 0.1, 0.03)[i],
                          release=(1.5, 3, 5, 8)[i]),
    )


class Ambient:
    def __init__(self, settings=None) -> None:
        self._settings = settings
        g = self._load
        self.mode = g("mode", "screen", MODES)
        self.source = g("source", "window", SOURCES)
        self.profile = g("profile", "video", PROFILES)
        self.level = g("level", "moderate", LEVELS)
        self.palette = g("palette", Palette.RAINBOW, Palette.ALL)
        self.sensitivity = float(settings.get("sensitivity", 1.0)) if settings else 1.0
        self.intensity = float(settings.get("intensity", 1.0)) if settings else 1.0
        self.split = bool(settings.get("split", False)) if settings else False

        self.running = False
        self.source_name = ""
        self.error = ""
        self.preview: dict = {}          # side -> (r, g, b) 0…1, для интерфейса

        # (side, split, bytes) -> None
        self.output = None
        self.on_start = None

        self._lock = threading.Lock()
        self._current: dict = {}
        self._last_sent: dict = {}
        self._target: dict = {}
        self._lum_avg = 0.0
        self._flash_pending = 0.0
        self._cut_pending = False
        self._flash = 0.0
        self._fast_ticks = 0
        self._params = level_params(self.level)

        self._analyzer = AudioAnalyzer()
        self._music = MusicLight()
        self._stop = threading.Event()
        self._threads: list = []
        self._retarget_now = threading.Event()
        self._own_pids: set = set()

    # ------------------------------------------------------------------ настройки

    def _load(self, key, default, allowed):
        v = self._settings.get(key, default) if self._settings else default
        return v if v in allowed else default

    def set(self, key: str, value) -> None:
        """Единая точка изменения настроек: сохраняет и применяет."""
        setattr(self, key, value)
        if self._settings:
            self._settings.set(key, value)
        if key == "split":
            self._last_sent = {}
        if key in ("level", "profile"):
            self._params = level_params(self.level)
        if key in ("mode", "profile") and self.running:
            self._restart()
        if key == "source" and self.running:
            self._retarget_now.set()

    def add_own_pid(self, pid: int) -> None:
        self._own_pids.add(pid)

    # ------------------------------------------------------------------ запуск и остановка

    def toggle(self) -> None:
        self.stop() if self.running else self.start()

    def start(self) -> None:
        if self.running:
            return
        self.error = ""
        self.running = True
        self._stop = threading.Event()
        self._analyzer.reset()
        self._last_sent = {}
        if self.on_start:
            try:
                self.on_start()
            except Exception:
                pass
        self._spawn()

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self._stop.set()
        self.source_name = ""
        self._threads = []

    def _restart(self) -> None:
        self._stop.set()
        self._stop = threading.Event()
        self._analyzer.reset()
        self._last_sent = {}
        self.source_name = ""
        self._spawn()

    def _spawn(self) -> None:
        stop = self._stop
        targets = [self._tick_loop, self._audio_loop if self.mode == "music" else self._screen_loop]
        self._threads = [threading.Thread(target=t, args=(stop,), daemon=True, name=t.__name__) for t in targets]
        for t in self._threads:
            t.start()

    # ------------------------------------------------------------------ потоки

    def _tick_loop(self, stop: threading.Event) -> None:
        period = 1 / TICK_RATE
        nxt = time.monotonic()
        while not stop.is_set():
            try:
                self.step()
            except Exception as e:  # noqa: BLE001 — один сбой не должен убивать подсветку
                self.error = f"Ошибка: {e}"
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                stop.wait(delay)
            else:
                nxt = time.monotonic()

    def _screen_loop(self, stop: threading.Event) -> None:
        from . import capture
        try:
            grabber = capture.ScreenGrabber()
        except Exception as e:  # noqa: BLE001
            self.error = f"Захват экрана недоступен: {e}"
            return
        region = None
        last_check = 0.0
        key = None
        try:
            while not stop.is_set():
                t0 = time.monotonic()
                force = self._retarget_now.is_set()
                if force or t0 - last_check > 0.3 or region is None:
                    self._retarget_now.clear()
                    last_check = t0
                    new = self._choose_target(grabber, key, force)
                    if new is not None:
                        key, region, self.source_name = new
                try:
                    if region is not None:
                        self.screen_frame(grabber.grab(region))
                        self.error = ""
                except Exception as e:  # noqa: BLE001
                    self.error = f"Не удалось захватить экран: {e}"
                    region = None
                    key = None
                fps = 24 if self.profile == "game" else 12
                delay = 1 / fps - (time.monotonic() - t0)
                if delay > 0:
                    stop.wait(delay)
        finally:
            grabber.close()

    def _choose_target(self, grabber, key, force):
        """Возвращает (ключ, область, имя) или None, если цель менять не нужно."""
        from . import capture
        front = capture.foreground_window()
        own = front is not None and front.pid in self._own_pids
        # Пока наше окно впереди, продолжаем следить за тем, что захватывали раньше.
        if own and not force and key is not None:
            return None
        monitors = grabber.monitors()
        wants_window = self.source == "window" and front is not None and not own
        if wants_window:
            mon = capture.pick_monitor(monitors, front.rect.center)
            clipped = capture.clip_to(front.rect, mon)
            if clipped is not None:
                new_key = f"w{front.hwnd}:{clipped}"
                name = front.owner or "Приложение"
                if front.title:
                    name += f" — {front.title}"
                if new_key == key and not force:
                    return None
                return new_key, clipped, name
        mon = capture.pick_monitor(monitors, front.rect.center if front else None)
        new_key = f"d{mon}"
        if new_key == key and not force:
            return None
        return new_key, mon, f"Экран {mon.width}×{mon.height}"

    def _audio_loop(self, stop: threading.Event) -> None:
        from . import capture
        try:
            audio = capture.LoopbackAudio()
        except Exception as e:  # noqa: BLE001
            self.error = f"Захват звука недоступен: {e}"
            return
        self.source_name = "Системный звук"
        last_check = time.monotonic()
        try:
            while not stop.is_set():
                try:
                    chans = audio.read()
                    self._analyzer.feed(chans, audio.SAMPLE_RATE)
                    self.error = ""
                except Exception as e:  # noqa: BLE001
                    self.error = f"Ошибка звука: {e}"
                    stop.wait(1.0)
                    try:
                        audio.open()
                    except Exception:
                        pass
                if time.monotonic() - last_check > 3:
                    last_check = time.monotonic()
                    if audio.default_changed():
                        try:
                            audio.open()
                        except Exception:
                            pass
        finally:
            audio.close()

    # ------------------------------------------------------------------ анализ кадра

    def screen_frame(self, frame: np.ndarray) -> None:
        """Принимает кадр 64×36 RGB, обновляет целевые цвета и триггеры вспышек."""
        p = self._params
        game = self.profile == "game"
        with self._lock:
            prev_all = self._target.get("all")
        t: dict = {}
        lum = 0.0
        for side in SIDES:
            c, l = dominant(frame, SIDE_COLUMNS[side], p.boost)
            t[side] = c
            if side == "all":
                lum = l
        with self._lock:
            self._target = t
            # Игра: резкий скачок яркости (взрыв, вспышка выстрела, попадание) даёт вспышку.
            if game and lum - self._lum_avg > 0.12:
                self._flash_pending = max(self._flash_pending, p.game_flash * min(1.0, (lum - self._lum_avg) * 4))
            # Видео: большая смена цвета между кадрами — это склейка, подстройка должна быть быстрой.
            if not game and prev_all is not None:
                a, b = prev_all, t["all"]
                if abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) > 0.9:
                    self._cut_pending = True
            self._lum_avg += (lum - self._lum_avg) * 0.5

    # ------------------------------------------------------------------ выход

    def step(self) -> None:
        colours = self._music_step() if self.mode == "music" else self._screen_step()
        k = self.intensity * 255
        for side, c in colours.items():
            out = (round(c[0] * k), round(c[1] * k), round(c[2] * k))
            last = self._last_sent.get(side, (-1, -1, -1))
            if abs(out[0] - last[0]) + abs(out[1] - last[1]) + abs(out[2] - last[2]) < 3:
                continue
            self._last_sent[side] = out
            self.preview[side] = (c[0], c[1], c[2])
            if self.output:
                self.output(side, self.split, Cmd.color(*out))

    def _music_step(self) -> dict:
        return self._music.frame(self._analyzer.snapshot(), 1 / TICK_RATE, self.split, self.palette,
                                 self._params.music, self.sensitivity)

    def _screen_step(self) -> dict:
        with self._lock:
            targets = dict(self._target)
            new_flash, cut = self._flash_pending, self._cut_pending
            self._flash_pending = 0.0
            self._cut_pending = False

        # Экспоненциальное сглаживание: 0 → скачок за один такт, 0.9 → плавный ход около 2 с. В играх быстрее.
        smoothing = self._params.smoothing * (0.6 if self.profile == "game" else 1.0)
        k = 1 - math.pow(smoothing, 0.35) * 0.985
        if cut:
            self._fast_ticks = 5
        if self._fast_ticks > 0:
            k = max(k, 0.45)
            self._fast_ticks -= 1
        self._flash = max(self._flash * 0.72, new_flash)
        flash = self._flash

        out: dict = {}
        for side in (SIDES if self.split else ("all",)):
            t = targets.get(side)
            if t is None:
                continue
            c = self._current.get(side, (0.0, 0.0, 0.0))
            c = (c[0] + (t[0] - c[0]) * k, c[1] + (t[1] - c[1]) * k, c[2] + (t[2] - c[2]) * k)
            self._current[side] = c
            if flash > 0.01:
                m = max(c[0], c[1], c[2], 0.001)

                def lift(x: float) -> float:
                    return min(1.0, x + (x / m - x) * flash + 0.25 * flash)

                out[side] = (lift(c[0]), lift(c[1]), lift(c[2]))
            else:
                out[side] = c
        return out
