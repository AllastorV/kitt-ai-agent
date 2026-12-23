from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from kitt.core.file_tools import FileTools, MAX_RESULTS, _SKIP, pattern_of
from kitt.core.i18n import t
from kitt.core.obs import ws_connect, ws_recv_text, ws_send_text
from kitt.core.screen_control import Win32Input, parse_combo
from kitt.core.windows import fold

EVERYTHING_ACTIONS = frozenset({"everything_find"})
POWERTOYS_ACTIONS = frozenset({"powertoys_run"})
POWERTOYS_EVENT = r"Local\PowerToysRunInvokeEvent-30f26ad7-d36d-4c0e-ab02-68bb5ff3c4ab"
POWERTOYS_TITLES = ("PowerToys.PowerLauncher", "PowerToys Run")
POWERTOYS_WAIT_S = 3.0
CDP_ACTIONS = frozenset({"cdp_tabs", "cdp_switch", "cdp_read", "cdp_fill"})
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

HttpGetFn = Callable[[str, float], bytes]
WsEvalFn = Callable[[str, str], Any]


def _default_get(url: str, timeout: float = 4.0) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read()


def discover_everything(configured: str = "") -> str:
    if configured and Path(configured).is_file():
        return configured
    hit = shutil.which("es") or shutil.which("es.exe")
    if hit:
        return hit
    for candidate in (
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Everything" / "es.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Everything" / "es.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return ""


def _es_run(exe: str, args: list[str]) -> tuple[int, str]:
    done = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=_NO_WIN)
    return done.returncode, done.stdout


class EverythingSearch:
    def __init__(
        self,
        enabled_fn: Callable[[], bool] = lambda: True,
        path_fn: Callable[[], str] = lambda: "",
        runner: Callable[[str, list[str]], tuple[int, str]] = _es_run,
    ) -> None:
        self._enabled_fn = enabled_fn
        self._path_fn = path_fn
        self._runner = runner

    def available(self) -> str:
        if not self._enabled_fn():
            return ""
        return discover_everything(self._path_fn())

    def search(self, query: str, root: Path, limit: int = MAX_RESULTS) -> list[Path] | None:
        exe = self.available()
        if not exe:
            return None
        pat = pattern_of(query)
        if not pat:
            return []
        try:
            code, out = self._runner(exe, ["/a-d", "-n", str(limit), "-path", str(root), pat])
        except Exception:
            return None
        if code != 0:
            return None
        home = root.resolve()
        found: list[Path] = []
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            p = Path(line)
            try:
                rp = p.resolve()
            except OSError:
                continue
            if (rp == home or home in rp.parents) and rp.is_file():
                rel_parts = rp.relative_to(home).parts[:-1]
                if any(part.lower() in _SKIP or part.startswith(".") for part in rel_parts):
                    continue
                found.append(rp)
                if len(found) >= limit:
                    break
        return found


class EverythingTool:
    def __init__(self, files: FileTools, search: EverythingSearch) -> None:
        self.files = files
        self.search = search

    @property
    def actions(self) -> frozenset[str]:
        return EVERYTHING_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        q = (arg or "").strip()
        if not q:
            return False, t("Ne arayayım?")
        hits = self.search.search(q, self.files.home)
        if hits is None:
            hits = self.files.find(q, use_fast=False)
        self.files.last = hits
        if not hits:
            return True, t("\"{q}\" için dosya bulamadım.", q=q)
        return True, t("{n} dosya buldum: {list}.", n=len(hits), list=self.files._listing(hits))


class PowerToysLauncher:
    def __init__(self, event: str = POWERTOYS_EVENT, titles: tuple[str, ...] = POWERTOYS_TITLES, keyboard: Any = None) -> None:
        self._event = event
        self._titles = titles
        self._keyboard = keyboard or Win32Input()

    def _signal(self, fire: bool) -> bool:
        if sys.platform != "win32":
            return False
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.OpenEventW.restype = ctypes.c_void_p
        kernel32.SetEvent.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenEventW(0x0002, 0, self._event)
        if not handle:
            return False
        try:
            return bool(kernel32.SetEvent(handle)) if fire else True
        finally:
            kernel32.CloseHandle(handle)

    def running(self) -> bool:
        return self._signal(False)

    def show(self) -> bool:
        return self._signal(True)

    def focused(self) -> bool:
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        text = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(user32.GetForegroundWindow(), text, 64)
        return text.value in self._titles

    def clear(self) -> None:
        self._keyboard.keys(parse_combo("ctrl+a"))

    def type_char(self, char: str) -> None:
        self._keyboard.type_text(char)


class PowerToysRunTool:
    def __init__(self, launcher: Any = None, wait_s: float = POWERTOYS_WAIT_S) -> None:
        self._launcher = launcher or PowerToysLauncher()
        self._wait_s = wait_s

    @property
    def actions(self) -> frozenset[str]:
        return POWERTOYS_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    def available(self) -> bool:
        return self._launcher.running()

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        query = " ".join("".join(c if c.isprintable() else " " for c in arg or "").split())
        if not query:
            return False, t("Ne arayayım?")
        if not self._launcher.running():
            return False, t("PowerToys Run çalışmıyor. PowerToys'u açıp PowerToys Run'ı etkinleştir.")
        if not self._launcher.focused():
            self._launcher.show()
            deadline = time.monotonic() + self._wait_s
            while not self._launcher.focused():
                if time.monotonic() >= deadline:
                    return False, t("PowerToys Run penceresi açılmadı.")
                time.sleep(0.05)
        self._launcher.clear()
        for char in query:
            if not self._launcher.focused():
                return False, t("PowerToys Run penceresi kapandı, aramayı yazamadım.")
            self._launcher.type_char(char)
        return True, t("PowerToys Run'da \"{q}\" araması açık.", q=query)


def default_cdp_eval(ws_url: str, expression: str, timeout: float = 5.0) -> Any:
    parsed = urllib.parse.urlsplit(ws_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 9222
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    sock = ws_connect(host, port, path, timeout=timeout)
    try:
        ws_send_text(
            sock,
            json.dumps({
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {"expression": expression, "returnByValue": True},
            }),
        )
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("CDP response timeout")
            sock.settimeout(remaining)
            msg = json.loads(ws_recv_text(sock))
            if msg.get("id") != 1:
                continue
            payload = msg.get("result") or {}
            if payload.get("exceptionDetails"):
                raise RuntimeError(str(payload["exceptionDetails"].get("text") or "JS error"))
            res = payload.get("result") or {}
            return res.get("value")
    finally:
        sock.close()


class BrowserCdpTool:
    always_confirm = frozenset({"cdp_fill"})

    def __init__(
        self,
        port_fn: Callable[[], int] = lambda: 9222,
        http_get: HttpGetFn = _default_get,
        ws_eval: WsEvalFn = default_cdp_eval,
    ) -> None:
        self._port_fn = port_fn
        self._get = http_get
        self._eval = ws_eval

    @property
    def actions(self) -> frozenset[str]:
        return CDP_ACTIONS

    def _base(self) -> str:
        port = int(self._port_fn() or 9222)
        return f"http://127.0.0.1:{port}"

    def list_pages(self) -> list[dict[str, Any]]:
        raw = self._get(f"{self._base()}/json", 3.0)
        items = json.loads(raw.decode("utf-8", errors="replace") or "[]")
        return [x for x in items if isinstance(x, dict) and x.get("type") == "page"]

    def _pick_page(self, pages: list[dict[str, Any]], hint: str) -> dict[str, Any] | None:
        if not pages:
            return None
        q = (hint or "").strip()
        if not q:
            return pages[0]
        if q.isdigit():
            idx = int(q) - 1
            return pages[idx] if 0 <= idx < len(pages) else None
        want = fold(q)
        for page in pages:
            if want in fold(str(page.get("title", ""))) or want in fold(str(page.get("url", ""))):
                return page
        return None

    def describe(self, action: str, arg: str) -> str:
        if action != "cdp_fill":
            return ""
        parts = [p.strip() for p in (arg or "").split("|")]
        if len(parts) >= 2:
            return t("Tarayıcıdaki \"{sel}\" alanına \"{val}\" yazmak", sel=parts[-2][:40], val=parts[-1][:50])
        return ""

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        try:
            pages = self.list_pages()
        except Exception:
            return False, t("Tarayıcı CDP portu ({port}) açık değil. Chrome/Brave'i --remote-debugging-port={port} ile başlat.", port=int(self._port_fn() or 9222))
        if not pages:
            return True, t("Açık tarayıcı sekmesi yok.")
        if action == "cdp_tabs":
            lines = [f"{i + 1}. {p.get('title') or p.get('url')}" for i, p in enumerate(pages[:10])]
            return True, t("{n} sekme açık: {list}", n=len(pages), list="; ".join(lines))
        if action == "cdp_switch":
            hit = self._pick_page(pages, arg)
            if hit is None:
                return False, t("\"{name}\" sekmesini bulamadım.", name=arg.strip())
            try:
                self._get(f"{self._base()}/json/activate/{hit['id']}", 3.0)
            except Exception as exc:
                return False, t("Sekmeye geçilemedi: {err}", err=str(exc)[:100])
            return True, t("{title} sekmesine geçildi.", title=hit.get("title") or hit.get("url"))
        if action == "cdp_read":
            hit = self._pick_page(pages, arg)
            if hit is None or not hit.get("webSocketDebuggerUrl"):
                return False, t("Okunacak sekme bulunamadı.")
            try:
                text = self._eval(
                    hit["webSocketDebuggerUrl"],
                    "((document.title||'') + '\\n' + (document.body ? document.body.innerText : '')).slice(0, 1400)",
                )
            except Exception as exc:
                return False, t("Sayfa okunamadı: {err}", err=str(exc)[:120])
            return True, str(text or "").strip() or t("Sayfa boş görünüyor.")
        parts = [p.strip() for p in (arg or "").split("|", 2)]
        if len(parts) < 2:
            return False, t("\"seçici | değer\" veya \"sekme | seçici | değer\" biçiminde söyle.")
        tab_hint, selector, value = (parts[0], parts[1], parts[2]) if len(parts) >= 3 else ("", parts[0], parts[1])
        hit = self._pick_page(pages, tab_hint)
        if hit is None or not hit.get("webSocketDebuggerUrl"):
            return False, t("Hedef sekme bulunamadı.")
        expr = (
            f"(() => {{ const el = document.querySelector({json.dumps(selector)}); "
            "if (!el) return 'MISSING'; el.focus(); "
            f"const v = {json.dumps(value)}; "
            "if (el.isContentEditable) { el.textContent = v; } else { "
            "const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value'); "
            "if (d && d.set) { d.set.call(el, v); } else { el.value = v; } } "
            "el.dispatchEvent(new Event('input', {bubbles:true})); "
            "el.dispatchEvent(new Event('change', {bubbles:true})); return 'OK'; })()"
        )
        try:
            res = self._eval(hit["webSocketDebuggerUrl"], expr)
        except Exception as exc:
            return False, t("Alan doldurulamadı: {err}", err=str(exc)[:120])
        if res == "MISSING":
            return False, t("\"{sel}\" alanı sayfada bulunamadı.", sel=selector)
        if res != "OK":
            return False, t("Alan doldurulamadı: {err}", err=str(res)[:100])
        return True, t("\"{sel}\" alanı dolduruldu.", sel=selector)
