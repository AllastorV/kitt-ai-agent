from __future__ import annotations

import re
import urllib.request
from typing import Callable
from urllib.parse import quote_plus, urlparse

from kitt.core.file_tools import split_pair
from kitt.core.i18n import t

BROWSER_ACTIONS = frozenset({"tabs_open", "youtube_search", "youtube_play"})
MAX_TABS = 10
_VIDEO_ID = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def fetch_page(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _AGENT, "Accept-Language": "tr,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read(2_000_000).decode("utf-8", "replace")


def search_url(query: str) -> str:
    return "https://www.youtube.com/results?search_query=" + quote_plus(query)


def video_ids(html: str, limit: int) -> list[str]:
    out: list[str] = []
    for vid in _VIDEO_ID.findall(html):
        if vid not in out:
            out.append(vid)
        if len(out) >= limit:
            break
    return out


def count_and_rest(arg: str, default: int = 1) -> tuple[int, str]:
    left, right = split_pair(arg)
    for count, rest in ((left, right), (right, left)):
        if count.isdigit():
            return max(1, min(int(count), MAX_TABS)), rest
    return default, arg.strip()


class BrowserTool:
    def __init__(self, open_target: Callable[[str], None], fetch: Callable[[str], str] = fetch_page) -> None:
        self._open = open_target
        self._fetch = fetch

    @property
    def actions(self) -> frozenset[str]:
        return BROWSER_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "tabs_open":
            urls = [u.strip() for u in arg.replace("|", ";").split(";") if u.strip()]
            if len(urls) == 2 and urls[0].isdigit():
                urls = [urls[1]] * max(1, min(int(urls[0]), MAX_TABS))
            if not urls:
                urls = ["https://www.google.com"]
            urls = urls[:MAX_TABS]
            if any(urlparse(u).scheme not in ("http", "https") for u in urls):
                return False, t("Yalnız http ya da https adresi açabilirim.")
            for url in urls:
                self._open(url)
            return True, t("{n} sekme açıldı.", n=len(urls))
        count, query = count_and_rest(arg)
        if not query:
            return False, t("YouTube'da ne arayayım?")
        if action == "youtube_search":
            self._open(search_url(query))
            return True, ""
        ids = video_ids(self._fetch(search_url(query)), count)
        if not ids:
            self._open(search_url(query))
            return False, t("Video bulamadım, arama sayfasını açtım.")
        for vid in ids:
            self._open(f"https://www.youtube.com/watch?v={vid}")
        return True, t("{n} video açıldı.", n=len(ids))
