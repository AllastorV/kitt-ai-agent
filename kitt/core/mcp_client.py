from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from kitt.core.i18n import t

MCP_ACTIONS = frozenset({"mcp_servers", "mcp_tools", "mcp_call"})
PROTOCOL_VERSION = "2024-11-05"
_READ_PREFIXES = ("get_", "list_", "read_", "search_", "find_", "inspect_", "describe_")
_WRITE_WORDS = ("set", "update", "write", "create", "delete", "remove", "replace", "send", "post", "move", "edit", "add", "put", "run", "exec", "kill", "drop", "push", "merge", "close", "reset")
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

HttpFn = Callable[[str, dict[str, str], bytes, float], tuple[int, dict[str, str], bytes]]


def _default_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


@dataclass(frozen=True)
class McpServerSpec:
    name: str
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] | None = None
    url: str = ""
    headers: dict[str, str] | None = None
    enabled: bool = True

    @property
    def transport(self) -> str:
        return "http" if self.url else "stdio"

    @staticmethod
    def from_dict(name: str, data: dict[str, Any]) -> "McpServerSpec":
        raw_args = data.get("args") or []
        return McpServerSpec(
            name=name,
            command=str(data.get("command") or "").strip(),
            args=tuple(str(a) for a in raw_args) if isinstance(raw_args, (list, tuple)) else (),
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()} if isinstance(data.get("env"), dict) else None,
            url=str(data.get("url") or "").strip(),
            headers={str(k): str(v) for k, v in (data.get("headers") or {}).items()} if isinstance(data.get("headers"), dict) else None,
            enabled=bool(data.get("enabled", True)),
        )


def is_read_only_tool(name: str) -> bool:
    low = name.lower()
    if low == "status":
        return True
    if not low.startswith(_READ_PREFIXES):
        return False
    words = low.replace("-", "_").split("_")[1:]
    return not any(word in _WRITE_WORDS for word in words)


def _extract_sse_json(raw: bytes, req_id: int | None = None) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if text.startswith("{"):
        return json.loads(text)
    last: dict[str, Any] = {}
    for line in text.splitlines():
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk and chunk != "[DONE]":
                try:
                    data = json.loads(chunk)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                if req_id is not None and data.get("id") == req_id:
                    return data
                if "result" in data or "error" in data:
                    last = data
    return last


def _format_content(result: dict[str, Any]) -> str:
    items = result.get("content")
    if isinstance(items, list):
        parts = []
        for item in items:
            if isinstance(item, dict):
                if item.get("type") == "text" and item.get("text"):
                    parts.append(str(item["text"]))
                elif item.get("data"):
                    parts.append(f"[{item.get('type', 'data')}]")
        if parts:
            return "\n".join(parts)[:1800]
    if result:
        return json.dumps(result, ensure_ascii=False)[:1800]
    return ""


class StdioMcpSession:
    def __init__(self, spec: McpServerSpec, timeout: float = 20.0) -> None:
        self.spec = spec
        self.timeout = timeout
        self._proc: subprocess.Popen[bytes] | None = None
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._next_id = 1

    def _reader(self, stream) -> None:
        try:
            for line in iter(stream.readline, b""):
                self._lines.put(line)
        finally:
            self._lines.put(None)

    def __enter__(self) -> "StdioMcpSession":
        env = dict(os.environ)
        if self.spec.env:
            env.update(self.spec.env)
        cmd = shutil.which(self.spec.command) or self.spec.command
        self._proc = subprocess.Popen(
            [cmd, *self.spec.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=_NO_WIN,
        )
        threading.Thread(target=self._reader, args=(self._proc.stdout,), daemon=True).start()
        try:
            self.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "kitt", "version": "1.0"},
                },
            )
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc) -> None:
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass

    def _send(self, payload: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(raw)
        self._proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self._proc is not None
        req_id = self._next_id
        self._next_id += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("MCP server timed out")
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError("MCP server timed out") from exc
            if line is None:
                raise RuntimeError("MCP server closed stream")
            try:
                data = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if data.get("id") != req_id:
                continue
            if "error" in data and data["error"] is not None:
                err = data["error"]
                raise RuntimeError(err.get("message", str(err)) if isinstance(err, dict) else str(err))
            return data.get("result") or {}


class HttpMcpSession:
    def __init__(self, spec: McpServerSpec, http: HttpFn = _default_http, timeout: float = 20.0) -> None:
        self.spec = spec
        self._http = http
        self.timeout = timeout
        self._next_id = 1
        self._session_id = ""

    def __enter__(self) -> "HttpMcpSession":
        self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "kitt", "version": "1.0"},
            },
        )
        try:
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                **(self.spec.headers or {}),
            }
            if self._session_id:
                headers["Mcp-Session-Id"] = self._session_id
            self._http(self.spec.url, headers, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8"), self.timeout)
        except Exception:
            pass
        return self

    def __exit__(self, *exc) -> None:
        return None

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **(self.spec.headers or {}),
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        status, resp_headers, raw = self._http(self.spec.url, headers, json.dumps(msg).encode("utf-8"), self.timeout)
        for key, value in resp_headers.items():
            if key.lower() == "mcp-session-id" and value:
                self._session_id = value
        if status >= 400:
            raise RuntimeError(f"HTTP {status}")
        data = _extract_sse_json(raw, req_id)
        if "error" in data and data["error"] is not None:
            err = data["error"]
            raise RuntimeError(err.get("message", str(err)) if isinstance(err, dict) else str(err))
        return data.get("result") or {}


def parse_mcp_call(arg: str) -> tuple[str, str, dict[str, Any]]:
    parts = [p.strip() for p in (arg or "").split("|", 2)]
    if not parts or not parts[0]:
        raise ValueError("format")
    if len(parts) == 1:
        if "." in parts[0]:
            server, tool = parts[0].split(".", 1)
            return server.strip(), tool.strip(), {}
        raise ValueError("format")
    if "." in parts[0] and len(parts) == 2:
        server, tool = parts[0].split(".", 1)
        raw_args = parts[1]
    else:
        server = parts[0]
        tool = parts[1]
        raw_args = parts[2] if len(parts) > 2 else ""
    if not server or not tool:
        raise ValueError("format")
    if not raw_args:
        return server, tool, {}
    parsed = json.loads(raw_args)
    if not isinstance(parsed, dict):
        raise ValueError("args")
    return server, tool, parsed


class McpTool:
    always_confirm = frozenset({"mcp_call"})

    def __init__(
        self,
        servers_fn: Callable[[], dict[str, dict[str, Any]]],
        http: HttpFn = _default_http,
        timeout: float = 20.0,
        is_enabled: Callable[[str], bool] | None = None,
    ) -> None:
        self._servers_fn = servers_fn
        self._http = http
        self._timeout = timeout
        self._is_enabled = is_enabled

    @property
    def actions(self) -> frozenset[str]:
        return MCP_ACTIONS

    def specs(self) -> dict[str, McpServerSpec]:
        if self._is_enabled is not None and not self._is_enabled("mcp"):
            return {}
        raw = self._servers_fn() or {}
        out: dict[str, McpServerSpec] = {}
        for name, cfg in raw.items():
            if isinstance(cfg, dict):
                spec = McpServerSpec.from_dict(str(name), cfg)
                if not spec.enabled or not (spec.command or spec.url):
                    continue
                if self._is_enabled is not None and not self._is_enabled(f"mcp:{spec.name}"):
                    continue
                out[spec.name] = spec
        return out

    def _open(self, spec: McpServerSpec):
        if spec.url:
            return HttpMcpSession(spec, self._http, self._timeout)
        return StdioMcpSession(spec, self._timeout)

    def list_tools(self, server_name: str) -> list[dict[str, Any]]:
        spec = self.specs().get(server_name)
        if spec is None:
            raise KeyError(server_name)
        with self._open(spec) as session:
            result = session.request("tools/list", {})
            return list(result.get("tools") or [])

    def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> str:
        spec = self.specs().get(server_name)
        if spec is None:
            raise KeyError(server_name)
        with self._open(spec) as session:
            result = session.request("tools/call", {"name": tool_name, "arguments": arguments})
            if result.get("isError"):
                raise RuntimeError(_format_content(result) or "MCP error")
            return _format_content(result)

    def describe(self, action: str, arg: str) -> str:
        if action != "mcp_call":
            return ""
        try:
            server, tool, _ = parse_mcp_call(arg)
        except ValueError:
            return ""
        if is_read_only_tool(tool):
            return ""
        return t("{server} MCP sunucusunda {tool} aracını çalıştırmak", server=server, tool=tool)

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        specs = self.specs()
        if action == "mcp_servers":
            if not specs:
                return True, t("Tanımlı MCP sunucusu yok.")
            listing = "; ".join(f"{s.name} ({s.transport})" for s in specs.values())
            return True, t("MCP sunucuları: {list}", list=listing)
        if action == "mcp_tools":
            target = (arg or "").strip()
            names = [target] if target else list(specs.keys())
            if not names:
                return False, t("Tanımlı MCP sunucusu yok.")
            lines = []
            for name in names:
                if name not in specs:
                    return False, t("{name} adında MCP sunucusu yok.", name=name)
                try:
                    tools = self.list_tools(name)
                except Exception as exc:
                    return False, t("MCP sunucusuna bağlanılamadı: {err}", err=str(exc)[:120])
                tool_names = ", ".join(str(item.get("name", "")) for item in tools[:20]) or "-"
                lines.append(f"{name}: {tool_names}")
            return True, "; ".join(lines)
        try:
            server, tool, arguments = parse_mcp_call(arg)
        except ValueError:
            return False, t("\"sunucu | araç | {json}\" biçiminde söyle.")
        if server not in specs:
            return False, t("{name} adında MCP sunucusu yok.", name=server)
        try:
            text = self.call_tool(server, tool, arguments)
        except Exception as exc:
            return False, t("MCP aracı başarısız oldu: {err}", err=str(exc)[:160])
        return True, text or t("{tool} tamamlandı.", tool=tool)
