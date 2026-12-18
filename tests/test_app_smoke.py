import ast
import tokenize
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from kitt.app import KittApplication
from kitt.config import KittConfig, save_config
from kitt.core.events import KittState

_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        return _QAPP
    return app


def test_zero_comments_and_docstrings_across_source():
    files = list(Path("kitt").rglob("*.py")) + list(Path("tests").rglob("*.py"))
    assert len(files) >= 15
    for path in files:
        with path.open("r", encoding="utf-8") as fh:
            for tok in tokenize.generate_tokens(fh.readline):
                assert tok.type != tokenize.COMMENT, f"comment in {path}:{tok.start}"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                assert ast.get_docstring(node) is None, f"docstring in {path}"
    frag = Path("kitt/ui/orb.frag").read_text(encoding="utf-8")
    assert "//" not in frag and "/*" not in frag


def test_kitt_application_wires_and_shuts_down_cleanly(tmp_path):
    _ensure_qapp()
    cfg_path = tmp_path / "config.json"
    cfg = KittConfig(
        telegram_token="",
        allowed_user_id=0,
        openrgb_enabled=False,
        orb_visible=False,
        obsidian_vault_path=str(tmp_path),
        morning_brief_enabled=False,
    )
    save_config(cfg, cfg_path)
    app = KittApplication(config_path=cfg_path, register_hotkey=False)
    app.start_background()
    assert app.orchestrator is not None
    assert app.agents is not None
    assert app.telegram is not None
    assert app.rgb is not None
    app.shutdown()


def test_hotkey_wakes_orb_and_barges_in(tmp_path):
    _ensure_qapp()
    cfg_path = tmp_path / "config.json"
    save_config(KittConfig(openrgb_enabled=False, orb_visible=False, obsidian_vault_path=str(tmp_path)), cfg_path)
    app = KittApplication(config_path=cfg_path, register_hotkey=False)
    calls = []
    states = []
    app.bus.subscribe_state(lambda st, d: states.append(st))

    class FakeRecorder:
        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")
            return None

    app._recorder = FakeRecorder()
    app.bus.set_state(KittState.IDLE, "")
    app.tts._busy = 1
    gen = app.tts._cancel_gen
    app._on_hotkey_trigger()
    assert app.tts._cancel_gen == gen + 1
    assert states[-2:] == [KittState.BOOT, KittState.LISTENING]
    app._on_hotkey_trigger()
    assert calls == ["start", "stop"] and app._recording is False
    assert states[-1] == KittState.IDLE
    app.shutdown()


def test_focus_mode_holds_agent_notices_and_brief_runs_once_a_day(tmp_path):
    import asyncio

    _ensure_qapp()
    cfg_path = tmp_path / "config.json"
    save_config(KittConfig(openrgb_enabled=False, orb_visible=False, obsidian_vault_path=str(tmp_path)), cfg_path)
    app = KittApplication(config_path=cfg_path, register_hotkey=False)
    spoken = []
    app._schedule = lambda coro: (spoken.append(coro.cr_frame.f_locals.get("text")), coro.close())

    async def flow():
        ok, _ = await app._run_system_action("focus_start", "25")
        assert ok and app.focus.active and app._focus_timer is not None
        app._on_agent_notify("Görev a bitti: tamam", "desktop")
        app._on_agent_spoken("Deniz, Claude görevi bitti.")
        assert spoken == []
        ok, report = await app._run_system_action("focus_stop", "")
        assert ok and "1 bildirim" in report and not app.focus.active
        assert await app._run_system_action("focus_start", "yirmi") == (
            False,
            "Takip süresini anlayamadım, dakika olarak söyle.",
        )

    asyncio.run(flow())
    app._on_agent_spoken("Deniz, Claude görevi bitti.")
    assert spoken == ["Deniz, Claude görevi bitti."]
    assert app._claim_brief_today() is True
    assert app._claim_brief_today() is False
    app.shutdown()


def test_telegram_only_replies_to_telegram_origin(tmp_path):
    import time

    _ensure_qapp()
    cfg_path = tmp_path / "config.json"
    save_config(KittConfig(openrgb_enabled=False, orb_visible=False, obsidian_vault_path=str(tmp_path)), cfg_path)
    app = KittApplication(config_path=cfg_path, register_hotkey=False)
    scheduled = []
    app._schedule = lambda coro: (scheduled.append(coro.cr_code.co_name), coro.close())

    app._on_agent_notify("Masaüstü görevi bitti", "desktop")
    app._on_agent_notify("Henüz aktif değil", "telegram")
    assert scheduled == []

    now = time.monotonic()
    app.telegram.touch_activity(now)
    app._on_agent_notify("Telegram görevi bitti", "telegram")
    app._on_agent_spoken("Sessiz kalmalı", True, "telegram")
    assert scheduled == ["send_proactive"]

    scheduled.clear()
    app.telegram.touch_activity(now - 601.0)
    app._on_agent_notify("10 dk geçti", "telegram")
    app._on_agent_spoken("PC'de konuşmalı", True, "telegram")
    assert scheduled == ["speak_desktop"]
    app.shutdown()
