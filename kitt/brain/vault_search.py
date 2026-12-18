from __future__ import annotations

import re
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


def terms(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(fold(text)) if w not in _STOP]


def split_chunks(note: str, body: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    heading, lines = "", []

    def flush() -> None:
        text = "\n".join(lines).strip()
        if text:
            chunks.append(Chunk(note, heading, text, frozenset(terms(heading + " " + text))))

    for line in body.splitlines():
        if line.startswith("#"):
            flush()
            heading, lines = line.lstrip("#").strip(), []
        else:
            lines.append(line)
    flush()
    return chunks


class VaultSearch:
    def __init__(self, vault_path: Path | str, max_files: int = 4000) -> None:
        self._vault = Path(vault_path) if vault_path else None
        self._max_files = max_files
        self._cache: dict[Path, tuple[float, list[Chunk]]] = {}

    def update_vault(self, vault_path: Path | str) -> None:
        self._vault = Path(vault_path) if vault_path else None
        self._cache.clear()

    def _chunks(self) -> list[Chunk]:
        if self._vault is None or not self._vault.is_dir():
            return []
        out: list[Chunk] = []
        seen: set[Path] = set()
        for count, path in enumerate(self._vault.rglob("*.md")):
            if count >= self._max_files:
                break
            if any(part in _SKIP_DIRS for part in path.relative_to(self._vault).parts):
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            seen.add(path)
            cached = self._cache.get(path)
            if cached is None or cached[0] != mtime:
                try:
                    body = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                cached = (mtime, split_chunks(path.stem, body))
                self._cache[path] = cached
            out.extend(cached[1])
        for stale in set(self._cache) - seen:
            del self._cache[stale]
        return out

    def search(self, query: str, limit: int = 3) -> list[Chunk]:
        wanted = set(terms(query))
        if not wanted:
            return []
        scored = []
        for chunk in self._chunks():
            note_terms = set(terms(chunk.note))
            score = len(wanted & chunk.words) + 2 * len(wanted & note_terms)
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
