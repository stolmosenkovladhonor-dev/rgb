import time

import pytest

from ledstrip.protocol import Cmd
from ledstrip.settings import Settings
from ledstrip.strips import CONNECTING, READY, StripManager
from fake_bleak import World, make_module


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def env(tmp_path):
    world = World()
    world.devices = {"AA:01": "ELK-BLEDOB", "AA:02": "MELK-OA10", "FF:99": "JBL Flip 5"}
    st = Settings(tmp_path / "s.json")
    mgr = StripManager(st, bleak_module=make_module(world))
    yield world, st, mgr
    mgr.shutdown()


def test_scan_filters_non_strips(env):
    world, st, mgr = env
    assert wait_for(lambda: len(mgr.found) == 3)
    assert {f.addr for f in mgr.visible()} == {"AA:01", "AA:02"}
    mgr.show_all = True
    assert len(mgr.visible()) == 3


def test_connect_send_and_order(env):
    world, st, mgr = env
    assert wait_for(lambda: "AA:01" in mgr.found)
    mgr.toggle("AA:01")
    assert wait_for(lambda: mgr.links.get("AA:01") == READY)
    assert "AA:01" in mgr.remembered
    mgr.send(Cmd.power(True))
    mgr.send(Cmd.brightness(80))
    mgr.send(Cmd.color(1, 2, 3))
    assert wait_for(lambda: len(world.writes.get("AA:01", [])) == 3)
    assert world.writes["AA:01"] == [Cmd.power(True), Cmd.brightness(80), Cmd.color(1, 2, 3)]


def test_stream_latest_wins_and_split(env):
    world, st, mgr = env
    assert wait_for(lambda: len(mgr.found) == 3)
    mgr.toggle("AA:01"); mgr.toggle("AA:02")
    assert wait_for(lambda: mgr.ready_count == 2)
    mgr.set_side("AA:01", "left"); mgr.set_side("AA:02", "right")
    for i in range(50):                                   # быстрый поток: лишнее будет схлопнуто
        mgr.stream(Cmd.color(i, 0, 0), "left", True)
    mgr.stream(Cmd.color(0, 0, 200), "right", True)
    assert wait_for(lambda: world.writes.get("AA:02") == [Cmd.color(0, 0, 200)])
    assert wait_for(lambda: world.writes["AA:01"][-1] == Cmd.color(49, 0, 0))
    assert len(world.writes["AA:01"]) < 50                # устаревшие кадры не копятся
    assert Cmd.color(0, 0, 200) not in world.writes["AA:01"]
    # не split: всем лентам одно и то же
    mgr.stream(Cmd.color(9, 9, 9), "all", False)
    assert wait_for(lambda: world.writes["AA:01"][-1] == Cmd.color(9, 9, 9) and world.writes["AA:02"][-1] == Cmd.color(9, 9, 9))


def test_auto_reconnect_after_drop(env):
    world, st, mgr = env
    assert wait_for(lambda: "AA:01" in mgr.found)
    mgr.toggle("AA:01")
    assert wait_for(lambda: mgr.links.get("AA:01") == READY)
    world.clients["AA:01"].drop()
    assert wait_for(lambda: mgr.links.get("AA:01") != READY, 2)
    assert wait_for(lambda: mgr.links.get("AA:01") == READY, 6)
    mgr.send(Cmd.power(False))
    assert wait_for(lambda: (world.writes.get("AA:01") or [b""])[-1] == Cmd.power(False))


def test_toggle_again_disconnects_and_forgets(env):
    world, st, mgr = env
    assert wait_for(lambda: "AA:01" in mgr.found)
    mgr.toggle("AA:01")
    assert wait_for(lambda: mgr.links.get("AA:01") == READY)
    mgr.toggle("AA:01")
    assert wait_for(lambda: "AA:01" not in mgr.links)
    assert "AA:01" not in mgr.remembered
    assert not world.clients["AA:01"].connected


def test_manual_connect_failure_gives_up(env):
    world, st, mgr = env
    world.refuse.add("AA:02")
    assert wait_for(lambda: "AA:02" in mgr.found)
    mgr.toggle("AA:02")
    assert wait_for(lambda: "Не удалось" in mgr.status)
    assert "AA:02" not in mgr.links and "AA:02" not in mgr.remembered


def test_remembered_strip_autoconnects_on_scan(tmp_path):
    world = World(); world.devices = {"AA:01": "ELK-BLEDOB"}
    st = Settings(tmp_path / "s.json"); st.set("strips", ["AA:01"])
    mgr = StripManager(st, bleak_module=make_module(world))
    try:
        assert wait_for(lambda: mgr.links.get("AA:01") == READY)
    finally:
        mgr.shutdown()


def test_sides_names_and_swap(env):
    world, st, mgr = env
    assert wait_for(lambda: len(mgr.found) == 3)
    mgr.toggle("AA:01"); mgr.toggle("AA:02")
    assert wait_for(lambda: mgr.ready_count == 2)
    mgr.assign_sides_if_needed()
    assert {mgr.side("AA:01"), mgr.side("AA:02")} == {"left", "right"}
    a, b = mgr.side("AA:01"), mgr.side("AA:02")
    mgr.swap_sides()
    assert (mgr.side("AA:01"), mgr.side("AA:02")) == (b, a)
    mgr.rename("AA:01", "  Стол ")
    assert mgr.display_name(mgr.found["AA:01"]) == "Стол"
    mgr.rename("AA:01", "")
    assert mgr.display_name(mgr.found["AA:01"]) == "ELK-BLEDOB"


def test_identify_blinks(env):
    world, st, mgr = env
    assert wait_for(lambda: "AA:01" in mgr.found)
    mgr.toggle("AA:01")
    assert wait_for(lambda: mgr.links.get("AA:01") == READY)
    mgr.identify("AA:01")
    assert wait_for(lambda: len(world.writes.get("AA:01", [])) == 4, 3)
    assert world.writes["AA:01"] == [Cmd.power(x) for x in (False, True, False, True)]


def test_rescan_picks_up_remembered_strip_that_appears_later(tmp_path, monkeypatch):
    """Лента была выключена при старте, потом включилась: тихий пересканер должен её подключить."""
    import ledstrip.strips as S
    world = World()                       # в эфире пусто
    st = Settings(tmp_path / "s.json"); st.set("strips", ["AA:01"])
    real_sleep = S.asyncio.sleep

    async def fast_sleep(d, *a, **k):     # ускоряем паузу автоповтора, а не сканирование
        return await real_sleep(min(d, 0.05) if d >= 8 else d, *a, **k)
    monkeypatch.setattr(S.asyncio, "sleep", fast_sleep)
    mgr = StripManager(st, bleak_module=make_module(world))
    try:
        assert wait_for(lambda: not mgr.scanning, 3)
        world.devices["AA:01"] = "ELK-BLEDOB"       # лента включилась
        assert wait_for(lambda: mgr.links.get("AA:01") == READY, 6)
    finally:
        mgr.shutdown()
