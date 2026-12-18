import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from kitt.brain.providers import AnthropicBrain, BrainDecision
from kitt.config import KittConfig
from kitt.core.app_api import PhotoshopTool, ResolveTool, cut_items, find_clip
from kitt.core.browser import BrowserTool, count_and_rest, video_ids
from kitt.core.file_tools import FileTools, pattern_of, split_pair
from kitt.core.i18n import language, set_language
from kitt.core.jobs import JobBoard
from kitt.core.media import MediaFinder, MediaTool, Segment, find_phrase, format_srt, parse_silences, parse_srt, said_yes, speech_ranges
from kitt.core.quick_commands import QuickCommands
from kitt.core.task_inbox import MAX_NOTES, TaskInbox, is_stop
from kitt.core.ui_tree import ComWorker
from kitt.core.windows import WindowControl, grid_rects, split_names
from tests.test_hard_flows import ScriptBrain, _orch
from tests.test_pc_control import FakeWindows, make_assistant


@pytest.fixture(autouse=True)
def _turkish():
    before = language()
    set_language("tr")
    yield
    set_language(before)


async def _settle(jobs, limit=400):
    for _ in range(limit):
        if not jobs.running():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("job did not finish")


class _Block(SimpleNamespace):
    pass


class FakeMessages:
    def __init__(self, responses, on_call=None):
        self.responses = responses
        self.calls = []
        self.on_call = on_call

    async def create(self, **kwargs):
        self.calls.append([dict(m) for m in kwargs["messages"]])
        if self.on_call is not None:
            self.on_call(len(self.calls))
        return self.responses.pop(0)


def _tool(tid, action, arg="x"):
    return _Block(stop_reason="tool_use", content=[_Block(type="tool_use", id=tid, name="run_action", input={"action": action, "arg": arg})])


def _final(text):
    return _Block(stop_reason="end_turn", content=[_Block(type="text", text=text)])


def _home(tmp_path):
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    (home / "Downloads" / "packs" / "deep").mkdir(parents=True)
    (home / "Downloads" / "packs" / "Teal.cube").write_text("lut")
    (home / "Downloads" / "packs" / "deep" / "Warm.CUBE").write_text("lut")
    (home / "Downloads" / "notes.txt").write_text("x")
    (home / "AppData" / "junk").mkdir(parents=True)
    (home / "AppData" / "junk" / "hidden.cube").write_text("x")
    return home


def test_inbox_takes_notes_only_while_busy_and_stops_on_word():
    stopped = []
    inbox = TaskInbox(on_stop=lambda: stopped.append(1))
    assert inbox.offer("bir de altyazı ekle") == ""
    with inbox.running():
        assert inbox.offer("bir de altyazı ekle") == "added"
        assert inbox.drain() == ["bir de altyazı ekle"]
        assert inbox.drain() == []
        for i in range(MAX_NOTES):
            inbox.offer(f"not {i}")
        assert inbox.offer("fazla") == "full"
        assert inbox.offer("Dur!") == "stop" and inbox.stopped and stopped == [1]
    assert inbox.drain() == []
    with inbox.running():
        assert not inbox.stopped
    assert is_stop("iptal et") and is_stop("stop") and not is_stop("durumu söyle bana lütfen")


@pytest.mark.asyncio
async def test_orchestrator_folds_mid_task_words_into_the_plan(tmp_path):
    brain = ScriptBrain()
    inbox = TaskInbox()
    orch = _orch(tmp_path, brain, task_inbox=inbox)
    with inbox.running():
        resp = await orch.handle_input("klipleri de siyah beyaz yap", origin="telegram")
        assert "Plana ekledim" in resp.spoken_text
        stop = await orch.handle_input("dur", origin="desktop")
        assert stop.spoken_text == "Durduruyorum."
    assert brain.calls == []
    assert inbox.drain() == []


@pytest.mark.asyncio
async def test_brain_runs_a_long_task_and_reads_added_notes():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))
    inbox = TaskInbox()
    brain.inbox = inbox
    ran = []

    async def runner(name, data):
        ran.append(data["action"])
        if len(ran) == 5:
            inbox.offer("sonunda render da al")
        return "ok: -"

    brain.tool_runner = runner
    steps = [_tool(f"t{i}", "file_find", str(i)) for i in range(32)]
    msgs = FakeMessages([*steps, _final('{"kind":"direct_reply","spoken_reply":"Bitti."}')])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("projeyi kur", "", "", [])
    assert decision.spoken_reply == "Bitti."
    assert len(ran) == 32
    added = [b for m in msgs.calls[6] for b in (m["content"] if isinstance(m["content"], list) else []) if isinstance(b, dict) and b.get("type") == "text"]
    assert added and "sonunda render da al" in added[0]["text"]
    assert not inbox.busy


@pytest.mark.asyncio
async def test_brain_stops_when_the_user_says_stop_mid_task():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))
    inbox = TaskInbox()
    brain.inbox = inbox
    brain.stop_check = lambda: inbox.stopped
    count = []

    async def runner(name, data):
        count.append(1)
        if len(count) == 3:
            inbox.offer("dur")
        return "ok: -"

    brain.tool_runner = runner
    msgs = FakeMessages([_tool(f"t{i}", "scroll", "down") for i in range(10)])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("hepsini yap", "", "", [])
    assert decision.spoken_reply == "Durdurdum." and len(count) == 3


@pytest.mark.asyncio
async def test_brain_gives_up_after_forty_rounds():
    brain = AnthropicBrain(KittConfig(api_model="claude-haiku-5-5", api_tools=True))

    async def runner(name, data):
        return "ok: -"

    brain.tool_runner = runner
    msgs = FakeMessages([_tool(f"t{i}", "scroll", "down") for i in range(60)])
    brain._client = SimpleNamespace(messages=msgs)
    decision = await brain.decide("sonsuz", "", "", [])
    assert "çok adım" in decision.spoken_reply and len(msgs.calls) == 41


def test_file_tools_stay_in_home_and_find_by_extension(tmp_path):
    home = _home(tmp_path)
    files = FileTools(home)
    assert pattern_of(".cube") == "*.cube" and pattern_of("rapor") == "*rapor*" and pattern_of("*.MOV") == "*.mov"
    assert split_pair("*.cube -> Masaüstü/LUTlar") == ("*.cube", "Masaüstü/LUTlar")
    assert files.resolve("Masaüstü/LUTlar") == home / "Desktop" / "LUTlar"
    assert files.resolve("projeler") == home / "Desktop" / "projeler"
    assert files.resolve("C:/Windows/System32") is None
    assert files.resolve("../../etc") is None
    ok, msg = files.run("folder_create", "Masaüstü/LUTlar")
    assert ok and (home / "Desktop" / "LUTlar").is_dir()
    assert not files.run("folder_create", str(tmp_path / "outside"))[0]
    ok, msg = files.run("file_find", "*.cube")
    assert ok and "2 dosya" in msg and "hidden" not in msg
    ok, msg = files.run("file_find", "*.cube | İndirilenler/packs/deep")
    assert ok and "1 dosya" in msg
    assert not files.run("file_find", "*.cube | yok_klasor")[0]


def test_file_tools_copy_and_move_without_overwriting(tmp_path):
    home = _home(tmp_path)
    files = FileTools(home)
    ok, msg = files.run("files_copy", "*.cube -> Masaüstü/LUTlar")
    assert ok and "2 dosyayı LUTlar klasörüne kopyaladım" in msg
    assert sorted(p.name for p in (home / "Desktop" / "LUTlar").iterdir()) == ["Teal.cube", "Warm.CUBE"]
    ok, msg = files.run("files_copy", "*.cube -> Masaüstü/LUTlar")
    assert "0 dosyayı" in msg and "zaten vardı" in msg
    files.run("file_find", "notes")
    assert files.describe("files_move", "son -> Belgeler/Arşiv") == "1 dosyayı Belgeler/Arşiv klasörüne taşımak"
    ok, msg = files.run("files_move", "son -> Belgeler/Arşiv")
    assert ok and (home / "Documents" / "Arşiv" / "notes.txt").exists()
    assert not (home / "Downloads" / "notes.txt").exists()
    assert not files.run("files_move", "yokdosya -> Belgeler")[0]


@pytest.mark.asyncio
async def test_moving_files_asks_unless_the_user_said_it(tmp_path):
    home = _home(tmp_path)
    asst, _, _, _ = make_assistant(tmp_path)
    asst.add_tool(FileTools(home))
    asst._approval = lambda: "important"
    ok, msg = await asst.run("files_move", "*.txt -> Belgeler")
    assert "Emin misin" in msg and (home / "Downloads" / "notes.txt").exists()
    await asst.confirm.resolve("evet")
    assert (home / "Documents" / "notes.txt").exists()
    ok, msg = await asst.run_sequence([("files_copy", "*.cube -> Masaüstü/L"), ("folder_create", "Masaüstü/Yeni")], user_words=True)
    assert ok and "kopyaladım" in msg and (home / "Desktop" / "Yeni").is_dir()
    asst._approval = lambda: "every"
    ok, msg = await asst.run("file_find", "*.cube")
    assert "Emin misin" not in msg


def test_window_grid_and_pair():
    fake = FakeWindows()
    windows = WindowControl(fake)
    assert grid_rects((0, 0, 1920, 1040), 2) == [(0, 0, 960, 1040), (960, 0, 960, 1040)]
    assert grid_rects((0, 0, 1920, 1080), 3)[2] == (0, 540, 1920, 540)
    assert split_names("chrome, spotify ve code") == ["chrome", "spotify", "code"]
    ok, msg = windows.run("window_grid", "")
    moves = [c for c in fake.calls if c[0] == "move"]
    assert ok and "3 pencere" in msg and len(moves) == 3
    fake.calls.clear()
    ok, _ = windows.run("window_grid", "spotify, chrome")
    assert [c[1] for c in fake.calls if c[0] == "move"] == [2, 1]
    assert not windows.run("window_grid", "spotify, photoshop")[0]
    fake.calls.clear()
    ok, _ = windows.run("window_pair", "code | chrome")
    assert ok and [c for c in fake.calls if c[0] == "move"] == [("move", 3, 0, 0, 960, 1040), ("move", 1, 960, 0, 960, 1040)]
    assert not windows.run("window_pair", "chrome")[0]


def test_browser_tabs_and_youtube():
    opened = []
    page = '{"videoId":"aaaaaaaaaaa"} {"videoId":"aaaaaaaaaaa"} {"videoId":"bbbbbbbbbbb"} {"videoId":"ccccccccccc"}'
    browser = BrowserTool(opened.append, fetch=lambda url: page)
    assert video_ids(page, 2) == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert count_and_rest("lofi | 3") == (3, "lofi") and count_and_rest("50 | lofi") == (10, "lofi")
    assert browser.run("tabs_open", "3 | https://example.com") == (True, "3 sekme açıldı.")
    assert opened == ["https://example.com"] * 3
    assert not browser.run("tabs_open", "file:///c:/x")[0]
    opened.clear()
    ok, msg = browser.run("youtube_play", "kedi videoları | 3")
    assert ok and opened == [f"https://www.youtube.com/watch?v={v * 11}" for v in "abc"]
    opened.clear()
    browser.run("youtube_search", "davinci lut")
    assert opened == ["https://www.youtube.com/results?search_query=davinci+lut"]
    empty = BrowserTool(opened.append, fetch=lambda url: "")
    assert not empty.run("youtube_play", "hiç")[0]


@pytest.mark.asyncio
async def test_job_board_tracks_progress_cancel_and_notice():
    notices = []

    async def notify(text):
        notices.append(text)

    jobs = JobBoard(on_done=notify)
    gate = asyncio.Event()

    async def slow(progress):
        progress("%10")
        await gate.wait()
        return True, "Dosya hazır."

    async def forever(progress):
        await asyncio.sleep(30)
        return True, ""

    rec = jobs.start("Render", slow)
    await asyncio.sleep(0)
    assert rec.status == "running" and rec.last_line == "%10"
    ok, msg = await jobs.run("jobs_list", "")
    assert "Render (%10)" in msg
    long = jobs.start("Uzun iş", forever)
    await asyncio.sleep(0)
    ok, msg = await jobs.run("job_cancel", "uzun")
    assert ok and "Uzun iş" in msg
    gate.set()
    await _settle(jobs)
    assert rec.status == "done" and long.status == "cancelled"
    assert "Render bitti. Dosya hazır." in notices
    assert (await jobs.run("jobs_list", ""))[1] == "Arka planda çalışan iş yok."


def test_media_helpers():
    log = "x\n[silencedetect] silence_start: 1.5\n[silencedetect] silence_end: 3.0 | d\nsilence_start: 8.0\n"
    silences = parse_silences(log)
    assert silences == [(1.5, 3.0), (8.0, float("inf"))]
    assert speech_ranges(silences, 10.0, pad=0.1) == [(0.0, 1.6), (2.9, 8.1)]
    assert speech_ranges([], 5.0) == [(0.0, 5.0)]
    segs = [Segment(0.0, 2.0, "Merhaba arkadaşlar"), Segment(2.0, 5.5, "Bugün İstanbul'da çekim yapıyoruz")]
    back = parse_srt(format_srt(segs))
    assert back == segs
    assert find_phrase(back, "istanbulda cekim").start == 2.0
    assert find_phrase(back, "bugün istanbul'da çekim") is not None
    assert find_phrase(back, "uzay gemisi") is None
    assert said_yes("Evet, bir köpek var.") and not said_yes("Hayır.")


@pytest.mark.asyncio
async def test_media_find_and_transcribe_run_in_background(tmp_path):
    home = _home(tmp_path)
    clips = home / "Videos" / "çekim"
    clips.mkdir(parents=True)
    for name in ("a.mp4", "b.mov", "c.mp4", "not.txt"):
        (clips / name).write_text("x")
    asked = []

    async def describe(path, question):
        asked.append(question)
        return "evet" if path.endswith("f1.jpg") else "hayır"

    finder = MediaFinder(describe, duration=lambda p: 9.0, frame=lambda p, at, out: out)
    files = FileTools(home)
    jobs = JobBoard()
    tool = MediaTool(files, jobs, finder, segments=lambda p: [Segment(0, 1, "selam")])
    ok, msg = await tool.run("media_find", "Videolar/çekim | köpek")
    assert ok and "3 klibe" in msg
    await _settle(jobs)
    assert jobs.records()[-1].output == "1 klip buldum: b.mov."
    assert files.last == [clips / "b.mov"] and "köpek" in asked[0]
    ok, msg = await tool.run("media_transcribe", "Videolar/çekim/a.mp4")
    await _settle(jobs)
    assert (clips / "a.srt").read_text("utf-8").startswith("1\n00:00:00,000 --> 00:00:01,000\nselam")
    assert not (await tool.run("media_transcribe", "Videolar/çekim/a.mp4"))[0]


class Clip:
    def __init__(self, name, path="", frames=100):
        self.name, self.path, self.frames = name, path, frames

    def GetName(self):
        return self.name

    def GetClipProperty(self, key):
        return {"File Path": self.path, "Frames": str(self.frames)}.get(key, "")


class Folder:
    def __init__(self, clips, subs=()):
        self.clips, self.subs = list(clips), list(subs)

    def GetClipList(self):
        return self.clips

    def GetSubFolderList(self):
        return self.subs


class Item:
    def __init__(self, source=None, start=1000, offset=0):
        self.source, self.start, self.offset, self.luts = source, start, offset, []

    def SetLUT(self, node, path):
        self.luts.append((node, path))
        return True

    def GetStart(self):
        return self.start

    def GetLeftOffset(self):
        return self.offset

    def GetMediaPoolItem(self):
        return self.source


class Pool:
    def __init__(self, root):
        self.root, self.log = root, []

    def GetRootFolder(self):
        return self.root

    def GetCurrentFolder(self):
        return self.root

    def ImportMedia(self, paths):
        self.log.append(("import", paths))
        return [Clip(Path(p).name) for p in paths]

    def CreateTimelineFromClips(self, name, clips):
        self.log.append(("timeline", name, len(clips)))
        return True

    def CreateEmptyTimeline(self, name):
        self.log.append(("empty", name))
        return True

    def AppendToTimeline(self, items):
        self.log.append(("append", items))
        return [object()]


class Project:
    def __init__(self, pool, items):
        self.pool, self.items, self.renders, self.tracks = pool, items, [], 1
        self.statuses = [{"JobStatus": "Rendering", "CompletionPercentage": 40}, {"JobStatus": "Complete", "CompletionPercentage": 100}]

    def GetMediaPool(self):
        return self.pool

    def GetCurrentTimeline(self):
        return SimpleNamespace(
            GetItemListInTrack=lambda kind, n: self.items,
            GetTrackCount=lambda kind: self.tracks,
            AddTrack=lambda kind: self.renders.append(("track", kind)) or True,
        )

    def GetSetting(self, key):
        return "25"

    def LoadRenderPreset(self, name):
        return name == "YouTube 1080p"

    def SetRenderSettings(self, settings):
        self.renders.append(settings)

    def AddRenderJob(self):
        return "job1"

    def StartRendering(self, jobs):
        self.renders.append(("start", jobs))

    def GetRenderJobStatus(self, job):
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]


def _resolve(tmp_path):
    home = _home(tmp_path)
    talk = Clip("Röportaj", str(home / "talk.mov"))
    broll = Clip("Köprü", str(home / "broll.mov"), frames=75)
    pool = Pool(Folder([talk], [Folder([broll])]))
    project = Project(pool, [Item(talk, start=1000, offset=50), Item(talk)])
    app = SimpleNamespace(GetProjectManager=lambda: SimpleNamespace(GetCurrentProject=lambda: project))
    files = FileTools(home)
    jobs = JobBoard()
    segments = [Segment(0.0, 4.0, "Merhaba"), Segment(12.0, 15.0, "Şimdi köprüye geçiyoruz")]

    async def tick(_):
        await asyncio.sleep(0)

    tool = ResolveTool(
        files, jobs, connect=lambda: app, worker=ComWorker(name="t-resolve"),
        segments=lambda p: segments, silences=lambda p: [(4.0, 12.0)], duration=lambda p: 15.0, sleep=tick,
    )
    return tool, project, pool, jobs, home, broll


@pytest.mark.asyncio
async def test_resolve_import_timeline_lut_and_render(tmp_path):
    tool, project, pool, jobs, home, _ = _resolve(tmp_path)
    ok, msg = await tool.run("resolve_import", "*.cube")
    assert ok and "2 dosya" in msg and len(pool.log[0][1]) == 2
    ok, msg = await tool.run("resolve_timeline", "Vlog")
    assert ok and pool.log[-1] == ("timeline", "Vlog", 1)
    ok, msg = await tool.run("resolve_lut", "Teal")
    assert ok and "2/2" in msg and project.items[0].luts[0][1].endswith("Teal.cube")
    assert not (await tool.run("resolve_lut", "Yok"))[0]
    assert not (await tool.run("resolve_render", "Olmayan ayar"))[0]
    ok, msg = await tool.run("resolve_render", "YouTube 1080p | Videolar/Çıkış")
    assert ok and "arka planda" in msg and (home / "Videos" / "Çıkış").is_dir()
    await _settle(jobs)
    assert jobs.records()[-1].status == "done" and jobs.records()[-1].last_line == "%100"
    assert project.renders[0] == {"TargetDir": str(home / "Videos" / "Çıkış")}


@pytest.mark.asyncio
async def test_resolve_cuts_silence_and_places_clip_at_sentence(tmp_path):
    tool, project, pool, jobs, home, broll = _resolve(tmp_path)
    assert find_clip(pool.root.clips + pool.root.subs[0].clips, "köprü") is broll
    assert cut_items(broll, [(0.0, 1.0)], 25.0) == [{"mediaPoolItem": broll, "startFrame": 0, "endFrame": 24}]
    ok, msg = await tool.run("resolve_cut_silence", "röportaj")
    assert ok
    await _settle(jobs)
    empty, append = pool.log[-2], pool.log[-1]
    assert empty == ("empty", "Röportaj kesik")
    assert [(i["startFrame"], i["endFrame"]) for i in append[1]] == [(0, 102), (297, 374)]
    assert "8 saniye" in jobs.records()[-1].output
    ok, msg = await tool.run("resolve_place", "köprü | köprüye geçiyoruz")
    assert ok
    await _settle(jobs)
    placed = pool.log[-1][1][0]
    assert placed["trackIndex"] == 2 and placed["recordFrame"] == 1000 + 300 - 50 and placed["endFrame"] == 74
    assert ("track", "video") in project.renders
    assert "00:12" in jobs.records()[-1].output
    await tool.run("resolve_place", "köprü | uzay gemisi")
    await _settle(jobs)
    assert jobs.records()[-1].status == "error"
    assert not (await tool.run("resolve_place", "yokklip | merhaba"))[0]


@pytest.mark.asyncio
async def test_resolve_reports_when_it_cannot_connect(tmp_path):
    from kitt.core.app_api import AppMissing

    def fail():
        raise AppMissing("resolve")

    tool = ResolveTool(FileTools(_home(tmp_path)), JobBoard(), connect=fail, worker=ComWorker(name="t-miss"))
    ok, msg = await tool.run("resolve_timeline", "")
    assert not ok and "harici betik" in msg


class FakeDoc:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def SaveAs(self, path, opts, copy):
        Path(path).write_text("img")
        self.log.append(("save", Path(path).name, opts))

    def Close(self, mode):
        self.log.append(("close", self.name, mode))


class FakePs:
    def __init__(self):
        self.log = []
        self.ActiveDocument = None

    def Open(self, path):
        self.ActiveDocument = FakeDoc(self.log, Path(path).name)
        self.log.append(("open", Path(path).name))
        return self.ActiveDocument

    def DoAction(self, action, group):
        self.log.append(("action", group, action))


@pytest.mark.asyncio
async def test_photoshop_open_action_export_and_batch(tmp_path):
    home = _home(tmp_path)
    shots = home / "Pictures" / "set"
    shots.mkdir(parents=True)
    for name in ("1.jpg", "2.png", "x.txt"):
        (shots / name).write_text("x")
    ps = FakePs()
    jobs = JobBoard()
    tool = PhotoshopTool(FileTools(home), jobs, connect=lambda: ps, worker=ComWorker(name="t-ps"), options=lambda kind: kind)
    assert (await tool.run("ps_open", "Resimler/set/1.jpg"))[0]
    assert (await tool.run("ps_action", "Benim | Sinematik"))[0] and ps.log[-1] == ("action", "Benim", "Sinematik")
    assert not (await tool.run("ps_action", "Sinematik"))[0]
    ok, msg = await tool.run("ps_export", "Masaüstü/son.png")
    assert ok and ps.log[-1] == ("save", "son.png", "png")
    assert not (await tool.run("ps_export", "Masaüstü/son.png"))[0]
    assert not (await tool.run("ps_export", "Masaüstü/son.gif"))[0]
    ok, msg = await tool.run("ps_batch", "Resimler/set | Benim | Sinematik | Resimler/çıktı")
    assert ok and "2 resme" in msg
    await _settle(jobs)
    assert sorted(p.name for p in (home / "Pictures" / "çıktı").iterdir()) == ["1.jpg", "2.jpg"]
    assert [e for e in ps.log if e[0] == "close"] == [("close", "1.jpg", 2), ("close", "2.png", 2)]


def test_quick_commands_for_grid_and_jobs():
    quick = QuickCommands()
    assert quick.match("pencereleri diz").steps == [("window_grid", "")]
    assert quick.match("arka planda ne çalışıyor").steps == [("jobs_list", "")]


@pytest.mark.asyncio
async def test_video_style_chain_runs_through_the_assistant(tmp_path):
    home = _home(tmp_path)
    tool, project, pool, jobs, _, _ = _resolve(tmp_path / "r")
    opened = []
    asst, _, _, _ = make_assistant(tmp_path)
    files = FileTools(home)
    tool._files = files
    for extra in (files, jobs, tool, BrowserTool(opened.append, fetch=lambda url: '"videoId":"zzzzzzzzzzz"')):
        asst.add_tool(extra)
    asst._approval = lambda: "important"
    ok, msg = await asst.run_sequence([
        ("folder_create", "Masaüstü/Proje"),
        ("files_copy", "*.cube -> Masaüstü/Proje"),
        ("resolve_import", "Masaüstü/Proje"),
        ("resolve_timeline", "Proje"),
        ("resolve_lut", "Teal"),
        ("resolve_render", ""),
        ("youtube_play", "lofi | 1"),
    ], user_words=True)
    assert ok, msg
    assert "Render başladı" in msg and opened == ["https://www.youtube.com/watch?v=zzzzzzzzzzz"]
    await _settle(jobs)
    assert [e[0] for e in pool.log] == ["import", "timeline"]
    assert jobs.records()[-1].status == "done"


@pytest.mark.asyncio
async def test_brain_decision_with_new_actions_runs_as_steps(tmp_path):
    home = _home(tmp_path)
    asst, _, _, _ = make_assistant(tmp_path)
    asst.add_tool(FileTools(home))
    asst._approval = lambda: "important"
    brain = ScriptBrain({"lutları topla": BrainDecision(
        kind="system", spoken_reply="Topladım.",
        steps=[("folder_create", "Masaüstü/LUT"), ("files_copy", "*.cube -> Masaüstü/LUT")],
    )})
    orch = _orch(tmp_path, brain, on_system_action=asst.runner, on_steps=asst.run_sequence)
    await orch.handle_input("lutları topla", origin="telegram")
    assert sorted(p.name for p in (home / "Desktop" / "LUT").iterdir()) == ["Teal.cube", "Warm.CUBE"]
