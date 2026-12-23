from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

from kitt.core.file_tools import FileTools, split_pair
from kitt.core.i18n import t
from kitt.core.jobs import JobBoard
from kitt.core.media import Segment, detect_silences, find_phrase, probe_duration, speech_ranges
from kitt.core.ui_tree import ComWorker, com_init
from kitt.core.windows import fold

RESOLVE_ACTIONS = frozenset({"resolve_import", "resolve_timeline", "resolve_lut", "resolve_render", "resolve_cut_silence", "resolve_place"})
PHOTOSHOP_ACTIONS = frozenset({"ps_open", "ps_action", "ps_export", "ps_batch"})
API_TIMEOUT_S = 120.0
RENDER_POLL_S = 2.0
RENDER_DONE = frozenset({"complete", "failed", "cancelled"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff", ".psd", ".webp", ".cr2", ".cr3", ".nef", ".arw", ".dng"})
_PS_DONT_SAVE = 2


class AppMissing(RuntimeError):
    pass


def connect_resolve(configured: str = "") -> Any:
    if sys.platform != "win32":
        raise AppMissing("resolve")
    program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    modules = Path(program_data) / "Blackmagic Design" / "DaVinci Resolve" / "Support" / "Developer" / "Scripting" / "Modules"
    lib = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Blackmagic Design" / "DaVinci Resolve" / "fusionscript.dll"
    os.environ.setdefault("RESOLVE_SCRIPT_API", str(modules.parent))
    custom = Path(configured).parent / "fusionscript.dll" if configured else None
    if custom is not None and custom.is_file():
        os.environ["RESOLVE_SCRIPT_LIB"] = str(custom)
    os.environ.setdefault("RESOLVE_SCRIPT_LIB", str(lib))
    if str(modules) not in sys.path:
        sys.path.append(str(modules))
    try:
        import DaVinciResolveScript
    except ImportError as exc:
        raise AppMissing("resolve") from exc
    resolve = DaVinciResolveScript.scriptapp("Resolve")
    if resolve is None:
        raise AppMissing("resolve")
    return resolve


def connect_photoshop() -> Any:
    try:
        import comtypes.client
    except ImportError as exc:
        raise AppMissing("photoshop") from exc
    try:
        return comtypes.client.CreateObject("Photoshop.Application")
    except Exception as exc:
        raise AppMissing("photoshop") from exc


def _clips(folder: Any) -> list[Any]:
    out = list(folder.GetClipList() or [])
    for sub in folder.GetSubFolderList() or []:
        out.extend(_clips(sub))
    return out


def find_clip(clips: list[Any], name: str) -> Any | None:
    want = fold(name)
    if not want:
        return clips[0] if clips else None
    for clip in clips:
        if fold(clip.GetName()) == want:
            return clip
    for clip in clips:
        if want in fold(clip.GetName()):
            return clip
    return None


def fps_of(project: Any) -> float:
    try:
        return float(project.GetSetting("timelineFrameRate") or 25)
    except (TypeError, ValueError):
        return 25.0


def cut_items(clip: Any, ranges: list[tuple[float, float]], fps: float) -> list[dict]:
    return [
        {"mediaPoolItem": clip, "startFrame": int(round(a * fps)), "endFrame": max(int(round(a * fps)), int(round(b * fps)) - 1)}
        for a, b in ranges
    ]


class ResolveTool:
    def __init__(
        self,
        files: FileTools,
        jobs: JobBoard,
        connect: Callable[[], Any] = connect_resolve,
        worker: ComWorker | None = None,
        segments: Callable[[Path], list[Segment]] | None = None,
        silences: Callable[[Path], list[tuple[float, float]]] = detect_silences,
        duration: Callable[[Path], float] = probe_duration,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._files = files
        self._jobs = jobs
        self._connect = connect
        self._worker = worker or ComWorker(name="kitt-resolve")
        self._segments = segments
        self._silences = silences
        self._duration = duration
        self._sleep = sleep
        self._app: Any = None

    @property
    def actions(self) -> frozenset[str]:
        return RESOLVE_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    def _manager(self) -> Any:
        if self._app is not None:
            try:
                manager = self._app.GetProjectManager()
                if manager is not None:
                    return manager
            except Exception:
                pass
        self._app = self._connect()
        return self._app.GetProjectManager()

    def _project(self) -> Any:
        project = self._manager().GetCurrentProject()
        if project is None:
            raise AppMissing("project")
        return project

    async def _call(self, fn: Callable[[Any], Any]) -> Any:
        return await self._worker.call(lambda: fn(self._project()), timeout=API_TIMEOUT_S)

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        try:
            return await getattr(self, "_" + action.removeprefix("resolve_"))(arg.strip())
        except AppMissing as exc:
            if exc.args and exc.args[0] == "project":
                return False, t("DaVinci Resolve'da açık proje yok.")
            return False, t("DaVinci Resolve'a bağlanamadım. Resolve açık mı ve Tercihler > Genel'de harici betik Yerel mi?")

    def _paths(self, arg: str) -> list[Path]:
        out: list[Path] = []
        if fold(arg) in ("son", "bunlar", "last", "these"):
            return list(self._files.last)
        for part in [p.strip() for p in arg.split(";") if p.strip()]:
            path = self._files.resolve(part)
            if path is not None and path.is_dir():
                out.extend(sorted(p for p in path.iterdir() if p.is_file()))
            elif path is not None and path.is_file():
                out.append(path)
            else:
                out.extend(self._files.find(part))
        return out

    async def _import(self, arg: str) -> tuple[bool, str]:
        paths = await asyncio.to_thread(self._paths, arg)
        if not paths:
            return False, t("İçe alınacak dosya bulamadım.")
        added = await self._call(lambda p: p.GetMediaPool().ImportMedia([str(x) for x in paths]) or [])
        return bool(added), t("{n} dosya medya havuzuna eklendi.", n=len(added))

    async def _timeline(self, arg: str) -> tuple[bool, str]:
        name = arg or "KITT"

        def make(project: Any) -> int:
            pool = project.GetMediaPool()
            clips = list(pool.GetCurrentFolder().GetClipList() or [])
            if not clips:
                return 0
            return len(clips) if pool.CreateTimelineFromClips(name, clips) else -1

        count = await self._call(make)
        if count == 0:
            return False, t("Medya havuzunun açık klasöründe klip yok.")
        if count < 0:
            return False, t("Zaman çizelgesini oluşturamadım.")
        return True, t("{name} zaman çizelgesi {n} klip ile hazır.", name=name, n=count)

    def _lut_path(self, arg: str) -> Path | None:
        path = self._files.resolve(arg)
        if path is not None and path.is_file():
            return path
        name = arg if arg.lower().endswith(".cube") else arg + "*.cube"
        hits = self._files.find(name)
        return hits[0] if hits else None

    async def _lut(self, arg: str) -> tuple[bool, str]:
        lut = await asyncio.to_thread(self._lut_path, arg)
        if lut is None:
            return False, t("{name} adlı LUT bulamadım.", name=arg)

        def apply(project: Any) -> tuple[int, int]:
            timeline = project.GetCurrentTimeline()
            if timeline is None:
                return -1, 0
            items = list(timeline.GetItemListInTrack("video", 1) or [])
            return len(items), sum(1 for item in items if item.SetLUT(1, str(lut)))

        total, done = await self._call(apply)
        if total < 0:
            return False, t("Açık zaman çizelgesi yok.")
        return done > 0, t("{lut} LUT'u {done}/{total} klibe uygulandı.", lut=lut.stem, done=done, total=total)

    async def _render(self, arg: str) -> tuple[bool, str]:
        preset, folder = split_pair(arg)
        target = self._files.resolve(folder) if folder else None
        if folder and target is None:
            return False, t("Çıkış klasörünü yalnız kullanıcı klasörünün içinde seçebilirim.")
        if target is not None:
            target.mkdir(parents=True, exist_ok=True)

        def start(project: Any) -> str:
            if preset and not project.LoadRenderPreset(preset):
                return "preset"
            if target is not None:
                project.SetRenderSettings({"TargetDir": str(target)})
            job = project.AddRenderJob()
            if not job:
                return ""
            project.StartRendering([job])
            return job

        job = await self._call(start)
        if job == "preset":
            return False, t("{name} adlı render ayarı yok.", name=preset)
        if not job:
            return False, t("Render işi eklenemedi.")
        self._jobs.start(t("Render"), lambda progress: self._watch(job, progress))
        return True, t("Render başladı, arka planda takip ediyorum. Bu sırada başka komut verebilirsin.")

    async def _watch(self, job: str, progress: Callable[[str], None]) -> tuple[bool, str]:
        while True:
            status = await self._call(lambda p: p.GetRenderJobStatus(job) or {})
            state = str(status.get("JobStatus", "")).lower()
            pct = status.get("CompletionPercentage", 0)
            progress(f"%{pct}")
            if state in RENDER_DONE:
                return state == "complete", "" if state == "complete" else t("Render durumu: {s}.", s=state)
            await self._sleep(RENDER_POLL_S)

    async def _cut_silence(self, arg: str) -> tuple[bool, str]:
        def locate(project: Any) -> tuple[Any, str, float]:
            clip = find_clip(_clips(project.GetMediaPool().GetRootFolder()), arg)
            if clip is None:
                return None, "", 0.0
            return clip, clip.GetClipProperty("File Path") or "", fps_of(project)

        clip, path, fps = await self._call(locate)
        if clip is None or not path:
            return False, t("{name} adlı klibi bulamadım.", name=arg or "?")
        name = clip.GetName()

        async def work(progress: Callable[[str], None]) -> tuple[bool, str]:
            progress(t("sessizlik aranıyor"))
            silences = await asyncio.to_thread(self._silences, Path(path))
            length = await asyncio.to_thread(self._duration, Path(path))
            ranges = speech_ranges(silences, length)
            if not ranges:
                return False, t("Konuşma bulamadım.")
            progress(t("{n} parça", n=len(ranges)))

            def build(project: Any) -> bool:
                pool = project.GetMediaPool()
                if not pool.CreateEmptyTimeline(f"{name} kesik"):
                    return False
                return bool(pool.AppendToTimeline(cut_items(clip, ranges, fps)))

            ok = await self._call(build)
            cut = sum(b - a for a, b in silences if b != float("inf"))
            return ok, t("{n} parça, yaklaşık {s} saniye sessizlik çıktı.", n=len(ranges), s=int(cut)) if ok else t("Zaman çizelgesine eklenemedi.")

        self._jobs.start(t("Sessizlik kesimi: {name}", name=name), work)
        return True, t("{name} klibinde sessizlikleri arıyorum, bitince yeni zaman çizelgesi açacağım.", name=name)

    async def _place(self, arg: str) -> tuple[bool, str]:
        clip_name, phrase = split_pair(arg)
        if not clip_name or not phrase:
            return False, t("\"klip | cümle\" biçiminde söyle.")
        if self._segments is None:
            return False, t("Konuşmayı yazıya dökecek model hazır değil.")

        def locate(project: Any) -> tuple[Any, Any, str, float]:
            timeline = project.GetCurrentTimeline()
            if timeline is None:
                return None, None, "", 0.0
            items = list(timeline.GetItemListInTrack("video", 1) or [])
            clip = find_clip(_clips(project.GetMediaPool().GetRootFolder()), clip_name)
            if not items or clip is None:
                return clip, None, "", 0.0
            main = items[0]
            source = main.GetMediaPoolItem()
            return clip, main, (source.GetClipProperty("File Path") if source else "") or "", fps_of(project)

        clip, main, path, fps = await self._call(locate)
        if clip is None:
            return False, t("{name} adlı klibi bulamadım.", name=clip_name)
        if main is None or not path:
            return False, t("Açık zaman çizelgesinde ana klip yok.")

        async def work(progress: Callable[[str], None]) -> tuple[bool, str]:
            progress(t("konuşma yazıya dökülüyor"))
            segments = await asyncio.to_thread(self._segments, Path(path))
            hit = find_phrase(segments, phrase)
            if hit is None:
                return False, t("\"{p}\" cümlesini konuşmada bulamadım.", p=phrase)

            def put(project: Any) -> bool:
                timeline = project.GetCurrentTimeline()
                if timeline is not None and int(timeline.GetTrackCount("video") or 0) < 2:
                    timeline.AddTrack("video")
                start = main.GetStart() + int(round(hit.start * fps)) - int(main.GetLeftOffset() or 0)
                frames = int(clip.GetClipProperty("Frames") or 1)
                item = {"mediaPoolItem": clip, "startFrame": 0, "endFrame": max(0, frames - 1), "trackIndex": 2, "recordFrame": start}
                return bool(project.GetMediaPool().AppendToTimeline([item]))

            ok = await self._call(put)
            stamp = f"{int(hit.start // 60):02d}:{int(hit.start % 60):02d}"
            return ok, t("{clip} klibi {at} anına kondu.", clip=clip.GetName(), at=stamp) if ok else t("Klip yerleştirilemedi.")

        self._jobs.start(t("Klip yerleştirme: {name}", name=clip_name), work)
        return True, t("Konuşmada \"{p}\" cümlesini arıyorum, bulunca {clip} klibini oraya koyacağım.", p=phrase, clip=clip_name)


class PhotoshopTool:
    def __init__(
        self,
        files: FileTools,
        jobs: JobBoard,
        connect: Callable[[], Any] = connect_photoshop,
        worker: ComWorker | None = None,
        options: Callable[[str], Any] | None = None,
    ) -> None:
        self._files = files
        self._jobs = jobs
        self._connect = connect
        self._worker = worker or ComWorker(com_init, name="kitt-photoshop")
        self._options = options or self._com_options
        self._app: Any = None

    @property
    def actions(self) -> frozenset[str]:
        return PHOTOSHOP_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    @staticmethod
    def _com_options(kind: str) -> Any:
        import comtypes.client

        opts = comtypes.client.CreateObject("Photoshop.JPEGSaveOptions" if kind == "jpg" else "Photoshop.PNGSaveOptions")
        if kind == "jpg":
            opts.Quality = 10
        return opts

    def _ps(self) -> Any:
        if self._app is None:
            self._app = self._connect()
        return self._app

    async def _call(self, fn: Callable[[Any], Any], timeout: float = API_TIMEOUT_S) -> Any:
        return await self._worker.call(lambda: fn(self._ps()), timeout=timeout)

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        try:
            return await getattr(self, "_" + action.removeprefix("ps_"))(arg.strip())
        except AppMissing:
            return False, t("Photoshop'a bağlanamadım. Photoshop kurulu ve açık mı?")

    def _save(self, doc: Any, target: Path) -> None:
        kind = "png" if target.suffix.lower() == ".png" else "jpg"
        doc.SaveAs(str(target), self._options(kind), True)

    async def _open(self, arg: str) -> tuple[bool, str]:
        path = self._files.resolve(arg)
        if path is None or not path.is_file():
            hits = await asyncio.to_thread(self._files.find, arg)
            path = hits[0] if hits else None
        if path is None:
            return False, t("{name} dosyasını bulamadım.", name=arg)
        await self._call(lambda ps: ps.Open(str(path)))
        return True, t("{name} Photoshop'ta açıldı.", name=path.name)

    async def _action(self, arg: str) -> tuple[bool, str]:
        group, action = split_pair(arg)
        if not action:
            return False, t("\"set | aksiyon\" biçiminde söyle.")
        await self._call(lambda ps: ps.DoAction(action, group))
        return True, t("{name} aksiyonu çalıştı.", name=action)

    async def _export(self, arg: str) -> tuple[bool, str]:
        target = self._files.resolve(arg)
        if target is None or target.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            return False, t("Kullanıcı klasöründe .jpg ya da .png bir hedef söyle.")
        if target.exists():
            return False, t("{name} zaten var, başka bir ad söyle.", name=target.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        await self._call(lambda ps: self._save(ps.ActiveDocument, target))
        return True, t("{name} kaydedildi.", name=target.name)

    async def _batch(self, arg: str) -> tuple[bool, str]:
        parts = [p.strip() for p in arg.split("|")]
        if len(parts) != 4:
            return False, t("\"klasör | set | aksiyon | çıkış klasörü\" biçiminde söyle.")
        source, out = self._files.resolve(parts[0]), self._files.resolve(parts[3])
        if source is None or not source.is_dir() or out is None:
            return False, t("Klasörleri kullanıcı klasörünün içinden seç.")
        images = sorted(p for p in source.iterdir() if p.suffix.lower() in IMAGE_EXTS)
        if not images:
            return False, t("{name} klasöründe resim yok.", name=source.name)
        group, action = parts[1], parts[2]

        async def work(progress: Callable[[str], None]) -> tuple[bool, str]:
            out.mkdir(parents=True, exist_ok=True)
            done = 0
            for index, image in enumerate(images, 1):
                progress(f"{index}/{len(images)}")
                target = out / (image.stem + ".jpg")
                if target.exists():
                    continue

                def one(ps: Any, image: Path = image, target: Path = target) -> None:
                    doc = ps.Open(str(image))
                    try:
                        ps.DoAction(action, group)
                        self._save(doc, target)
                    finally:
                        doc.Close(_PS_DONT_SAVE)

                await self._call(one, timeout=API_TIMEOUT_S * 3)
                done += 1
            return True, t("{n} resim {folder} klasörüne kaydedildi.", n=done, folder=out.name)

        self._jobs.start(t("Photoshop toplu işlem"), work)
        return True, t("{n} resme {action} uyguluyorum, arka planda sürüyor.", n=len(images), action=action)
