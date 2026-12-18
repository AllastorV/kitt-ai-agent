import asyncio
import shutil
import subprocess

import pytest

from kitt.core.file_tools import FileTools
from kitt.core.jobs import JobBoard
from kitt.core.media import MediaTool, detect_silences, find_phrase, grab_frame, probe_duration, speech_ranges
from tests.live.live_kit import make_clip, only_live

pytestmark = only_live()

PHRASE = "Hello world. This is a quick test of the subtitles."


def test_ffmpeg_and_ffprobe_are_on_path():
    assert shutil.which("ffmpeg"), "ffmpeg PATH'te yok"
    assert shutil.which("ffprobe"), "ffprobe PATH'te yok"


def test_silence_detection_duration_and_frames(tmp_path):
    clip = make_clip(tmp_path / "konuşma klibi.mp4")
    assert abs(probe_duration(clip) - 7.0) < 0.3
    silences = detect_silences(clip)
    assert len(silences) == 1 and abs(silences[0][0] - 2.0) < 0.3 and abs(silences[0][1] - 5.0) < 0.3, silences
    ranges = speech_ranges(silences, 7.0)
    assert len(ranges) == 2 and ranges[0][0] == 0.0 and abs(ranges[1][1] - 7.0) < 0.3
    frame = grab_frame(clip, 1.0, tmp_path / "kare.jpg")
    assert frame.exists() and frame.stat().st_size > 1000


def _speech(path):
    script = (
        "Add-Type -AssemblyName System.Speech;"

        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SetOutputToWaveFile('{path}');"
        f"$s.Speak('{PHRASE}');$s.Dispose()"
    )
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=60)
    if done.returncode != 0 or not path.exists():
        pytest.skip("Windows konuşma sentezi yok")
    return path


def _stt():
    from kitt.voice.stt import LocalWhisperSTT

    stt = LocalWhisperSTT()
    if not stt._uses_cli():
        try:
            import faster_whisper
        except ImportError:
            pytest.skip("whisper-cli ya da faster-whisper bulunamadı")
    return stt


def test_whisper_segments_find_a_spoken_sentence(tmp_path):
    stt = _stt()
    wav = _speech(tmp_path / "ses.wav")
    segments = stt.segments(wav, "en")
    assert segments, "transkript boş"
    assert find_phrase(segments, "quick test") is not None, [s.text for s in segments]
    assert segments[-1].end > segments[0].start


@pytest.mark.asyncio
async def test_transcribe_action_writes_srt_next_to_the_file(media_home):
    stt = _stt()
    wav = _speech(media_home / "Videos" / "röportaj.wav")
    jobs = JobBoard()
    tool = MediaTool(FileTools(media_home), jobs, None, lambda p: stt.segments(p, "en"))
    ok, msg = await tool.run("media_transcribe", "Videolar/röportaj.wav")
    assert ok, msg
    srt = wav.with_suffix(".srt")
    for _ in range(600):
        if not jobs.running():
            break
        await asyncio.sleep(0.2)
    assert jobs.records()[-1].status == "done", jobs.records()[-1].output
    assert srt.exists() and "-->" in srt.read_text("utf-8")
