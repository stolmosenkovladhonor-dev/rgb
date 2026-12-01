"""Работа с цветом: HSV и поиск доминирующего цвета кадра."""
from __future__ import annotations

import numpy as np

RGB = tuple  # (r, g, b), каждый 0…1


def hsv(h: float, s: float, v: float) -> RGB:
    h = h % 1.0
    i = int(h * 6) % 6
    f = h * 6 - int(h * 6)
    p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
    return [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i]


BIN_COUNT = 24


def dominant(frame: np.ndarray, columns: tuple = (0.0, 1.0), boost: float = 1.35) -> tuple:
    """Доминирующий яркий цвет кадра (RGB uint8, форма (h, w, 3)) и средняя яркость.

    Пиксели раскладываются по оттенку в 24 корзины с весом «насыщенность² × яркость»;
    побеждает самая тяжёлая тройка соседних корзин. Почти серое содержимое
    (документы, терминал) даёт тёплый белый, масштабированный яркостью экрана.
    """
    h, w = frame.shape[:2]
    x0 = int(columns[0] * w)
    x1 = max(x0 + 1, int(columns[1] * w))
    px = frame[:, x0:x1, :3].reshape(-1, 3).astype(np.float64) / 255.0
    n = px.shape[0]
    if n == 0:
        return (0.0, 0.0, 0.0), 0.0
    r, g, b = px[:, 0], px[:, 1], px[:, 2]
    mx = px.max(axis=1)
    mn = px.min(axis=1)
    lum = float(np.sum(0.2126 * r + 0.7152 * g + 0.0722 * b) / n)

    safe_mx = np.where(mx == 0, 1, mx)
    s = np.where(mx == 0, 0.0, (mx - mn) / safe_mx)
    mask = (s > 0.22) & (mx > 0.12)
    level = min(1.0, 0.12 + lum * 1.3)
    if not mask.any():
        return (1.0 * level, 0.72 * level, 0.45 * level), lum

    r, g, b, mx, mn, s = r[mask], g[mask], b[mask], mx[mask], mn[mask], s[mask]
    d = mx - mn
    hue = np.where(mx == r, (g - b) / d, np.where(mx == g, 2 + (b - r) / d, 4 + (r - g) / d))
    hue = np.mod(hue / 6.0, 1.0)
    wt = s * s * mx
    idx = np.minimum(BIN_COUNT - 1, (hue * BIN_COUNT).astype(int))
    bw = np.bincount(idx, weights=wt, minlength=BIN_COUNT)
    br = np.bincount(idx, weights=r * wt, minlength=BIN_COUNT)
    bg = np.bincount(idx, weights=g * wt, minlength=BIN_COUNT)
    bb = np.bincount(idx, weights=b * wt, minlength=BIN_COUNT)
    vivid = float(wt.sum())
    if vivid / n <= 0.015:
        return (1.0 * level, 0.72 * level, 0.45 * level), lum

    triple = bw + np.roll(bw, 1) + np.roll(bw, -1)
    best = int(np.argmax(triple))
    sel = [(best - 1) % BIN_COUNT, best, (best + 1) % BIN_COUNT]
    tw = bw[sel].sum()
    rr, gg, bb_ = float(br[sel].sum() / tw), float(bg[sel].sum() / tw), float(bb[sel].sum() / tw)
    # Нормируем до полной яркости и поднимаем насыщенность: на лентах цвета иначе выглядят блёклыми.
    m = max(rr, gg, bb_, 0.001)
    rr, gg, bb_ = rr / m, gg / m, bb_ / m
    lowest = min(rr, gg, bb_)
    rr = max(0.0, 1 - (1 - rr) * boost)
    gg = max(0.0, 1 - (1 - gg) * boost)
    bb_ = max(0.0, 1 - (1 - bb_) * boost)
    if lowest > 0.9:
        rr, gg, bb_ = 1.0, 0.72, 0.45
    v = min(1.0, 0.3 + lum * 1.4 + min(0.3, vivid / n))
    return (rr * v, gg * v, bb_ * v), lum
