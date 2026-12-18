from __future__ import annotations

import difflib
import os
import time
from pathlib import Path

from kitt.core.windows import fold

_SKIP = ("uninstall", "kaldir", "readme", "help", "yardim", "documentation", "website")


def start_menu_dirs() -> list[Path]:
    dirs = []
    for env in ("ProgramData", "APPDATA"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return dirs


class AppIndex:
    def __init__(self, roots: list[Path] | None = None, ttl_s: float = 600.0) -> None:
        self._roots = roots
        self._ttl = ttl_s
        self._items: dict[str, Path] = {}
        self._stamp = 0.0

    def _scan(self) -> None:
        items: dict[str, Path] = {}
        for root in self._roots if self._roots is not None else start_menu_dirs():
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                if path.suffix.lower() not in (".lnk", ".url", ".appref-ms"):
                    continue
                key = fold(path.stem)
                if any(s in key for s in _SKIP):
                    continue
                items.setdefault(key, path)
        self._items = items
        self._stamp = time.monotonic()

    def names(self) -> list[str]:
        if not self._items or time.monotonic() - self._stamp > self._ttl:
            self._scan()
        return sorted(self._items)

    def find(self, query: str) -> Path | None:
        names = self.names()
        q = fold(query)
        if not q:
            return None
        if q in self._items:
            return self._items[q]
        starts = [n for n in names if n.startswith(q)]
        if starts:
            return self._items[min(starts, key=len)]
        contains = [n for n in names if q in n]
        if contains:
            return self._items[min(contains, key=len)]
        close = difflib.get_close_matches(q, names, n=1, cutoff=0.75)
        return self._items[close[0]] if close else None
