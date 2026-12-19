import asyncio
import json

from kitt.core.creative_tools import BlenderTool
from kitt.core.dev_tools import TODOIST_API, ExternalTasksTool, SpotifyTool, _save_enc_token
from kitt.core.file_tools import FileTools
from kitt.core.jobs import JobBoard
from kitt.core.mcp_client import McpTool, _extract_sse_json, is_read_only_tool
from kitt.core.windows_tools import BrowserCdpTool


def test_read_only_mcp_tools_skip_confirm_but_mixed_names_do_not():
    for name in ("list_items", "get_ping", "status", "search_files", "describe_table"):
        assert is_read_only_tool(name), name
    for name in ("find_and_replace", "status_update", "get_or_create_user", "list_and_delete", "delete_item", "statusbar_set"):
        assert not is_read_only_tool(name), name
    tool = McpTool(lambda: {"local": {"command": "srv"}})
    assert tool.describe("mcp_call", "local | find_and_replace | {}") != ""
    assert tool.describe("mcp_call", "local | status_reset | {}") != ""
    assert tool.describe("mcp_call", "local | list_items | {}") == ""


def test_sse_reply_is_matched_by_request_id():
    raw = (
        b'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":{"tools":[1]}}\n\n'
        b'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
    )
    assert _extract_sse_json(raw, 3)["result"] == {"tools": [1]}
    other = b'data: {"jsonrpc":"2.0","id":9,"result":{"a":1}}\ndata: {"jsonrpc":"2.0","method":"x"}\n'
    assert _extract_sse_json(other)["result"] == {"a": 1}


def test_todoist_uses_api_v1_and_reads_paged_results():
    calls = []

    def http(method, url, headers, body):
        calls.append((method, url))
        if method == "GET":
            return 200, json.dumps({"results": [{"content": "Ship beta"}, {"content": "Test"}], "next_cursor": None}).encode()
        return 200, b"{}"

    tool = ExternalTasksTool(lambda: {"todoist_token": "td"}, http=http)
    ok, msg = tool.run("tasks_external_list", "todoist")
    assert ok and "Ship beta" in msg and "Test" in msg
    ok, _ = tool.run("tasks_external_add", "todoist | Yeni görev")
    assert ok
    assert all(url.startswith(TODOIST_API) for _, url in calls)
    assert "rest/v2" not in "".join(url for _, url in calls)


def test_spotify_queue_sends_an_empty_body(tmp_path):
    sent = []

    def http(method, url, headers, body):
        sent.append((method, url, body))
        if "search?q=" in url:
            return 200, json.dumps({"tracks": {"items": [{"uri": "spotify:track:1", "name": "Nightcall"}]}}).encode()
        return 204, b""

    token = tmp_path / "sp.json"
    _save_enc_token(token, {"access_token": "a", "refresh_token": "r", "expires_at": 9999999999.0})
    tool = SpotifyTool(lambda: ("id", "sec"), token_path=token, http=http)
    ok, _ = tool.run("spotify_queue", "Nightcall")
    assert ok
    method, url, body = sent[-1]
    assert method == "POST" and "me/player/queue" in url and body == b""


def test_blender_script_errors_fail_the_command(tmp_path):
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    blend = home / "Desktop" / "scene.blend"
    blend.write_bytes(b"BLENDER")
    exe = tmp_path / "blender.exe"
    exe.write_bytes(b"MZ")
    cmds = []
    bl = BlenderTool(FileTools(home), JobBoard(), lambda: str(exe), runner=lambda c: (cmds.append(c), (1, "camera"))[1])
    ok, _ = asyncio.run(bl.run("blender_camera", f"{blend} | Kamera"))
    assert not ok
    assert cmds[-1][cmds[-1].index("--python-exit-code") + 1] == "1"
    assert cmds[-1].index("--python-exit-code") < cmds[-1].index("--python-expr")


def test_cdp_fill_uses_the_native_value_setter():
    exprs = []

    def get(url, timeout):
        return json.dumps([{"type": "page", "id": "p1", "title": "Form", "url": "https://x", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/p1"}]).encode()

    def ev(ws, expr):
        exprs.append(expr)
        return "OK"

    cdp = BrowserCdpTool(lambda: 9222, http_get=get, ws_eval=ev)
    ok, _ = cdp.run("cdp_fill", "#email | alp@example.com")
    assert ok
    assert "getOwnPropertyDescriptor" in exprs[-1] and "isContentEditable" in exprs[-1]
    assert json.dumps("alp@example.com") in exprs[-1]
