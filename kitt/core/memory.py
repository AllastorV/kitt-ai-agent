from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from kitt.core.naming import speaker_label

_TURN_RE = re.compile(r"^\*\*[^*\n]+:\*\* (.*)\n\*\*K\.I\.T\.T\.:\*\* (.*)$", re.MULTILINE)


def _one_line(text: str) -> str:
    return " ".join(text.split())


class ConversationLog:
    def __init__(self, vault_path: Path | str, subdir: str = "KITT/Konuşmalar") -> None:
        self._vault = Path(vault_path)
        self._subdir = subdir

    def update_vault(self, vault_path: Path | str) -> None:
        self._vault = Path(vault_path)

    @property
    def folder(self) -> Path:
        return self._vault / self._subdir

    def append(self, user: str, reply: str, origin: str, when: datetime | None = None) -> Path | None:
        if not self._vault.is_dir():
            return None
        now = when or datetime.now()
        path = self.folder / f"{now:%Y-%m-%d}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        header = "" if path.exists() else (
            f"# K.I.T.T. konuşmaları · {now:%Y-%m-%d}\n\nİlgili: [[Projeler]]\n"
        )
        block = f"\n### {now:%H:%M} · {origin}\n**{speaker_label()}:** {_one_line(user)}\n**K.I.T.T.:** {_one_line(reply)}\n"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(header + block)
        return path

    def recent_turns(self, limit: int) -> list[tuple[str, str]]:
        if limit <= 0 or not self.folder.is_dir():
            return []
        turns: list[tuple[str, str]] = []
        for path in sorted(self.folder.glob("????-??-??.md"), reverse=True):
            found = _TURN_RE.findall(path.read_text(encoding="utf-8", errors="ignore"))
            turns = found + turns
            if len(turns) >= limit:
                break
        return turns[-limit:]
