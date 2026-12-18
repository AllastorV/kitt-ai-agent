from __future__ import annotations

from kitt.core.i18n import t

MAX_STEP_CHARS = 48

_WITH_NAME = {
    "open_app": "{name} açılıyor…",
    "window_focus": "{name} öne getiriliyor…",
    "window_min": "{name} küçültülüyor…",
    "window_max": "{name} büyütülüyor…",
    "window_close": "{name} kapatılıyor…",
    "window_snap": "{name} yerleştiriliyor…",
    "key_combo": "{name} tuşlanıyor…",
    "mouse_click": "Tıklanıyor: {name}…",
    "routine_run": "{name} rutini çalışıyor…",
    "ha_on": "{name} açılıyor…",
    "ha_off": "{name} kapatılıyor…",
    "ui_click": "Basılıyor: {name}…",
    "badge_click": "{name} numaraya tıklanıyor…",
    "wait_for": "{name} bekleniyor…",
    "expect": "{name} kontrol ediliyor…",
}
_PLAIN = {
    "window_list": "Pencereler listeleniyor…",
    "type_text": "Yazılıyor…",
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
}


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
