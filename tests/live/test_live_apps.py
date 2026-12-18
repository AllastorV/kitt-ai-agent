import asyncio
import os
import time
from types import SimpleNamespace

import pytest

from kitt.core.app_api import AppMissing, PhotoshopTool, ResolveTool, connect_photoshop, connect_resolve
from kitt.core.file_tools import FileTools
from kitt.core.jobs import JobBoard
from kitt.core.media import Segment
from tests.live.live_kit import make_clip, only_live, want

pytestmark = only_live()

RENDER_LIMIT_S = 600


async def _finish(jobs, limit):
    end = time.monotonic() + limit
    while jobs.running() and time.monotonic() < end:
        await asyncio.sleep(0.5)
    return jobs.records()[-1]


@pytest.fixture
def resolve_project(media_home):
    if not want("resolve"):
        pytest.skip("Resolve testi kapalı, --resolve ile aç")
    try:
        app = connect_resolve()
    except AppMissing:
        pytest.fail("Resolve'a bağlanılamadı: Resolve açık mı, Tercihler > Sistem > Genel > Harici betik kullanımı Yerel mi?")
    manager = app.GetProjectManager()
    before = manager.GetCurrentProject()
    before_name = before.GetName() if before is not None else ""
    if before is not None:
        manager.SaveProject()
    name = f"KITT_Test_{int(time.time())}"
    project = manager.CreateProject(name)
    assert project is not None, "test projesi açılamadı"
    yield SimpleNamespace(app=app, manager=manager, project=project, name=name)
    manager.SaveProject()
    if before_name:
        manager.LoadProject(before_name)
    manager.DeleteProject(name)


@pytest.mark.asyncio
async def test_resolve_full_chain(resolve_project, media_home):
    videos = media_home / "Videos"
    make_clip(videos / "röportaj.mp4")
    make_clip(videos / "köprü.mp4", seconds=3.0, quiet=(9.0, 9.5), color="smptebars")
    (media_home / "Downloads" / "Teal.cube").write_text(
        "LUT_3D_SIZE 2\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n", encoding="utf-8"

    )
    jobs = JobBoard()
    segments = [Segment(0.0, 2.0, "Merhaba"), Segment(5.0, 7.0, "Şimdi köprüye geçiyoruz")]
    tool = ResolveTool(FileTools(media_home), jobs, segments=lambda p: segments)
    ok, msg = await tool.run("resolve_import", "Videolar")
    assert ok and "2 dosya" in msg, msg
    ok, msg = await tool.run("resolve_timeline", "KITT Test")
    assert ok, msg
    ok, msg = await tool.run("resolve_lut", "Teal")
    assert ok, msg
    ok, msg = await tool.run("resolve_cut_silence", "röportaj")
    assert ok, msg
    record = await _finish(jobs, 120)
    assert record.status == "done", record.output
    timeline = resolve_project.project.GetCurrentTimeline()
    assert "kesik" in timeline.GetName()
    assert len(timeline.GetItemListInTrack("video", 1) or []) == 2
    ok, msg = await tool.run("resolve_place", "köprü | köprüye geçiyoruz")
    assert ok, msg
    record = await _finish(jobs, 120)
    assert record.status == "done", record.output
    assert len(timeline.GetItemListInTrack("video", 2) or []) == 1
    ok, msg = await tool.run("resolve_render", " | Videolar/Çıkış")
    assert ok, msg
    record = await _finish(jobs, RENDER_LIMIT_S)
    assert record.status == "done", record.output
    assert any((videos / "Çıkış").iterdir()), "render dosyası yok"


@pytest.fixture
def photoshop():
    if not want("photoshop"):
        pytest.skip("Photoshop testi kapalı, --photoshop ile aç")
    try:
        app = connect_photoshop()
    except AppMissing:
        pytest.fail("Photoshop'a bağlanılamadı: Photoshop kurulu mu, comtypes yüklü mü?")
    count = app.Documents.Count
    yield app
    while app.Documents.Count > count:
        app.ActiveDocument.Close(2)


@pytest.mark.asyncio
async def test_photoshop_open_export_and_batch(photoshop, media_home):
    from PIL import Image

    shots = media_home / "Pictures" / "çekim"
    shots.mkdir()
    for i, color in enumerate(((200, 40, 40), (40, 200, 40))):
        Image.new("RGB", (320, 200), color).save(shots / f"kare_{i}.png")
    jobs = JobBoard()
    tool = PhotoshopTool(FileTools(media_home), jobs)
    ok, msg = await tool.run("ps_open", "Resimler/çekim/kare_0.png")
    assert ok, msg
    ok, msg = await tool.run("ps_export", "Masaüstü/çıktı.jpg")
    assert ok and (media_home / "Desktop" / "çıktı.jpg").stat().st_size > 0, msg
    assert not (await tool.run("ps_export", "Masaüstü/çıktı.jpg"))[0]
    photoshop.ActiveDocument.Close(2)
    action = os.environ.get("KITT_PS_ACTION", "")
    if "|" not in action:
        pytest.skip("toplu işlem için KITT_PS_ACTION=\"Set | Eylem\" ver")
    ok, msg = await tool.run("ps_batch", f"Resimler/çekim | {action} | Resimler/sonuç")
    assert ok, msg
    record = await _finish(jobs, 180)
    assert record.status == "done", record.output
    assert len(list((media_home / "Pictures" / "sonuç").iterdir())) == 2
