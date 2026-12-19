from __future__ import annotations

import ctypes
import threading
from typing import Callable

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_QUIT = 0x0012
WM_SYNC = 0x8001
VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
VK_CONTROL = 0x11
LLKHF_INJECTED = 0x10
_QUIET_KEYS = frozenset({VK_ESCAPE, VK_RETURN, 0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5})


def _real_down(message: int, flags: int) -> bool:
    return message in (WM_KEYDOWN, WM_SYSKEYDOWN) and not flags & LLKHF_INJECTED


def is_stop_key(message: int, vk: int, flags: int) -> bool:
    return _real_down(message, flags) and vk == VK_ESCAPE


def is_confirm_key(message: int, vk: int, flags: int, ctrl_down: bool) -> bool:
    return _real_down(message, flags) and vk == VK_RETURN and ctrl_down


def counts_as_typing(message: int, vk: int, flags: int) -> bool:
    return _real_down(message, flags) and vk not in _QUIET_KEYS


class EscWatcher:
    def __init__(
        self,
        on_escape: Callable[[], None],
        on_confirm: Callable[[], bool] | None = None,
        counter=None,
    ) -> None:
        self._on_escape = on_escape
        self._on_confirm = on_confirm
        self._counter = counter
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._want = False
        self._closed = False
        self._proc = None
        self.armed = False

    def arm(self) -> None:
        self._set(True)

    def disarm(self) -> None:
        self._set(False)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._want = False
            tid = self._thread_id
        if tid:
            ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)

    def _set(self, want: bool) -> None:
        with self._lock:
            if self._closed:
                return
            self._want = want
            if self._thread is None:
                if want:
                    self._thread = threading.Thread(target=self._run, name="kitt-esc", daemon=True)
                    self._thread.start()
                return
            tid = self._thread_id
        if tid:
            ctypes.windll.user32.PostThreadMessageW(tid, WM_SYNC, 0, 0)

    def _run(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        hook = None

        def proc(code: int, wparam: int, lparam: int) -> int:
            if code >= 0:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                message, vk, flags = int(wparam), int(info.vkCode), int(info.flags)
                if is_stop_key(message, vk, flags):
                    consumed = True
                    try:
                        res = self._on_escape()
                        if res is False:
                            consumed = False
                    except Exception:
                        pass
                    if consumed:
                        return 1
                if self._on_confirm is not None and is_confirm_key(
                    message, vk, flags, bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                ):
                    try:
                        if self._on_confirm():
                            return 1
                    except Exception:
                        pass
                elif self._counter is not None and counts_as_typing(message, vk, flags):
                    self._counter.bump()
            return user32.CallNextHookEx(hook, code, wparam, lparam)

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self._proc = HOOKPROC(proc)
        module = kernel32.GetModuleHandleW(None)

        def sync() -> None:
            nonlocal hook
            with self._lock:
                want = self._want
            if want and not hook:
                hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, module, 0)
            elif not want and hook:
                user32.UnhookWindowsHookEx(hook)
                hook = None
            self.armed = bool(hook)

        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        with self._lock:
            self._thread_id = kernel32.GetCurrentThreadId()
            closed = self._closed
        if closed:
            return
        sync()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_SYNC:
                    sync()
                    continue
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if hook:
                user32.UnhookWindowsHookEx(hook)
            self.armed = False
