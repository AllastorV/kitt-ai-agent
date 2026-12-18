import array
import asyncio
import math
import random
from datetime import datetime

import pytest

from kitt.brain.providers import BrainDecision, DispatchSpec, build_brain_prompt, parse_brain_decision
from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.core.quips import Quips
from kitt.rgb.openrgb_client import OpenRgbController, scanner_frame
from kitt.voice.party import PartyAnalyzer
from kitt.voice.tts import KittTTS, turbo_whoosh
from tests.test_capabilities import _orch, _RecordingBrain


def test_role_boundary_applies_to_both_personas_and_karr_swaps_identity():
    kitt = build_brain_prompt("şunu yap", "", "", ["claude"])
    karr = build_brain_prompt("şunu yap", "", "", ["claude"], persona="karr")
    for prompt in (kitt, karr):
        assert "ROL SINIRI" in prompt and "tasks[].prompt" in prompt and "hiçbir rol yapmazsın" in prompt
        assert "Kalıcı dosya silmek" in prompt and prompt.endswith("şunu yap")
    assert "Knight Industries Three Thousand" in kitt and "K.A.R.R." not in kitt
    assert "K.A.R.R." in karr and "Knight Industries Three Thousand" not in karr


def test_parse_turbo_flag():
    d = parse_brain_decision('{"kind":"dispatch","spoken_reply":"Turbo.","turbo":true,"tasks":[]}')
    assert d.turbo is True
    assert parse_brain_decision('{"kind":"dispatch","spoken_reply":"x","turbo":"yes"}').turbo is False


@pytest.mark.asyncio
async def test_persona_switches_on_karr_and_back_on_kitt(tmp_path):
    brain = _RecordingBrain(BrainDecision(kind="direct_reply", spoken_reply="Hm."))
    bus, orch = _orch(tmp_path, brain)
    modes = []
    bus.subscribe_mode(lambda n, v: modes.append((n, v)))
    await orch.handle_input("KARR'a sor: bu plan nasıl?")
    assert orch.persona == "karr" and brain.persona == "karr"
    await orch.handle_input("devam et")
    assert orch.persona == "karr"
    await orch.handle_input("KITT'e dön")
    assert orch.persona == "kitt" and brain.persona == "kitt"
    assert modes == [("karr", 1.0), ("karr", 0.0)]


@pytest.mark.asyncio
async def test_turbo_dispatch_fires_effect_before_tasks(tmp_path):
    order = []

    async def run(action, arg):
        order.append(action)
        return True, ""

    brain = _RecordingBrain(
        BrainDecision(
            kind="dispatch",
            spoken_reply="Turbo boost.",
            turbo=True,
            tasks=[DispatchSpec(agent="antigravity", project_path="", prompt="testleri koş")],
        )
    )
    _, orch = _orch(tmp_path, brain, on_system_action=run)

    async def runner(prompt, cwd, sid, on_chunk):
        order.append("task")
        return "ok", "s"

    orch._agents.register_runner("antigravity", runner)
    await orch.handle_input("turbo boost testleri koş")
    for _ in range(50):
        if "task" in order:
            break
        await asyncio.sleep(0.01)
    assert order == ["turbo_boost", "task"]


def test_quips_rules_and_cooldown():
    now = [0.0]
    q = Quips(cooldown_s=100.0, clock=lambda: now[0], rng=random.Random(1))
    assert q.on_user_input(datetime(2026, 12, 17, 14, 0)) is None
    line = q.on_user_input(datetime(2026, 12, 18, 3, 12))
    assert line
    now[0] = 500.0
    assert q.on_user_input(datetime(2026, 12, 18, 3, 40)) is None
    assert q.on_agent_result(False) is None and q.on_agent_result(False) is None
    assert "3" in q.on_agent_result(False)
    assert q.on_agent_result(False) is None
    now[0] = 1000.0
    assert q.on_focus_stop(25, 20) is None
    assert q.on_focus_stop(25, 5, persona="karr")
    now[0] = 2000.0
    assert q.on_agent_result(True) is None


def test_scanner_frame_peaks_at_sweep_position():
    frame = scanner_frame(9, phase=math.pi)
    reds = [c[0] for c in frame]
    assert reds.index(max(reds)) == 8 and len(frame) == 9
    start = [c[0] for c in scanner_frame(9, phase=0.0)]
    assert start.index(max(start)) == 0
    going_right = [c[0] for c in scanner_frame(9, phase=math.pi / 2)]
    head = going_right.index(max(going_right))
    assert going_right[head - 1] > going_right[head + 1]


class _Dev:
    def __init__(self):
        self.leds = [0] * 6
        self.colors = []
        self.solid = []

    def set_color(self, color):
        self.solid.append((color.red, color.green, color.blue))

    def set_colors(self, cols, fast=False):
        self.colors.append(len(cols))


class _Client:
    def __init__(self):
        self.devices = [_Dev()]

    def disconnect(self):
        pass


def test_rgb_reacts_to_karr_party_and_scanner():
    import time

    bus = EventBus()
    rgb = OpenRgbController(KittConfig(openrgb_enabled=True), bus)
    rgb.attach_client(_Client())
    dev = rgb._client.devices[0]
    bus.set_mode("karr", 1.0)
    bus.set_state(KittState.IDLE)
    assert dev.solid[-1] == (235, 170, 0)
    bus.set_mode("karr", 0.0)
    bus.set_mode("party", 1.0)
    count = len(dev.solid)
    bus.emit_amplitude(0.9)
    assert len(dev.solid) == count + 1
    bus.set_mode("scan", 1.0)
    time.sleep(0.15)
    bus.set_mode("scan", 0.0)
    assert dev.colors and all(n == 6 for n in dev.colors)
    rgb.close()


def test_party_analyzer_feed_emits_and_pauses():
    amps, bands = [], []
    paused = [False]
    pa = PartyAnalyzer(amps.append, bands.append, is_paused=lambda: paused[0])
    tone = array.array("h", [int(12000 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(512)]).tobytes()
    pa.feed(tone)
    assert amps and 0 < amps[-1] <= 1.0 and len(bands[-1]) == 16
    paused[0] = True
    pa.feed(tone)
    assert len(amps) == 1


def test_turbo_whoosh_and_tts_persona_follow_mode():
    pcm = turbo_whoosh(rate=8000, seconds=0.5)
    assert len(pcm) == 8000
    bus = EventBus()
    tts = KittTTS(KittConfig(), bus)
    bus.set_mode("karr", 1.0)
    assert tts.persona == "karr"
    path_karr = tts._ack_path("Bakıyorum, Deniz.")
    bus.set_mode("karr", 0.0)
    assert tts.persona == "kitt" and tts._ack_path("Bakıyorum, Deniz.") != path_karr


def _fake_sprites(bad_row: bool = False) -> dict:
    from kitt.ui.pet import ANIMS

    frame = ["." * 64 for _ in range(24)]
    frame[23] = "a" * 64
    if bad_row:
        frame[0] = "." * 63
    car = {"palette": {"a": "#101010"}, "anims": {a: [frame] * 4 for a in ANIMS}}
    return {"frameW": 64, "frameH": 24, "fps": {a: 10 for a in ANIMS}, "cars": {"kitt": car, "karr": car}}


def test_load_sprites_validates_frame_size_and_palette(tmp_path) -> None:
    import json

    import pytest

    from kitt.ui.pet import load_sprites

    good = tmp_path / "ok.json"
    good.write_text(json.dumps(_fake_sprites()), encoding="utf-8")
    assert load_sprites(good)["frameW"] == 64
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(_fake_sprites(bad_row=True)), encoding="utf-8")
    with pytest.raises(ValueError):
        load_sprites(bad)
    data = _fake_sprites()
    data["cars"]["karr"] = {"palette": {"a": "#000000"}, "anims": {a: [["." * 63 + "z"] + ["." * 64] * 23] for a in data["cars"]["kitt"]["anims"]}}
    bad.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_sprites(bad)


def _brain():
    import random

    from kitt.ui.pet import ANIMS, PetBrain

    return PetBrain({a: 10 for a in ANIMS}, {a: 4 for a in ANIMS}, 1000.0, random.Random(3))


def test_pet_cars_wander_inside_screen() -> None:
    brain = _brain()
    for _ in range(3000):
        brain.fight_in = 999.0
        brain.step(0.033)
        for car in brain.cars.values():
            assert 0.0 <= car.x <= 1000.0 - 64.0
    assert any(c.anim in ("drive", "idle") for c in brain.cars.values())


def test_pet_fight_meets_trades_blows_and_ends() -> None:
    brain = _brain()
    brain.start_fight()
    seen = set()
    for _ in range(2000):
        brain.step(0.033)
        for car in brain.cars.values():
            seen.add(car.anim)
        if brain.fight is not None and brain.fight["phase"] == "exchange":
            kitt, karr = brain.cars["kitt"], brain.cars["karr"]
            assert abs(kitt.x - karr.x) <= brain.gap + brain.STANDOFF + 6.0
        if brain.fight is None and "win" in seen:
            break
    assert {"ram", "hit", "win"} <= seen
    assert brain.fight is None and brain.fight_in > 0


def test_pet_turbo_and_sleep_modes() -> None:
    brain = _brain()
    brain.turbo()
    assert all(c.anim == "turbo" for c in brain.cars.values())
    start = {n: c.x for n, c in brain.cars.items()}
    brain.step(0.1)
    assert any(abs(c.x - start[n]) > 10.0 for n, c in brain.cars.items())
    brain.set_sleeping(True)
    brain.start_fight()
    brain.step(0.1)
    assert brain.fight is None
    assert all(c.anim == "sleep" for c in brain.cars.values())


def test_hud_helpers_format_and_segments() -> None:
    from kitt.ui.hud import fmt_elapsed, lit_segments

    assert fmt_elapsed(75) == "01:15" and fmt_elapsed(3725) == "1:02:05" and fmt_elapsed(-4) == "00:00"
    assert lit_segments(None, 30) == 0 and lit_segments(0.5, 30) == 15 and lit_segments(1.7, 30) == 30


def test_system_sampler_reads_cpu_and_ram() -> None:
    from kitt.ui.hud import SystemSampler

    s = SystemSampler()
    s._smi = None
    s.sample()
    import time

    time.sleep(0.25)
    s.sample()
    cpu, _ = s.stats["CPU"]
    ram, text = s.stats["RAM"]
    assert cpu is not None and 0.0 <= cpu <= 1.0
    assert ram is not None and 0.0 < ram < 1.0 and "GB" in text


def test_panel_actions_route_to_hud() -> None:
    import asyncio

    from kitt.app import KittApplication

    calls = []

    class FakeHud:
        def show(self, kind, arg=""):
            calls.append(("show", kind, arg))

        def hide(self, kind=""):
            calls.append(("hide", kind))

    app = KittApplication.__new__(KittApplication)
    app._hud = FakeHud()

    async def go():
        ok, detail = await app._run_system_action("panel_show", "System")
        assert ok and detail.startswith("Sistem:")
        assert await app._run_system_action("panel_note", "3 dosya değişti") == (True, "")
        assert await app._run_system_action("panel_hide", "") == (True, "")
        ok, msg = await app._run_system_action("panel_show", "radar")
        assert not ok and "tanımıyorum" in msg

    asyncio.run(go())
    assert calls == [("show", "system", ""), ("show", "result", "3 dosya değişti"), ("hide", "")]


def test_panel_layout_parsing_and_geometry() -> None:
    import pytest
    from PyQt6.QtCore import QRect

    from kitt.ui.hud import GAP, MARGIN, POSITIONS, SIZES, corner_position, layout_positions, norm, parse_target

    assert norm("Sağ Üst") == "sag_ust"
    assert parse_target("sistem sol alt", POSITIONS) == ("system", "sol_alt")
    assert parse_target("Sonuç büyük", SIZES) == ("result", "buyuk")
    with pytest.raises(ValueError):
        parse_target("radar sol_alt", POSITIONS)
    area = QRect(0, 0, 1920, 1040)
    sizes = {"tasks": (440, 200), "system": (440, 230)}
    col = layout_positions("sag", sizes, area)
    assert col["tasks"].x() == 1919 - 440 - MARGIN and col["system"].y() == MARGIN + 200 + GAP
    row = layout_positions("ust", sizes, area)
    assert row["system"].x() - row["tasks"].x() == 440 + GAP and row["tasks"].y() == MARGIN
    assert corner_position("sol_alt", (440, 200), area).y() == 1039 - 200 - MARGIN


def test_panel_layout_actions_emit_requests() -> None:
    import asyncio

    from kitt.app import KittApplication

    sent = []

    class Sig:
        def emit(self, *a):
            sent.append(a)

    class FakeHud:
        request = Sig()

    app = KittApplication.__new__(KittApplication)
    app._hud = FakeHud()

    async def go():
        assert await app._run_system_action("panel_layout", "Sol") == (True, "")
        assert await app._run_system_action("panel_move", "görevler sağ üst") == (True, "")
        assert await app._run_system_action("panel_size", "sistem küçük") == (True, "")
        assert (await app._run_system_action("panel_layout", "çapraz"))[0] is False

    asyncio.run(go())
    assert sent == [("layout", "sol"), ("move", "tasks|sag_ust"), ("size", "system|kucuk")]


def test_map_projection_round_trip() -> None:
    from kitt.ui.hud_tools import lonlat_to_px, px_to_lonlat

    x, y = lonlat_to_px(28.9784, 41.0082, 12)
    lon, lat = px_to_lonlat(x, y, 12)
    assert abs(lon - 28.9784) < 1e-6 and abs(lat - 41.0082) < 1e-6
    assert lonlat_to_px(-180.0, 0.0, 0) == (0.0, 128.0)


def test_image_crop_and_adjust_helpers() -> None:
    import pytest
    from PyQt6.QtGui import QColor, QImage

    from kitt.ui.hud_tools import adjust_image, crop_rect

    assert crop_rect("sag_yari", 101, 50) == (50, 0, 51, 50)
    assert crop_rect("kare", 200, 100) == (50, 0, 100, 100)
    assert crop_rect("10 20 50 50", 200, 100) == (20, 20, 100, 50)
    with pytest.raises(ValueError):
        crop_rect("ucgen", 10, 10)
    img = QImage(4, 4, QImage.Format.Format_RGBA8888)
    img.fill(QColor(100, 100, 100))
    assert adjust_image(img, 20, 0).pixelColor(0, 0).red() == 151
    assert adjust_image(img, 0, 0) is img


def test_image_view_edits_and_saves_new_file(tmp_path) -> None:
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication, QWidget

    from kitt.ui.hud_tools import ImageView

    app = QApplication.instance() or QApplication([])
    src = tmp_path / "foto.png"
    img = QImage(80, 40, QImage.Format.Format_RGBA8888)
    img.fill(QColor(10, 200, 30))
    img.save(str(src))
    host = QWidget()
    view = ImageView(host)
    assert view.load(str(src))
    view.apply("crop", "sol_yari")
    view.apply("rotate", "90")
    out = view.apply("save")
    saved = QImage(out)
    assert (saved.width(), saved.height()) == (40, 40)
    assert QImage(str(src)).width() == 80 and out != str(src)
    assert app is not None


def test_diff_line_classes_and_git_diff(tmp_path) -> None:
    import subprocess

    from kitt.ui.hud_tools import classify_diff_line, read_git_diff

    assert [classify_diff_line(x) for x in ("+++ b/a", "@@ -1 +1 @@", "+x", "-y", " z")] == ["meta", "hunk", "add", "del", "ctx"]
    run = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], capture_output=True, check=True)
    run("init", "-q")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "ilk")
    (tmp_path / "a.txt").write_text("merhaba\n", encoding="utf-8")
    run("add", "a.txt")
    title, body = read_git_diff(str(tmp_path))
    assert "ÇALIŞMA KOPYASI" in title and "+merhaba" in body


def test_tool_actions_validate_before_emitting(tmp_path) -> None:
    import asyncio

    from kitt.app import KittApplication

    sent = []

    class Sig:
        def emit(self, *a):
            sent.append(a)

    class FakeHud:
        request = Sig()

        def show(self, kind, arg=""):
            sent.append(("show", kind, arg))

    pic = tmp_path / "p.png"
    pic.write_bytes(b"x")
    app = KittApplication.__new__(KittApplication)
    app._hud = FakeHud()

    async def go():
        assert await app._run_system_action("map_show", "Kadıköy -> Beşiktaş") == (True, "")
        assert (await app._run_system_action("image_open", str(tmp_path / "yok.png")))[0] is False
        assert await app._run_system_action("image_open", str(pic)) == (True, "")
        assert await app._run_system_action("image_edit", "crop Sağ Yarı") == (True, "")
        assert (await app._run_system_action("image_edit", "patlat 3"))[0] is False
        assert await app._run_system_action("diff_show", "") == (True, "")

    asyncio.run(go())
    assert sent == [
        ("show", "map", "Kadıköy -> Beşiktaş"),
        ("show", "image", str(pic)),
        ("image_op", "crop|sag_yari"),
        ("show", "diff", ""),
    ]


def test_pet_fight_finale_hops_winner_and_knocks_loser_back() -> None:
    brain = _brain()
    brain.start_fight()
    brain.fight["rounds"] = ["kitt"]
    brain.fight["winner"] = "kitt"
    peak, gap_at_finale, hold = 0.0, None, 0.0
    for _ in range(3000):
        brain.step(0.033)
        if brain.fight is None:
            break
        if brain.fight["phase"] == "finale":
            kitt, karr = brain.cars["kitt"], brain.cars["karr"]
            if gap_at_finale is None:
                gap_at_finale = abs(kitt.x - karr.x)
            peak = max(peak, brain.lift(kitt))
            if karr.anim == "hit":
                hold += 0.033
    assert brain.fight is None
    assert peak >= 6.0 and hold >= 1.4
    assert abs(brain.cars["kitt"].x - brain.cars["karr"].x) >= gap_at_finale + 15.0


def test_pet_single_mode_never_fights_and_hides_other_car() -> None:
    brain = _brain()
    brain.configure({"karr"}, speed=1.5, fight_rate=1.0)
    assert [c.name for c in brain.visible()] == ["karr"]
    brain.start_fight()
    assert brain.fight is None
    brain.fight_in = 0.0
    for _ in range(300):
        brain.step(0.033)
    assert brain.fight is None
    assert brain.drive_speed == brain.base_speed * 1.5


def test_pet_fights_off_cancels_running_fight() -> None:
    brain = _brain()
    brain.start_fight()
    assert brain.fight is not None
    brain.configure({"kitt", "karr"}, fight_rate=0.0)
    assert brain.fight is None
    brain.fight_in = 0.0
    brain.step(0.033)
    assert brain.fight is None


def test_pet_voice_commands_update_config() -> None:
    import asyncio

    from kitt.app import KittApplication, norm_pet_mode
    from kitt.config import KittConfig

    assert norm_pet_mode("Kişiliğe göre") == "persona"
    assert norm_pet_mode("ikisi de") == "ikisi"
    assert norm_pet_mode("sadece KARR") == "karr"
    assert norm_pet_mode("uçak") is None
    app = KittApplication.__new__(KittApplication)
    app.cfg = KittConfig()
    app._gui = None
    saved = []
    import kitt.app as mod

    orig = mod.save_config
    mod.save_config = lambda cfg, path: saved.append((cfg.pet_enabled, cfg.pet_mode))
    app._config_path = None
    try:
        async def go():
            assert await app._run_system_action("pet_mode", "kişiliğe göre") == (True, "")
            assert await app._run_system_action("pet_off", "") == (True, "")
            assert (await app._run_system_action("pet_mode", "uçak"))[0] is False

        asyncio.run(go())
    finally:
        mod.save_config = orig
    assert saved == [(True, "persona"), (False, "persona")]


def test_pet_mouse_grab_drag_release_poke_and_boost() -> None:
    brain = _brain()
    brain.start_fight()
    brain.grab("kitt")
    kitt = brain.cars["kitt"]
    assert brain.fight is None and kitt.held and brain.lift(kitt) == 40.0
    brain.drag("kitt", 500.0)
    brain.step(0.033)
    assert abs(kitt.x - 500.0) < 1e-6 and kitt.dir == 1
    brain.drag("kitt", 5000.0)
    assert kitt.x == 1000.0 - 64.0
    brain.release("kitt")
    assert not kitt.held and brain.lift(kitt) == 0.0
    karr = brain.cars["karr"]
    karr.play("idle")
    brain.poke("karr", toward=0.0)
    assert karr.dir == -1 and karr.wait == 2.0
    brain.boost("karr")
    assert karr.anim == "turbo"


def test_pet_window_hit_test_uses_pixels() -> None:
    import random

    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QApplication

    from kitt.core.events import EventBus
    from kitt.ui.pet import PetWindow

    app = QApplication.instance() or QApplication([])
    win = PetWindow(EventBus(), _fake_sprites(), random.Random(1))
    win.brain.set_width(1000.0)
    win.brain.configure({"kitt"})
    kitt = win.brain.cars["kitt"]
    kitt.x, kitt.dir = 100.0, 1
    kitt.play("idle")
    assert win.car_at(QPoint(110, 23)) == "kitt"
    assert win.car_at(QPoint(110, 5)) is None
    assert win.car_at(QPoint(400, 23)) is None
    win.close()
    assert app is not None


def test_user_name_fills_or_drops_address() -> None:
    from kitt.brain.providers import build_brain_prompt
    from kitt.core import naming
    from kitt.core.quips import Quips

    try:
        naming.set_user_name("")
        assert naming.fill("@ad, görev bitti.") == "Görev bitti."
        assert naming.fill("Plan kötü, @ad, ajanlar değil.") == "Plan kötü, ajanlar değil."
        assert naming.fill("Bakıyorum, @ad.") == "Bakıyorum."
        assert naming.speaker_label() == "Kullanıcı"
        assert "ad kullanmadan" in build_brain_prompt("x", "", "", [])
        naming.set_user_name("Deniz")
        assert naming.fill("@ad, görev bitti.") == "Deniz, görev bitti."
        assert naming.speaker_label() == "Deniz"
        prompt = build_brain_prompt("x", "", "", [])
        assert "Deniz diye hitap" in prompt and "@ad" not in prompt
        line = Quips(rng=random.Random(1), clock=lambda: 1e9).on_user_input(datetime(2026, 1, 1, 2, 0))
        assert line is not None and "@ad" not in line
    finally:
        naming.set_user_name("")


def test_karr_throw_lifts_flings_and_drops_kitt() -> None:
    from kitt.ui.pet import SPRITES_PATH, PetBrain, load_sprites

    data = load_sprites(SPRITES_PATH)
    counts = {n: {a: len(f) for a, f in data["cars"][n]["anims"].items()} for n in ("kitt", "karr")}
    brain = PetBrain(data["fps"], counts, 1600.0, random.Random(1), frame_w=128.0, body_w=100.0)
    kitt, karr = brain.cars["kitt"], brain.cars["karr"]
    kitt.x, karr.x = 900.0, 700.0
    brain.start_fight()
    assert brain.can_throw()
    brain.begin_throw()
    start = kitt.x
    peak, far, anims = 0.0, 0.0, set()
    for _ in range(int(9.0 / 0.033)):
        brain.step(0.033)
        if brain.fight is None:
            break
        peak = max(peak, brain.lift(kitt))
        far = max(far, kitt.x - karr.x)
        anims.add(karr.anim)
        anims.add(kitt.anim)
    assert peak > 60.0
    assert far > 300.0 and start > karr.x
    assert {"exosuit", "throw", "jump_land", "disabled"} <= anims
    assert brain.fight is None and kitt.y == 0.0 and kitt.rot == 0.0


def test_pet_dropped_on_the_other_starts_a_fight_and_menu_plays_any_animation() -> None:
    brain = _brain()
    kitt, karr = brain.cars["kitt"], brain.cars["karr"]
    brain.grab("kitt")
    brain.drag("kitt", 900.0)
    brain.release("kitt")
    assert brain.fight is None or abs(karr.x - kitt.x) < brain.gap * 0.8
    brain.fight = None
    brain.grab("kitt")
    brain.drag("kitt", karr.x + 5.0)
    brain.release("kitt")
    assert brain.fight is not None
    brain.fight = None
    anim = next(a for a in sorted(kitt.anims) if a != "idle")
    brain.perform("kitt", anim)
    assert kitt.anim == anim and kitt.wait > 0.0


def test_pet_window_follows_the_chosen_screen() -> None:
    import random

    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtWidgets import QApplication

    from kitt.core.events import EventBus
    from kitt.ui.pet import PetWindow

    app = QApplication.instance() or QApplication([])
    win = PetWindow(EventBus(), _fake_sprites(), random.Random(1))
    screen = QGuiApplication.screens()[-1]
    win.move_to_screen(screen.name())
    area = screen.availableGeometry()
    assert win.geometry().left() == area.left() and win.geometry().bottom() == area.bottom()
    win.move_to_screen("missing-screen")
    assert win.geometry().left() == QGuiApplication.primaryScreen().availableGeometry().left()


def test_karr_throw_teleports_kitt_into_the_grip_even_at_the_screen_edge() -> None:
    from kitt.ui.pet import SPRITES_PATH, THROW_LOAD, PetBrain, load_sprites

    data = load_sprites(SPRITES_PATH)
    counts = {n: {a: len(f) for a, f in data["cars"][n]["anims"].items()} for n in ("kitt", "karr")}
    brain = PetBrain(data["fps"], counts, 1600.0, random.Random(1), frame_w=128.0, body_w=100.0)
    kitt, karr = brain.cars["kitt"], brain.cars["karr"]
    kitt.x, karr.x = 200.0, 1600.0 - 128.0
    brain.perform("karr", "throw")
    assert brain.fight is not None and brain.fight["phase"] == "throw"
    grip = karr.x + 64.0 + brain.fight["d"] * THROW_LOAD - 64.0
    assert abs(kitt.x - grip) < 1e-6
    brain.step(0.033)
    assert abs(kitt.x - grip) < 1e-6
    lifted = 0.0
    for _ in range(int(9.0 / 0.033)):
        brain.step(0.033)
        if brain.fight is None:
            break
        lifted = max(lifted, brain.lift(kitt))
    assert lifted > 60.0
