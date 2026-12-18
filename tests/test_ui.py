from pathlib import Path

from PyQt6.QtWidgets import QApplication

from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.ui.orb_window import STATE_TO_SHADER_ID, OrbWindow
from kitt.ui.settings_dialog import SettingsDialog


_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        return _QAPP
    return app


def test_orb_shader_has_uniforms_and_zero_comments():
    shader_path = Path("kitt/ui/orb.frag")
    assert shader_path.exists()
    text = shader_path.read_text(encoding="utf-8")
    for token in ("u_time", "u_amp", "u_state", "u_boot", "u_resolution"):
        assert token in text
    assert "//" not in text
    assert "/*" not in text


def test_orb_window_maps_states_and_updates_amplitude():
    _ensure_qapp()
    for state in KittState:
        assert state in STATE_TO_SHADER_ID
    bus = EventBus()
    win = OrbWindow(KittConfig(), bus, on_open_settings=lambda: None, on_quit=lambda: None)
    bus.set_state(KittState.SPEAKING, "tts")
    bus.emit_amplitude(0.85)
    assert win.target_state == KittState.SPEAKING
    assert win.target_amp == 0.85
    win.close()


def test_settings_dialog_roundtrip_updates_config():
    _ensure_qapp()
    saved = []
    cfg = KittConfig(
        manager_brain="antigravity",
        enabled_agents={"antigravity": True, "claude": True, "codex": False},
        idle_rgb_mode="restore",
    )
    dlg = SettingsDialog(cfg, on_saved=lambda updated: saved.append(updated))
    dlg._chk_codex.setChecked(True)
    dlg._cmb_brain.setCurrentText("claude")
    dlg._cmb_idle_rgb.setCurrentIndex(dlg._cmb_idle_rgb.findData("fixed"))
    dlg._rng_party.setValues(70, 25)
    dlg.apply_and_save()
    assert len(saved) == 1
    assert saved[0].enabled_agents["codex"] is True
    assert saved[0].manager_brain == "claude"
    assert saved[0].idle_rgb_mode == "fixed"
    assert saved[0].party_rgb_min_brightness == 25
    assert saved[0].party_rgb_max_brightness == 70
    assert saved[0].party_rgb_mode == cfg.party_rgb_mode
    dlg.close()


def test_settings_dialog_hides_options_until_enabled():
    _ensure_qapp()
    dlg = SettingsDialog(KittConfig(openrgb_enabled=False, pet_enabled=True), on_saved=lambda updated: None)
    dlg.show()
    assert dlg._rng_party.isHidden()
    dlg._chk_rgb.setChecked(True)
    assert not dlg._rng_party.isHidden()
    assert not dlg._cmb_pet_mode.isHidden()
    dlg._chk_pet.setChecked(False)
    assert dlg._cmb_pet_mode.isHidden()
    dlg.close()


def test_orb_drag_drop_attaches_files_to_conversation_context(tmp_path):
    import asyncio
    from PyQt6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PyQt6.QtGui import QDropEvent
    from kitt.agents.manager import AgentManager
    from kitt.brain.obsidian import ObsidianContextReader
    from kitt.brain.providers import BrainDecision, BrainProvider
    from kitt.core.orchestrator import KittOrchestrator
    from kitt.core.safety import ApprovalGate

    class CaptureBrain(BrainProvider):
        def __init__(self, cfg: KittConfig) -> None:
            super().__init__(cfg)
            self.seen_attachments: list[list[str]] = []

        async def decide(self, user_text, vault_context, active_tasks_summary, enabled_agents, history="", attachments=None):
            self.seen_attachments.append(list(attachments or []))
            return BrainDecision(kind="direct_reply", spoken_reply="İnceledim.")

    _ensure_qapp()
    sample = tmp_path / "rapor.txt"
    sample.write_text("kitt test", encoding="utf-8")

    cfg = KittConfig()
    bus = EventBus()
    brain = CaptureBrain(cfg)
    orch = KittOrchestrator(
        cfg=cfg,
        bus=bus,
        brain=brain,
        obsidian=ObsidianContextReader(str(tmp_path)),
        agents=AgentManager(cfg, bus, on_notify=lambda _m, _o: None),
        approval_gate=ApprovalGate(),
    )
    win = OrbWindow(
        cfg,
        bus,
        on_open_settings=lambda: None,
        on_quit=lambda: None,
        on_files_dropped=orch.attach_files,
        context_files_provider=orch.context_files,
        on_clear_context=orch.clear_context_files,
    )
    assert win.acceptDrops() is True

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(sample))])
    ev = QDropEvent(
        QPointF(50.0, 50.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.dropEvent(ev)
    assert str(sample.resolve()) in orch.context_files()

    asyncio.run(orch.handle_input("bu dosyada ne var?", origin="desktop"))
    assert brain.seen_attachments and str(sample.resolve()) in brain.seen_attachments[-1]

    orch.clear_context_files()
    assert orch.context_files() == []
    win.close()


def test_settings_dialog_saves_speed_options():
    _ensure_qapp()
    saved = []
    dlg = SettingsDialog(KittConfig(manager_brain="claude"), on_saved=lambda updated: saved.append(updated))
    dlg.show()
    assert not dlg._chk_persist.isHidden() and dlg._cmb_api_model.isHidden()
    dlg._cmb_brain.setCurrentText("anthropic")
    assert not dlg._cmb_api_model.isHidden() and dlg._chk_persist.isHidden()
    dlg._cmb_api_model.setCurrentIndex(dlg._cmb_api_model.findData("claude-haiku-5-5"))
    dlg._cmb_stt.setCurrentIndex(dlg._cmb_stt.findData("server"))
    dlg._spn_tts_keep.setValue(0)
    dlg._spn_hist.setValue(4)
    dlg._chk_silent.setChecked(True)
    dlg.apply_and_save()
    out = saved[0]
    assert (out.manager_brain, out.api_model, out.stt_engine) == ("anthropic", "claude-haiku-5-5", "server")
    assert out.tts_keep_loaded_minutes == 0.0 and out.brain_history_turns == 4 and out.silent_mode is True
    dlg.close()


def test_caption_never_grows_past_two_lines():
    from PyQt6.QtGui import QFont, QFontMetricsF
    from PyQt6.QtWidgets import QApplication

    from kitt.ui.caption import CaptionBar, tail_fit

    app = QApplication.instance() or QApplication([])
    bar = CaptionBar()
    bar.reply("Tüm sistemlerim normal çalışıyor, Alex. " * 12)
    _, lines = bar.text_box(1100)
    assert lines == 2
    fm = QFontMetricsF(QFont("Bahnschrift", 13))
    long = "kelime " * 200
    out = tail_fit(fm, long.strip(), 600.0)
    assert out.startswith("…") and out.endswith("kelime")
    from PyQt6.QtCore import QRectF, Qt

    rect = fm.boundingRect(QRectF(0, 0, 600, 1000), int(Qt.TextFlag.TextWordWrap), out)
    assert round(rect.height() / fm.lineSpacing()) <= 2
    assert tail_fit(fm, "kısa", 600.0) == "kısa"


def test_note_markdown_styles_headings_and_done_tasks():
    from PyQt6.QtGui import QColor, QTextDocument
    from PyQt6.QtWidgets import QApplication

    from kitt.ui.hud_more import style_markdown

    app = QApplication.instance() or QApplication([])
    doc = QTextDocument()
    doc.setMarkdown("# Başlık\n\n- [x] bitti\n- [ ] açık\n\n- 2026-12-18 13:24 · not\n")
    style_markdown(doc, QColor(255, 38, 38))
    head = doc.begin()
    assert head.charFormat().foreground().color() == QColor(255, 38, 38) or head.begin().fragment().charFormat().foreground().color() == QColor(255, 38, 38)
    done = head.next()
    assert done.begin().fragment().charFormat().fontStrikeOut()
    assert not done.next().begin().fragment().charFormat().fontStrikeOut()
