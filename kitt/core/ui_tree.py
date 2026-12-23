from __future__ import annotations

import asyncio
import ctypes
import os
import queue
import re
import threading
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from kitt.core.windows import fold

MAX_CONTROLS = 400
CALL_TIMEOUT_S = 2.0
_ROLE_NAMES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50007: "listitem",
    50011: "menuitem", 50013: "radio", 50019: "tab", 50024: "treeitem", 50031: "splitbutton",
}
_SUFFIX_WORDS = (
    "butonuna", "butonunu", "butonu", "butona", "buton",
    "dugmesine", "dugmesini", "dugmesi", "dugmeye", "dugme",
    "sekmesine", "sekmesini", "sekmesi", "sekmeye",
    "linkine", "linkini", "linki",
    "baglantisina", "baglantisini", "baglantisi",
    "simgesine", "simgesini", "simgesi",
    "menusune", "menusunu", "menusu",
    "kutusuna", "kutusunu", "kutusu",
    "ogesine", "ogesini", "ogesi",
    "button", "tab", "link", "icon", "menu", "item", "checkbox", "box",
)
_CASE_TAILS = ("ya", "ye", "na", "ne", "a", "e", "yi", "yu", "i", "u")


@dataclass(frozen=True)
class Control:
    name: str
    role: str
    rect: tuple[int, int, int, int]
    invokable: bool = False
    pattern: str = "Invoke"
    ref: Any = field(default=None, compare=False, repr=False)

    @property
    def center(self) -> tuple[int, int]:
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2


class UiTree(Protocol):
    def controls(self) -> list[Control]: ...
    def invoke(self, control: Control) -> bool: ...
    def name_at(self, x: int, y: int) -> str: ...
    def window(self) -> int: ...


def norm_name(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", fold(text or "").replace("'", " ").replace("’", " "))
    return " ".join(cleaned.replace("_", " ").split())


def target_words(phrase: str) -> str:
    words = norm_name(phrase).split()
    while words and words[0] in ("the", "o", "su", "bu"):
        words = words[1:]
    while len(words) > 1 and words[-1] in _SUFFIX_WORDS:
        words = words[:-1]
    return " ".join(words)


def _variants(phrase: str) -> list[str]:
    base = target_words(phrase)
    if not base:
        return []
    out = [base]
    for tail in _CASE_TAILS:
        if base.endswith(tail) and len(base) - len(tail) >= 2:
            trimmed = base[: -len(tail)].strip()
            if trimmed and trimmed not in out:
                out.append(trimmed)
    return out


def match_control(controls: list[Control], phrase: str) -> Control | None:
    variants = _variants(phrase)
    if not variants:
        return None
    for variant in variants:
        found = [c for c in controls if norm_name(c.name) == variant]
        unique = {(c.name, c.rect) for c in found}
        if len(unique) == 1:
            return found[0]
        if len(unique) > 1:
            return None
    return None


def control_at(controls: list[Control], x: int, y: int) -> Control | None:
    hits = [c for c in controls if c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]]
    return min(hits, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]), default=None)


def ranked(controls: list[Control], limit: int) -> list[Control]:
    seen: set[tuple[str, tuple[int, int, int, int]]] = set()
    out: list[Control] = []
    for c in sorted(controls, key=lambda c: (c.rect[1] // 24, c.rect[0])):
        left, top, right, bottom = c.rect
        if right - left < 4 or bottom - top < 4:
            continue
        key = (c.name, c.rect)
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
        if len(out) >= limit:
            break
    return out


class ComWorker:
    def __init__(self, init: Callable[[], None] | None = None, name: str = "kitt-uia") -> None:
        self._init = init
        self._name = name
        self._jobs: queue.Queue | None = None
        self._lock = threading.Lock()

    def _start(self) -> queue.Queue:
        jobs: queue.Queue = queue.Queue()

        def loop() -> None:
            inited = False
            if self._init is not None:
                try:
                    self._init()
                    inited = True
                except Exception:
                    pass
            try:
                while True:
                    item = jobs.get()
                    if item is None:
                        return
                    fn, fut = item
                    if not fut.set_running_or_notify_cancel():
                        continue
                    try:
                        fut.set_result(fn())
                    except BaseException as exc:
                        fut.set_exception(exc)
            finally:
                if inited and os.name == "nt":
                    try:
                        ctypes.windll.ole32.CoUninitialize()
                    except Exception:
                        pass

        threading.Thread(target=loop, name=self._name, daemon=True).start()
        return jobs

    def submit(self, fn: Callable[[], Any]) -> Future:
        fut: Future = Future()
        with self._lock:
            if self._jobs is None:
                self._jobs = self._start()
            self._jobs.put((fn, fut))
        return fut

    def abandon(self) -> None:
        with self._lock:
            jobs, self._jobs = self._jobs, None
        if jobs is not None:
            jobs.put(None)

    async def call(self, fn: Callable[[], Any], timeout: float = CALL_TIMEOUT_S) -> Any:
        fut = self.submit(fn)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(fut), timeout)
        except asyncio.TimeoutError:
            self.abandon()
            raise


_PRESS_ORDER = (
    ("Invoke", "Invoke", None),
    ("Toggle", "Toggle", frozenset({"checkbox", "button"})),
    ("SelectionItem", "Select", frozenset({"tab", "radio"})),
    ("ExpandCollapse", "Expand", frozenset({"combobox", "splitbutton", "menuitem"})),
)


class UiaTree:
    def __init__(self, own=None) -> None:
        self._tls = threading.local()
        self._own = own

    def _client(self):
        uia = getattr(self._tls, "uia", None)
        mod = getattr(self._tls, "mod", None)
        if uia is None:
            import comtypes.client

            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as gen_mod

            mod = gen_mod
            uia = comtypes.client.CreateObject(gen_mod.CUIAutomation, interface=gen_mod.IUIAutomation)
            self._tls.uia = uia
            self._tls.mod = mod
        return uia, mod

    def window(self) -> int:
        if self._own is not None and self._own.leased():
            return self._own.window()
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return 0 if pid.value == os.getpid() else int(hwnd)

    def controls(self) -> list[Control]:
        hwnd = self.window()
        if not hwnd:
            return []
        uia, mod = self._client()
        roots = [hwnd]
        if self._own is not None and self._own.leased():
            roots += [h for h in self._own.surfaces() if h != hwnd]
        cache = uia.CreateCacheRequest()
        for prop in (
            mod.UIA_NamePropertyId, mod.UIA_ControlTypePropertyId, mod.UIA_BoundingRectanglePropertyId,
            mod.UIA_IsEnabledPropertyId, mod.UIA_IsOffscreenPropertyId,
            *(getattr(mod, f"UIA_Is{name}PatternAvailablePropertyId") for name, _, _ in _PRESS_ORDER),
        ):
            cache.AddProperty(prop)
        condition = uia.CreateAndCondition(
            uia.CreatePropertyCondition(mod.UIA_IsControlElementPropertyId, True),
            uia.CreatePropertyCondition(mod.UIA_IsEnabledPropertyId, True),
        )
        out: list[Control] = []
        for handle in roots:
            found = uia.ElementFromHandle(handle).FindAllBuildCache(mod.TreeScope_Descendants, condition, cache)
            self._collect(found, mod, out)
        return out

    def _collect(self, found, mod, out: list[Control]) -> None:
        for index in range(min(found.Length, MAX_CONTROLS * 4)):
            if len(out) >= MAX_CONTROLS:
                return
            el = found.GetElement(index)
            role = _ROLE_NAMES.get(int(el.CachedControlType))
            name = (el.CachedName or "").strip()
            if role is None or not name or el.CachedIsOffscreen:
                continue
            box = el.CachedBoundingRectangle
            rect = (int(box.left), int(box.top), int(box.right), int(box.bottom))
            pattern = next((
                pattern for pattern, _, roles in _PRESS_ORDER
                if (roles is None or role in roles)
                and el.GetCachedPropertyValue(getattr(mod, f"UIA_Is{pattern}PatternAvailablePropertyId"))
            ), "")
            out.append(Control(name[:80], role, rect, bool(pattern), pattern, el))

    def invoke(self, control: Control) -> bool:
        if not control.invokable or control.ref is None:
            return False
        _, mod = self._client()
        pattern = control.ref.GetCurrentPattern(getattr(mod, f"UIA_{control.pattern}PatternId"))
        if pattern is None:
            return False
        method = next(call for name, call, _ in _PRESS_ORDER if name == control.pattern)
        getattr(pattern.QueryInterface(getattr(mod, f"IUIAutomation{control.pattern}Pattern")), method)()
        return True

    def name_at(self, x: int, y: int) -> str:
        if self._own is not None and self._own.leased():
            control = control_at(self.controls(), x, y)
            return control.name if control is not None else ""
        uia, mod = self._client()
        from ctypes import wintypes

        el = uia.ElementFromPoint(wintypes.POINT(int(x), int(y)))
        walker = uia.ControlViewWalker
        for _ in range(4):
            if el is None:
                return ""
            name = (el.CurrentName or "").strip()
            if name and int(el.CurrentControlType) in _ROLE_NAMES:
                return name[:80]
            el = walker.GetParentElement(el)
        return ""


def com_init() -> None:
    import comtypes

    comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)


class UiReader:
    def __init__(self, tree: UiTree | None, worker: ComWorker | None = None) -> None:
        self.tree = tree
        self._worker = worker or ComWorker(com_init if tree is not None and isinstance(tree, UiaTree) else None)

    @property
    def available(self) -> bool:
        return self.tree is not None

    async def _call(self, fn: Callable[[], Any], fallback: Any) -> Any:
        if self.tree is None:
            return fallback
        try:
            return await self._worker.call(fn)
        except Exception:
            return fallback

    async def controls(self) -> list[Control]:
        return await self._call(self.tree.controls, []) if self.tree else []

    async def window(self) -> int:
        return await self._call(self.tree.window, 0) if self.tree else 0

    async def invoke(self, control: Control) -> bool:
        return await self._call(lambda: self.tree.invoke(control), False) if self.tree else False

    async def name_at(self, x: int, y: int) -> str:
        return await self._call(lambda: self.tree.name_at(x, y), "") if self.tree else ""

    async def find(self, phrase: str) -> Control | None:
        return match_control(await self.controls(), phrase)


def default_tree(own=None) -> UiTree | None:
    if os.name != "nt":
        return None
    try:
        import comtypes
    except Exception:
        return None
    return UiaTree(own)
