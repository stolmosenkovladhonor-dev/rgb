"""Собственные виджеты в тёмном стиле на tkinter (Canvas), чтобы выглядело одинаково на любой Windows."""
from __future__ import annotations

import sys
import tkinter as tk

FONT = "Segoe UI" if sys.platform == "win32" else "TkDefaultFont"

BG = "#0d0d12"
CARD = "#17171f"
CARD2 = "#22222d"
CARD3 = "#34344a"
TEXT = "#f2f2f7"
MUTED = "#a0a0b2"
DIM = "#66667c"
OFF = "#383840"
ACCENT = "#ff6b1f"
GOOD = "#34c759"


def font(size: int = 10, bold: bool = False):
    return (FONT, size, "bold" if bold else "normal")


def hex_to_rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(r: float, g: float, b: float) -> str:
    return "#%02x%02x%02x" % (max(0, min(255, round(r))), max(0, min(255, round(g))), max(0, min(255, round(b))))


def unit_to_hex(c: tuple) -> str:
    """(r, g, b) в диапазоне 0…1 → '#rrggbb'."""
    return rgb_to_hex(c[0] * 255, c[1] * 255, c[2] * 255)


def blend(a: str, b: str, t: float) -> str:
    """Смешивает цвет a с цветом b: t=0 → a, t=1 → b."""
    ar, ag, ab = hex_to_rgb(a)
    br, bg, bb = hex_to_rgb(b)
    return rgb_to_hex(ar + (br - ar) * t, ag + (bg - ag) * t, ab + (bb - ab) * t)


class ScrollFrame(tk.Frame):
    """Прокручиваемая область; содержимое центрируется и не шире max_width."""

    def __init__(self, parent, bg: str, max_width: int | None = None):
        super().__init__(parent, bg=bg)
        self.max_width = max_width
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=20)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.pack(fill="both", expand=True)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._resize)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _resize(self, e) -> None:
        w = min(e.width, self.max_width) if self.max_width else e.width
        self.canvas.itemconfigure(self._win, width=w)
        self.canvas.coords(self._win, (e.width - w) // 2, 0)

    def _wheel(self, e) -> None:
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def set_bg(self, bg: str) -> None:
        self.configure(bg=bg)
        self.canvas.configure(bg=bg)
        self.inner.configure(bg=bg)


class Switch(tk.Canvas):
    W, H = 46, 26

    def __init__(self, parent, value: bool, command, bg: str = CARD, on_color: str = GOOD):
        super().__init__(parent, width=self.W, height=self.H, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.value, self.command, self.on_color, self.enabled = bool(value), command, on_color, True
        self.bind("<Button-1>", self._click)
        self._draw()

    def _click(self, _e) -> None:
        if not self.enabled:
            return
        self.value = not self.value
        self._draw()
        if self.command:
            self.command(self.value)

    def set(self, value: bool) -> None:
        if bool(value) != self.value:
            self.value = bool(value)
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.W, self.H
        c = self.on_color if self.value else CARD3
        self.create_oval(1, 1, h - 1, h - 1, fill=c, outline=c)
        self.create_oval(w - h + 1, 1, w - 1, h - 1, fill=c, outline=c)
        self.create_rectangle(h / 2, 1, w - h / 2, h - 1, fill=c, outline=c)
        x = w - h + 4 if self.value else 4
        self.create_oval(x, 4, x + h - 8, h - 4, fill="#ffffff", outline="#ffffff")


class Segmented(tk.Frame):
    """Переключатель из нескольких вариантов."""

    def __init__(self, parent, options: list, value: str, command, bg: str = CARD):
        super().__init__(parent, bg=bg)
        self.options, self.command, self.value, self._bg = options, command, value, bg
        self.labels: dict = {}
        for key, text in options:
            lb = tk.Label(self, text=text, font=font(10), padx=14, pady=5, cursor="hand2", bd=0)
            lb.pack(side="left", padx=(0, 6))
            lb.bind("<Button-1>", lambda e, k=key: self._pick(k))
            self.labels[key] = lb
        self._paint()

    def _pick(self, key: str) -> None:
        if key == self.value:
            return
        self.value = key
        self._paint()
        if self.command:
            self.command(key)

    def set(self, value: str) -> None:
        if value != self.value:
            self.value = value
            self._paint()

    def _paint(self) -> None:
        for key, lb in self.labels.items():
            sel = key == self.value
            lb.configure(bg=CARD3 if sel else CARD2, fg=TEXT if sel else MUTED, font=font(10, sel))


class Slider(tk.Canvas):
    PAD = 12

    def __init__(self, parent, lo: float, hi: float, value: float, accent: str = ACCENT,
                 on_change=None, on_done=None, bg: str = CARD):
        super().__init__(parent, height=28, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.lo, self.hi, self.value, self.accent = lo, hi, value, accent
        self.on_change, self.on_done, self.enabled = on_change, on_done, True
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._drag)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)

    def _from_x(self, x: float) -> float:
        w = max(1, self.winfo_width() - 2 * self.PAD)
        t = max(0.0, min(1.0, (x - self.PAD) / w))
        return self.lo + t * (self.hi - self.lo)

    def _drag(self, e) -> None:
        if not self.enabled:
            return
        self.value = self._from_x(e.x)
        self._draw()
        if self.on_change:
            self.on_change(self.value)

    def _release(self, e) -> None:
        if self.enabled and self.on_done:
            self.on_done(self.value)

    def set(self, value: float) -> None:
        self.value = value
        self._draw()

    def set_accent(self, accent: str) -> None:
        if accent != self.accent:
            self.accent = accent
            self._draw()

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2 * self.PAD + 4:
            return
        t = (self.value - self.lo) / (self.hi - self.lo) if self.hi != self.lo else 0
        x = self.PAD + t * (w - 2 * self.PAD)
        accent = self.accent if self.enabled else DIM
        cy = h // 2
        self.create_line(self.PAD, cy, w - self.PAD, cy, width=5, capstyle="round", fill=CARD3)
        self.create_line(self.PAD, cy, max(self.PAD, x), cy, width=5, capstyle="round", fill=accent)
        self.create_oval(x - 9, cy - 9, x + 9, cy + 9, fill="#ffffff" if self.enabled else MUTED, outline=accent, width=2)


class GlowBar(tk.Canvas):
    """Светящаяся полоска — образ ленты."""

    def __init__(self, parent, bg: str = CARD, width: int = 230):
        super().__init__(parent, width=width, height=26, bg=bg, highlightthickness=0, bd=0)
        self.color, self.glowing, self._bgc = OFF, False, bg
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, color: str, glowing: bool) -> None:
        if color != self.color or glowing != self.glowing:
            self.color, self.glowing = color, glowing
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        if w < 30:
            return
        y = 13
        x0, x1 = 10, w - 10
        if self.glowing:
            for width, t in ((24, 0.10), (18, 0.18), (13, 0.32)):
                self.create_line(x0, y, x1, y, width=width, capstyle="round", fill=blend(self._bgc, self.color, t))
        self.create_line(x0, y, x1, y, width=8, capstyle="round", fill=self.color)


class PowerButton(tk.Canvas):
    SIZE = 104

    def __init__(self, parent, command, bg: str = CARD):
        super().__init__(parent, width=self.SIZE, height=self.SIZE, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.command, self.lit, self.color, self.enabled, self._bgc = command, False, OFF, True, bg
        self.bind("<Button-1>", lambda e: self.enabled and self.command and self.command())
        self._draw()

    def set(self, lit: bool, color: str, enabled: bool) -> None:
        if (lit, color, enabled) != (self.lit, self.color, self.enabled):
            self.lit, self.color, self.enabled = lit, color, enabled
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        c = self.SIZE / 2
        base = blend(CARD2, self.color, 0.55) if self.lit else CARD2
        if self.lit:
            for r, t in ((50, 0.08), (45, 0.14), (41, 0.22)):
                self.create_oval(c - r, c - r, c + r, c + r, fill=blend(self._bgc, self.color, t), outline="")
        self.create_oval(c - 39, c - 39, c + 39, c + 39, fill=base, outline=blend(base, "#ffffff", 0.15), width=1)
        fg = "#ffffff" if (self.lit and self.enabled) else MUTED
        self.create_arc(c - 15, c - 13, c + 15, c + 17, start=120, extent=300, style="arc", outline=fg, width=4)
        self.create_line(c, c - 20, c, c - 3, width=4, capstyle="round", fill=fg)


class Swatches(tk.Canvas):
    SIZE = 44

    def __init__(self, parent, colors: list, command, bg: str = CARD):
        super().__init__(parent, width=self.SIZE * len(colors), height=self.SIZE, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.colors, self.command, self.selected, self.enabled, self._bgc = colors, command, None, True, bg
        self.bind("<Button-1>", self._click)
        self._draw()

    def _click(self, e) -> None:
        i = int(e.x // self.SIZE)
        if self.enabled and 0 <= i < len(self.colors):
            self.selected = i
            self._draw()
            self.command(self.colors[i])

    def set_selected(self, rgb) -> None:
        sel = self.colors.index(rgb) if rgb in self.colors else None
        if sel != self.selected:
            self.selected = sel
            self._draw()

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        for i, rgb in enumerate(self.colors):
            cx, cy = i * self.SIZE + self.SIZE / 2, self.SIZE / 2
            col = rgb_to_hex(*rgb)
            dim = 0 if self.enabled else 0.6
            ring = blend(blend(CARD2, col, 0.35), self._bgc, dim)
            self.create_oval(cx - 19, cy - 19, cx + 19, cy + 19, fill=ring, outline="")
            self.create_oval(cx - 12, cy - 12, cx + 12, cy + 12, fill=blend(col, self._bgc, dim), outline="")
            if i == self.selected:
                self.create_oval(cx - 18, cy - 18, cx + 18, cy + 18, outline="#ffffff", width=2)


class Chip(tk.Frame):
    """Кнопка эффекта: цветная точка и название."""

    def __init__(self, parent, label: str, colors: tuple, command, bg: str = CARD):
        super().__init__(parent, bg=CARD2, cursor="hand2", highlightthickness=1, highlightbackground=CARD2)
        self.colors, self.command, self.selected, self.enabled = colors, command, False, True
        self.dot = tk.Canvas(self, width=22, height=22, bg=CARD2, highlightthickness=0, bd=0)
        self.dot.pack(side="left", padx=(10, 8), pady=7)
        self.text = tk.Label(self, text=label, bg=CARD2, fg=TEXT, font=font(10), anchor="w")
        self.text.pack(side="left", fill="x", expand=True, padx=(0, 10))
        for w in (self, self.dot, self.text):
            w.bind("<Button-1>", self._click)
        self._paint()

    def _click(self, _e) -> None:
        if self.enabled:
            self.command()

    def set_selected(self, sel: bool) -> None:
        if sel != self.selected:
            self.selected = sel
            self._paint()

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self._paint()

    def _paint(self) -> None:
        bg = blend(CARD2, self.colors[0], 0.28) if self.selected else CARD2
        edge = blend(CARD2, self.colors[0], 0.6) if self.selected else CARD2
        self.configure(bg=bg, highlightbackground=edge)
        self.dot.configure(bg=bg)
        self.text.configure(bg=bg, fg=TEXT if self.enabled else DIM, font=font(10, self.selected))
        self.dot.delete("all")
        cols = list(self.colors)
        if len(cols) == 1:
            cols = [cols[0], blend(cols[0], CARD2, 0.8)]
        step = 360 / len(cols)
        for i, c in enumerate(cols):
            c = c if self.enabled else blend(c, CARD2, 0.6)
            self.dot.create_arc(3, 3, 19, 19, start=90 + i * step, extent=step, fill=c, outline=c)


class Card(tk.Frame):
    """Карточка с заголовком, значком и областью справа от заголовка."""

    def __init__(self, parent, title: str, icon: str):
        super().__init__(parent, bg=CARD, highlightthickness=1, highlightbackground=CARD2)
        head = tk.Frame(self, bg=CARD)
        head.pack(fill="x", padx=20, pady=(18, 10))
        badge = tk.Label(head, text=icon, bg=CARD2, fg=TEXT, font=font(11), width=3, height=1)
        badge.pack(side="left")
        tk.Label(head, text=title, bg=CARD, fg=TEXT, font=font(14, True)).pack(side="left", padx=12)
        self.accessory = tk.Frame(head, bg=CARD)
        self.accessory.pack(side="right")
        self.body = tk.Frame(self, bg=CARD)
        self.body.pack(fill="x", padx=20, pady=(0, 18))

    def set_edge(self, color: str) -> None:
        self.configure(highlightbackground=color)


def make_row(parent, label: str, bg: str = CARD):
    """Строка «подпись — содержимое». Возвращает (строка, виджет подписи, область содержимого)."""
    row = tk.Frame(parent, bg=bg)
    row.pack(fill="x", pady=5)
    lb = tk.Label(row, text=label, bg=bg, fg=MUTED, font=font(10), width=15, anchor="w")
    lb.pack(side="left")
    content = tk.Frame(row, bg=bg)
    content.pack(side="left", fill="x", expand=True)
    return row, lb, content
