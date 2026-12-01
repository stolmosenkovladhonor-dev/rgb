"""Анализ звука и превращение его в цвет: полосы баса/середины/верхов, удары, палитры."""
from __future__ import annotations

import math
import random
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from .color import RGB, hsv

SIDES = ("all", "left", "right")


class Palette:
    RAINBOW, WARM, COOL, PARTY = "rainbow", "warm", "cool", "party"
    ALL = (RAINBOW, WARM, COOL, PARTY)
    LABELS = {RAINBOW: "Радуга", WARM: "Тёплая", COOL: "Холодная", PARTY: "Вечеринка"}

    @staticmethod
    def hue(palette: str, t: float) -> float:
        """Переводит свободно бегущую фазу оттенка в диапазон палитры."""
        f = t - math.floor(t)
        wave = 0.5 - 0.5 * math.cos(2 * math.pi * f)
        if palette == Palette.WARM:      # красный → оранжевый → жёлтый
            h = 0.95 + 0.2 * wave
            return h - math.floor(h)
        if palette == Palette.COOL:      # голубой → синий → фиолетовый
            return 0.48 + 0.32 * wave
        return f


@dataclass
class Bands:
    bass: float = 0.0
    mid: float = 0.0
    treble: float = 0.0
    level: float = 0.0
    beat: bool = False


FFT_N = 1024
_WINDOW = 0.5 * (1 - np.cos(2 * np.pi * np.arange(FFT_N) / FFT_N))


class AudioAnalyzer:
    """Из захваченного системного звука делает энергии полос по каналам (0…1 после АРУ) и удары баса.

    feed() вызывается из потока захвата звука, snapshot() — из потока света.
    """

    def __init__(self) -> None:
        self._ring = [np.zeros(0, np.float32), np.zeros(0, np.float32)]
        # Общая для обоих каналов АРУ: почти тихий канал не раздувается до полной шкалы.
        self._peak = [1e-9] * 4
        self._bass_avg = [0.0, 0.0]
        self._last_beat = [0.0, 0.0]
        self._clock = 0.0
        self._latest = [Bands(), Bands()]
        self._pending = [False, False]
        self._last_feed = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._ring = [np.zeros(0, np.float32), np.zeros(0, np.float32)]
            self._latest = [Bands(), Bands()]
            self._pending = [False, False]

    def feed(self, channels: list, sample_rate: float) -> None:
        """channels — список одномерных float32-массивов (1 канал = моно, 2+ = стерео)."""
        if not channels or len(channels[0]) == 0:
            return
        dt = len(channels[0]) / sample_rate
        self._clock += dt
        self._last_feed = time.monotonic()
        for ch in range(2):
            data = np.asarray(channels[min(ch, len(channels) - 1)], dtype=np.float32)
            ring = np.concatenate((self._ring[ch], data))
            if len(ring) > FFT_N:
                ring = ring[-FFT_N:]
            self._ring[ch] = ring
            if len(ring) == FFT_N:
                self._analyse(ch, sample_rate, dt)

    def snapshot(self) -> list:
        """Последние полосы для [левый, правый]; удар сообщается один раз."""
        with self._lock:
            out = [Bands(b.bass, b.mid, b.treble, b.level, False) for b in self._latest]
            for ch in range(2):
                out[ch].beat = self._pending[ch]
                self._pending[ch] = False
            stale = time.monotonic() - self._last_feed > 0.3
        if stale:
            # Loopback молчит, когда ничего не играет: считаем это тишиной.
            return [Bands(), Bands()]
        return out

    def _analyse(self, ch: int, sr: float, dt: float) -> None:
        samples = self._ring[ch]
        rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
        if rms <= 0.0004:
            with self._lock:
                self._latest[ch] = Bands()
            return
        spec = np.fft.rfft(samples * _WINDOW)
        mag2 = (spec.real ** 2 + spec.imag ** 2)[1:FFT_N // 2]
        freqs = np.arange(1, FFT_N // 2) * (sr / FFT_N)
        bass = float(mag2[freqs < 150].sum())
        mid = float(mag2[(freqs >= 150) & (freqs < 2000)].sum())
        treble = float(mag2[(freqs >= 2000) & (freqs < 12000)].sum())
        raw = [math.sqrt(bass), math.sqrt(mid), math.sqrt(treble), rms]
        # АРУ: пик «остывает» вдвое примерно за 4 с (оба канала вызывают это, поэтому по 8 с на вызов).
        decay = 0.5 ** (dt / 8)
        norm = [0.0] * 4
        for i in range(4):
            self._peak[i] = max(raw[i], self._peak[i] * decay)
            norm[i] = min(1.0, raw[i] / self._peak[i])
        self._bass_avg[ch] += (norm[0] - self._bass_avg[ch]) * min(1.0, dt / 0.8)
        # Удар = скачок баса, который ещё и доминирует в спектре (хэты и малый барабан не считаются).
        share = raw[0] / max(1e-12, raw[0] + raw[1] + raw[2])
        beat = (norm[0] > 0.55 and norm[0] > self._bass_avg[ch] * 1.3 + 0.05
                and share > 0.3 and self._clock - self._last_beat[ch] > 0.2)
        if beat:
            self._last_beat[ch] = self._clock
        with self._lock:
            self._latest[ch] = Bands(norm[0], norm[1], norm[2], norm[3])
            if beat:
                self._pending[ch] = True


@dataclass(frozen=True)
class MusicParams:
    drift: float
    beat_jump: float
    flash: float
    floor: float
    release: float


class MusicLight:
    """Формирует цвета из энергий полос: общий оттенок плывёт от середины и прыгает на ударах;
    яркость у каждой стороны своя (бас + громкость, быстрая атака, медленный спад) плюс вспышки на ударах."""

    def __init__(self) -> None:
        self.hue = random.random()
        self._bright: dict = {}
        self._flash: dict = {}

    def frame(self, lr: list, dt: float, split: bool, palette: str, p: MusicParams, sensitivity: float) -> dict:
        s = sensitivity

        def scaled(b: Bands) -> Bands:
            return Bands(min(1, b.bass * s), min(1, b.mid * s), min(1, b.treble * s), min(1, b.level * s), b.beat)

        l, r = scaled(lr[0]), scaled(lr[1])
        merged = Bands(max(l.bass, r.bass), max(l.mid, r.mid), max(l.treble, r.treble),
                       max(l.level, r.level), l.beat or r.beat)
        self.hue += dt * p.drift * (1 + 2 * merged.mid)
        if merged.beat:
            self.hue += random.uniform(0.2, 0.6) if palette == Palette.PARTY else p.beat_jump

        out: dict = {}
        for side in (SIDES if split else ("all",)):
            b = l if side == "left" else r if side == "right" else merged
            target = p.floor + (1 - p.floor) * min(1.0, 0.65 * b.bass + 0.45 * b.level)
            v = self._bright.get(side, p.floor)
            v += (target - v) * min(1.0, dt * (25 if target > v else p.release))
            self._bright[side] = v
            f = self._flash.get(side, 0.0) * math.exp(-dt / 0.12)
            if b.beat:
                f = p.flash
            self._flash[side] = f
            value = min(1.0, v + f * (1 - v))
            # Хэты и тарелки сдвигают цвет к белому — «искрит».
            sat = 1 - min(0.5, b.treble * 0.35 * (0.5 + p.flash))
            h = Palette.hue(palette, self.hue + (0.06 if side == "right" and split else 0))
            out[side] = hsv(h, sat, value)
        return out
