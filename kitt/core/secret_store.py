from __future__ import annotations

import base64
import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Iterable

PREFIX = "enc:dpapi:"
_ENTROPY = b"kitt-local-secret-v1"
_UI_FORBIDDEN = 0x01
_SECRETS_LOCK = threading.Lock()
_RUNTIME_SECRETS: tuple[str, ...] = ()


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = (ctypes.c_byte * len(data)).from_buffer_copy(data)
    return _DATA_BLOB(len(data), buf), buf


def _dpapi_protect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    in_blob, _in_buf = _blob(data)
    ent_blob, _ent_buf = _blob(_ENTROPY)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), "KITT", ctypes.byref(ent_blob), None, None, _UI_FORBIDDEN, ctypes.byref(out_blob)
    )
    if not ok:
        raise RuntimeError("DPAPI protect failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    in_blob, _in_buf = _blob(data)
    ent_blob, _ent_buf = _blob(_ENTROPY)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, ctypes.byref(ent_blob), None, None, _UI_FORBIDDEN, ctypes.byref(out_blob)
    )
    if not ok:
        raise RuntimeError("DPAPI unprotect failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def is_protected(value: str) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def protect(value: str) -> str:
    if not value or is_protected(value):
        return value or ""
    if sys.platform != "win32":
        return value
    raw = _dpapi_protect(value.encode("utf-8"))
    return PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect(value: str) -> str:
    if not value:
        return ""
    if not is_protected(value):
        return value
    if sys.platform != "win32":
        return ""
    try:
        raw = base64.b64decode(value[len(PREFIX) :].encode("ascii"))
        return _dpapi_unprotect(raw).decode("utf-8")
    except Exception:
        return ""


def protect_fields(data: dict, keys: tuple[str, ...]) -> dict:
    out = dict(data)
    for key in keys:
        val = out.get(key)
        if isinstance(val, str) and val:
            out[key] = protect(val)
    return out


def unprotect_fields(data: dict, keys: tuple[str, ...]) -> tuple[dict, bool]:
    out = dict(data)
    had_plain = False
    for key in keys:
        val = out.get(key)
        if isinstance(val, str) and val:
            if not is_protected(val):
                had_plain = True
            out[key] = unprotect(val)
    return out, had_plain


def register_secrets(values: Iterable[str]) -> None:
    cleaned = sorted({v for v in values if isinstance(v, str) and len(v) >= 6}, key=len, reverse=True)
    with _SECRETS_LOCK:
        global _RUNTIME_SECRETS
        _RUNTIME_SECRETS = tuple(cleaned)


def scrub_secrets(text: str, mask: str) -> str:
    if not text:
        return text
    with _SECRETS_LOCK:
        secrets = _RUNTIME_SECRETS
    out = text
    for secret in secrets:
        if secret in out:
            out = out.replace(secret, mask)
    return out
