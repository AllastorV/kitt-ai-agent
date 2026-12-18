from __future__ import annotations

import re
from dataclasses import dataclass

from kitt.core.windows import fold

PAY = "pay"
DELETE = "delete"
RUN = "run"
SEND = "send"
UNKNOWN = "unknown"
SAFE = ""
STRONG = frozenset({PAY, DELETE, RUN})
LEVELS = ("important", "every")
DEFAULT_LEVEL = "important"

_WORDS = {
    PAY: (
        "ode", "odeme", "odemeyi tamamla", "satin al", "simdi al", "sepete ekle ve ode", "siparis ver", "siparisi tamamla",
        "siparisi onayla", "abone ol", "aboneligi baslat", "bagis yap", "para gonder", "havale", "eft", "rezervasyon yap",
        "rezerve et", "bilet al", "kirala",
        "pay", "pay now", "payment", "buy", "buy now", "purchase", "check out", "checkout", "place order", "complete order",
        "confirm order", "confirm payment", "complete purchase", "subscribe", "donate", "transfer", "withdraw", "book now",
        "reserve", "rent",
    ),
    DELETE: (
        "sil", "kalici olarak sil", "kaldir", "cop kutusuna tasi", "cope at", "cop kutusunu bosalt", "temizle",
        "tumunu temizle", "hesabi kapat", "hesabi sil", "sifirla", "bicimlendir", "kaydetme", "kaydetmeden kapat",
        "delete", "delete permanently", "remove", "erase", "trash", "move to trash", "empty trash", "empty recycle bin",
        "discard", "uninstall", "wipe", "destroy", "don t save", "dont save", "clear all", "clear history", "clear data",
        "close account", "delete account", "reset", "factory reset", "format disk", "format drive",
    ),
    RUN: (
        "calistir", "yonetici olarak calistir", "yukle", "kur", "kurulumu baslat", "komutu calistir",
        "run", "run as administrator", "execute", "install", "launch installer",
    ),
    SEND: (
        "gonder", "yanitla", "tumunu yanitla", "ilet", "paylas", "yayinla", "yorum yap", "tweetle", "onayla", "kabul et",
        "izin ver", "davet et", "katil",
        "send", "reply", "reply all", "forward", "share", "post", "publish", "tweet", "comment", "confirm", "accept",
        "agree", "allow", "invite", "join", "submit",
    ),
}
_HARMLESS = re.compile(
    r"^(?:siparislerim|siparis gecmisi|odemeler|gonderilenler|paylasilanlar|"
    r"orders|order history|payments|sent|shared|reset zoom|remove filter)$"
)
_ORDER = (PAY, DELETE, RUN, SEND)
_PATTERNS = {
    kind: re.compile(r"(?:^|\b)(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?:\b|$)")
    for kind, words in _WORDS.items()
}
_TERMINALS = re.compile(
    r"^(?:cmd|powershell|pwsh|windowsterminal|wt|conhost|openconsole|bash|wsl|mintty|putty|alacritty|wezterm-gui|"
    r"code|code - insiders|cursor|windsurf|pycharm64|idea64|webstorm64)$"
)
_MESSENGERS = re.compile(
    r"^(?:whatsapp|telegram|signal|slack|discord|teams|ms-teams|messenger|skype|zoom|viber|olk|outlook|thunderbird)$"
)
_EXPLORER = re.compile(r"^explorer$")
_EDIT_KEYS = re.compile(
    r"^(?:shift\+)?(?:tab|esc|escape|left|right|up|down|home|end|pageup|pagedown|backspace|f5|[a-z0-9])$"
)
_CHORDS = re.compile(
    r"^(?:ctrl|alt|shift|win)(?:\+(?:ctrl|alt|shift))?\+(?:tab|left|right|up|down|home|end|pageup|pagedown|plus|minus|[a-z0-9])$"
)
_PASTE = re.compile(r"^(?:ctrl\+v|ctrl\+shift\+v|shift\+insert)$")


def _clean(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", fold(name or "")).split())


def classify_name(name: str) -> str:
    text = _clean(name)
    if not text or _HARMLESS.match(text):
        return SAFE
    for kind in _ORDER:
        if _PATTERNS[kind].search(text):
            return kind
    return SAFE


def app_key(process: str) -> str:
    base = fold(process or "").strip()
    return base[:-4] if base.endswith(".exe") else base


def _submits(app: str) -> str:
    if not app:
        return UNKNOWN
    if _TERMINALS.match(app):
        return RUN
    if _MESSENGERS.match(app):
        return SEND
    return UNKNOWN


def classify_keys(combo: str, app: str = "") -> str:
    chord = "+".join(k for k in re.split(r"[+\s]+", (combo or "").lower()) if k)
    chord = chord.replace("control", "ctrl").replace("escape", "esc").replace("del+", "delete+")
    if chord in ("enter", "space"):
        return _submits(app)
    if chord == "shift+enter":
        return SAFE
    if chord.endswith("+enter"):
        return SEND
    if chord in ("delete", "del"):
        return DELETE if not app or _EXPLORER.match(app) else SAFE
    if chord.endswith("+delete") or chord.endswith("+del"):
        return DELETE
    if _PASTE.match(chord) and (not app or _TERMINALS.match(app)):
        return RUN if app else UNKNOWN
    if chord in ("alt+f4", "ctrl+w", "ctrl+shift+w"):
        return SAFE
    if _EDIT_KEYS.match(chord) or _CHORDS.match(chord):
        return SAFE
    return UNKNOWN


def classify_text(text: str, app: str = "") -> str:
    return _submits(app) if re.search(r"[\r\n]", text or "") else SAFE


@dataclass(frozen=True)
class Verdict:
    effect: str
    ask: bool
    strong: bool


def judge(effect: str, level: str, user_words: bool = False) -> Verdict:
    strong = effect in STRONG
    if level == "every":
        return Verdict(effect, True, strong)
    if strong or effect == SEND:
        return Verdict(effect, True, strong)
    if effect == UNKNOWN:
        return Verdict(effect, not user_words, False)
    return Verdict(effect, False, False)


def normal_level(level: str) -> str:
    return level if level in LEVELS else DEFAULT_LEVEL
