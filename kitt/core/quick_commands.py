from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

from kitt.core.windows import fold

FOLLOW_UP_S = 15.0
_LEAD = re.compile(r"^(?:(?:hey )?(?:kitt|karr) )?(?:lutfen |please |can you |could you |hadi )?")
_TAIL = re.compile(r"(?: (?:lutfen|please|hadi))?(?: (?:misin|musun|misiniz|musunuz|mi))?$")
_NUMBERS = {
    "bir": 1, "iki": 2, "uc": 3, "dort": 4, "bes": 5, "alti": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "bire": 1, "ikiye": 2, "uce": 3, "dorde": 4, "bese": 5, "altiya": 6, "yediye": 7, "sekize": 8, "dokuza": 9, "ona": 10,
}
_KEYS = {
    "enter": "enter", "entera": "enter", "entere": "enter", "return": "enter", "esc": "esc", "escape": "esc",
    "tab": "tab", "taba": "tab", "bosluk": "space", "space": "space", "spacee": "space", "delete": "delete",
    "del": "delete", "backspace": "backspace", "home": "home", "end": "end", "pageup": "pageup",
    "pagedown": "pagedown", "up": "up", "down": "down", "left": "left", "right": "right",
    "kontrol": "ctrl", "control": "ctrl", "ctrl": "ctrl", "shift": "shift", "sift": "shift", "alt": "alt",
    "windows": "win", "win": "win",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}
_ARROWS = {"yukari": "up", "asagi": "down", "sol": "left", "sag": "right"}
_PARTICLES = {"a", "e", "ya", "ye", "na", "ne", "tusuna", "tusa", "tuslarina", "tuslara", "tusu", "key", "keys", "the", "ok", "oka", "okuna"}
_FIXED: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), combo)
    for pattern, combo in (
        (r"^yeni (?:bir )?sekme(?: ac\w*)?$|^(?:open )?(?:a )?new tab$", "ctrl+t"),
        (r"^sekmeyi kapat\w*$|^close (?:the |this )?tab$", "ctrl+w"),
        (r"^(?:bir )?sonraki sekme\w*(?: (?:gec|git)\w*)?$|^next tab$", "ctrl+tab"),
        (r"^(?:bir )?onceki sekme\w*(?: (?:gec|git|don)\w*)?$|^previous tab$", "ctrl+shift+tab"),
        (r"^(?:son )?(?:kapatilan|kapattigim) sekmeyi (?:geri )?ac\w*$|^reopen (?:the )?(?:closed )?tab$", "ctrl+shift+t"),
        (r"^yakinlastir\w*$|^zoom in$", "ctrl+plus"),
        (r"^uzaklastir\w*$|^zoom out$", "ctrl+minus"),
        (r"^(?:yakinlastirmayi|zoomu) sifirla\w*$|^reset (?:the )?zoom$", "ctrl+0"),
        (r"^geri (?:git|don)\w*$|^go back$", "alt+left"),
        (r"^ileri git\w*$|^go forward$", "alt+right"),
        (r"^sayfayi yenile\w*$|^yenile$|^refresh(?: (?:the )?page)?$|^reload(?: (?:the )?page)?$", "f5"),
        (r"^geri al\w*$|^undo$", "ctrl+z"),
        (r"^yinele\w*$|^redo$", "ctrl+y"),
        (r"^kopyala\w*$|^copy(?: that| this)?$", "ctrl+c"),
        (r"^yapistir\w*$|^paste(?: it)?$", "ctrl+v"),
        (r"^kes$|^cut$", "ctrl+x"),
        (r"^(?:tumunu|hepsini) sec\w*$|^select all$", "ctrl+a"),
        (r"^kaydet$|^save$", "ctrl+s"),
        (r"^sayfa asagi$|^page down$", "pagedown"),
        (r"^sayfa yukari$|^page up$", "pageup"),
        (r"^(?:en (?:alta|asagiya|sona)|sayfanin (?:sonuna|altina)) (?:in|git)\w*$|^(?:scroll to|go to) (?:the )?bottom$", "ctrl+end"),
        (r"^(?:en (?:uste|basa|yukariya)|sayfanin (?:basina|ustune)) (?:cik|git|don)\w*$|^(?:scroll to|go to) (?:the )?top$", "ctrl+home"),
        (r"^adres cubugu\w*(?: (?:sec|odaklan|git)\w*)?$|^(?:focus |select )?(?:the )?address bar$", "ctrl+l"),
        (r"^sayfada ara\w*$|^find on (?:this )?page$", "ctrl+f"),
        (r"^son sekme\w*(?: (?:gec|git)\w*)?$|^(?:(?:go|switch) to (?:the )?)?last tab$", "ctrl+9"),
        (r"^uygulama degistir\w*$|^switch apps?$", "alt+tab"),
        (r"^satir basi(?:na)?(?: git\w*)?$|^start of (?:the )?line$", "home"),
        (r"^satir sonu(?:na)?(?: git\w*)?$|^end of (?:the )?line$", "end"),
        (r"^satir basina kadar sec\w*$|^select to (?:the )?start of (?:the )?line$", "shift+home"),
        (r"^satir sonuna kadar sec\w*$|^select to (?:the )?end of (?:the )?line$", "shift+end"),
        (r"^onceki kelimeyi sec\w*$|^select (?:the )?previous word$", "ctrl+shift+left"),
        (r"^sonraki kelimeyi sec\w*$|^select (?:the )?next word$", "ctrl+shift+right"),
        (r"^kalin(?: yap\w*)?$|^bold(?: (?:the )?(?:selection|selected text))?$", "ctrl+b"),
        (r"^italik(?: yap\w*)?$|^italicize(?: (?:the )?(?:selection|selected text))?$", "ctrl+i"),
        (r"^altini ciz\w*$|^underline(?: (?:the )?(?:selection|selected text))?$", "ctrl+u"),
    )
)
_TAB_NUM = (
    re.compile(r"^(?:(?:go|switch) to )?tab ([1-9])$"),
    re.compile(r"^sekme ([1-9])$"),
    re.compile(r"^([1-9])(?: inci| uncu| nci| ncu)? sekme\w*(?: (?:gec|git)\w*)?$"),
)
_DOUBLE_CLICK = re.compile(r"^cift tikla\w*$|^double[ -]?click$")
_RIGHT_CLICK = re.compile(r"^sag tikla\w*$|^right[ -]?click$")
_LABEL = re.compile(r"^\s*(?:(?:hey\s+)?(?:kitt|karr)[,\s]+)?(?:l[üu]tfen\s+|please\s+)?(?:etiket|label)[:\s]+(.+?)\s*$", re.I | re.S)
_POINT = (
    re.compile(r"^(.+?) (?:goster\w*|nerede)$"),
    re.compile(r"^point (?:to |at )?(?:the )?(.+)$"),
)
_SCROLL_AMT = (
    re.compile(r"^scroll (down|up) (\d+)$"),
    re.compile(r"^(\d+) tik (asagi|yukari)(?: kaydir\w*)?$"),
)
_SCROLL_SMALL = (
    re.compile(r"^scroll (down|up) a (?:bit|little)(?: more)?$"),
    re.compile(r"^(?:sayfayi )?biraz (asagi|yukari)(?: dogru)?(?: (?:kaydir|in|cik)\w*)?$"),
    re.compile(r"^(?:sayfayi )?(asagi|yukari) (?:dogru )?(?:kaydir|in|cik)\w* biraz$"),
)
_SCROLL = (
    re.compile(r"^(?:sayfayi )?(?:biraz )?(?:daha )?(asagi|yukari) (?:dogru )?(?:kaydir|in|cik)\w*(?: biraz)?$"),
    re.compile(r"^(?:biraz )?(?:daha )?(asagi|yukari)$"),
    re.compile(r"^scroll (down|up)(?: a (?:bit|little))?(?: more)?$"),
)
_CLICK = r"tikla(?:r|yin|yiver|yabilir)?"
_PUSH = r"bas(?:ar|in|iver|abilir)?"
_MORE = re.compile(r"^(?:biraz daha|bir tik daha|daha|devam|a bit more|a little more|more|scroll (?:a )?(?:bit|little) more|keep going)$")
_SHOW = re.compile(r"^(?:numaralari|numaralar|numara) goster\w*$|^show (?:the )?numbers$")
_GRID = re.compile(r"^(?:tum |butun )?pencereleri (?:esit )?(?:diz|izgara yap|yerlestir|bol)\w*$|^(?:tile|arrange) (?:all )?(?:the )?windows$")
_JOBS = re.compile(r"^(?:arka ?planda )?(?:neler|ne) (?:calisiyor|suruyor)$|^(?:is|isler)(?:in)? durumu$|^what(?: s| is) running$")
_HIDE = re.compile(r"^numara(?:lari|lar)? (?:gizle|kapat|kaldir)\w*$|^hide (?:the )?numbers$")
_TOOL_FIXED: tuple[tuple[re.Pattern[str], str, str], ...] = tuple(
    (re.compile(pattern), action, arg)
    for pattern, action, arg in (
        (r"^obs kaydi(?:ni)? baslat\w*$|^start obs recording$", "obs_record_start", ""),
        (r"^obs kaydi(?:ni)? durdur\w*$|^stop obs recording$", "obs_record_stop", ""),
        (r"^obs (?:son anlari|tekrari|klip) kaydet\w*$|^save obs replay$", "obs_replay_save", ""),
        (r"^obs durumu\w*$|^obs status$", "obs_status", ""),
        (r"^acik pr ?lar\w*$|^open prs?$|^list pull requests$", "gh_prs", ""),
        (r"^acik issue ?lar\w*$|^open issues?$", "gh_issues", ""),
        (r"^(?:github )?ci durumu\w*$|^github actions status$", "gh_runs", ""),
        (r"^okunmamis (?:mail|e ?posta)l[ae]r\w*$|^unread (?:emails?|mails?)$", "gmail_unread", ""),
        (r"^spotify(?: ?da)? ne caliyor$|^what(?: s| is) playing on spotify$", "spotify_now", ""),
        (r"^mcp sunuculari\w*$|^list mcp servers$", "mcp_servers", ""),
        (r"^tarayici sekmeleri\w*$|^list browser tabs$", "cdp_tabs", ""),
        (r"^harici gorevler\w*$|^list external tasks$", "tasks_external_list", ""),
    )
)
_PICK = (
    re.compile(rf"^(\w+?) ?(?:numara\w* )?(?:ya |ye |a |e )?(?:{_CLICK}|{_PUSH})$"),
    re.compile(r"^click (?:on )?(?:number )?(\w+)$"),
)
_PRESS = (
    re.compile(rf"^(.+?) (?:tusuna |tuslarina |tusa )?{_PUSH}$"),
    re.compile(r"^(?:press|hit) (?:the )?(.+?)(?: key| keys)?$"),
)
_UI_CLICK = (
    re.compile(rf"^(.+?) (?:{_CLICK}|{_PUSH})$"),
    re.compile(r"^click (?:on )?(?:the )?(.+)$"),
    re.compile(r"^press (?:the )?(.+?) (?:button|tab|link)$"),
)
_TYPE = re.compile(r"^\s*(?:(?:hey\s+)?(?:kitt|karr)[,\s]+)?(?:l[üu]tfen\s+|please\s+)?(?:[şs]unu\s+yaz\w*|type)[:\s]+(.+?)\s*$", re.I | re.S)


@dataclass(frozen=True)
class QuickMatch:
    steps: list[tuple[str, str]]
    fallback: bool = False


def normalize(text: str) -> str:
    cleaned = re.sub(r"[^\w\s+]", " ", fold(text or "").replace("’", " "))
    cleaned = " ".join(cleaned.split())
    cleaned = _LEAD.sub("", cleaned, count=1)
    return _TAIL.sub("", cleaned, count=1).strip()


def number_word(token: str) -> int:
    token = token.strip()
    if token.isdigit():
        value = int(token)
        return value if 1 <= value <= 99 else 0
    return _NUMBERS.get(token, 0)


def parse_keys(phrase: str) -> str:
    words = phrase.replace("+", " ").split()
    keys: list[str] = []
    i = 0
    while i < len(words):
        word = words[i]
        if word in _PARTICLES:
            i += 1
            continue
        if word == "page" and i + 1 < len(words) and words[i + 1] in ("up", "down"):
            keys.append("page" + words[i + 1])
            i += 2
            continue
        if word in ("geri", "back") and i + 1 < len(words) and words[i + 1] in ("silme", "silme tusu", "space"):
            keys.append("backspace")
            i += 2
            continue
        if word in _ARROWS:
            keys.append(_ARROWS[word])
            i += 1
            continue
        if word in _KEYS:
            keys.append(_KEYS[word])
        elif len(word) == 1 and word.isalnum() and keys and keys[-1] in ("ctrl", "shift", "alt", "win"):
            keys.append(word)
        elif len(word) in (2, 3) and word[0].isalnum() and word[1:] in ("e", "a", "ye", "ya") and keys and keys[-1] in ("ctrl", "shift", "alt", "win"):
            keys.append(word[0])
        else:
            return ""
        i += 1
    if not keys or len(keys) > 4:
        return ""
    mods = [k for k in keys if k in ("ctrl", "shift", "alt", "win")]
    rest = [k for k in keys if k not in mods]
    if len(rest) != 1 and not (len(rest) == 0 and len(mods) == 1):
        return ""
    return "+".join([*mods, *rest])


@dataclass
class QuickCommands:
    clock: Callable[[], float] = time.monotonic
    _last_scroll: tuple[float, str] | None = field(default=None, init=False)

    def match(self, text: str) -> QuickMatch | None:
        typed = _TYPE.match(text or "")
        if typed and typed.group(1).strip():
            body = typed.group(1).strip()
            body = body[:-1] if body.endswith(".") and not body.endswith("..") else body
            return QuickMatch([("type_text", body)])
        labeled = _LABEL.match(text or "")
        if labeled and labeled.group(1).strip():
            return QuickMatch([("screen_label", labeled.group(1).strip())])
        phrase = normalize(text)
        if not phrase or len(phrase) > 80:
            return None
        found = self._scroll(phrase)
        if found is not None:
            return found
        if _DOUBLE_CLICK.match(phrase):
            return QuickMatch([("mouse_double_click", "")])
        if _RIGHT_CLICK.match(phrase):
            return QuickMatch([("mouse_right_click", "")])
        for pattern in _TAB_NUM:
            hit = pattern.match(phrase)
            if hit:
                return QuickMatch([("key_combo", f"ctrl+{hit.group(1)}")])
        for pattern, combo in _FIXED:
            if pattern.match(phrase):
                return QuickMatch([("key_combo", combo)])
        if _SHOW.match(phrase):
            return QuickMatch([("badges_show", "")])
        if _GRID.match(phrase):
            return QuickMatch([("window_grid", "")])
        if _JOBS.match(phrase):
            return QuickMatch([("jobs_list", "")])
        for pattern, action, arg in _TOOL_FIXED:
            if pattern.match(phrase):
                return QuickMatch([(action, arg)])
        if _HIDE.match(phrase):
            return QuickMatch([("badges_hide", "")])
        for pattern in _PICK:
            hit = pattern.match(phrase)
            if hit and number_word(hit.group(1)):
                return QuickMatch([("badge_click", str(number_word(hit.group(1))))])
        for pattern in _PRESS:
            hit = pattern.match(phrase)
            if hit:
                combo = parse_keys(hit.group(1))
                if combo:
                    return QuickMatch([("key_combo", combo)])
        for pattern in _POINT:
            hit = pattern.match(phrase)
            if hit:
                target = hit.group(1).strip()
                if target and len(target) <= 60 and not number_word(target):
                    return QuickMatch([("ui_point", target)], fallback=True)
        for pattern in _UI_CLICK:
            hit = pattern.match(phrase)
            if hit:
                target = hit.group(1).strip()
                if target and len(target) <= 60 and not number_word(target):
                    return QuickMatch([("ui_click", target)], fallback=True)
        return None

    def _scroll(self, phrase: str) -> QuickMatch | None:
        if _MORE.match(phrase):
            last = self._last_scroll
            if last is None or self.clock() - last[0] > FOLLOW_UP_S:
                return None
            return QuickMatch([("scroll", last[1])])
        for pattern in _SCROLL_AMT:
            hit = pattern.match(phrase)
            if hit:
                g1, g2 = hit.group(1), hit.group(2)
                direction, count = (g1, int(g2)) if g2.isdigit() else (g2, int(g1))
                if 1 <= count <= 15:
                    return QuickMatch([("scroll", f"{'down' if direction in ('asagi', 'down') else 'up'} {count}")])
        for pattern in _SCROLL_SMALL:
            hit = pattern.match(phrase)
            if hit:
                word = hit.group(1)
                return QuickMatch([("scroll", f"{'down' if word in ('asagi', 'down') else 'up'} 1")])
        for pattern in _SCROLL:
            hit = pattern.match(phrase)
            if hit:
                word = hit.group(1)
                return QuickMatch([("scroll", "down" if word in ("asagi", "down") else "up")])
        return None

    def done(self, steps: list[tuple[str, str]], ok: bool) -> None:
        scroll = [arg for action, arg in steps if action == "scroll"]
        if ok and scroll:
            self._last_scroll = (self.clock(), scroll[-1])
        elif steps:
            self._last_scroll = None
