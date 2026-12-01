"""Протокол ELK-BLEDOM (его использует приложение duoCo Strip).

Каждая команда — кадр из 9 байт: 7E 00 <команда> <аргументы...> EF.
Пишется в характеристику FFF3 сервиса FFF0.
"""
from __future__ import annotations

from dataclasses import dataclass

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"

# Имена, по которым в списке Bluetooth-устройств узнаём ленту.
NAME_HINTS = ("ELK", "MELK", "BLEDOM", "DUOCO", "LEDBLE", "TRIONES")


def looks_like_strip(name: str) -> bool:
    n = (name or "").upper()
    return any(h in n for h in NAME_HINTS)


def _b(x: float) -> int:
    return max(0, min(255, int(x)))


class Cmd:
    @staticmethod
    def power(on: bool) -> bytes:
        if on:
            return bytes([0x7E, 0x00, 0x04, 0xF0, 0x00, 0x01, 0xFF, 0x00, 0xEF])
        return bytes([0x7E, 0x00, 0x04, 0x00, 0x00, 0x00, 0xFF, 0x00, 0xEF])

    @staticmethod
    def color(r: float, g: float, b: float) -> bytes:
        return bytes([0x7E, 0x00, 0x05, 0x03, _b(r), _b(g), _b(b), 0x00, 0xEF])

    @staticmethod
    def brightness(v: float) -> bytes:
        return bytes([0x7E, 0x00, 0x01, min(_b(v), 100), 0x00, 0x00, 0x00, 0x00, 0xEF])

    @staticmethod
    def effect(mode: int) -> bytes:
        return bytes([0x7E, 0x00, 0x03, mode & 0xFF, 0x03, 0x00, 0x00, 0x00, 0xEF])

    @staticmethod
    def speed(v: float) -> bytes:
        return bytes([0x7E, 0x00, 0x02, min(_b(v), 100), 0x00, 0x00, 0x00, 0x00, 0xEF])


RED, GREEN, BLUE = "#ff3b30", "#30d158", "#3b82ff"
YELLOW, CYAN, PURPLE, WHITE = "#ffd60a", "#32e6e6", "#b455ff", "#ffffff"
SEVEN = [RED, YELLOW, GREEN, CYAN, BLUE, PURPLE, WHITE]


@dataclass(frozen=True)
class Effect:
    id: int
    kind: str
    label: str
    colors: tuple


KIND_JUMP, KIND_FADE, KIND_BLINK = "Прыжки", "Переходы", "Мигание"

_SINGLES = [("Красный", RED), ("Зелёный", GREEN), ("Синий", BLUE), ("Жёлтый", YELLOW),
            ("Голубой", CYAN), ("Фиолетовый", PURPLE), ("Белый", WHITE)]

EFFECTS: list[Effect] = [
    Effect(0x87, KIND_JUMP, "RGB", (RED, GREEN, BLUE)),
    Effect(0x88, KIND_JUMP, "7 цветов", tuple(SEVEN)),
    Effect(0x89, KIND_FADE, "RGB", (RED, GREEN, BLUE)),
    Effect(0x8A, KIND_FADE, "7 цветов", tuple(SEVEN)),
    *[Effect(0x8B + i, KIND_FADE, name, (c,)) for i, (name, c) in enumerate(_SINGLES)],
    Effect(0x92, KIND_FADE, "Красный-Зелёный", (RED, GREEN)),
    Effect(0x93, KIND_FADE, "Красный-Синий", (RED, BLUE)),
    Effect(0x94, KIND_FADE, "Зелёный-Синий", (GREEN, BLUE)),
    Effect(0x95, KIND_BLINK, "7 цветов", tuple(SEVEN)),
    *[Effect(0x96 + i, KIND_BLINK, name, (c,)) for i, (name, c) in enumerate(_SINGLES)],
]

EFFECT_KINDS = [KIND_JUMP, KIND_FADE, KIND_BLINK]

SWATCHES = [
    (255, 26, 26), (255, 115, 13), (255, 191, 26), (140, 255, 26), (26, 230, 89), (26, 217, 217),
    (38, 128, 255), (89, 64, 255), (179, 51, 255), (255, 51, 179), (255, 184, 115), (255, 255, 255),
]
