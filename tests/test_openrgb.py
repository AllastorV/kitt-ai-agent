import time

from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.rgb.openrgb_client import OpenRgbController, hex_to_rgb


class FakeColor:
    def __init__(self, r: int, g: int, b: int) -> None:
        self.red = r
        self.green = g
        self.blue = b

    def __eq__(self, other: object) -> bool:
        if isinstance(other, tuple):
            return (self.red, self.green, self.blue) == other
        return (self.red, self.green, self.blue) == (
            getattr(other, "red", -1),
            getattr(other, "green", -1),
            getattr(other, "blue", -1),
        )


class FakeDevice:
    def __init__(self, colors: list[tuple[int, int, int]], fail_on_set: bool = False) -> None:
        self.colors = [FakeColor(*c) for c in colors]
        self.fail_on_set = fail_on_set
        self.set_calls = 0

    def set_colors(self, new_colors) -> None:
        if self.fail_on_set:
            raise OSError("socket closed")
        self.set_calls += 1
        self.colors = [FakeColor(c.red, c.green, c.blue) for c in new_colors]

    def set_color(self, color) -> None:
        if self.fail_on_set:
            raise OSError("socket closed")
        self.set_calls += 1
        self.colors = [FakeColor(color.red, color.green, color.blue) for _ in self.colors]


class FakeClient:
    def __init__(self, devices: list[FakeDevice]) -> None:
        self.devices = devices
        self.disconnected = False

    def disconnect(self) -> None:
        self.disconnected = True


def test_openrgb_offline_noop():
    bus = EventBus()
    ctrl = OpenRgbController(KittConfig(openrgb_port=65530), bus)
    assert ctrl.connect() is False
    ctrl.on_state_changed(KittState.SPEAKING)
    ctrl.on_amplitude(0.9)
    ctrl.restore_baseline()
    ctrl.close()


def test_openrgb_baseline_capture_speaking_pulse_and_idle_restore():
    bus = EventBus()
    ctrl = OpenRgbController(KittConfig(idle_rgb_mode="restore"), bus)
    dev = FakeDevice([(12, 24, 36), (12, 24, 36), (12, 24, 36)])
    client = FakeClient([dev])
    ctrl.attach_client(client)

    ctrl.on_state_changed(KittState.SEARCHING)
    assert dev.colors[0].blue > dev.colors[0].red

    ctrl.on_state_changed(KittState.SPEAKING)
    ctrl._last_amp_push = 0.0
    ctrl.on_amplitude(0.85)
    assert dev.colors[0].red > 150
    calls_before = dev.set_calls
    ctrl.on_amplitude(0.9)
    assert dev.set_calls == calls_before

    ctrl.on_state_changed(KittState.IDLE)
    assert [(c.red, c.green, c.blue) for c in dev.colors] == [(12, 24, 36)] * 3

    ctrl.close()
    assert client.disconnected is True


def test_openrgb_fixed_idle_and_mid_speech_disconnect_survival():
    cfg = KittConfig(idle_rgb_mode="fixed", idle_rgb_hex="#6E1418")
    assert hex_to_rgb("#6E1418") == (110, 20, 24)
    ctrl = OpenRgbController(cfg, EventBus())
    dev = FakeDevice([(5, 5, 5)], fail_on_set=False)
    ctrl.attach_client(FakeClient([dev]))
    ctrl.on_state_changed(KittState.IDLE)
    assert (dev.colors[0].red, dev.colors[0].green, dev.colors[0].blue) == (110, 20, 24)

    dev.fail_on_set = True
    ctrl.on_state_changed(KittState.SPEAKING)
    ctrl._last_amp_push = time.monotonic() - 1.0
    ctrl.on_amplitude(0.8)
    assert ctrl.is_connected is False


def test_openrgb_mode_specific_restore_and_single_party_brightness_bounds():
    class ModeObj:
        def __init__(self, name: str, color_mode: int) -> None:
            self.name = name
            self.color_mode = color_mode

    class ModeSpecificRam(FakeDevice):
        def __init__(self) -> None:
            super().__init__([(20, 40, 60)] * 10)
            self.name = "HyperX Predator RGB"
            self.modes = [ModeObj("Direct", 1), ModeObj("Static", 2)]
            self.active_mode = 1

        def set_mode(self, name: str) -> None:
            self.active_mode = 1 if name == "Static" else 0

        def set_colors(self, colors) -> None:
            raise AssertionError("MODE_SPECIFIC cannot accept per-LED array")

    bus = EventBus()
    cfg = KittConfig(
        idle_rgb_mode="restore",
        party_rgb_mode="single",
        party_rgb_hex="#00FF00",
        party_rgb_min_brightness=20,
        party_rgb_max_brightness=80,
    )
    ctrl = OpenRgbController(cfg, bus)
    ram = ModeSpecificRam()
    ctrl.attach_client(FakeClient([ram]))

    ctrl.on_state_changed(KittState.IDLE)
    assert ctrl.is_connected is True
    assert (ram.colors[0].red, ram.colors[0].green, ram.colors[0].blue) == (20, 40, 60)

    bus.set_mode("party", 1.0)
    ctrl._last_amp_push = 0.0
    ctrl._last_ram_push = 0.0
    ctrl.on_amplitude(0.0)
    assert ram.colors[0].red == 0 and ram.colors[0].blue == 0
    assert 48 <= ram.colors[0].green <= 54

    ctrl._last_amp_push = 0.0
    ctrl._last_ram_push = 0.0
    ctrl.on_amplitude(1.0)
    assert ram.colors[0].red == 0 and ram.colors[0].blue == 0
    assert 200 <= ram.colors[0].green <= 206
