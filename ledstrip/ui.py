"""Главное окно LED Strip (tkinter)."""
from __future__ import annotations

import os
import sys
import time
import tkinter as tk
from tkinter import colorchooser, simpledialog

from . import capture
from .ambient import LEVELS, MODES, PROFILES, SOURCES
from .audio import Palette
from .protocol import EFFECT_KINDS, EFFECTS, SWATCHES, Cmd, Effect
from .strips import CONNECTING, READY, SIDE_ALL, SIDE_LEFT, SIDE_RIGHT
from .widgets import (ACCENT, BG, CARD, CARD2, CARD3, DIM, MUTED, OFF, TEXT, Card, Chip, GlowBar, PowerButton, ScrollFrame,
                      Segmented, Slider, Swatches, Switch, blend, font, make_row, rgb_to_hex, unit_to_hex)

SIDE_LABELS = {SIDE_ALL: "Все", SIDE_LEFT: "Левая", SIDE_RIGHT: "Правая"}
MODE_LABELS = {"screen": "Экран", "music": "Музыка"}
LEVEL_LABELS = {"subtle": "Слабая", "moderate": "Средняя", "high": "Высокая", "extreme": "Максимум"}
PROFILE_LABELS = {"video": "Видео", "game": "Игра"}
SOURCE_LABELS = {"window": "Активное окно", "display": "Весь экран"}


def plural(n: int, forms: tuple) -> str:
    """plural(2, ('лента', 'ленты', 'лент')) → 'ленты'."""
    n = abs(n)
    if 11 <= n % 100 <= 19:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


class App:
    def __init__(self, root: tk.Tk, strips, ambient, settings) -> None:
        self.root, self.strips, self.ambient, self.settings = root, strips, ambient, settings
        self.color = (255, 107, 31)
        self.effect: Effect | None = None
        self.brightness, self.speed = 100.0, 50.0
        self._sig = None
        self._glow_sig = None
        self._last_live: dict = {}
        self._rows: dict = {}          # addr -> (dot canvas, tag label) для живого цвета
        self._bars: list = []          # (addr, GlowBar)
        self._cards: list = []
        self._free_widgets: list = []  # виджеты, которые недоступны при включённой синхронизации
        self._menu = tk.Menu(root, tearoff=0)

        root.title("LED Strip")
        root.configure(bg=BG)
        root.minsize(940, 700)
        root.geometry("1040x800")
        self._set_icon()
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.update_idletasks()
        self._platform_tweaks()
        self._refresh(force=True)
        root.after(66, self._tick)

    # ------------------------------------------------------------------ окно

    def _set_icon(self) -> None:
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            if sys.platform == "win32":
                self.root.iconbitmap(os.path.join(base, "assets", "icon.ico"))
            else:
                self._icon = tk.PhotoImage(file=os.path.join(base, "assets", "icon.png"))
                self.root.iconphoto(True, self._icon)
        except Exception:
            pass

    def _platform_tweaks(self) -> None:
        if sys.platform != "win32":
            return
        import ctypes
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            # Тёмная заголовочная панель (Windows 10 20H1+/11).
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
            # Окно не попадает в захват экрана, иначе его подсветка создавала бы обратную связь.
            capture.exclude_from_capture(hwnd)
        except Exception:
            pass
        self.ambient.add_own_pid(os.getpid())

    def close(self) -> None:
        try:
            self.ambient.stop()
            self.strips.shutdown()
            self.settings.save()
        finally:
            self.root.destroy()

    # ------------------------------------------------------------------ построение

    def _build(self) -> None:
        self.outer = tk.Frame(self.root, bg=BG)
        self.outer.pack(fill="both", expand=True, padx=16, pady=16)
        self._build_sidebar()
        self.main = ScrollFrame(self.outer, BG, max_width=880)
        self.main.pack(side="left", fill="both", expand=True, padx=(16, 0))
        col = self.main.inner
        self._build_hero(col)
        self._build_sync(col)
        self._build_color(col)
        self._build_effects(col)

    def _card(self, parent, title: str, icon: str) -> Card:
        c = Card(parent, title, icon)
        c.pack(fill="x", pady=(0, 16))
        self._cards.append(c)
        return c

    # --- боковая панель
    def _build_sidebar(self) -> None:
        side = tk.Frame(self.outer, bg=CARD, width=300, highlightthickness=1, highlightbackground=CARD2)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.sidebar = side
        self._cards.append(side)

        head = tk.Frame(side, bg=CARD)
        head.pack(fill="x", padx=16, pady=(16, 8))
        titles = tk.Frame(head, bg=CARD)
        titles.pack(side="left")
        tk.Label(titles, text="Ленты", bg=CARD, fg=TEXT, font=font(14, True)).pack(anchor="w")
        self.count_label = tk.Label(titles, text="", bg=CARD, fg=MUTED, font=font(9))
        self.count_label.pack(anchor="w")
        self.scan_btn = tk.Label(head, text="⟳", bg=CARD2, fg=TEXT, font=font(13), width=3, cursor="hand2")
        self.scan_btn.pack(side="right")
        self.scan_btn.bind("<Button-1>", lambda e: self.strips.stop_scan() if self.strips.scanning else self.strips.start_scan())

        foot = tk.Frame(side, bg=CARD)
        foot.pack(side="bottom", fill="x", padx=16, pady=(8, 14))
        self.show_all = tk.BooleanVar(value=False)
        tk.Checkbutton(foot, text="Все BLE-устройства", variable=self.show_all, command=self._toggle_show_all,
                       bg=CARD, fg=MUTED, selectcolor=CARD2, activebackground=CARD, activeforeground=TEXT,
                       font=font(9), bd=0, highlightthickness=0).pack(anchor="w")
        self.bt_label = tk.Label(foot, text="", bg=CARD, fg=MUTED, font=font(8), anchor="w", justify="left", wraplength=260)
        self.bt_label.pack(anchor="w", pady=(6, 0), fill="x")
        self.status_label = tk.Label(foot, text="", bg=CARD, fg=MUTED, font=font(8), anchor="w", justify="left", wraplength=260)
        self.status_label.pack(anchor="w", fill="x")
        tk.Label(foot, text="Клик — подключить/отключить · правый клик — меню", bg=CARD, fg=DIM, font=font(8),
                 anchor="w", justify="left", wraplength=260).pack(anchor="w", fill="x")

        self.list_scroll = ScrollFrame(side, CARD)
        self.list_scroll.pack(fill="both", expand=True, padx=12)
        self.list = self.list_scroll.inner

    def _toggle_show_all(self) -> None:
        self.strips.show_all = self.show_all.get()
        self.strips._bump()

    # --- шапка
    def _build_hero(self, parent) -> None:
        card = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=CARD2)
        card.pack(fill="x", pady=(0, 16))
        self._cards.append(card)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=24, pady=22)
        left = tk.Frame(inner, bg=CARD)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text="LED Strip", bg=CARD, fg=TEXT, font=font(26, True)).pack(anchor="w")
        self.hero_sub = tk.Label(left, text="", bg=CARD, fg=MUTED, font=font(10))
        self.hero_sub.pack(anchor="w", pady=(2, 0))
        self.bars_frame = tk.Frame(left, bg=CARD)
        self.bars_frame.pack(anchor="w", fill="x", pady=(14, 0))
        self.power = PowerButton(inner, self._toggle_power)
        self.power.pack(side="right")

    def _toggle_power(self) -> None:
        if self.strips.ready_count:
            self.strips.set_power(not self.strips.powered)

    # --- синхронизация
    def _build_sync(self, parent) -> None:
        self.sync_card = card = self._card(parent, "Синхронизация света", "▣")
        self.sync_switch = Switch(card.accessory, self.ambient.running, lambda v: self.ambient.toggle())
        self.sync_switch.pack()
        body = card.body
        self.source_label = tk.Label(body, text="", bg=CARD, fg=MUTED, font=font(9), anchor="w")
        self.source_label.pack(fill="x")

        _, _, c = make_row(body, "Режим")
        self.mode_seg = Segmented(c, [(m, MODE_LABELS[m]) for m in MODES], self.ambient.mode, self._set_mode)
        self.mode_seg.pack(anchor="w")
        _, _, c = make_row(body, "Интенсивность")
        Segmented(c, [(k, LEVEL_LABELS[k]) for k in LEVELS], self.ambient.level,
                  lambda k: self.ambient.set("level", k)).pack(anchor="w")

        self.dyn = tk.Frame(body, bg=CARD)
        self.dyn.pack(fill="x")
        self.screen_rows = tk.Frame(self.dyn, bg=CARD)
        _, _, c = make_row(self.screen_rows, "Профиль")
        Segmented(c, [(k, PROFILE_LABELS[k]) for k in PROFILES], self.ambient.profile,
                  lambda k: self.ambient.set("profile", k)).pack(anchor="w")
        _, _, c = make_row(self.screen_rows, "Источник")
        Segmented(c, [(k, SOURCE_LABELS[k]) for k in SOURCES], self.ambient.source,
                  lambda k: self.ambient.set("source", k)).pack(anchor="w")

        self.music_rows = tk.Frame(self.dyn, bg=CARD)
        _, _, c = make_row(self.music_rows, "Палитра")
        Segmented(c, [(k, Palette.LABELS[k]) for k in Palette.ALL], self.ambient.palette,
                  lambda k: self.ambient.set("palette", k)).pack(anchor="w")
        _, _, c = make_row(self.music_rows, "Чувствительность")
        self.sens_slider = Slider(c, 0.5, 2.0, self.ambient.sensitivity, on_change=lambda v: self.ambient.set("sensitivity", v))
        self.sens_slider.pack(fill="x")

        _, self.split_label, c = make_row(body, "Лево / право")
        self.split_switch = Switch(c, self.ambient.split, self._set_split)
        self.split_switch.pack(side="left")
        self.split_summary = tk.Label(c, text="", bg=CARD, fg=MUTED, font=font(9), anchor="w")
        self.split_summary.pack(side="left", padx=12)
        self.swap_btn = tk.Label(c, text="⇄ Поменять", bg=CARD2, fg=TEXT, font=font(9), padx=10, pady=3, cursor="hand2")
        self.swap_btn.bind("<Button-1>", lambda e: self.strips.swap_sides())

        _, _, c = make_row(body, "Яркость")
        self.intensity_slider = Slider(c, 0.1, 1.0, self.ambient.intensity,
                                       on_change=lambda v: self.ambient.set("intensity", v))
        self.intensity_slider.pack(fill="x")
        self.error_label = tk.Label(body, text="", bg=CARD, fg="#ff9f0a", font=font(9), anchor="w", justify="left", wraplength=720)
        self.error_label.pack(fill="x", pady=(6, 0))
        self._layout_sync()

    def _set_mode(self, key: str) -> None:
        self.ambient.set("mode", key)
        self._layout_sync()

    def _set_split(self, on: bool) -> None:
        self.ambient.set("split", on)
        if on:
            self.strips.assign_sides_if_needed()
        self._layout_sync()
        self.strips._bump()

    def _layout_sync(self) -> None:
        self.screen_rows.pack_forget()
        self.music_rows.pack_forget()
        (self.screen_rows if self.ambient.mode == "screen" else self.music_rows).pack(fill="x")
        self.split_label.configure(text="Лево / право" if self.ambient.mode == "screen" else "Стерео")
        if self.ambient.split:
            self.swap_btn.pack(side="right")
        else:
            self.swap_btn.pack_forget()

    # --- цвет
    def _build_color(self, parent) -> None:
        self.color_card = card = self._card(parent, "Цвет", "◉")
        pick = tk.Label(card.accessory, text="Свой цвет…", bg=CARD2, fg=TEXT, font=font(9), padx=12, pady=4, cursor="hand2")
        pick.pack()
        pick.bind("<Button-1>", lambda e: self._custom_color())
        self.color_note = tk.Label(card.body, text="Пока включена синхронизация, цвета задаёт она.", bg=CARD, fg=MUTED, font=font(9), anchor="w")
        self.swatches = Swatches(card.body, list(SWATCHES), self._pick_color)
        self.swatches.pack(anchor="w", pady=(0, 6))
        _, _, c = make_row(card.body, "Яркость")
        self.bright_slider = Slider(c, 0, 100, self.brightness, on_change=lambda v: self._live(
            "bri", Cmd.brightness(int(v))), on_done=lambda v: self.strips.send(Cmd.brightness(int(v))))
        self.bright_slider.pack(fill="x")
        self._free_widgets += [self.swatches, self.bright_slider]

    def _custom_color(self) -> None:
        if not self._is_free():
            return
        rgb, _hex = colorchooser.askcolor(color=rgb_to_hex(*self.color), parent=self.root, title="Цвет ленты")
        if rgb:
            self._pick_color(tuple(int(x) for x in rgb))

    def _pick_color(self, rgb: tuple) -> None:
        self.color = rgb
        self.effect = None
        self.strips.send(Cmd.color(*rgb))
        self._sync_selection()

    def _live(self, key: str, data: bytes) -> None:
        """Во время перетаскивания ползунка шлём не чаще ~8 раз в секунду."""
        now = time.monotonic()
        if now - self._last_live.get(key, 0) >= 0.12:
            self._last_live[key] = now
            self.strips.send(data)

    # --- эффекты
    def _build_effects(self, parent) -> None:
        self.fx_card = card = self._card(parent, "Эффекты", "✦")
        self.chips: dict = {}
        for kind in EFFECT_KINDS:
            tk.Label(card.body, text=kind.upper(), bg=CARD, fg=MUTED, font=font(8, True), anchor="w").pack(fill="x", pady=(6, 4))
            grid = tk.Frame(card.body, bg=CARD)
            grid.pack(fill="x")
            items = [e for e in EFFECTS if e.kind == kind]
            cols = 4
            for c in range(cols):
                grid.columnconfigure(c, weight=1, uniform=f"fx-{kind}")
            for i, e in enumerate(items):
                chip = Chip(grid, e.label, e.colors, lambda e=e: self._pick_effect(e))
                chip.grid(row=i // cols, column=i % cols, sticky="ew", padx=(0, 8), pady=(0, 8))
                self.chips[e.id] = chip
                self._free_widgets.append(chip)
        _, _, c = make_row(card.body, "Скорость")
        self.speed_slider = Slider(c, 0, 100, self.speed, on_change=lambda v: self._live("spd", Cmd.speed(int(v))),
                                   on_done=lambda v: self.strips.send(Cmd.speed(int(v))))
        self.speed_slider.pack(fill="x")
        self._free_widgets.append(self.speed_slider)

    def _pick_effect(self, e: Effect) -> None:
        self.effect = e
        self.strips.send(Cmd.effect(e.id))
        self._sync_selection()

    def _sync_selection(self) -> None:
        for eid, chip in self.chips.items():
            chip.set_selected(self.effect is not None and self.effect.id == eid)
        self.swatches.set_selected(self.color if self.effect is None else None)
        self._glow_sig = None

    # ------------------------------------------------------------------ состояние → вид

    def _is_free(self) -> bool:
        return not self.ambient.running and self.strips.ready_count > 0

    @property
    def lit(self) -> bool:
        return self.strips.powered and self.strips.ready_count > 0

    def glow(self, side: str) -> str:
        """Цвет, который сейчас показывает лента этой стороны (hex)."""
        if not self.lit:
            return OFF
        if self.ambient.running:
            p = self.ambient.preview
            c = p.get(side if self.ambient.split else "all") or p.get("all") or (0, 0, 0)
            return unit_to_hex(c)
        if self.effect is not None:
            return self.effect.colors[0]
        return rgb_to_hex(*self.color)

    def _tick(self) -> None:
        try:
            self._refresh()
        except Exception as e:  # noqa: BLE001 — интерфейс не должен падать из-за мелочи
            self._log(e)
        self.root.after(66, self._tick)

    @staticmethod
    def _log(e: Exception) -> None:
        try:
            import traceback
            from .settings import default_path
            p = default_path().with_name("error.log")
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "".join(traceback.format_exception(e)) + "\n")
        except Exception:
            pass

    def _refresh(self, force: bool = False) -> None:
        s, a = self.strips, self.ambient
        sig = (s.version, a.running, a.split, a.mode, s.powered, bool(a.error), a.source_name, s.scanning)
        if force or sig != self._sig:
            self._sig = sig
            self._rebuild()
        side_colors = (self.glow(SIDE_LEFT), self.glow(SIDE_RIGHT), self.glow(SIDE_ALL), self.lit)
        if force or side_colors != self._glow_sig:
            self._glow_sig = side_colors
            self._recolor()

    def _rebuild(self) -> None:
        s, a = self.strips, self.ambient
        n = s.ready_count
        self.count_label.configure(text="Нет подключённых лент" if n == 0 else f"Подключено: {n}")
        self.scan_btn.configure(text="…" if s.scanning else "⟳")
        self.bt_label.configure(text=f"Bluetooth: {s.bluetooth_state}")
        self.status_label.configure(text=s.status)
        self.sync_switch.set(a.running)
        self.split_switch.set(a.split)
        self.source_label.configure(text=a.source_name if (a.running and a.source_name) else "")
        self.error_label.configure(text=a.error)
        self._layout_sync()

        if n == 0:
            sub = "Выберите ленту слева"
        elif not s.powered:
            sub = f"{n} {plural(n, ('лента', 'ленты', 'лент'))} · выключено"
        elif a.running:
            sub = f"{n} {plural(n, ('лента', 'ленты', 'лент'))} · синхронизация ({MODE_LABELS[a.mode].lower()}) включена"
        else:
            sub = f"{n} {plural(n, ('лента', 'ленты', 'лент'))} · команды идут на все сразу"
        self.hero_sub.configure(text=sub)

        # Полоски лент в шапке.
        for w in self.bars_frame.winfo_children():
            w.destroy()
        self._bars = []
        ids = s.ready_ids
        if not ids:
            self._add_bar(None, "Нет подключённых лент")
        for addr in ids:
            f = s.found.get(addr)
            label = s.display_name(f) if f else "Лента"
            side = s.side(addr)
            if a.split and side != SIDE_ALL:
                label += f" · {SIDE_LABELS[side]}"
            self._add_bar(addr, label)

        # Сторона всегда видна в строках списка.
        self._build_list()
        self.split_summary.configure(text=self._side_summary() if a.split else "")

        free = self._is_free()
        for w in self._free_widgets:
            w.set_enabled(free)
        if a.running:
            self.color_note.pack(fill="x", pady=(0, 6), before=self.swatches)
        else:
            self.color_note.pack_forget()
        self._sync_selection()
        self._glow_sig = None

    def _add_bar(self, addr, label: str) -> None:
        box = tk.Frame(self.bars_frame, bg=CARD)
        box.pack(side="left", padx=(0, 18))
        bar = GlowBar(box)
        bar.pack()
        tk.Label(box, text=label, bg=CARD, fg=MUTED, font=font(9), anchor="w").pack(anchor="w", padx=8)
        self._bars.append((addr, bar))

    def _side_summary(self) -> str:
        def names(side: str) -> str:
            n = [self.strips.display_name(self.strips.found[i]) for i in self.strips.ready_ids
                 if self.strips.side(i) == side and i in self.strips.found]
            return ", ".join(n) if n else "—"
        return f"Лево: {names(SIDE_LEFT)} · Право: {names(SIDE_RIGHT)}"

    def _build_list(self) -> None:
        s = self.strips
        for w in self.list.winfo_children():
            w.destroy()
        self._rows = {}
        items = s.visible()
        for f in items:
            self._add_row(f)
        if not items:
            msg = "Поиск…" if s.scanning else "Лента не найдена. Закройте приложение на телефоне и нажмите ⟳."
            tk.Label(self.list, text=msg, bg=CARD, fg=MUTED, font=font(10), justify="left", wraplength=240,
                     anchor="w").pack(fill="x", pady=8, padx=4)

    def _add_row(self, f) -> None:
        s = self.strips
        state = s.links.get(f.addr)
        ready = state == READY
        side = s.side(f.addr)
        row = tk.Frame(self.list, bg=CARD2, cursor="hand2")
        row.pack(fill="x", pady=4)
        dot = tk.Canvas(row, width=36, height=36, bg=CARD2, highlightthickness=0, bd=0)
        dot.pack(side="left", padx=(10, 10), pady=10)
        mid = tk.Frame(row, bg=CARD2)
        mid.pack(side="left", fill="x", expand=True)
        name = tk.Label(mid, text=s.display_name(f), bg=CARD2, fg=TEXT, font=font(10, True), anchor="w")
        name.pack(fill="x")
        tag = f.addr[-5:].replace(":", "")
        if ready:
            sub = f"Подключена · {tag}"
        elif state == CONNECTING:
            sub = "Подключение…"
        else:
            sub = f"{f.rssi} дБм · {tag}"
        subl = tk.Label(mid, text=sub, bg=CARD2, fg=MUTED, font=font(8), anchor="w")
        subl.pack(fill="x")
        parts = [row, dot, mid, name, subl]
        if ready and side != SIDE_ALL:
            t = tk.Label(row, text=SIDE_LABELS[side], bg=CARD3, fg=TEXT, font=font(8, True), padx=8, pady=2)
            t.pack(side="right", padx=10)
            parts.append(t)
        for w in parts:
            w.bind("<Button-1>", lambda e, a=f.addr: self.strips.toggle(a))
            w.bind("<Button-3>", lambda e, a=f.addr: self._context(e, a))
        self._rows[f.addr] = (dot, ready, row)
        self._paint_dot(f.addr)

    def _paint_dot(self, addr: str) -> None:
        item = self._rows.get(addr)
        if not item:
            return
        dot, ready, row = item
        dot.delete("all")
        if ready:
            c = self.glow(self.strips.side(addr))
            if self.lit:
                dot.create_oval(2, 2, 34, 34, fill=blend(CARD2, c, 0.25), outline="")
                dot.create_oval(6, 6, 30, 30, fill=blend(CARD2, c, 0.5), outline="")
            dot.create_oval(11, 11, 25, 25, fill=c, outline="")
            row.configure(bg=blend(CARD2, c, 0.10) if self.lit else CARD2)
        else:
            dot.create_oval(11, 11, 25, 25, fill=blend(CARD2, "#808090", 0.5), outline="")
            row.configure(bg=CARD2)

    def _recolor(self) -> None:
        """Быстрое обновление цветов: полоски, точки, кнопка питания, подсветка фона окна."""
        left, right, mid, lit = self.glow(SIDE_LEFT), self.glow(SIDE_RIGHT), self.glow(SIDE_ALL), self.lit
        for addr, bar in self._bars:
            bar.set(self.glow(self.strips.side(addr)) if addr else OFF, lit and addr is not None)
        for addr in self._rows:
            self._paint_dot(addr)
        self.power.set(lit, mid, self.strips.ready_count > 0)
        # Фон окна светится цветами лент: слева и справа по-разному.
        amount = 0.22 if lit else 0.03
        bg_l, bg_r = blend(BG, left, amount), blend(BG, right, amount)
        self.root.configure(bg=bg_l)
        self.outer.configure(bg=blend(bg_l, bg_r, 0.5))
        self.main.set_bg(bg_r)
        edge = blend(CARD2, mid, 0.45) if lit else CARD2
        for c in self._cards:
            c.configure(highlightbackground=edge)
        for sl in (self.sens_slider, self.intensity_slider, self.bright_slider, self.speed_slider):
            sl.set_accent(mid if lit else ACCENT)

    # ------------------------------------------------------------------ контекстное меню ленты

    def _context(self, event, addr: str) -> None:
        s = self.strips
        ready = s.links.get(addr) == READY
        m = self._menu
        m.delete(0, "end")
        m.add_command(label="Переименовать…", command=lambda: self._rename(addr))
        m.add_command(label="Мигнуть (какая это?)", command=lambda: s.identify(addr), state="normal" if ready else "disabled")
        sub = tk.Menu(m, tearoff=0)
        current = s.side(addr)
        for key, label in SIDE_LABELS.items():
            sub.add_command(label=("✓ " if key == current else "    ") + label, command=lambda k=key: s.set_side(addr, k))
        m.add_cascade(label="Сторона экрана", menu=sub)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _rename(self, addr: str) -> None:
        f = self.strips.found.get(addr)
        current = self.strips.display_name(f) if f else ""
        name = simpledialog.askstring("Название ленты", "Как назвать ленту?", initialvalue=current, parent=self.root)
        if name is not None:
            self.strips.rename(addr, name)
