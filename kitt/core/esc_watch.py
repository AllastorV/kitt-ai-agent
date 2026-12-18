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
LLKHF_INJECTED = 0x10


def is_stop_key(message: int, vk: int, flags: int) -> bool:
    return message in (WM_KEYDOWN, WM_SYSKEYDOWN) and vk == VK_ESCAPE and not flags & LLKHF_INJECTED


class EscWatcher:
    def __init__(self, on_escape: Callable[[], None]) -> None:
        self._on_escape = on_escape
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
                if is_stop_key(int(wparam), int(info.vkCode), int(info.flags)):
                    try:
                        self._on_escape()
                    except Exception:
                        pass
                    return 1
            return user32.CallNextHookEx(hook, code, wparam, lparam)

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
