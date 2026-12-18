from __future__ import annotations

import re
from typing import Callable

_KIND_RE = re.compile(r'"kind"\s*:\s*"([^"]*)"')
_SPOKEN_RE = re.compile(r'"spoken_reply"\s*:\s*"')
_BOUNDARY_RE = re.compile(r"[.!?…](?=\s)")
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "", "f": "", "n": " ", "r": " ", "t": " "}
MIN_SENTENCE_CHARS = 2


class SpokenReplyStream:
    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._buf = ""
        self._kind = ""
        self._start = -1
        self._pos = 0
        self._text = ""
        self._sent = 0
        self._closed = False
        self.spoken: list[str] = []

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def text(self) -> str:
        return self._text

    @property
    def closed(self) -> bool:
        return self._closed

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        self._buf += chunk
        if not self._kind:
            match = _KIND_RE.search(self._buf)
            if match:
                self._kind = match.group(1)
        if self._start < 0:
            match = _SPOKEN_RE.search(self._buf)
            if match is None:
                return
            self._start = self._pos = match.end()
        if not self._closed:
            self._decode()
        self._flush()

    def _decode(self) -> None:
        buf = self._buf
        i = self._pos
        out: list[str] = []
        while i < len(buf):
            ch = buf[i]
            if ch == '"':
                self._closed = True
                i += 1
                break
            if ch != "\\":
                out.append(ch)
                i += 1
                continue
            if i + 1 >= len(buf):
                break
            code = buf[i + 1]
            if code == "u":
                if i + 6 > len(buf):
                    break
                try:
                    out.append(chr(int(buf[i + 2 : i + 6], 16)))
                except ValueError:
                    pass
                i += 6
                continue
            out.append(_ESCAPES.get(code, code))
            i += 2
        self._pos = i
        self._text += "".join(out)

    def _flush(self) -> None:
        if self._kind != "direct_reply":
            return
        pending = self._text[self._sent :]
        cut = 0
        for match in _BOUNDARY_RE.finditer(pending):
            cut = match.end()
        if self._closed:
            cut = len(pending)
        if not cut:
            return
        chunk = " ".join(pending[:cut].split())
        if len(chunk) < MIN_SENTENCE_CHARS and not self._closed:
            return
        self._sent += cut
        if chunk:
            self.spoken.append(chunk)
            self._emit(chunk)
