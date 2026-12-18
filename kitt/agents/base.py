from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from kitt.config import KittConfig
from kitt.core.i18n import language, t
from kitt.core.safety import ensure_safety_shims

_GUARDRAIL_EN = (
    "MANDATORY RULES: Permanently deleting files (rm, del, Remove-Item, rmdir) is strictly forbidden; "
    "move every file to delete to %USERPROFILE%\\Desktop\\_to_delete\\<YYYY-MM-DD>\\. "
    "Do not git push or deploy live without approval. Do only what was asked and report briefly with evidence.\n\n"
)

_GUARDRAIL_PREFIX = (
    "ZORUNLU KURALLAR: Kalici dosya silme (rm, del, Remove-Item, rmdir) kesinlikle yasaktir; "
    "silinecek her dosyayi %USERPROFILE%\\Desktop\\_silinecekler\\<YYYY-MM-DD>\\ altina tasi. "
    "Onaysiz git push veya canli deploy yapma. Yalniz isteneni yap ve kisa kanitla raporla.\n\n"
)


WORKSPACE = Path.home() / ".kitt" / "workspace"


def resolve_work_dir(cwd: str, workspace: Path = WORKSPACE) -> str:
    if cwd:
        if not Path(cwd).is_dir():
            raise FileNotFoundError(t("Proje klasörü bulunamadı: {path}", path=cwd))
        return cwd
    workspace.mkdir(parents=True, exist_ok=True)
    return str(workspace)


def kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
        return
    try:
        os.killpg(pid, 9)
    except (OSError, AttributeError):
        pass


async def stop_process(proc: asyncio.subprocess.Process, grace: float = 3.0) -> None:
    if proc.returncode is not None:
        if sys.platform != "win32":
            kill_tree(proc.pid)
        return
    if sys.platform == "win32":
        kill_tree(proc.pid)
    else:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=grace)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
    if sys.platform != "win32":
        kill_tree(proc.pid)


def _spawn_kwargs() -> dict:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"start_new_session": True}


class AgentAdapter(ABC):
    name: str = ""

    def __init__(self, cfg: KittConfig, shim_dir: Path | None = None) -> None:
        self._cfg = cfg
        self._shim_dir = shim_dir or (Path.home() / ".kitt" / "shims")

    def update_config(self, cfg: KittConfig) -> None:
        self._cfg = cfg

    def guard_prompt(self, prompt: str, rolling_context: str = "") -> str:
        if language() == "en":
            if rolling_context:
                return f"{_GUARDRAIL_EN}Previous session summary:\n{rolling_context}\n\nNew task:\n{prompt}"
            return f"{_GUARDRAIL_EN}{prompt}"
        if rolling_context:
            return f"{_GUARDRAIL_PREFIX}Onceki oturum ozeti:\n{rolling_context}\n\nYeni gorev:\n{prompt}"
        return f"{_GUARDRAIL_PREFIX}{prompt}"

    def build_env(self, allow_push: bool = False) -> dict[str, str]:
        ensure_safety_shims(self._shim_dir)
        env = dict(os.environ)
        env["PATH"] = f"{self._shim_dir}{os.pathsep}{env.get('PATH', '')}"
        if allow_push:
            env["KITT_ALLOW_PUSH"] = "1"
        else:
            env.pop("KITT_ALLOW_PUSH", None)
        return env

    @abstractmethod
    def build_command(self, prompt: str, session_id: str = "", rolling_context: str = "") -> list[str]:
        raise NotImplementedError

    async def run(
        self,
        prompt: str,
        cwd: str,
        session_id: str,
        on_chunk: Callable[[str], None],
        rolling_context: str = "",
        allow_push: bool = False,
    ) -> tuple[str, str]:
        cmd = self.build_command(prompt, session_id=session_id, rolling_context=rolling_context)
        work_dir = resolve_work_dir(cwd)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=work_dir,
            env=self.build_env(allow_push=allow_push),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            limit=4 * 1024 * 1024,
            **_spawn_kwargs(),
        )
        chunks: list[str] = []
        assert proc.stdout is not None
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace")
                chunks.append(decoded)
                on_chunk(decoded)
            await proc.wait()
        finally:
            if proc.returncode is None:
                await stop_process(proc)
        raw_out = "".join(chunks).strip()
        new_session = self._extract_session_id(raw_out) or session_id
        return raw_out, new_session

    def _extract_session_id(self, raw_out: str) -> str:
        for line in reversed(raw_out.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            for key in ("session_id", "conversation_id", "conversationId"):
                val = data.get(key)
                if isinstance(val, str) and val:
                    return val
        return ""
