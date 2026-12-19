from __future__ import annotations

import fnmatch
import os
import shutil
from pathlib import Path
from typing import Callable

from kitt.core.i18n import t
from kitt.core.windows import fold

FILE_ACTIONS = frozenset({"folder_create", "file_find", "files_copy", "files_move"})
MAX_RESULTS = 200
MAX_SHOWN = 12
MAX_VISITS = 60000
MAX_DEPTH = 7
_SKIP = frozenset({"appdata", "node_modules", ".git", "$recycle.bin", "__pycache__", ".cache", "venv", ".venv"})
_PLACES = {
    "masaustu": "Desktop", "desktop": "Desktop",
    "belgeler": "Documents", "documents": "Documents", "dokumanlar": "Documents",
    "indirilenler": "Downloads", "downloads": "Downloads", "indirmeler": "Downloads",
    "resimler": "Pictures", "pictures": "Pictures",
    "videolar": "Videos", "videos": "Videos",
    "muzik": "Music", "music": "Music",
}


def split_pair(arg: str) -> tuple[str, str]:
    for sep in ("->", "=>", "|"):
        if sep in arg:
            left, right = arg.split(sep, 1)
            return left.strip(), right.strip()
    return arg.strip(), ""


def pattern_of(query: str) -> str:
    q = query.strip().strip("\"'")
    if not q:
        return ""
    if any(c in q for c in "*?"):
        return q.lower()
    if q.startswith(".") and " " not in q:
        return "*" + q.lower()
    return "*" + q.lower() + "*"


class FileTools:
    def __init__(
        self,
        home: Path | None = None,
        copy: Callable[[Path, Path], object] = shutil.copy2,
        move: Callable[[Path, Path], object] = shutil.move,
        fast_find: Callable[[str, Path], list[Path] | None] | None = None,
    ) -> None:
        self.home = (home or Path.home()).resolve()
        self._copy = copy
        self._move = move
        self._fast_find = fast_find
        self.last: list[Path] = []

    @property
    def actions(self) -> frozenset[str]:
        return FILE_ACTIONS

    def _place(self, name: str) -> Path:
        local = self.home / name
        cloud = self.home / "OneDrive" / name
        return cloud if not local.exists() and cloud.exists() else local

    def resolve(self, text: str) -> Path | None:
        raw = text.strip().strip("\"'").replace("\\", "/")
        if not raw:
            return None
        head, _, rest = raw.partition("/")
        place = _PLACES.get(fold(head))
        if place is not None:
            base = self._place(place)
            path = base / rest if rest else base
        elif Path(raw).is_absolute() or (len(raw) > 1 and raw[1] == ":"):
            path = Path(raw)
        else:
            path = self._place("Desktop") / raw
        try:
            path = path.resolve()
        except OSError:
            return None
        if path != self.home and self.home not in path.parents:
            return None
        return path

    def find(self, query: str, root: Path | None = None, use_fast: bool = True) -> list[Path]:
        pattern = pattern_of(query)
        if not pattern:
            return []
        start = root or self.home
        if use_fast and self._fast_find is not None:
            fast = self._fast_find(query, start)
            if fast is not None:
                return fast
        found: list[Path] = []
        visits = 0
        base_depth = len(start.parts)
        for folder, dirs, files in os.walk(start):
            visits += len(files) + len(dirs)
            depth = len(Path(folder).parts) - base_depth
            dirs[:] = [d for d in dirs if d.lower() not in _SKIP and not d.startswith(".")] if depth < MAX_DEPTH else []
            for name in files:
                if fnmatch.fnmatch(name.lower(), pattern):
                    found.append(Path(folder) / name)
                    if len(found) >= MAX_RESULTS:
                        return found
            if visits > MAX_VISITS:
                break
        return found

    def _listing(self, paths: list[Path]) -> str:
        shown = [str(p.relative_to(self.home)) if self.home in p.parents else str(p) for p in paths[:MAX_SHOWN]]
        more = len(paths) - len(shown)
        text = "; ".join(shown)
        return text + (t(" ve {n} tane daha", n=more) if more > 0 else "")

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "folder_create":
            path = self.resolve(arg)
            if path is None:
                return False, t("Klasörü yalnız kullanıcı klasörünün içinde açabilirim.")
            path.mkdir(parents=True, exist_ok=True)
            return True, t("{name} klasörü hazır.", name=path.name)
        if action == "file_find":
            query, where = split_pair(arg)
            root = self.resolve(where) if where else None
            if where and (root is None or not root.is_dir()):
                return False, t("{name} klasörünü bulamadım.", name=where)
            self.last = self.find(query, root)
            if not self.last:
                return True, t("\"{q}\" için dosya bulamadım.", q=query)
            return True, t("{n} dosya buldum: {list}.", n=len(self.last), list=self._listing(self.last))
        return self._transfer(action, arg)

    def _transfer(self, action: str, arg: str) -> tuple[bool, str]:
        query, target = split_pair(arg)
        dest = self.resolve(target)
        if not query or dest is None:
            return False, t("\"dosya ya da *.uzantı -> hedef klasör\" biçiminde söyle.")
        if query.lower() in ("son", "bunlar", "last", "these"):
            sources = self.last
        else:
            direct = self.resolve(query)
            sources = [direct] if direct is not None and direct.is_file() else self.find(query)
        sources = [p for p in sources if p.is_file() and dest not in p.parents]
        if not sources:
            return False, t("\"{q}\" için dosya bulamadım.", q=query)
        dest.mkdir(parents=True, exist_ok=True)
        done = 0
        for src in sources:
            target_path = dest / src.name
            if target_path.exists():
                continue
            (self._copy if action == "files_copy" else self._move)(src, target_path)
            done += 1
        skipped = len(sources) - done
        verb = t("kopyaladım") if action == "files_copy" else t("taşıdım")
        msg = t("{n} dosyayı {folder} klasörüne {verb}.", n=done, folder=dest.name, verb=verb)
        if skipped:
            msg += " " + t("{n} dosya hedefte zaten vardı, dokunmadım.", n=skipped)
        return True, msg

    def describe(self, action: str, arg: str) -> str:
        if action != "files_move":
            return ""
        query, target = split_pair(arg)
        if query.lower() in ("son", "bunlar", "last", "these"):
            count = len(self.last)
        else:
            direct = self.resolve(query)
            count = 1 if direct is not None and direct.is_file() else len(self.find(query))
        return t("{n} dosyayı {folder} klasörüne taşımak", n=count, folder=target or "?")
