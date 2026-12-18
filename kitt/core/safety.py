from __future__ import annotations

import asyncio
import datetime
import os
import re
import shutil
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from kitt.core.i18n import language, t


def quarantine_name() -> str:
    return "_to_delete" if language() == "en" else "_silinecekler"


class SafetyAction(Enum):
    ALLOW = "allow"
    QUARANTINE_DELETE = "quarantine_delete"
    REQUIRE_APPROVAL = "require_approval"


@dataclass(frozen=True)
class SafetyDecision:
    action: SafetyAction
    reason: str
    matched_rule: str


_DELETE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("rm", re.compile(r"(^|[;&|]\s*|\s)rm(\s|$)", re.IGNORECASE)),
    ("del", re.compile(r"(^|[;&|]\s*|\s)(del|erase|ri)(\s|$)", re.IGNORECASE)),
    ("rmdir", re.compile(r"(^|[;&|]\s*|\s)(rmdir|rd)(\s|$)", re.IGNORECASE)),
    ("remove-item", re.compile(r"\bremove-item\b", re.IGNORECASE)),
    ("shutil.rmtree", re.compile(r"\bshutil\.rmtree\b", re.IGNORECASE)),
    ("os-remove", re.compile(r"\b(os\.remove|os\.unlink)\b", re.IGNORECASE)),
    ("path-unlink", re.compile(r"\.unlink\s*\(", re.IGNORECASE)),
    ("git-clean", re.compile(r"\bgit\b.*\bclean\b", re.IGNORECASE)),
]

_APPROVAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("git-push", re.compile(r"\bgit\b.*\bpush\b", re.IGNORECASE)),
    ("deploy", re.compile(r"\b(wrangler|vercel|netlify)\s+deploy\b", re.IGNORECASE)),
    ("gh-release", re.compile(r"\bgh\s+release\b", re.IGNORECASE)),
    ("publish", re.compile(r"\b(npm|pnpm|cargo)\s+publish\b", re.IGNORECASE)),
    ("twine-upload", re.compile(r"\btwine\s+upload\b", re.IGNORECASE)),
    ("docker-push", re.compile(r"\bdocker\s+push\b", re.IGNORECASE)),
    ("disk-format", re.compile(r"\b(diskpart|mkfs(\.\w+)?|format\s+[a-z]:)", re.IGNORECASE)),
    ("registry", re.compile(r"\breg(\.exe)?\s+(add|delete|import)\b", re.IGNORECASE)),
    ("power", re.compile(r"\bshutdown(\.exe)?\s+[/-]\w|\b(restart-computer|stop-computer)\b", re.IGNORECASE)),
    ("exec-policy", re.compile(r"\bset-executionpolicy\b", re.IGNORECASE)),
    ("pipe-to-shell", re.compile(r"\b(curl|wget|iwr|invoke-webrequest|irm|invoke-restmethod)\b[^\n]*\|\s*(sh|bash|zsh|iex|invoke-expression|python3?|pwsh|powershell)\b", re.IGNORECASE)),
    ("encoded-shell", re.compile(r"\b(powershell|pwsh)(\.exe)?\b[^\n]*\s-(e|enc|encodedcommand)\s", re.IGNORECASE)),
    ("credential-store", re.compile(r"\b(cmdkey|vaultcmd|security\s+find-generic-password)\b", re.IGNORECASE)),
    ("ssh-keys", re.compile(r"(\.ssh[\\/](id_|authorized_keys)|\.aws[\\/]credentials|\.git-credentials)", re.IGNORECASE)),
]


def classify_action(text: str) -> SafetyDecision:
    for name, pattern in _DELETE_PATTERNS:
        if pattern.search(text):
            return SafetyDecision(
                action=SafetyAction.QUARANTINE_DELETE,
                reason=t("Kalıcı silme yasak; dosya {folder} klasörüne taşınmalı.", folder=quarantine_name()),
                matched_rule=name,
            )
    for name, pattern in _APPROVAL_PATTERNS:
        if pattern.search(text):
            return SafetyDecision(
                action=SafetyAction.REQUIRE_APPROVAL,
                reason=t("Dışa giden veya geri dönüşsüz işlem onay gerektirir."),
                matched_rule=name,
            )
    return SafetyDecision(action=SafetyAction.ALLOW, reason="", matched_rule="")


def move_to_quarantine(
    target: Path,
    quarantine_base: Path | None = None,
    today: str | None = None,
) -> Path:
    source = Path(target)
    if not source.exists():
        raise FileNotFoundError(str(source))
    if quarantine_base is None:
        quarantine_base = Path.home() / "Desktop" / quarantine_name()
    day_folder = quarantine_base / (today or datetime.date.today().isoformat())
    day_folder.mkdir(parents=True, exist_ok=True)
    dest = day_folder / source.name
    counter = 1
    while dest.exists():
        dest = day_folder / f"{source.stem}_{counter}{source.suffix}"
        counter += 1
    shutil.move(str(source), str(dest))
    return dest


class ApprovalGate:
    def __init__(self) -> None:
        self._pending: dict[str, tuple[str, asyncio.Future[bool]]] = {}

    def pending_ids(self) -> list[str]:
        return list(self._pending.keys())

    async def request_approval(
        self, req_id: str, summary: str, timeout_s: float = 300.0
    ) -> bool:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending[req_id] = (summary, fut)
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending.pop(req_id, None)

    def resolve(self, req_id: str, approved: bool) -> bool:
        entry = self._pending.get(req_id)
        if not entry:
            return False
        _, fut = entry
        if fut.done():
            return False
        fut.set_result(bool(approved))
        return True


SHELL_DELETE_RE = re.compile(
    r"(?i)(?:^|[\s;&|(\"'{])(?:remove-item|ri|rm|rmdir|rd|del|erase)(?=$|[\s;&|)\"'}])"
)

DELETE_SHIMS = ("rm", "del", "erase", "rd", "rmdir", "rimraf", "shred")

_GUARD_PY = '''import re
import subprocess
import sys

PATTERN = re.compile({pattern!r})


def blocked(args):
    return bool(PATTERN.search(" ".join(args)))


if __name__ == "__main__":
    real, args = sys.argv[1], sys.argv[2:]
    if blocked(args):
        sys.stderr.write({note!r} + "\\n")
        sys.exit(1)
    sys.exit(subprocess.call([real] + args))
'''


def shell_command_deletes(args: list[str]) -> bool:
    return bool(SHELL_DELETE_RE.search(" ".join(args)))


def _python_cli() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def ensure_safety_shims(shim_dir: Path) -> Path:
    shim_dir.mkdir(parents=True, exist_ok=True)
    folder = quarantine_name()
    note = (
        f"Permanent delete is blocked. Move the file to %USERPROFILE%\\Desktop\\{folder} instead."
        if language() == "en"
        else f"Kalici silme yasak. Dosyayi %USERPROFILE%\\Desktop\\{folder} altina tasiyin."
    )
    for name in DELETE_SHIMS:
        (shim_dir / f"{name}.cmd").write_text(
            "@echo off\r\n"
            f"echo {note} 1>&2\r\n"
            "exit /b 1\r\n",
            encoding="utf-8",
        )
    shim_resolved = str(shim_dir.resolve()).lower()
    filtered_path = os.pathsep.join(
        p for p in os.environ.get("PATH", "").split(os.pathsep) if p and str(Path(p).resolve()).lower() != shim_resolved
    )
    guard = shim_dir / "kitt_guard.py"
    guard.write_text(_GUARD_PY.format(pattern=SHELL_DELETE_RE.pattern, note=note), encoding="utf-8")
    shells = {
        "powershell": shutil.which("powershell", path=filtered_path)
        or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
        "pwsh": shutil.which("pwsh", path=filtered_path),
    }
    for name, real in shells.items():
        if not real:
            continue
        (shim_dir / f"{name}.cmd").write_text(
            "@echo off\r\n"
            f"\"{_python_cli()}\" \"{guard}\" \"{real}\" %*\r\n",
            encoding="utf-8",
        )
    real_git = shutil.which("git", path=filtered_path) or r"C:\Program Files\Git\cmd\git.exe"
    git_cmd = shim_dir / "git.cmd"
    git_cmd.write_text(
        "@echo off\r\n"
        "for %%A in (%*) do (\r\n"
        "  if /I \"%%~A\"==\"push\" (\r\n"
        "    if not \"%KITT_ALLOW_PUSH%\"==\"1\" (\r\n"
        "      echo git push onaysiz engellendi. 1>&2\r\n"
        "      exit /b 1\r\n"
        "    )\r\n"
        "  )\r\n"
        ")\r\n"
        f"\"{real_git}\" %*\r\n",
        encoding="utf-8",
    )
    return shim_dir
