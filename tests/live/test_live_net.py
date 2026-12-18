import re

import pytest

from kitt.core.browser import BrowserTool, fetch_page, search_url, video_ids
from tests.live.live_kit import LIVE, online

pytestmark = pytest.mark.skipif(not (LIVE and online()), reason="ağ testleri yalnız KITT_LIVE=1 ile ve ağ açıkken çalışır")


def test_youtube_search_page_still_yields_video_ids():
    html = fetch_page(search_url("lofi hip hop"))
    ids = video_ids(html, 5)
    assert len(ids) >= 3, "YouTube sayfa yapısı değişmiş olabilir"
    assert all(re.fullmatch(r"[\w-]{11}", v) for v in ids)


def test_youtube_play_opens_watch_links_without_a_browser():
    opened = []
    ok, msg = BrowserTool(opened.append).run("youtube_play", "davinci resolve tutorial | 2")
    assert ok, msg
    assert len(opened) == 2 and all(u.startswith("https://www.youtube.com/watch?v=") for u in opened)
