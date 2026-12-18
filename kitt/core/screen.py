from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path


def inbox_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) / "KITT" if appdata else Path.home() / ".kitt"
    path = base / "inbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


INBOX_KEEP_S = 7 * 86400.0


def prune_inbox(path: Path, max_age_s: float = INBOX_KEEP_S, now: float | None = None) -> int:
    cutoff = (now if now is not None else time.time()) - max_age_s
    removed = 0
    for item in path.iterdir():
        try:
            if item.is_file() and item.stat().st_mtime < cutoff:
                item.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def capture_screen(out_dir: Path | None = None, max_width: int = 1920) -> Path:
    from PIL import ImageGrab

    image = ImageGrab.grab(all_screens=True)
    if image.width > max_width:
        image = image.resize((max_width, round(image.height * max_width / image.width)))
    folder = out_dir or inbox_dir()
    if out_dir is None:
        prune_inbox(folder)
    target = folder / f"ekran_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
    image.save(target, "PNG")
    return target
