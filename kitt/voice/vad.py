from __future__ import annotations

import math
import re
import unicodedata

HALLUCINATIONS = {
    "altyazi mk",
    "altyazi m k",
    "altyazi",
    "altyazilar",
    "abone olmayi unutmayin",
    "izlediginiz icin tesekkurler",
    "izlediginiz icin tesekkur ederim",
    "izlediginiz icin tesekkur ederiz",
    "kanalima abone olmayi unutmayin",
    "altyazi mk altyazi mk",
    "thanks for watching",
    "thank you for watching",
    "please subscribe",
    "subscribe to my channel",
    "you",
    "bye",
    "mbc masr",
    "amara org community",
}

_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


def to_db(value: float) -> float:
    return 20.0 * math.log10(value) if value > 0.0 else -120.0


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(len(ordered) * fraction)))
    return ordered[idx]


def analyse_vad(
    rms_values: list[float],
    chunk_seconds: float,
    margin_db: float = 10.0,
    min_speech_seconds: float = 0.2,
    abs_floor_db: float = -55.0,
    speech_db: float = -35.0,
) -> bool:
    if not rms_values:
        return False
    db_vals = [to_db(v) for v in rms_values]
    noise_floor = _percentile(db_vals, 0.2)
    threshold = max(abs_floor_db, min(noise_floor + margin_db, speech_db))
    active_chunks = sum(1 for d in db_vals if d >= threshold)
    return (active_chunks * chunk_seconds) >= min_speech_seconds


def normalize_phrase(text: str) -> str:
    folded = text.translate(_TR_FOLD)
    decomposed = unicodedata.normalize("NFKD", folded)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    no_punct = _PUNCT_RE.sub(" ", ascii_only.lower())
    return _SPACE_RE.sub(" ", no_punct).strip()


def is_hallucination(text: str) -> bool:
    norm = normalize_phrase(text)
    if not norm:
        return True
    return norm in HALLUCINATIONS
