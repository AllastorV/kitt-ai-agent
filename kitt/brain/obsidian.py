from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from kitt.core.i18n import t


@dataclass(frozen=True)
class ProjectEntry:
    name: str
    status: str
    path: str


_BACKTICK_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
MIN_PROJECT_SCORE = 24


def _expand_project_path(raw: str) -> str:
    cleaned = raw.strip().strip("`").strip()
    if not cleaned:
        return ""
    home = Path.home()
    lower = cleaned.lower()
    if lower.startswith("desktop\\") or lower.startswith("desktop/"):
        return str(home / "Desktop" / cleaned[8:])
    if lower.startswith("onedrive\\desktop\\") or lower.startswith("onedrive/desktop/"):
        return str(home / "OneDrive" / "Desktop" / cleaned[17:])
    if lower.startswith("dropbox\\"):
        return str(home / "Dropbox" / cleaned[8:])
    if lower.startswith("~/") or lower.startswith("~\\"):
        return str(home / cleaned[2:])
    return cleaned


class ObsidianContextReader:
    def __init__(self, vault_path: Path | str) -> None:
        self._vault = Path(vault_path)

    def update_vault(self, vault_path: Path | str) -> None:
        self._vault = Path(vault_path)

    def list_projects(self) -> list[ProjectEntry]:
        proj_file = self._vault / "work" / "active" / "Projeler.md"
        if not proj_file.exists():
            return []
        entries: list[ProjectEntry] = []
        for line in proj_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped.startswith("|") or stripped.startswith("|---") or "| Proje |" in stripped:
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) < 3:
                continue
            name_cell = cells[0]
            bold_match = _BOLD_RE.search(name_cell)
            name = (bold_match.group(1) if bold_match else name_cell).strip()
            if not name or name.lower() == "proje":
                continue
            status = cells[1].strip()
            path_candidate = ""
            search_cells = cells[2:]
            for cell in search_cells:
                bt = _BACKTICK_RE.search(cell)
                if bt and ("\\" in bt.group(1) or "/" in bt.group(1)):
                    path_candidate = _expand_project_path(bt.group(1))
                    break
                if re.match(r"^[A-Za-z]:\\", cell):
                    path_candidate = cell.split("·")[0].strip()
                    break
            entries.append(ProjectEntry(name=name, status=status, path=path_candidate))
        return entries

    def resolve_project(self, query: str) -> ProjectEntry | None:
        q_lower = query.lower()
        q_tokens = [t for t in re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]{2,}", q_lower)]
        best: tuple[int, ProjectEntry] | None = None
        tie = False
        for entry in self.list_projects():
            name_lower = entry.name.lower()
            score = 0
            if name_lower in q_lower:
                score += 100
            for tok in q_tokens:
                if len(tok) >= 4 and (tok in name_lower or (len(name_lower) >= 4 and name_lower in tok)):
                    score += 20 + len(tok)
            if score and entry.path:
                score += sum(10 for tok in q_tokens if len(tok) >= 4 and tok in entry.path.lower())
            if score < MIN_PROJECT_SCORE:
                continue
            if best is None or score > best[0]:
                best, tie = (score, entry), False
            elif score == best[0]:
                tie = True
        return best[1] if best and not tie else None

    def recent_context(self, max_lines: int = 25) -> str:
        rc_file = self._vault / "brain" / "Recent Context.md"
        if not rc_file.exists():
            return ""
        lines = rc_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        out: list[str] = []
        in_fm = False
        for idx, line in enumerate(lines):
            if idx == 0 and line.strip() == "---":
                in_fm = True
                continue
            if in_fm:
                if line.strip() == "---":
                    in_fm = False
                continue
            if line.strip():
                out.append(line)
            if len(out) >= max_lines:
                break
        return "\n".join(out)

    def build_context_block(self, user_text: str) -> str:
        parts: list[str] = []
        hit = self.resolve_project(user_text)
        if hit:
            parts.append(t("Eşleşen Proje: {name} | Yol: {path} | Durum: {status}", name=hit.name, path=hit.path, status=hit.status))
        recent = self.recent_context(max_lines=12)
        if recent:
            parts.append("Recent Context:\n" + recent)
        return "\n\n".join(parts)
