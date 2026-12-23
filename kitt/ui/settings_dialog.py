from __future__ import annotations

import json
import threading
from pathlib import Path

from dataclasses import replace
from typing import Callable

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from kitt.config import KittConfig
from kitt.core.dev_tools import GmailTool, SpotifyTool
from kitt.core.gcal import CalendarError, GoogleCalendar, default_client_path, import_client_secret
from kitt.core.i18n import LANGUAGES, t
from kitt.core.rules import default_rules, hard_rules, read_rules_text, save_rules_text
from kitt.ui.orb_dock import orb_percent
from kitt.ui.range_slider import RangeSlider

_HARDWARE_QSS = """
QDialog {
    background-color: #111317;
    color: #DCE1E8;
    font-family: "Segoe UI";
    font-size: 12px;
}
QListWidget#settingsNav {
    background-color: #0D0F13;
    border: 1px solid #262B34;
    outline: none;
    padding: 4px 0;
}
QListWidget#settingsNav::item {
    color: #8A93A2;
    padding: 8px 12px;
    border-left: 2px solid transparent;
}
QListWidget#settingsNav::item:hover {
    color: #DCE1E8;
    background-color: #161920;
}
QListWidget#settingsNav::item:selected {
    color: #F0F3F8;
    background-color: #161920;
    border-left: 2px solid #C41E28;
}
QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {
    background-color: #111317;
}
QScrollBar:vertical {
    background: #0D0F13;
    width: 8px;
}
QScrollBar::handle:vertical {
    background: #2B313C;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #0D0F13;
    color: #E6EAF0;
    border: 1px solid #2B313C;
    padding: 5px 8px;
}
QGroupBox {
    border: 1px solid #262B34;
    margin-top: 14px;
    padding: 10px 10px 8px 10px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
    color: #8A93A2;
    letter-spacing: 1px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #C41E28;
}
QCheckBox {
    spacing: 8px;
    color: #DCE1E8;
}
QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid #3A4250;
    background-color: #0D0F13;
}
QCheckBox::indicator:checked {
    background-color: #C41E28;
    border: 1px solid #E03540;
}
QPushButton {
    background-color: #1B2029;
    color: #E6EAF0;
    border: 1px solid #313846;
    padding: 6px 14px;
}
QPushButton:hover {
    border: 1px solid #C41E28;
}
QPushButton#primaryBtn {
    background-color: #8C141C;
    border: 1px solid #C41E28;
    color: #FFFFFF;
}
QPushButton#primaryBtn:hover {
    background-color: #A81922;
}
"""


class SettingsDialog(QDialog):
    _sig_calendar = pyqtSignal(str)
    _sig_gmail = pyqtSignal(str)
    _sig_spotify = pyqtSignal(str)

    def __init__(self, cfg: KittConfig, on_saved: Callable[[KittConfig], None]) -> None:
        super().__init__()
        self._cfg = cfg
        self._on_saved = on_saved
        self.setWindowTitle(t("K.I.T.T. — Sistem Ayarları"))
        self.setMinimumSize(720, 520)
        check = (Path(__file__).parent / "check.svg").as_posix()
        self.setStyleSheet(_HARDWARE_QSS + f"QCheckBox::indicator:checked {{ image: url({check}); }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(10)

        header = QLabel(t("K.I.T.T.  |  KOMUTA YAPILANDIRMASI"))
        header.setStyleSheet("color: #DCE1E8; font-weight: 600; letter-spacing: 1px;")
        root.addWidget(header)

        scanner = QFrame()
        scanner.setFixedHeight(2)
        scanner.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #260A0D, stop:0.5 #D41E28, stop:1 #260A0D);"
        )
        root.addWidget(scanner)

        body = QHBoxLayout()
        body.setSpacing(10)
        self._nav = QListWidget()
        self._nav.setObjectName("settingsNav")
        self._nav.setFixedWidth(160)
        self._stack = QStackedWidget()
        self._nav.currentRowChanged.connect(self._stack.setCurrentIndex)
        body.addWidget(self._nav)
        body.addWidget(self._stack, 1)
        root.addLayout(body, 1)

        page, v = self._page()
        f_basic = self._group(v, None)
        self._cmb_lang = QComboBox()
        for key, label in LANGUAGES.items():
            self._cmb_lang.addItem(label, key)
        self._cmb_lang.setCurrentIndex(max(0, self._cmb_lang.findData(cfg.language)))
        self._cmb_lang.setToolTip(t("Yeniden başlatınca menülere de uygulanır"))
        self._txt_user = QLineEdit(cfg.user_name)
        self._txt_user.setPlaceholderText(t("Boş bırakılırsa adla hitap etmez"))
        self._chk_cap = QCheckBox(t("Söylediklerini ve yanıtları ekranın üstünde göster"))
        self._chk_cap.setChecked(cfg.captions_enabled)
        f_basic.addRow(t("Dil / Language:"), self._cmb_lang)
        f_basic.addRow(t("Hitap Adı:"), self._txt_user)
        f_basic.addRow("", self._chk_cap)
        f_keys = self._group(v, t("Kısayollar"))
        self._txt_hotkey = QLineEdit(cfg.hotkey)
        self._txt_screen_hotkey = QLineEdit(cfg.screen_hotkey)
        f_keys.addRow(t("Mikrofon:"), self._txt_hotkey)
        f_keys.addRow(t("Ekrana Bak:"), self._txt_screen_hotkey)
        self._add_page(t("Genel"), page)

        page, v = self._page()
        f_speak = self._group(v, t("Konuşma"))
        ref_row = QHBoxLayout()
        self._txt_ref = QLineEdit(cfg.voice_ref_path)
        self._txt_ref.setPlaceholderText(t("Klonlanacak sesin .wav dosyası (boşsa modelin varsayılan sesi)"))
        btn_browse = QPushButton(t("Seç"))
        btn_browse.clicked.connect(self._browse_ref)
        ref_row.addWidget(self._txt_ref)
        ref_row.addWidget(btn_browse)
        self._chk_fx = QCheckBox(t("K.I.T.T. robotik/glitch ses filtresi"))
        self._chk_fx.setChecked(cfg.voice_fx_enabled)
        self._chk_silent = QCheckBox(t("Sessiz mod: sesli yanıt yok, sadece yazı"))
        self._chk_silent.setChecked(cfg.silent_mode)
        self._spn_tts_keep = QSpinBox()
        self._spn_tts_keep.setRange(0, 240)
        self._spn_tts_keep.setSuffix(t(" dk"))
        self._spn_tts_keep.setSpecialValueText(t("Hep açık"))
        self._spn_tts_keep.setValue(int(round(float(cfg.tts_keep_loaded_minutes))))
        f_speak.addRow("", self._chk_silent)
        f_speak.addRow(t("Referans Ses (WAV):"), ref_row)
        f_speak.addRow("", self._chk_fx)
        f_speak.addRow(t("Ses Modelini Açık Tut:"), self._spn_tts_keep)
        f_listen = self._group(v, t("Dinleme"))
        self._cmb_stt = self._choice(
            cfg.stt_engine,
            [
                ("Otomatik", "auto"),
                ("Whisper sunucusu (hızlı)", "server"),
                ("Whisper komut satırı", "cli"),
                ("faster-whisper", "faster-whisper"),
            ],
        )
        self._chk_wake = QCheckBox(t("\"KITT\" deyince dinlemeye başla (yerel, sürekli mikrofon)"))
        self._chk_wake.setChecked(cfg.wake_word_enabled)
        f_listen.addRow(t("Konuşma Tanıma:"), self._cmb_stt)
        f_listen.addRow("", self._chk_wake)
        self._add_page(t("Ses"), page)

        page, v = self._page()
        f_brief = self._group(v, t("Sabah Özeti"))
        self._chk_brief = QCheckBox(t("Günün ilk açılışında sabah özeti ver"))
        self._chk_brief.setChecked(cfg.morning_brief_enabled)
        self._txt_brief_time = QLineEdit(cfg.morning_brief_time)
        self._txt_brief_time.setPlaceholderText(t("SS:DD, boşsa günün ilk açılışında"))
        f_brief.addRow(self._chk_brief)
        brief_rows = [self._row(f_brief, t("Sabah Özeti Saati:"), self._txt_brief_time)]
        self._bind(self._chk_brief, f_brief, brief_rows)
        f_notice = self._group(v, t("Hatırlatmalar"))
        self._spn_meeting = QSpinBox()
        self._spn_meeting.setRange(0, 60)
        self._spn_meeting.setSuffix(t(" dk"))
        self._spn_meeting.setSpecialValueText(t("Kapalı"))
        self._spn_meeting.setValue(int(cfg.meeting_reminder_minutes))
        f_notice.addRow(t("Toplantı Uyarısı:"), self._spn_meeting)
        f_control = self._group(v, t("Bilgisayar Kontrolü"))
        self._cmb_approval = self._choice(
            cfg.control_approval, (("Sadece önemliyse", "important"), ("Her adımda", "every"))
        )
        f_control.addRow(t("Onay İste:"), self._cmb_approval)
        self._chk_own = QCheckBox(t("Kendi faresi ve klavyesi: sen çalışırken arkadaki pencereyi kullanır"))
        self._chk_own.setChecked(cfg.own_pointer)
        f_control.addRow("", self._chk_own)
        self._add_page(t("Asistan"), page)

        page, v = self._page()
        f_brain = self._group(v, None)
        self._cmb_brain = QComboBox()
        self._cmb_brain.addItems(["antigravity", "claude", "anthropic", "codex", "ollama"])
        self._cmb_brain.setCurrentText(cfg.manager_brain)
        f_brain.addRow(t("Yönetici Beyin:"), self._cmb_brain)

        f_speed = self._group(v, t("Hız"))
        self._chk_persist = QCheckBox(t("Beyni açık tut (daha hızlı yanıt)"))
        self._chk_persist.setChecked(cfg.brain_persistent)
        self._cmb_claude_model = self._choice(
            cfg.claude_model,
            [("Varsayılan", ""), ("Haiku (en hızlı)", "haiku"), ("Sonnet", "sonnet"), ("Opus", "opus")],
        )
        self._cmb_api_model = self._choice(
            cfg.api_model,
            [
                ("Opus 5.5", "claude-opus-5-5"),
                ("Sonnet 5.5", "claude-sonnet-5-5"),
                ("Haiku 5.5 (en hızlı)", "claude-haiku-5-5"),
            ],
        )
        self._cmb_effort = self._choice(
            cfg.api_effort, [("Düşük (hızlı)", "low"), ("Orta", "medium"), ("Yüksek", "high")]
        )
        self._txt_ollama_url = QLineEdit(cfg.ollama_url)
        self._txt_ollama_model = QLineEdit(cfg.ollama_model)
        self._txt_ollama_keep = QLineEdit(cfg.ollama_keep_alive)
        self._spn_hist = QSpinBox()
        self._spn_hist.setRange(1, 12)
        self._spn_hist.setValue(int(cfg.brain_history_turns))
        claude_rows = [
            self._row(f_speed, "", self._chk_persist),
            self._row(f_speed, t("Claude Modeli:"), self._cmb_claude_model),
        ]
        self._chk_tools = QCheckBox(t("Araç kullanan beyin: komutları kendisi çalıştırıp sonucu görür"))
        self._chk_tools.setChecked(cfg.api_tools)
        api_rows = [
            self._row(f_speed, t("API Modeli:"), self._cmb_api_model),
            self._row(f_speed, t("Düşünme Derinliği:"), self._cmb_effort),
            self._row(f_speed, "", self._chk_tools),
        ]
        ollama_rows = [
            self._row(f_speed, t("Ollama Adresi:"), self._txt_ollama_url),
            self._row(f_speed, t("Ollama Modeli:"), self._txt_ollama_model),
            self._row(f_speed, t("Ollama Bellekte Tutma:"), self._txt_ollama_keep),
        ]
        f_speed.addRow(t("Hatırlanan Tur:"), self._spn_hist)

        def _brain_rows(name: str) -> None:
            for rows, key in ((claude_rows, "claude"), (api_rows, "anthropic"), (ollama_rows, "ollama")):
                for row in rows:
                    f_speed.setRowVisible(row, name == key)

        self._cmb_brain.currentTextChanged.connect(_brain_rows)
        _brain_rows(self._cmb_brain.currentText())
        self._add_page(t("Beyin"), page)

        page, v = self._page()
        f_agents = self._group(v, None)
        agents_row = QHBoxLayout()
        self._chk_agy = QCheckBox("Antigravity")
        self._chk_agy.setChecked(cfg.enabled_agents.get("antigravity", True))
        self._chk_claude = QCheckBox("Claude Code")
        self._chk_claude.setChecked(cfg.enabled_agents.get("claude", True))
        self._chk_codex = QCheckBox("Codex")
        self._chk_codex.setChecked(cfg.enabled_agents.get("codex", False))
        for chk in (self._chk_agy, self._chk_claude, self._chk_codex):
            agents_row.addWidget(chk)
        agents_row.addStretch(1)
        self._txt_agy_model = QLineEdit(cfg.antigravity_model)
        self._chk_agy.toggled.connect(self._txt_agy_model.setEnabled)
        self._txt_agy_model.setEnabled(self._chk_agy.isChecked())
        self._spn_conc = QSpinBox()
        self._spn_conc.setRange(1, 4)
        self._spn_conc.setValue(int(cfg.max_concurrent_agents))
        f_agents.addRow(t("Bağlı Ajanlar:"), agents_row)
        f_agents.addRow(t("Antigravity Modeli:"), self._txt_agy_model)
        f_agents.addRow(t("Eşzamanlı Ajan Limiti:"), self._spn_conc)
        f_notes = self._group(v, t("Notlar"))
        self._txt_vault = QLineEdit(cfg.obsidian_vault_path)
        f_notes.addRow(t("Obsidian Vault:"), self._txt_vault)
        self._add_page(t("Ajanlar"), page)

        page, v = self._page()
        f_tg = self._group(v, None)
        self._txt_token = QLineEdit(cfg.telegram_token)
        self._txt_token.setEchoMode(QLineEdit.EchoMode.Password)
        self._txt_uid = QLineEdit(str(cfg.allowed_user_id or ""))
        self._chk_tg_voice = QCheckBox(t("Varsayılan olarak K.I.T.T. sesiyle yanıtla"))
        self._chk_tg_voice.setChecked(cfg.telegram_voice_enabled)
        f_tg.addRow("Bot Token:", self._txt_token)
        f_tg.addRow(t("İzinli User ID:"), self._txt_uid)
        f_tg.addRow("", self._chk_tg_voice)
        self._add_page("Telegram", page)

        page, v = self._page()
        f_cal = self._group(v, None)
        cal_row = QHBoxLayout()
        self._txt_gclient = QLineEdit(cfg.google_client_path)
        self._txt_gclient.setPlaceholderText(t("Google Cloud'dan indirilen OAuth istemci .json dosyası"))
        btn_gclient = QPushButton(t("Seç"))
        btn_gclient.clicked.connect(self._browse_gclient)
        cal_row.addWidget(self._txt_gclient)
        cal_row.addWidget(btn_gclient)
        self._txt_gcal_id = QLineEdit(cfg.google_calendar_id)
        self._lbl_gcal = QLabel()
        conn_row = QHBoxLayout()
        self._btn_gcal_connect = QPushButton(t("Bağlan"))
        self._btn_gcal_connect.clicked.connect(self._connect_calendar)
        btn_gcal_off = QPushButton(t("Bağlantıyı Kes"))
        btn_gcal_off.clicked.connect(self._disconnect_calendar)
        conn_row.addWidget(self._lbl_gcal, 1)
        conn_row.addWidget(self._btn_gcal_connect)
        conn_row.addWidget(btn_gcal_off)
        f_cal.addRow(t("İstemci Dosyası:"), cal_row)
        f_cal.addRow(t("Takvim Kimliği:"), self._txt_gcal_id)
        f_cal.addRow(t("Durum:"), conn_row)
        self._add_page(t("Google Takvim"), page)
        self._sig_calendar.connect(self._on_calendar_result)
        self._refresh_calendar_status()

        page, v = self._page()
        f_ha = self._group(v, None)
        self._txt_ha_url = QLineEdit(cfg.ha_url)
        self._txt_ha_url.setPlaceholderText("http://homeassistant.local:8123")
        self._txt_ha_token = QLineEdit(cfg.ha_token)
        self._txt_ha_token.setEchoMode(QLineEdit.EchoMode.Password)
        self._txt_ha_token.setPlaceholderText(t("Uzun ömürlü erişim token'ı"))
        f_ha.addRow(t("Adres:"), self._txt_ha_url)
        f_ha.addRow("Token:", self._txt_ha_token)
        self._add_page("Home Assistant", page)

        page, v = self._page()
        f_mcp = self._group(v, "MCP")
        self._txt_mcp = QPlainTextEdit(json.dumps(cfg.mcp_servers, indent=2, ensure_ascii=False) if cfg.mcp_servers else "{}")
        self._txt_mcp.setFixedHeight(110)
        f_mcp.addRow(t("MCP Sunucuları (JSON):"), self._txt_mcp)

        f_obs = self._group(v, "OBS Studio")
        self._txt_obs_host = QLineEdit(cfg.obs_host)
        self._spn_obs_port = QSpinBox()
        self._spn_obs_port.setRange(1, 65535)
        self._spn_obs_port.setValue(int(cfg.obs_port))
        self._txt_obs_pass = QLineEdit(cfg.obs_password)
        self._txt_obs_pass.setEchoMode(QLineEdit.EchoMode.Password)
        obs_row = QHBoxLayout()
        obs_row.addWidget(self._txt_obs_host, 2)
        obs_row.addWidget(self._spn_obs_port, 1)
        f_obs.addRow(t("Host / Port:"), obs_row)
        f_obs.addRow(t("WebSocket Şifresi:"), self._txt_obs_pass)

        f_create = self._group(v, t("Yaratıcı & Windows Araçları").replace("&", "&&"))
        self._txt_blender = QLineEdit(cfg.blender_path)
        self._txt_blender.setPlaceholderText("blender.exe")
        self._txt_aerender = QLineEdit(cfg.aerender_path)
        self._txt_aerender.setPlaceholderText("aerender.exe")
        self._txt_premiere = QLineEdit(cfg.premiere_path)
        self._txt_premiere.setPlaceholderText("Adobe Premiere Pro.exe")
        self._txt_resolve = QLineEdit(cfg.resolve_path)
        self._txt_resolve.setPlaceholderText("Resolve.exe")
        self._chk_powertoys = QCheckBox(t("PowerToys Run araması"))
        self._chk_powertoys.setChecked(cfg.powertoys_enabled)
        self._chk_everything = QCheckBox(t("Everything (es.exe) hızlı dosya araması"))
        self._chk_everything.setChecked(cfg.everything_enabled)
        self._txt_everything = QLineEdit(cfg.everything_path)
        self._txt_everything.setPlaceholderText("es.exe")
        self._spn_cdp = QSpinBox()
        self._spn_cdp.setRange(1024, 65535)
        self._spn_cdp.setValue(int(cfg.cdp_port))
        f_create.addRow("Blender:", self._exe_row(self._txt_blender, "Blender"))
        f_create.addRow("After Effects:", self._exe_row(self._txt_aerender, "After Effects"))
        f_create.addRow("Premiere Pro:", self._exe_row(self._txt_premiere, "Premiere Pro"))
        f_create.addRow("DaVinci Resolve:", self._exe_row(self._txt_resolve, "DaVinci Resolve"))
        f_create.addRow("", self._chk_everything)
        es_rows = [self._row(f_create, "Everything:", self._exe_row(self._txt_everything, "Everything"))]
        self._bind(self._chk_everything, f_create, es_rows)
        f_create.addRow("", self._chk_powertoys)
        f_create.addRow(t("Tarayıcı CDP Portu:"), self._spn_cdp)
        self._add_page(t("MCP & Araçlar"), page)

        page, v = self._page()
        enc_note = QLabel(t("Tüm anahtarlar ve token'lar Windows DPAPI ile şifreli saklanır."))
        enc_note.setObjectName("hint")
        v.addWidget(enc_note)
        f_gh = self._group(v, "GitHub")
        self._txt_gh_repo = QLineEdit(cfg.github_repo)
        self._txt_gh_repo.setPlaceholderText("owner/repo")
        self._txt_gh_token = QLineEdit(cfg.github_token)
        self._txt_gh_token.setEchoMode(QLineEdit.EchoMode.Password)
        f_gh.addRow(t("Varsayılan Depo:"), self._txt_gh_repo)
        f_gh.addRow("Token:", self._txt_gh_token)

        f_gm = self._group(v, "Gmail")
        self._lbl_gmail = QLabel()
        gm_row = QHBoxLayout()
        self._btn_gmail_connect = QPushButton(t("Bağlan"))
        self._btn_gmail_connect.clicked.connect(self._connect_gmail)
        btn_gmail_off = QPushButton(t("Bağlantıyı Kes"))
        btn_gmail_off.clicked.connect(self._disconnect_gmail)
        gm_row.addWidget(self._lbl_gmail, 1)
        gm_row.addWidget(self._btn_gmail_connect)
        gm_row.addWidget(btn_gmail_off)
        f_gm.addRow(t("Durum:"), gm_row)
        self._sig_gmail.connect(self._on_gmail_result)
        self._refresh_gmail_status()

        f_sp = self._group(v, "Spotify")
        self._txt_sp_id = QLineEdit(cfg.spotify_client_id)
        self._txt_sp_sec = QLineEdit(cfg.spotify_client_secret)
        self._txt_sp_sec.setEchoMode(QLineEdit.EchoMode.Password)
        self._lbl_spotify = QLabel()
        sp_row = QHBoxLayout()
        self._btn_sp_connect = QPushButton(t("Bağlan"))
        self._btn_sp_connect.clicked.connect(self._connect_spotify)
        btn_sp_off = QPushButton(t("Bağlantıyı Kes"))
        btn_sp_off.clicked.connect(self._disconnect_spotify)
        sp_row.addWidget(self._lbl_spotify, 1)
        sp_row.addWidget(self._btn_sp_connect)
        sp_row.addWidget(btn_sp_off)
        f_sp.addRow("Client ID:", self._txt_sp_id)
        f_sp.addRow("Client Secret:", self._txt_sp_sec)
        f_sp.addRow(t("Durum:"), sp_row)
        self._sig_spotify.connect(self._on_spotify_result)
        self._refresh_spotify_status()

        f_dc = self._group(v, "Discord")
        self._txt_discord = QLineEdit(cfg.discord_webhook)
        self._txt_discord.setEchoMode(QLineEdit.EchoMode.Password)
        self._chk_discord_jobs = QCheckBox(t("Uzun işler bitince Discord'a özet at"))
        self._chk_discord_jobs.setChecked(cfg.discord_notify_jobs)
        f_dc.addRow("Webhook URL:", self._txt_discord)
        f_dc.addRow("", self._chk_discord_jobs)

        f_ext = self._group(v, t("Görev Servisleri"))
        self._cmb_task_svc = QComboBox()
        self._cmb_task_svc.addItems(["Notion", "Linear", "Todoist"])
        f_ext.addRow(t("Servis:"), self._cmb_task_svc)
        self._txt_notion_tok = QLineEdit(cfg.notion_token)
        self._txt_notion_tok.setEchoMode(QLineEdit.EchoMode.Password)
        self._txt_notion_db = QLineEdit(cfg.notion_database_id)
        self._txt_linear_key = QLineEdit(cfg.linear_api_key)
        self._txt_linear_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._txt_linear_team = QLineEdit(cfg.linear_team_id)
        self._txt_todoist_tok = QLineEdit(cfg.todoist_token)
        self._txt_todoist_tok.setEchoMode(QLineEdit.EchoMode.Password)
        notion_rows = [
            self._row(f_ext, "Notion Token:", self._txt_notion_tok),
            self._row(f_ext, "Notion DB ID:", self._txt_notion_db),
        ]
        linear_rows = [
            self._row(f_ext, "Linear API Key:", self._txt_linear_key),
            self._row(f_ext, "Linear Team ID:", self._txt_linear_team),
        ]
        todoist_rows = [self._row(f_ext, "Todoist Token:", self._txt_todoist_tok)]

        def _task_svc_rows(name: str) -> None:
            for rows, key in ((notion_rows, "Notion"), (linear_rows, "Linear"), (todoist_rows, "Todoist")):
                for row in rows:
                    f_ext.setRowVisible(row, name == key)

        self._cmb_task_svc.currentTextChanged.connect(_task_svc_rows)
        _task_svc_rows(self._cmb_task_svc.currentText())
        self._add_page(t("Geliştirici & Servisler"), page)

        page, v = self._page()
        f_orb = self._group(v, "Orb")
        self._chk_orb_vis = QCheckBox(t("Masaüstünde Orb görünür"))
        self._chk_orb_vis.setChecked(cfg.orb_visible)
        self._chk_orb_top = QCheckBox(t("Her zaman üstte"))
        self._chk_orb_top.setChecked(cfg.orb_always_on_top)
        self._chk_orb_vis.toggled.connect(self._chk_orb_top.setEnabled)
        self._chk_orb_top.setEnabled(self._chk_orb_vis.isChecked())
        orb_row = QHBoxLayout()
        orb_row.addWidget(self._chk_orb_vis)
        orb_row.addWidget(self._chk_orb_top)
        orb_row.addStretch(1)
        f_orb.addRow(orb_row)
        orb_now = orb_percent(cfg.orb_scale)
        orb_sizes = sorted({50, 75, 100, 125, 150, 175, 200, orb_now})
        self._cmb_orb_size = self._choice(orb_now, [(t("%{n}", n=size), size) for size in orb_sizes])
        f_orb.addRow(t("Orb Boyutu:"), self._cmb_orb_size)
        self._chk_quips = QCheckBox(t("Bekleme esprileri"))
        self._chk_quips.setChecked(cfg.quips_enabled)
        self._spn_scanner = QSpinBox()
        self._spn_scanner.setRange(0, 60)
        self._spn_scanner.setSuffix(t(" dk"))
        self._spn_scanner.setSpecialValueText(t("Kapalı"))
        self._spn_scanner.setValue(int(cfg.scanner_idle_minutes))
        f_orb.addRow(t("Tarayıcı Modu:"), self._spn_scanner)
        f_orb.addRow("", self._chk_quips)

        f_pet = self._group(v, t("Arabalar"))
        self._chk_pet = QCheckBox(t("Görev çubuğunda K.I.T.T. ve K.A.R.R. arabaları"))
        self._chk_pet.setChecked(cfg.pet_enabled)
        self._cmb_pet_mode = self._choice(cfg.pet_mode, (("İkisi (kavga eder)", "ikisi"), ("O anki kişiliğe göre tek araba", "persona"), ("Yalnız K.I.T.T.", "kitt"), ("Yalnız K.A.R.R.", "karr")))
        self._cmb_pet_scale = self._choice(float(cfg.pet_scale), (("Küçük (%50)", 0.5), ("Normal (%100)", 1.0), ("Büyük (%200)", 2.0)))
        self._cmb_pet_speed = self._choice(float(cfg.pet_speed), (("Yavaş", 0.6), ("Normal", 1.0), ("Hızlı", 1.6)))
        self._cmb_pet_fights = self._choice(cfg.pet_fights, (("Kapalı", "kapali"), ("Az", "az"), ("Normal", "normal"), ("Sık", "sik")))
        size_row = QHBoxLayout()
        size_row.addWidget(self._cmb_pet_scale)
        size_row.addWidget(self._cmb_pet_speed)
        f_pet.addRow(self._chk_pet)
        pet_rows = [
            self._row(f_pet, t("Mod:"), self._cmb_pet_mode),
            self._row(f_pet, t("Boyut / Hız:"), size_row),
            self._row(f_pet, t("Kavga:"), self._cmb_pet_fights),
        ]
        self._bind(self._chk_pet, f_pet, pet_rows)

        self._add_page(t("Görünüm"), page)

        page, v = self._page()
        f_rgb = self._group(v, None)
        self._chk_rgb = QCheckBox(t("OpenRGB kasa ışığı senkronu"))
        self._chk_rgb.setChecked(cfg.openrgb_enabled)
        server_row = QHBoxLayout()
        self._txt_rgb_host = QLineEdit(cfg.openrgb_host)
        self._spn_rgb_port = QSpinBox()
        self._spn_rgb_port.setRange(1, 65535)
        self._spn_rgb_port.setValue(int(cfg.openrgb_port))
        server_row.addWidget(self._txt_rgb_host, 1)
        server_row.addWidget(self._spn_rgb_port)
        self._cmb_idle_rgb = self._choice(cfg.idle_rgb_mode, (("Önceki renge dön", "restore"), ("Sabit renk", "fixed")))
        self._idle_hex = cfg.idle_rgb_hex or "#6E1418"
        self._btn_idle_color = QPushButton()
        self._btn_idle_color.clicked.connect(self._pick_idle_color)
        idle_row = QHBoxLayout()
        idle_row.addWidget(self._cmb_idle_rgb, 1)
        idle_row.addWidget(self._btn_idle_color)
        self._cmb_party_rgb = self._choice(cfg.party_rgb_mode, (("Renk döngüsü", "cycle"), ("Tek renk", "single")))
        self._party_hex = cfg.party_rgb_hex or "#D41E28"
        self._btn_party_color = QPushButton()
        self._btn_party_color.clicked.connect(self._pick_party_color)
        party_row = QHBoxLayout()
        party_row.addWidget(self._cmb_party_rgb, 1)
        party_row.addWidget(self._btn_party_color)
        self._rng_party = RangeSlider(0, 100, int(cfg.party_rgb_min_brightness), int(cfg.party_rgb_max_brightness))
        self._lbl_party_range = QLabel()
        self._lbl_party_range.setMinimumWidth(78)
        self._rng_party.valuesChanged.connect(self._sync_party_range)
        light_row = QHBoxLayout()
        light_row.addWidget(self._rng_party, 1)
        light_row.addWidget(self._lbl_party_range)
        f_rgb.addRow(self._chk_rgb)
        rgb_rows = [
            self._row(f_rgb, t("Bekleme:"), idle_row),
            self._row(f_rgb, t("Parti Modu:"), party_row),
            self._row(f_rgb, t("Parti Parlaklığı:"), light_row),
            self._row(f_rgb, t("Sunucu:"), server_row),
        ]
        self._bind(self._chk_rgb, f_rgb, rgb_rows)
        self._cmb_idle_rgb.currentIndexChanged.connect(self._sync_rgb)
        self._cmb_party_rgb.currentIndexChanged.connect(self._sync_rgb)
        self._sync_rgb()
        self._sync_party_range(*self._rng_party.values())
        self._add_page(t("Kasa Işığı"), page)

        tab_rules = QWidget()
        v_rules = QVBoxLayout(tab_rules)
        lbl_hard = QLabel(hard_rules())
        lbl_hard.setWordWrap(True)
        lbl_hard.setToolTip(t("Bu kurallar kodda sabittir ve değiştirilemez."))
        self._txt_rules = QPlainTextEdit(read_rules_text())
        self._txt_rules.setPlaceholderText(t("Her satır bir kural. # ile başlayan satırlar yok sayılır."))
        btn_rules_reset = QPushButton(t("Varsayılana Dön"))
        btn_rules_reset.clicked.connect(lambda: self._txt_rules.setPlainText(default_rules()))
        v_rules.addWidget(QLabel(t("Değişmez kurallar:")))
        v_rules.addWidget(lbl_hard)
        v_rules.addWidget(QLabel(t("Senin kuralların (rules.md):")))
        v_rules.addWidget(self._txt_rules, 1)
        v_rules.addWidget(btn_rules_reset)
        self._add_page(t("Kurallar"), tab_rules, scroll=False)
        self._nav.setCurrentRow(0)

        actions = QHBoxLayout()
        actions.addStretch(1)
        btn_cancel = QPushButton(t("Vazgeç"))
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton(t("Kaydet"))
        btn_save.setObjectName("primaryBtn")
        btn_save.clicked.connect(self.apply_and_save)
        actions.addWidget(btn_cancel)
        actions.addWidget(btn_save)
        root.addLayout(actions)

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(10)
        return page, lay

    def _add_page(self, title: str, page: QWidget, scroll: bool = True) -> None:
        if scroll:
            page.layout().addStretch(1)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(page)
            page = area
        self._stack.addWidget(page)
        self._nav.addItem(QListWidgetItem(title))

    def _group(self, parent: QVBoxLayout, title: str | None) -> QFormLayout:
        box = QGroupBox(title or "")
        form = QFormLayout(box)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        parent.addWidget(box)
        return form

    def _row(self, form: QFormLayout, label: str, field) -> int:
        form.addRow(label, field)
        return form.rowCount() - 1

    def _bind(self, check: QCheckBox, form: QFormLayout, rows: list[int]) -> None:
        def _apply(on: bool) -> None:
            for row in rows:
                form.setRowVisible(row, on)
        check.toggled.connect(_apply)
        _apply(check.isChecked())

    def _choice(self, current, items) -> QComboBox:
        box = QComboBox()
        for label, key in items:
            box.addItem(t(label), key)
        box.setCurrentIndex(max(0, box.findData(current)))
        return box

    def _paint_swatch(self, button: QPushButton, hex_color: str) -> None:
        col = QColor(hex_color)
        if not col.isValid():
            return
        fg = "#0D0F12" if col.lightness() > 140 else "#FFFFFF"
        button.setText(col.name().upper())
        button.setStyleSheet(f"background-color: {col.name()}; color: {fg}; border: 1px solid #3A4250;")

    def _sync_rgb(self, *_args) -> None:
        self._btn_idle_color.setVisible(self._cmb_idle_rgb.currentData() == "fixed")
        self._btn_party_color.setVisible(self._cmb_party_rgb.currentData() == "single")
        self._paint_swatch(self._btn_idle_color, self._idle_hex)
        self._paint_swatch(self._btn_party_color, self._party_hex)

    def _sync_party_range(self, low: int, high: int) -> None:
        self._lbl_party_range.setText(t("%{low} - %{high}", low=low, high=high))

    def _pick_idle_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._idle_hex), self, t("Bekleme Rengi Seç"))
        if chosen.isValid():
            self._idle_hex = chosen.name().upper()
            self._sync_rgb()

    def _pick_party_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._party_hex), self, t("Parti Modu Rengi Seç"))
        if chosen.isValid():
            self._party_hex = chosen.name().upper()
            self._sync_rgb()

    def _browse_ref(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Referans Ses Seç", self._txt_ref.text(), t("Ses Dosyaları (*.wav *.mp3)")
        )
        if path:
            self._txt_ref.setText(path)

    def _calendar(self) -> GoogleCalendar:
        return GoogleCalendar(self._txt_gclient.text().strip(), self._txt_gcal_id.text().strip() or "primary")

    def _refresh_calendar_status(self) -> None:
        cal = self._calendar()
        if not cal.configured:
            self._lbl_gcal.setText(t("İstemci dosyası seçilmedi"))
        else:
            self._lbl_gcal.setText(t("Bağlı") if cal.connected else t("Bağlı değil"))

    def _exe_row(self, field: QLineEdit, title: str) -> QHBoxLayout:
        row = QHBoxLayout()
        btn = QPushButton(t("Seç"))
        btn.clicked.connect(lambda: self._browse_exe(field, title))
        row.addWidget(field, 1)
        row.addWidget(btn)
        return row

    def _browse_exe(self, field: QLineEdit, title: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, title, field.text(), "EXE (*.exe)")
        if path:
            field.setText(path)

    def _browse_gclient(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("İstemci Dosyası Seç"), self._txt_gclient.text(), "JSON (*.json)")
        if path:
            try:
                stored = import_client_secret(Path(path))
                self._txt_gclient.setText(str(stored))
            except (CalendarError, OSError, ValueError):
                self._txt_gclient.setText(path)
            self._refresh_calendar_status()

    def _connect_calendar(self) -> None:
        cal = self._calendar()
        if not cal.configured:
            self._refresh_calendar_status()
            return
        self._btn_gcal_connect.setEnabled(False)
        self._lbl_gcal.setText(t("Tarayıcıda Google onayı bekleniyor..."))

        def _work() -> None:
            try:
                cal.authorize()
                err = ""
            except Exception as exc:
                err = str(exc) or "error"
            try:
                self._sig_calendar.emit(err)
            except RuntimeError:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _on_calendar_result(self, error: str) -> None:
        self._btn_gcal_connect.setEnabled(True)
        if error:
            self._lbl_gcal.setText(t("Bağlanamadı: {err}", err=error))
        else:
            self._refresh_calendar_status()

    def _disconnect_calendar(self) -> None:
        self._calendar().disconnect()
        self._refresh_calendar_status()

    def _gmail(self) -> GmailTool:
        return GmailTool(lambda: self._txt_gclient.text().strip())

    def _refresh_gmail_status(self) -> None:
        gm = self._gmail()
        if not gm.configured:
            self._lbl_gmail.setText(t("Önce Google Takvim sekmesinden istemci dosyası seç"))
        else:
            self._lbl_gmail.setText(t("Bağlı") if gm.connected else t("Bağlı değil"))

    def _connect_gmail(self) -> None:
        client_path = self._txt_gclient.text().strip()
        gm = GmailTool(lambda: client_path)
        if not gm.configured:
            self._refresh_gmail_status()
            return
        self._btn_gmail_connect.setEnabled(False)
        self._lbl_gmail.setText(t("Tarayıcıda Google onayı bekleniyor..."))

        def _work() -> None:
            try:
                gm.authorize()
                err = ""
            except Exception as exc:
                err = str(exc) or "error"
            try:
                self._sig_gmail.emit(err)
            except RuntimeError:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _on_gmail_result(self, error: str) -> None:
        self._btn_gmail_connect.setEnabled(True)
        if error:
            self._lbl_gmail.setText(t("Bağlanamadı: {err}", err=error))
        else:
            self._refresh_gmail_status()

    def _disconnect_gmail(self) -> None:
        self._gmail().disconnect()
        self._refresh_gmail_status()

    def _spotify(self) -> SpotifyTool:
        return SpotifyTool(lambda: (self._txt_sp_id.text().strip(), self._txt_sp_sec.text().strip()))

    def _refresh_spotify_status(self) -> None:
        sp = self._spotify()
        if not self._txt_sp_id.text().strip():
            self._lbl_spotify.setText(t("Client ID girilmedi"))
        else:
            self._lbl_spotify.setText(t("Bağlı") if sp.connected else t("Bağlı değil"))

    def _connect_spotify(self) -> None:
        sp_id = self._txt_sp_id.text().strip()
        sp_sec = self._txt_sp_sec.text().strip()
        if not sp_id:
            self._refresh_spotify_status()
            return
        sp = SpotifyTool(lambda: (sp_id, sp_sec))
        self._btn_sp_connect.setEnabled(False)
        self._lbl_spotify.setText(t("Tarayıcıda Spotify onayı bekleniyor..."))

        def _work() -> None:
            try:
                sp.authorize()
                err = ""
            except Exception as exc:
                err = str(exc) or "error"
            try:
                self._sig_spotify.emit(err)
            except RuntimeError:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _on_spotify_result(self, error: str) -> None:
        self._btn_sp_connect.setEnabled(True)
        if error:
            self._lbl_spotify.setText(t("Bağlanamadı: {err}", err=error))
        else:
            self._refresh_spotify_status()

    def _disconnect_spotify(self) -> None:
        self._spotify().disconnect()
        self._refresh_spotify_status()

    def apply_and_save(self) -> KittConfig:
        if self._txt_rules.toPlainText().strip() != read_rules_text().strip():
            save_rules_text(self._txt_rules.toPlainText())
        raw_uid = self._txt_uid.text().strip()
        uid = int(raw_uid) if raw_uid.isdigit() else 0
        gclient = self._txt_gclient.text().strip()
        if gclient and Path(gclient).is_file():
            try:
                if Path(gclient).resolve() != default_client_path().resolve():
                    gclient = str(import_client_secret(Path(gclient)))
            except (CalendarError, OSError, ValueError):
                pass
        try:
            mcp_parsed = json.loads(self._txt_mcp.toPlainText().strip() or "{}")
            mcp_servers = mcp_parsed if isinstance(mcp_parsed, dict) else self._cfg.mcp_servers
        except ValueError:
            mcp_servers = self._cfg.mcp_servers
        updated = replace(
            self._cfg,
            enabled_agents={
                "antigravity": self._chk_agy.isChecked(),
                "claude": self._chk_claude.isChecked(),
                "codex": self._chk_codex.isChecked(),
            },
            manager_brain=self._cmb_brain.currentText(),
            antigravity_model=self._txt_agy_model.text().strip() or "gemini-4-neon-medium",
            max_concurrent_agents=int(self._spn_conc.value()),
            brain_persistent=self._chk_persist.isChecked(),
            brain_history_turns=int(self._spn_hist.value()),
            claude_model=self._cmb_claude_model.currentData(),
            api_model=self._cmb_api_model.currentData(),
            api_effort=self._cmb_effort.currentData(),
            ollama_url=self._txt_ollama_url.text().strip() or "http://127.0.0.1:11434",
            ollama_model=self._txt_ollama_model.text().strip() or "qwen2.5:7b",
            ollama_keep_alive=self._txt_ollama_keep.text().strip(),
            stt_engine=self._cmb_stt.currentData(),
            tts_keep_loaded_minutes=float(self._spn_tts_keep.value()),
            silent_mode=self._chk_silent.isChecked(),
            obsidian_vault_path=self._txt_vault.text().strip(),
            telegram_token=self._txt_token.text().strip(),
            allowed_user_id=uid,
            telegram_voice_enabled=self._chk_tg_voice.isChecked(),
            hotkey=self._txt_hotkey.text().strip() or "ctrl+alt+k",
            voice_ref_path=self._txt_ref.text().strip(),
            user_name=self._txt_user.text().strip(),
            language=self._cmb_lang.currentData(),
            voice_fx_enabled=self._chk_fx.isChecked(),
            screen_hotkey=self._txt_screen_hotkey.text().strip() or "ctrl+alt+s",
            morning_brief_enabled=self._chk_brief.isChecked(),
            control_approval=self._cmb_approval.currentData() or "important",
            own_pointer=self._chk_own.isChecked(),
            morning_brief_time=self._txt_brief_time.text().strip(),
            meeting_reminder_minutes=int(self._spn_meeting.value()),
            wake_word_enabled=self._chk_wake.isChecked(),
            api_tools=self._chk_tools.isChecked(),
            ha_url=self._txt_ha_url.text().strip(),
            ha_token=self._txt_ha_token.text().strip(),
            orb_visible=self._chk_orb_vis.isChecked(),
            orb_always_on_top=self._chk_orb_top.isChecked(),
            orb_scale=self._cmb_orb_size.currentData() / 100,
            quips_enabled=self._chk_quips.isChecked(),
            scanner_idle_minutes=float(self._spn_scanner.value()),
            captions_enabled=self._chk_cap.isChecked(),
            pet_enabled=self._chk_pet.isChecked(),
            pet_mode=self._cmb_pet_mode.currentData(),
            pet_scale=float(self._cmb_pet_scale.currentData()),
            pet_speed=float(self._cmb_pet_speed.currentData()),
            pet_fights=self._cmb_pet_fights.currentData(),
            openrgb_enabled=self._chk_rgb.isChecked(),
            openrgb_host=self._txt_rgb_host.text().strip() or "127.0.0.1",
            openrgb_port=int(self._spn_rgb_port.value()),
            idle_rgb_mode=self._cmb_idle_rgb.currentData(),
            idle_rgb_hex=self._idle_hex,
            party_rgb_mode=self._cmb_party_rgb.currentData(),
            party_rgb_hex=self._party_hex,
            party_rgb_min_brightness=self._rng_party.values()[0],
            party_rgb_max_brightness=self._rng_party.values()[1],
            google_client_path=gclient,
            google_calendar_id=self._txt_gcal_id.text().strip() or "primary",
            mcp_servers=mcp_servers,
            obs_host=self._txt_obs_host.text().strip() or "127.0.0.1",
            obs_port=int(self._spn_obs_port.value()),
            obs_password=self._txt_obs_pass.text().strip(),
            blender_path=self._txt_blender.text().strip(),
            aerender_path=self._txt_aerender.text().strip(),
            premiere_path=self._txt_premiere.text().strip(),
            resolve_path=self._txt_resolve.text().strip(),
            github_repo=self._txt_gh_repo.text().strip(),
            github_token=self._txt_gh_token.text().strip(),
            spotify_client_id=self._txt_sp_id.text().strip(),
            spotify_client_secret=self._txt_sp_sec.text().strip(),
            discord_webhook=self._txt_discord.text().strip(),
            discord_notify_jobs=self._chk_discord_jobs.isChecked(),
            notion_token=self._txt_notion_tok.text().strip(),
            notion_database_id=self._txt_notion_db.text().strip(),
            linear_api_key=self._txt_linear_key.text().strip(),
            linear_team_id=self._txt_linear_team.text().strip(),
            todoist_token=self._txt_todoist_tok.text().strip(),
            everything_enabled=self._chk_everything.isChecked(),
            everything_path=self._txt_everything.text().strip(),
            powertoys_enabled=self._chk_powertoys.isChecked(),
            cdp_port=int(self._spn_cdp.value()),
        )
        self._cfg = updated
        self._on_saved(updated)
        self.accept()
        return updated
