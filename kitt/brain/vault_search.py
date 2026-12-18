from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from kitt.core.i18n import t
from kitt.core.rules import redact
from kitt.core.windows import fold

_WORD_RE = re.compile(r"[\w]{3,}", re.UNICODE)
_STOP = frozenset({
    "bir", "ben", "sen", "bu", "su", "ne", "neler", "nedir", "icin", "ile", "gibi", "daha", "kadar", "olan",
    "the", "and", "for", "with", "what", "that", "this", "have", "about", "was", "you", "are",
    "bana", "bunu", "simdi", "nasil", "neydi", "hangi", "mi", "mu", "var", "yok",
})
_SKIP_DIRS = frozenset({".obsidian", ".trash", ".git", "node_modules"})


@dataclass(frozen=True)
class Chunk:
    note: str
    heading: str
    text: str
    words: frozenset[str]
    note_words: frozenset[str] = frozenset()


def terms(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(fold(text)) if w not in _STOP]


def split_chunks(note: str, body: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    heading, lines = "", []
    note_words = frozenset(terms(note))

    def flush() -> None:
        text = "\n".join(lines).strip()
        if text:
            chunks.append(Chunk(note, heading, text, frozenset(terms(heading + " " + text)), note_words))

    for line in body.splitlines():
        if line.startswith("#"):
            flush()
            heading, lines = line.lstrip("#").strip(), []
        else:
            lines.append(line)
    flush()
    return chunks


class VaultSearch:
    def __init__(
        self,
        vault_path: Path | str,
        max_files: int = 4000,
        rescan_s: float = 30.0,
        clock=time.monotonic,
    ) -> None:
        self._vault = Path(vault_path) if vault_path else None
        self._max_files = max_files
        self._rescan_s = rescan_s
        self._clock = clock
        self._cache: dict[str, tuple[float, list[Chunk]]] = {}
        self._all: list[Chunk] = []
        self._scanned_at: float | None = None

    def update_vault(self, vault_path: Path | str) -> None:
        self._vault = Path(vault_path) if vault_path else None
        self.invalidate()
        self._cache.clear()

    def invalidate(self) -> None:
        self._scanned_at = None

    def _files(self):
        count = 0
        for root, dirs, files in os.walk(self._vault):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            for name in files:
                if not name.endswith(".md"):
                    continue
                if count >= self._max_files:
                    return
                count += 1
                yield os.path.join(root, name)

    def _chunks(self) -> list[Chunk]:
        if self._vault is None or not self._vault.is_dir():
            return []
        now = self._clock()
        if self._scanned_at is not None and now - self._scanned_at < self._rescan_s:
            return self._all
        out: list[Chunk] = []
        seen: set[str] = set()
        for path in self._files():
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                continue
            seen.add(path)
            cached = self._cache.get(path)
            if cached is None or cached[0] != mtime:
                try:
                    with open(path, encoding="utf-8", errors="ignore") as fh:
                        body = fh.read()
                except OSError:
                    continue
                cached = (mtime, split_chunks(Path(path).stem, body))
                self._cache[path] = cached
            out.extend(cached[1])
        for stale in set(self._cache) - seen:
            del self._cache[stale]
        self._all = out
        self._scanned_at = now
        return out

    def search(self, query: str, limit: int = 3) -> list[Chunk]:
        wanted = set(terms(query))
        if not wanted:
            return []
        scored = []
        for chunk in self._chunks():
            score = len(wanted & chunk.words) + 2 * len(wanted & chunk.note_words)
            if score >= 2 or (score and len(wanted) == 1):
                scored.append((score, chunk))
        scored.sort(key=lambda item: -item[0])
        return [c for _, c in scored[:limit]]

    def context_block(self, query: str, limit: int = 3, max_chars: int = 600) -> str:
        hits = self.search(query, limit)
        if not hits:
            return ""
        lines = [t("İlgili Obsidian notları:")]
        for hit in hits:
            title = f"{hit.note} > {hit.heading}" if hit.heading else hit.note
            lines.append(f"[{title}]\n{redact(hit.text[:max_chars])}")
        return "\n\n".join(lines)
