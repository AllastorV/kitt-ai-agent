from __future__ import annotations

from kitt.core.events import KittState
from kitt.core.i18n import t

MAX_STEP_CHARS = 48

_WITH_NAME = {
    "open_app": "{name} açılıyor…",
    "window_focus": "{name} öne getiriliyor…",
    "own_window": "{name} penceresine geçiliyor…",
    "window_min": "{name} küçültülüyor…",
    "window_max": "{name} büyütülüyor…",
    "window_close": "{name} kapatılıyor…",
    "window_snap": "{name} yerleştiriliyor…",
    "key_combo": "{name} tuşlanıyor…",
    "mouse_click": "Tıklanıyor: {name}…",
    "mouse_double_click": "Çift tıklanıyor: {name}…",
    "mouse_right_click": "Sağ tıklanıyor: {name}…",
    "mouse_hover": "Üzerine geliniyor: {name}…",
    "mouse_drag": "Sürükleniyor: {name}…",
    "ui_point": "Gösteriliyor: {name}…",
    "screen_label": "Etiket: {name}",
    "routine_run": "{name} rutini çalışıyor…",
    "ha_on": "{name} açılıyor…",
    "ha_off": "{name} kapatılıyor…",
    "ui_click": "Basılıyor: {name}…",
    "badge_click": "{name} numaraya tıklanıyor…",
    "wait_for": "{name} bekleniyor…",
    "expect": "{name} kontrol ediliyor…",
    "folder_create": "{name} klasörü açılıyor…",
    "file_find": "Aranıyor: {name}…",
    "files_copy": "Kopyalanıyor: {name}…",
    "files_move": "Taşınıyor: {name}…",
    "window_pair": "Yan yana diziliyor: {name}…",
    "youtube_search": "YouTube'da aranıyor: {name}…",
    "youtube_play": "YouTube açılıyor: {name}…",
    "resolve_import": "Resolve'a alınıyor: {name}…",
    "resolve_lut": "LUT uygulanıyor: {name}…",
    "resolve_cut_silence": "Sessizlik kesiliyor: {name}…",
    "resolve_place": "Klip yerleştiriliyor: {name}…",
    "ps_open": "Photoshop'ta açılıyor: {name}…",
    "ps_action": "Aksiyon çalışıyor: {name}…",
    "media_find": "Klipler inceleniyor: {name}…",
    "media_transcribe": "Yazıya dökülüyor: {name}…",
    "mcp_tools": "MCP araçları okunuyor: {name}…",
    "mcp_call": "MCP çalışıyor: {name}…",
    "obs_scene": "OBS sahnesi: {name}…",
    "blender_render": "Blender render: {name}…",
    "blender_export": "Blender aktarım: {name}…",
    "blender_camera": "Blender kamera: {name}…",
    "ae_render": "After Effects render: {name}…",
    "ae_script": "After Effects betik: {name}…",
    "premiere_backup": "Premiere yedeği: {name}…",
    "ytdlp_audio": "Ses indiriliyor…",
    "ytdlp_video": "Video indiriliyor…",
    "ytdlp_scenes": "Sahneler ayrılıyor…",
    "gh_release": "GitHub sürüm taslağı: {name}…",
    "gmail_search": "Gmail aranıyor: {name}…",
    "gmail_draft": "E-posta taslağı hazırlanıyor…",
    "gmail_send": "E-posta gönderiliyor…",
    "spotify_play": "Spotify çalınıyor: {name}…",
    "spotify_queue": "Sıraya ekleniyor: {name}…",
    "spotify_playlist": "Çalma listesi: {name}…",
    "discord_send": "Discord mesajı gönderiliyor…",
    "tasks_external_add": "Görev ekleniyor: {name}…",
    "everything_find": "Hızlı aranıyor: {name}…",
    "powertoys_run": "Hızlı aranıyor: {name}…",
    "cdp_switch": "Sekmeye geçiliyor: {name}…",
    "cdp_read": "Sayfa okunuyor: {name}…",
    "cdp_fill": "Form dolduruluyor: {name}…",
}
_PLAIN = {
    "window_list": "Pencereler listeleniyor…",
    "type_text": "Yazılıyor…",
    "paste_text": "Yapıştırılıyor…",
    "screen_look": "Ekrana bakılıyor…",
    "screenshot_save": "Ekran görüntüsü alınıyor…",
    "volume_set": "Ses ayarlanıyor…",
    "brightness_set": "Parlaklık ayarlanıyor…",
    "wifi_on": "Wi-Fi açılıyor…",
    "wifi_off": "Wi-Fi kapatılıyor…",
    "audio_output": "Ses çıkışı değiştiriliyor…",
    "scroll": "Kaydırılıyor…",
    "badges_show": "Numaralar gösteriliyor…",
    "badges_hide": "Numaralar gizleniyor…",
    "wait": "Bekleniyor…",
    "window_grid": "Pencereler diziliyor…",
    "tabs_open": "Sekmeler açılıyor…",
    "resolve_timeline": "Zaman çizelgesi oluşturuluyor…",
    "resolve_render": "Render başlatılıyor…",
    "ps_export": "Dışa aktarılıyor…",
    "ps_batch": "Toplu işlem başlıyor…",
    "jobs_list": "İşlere bakılıyor…",
    "job_cancel": "İş durduruluyor…",
    "mcp_servers": "MCP sunucuları listeleniyor…",
    "obs_status": "OBS durumu kontrol ediliyor…",
    "obs_record_start": "OBS kaydı başlıyor…",
    "obs_record_stop": "OBS kaydı durduruluyor…",
    "obs_replay_save": "OBS son anlar kaydediliyor…",
    "gh_prs": "GitHub PR'ları alınıyor…",
    "gh_issues": "GitHub issue'ları alınıyor…",
    "gh_runs": "GitHub CI durumu alınıyor…",
    "gmail_unread": "Okunmamış mailler okunuyor…",
    "spotify_now": "Spotify kontrol ediliyor…",
    "tasks_external_list": "Harici görevler alınıyor…",
    "cdp_tabs": "Tarayıcı sekmeleri okunuyor…",
}


_STATUS_ACTIONS = {
    "Onay bekliyor…": ("approval",),
    "Tıklıyor…": ("mouse_click", "mouse_double_click", "mouse_right_click", "ui_click", "badge_click"),
    "Sürüklüyor…": ("mouse_drag",),
    "Gösteriyor…": ("mouse_hover", "ui_point", "screen_label", "badges_show"),
    "Yazıyor…": ("type_text", "paste_text", "cdp_fill"),
    "Tuşa basıyor…": ("key_combo",),
    "Kaydırıyor…": ("scroll",),
    "Bakıyor…": ("look_screen", "screen_look", "screenshot_save", "list_windows", "window_list", "expect", "cdp_read"),
    "Bekliyor…": ("wait", "wait_for"),
    "Açıyor…": ("open_app", "tabs_open"),
    "Arıyor…": ("file_find", "everything_find", "powertoys_run", "media_find", "youtube_search", "gmail_search"),
}
_ACTION_STATUS = {action: text for text, actions in _STATUS_ACTIONS.items() for action in actions}
_STATE_STATUS = {
    KittState.LISTENING: "Dinliyor…",
    KittState.THINKING: "Düşünüyor…",
    KittState.SEARCHING: "Arıyor…",
    KittState.WORKING: "Çalışıyor…",
    KittState.SPEAKING: "Konuşuyor…",
    KittState.APPROVAL_WAIT: "Onay bekliyor…",
    KittState.ERROR: "Hata",
}
STATUS_TEXTS = tuple(dict.fromkeys([*_STATUS_ACTIONS, *_STATE_STATUS.values(), "Durduruldu"]))


def is_pointer_action(action: str) -> bool:
    return action in _ACTION_STATUS


def pointer_status(action: str, state: KittState) -> str:
    text = _ACTION_STATUS.get(action, "Çalışıyor…") if action else _STATE_STATUS.get(state, "")
    return t(text) if text else ""


def elide(text: str, limit: int = MAX_STEP_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _name(arg: str) -> str:
    head = (arg or "").split("|")[0].strip()
    return head[:1].upper() + head[1:] if head else ""


def step_label(action: str, arg: str = "") -> str:
    action = (action or "").strip().lower()
    if action in _PLAIN:
        return t(_PLAIN[action])
    name = _name(arg)
    if action in _WITH_NAME and name:
        return elide(t(_WITH_NAME[action], name=name))
    return elide(t("{action} çalışıyor…", action=action)) if action else ""
