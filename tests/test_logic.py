import math
import time

import numpy as np
import pytest

from ledstrip import audio, capture
from ledstrip.ambient import Ambient, level_params, LEVELS
from ledstrip.color import dominant, hsv
from ledstrip.protocol import Cmd, EFFECTS, looks_like_strip


# ---------------------------------------------------------------- протокол
def test_frames_match_swift_original():
    assert Cmd.power(True).hex() == "7e000 4f00001ff00ef".replace(" ", "")
    assert Cmd.power(False).hex() == "7e00040000" "00ff00ef"
    assert Cmd.color(1, 2, 3).hex() == "7e00050301020300ef"
    assert Cmd.brightness(250)[3] == 100           # ограничено 100
    assert Cmd.speed(40)[3] == 40
    assert Cmd.effect(0x87).hex() == "7e00038703000000ef"
    assert Cmd.color(300, -5, 7.9)[4:7] == bytes([255, 0, 7])
    assert all(len(c) == 9 for c in (Cmd.power(True), Cmd.color(1, 2, 3), Cmd.brightness(1), Cmd.effect(1), Cmd.speed(1)))


def test_effects_table():
    ids = [e.id for e in EFFECTS]
    assert ids == list(range(0x87, 0x9D)) and len(ids) == 22


def test_strip_name_detection():
    assert looks_like_strip("ELK-BLEDOB") and looks_like_strip("MELK-OA10") and not looks_like_strip("JBL Flip")


# ---------------------------------------------------------------- цвет
def solid(rgb, w=64, h=36):
    f = np.zeros((h, w, 3), np.uint8)
    f[:] = rgb
    return f


def test_hsv_primaries():
    assert hsv(0, 1, 1) == (1, 0, 0)
    assert hsv(1 / 3, 1, 1) == pytest.approx((0, 1, 0))
    assert hsv(2 / 3, 1, 1) == pytest.approx((0, 0, 1))


def test_dominant_red_blue_green():
    for rgb, idx in (((255, 0, 0), 0), ((0, 255, 0), 1), ((0, 0, 255), 2)):
        c, lum = dominant(solid(rgb))
        assert c[idx] > 0.6 and sum(c) - c[idx] < 0.05, (rgb, c)


def test_dominant_split_columns():
    f = solid((255, 0, 0))
    f[:, 32:] = (0, 0, 255)
    l, _ = dominant(f, (0, 0.5))
    r, _ = dominant(f, (0.5, 1))
    assert l[0] > 0.6 and l[2] < 0.05 and r[2] > 0.6 and r[0] < 0.05


def test_dominant_grey_falls_back_to_warm_white_scaled_by_brightness():
    dark, _ = dominant(solid((30, 30, 30)))
    bright, _ = dominant(solid((200, 200, 200)))
    assert bright[0] > dark[0]
    assert bright[0] > bright[1] > bright[2]             # тёплый


def test_dominant_black_is_dim_not_crash():
    c, lum = dominant(solid((0, 0, 0)))
    assert lum == 0 and max(c) < 0.2


def test_dominant_prefers_vivid_over_big_grey_area():
    f = solid((120, 120, 120))
    f[:12, :20] = (255, 40, 0)
    c, _ = dominant(f)
    assert c[0] > c[1] > c[2] or c[0] > 0.5


# ---------------------------------------------------------------- звук
SR = 48000


def tone(freq, secs, amp=0.5):
    t = np.arange(int(SR * secs)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def feed_chunks(an, left, right, block=512):
    n = min(len(left), len(right))
    for i in range(0, n - block + 1, block):
        an.feed([left[i:i + block], right[i:i + block]], SR)


def test_bands_follow_their_own_frequency_ranges():
    # АРУ нормирует каждую полосу по собственному пику, поэтому проверяем динамику:
    # сначала громкие бас и верха, потом верха стихают в 10 раз — упасть должна только полоса верхов.
    an = audio.AudioAnalyzer()
    loud = tone(60, 1.0, 0.4) + tone(6000, 1.0, 0.4)
    feed_chunks(an, loud, loud)
    b = an.snapshot()[0]
    assert b.bass > 0.9 and b.treble > 0.9
    soft = tone(60, 0.3, 0.4) + tone(6000, 0.3, 0.04)
    feed_chunks(an, soft, soft)
    b = an.snapshot()[0]
    assert b.bass > 0.9 and b.treble < 0.2
    # и наоборот
    soft = tone(60, 0.3, 0.04) + tone(6000, 0.3, 0.4)
    feed_chunks(an, soft, soft)
    b = an.snapshot()[0]
    assert b.treble > 0.9 and b.bass < 0.2


def test_silence_gives_zero_and_stale_is_silence():
    an = audio.AudioAnalyzer()
    feed_chunks(an, np.zeros(SR // 4, np.float32), np.zeros(SR // 4, np.float32))
    b = an.snapshot()[0]
    assert b.level == 0 and not b.beat
    feed_chunks(an, tone(60, 0.3), tone(60, 0.3))
    assert an.snapshot()[0].bass > 0.5
    time.sleep(0.4)                                      # ничего не пришло → тишина
    assert an.snapshot()[0].bass == 0


def test_stereo_separation():
    an = audio.AudioAnalyzer()
    feed_chunks(an, tone(60, 0.5), np.zeros(SR // 2, np.float32))
    l, r = an.snapshot()
    assert l.bass > 0.8 and r.bass == 0 and r.level == 0


def kick_track(beats=8, bpm=120):
    """Бочка 60 Гц с коротким спадом + тихий фон; ждём, что почти каждый удар будет найден."""
    period = int(SR * 60 / bpm)
    out = np.zeros(period * beats, np.float32)
    t = np.arange(int(SR * 0.12)) / SR
    k = (0.8 * np.sin(2 * np.pi * 60 * t) * np.exp(-t / 0.05)).astype(np.float32)
    for i in range(beats):
        out[i * period:i * period + len(k)] += k
    return out


def test_beat_detection_on_kick_drum():
    an = audio.AudioAnalyzer()
    sig = kick_track()
    beats, block = 0, 512
    for i in range(0, len(sig) - block, block):
        an.feed([sig[i:i + block]] * 2, SR)
        s = an.snapshot()
        beats += int(s[0].beat)
    assert 5 <= beats <= 12, beats        # 8 ударов; допускаем разброс на разгон АРУ


def test_hihats_are_not_beats():
    an = audio.AudioAnalyzer()
    rng = np.random.default_rng(1)
    period = int(SR * 0.25)
    sig = np.zeros(period * 12, np.float32)
    for i in range(12):
        n = int(SR * 0.03)
        hp = rng.standard_normal(n).astype(np.float32)
        hp = hp - np.convolve(hp, np.ones(8) / 8, mode="same")   # грубый ВЧ
        sig[i * period:i * period + n] = 0.4 * hp * np.hanning(n).astype(np.float32)
    beats = 0
    for i in range(0, len(sig) - 512, 512):
        an.feed([sig[i:i + 512]] * 2, SR)
        beats += int(an.snapshot()[0].beat)
    assert beats == 0


def test_palettes_in_range():
    for p in audio.Palette.ALL:
        for t in np.linspace(0, 3, 50):
            assert 0 <= audio.Palette.hue(p, float(t)) <= 1
    for t in np.linspace(0, 1, 30):
        assert 0.95 - 1 <= audio.Palette.hue("warm", float(t)) + 0 <= 1


def test_music_light_values_and_split():
    ml = audio.MusicLight()
    p = level_params("moderate").music
    loud = audio.Bands(1, 0.5, 0.3, 1, True)
    quiet = audio.Bands()
    out = None
    for _ in range(30):
        out = ml.frame([loud, quiet], 1 / 30, True, audio.Palette.RAINBOW, p, 1.0)
    assert set(out) == {"all", "left", "right"}
    for c in out.values():
        assert all(0 <= x <= 1 for x in c)
    assert max(out["left"]) > max(out["right"])          # левый громче → левая лента ярче


def test_music_light_not_split_only_all():
    ml = audio.MusicLight()
    out = ml.frame([audio.Bands(), audio.Bands()], 1 / 30, False, "warm", level_params("high").music, 1.0)
    assert set(out) == {"all"}


# ---------------------------------------------------------------- ambient
class Sink:
    def __init__(self):
        self.items = []

    def __call__(self, side, split, data):
        self.items.append((side, split, bytes(data)))


def run_steps(a, n):
    for _ in range(n):
        a.step()


def last_rgb(sink, side="all"):
    for s, _, d in reversed(sink.items):
        if s == side:
            return tuple(d[4:7])
    return None


def test_screen_converges_to_colour_and_emits_valid_frames():
    a = Ambient()
    a.mode, a.level = "screen", "high"
    sink = Sink()
    a.output = sink
    a.screen_frame(solid((255, 0, 0)))
    run_steps(a, 120)
    r, g, b = last_rgb(sink)
    assert r > 180 and g < 10 and b < 10
    assert all(len(d) == 9 and d[0] == 0x7E and d[-1] == 0xEF and d[2] == 0x05 for _, _, d in sink.items)


def test_screen_stops_sending_when_stable():
    a = Ambient()
    sink = Sink()
    a.output = sink
    a.screen_frame(solid((0, 200, 255)))
    run_steps(a, 400)
    n = len(sink.items)
    run_steps(a, 100)
    assert len(sink.items) == n


def test_screen_split_sides():
    a = Ambient()
    a.split, a.level = True, "extreme"
    sink = Sink()
    a.output = sink
    f = solid((255, 0, 0))
    f[:, 32:] = (0, 0, 255)
    a.screen_frame(f)
    run_steps(a, 80)
    l, r = last_rgb(sink, "left"), last_rgb(sink, "right")
    assert l[0] > 150 and l[2] < 20 and r[2] > 150 and r[0] < 20
    assert all(split for _, split, _ in sink.items)


def test_intensity_scales_output():
    outs = []
    for k in (1.0, 0.5):
        a = Ambient()
        a.intensity, a.level = k, "extreme"
        s = Sink()
        a.output = s
        a.screen_frame(solid((255, 0, 0)))
        run_steps(a, 80)
        outs.append(last_rgb(s)[0])
    assert outs[1] == pytest.approx(outs[0] / 2, abs=4)


def test_video_cut_speeds_up_transition():
    def settle(cut):
        a = Ambient()
        a.level, a.profile = "subtle", "video"
        s = Sink()
        a.output = s
        a.screen_frame(solid((255, 0, 0)))
        run_steps(a, 300)
        a.screen_frame(solid((0, 0, 255)))
        if not cut:
            a._cut_pending = False
        run_steps(a, 8)
        return last_rgb(s)[2]
    assert settle(True) > settle(False)


def test_game_flash_on_brightness_jump():
    a = Ambient()
    a.profile, a.level = "game", "extreme"
    a._params = level_params("extreme")
    a.screen_frame(solid((60, 20, 0)))
    for _ in range(10):
        a.screen_frame(solid((60, 20, 0)))
    a.screen_frame(solid((255, 230, 120)))
    assert a._flash_pending > 0.3
    a.step()
    assert a._flash > 0.3


def test_music_mode_step_uses_analyzer():
    a = Ambient()
    a.mode, a.split = "music", False
    s = Sink()
    a.output = s
    sig = tone(60, 0.5)
    for i in range(0, len(sig) - 512, 512):
        a._analyzer.feed([sig[i:i + 512]] * 2, SR)
        a.step()
    assert s.items and max(last_rgb(s)) > 80


def test_set_persists_and_validates(tmp_path):
    from ledstrip.settings import Settings
    st = Settings(tmp_path / "s.json")
    a = Ambient(st)
    a.set("level", "extreme")
    a.set("split", True)
    st.save()
    b = Ambient(Settings(tmp_path / "s.json"))
    assert b.level == "extreme" and b.split is True
    st2 = Settings(tmp_path / "s.json")
    st2.set("mode", "garbage")
    assert Ambient(st2).mode == "screen"


def test_start_stop_with_threads_and_onstart(monkeypatch):
    """start() запускает потоки; подменяем захват, чтобы не зависеть от Windows."""
    a = Ambient()
    called = []
    a.on_start = lambda: called.append(1)
    a.mode = "screen"
    monkeypatch.setattr(a, "_screen_loop", lambda stop: stop.wait())
    a.start()
    assert a.running and called == [1]
    time.sleep(0.15)
    a.stop()
    assert not a.running


# ---------------------------------------------------------------- геометрия захвата
def test_monitor_pick_and_clip():
    R = capture.Rect
    mons = [R(0, 0, 1920, 1080), R(1920, 0, 3840, 1080)]
    assert capture.pick_monitor(mons, (2000, 500)) == mons[1]
    assert capture.pick_monitor(mons, None) == mons[0]
    assert capture.pick_monitor(mons, (-50, -50)) == mons[0]
    assert capture.clip_to(R(1800, 100, 2200, 400), mons[0]) == R(1800, 100, 1920, 400)
    assert capture.clip_to(R(3000, 0, 3100, 10), mons[0]) is None
