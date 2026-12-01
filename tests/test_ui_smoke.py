"""Прогон интерфейса на заглушке tkinter вместе с настоящими StripManager/Ambient (BLE подделан)."""
import time
from types import SimpleNamespace

import pytest

import fake_tk

tk = fake_tk.install()

from fake_bleak import World, make_module  # noqa: E402
from ledstrip.ambient import Ambient  # noqa: E402
from ledstrip.protocol import Cmd, EFFECTS  # noqa: E402
from ledstrip.settings import Settings  # noqa: E402
from ledstrip.strips import StripManager  # noqa: E402
from ledstrip.ui import App, plural  # noqa: E402


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def app(tmp_path):
    world = World()
    world.devices = {"AA:BB:CC:DD:01:15": "ELK-BLEDOB", "AA:BB:CC:DD:7A:4B": "ELK-BLEDOB"}
    st = Settings(tmp_path / "s.json")
    mgr = StripManager(st, bleak_module=make_module(world))
    amb = Ambient(st)
    amb.output = lambda side, split, data: mgr.stream(data, side, split)
    amb.on_start = lambda: (mgr.set_power(True), mgr.send(Cmd.brightness(100)))
    root = tk.Tk()
    a = App(root, mgr, amb, st)
    yield a, world, mgr, amb
    amb.stop()
    mgr.shutdown()


def test_plural():
    assert [plural(n, ("лента", "ленты", "лент")) for n in (1, 2, 5, 11, 21, 22, 25)] == \
        ["лента", "ленты", "лент", "лент", "лента", "ленты", "лент"]


def test_full_flow(app):
    a, world, mgr, amb = app
    assert wait_for(lambda: len(mgr.found) == 2)
    a._refresh()
    assert len(a._rows) == 2                               # обе ленты в списке
    for addr in list(mgr.found):
        mgr.toggle(addr)
    assert wait_for(lambda: mgr.ready_count == 2)
    a._refresh()
    assert len(a._bars) == 2 and a.lit

    # цвет, яркость, эффект, скорость
    a._pick_color((255, 0, 0))
    a._pick_effect(EFFECTS[3])
    a.bright_slider._drag(SimpleNamespace(x=200)); a.bright_slider._release(None)
    a.speed_slider._drag(SimpleNamespace(x=100)); a.speed_slider._release(None)
    a._custom_color()
    a._toggle_power()
    assert wait_for(lambda: len(world.writes) == 2 and all(Cmd.power(False) in v for v in world.writes.values()))
    first = world.writes[next(iter(world.writes))]
    assert Cmd.color(255, 0, 0) in first and Cmd.effect(EFFECTS[3].id) in first and Cmd.power(False) in first and Cmd.color(10, 200, 30) in first
    a._toggle_power()
    a._refresh()

    # сторона / стерео
    a._set_split(True)
    assert {mgr.side(x) for x in mgr.ready_ids} == {"left", "right"}
    a._refresh()
    assert "Лево:" in a.split_summary.opts["text"]

    # синхронизация: цвет приходит на ленты, интерфейс подхватывает превью
    a._set_mode("screen")
    amb.start()
    import numpy as np
    f = np.zeros((36, 64, 3), np.uint8); f[:] = (255, 0, 0); f[:, 32:] = (0, 0, 255)
    amb.screen_frame(f)
    for _ in range(60):
        amb.step()
    a._refresh()
    assert a.glow("left") != a.glow("right")
    assert not a._is_free()                                # цвета/эффекты недоступны во время синхронизации
    a._set_mode("music")
    a._refresh(force=True)
    amb.stop()
    a._refresh()
    assert a._is_free()

    # контекстное меню и переименование
    addr = mgr.ready_ids[0]
    a._context(SimpleNamespace(x_root=0, y_root=0), addr)
    a._rename(addr)
    a._refresh(force=True)
    assert "Новое имя" in [w.opts.get("text") for r in a.list.children for w in r.children[1].children]


def test_close_persists_and_destroys(app):
    a, *_ = app
    a.close()
