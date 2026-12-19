from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import uuid
from typing import Any, Callable

from kitt.core.i18n import t
from kitt.core.windows import fold

OBS_ACTIONS = frozenset({"obs_status", "obs_record_start", "obs_record_stop", "obs_scene", "obs_replay_save"})


def obs_auth_string(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode("utf-8")).digest()).decode("ascii")
    return base64.b64encode(hashlib.sha256((secret + challenge).encode("utf-8")).digest()).decode("ascii")


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("WebSocket closed")
        buf.extend(chunk)
    return bytes(buf)


def ws_send_frame(sock: socket.socket, opcode: int, payload: bytes) -> None:
    mask = os.urandom(4)
    length = len(payload)
    header = bytearray([0x80 | (opcode & 0x0F)])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def ws_send_text(sock: socket.socket, text: str) -> None:
    ws_send_frame(sock, 0x1, text.encode("utf-8"))


def ws_recv_text(sock: socket.socket) -> str:
    chunks = bytearray()
    collecting = False
    while True:
        first, second = _recv_exact(sock, 2)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _recv_exact(sock, 8))[0]
        mask = _recv_exact(sock, 4) if masked else b""
        data = _recv_exact(sock, length)
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if opcode == 0x8:
            raise ConnectionError("WebSocket closed")
        if opcode == 0x9:
            ws_send_frame(sock, 0xA, data[:125])
            continue
        if opcode == 0xA:
            continue
        if opcode == 0x1:
            chunks = bytearray(data)
            collecting = True
            if fin:
                return chunks.decode("utf-8", errors="replace")
        elif opcode == 0x0 and collecting:
            chunks.extend(data)
            if fin:
                return chunks.decode("utf-8", errors="replace")


def ws_connect(host: str, port: int, path: str = "/", timeout: float = 5.0) -> socket.socket:
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = bytearray()
        while not buf.endswith(b"\r\n\r\n"):
            b = sock.recv(1)
            if not b:
                raise ConnectionError("WebSocket handshake failed")
            buf.extend(b)
            if len(buf) > 16384:
                raise ConnectionError("WebSocket header too large")
        status_line = bytes(buf).split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if " 101 " not in status_line:
            raise ConnectionError(status_line)
        return sock
    except Exception:
        sock.close()
        raise


class ObsClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 4455, password: str = "", timeout: float = 5.0) -> None:
        self.host = host or "127.0.0.1"
        self.port = int(port or 4455)
        self.password = password or ""
        self.timeout = timeout
        self._sock: socket.socket | None = None

    def __enter__(self) -> "ObsClient":
        self._sock = ws_connect(self.host, self.port, "/", self.timeout)
        try:
            hello = json.loads(ws_recv_text(self._sock))
            if hello.get("op") != 0:
                raise RuntimeError("OBS hello missing")
            d = hello.get("d") or {}
            identify_data: dict[str, Any] = {"rpcVersion": 1}
            auth = d.get("authentication")
            if isinstance(auth, dict) and auth.get("challenge") and auth.get("salt"):
                identify_data["authentication"] = obs_auth_string(self.password, auth["salt"], auth["challenge"])
            ws_send_text(self._sock, json.dumps({"op": 1, "d": identify_data}))
            identified = json.loads(ws_recv_text(self._sock))
            if identified.get("op") != 2:
                raise RuntimeError("OBS auth failed")
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def call(self, request_type: str, request_data: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self._sock is not None
        req_id = uuid.uuid4().hex[:12]
        body: dict[str, Any] = {"requestType": request_type, "requestId": req_id}
        if request_data:
            body["requestData"] = request_data
        ws_send_text(self._sock, json.dumps({"op": 6, "d": body}))
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("OBS response timeout")
            self._sock.settimeout(remaining)
            msg = json.loads(ws_recv_text(self._sock))
            if msg.get("op") != 7:
                continue
            data = msg.get("d") or {}
            if data.get("requestId") != req_id:
                continue
            status = data.get("requestStatus") or {}
            if not status.get("result"):
                raise RuntimeError(status.get("comment") or f"OBS error {status.get('code')}")
            return data.get("responseData") or {}


class ObsTool:
    def __init__(
        self,
        settings_fn: Callable[[], tuple[str, int, str]],
        client_factory: Callable[[str, int, str], Any] = ObsClient,
    ) -> None:
        self._settings_fn = settings_fn
        self._factory = client_factory

    @property
    def actions(self) -> frozenset[str]:
        return OBS_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return ""

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        host, port, password = self._settings_fn()
        try:
            with self._factory(host, port, password) as client:
                if action == "obs_status":
                    rec = client.call("GetRecordStatus")
                    scene = client.call("GetCurrentProgramScene").get("currentProgramSceneName", "?")
                    state = t("kayıtta") if rec.get("outputActive") else t("beklemede")
                    return True, t("OBS {state}, sahne: {scene}.", state=state, scene=scene)
                if action == "obs_record_start":
                    client.call("StartRecord")
                    return True, t("OBS kaydı başladı.")
                if action == "obs_record_stop":
                    res = client.call("StopRecord")
                    out = res.get("outputPath", "")
                    return True, t("OBS kaydı durduruldu: {path}", path=out) if out else t("OBS kaydı durduruldu.")
                if action == "obs_replay_save":
                    client.call("SaveReplayBuffer")
                    return True, t("OBS son anlar kaydedildi.")
                want = fold(arg or "")
                if not want:
                    return False, t("Hangi OBS sahnesine geçeyim?")
                scenes = [str(s.get("sceneName", "")) for s in (client.call("GetSceneList").get("scenes") or [])]
                picked = next((s for s in scenes if fold(s) == want), "") or next((s for s in scenes if want in fold(s)), "")
                if not picked:
                    return False, t("{name} adında OBS sahnesi bulamadım.", name=arg.strip())
                client.call("SetCurrentProgramScene", {"sceneName": picked})
                return True, t("OBS sahnesi {name} oldu.", name=picked)
        except Exception as exc:
            return False, t("OBS Studio'ya bağlanılamadı: {err}", err=str(exc)[:140])
