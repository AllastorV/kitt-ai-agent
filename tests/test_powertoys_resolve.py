import ctypes
import json
import sys
import uuid

import pytest

from kitt.config import KittConfig
from kitt.core.app_api import RESOLVE_ACTIONS, ResolveTool
from kitt.core.file_tools import FileTools
from kitt.core.jobs import JobBoard
from kitt.core.windows_tools import PowerToysLauncher, PowerToysRunTool


class FakeLauncher:
    def __init__(self, running=True, opens=True, close_after=None):
        self.is_running, self.opens, self.close_after = running, opens, close_after
        self.front = False
        self.shown = 0
        self.log = ""

    def running(self):
        return self.is_running

    def show(self):
        self.shown += 1
        self.front = self.opens

    def focused(self):
        return self.front

    def clear(self):
        self.log = ""

    def type_char(self, char):
        self.log += char
        if len(self.log) == self.close_after:
            self.front = False


def test_powertoys_run_types_the_query_without_submitting():
    launcher = FakeLauncher()
    tool = PowerToysRunTool(launcher)
    ok, msg = tool.run("powertoys_run", "  fatura\r\n2026\t ")
    assert ok and launcher.log == "fatura 2026" and "fatura 2026" in msg
    assert tool.run("powertoys_run", "rapor")[0]
    assert launcher.shown == 1 and launcher.log == "rapor"


def test_powertoys_run_never_types_outside_its_window():
    closed = FakeLauncher(running=False)
    assert not PowerToysRunTool(closed).run("powertoys_run", "x")[0]
    assert closed.shown == 0
    stuck = FakeLauncher(opens=False)
    assert not PowerToysRunTool(stuck, wait_s=0.05).run("powertoys_run", "x")[0]
    assert stuck.log == ""
    lost = FakeLauncher(close_after=3)
    assert not PowerToysRunTool(lost).run("powertoys_run", "abcdef")[0]
    assert lost.log == "abc"
    assert not PowerToysRunTool(FakeLauncher()).run("powertoys_run", " \n ")[0]


@pytest.mark.skipif(sys.platform != "win32", reason="windows")
def test_launcher_signals_the_named_event():
    name = f"Local\\kitt-test-{uuid.uuid4()}"
    launcher = PowerToysLauncher(event=name)
    assert not launcher.running() and not launcher.show()
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.CreateEventW(None, 0, 0, ctypes.c_wchar_p(name))
    try:
        assert launcher.running() and kernel32.WaitForSingleObject(handle, 0) != 0
        assert launcher.show() and kernel32.WaitForSingleObject(handle, 0) == 0
    finally:
        kernel32.CloseHandle(handle)


@pytest.mark.asyncio
async def test_services_can_turn_resolve_and_powertoys_off(tmp_path):
    from tests.test_pc_control import make_assistant

    launcher = FakeLauncher()
    connected = []
    assistant = make_assistant(tmp_path)[0]
    assistant.add_tool(PowerToysRunTool(launcher))
    assistant.add_tool(ResolveTool(FileTools(tmp_path), JobBoard(), connect=lambda: connected.append(1)))
    assistant._service_enabled = lambda sid: sid not in {"powertoys", "resolve"}
    ok, msg = await assistant.run("powertoys_run", "rapor")
    assert not ok and "PowerToys Run" in msg and launcher.shown == 0
    for action in RESOLVE_ACTIONS:
        ok, msg = await assistant.run(action, "x")
        assert not ok and "DaVinci Resolve" in msg
    assert connected == []


def test_app_toggles_and_lists_the_new_services(tmp_path):
    from kitt.app import KittApplication

    app = KittApplication.__new__(KittApplication)
    app.cfg = KittConfig()
    app._config_path = tmp_path / "config.json"
    app._hud = None
    app.powertoys = PowerToysRunTool(FakeLauncher())

    def card(sid):
        services = json.loads(app._integrations_payload())["services"]
        flat = services + [c for s in services for c in s.get("children", [])]
        return next(c for c in flat if c["id"] == sid)

    assert card("resolve")["enabled"] and card("powertoys")["active"]
    app._on_service_toggle("creative:*", False)
    app._on_service_toggle("powertoys", False)
    assert not card("resolve")["enabled"] and not card("powertoys")["enabled"]
    assert app.cfg.powertoys_enabled is False
    app._on_service_toggle("resolve", True)
    app._on_service_toggle("powertoys", True)
    assert card("resolve")["enabled"] and card("powertoys")["active"]


def test_settings_save_the_new_fields():
    from PyQt6.QtWidgets import QApplication

    from kitt.ui.settings_dialog import SettingsDialog

    app = QApplication.instance() or QApplication([])
    assert app is not None
    dlg = SettingsDialog(KittConfig(resolve_path="C:/R/Resolve.exe"), on_saved=lambda cfg: None)
    assert dlg._txt_resolve.text() == "C:/R/Resolve.exe" and dlg._chk_powertoys.isChecked()
    dlg._chk_powertoys.setChecked(False)
    out = dlg.apply_and_save()
    assert out.resolve_path == "C:/R/Resolve.exe" and out.powertoys_enabled is False


def test_open_group_shows_every_creative_tool_at_default_size():
    from PyQt6.QtWidgets import QApplication

    from kitt.app import CREATIVE_SERVICES
    from kitt.core.events import EventBus
    from kitt.ui.hud import HudManager, HudPanel

    app = QApplication.instance() or QApplication([])
    assert app is not None
    panel = HudPanel("integrations", HudManager(EventBus(), lambda: [], None))
    view = panel.tool
    children = [{"id": sid, "name": sid, "active": True} for sid in CREATIVE_SERVICES]
    services = [{"id": "creative", "name": "Creative", "active": True, "children": children}]
    view.load(json.dumps({"services": services + [{"name": f"S{i}", "active": True} for i in range(10)]}))
    view._expanded = "creative"
    panel.resize(1, 1)
    panel._tick()
    view.grab()
    shown = {payload[0] for _, kind, payload in view._hits if kind == "toggle"}
    assert set(CREATIVE_SERVICES) <= shown and "s9" in shown


@pytest.mark.skipif(sys.platform != "win32", reason="windows")
@pytest.mark.parametrize("title, expected", [("PowerToys.PowerLauncher", True), ("PowerToys Run", True), ("PowerToys Run - Notepad", False)])
def test_launcher_recognises_only_its_own_window(monkeypatch, title, expected):
    class Call:
        def __init__(self, run):
            self.run = run

        def __call__(self, *args):
            return self.run(*args)

    class User32:
        GetForegroundWindow = Call(lambda: 1)
        GetWindowTextW = Call(lambda hwnd, buf, size: setattr(buf, "value", title))

    launcher = PowerToysLauncher(keyboard=object())
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: User32)
    assert launcher.focused() is expected
