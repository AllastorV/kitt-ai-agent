from __future__ import annotations

import asyncio
import glob
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

from kitt.core.file_tools import FileTools
from kitt.core.i18n import t
from kitt.core.jobs import JobBoard

BLENDER_ACTIONS = frozenset({"blender_render", "blender_export", "blender_camera"})
ADOBE_ACTIONS = frozenset({"ae_render", "ae_script", "premiere_backup", "premiere_open"})
YTDLP_ACTIONS = frozenset({"ytdlp_audio", "ytdlp_video", "ytdlp_scenes"})
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _discover(configured: str, names: tuple[str, ...], globs_list: tuple[str, ...]) -> str:
    if configured and Path(configured).is_file():
        return configured
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit
    for pattern in globs_list:
        hits = sorted(glob.glob(pattern), reverse=True)
        if hits:
            return hits[0]
    return ""


def discover_blender(configured: str = "") -> str:
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    return _discover(configured, ("blender", "blender.exe"), (str(Path(pf) / "Blender Foundation" / "Blender *" / "blender.exe"),))


def discover_aerender(configured: str = "") -> str:
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    return _discover(
        configured,
        ("aerender", "aerender.exe"),
        (str(Path(pf) / "Adobe" / "Adobe After Effects *" / "Support Files" / "aerender.exe"),),
    )


def discover_premiere(configured: str = "") -> str:
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    return _discover(
        configured,
        ("Adobe Premiere Pro.exe",),
        (str(Path(pf) / "Adobe" / "Adobe Premiere Pro *" / "Adobe Premiere Pro.exe"),),
    )


def discover_ytdlp() -> list[str]:
    hit = shutil.which("yt-dlp")
    if hit:
        return [hit]
    return [sys.executable, "-m", "yt_dlp"]


def _run_proc(cmd: list[str], timeout: float = 6 * 3600.0) -> tuple[int, str]:
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=_NO_WIN)
    out = (done.stdout + "\n" + done.stderr).strip()
    return done.returncode, out[-400:]


class BlenderTool:
    def __init__(
        self,
        files: FileTools,
        jobs: JobBoard,
        blender_path_fn: Callable[[], str] = lambda: "",
        runner: Callable[[list[str]], tuple[int, str]] = _run_proc,
    ) -> None:
        self.files = files
        self.jobs = jobs
        self._path_fn = blender_path_fn
        self._runner = runner

    @property
    def actions(self) -> frozenset[str]:
        return BLENDER_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    def _exe(self) -> str:
        return discover_blender(self._path_fn())

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        exe = self._exe()
        if not exe:
            return False, t("Blender bulunamadı. Ayarlar > MCP & Araçlar'dan blender.exe yolunu seç.")
        parts = [p.strip() for p in (arg or "").split("|")]
        src = self.files.resolve(parts[0]) if parts and parts[0] else None
        if src is None or not src.is_file():
            return False, t("Blender (.blend) dosyasını kullanıcı klasöründe bulamadım.")
        if action == "blender_render":
            out_dir = self.files.resolve(parts[1]) if len(parts) > 1 and parts[1] else src.parent / f"{src.stem}_render"
            if out_dir is None:
                return False, t("Çıkış klasörü kullanıcı klasörü içinde olmalı.")
            frames = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 120
            frames = max(1, min(frames, 1200))
            out_dir.mkdir(parents=True, exist_ok=True)
            expr = (
                "import bpy; s=bpy.context.scene; "
                "s.render.engine='BLENDER_EEVEE_NEXT' if 'BLENDER_EEVEE_NEXT' in {i.identifier for i in s.render.bl_rna.properties['engine'].enum_items} else 'BLENDER_EEVEE'; "
                f"s.frame_start=1; s.frame_end={frames}; s.render.filepath={json.dumps(str(out_dir / 'frame_'))}; bpy.ops.render.render(animation=True)"
            )
            cmd = [exe, "--background", str(src), "--python-exit-code", "1", "--python-expr", expr]

            async def work(progress) -> tuple[bool, str]:
                code, out = await asyncio.to_thread(self._runner, cmd)
                if code != 0:
                    return False, out or "Blender render failed"
                return True, t("Blender önizleme render bitti: {folder}", folder=out_dir.name)

            job = self.jobs.start(f"Blender render ({src.name})", work)
            return True, t("Blender render başladı (iş #{id}).", id=job.task_id)

        if action == "blender_export":
            if len(parts) < 2 or not parts[1]:
                return False, t("\"sahne.blend | çıktı.glb\" biçiminde söyle.")
            dest = self.files.resolve(parts[1])
            if dest is None or dest.suffix.lower() not in (".glb", ".gltf", ".fbx", ".obj"):
                return False, t("Çıkış .glb, .gltf, .fbx veya .obj olmalı.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            ext = dest.suffix.lower()
            quoted = json.dumps(str(dest))
            if ext in (".glb", ".gltf"):
                op = f"bpy.ops.export_scene.gltf(filepath={quoted})"
            elif ext == ".fbx":
                op = f"bpy.ops.export_scene.fbx(filepath={quoted})"
            else:
                op = f"bpy.ops.wm.obj_export(filepath={quoted})"
            cmd = [exe, "--background", str(src), "--python-exit-code", "1", "--python-expr", f"import bpy; {op}"]

            async def work(progress) -> tuple[bool, str]:
                code, out = await asyncio.to_thread(self._runner, cmd)
                if code != 0:
                    return False, out or "Blender export failed"
                return True, t("Blender dışa aktarım bitti: {name}", name=dest.name)

            job = self.jobs.start(f"Blender export ({dest.name})", work)
            return True, t("Blender dışa aktarım başladı (iş #{id}).", id=job.task_id)

        if len(parts) < 2 or not parts[1]:
            return False, t("\"sahne.blend | kamera adı\" biçiminde söyle.")
        cam = parts[1]
        backup = src.with_name(f"{src.stem}_cam_{datetime.now():%H%M%S}.blend")
        expr = (
            f"import bpy; o=bpy.data.objects.get({json.dumps(cam)}); "
            "assert o and o.type=='CAMERA', 'camera'; "
            f"bpy.context.scene.camera=o; bpy.ops.wm.save_as_mainfile(filepath={json.dumps(str(backup))})"
        )
        code, out = await asyncio.to_thread(self._runner, [exe, "--background", str(src), "--python-exit-code", "1", "--python-expr", expr])
        if code != 0:
            return False, t("Blender kamerası değiştirilemedi: {err}", err=out[:120] or cam)
        return True, t("Kamera {cam} yapıldı, yeni dosya: {name}", cam=cam, name=backup.name)


class AdobeTool:
    def __init__(
        self,
        files: FileTools,
        jobs: JobBoard,
        aerender_fn: Callable[[], str] = lambda: "",
        premiere_fn: Callable[[], str] = lambda: "",
        runner: Callable[[list[str]], tuple[int, str]] = _run_proc,
    ) -> None:
        self.files = files
        self.jobs = jobs
        self._aerender_fn = aerender_fn
        self._premiere_fn = premiere_fn
        self._runner = runner

    @property
    def actions(self) -> frozenset[str]:
        return ADOBE_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        if action == "ae_script":
            return t("After Effects'te {name} betiğini çalıştırmak", name=Path(arg.strip()).name or arg.strip())
        return ""

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "premiere_backup":
            src = self.files.resolve(arg or "")
            if src is None or not src.is_file():
                return False, t("Premiere projesini (.prproj) bulamadım.")
            dest = src.with_name(f"{src.stem}_yedek_{datetime.now():%Y%m%d_%H%M%S}{src.suffix}")
            await asyncio.to_thread(shutil.copy2, src, dest)
            return True, t("Premiere yedeği alındı: {name}", name=dest.name)
        if action == "premiere_open":
            src = self.files.resolve(arg or "")
            if src is None or not src.is_file():
                return False, t("Premiere projesini (.prproj) bulamadım.")
            pr_exe = discover_premiere(self._premiere_fn())
            if not pr_exe:
                return False, t("Premiere Pro bulunamadı.")
            subprocess.Popen([pr_exe, str(src)], creationflags=_NO_WIN)
            return True, t("Premiere Pro açılıyor: {name}", name=src.name)

        aerender = discover_aerender(self._aerender_fn())
        if not aerender:
            return False, t("After Effects (aerender.exe) bulunamadı.")
        if action == "ae_script":
            jsx = self.files.resolve(arg or "")
            if jsx is None or not jsx.is_file() or jsx.suffix.lower() != ".jsx":
                return False, t("Kullanıcı klasöründe .jsx betiği bulamadım.")
            ae_exe = Path(aerender).with_name("AfterFX.exe")
            if not ae_exe.is_file():
                return False, t("AfterFX.exe bulunamadı.")

            async def work(progress) -> tuple[bool, str]:
                code, out = await asyncio.to_thread(self._runner, [str(ae_exe), "-r", str(jsx)])
                return (True, t("After Effects betiği çalıştı.")) if code == 0 else (False, out[:160] or t("Betik başarısız oldu."))

            job = self.jobs.start(f"AE script ({jsx.name})", work)
            return True, t("After Effects betiği başladı (iş #{id}).", id=job.task_id)

        parts = [p.strip() for p in (arg or "").split("|")]
        if len(parts) < 3:
            return False, t("\"proje.aep | kompozisyon | çıkış.mp4\" biçiminde söyle.")
        proj = self.files.resolve(parts[0])
        out_path = self.files.resolve(parts[2])
        if proj is None or not proj.is_file() or out_path is None:
            return False, t("Proje ve çıkış kullanıcı klasörü içinde olmalı.")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [aerender, "-project", str(proj), "-comp", parts[1], "-output", str(out_path)]

        async def work(progress) -> tuple[bool, str]:
            code, out = await asyncio.to_thread(self._runner, cmd)
            if code != 0:
                return False, out or "aerender failed"
            return True, t("After Effects render bitti: {name}", name=out_path.name)

        job = self.jobs.start(f"AE render ({parts[1]})", work)
        return True, t("After Effects render başladı (iş #{id}).", id=job.task_id)


class YtDlpTool:
    def __init__(
        self,
        files: FileTools,
        jobs: JobBoard,
        cmd_fn: Callable[[], list[str]] = discover_ytdlp,
        runner: Callable[[list[str]], tuple[int, str]] = _run_proc,
    ) -> None:
        self.files = files
        self.jobs = jobs
        self._cmd_fn = cmd_fn
        self._runner = runner

    @property
    def actions(self) -> frozenset[str]:
        return YTDLP_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        parts = [p.strip() for p in (arg or "").split("|")]
        url = parts[0] if parts else ""
        if not url.startswith(("http://", "https://")):
            return False, t("Geçerli bir video bağlantısı ver.")
        folder = self.files.resolve(parts[1]) if len(parts) > 1 and parts[1] else self.files.resolve("İndirilenler")
        if folder is None:
            return False, t("Hedef klasör kullanıcı klasörü içinde olmalı.")
        folder.mkdir(parents=True, exist_ok=True)
        base = self._cmd_fn()

        if action == "ytdlp_audio":
            cmd = [*base, "-x", "--audio-format", "mp3", "-o", str(folder / "%(title)s.%(ext)s"), url]

            async def work(progress) -> tuple[bool, str]:
                code, out = await asyncio.to_thread(self._runner, cmd)
                if code != 0:
                    return False, out or "yt-dlp failed"
                return True, t("Ses {folder} klasörüne indirildi.", folder=folder.name)

            job = self.jobs.start("yt-dlp MP3", work)
            return True, t("Ses indirme başladı (iş #{id}).", id=job.task_id)

        if action == "ytdlp_video":
            cmd = [*base, "-f", "mp4/bestvideo+bestaudio/best", "--merge-output-format", "mp4", "-o", str(folder / "%(title)s.%(ext)s"), url]

            async def work(progress) -> tuple[bool, str]:
                code, out = await asyncio.to_thread(self._runner, cmd)
                if code != 0:
                    return False, out or "yt-dlp failed"
                return True, t("Video {folder} klasörüne indirildi.", folder=folder.name)

            job = self.jobs.start("yt-dlp video", work)
            return True, t("Video indirme başladı (iş #{id}).", id=job.task_id)

        stem = f"ref_{datetime.now():%Y%m%d_%H%M%S}"
        clip = folder / f"{stem}.mp4"
        frames_dir = folder / f"{stem}_sahneler"
        cmd_dl = [*base, "-f", "mp4/best", "-o", str(clip), url]

        async def work(progress) -> tuple[bool, str]:
            code, out = await asyncio.to_thread(self._runner, cmd_dl)
            if code != 0:
                return False, out or "yt-dlp failed"
            frames_dir.mkdir(parents=True, exist_ok=True)
            ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
            code2, out2 = await asyncio.to_thread(
                self._runner,
                [ffmpeg, "-y", "-i", str(clip), "-vf", "select='gt(scene,0.35)'", "-fps_mode", "vfr", str(frames_dir / "scene_%03d.jpg")],
            )
            if code2 != 0:
                return False, out2 or "ffmpeg failed"
            count = len(list(frames_dir.glob("*.jpg")))
            return True, t("{n} sahne karesi {folder} klasörüne çıkarıldı.", n=count, folder=frames_dir.name)

        job = self.jobs.start("yt-dlp sahne ayırma", work)
        return True, t("Video indirme ve sahne ayırma başladı (iş #{id}).", id=job.task_id)
