from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from kitt.core.media import Segment, parse_srt
from kitt.voice.vad import is_hallucination
from kitt.core.i18n import language as current_language
from kitt.core.naming import user_name


def discover_whisper_paths() -> tuple[Path | None, Path | None]:
    roots = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "dikte",
        Path(os.environ.get("APPDATA", "")) / "dikte",
        Path(__file__).resolve().parents[2] / "bin" / "whisper",
    ]
    cli_path: Path | None = None
    model_path: Path | None = None
    for root in roots:
        if not root.exists():
            continue
        if cli_path is None:
            for hit in root.rglob("whisper-cli.exe"):
                cli_path = hit
                break
        if model_path is None:
            for hit in root.rglob("ggml-*.bin"):
                model_path = hit
                break
    return cli_path, model_path


STT_ENGINES = ("auto", "server", "cli", "faster-whisper")


def find_whisper_server(cli: Path | None) -> Path | None:
    if cli is None:
        return None
    for name in ("whisper-server.exe", "whisper-server"):
        hit = cli.parent / name
        if hit.exists():
            return hit
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _multipart(fields: dict[str, str], file_name: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for key, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file_name}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n".encode("utf-8")
    )
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SUBPROCESS_TIMEOUT_S = 180.0
SERVER_RETRY_S = 30.0
SERVER_RETRY_MAX_S = 600.0


class WhisperServer:
    def __init__(self, exe: Path, model: Path, start_timeout: float = 30.0) -> None:
        self._exe = exe
        self._model = model
        self._timeout = start_timeout
        self._proc: subprocess.Popen | None = None
        self._port = 0
        self._lock = threading.Lock()
        self._retry_at = 0.0
        self._backoff = SERVER_RETRY_S
        self._atexit = False

    @property
    def failed(self) -> bool:
        return time.monotonic() < self._retry_at

    def reset(self) -> None:
        self._retry_at = 0.0
        self._backoff = SERVER_RETRY_S

    def _mark_failed(self) -> None:
        self._retry_at = time.monotonic() + self._backoff
        self._backoff = min(SERVER_RETRY_MAX_S, self._backoff * 2)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ping(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/", timeout=1.0):
                return True
        except urllib.error.HTTPError:
            return True
        except Exception:
            return False

    def ensure(self) -> bool:
        with self._lock:
            if self.failed:
                return False
            if self._alive():
                return True
            self._port = _free_port()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                self._proc = subprocess.Popen(
                    [str(self._exe), "-m", str(self._model), "--host", "127.0.0.1", "--port", str(self._port)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=flags,
                )
            except OSError:
                self._mark_failed()
                return False
            if not self._atexit:
                atexit.register(self.close)
                self._atexit = True
            deadline = time.monotonic() + self._timeout
            while time.monotonic() < deadline:
                if not self._alive():
                    break
                if self._ping():
                    self.reset()
                    return True
                time.sleep(0.25)
            self.close()
            self._mark_failed()
            return False

    def transcribe(self, wav_path: Path, language: str) -> str:
        if not self.ensure():
            raise RuntimeError("whisper-server unavailable")
        body, ctype = _multipart(
            {"response_format": "json", "language": language, "temperature": "0.0"},
            wav_path.name,
            wav_path.read_bytes(),
        )
        req = urllib.request.Request(self.url + "/inference", data=body, headers={"Content-Type": ctype}, method="POST")
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
        return " ".join(str(payload.get("text", "")).split())

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except Exception:
                pass


GPU_MODEL = "large-v3-turbo"


def _cuda_ready() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def vocabulary_prompt() -> str:
    names = [n for n in (user_name(), "K.I.T.T.", "K.A.R.R.", "Antigravity", "Claude", "Codex", "Obsidian") if n]
    return ", ".join(dict.fromkeys(names)) + "."


class LocalWhisperSTT:
    def __init__(
        self,
        whisper_cli_path: Path | str | None = None,
        model_path: Path | str | None = None,
        ffmpeg_path: str | None = None,
        fw_model_size: str = "small",
        engine: str = "auto",
    ) -> None:
        found_cli, found_model = discover_whisper_paths()
        self._cli = Path(whisper_cli_path) if whisper_cli_path else found_cli
        self._model = Path(model_path) if model_path else found_model
        self._ffmpeg = ffmpeg_path or shutil.which("ffmpeg") or "ffmpeg"
        self._fw_model_size = fw_model_size
        self._fw_model = None
        self._fw_lock = threading.Lock()
        self._engine = engine if engine in STT_ENGINES else "auto"
        self._server: WhisperServer | None = None
        self._server_lock = threading.Lock()

    def set_engine(self, engine: str) -> None:
        engine = engine if engine in STT_ENGINES else "auto"
        if engine == self._engine:
            return
        self._engine = engine
        if engine in ("cli", "faster-whisper") and self._server is not None:
            self._server.close()
            self._server = None
        elif self._server is not None:
            self._server.reset()

    def _has_model(self) -> bool:
        return bool(self._model and self._model.exists())

    def engine(self) -> str:
        if self._engine in ("auto", "server") and self._has_model():
            exe = find_whisper_server(self._cli)
            if exe is not None:
                with self._server_lock:
                    if self._server is None:
                        self._server = WhisperServer(exe, self._model)
                if not self._server.failed:
                    return "server"
        if self._engine != "faster-whisper" and self._uses_cli():
            return "cli"
        return "faster-whisper"

    def _to_wav16k(self, src: Path, dst: Path) -> Path:
        subprocess.run(
            [
                self._ffmpeg,
                "-y",
                "-i",
                str(src),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(dst),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=SUBPROCESS_TIMEOUT_S,
            creationflags=_NO_WINDOW,
        )
        return dst

    def _uses_cli(self) -> bool:
        return bool(self._cli and self._cli.exists() and self._model and self._model.exists())

    def _fw(self):
        with self._fw_lock:
            if self._fw_model is None:
                from faster_whisper import WhisperModel

                if _cuda_ready():
                    try:
                        self._fw_model = WhisperModel(GPU_MODEL, device="cuda", compute_type="float16")
                    except Exception:
                        self._fw_model = None
                if self._fw_model is None:
                    self._fw_model = WhisperModel(self._fw_model_size, device="cpu", compute_type="int8")
            return self._fw_model

    def warm_up(self) -> None:
        engine = self.engine()
        if engine == "cli":
            return
        try:
            if engine == "server":
                self._server.ensure()
            else:
                self._fw()
        except Exception:
            pass

    def close(self) -> None:
        if self._server is not None:
            self._server.close()

    def _run_faster_whisper(self, wav_path: Path, language: str) -> str:
        segments, _ = self._fw().transcribe(str(wav_path), language=language, vad_filter=True, initial_prompt=vocabulary_prompt())
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    def _run_whisper(self, wav_path: Path, language: str) -> str:
        engine = self.engine()
        if engine == "server":
            try:
                return self._server.transcribe(wav_path, language)
            except Exception:
                engine = "cli" if self._uses_cli() and self._engine != "faster-whisper" else "faster-whisper"
        if engine == "cli":
            proc = subprocess.run(
                [
                    str(self._cli),
                    "-m",
                    str(self._model),
                    "-f",
                    str(wav_path),
                    "-l",
                    language,
                    "-nt",
                    "--no-prints",
                ],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=SUBPROCESS_TIMEOUT_S,
                creationflags=_NO_WINDOW,
            )
            return " ".join(line.strip() for line in proc.stdout.splitlines() if line.strip())
        return self._run_faster_whisper(wav_path, language)

    def segments(self, media_path: Path, language: str | None = None) -> list[Segment]:
        language = language or current_language()
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = self._to_wav16k(Path(media_path), Path(tmp) / "media.wav")
            if self._uses_cli() and self._engine != "faster-whisper":
                out = Path(tmp) / "media"
                subprocess.run(
                    [str(self._cli), "-m", str(self._model), "-f", str(wav_path), "-l", language, "-osrt", "-of", str(out), "--no-prints"],
                    check=True, capture_output=True, timeout=SUBPROCESS_TIMEOUT_S * 20, creationflags=_NO_WINDOW,
                )
                srt = out.with_suffix(".srt")
                return parse_srt(srt.read_text("utf-8", "replace")) if srt.exists() else []
            found, _ = self._fw().transcribe(str(wav_path), language=language, vad_filter=True)
            return [Segment(seg.start, seg.end, seg.text.strip()) for seg in found if seg.text.strip()]

    def transcribe_file(self, audio_path: Path, language: str | None = None) -> str:
        language = language or current_language()
        src = Path(audio_path)
        wav_path = src
        created_tmp = False
        if src.suffix.lower() != ".wav":
            wav_path = Path(tempfile.gettempdir()) / f"kitt_stt_{src.stem}.wav"
            self._to_wav16k(src, wav_path)
            created_tmp = True
        try:
            text = self._run_whisper(wav_path, language).strip()
        finally:
            if created_tmp and wav_path.exists():
                try:
                    wav_path.unlink()
                except OSError:
                    pass
        if is_hallucination(text):
            return ""
        return text
