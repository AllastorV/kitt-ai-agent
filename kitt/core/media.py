from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from kitt.core.file_tools import FileTools, split_pair
from kitt.core.i18n import t
from kitt.core.jobs import JobBoard
from kitt.core.windows import fold

VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".mxf", ".m4v", ".webm", ".braw"})
AUDIO_EXTS = frozenset({".wav", ".mp3", ".m4a", ".aac", ".flac"})
SILENCE_DB = -35.0
SILENCE_MIN_S = 0.6
PAD_S = 0.12
MAX_CLIPS = 40
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_END = re.compile(r"silence_end:\s*(-?[\d.]+)")
_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
_YES = ("evet", "yes", "var", "dogru")


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


def ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def ffprobe() -> str:
    return shutil.which("ffprobe") or "ffprobe"


def parse_silences(log: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    start: float | None = None
    for line in log.splitlines():
        hit = _START.search(line)
        if hit:
            start = max(0.0, float(hit.group(1)))
            continue
        hit = _END.search(line)
        if hit and start is not None:
            out.append((start, float(hit.group(1))))
            start = None
    if start is not None:
        out.append((start, float("inf")))
    return out


def speech_ranges(silences: list[tuple[float, float]], duration: float, pad: float = PAD_S, min_len: float = 0.25) -> list[tuple[float, float]]:
    ranges: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in sorted(silences):
        if start > cursor:
            ranges.append((max(0.0, cursor - pad), min(duration, start + pad)))
        cursor = max(cursor, end)
    if cursor < duration:
        ranges.append((max(0.0, cursor - pad), duration))
    merged: list[tuple[float, float]] = []
    for a, b in ranges:
        if b - a < min_len:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def parse_srt(text: str) -> list[Segment]:
    out: list[Segment] = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        for i, line in enumerate(lines):
            hit = _SRT_TIME.search(line)
            if hit:
                g = [int(x) for x in hit.groups()]
                start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                words = " ".join(lines[i + 1:]).strip()
                if words:
                    out.append(Segment(start, end, words))
                break
    return out


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", fold(text)).split())


def find_phrase(segments: list[Segment], phrase: str) -> Segment | None:
    want = _words(phrase).split()
    if not want:
        return None
    best: tuple[float, Segment] | None = None
    for seg in segments:
        have = _words(seg.text)
        if " ".join(want) in have:
            return seg
        score = sum(1 for w in want if w in have) / len(want)
        if score >= 0.6 and (best is None or score > best[0]):
            best = (score, seg)
    return best[1] if best else None


def said_yes(answer: str) -> bool:
    head = fold(answer).strip(" .!").split()
    return bool(head) and head[0].strip(",.") in _YES


def media_files(folder: Path, exts: frozenset[str] = VIDEO_EXTS) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts)[:MAX_CLIPS]


def probe_duration(path: Path) -> float:
    proc = subprocess.run(
        [ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, timeout=60, creationflags=_NO_WINDOW,
    )
    return float(proc.stdout.strip() or 0)


def detect_silences(path: Path, db: float = SILENCE_DB, min_s: float = SILENCE_MIN_S) -> list[tuple[float, float]]:
    proc = subprocess.run(
        [ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-af", f"silencedetect=noise={db}dB:d={min_s}", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, creationflags=_NO_WINDOW,
    )
    return parse_silences(proc.stderr)


def grab_frame(path: Path, at: float, out: Path) -> Path:
    subprocess.run(
        [ffmpeg(), "-y", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=640:-2", str(out)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, creationflags=_NO_WINDOW,
    )
    return out


class MediaFinder:
    def __init__(
        self,
        describe: Callable[[str, str], Awaitable[str]],
        duration: Callable[[Path], float] = probe_duration,
        frame: Callable[[Path, float, Path], Path] = grab_frame,
    ) -> None:
        self._describe = describe
        self._duration = duration
        self._frame = frame

    async def matches(self, clips: list[Path], wish: str, question: str) -> list[Path]:
        hits: list[Path] = []
        with tempfile.TemporaryDirectory() as tmp:
            for index, clip in enumerate(clips[:MAX_CLIPS]):
                try:
                    length = await asyncio.to_thread(self._duration, clip)
                    shot = await asyncio.to_thread(self._frame, clip, max(0.0, length / 3), Path(tmp) / f"f{index}.jpg")
                    answer = await self._describe(str(shot), question.format(wish=wish))
                except Exception:
                    continue
                if said_yes(answer):
                    hits.append(clip)
        return hits


MEDIA_ACTIONS = frozenset({"media_find", "media_transcribe"})
VISION_QUESTION = "Bu karede şu var mı: {wish}? Yalnız evet ya da hayır de."


def format_srt(segments: list[Segment]) -> str:
    def stamp(sec: float) -> str:
        ms = int(round(sec * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    return "\n".join(f"{i}\n{stamp(s.start)} --> {stamp(s.end)}\n{s.text}\n" for i, s in enumerate(segments, 1))


class MediaTool:
    def __init__(self, files: FileTools, jobs: JobBoard, finder: MediaFinder | None, segments: Callable[[Path], list[Segment]] | None) -> None:
        self._files = files
        self._jobs = jobs
        self._finder = finder
        self._segments = segments

    @property
    def actions(self) -> frozenset[str]:
        return MEDIA_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    async def run(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "media_find":
            where, wish = split_pair(arg)
            folder = self._files.resolve(where)
            if folder is None or not folder.is_dir() or not wish:
                return False, t("\"klasör | ne arıyorsun\" biçiminde söyle.")
            if self._finder is None:
                return False, t("Görüntüleri inceleyecek model hazır değil.")
            clips = await asyncio.to_thread(media_files, folder)
            if not clips:
                return False, t("{name} klasöründe video yok.", name=folder.name)

            async def work(progress: Callable[[str], None]) -> tuple[bool, str]:
                progress(t("{n} klip inceleniyor", n=len(clips)))
                hits = await self._finder.matches(clips, wish, t(VISION_QUESTION))
                self._files.last = hits
                if not hits:
                    return True, t("\"{wish}\" geçen klip bulamadım.", wish=wish)
                return True, t("{n} klip buldum: {names}.", n=len(hits), names=", ".join(p.name for p in hits[:10]))

            self._jobs.start(t("Klip arama: {wish}", wish=wish), work)
            return True, t("{n} klibe bakıyorum, bitince söylerim.", n=len(clips))
        path = self._files.resolve(arg)
        if path is None or not path.is_file():
            hits = await asyncio.to_thread(self._files.find, arg)
            path = hits[0] if hits else None
        if path is None:
            return False, t("{name} dosyasını bulamadım.", name=arg)
        if self._segments is None:
            return False, t("Konuşmayı yazıya dökecek model hazır değil.")
        target = path.with_suffix(".srt")
        if target.exists():
            return False, t("{name} zaten var.", name=target.name)

        async def transcribe(progress: Callable[[str], None]) -> tuple[bool, str]:
            progress(t("yazıya dökülüyor"))
            segments = await asyncio.to_thread(self._segments, path)
            if not segments:
                return False, t("Konuşma bulamadım.")
            await asyncio.to_thread(target.write_text, format_srt(segments), "utf-8")
            return True, t("{name} hazır, {n} satır.", name=target.name, n=len(segments))

        self._jobs.start(t("Yazıya dökme: {name}", name=path.name), transcribe)
        return True, t("{name} dosyasını yazıya döküyorum.", name=path.name)
