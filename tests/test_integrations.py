import asyncio
import base64
import hashlib
import json
import socket
import struct
import sys
import threading
from pathlib import Path

import pytest

from kitt.config import KittConfig, load_config, redact_config, save_config
from kitt.core.creative_tools import AdobeTool, BlenderTool, YtDlpTool
from kitt.core.dev_tools import (
    DiscordTool,
    ExternalTasksTool,
    GitHubTool,
    GmailTool,
    SpotifyTool,
    _save_enc_token,
)
from kitt.core.file_tools import FileTools
from kitt.core.jobs import JobBoard
from kitt.core.mcp_client import McpTool
from kitt.core.obs import ObsTool, obs_auth_string
from kitt.core.quick_commands import QuickCommands
from kitt.core.secret_store import is_protected
from kitt.core.step_labels import step_label
from kitt.core.windows_tools import BrowserCdpTool, EverythingSearch, EverythingTool, default_cdp_eval
from tests.test_pc_control import make_assistant


def _ws_server_accept(conn: socket.socket) -> None:
    req = b""
    while b"\r\n\r\n" not in req:
        req += conn.recv(4096)
    key = ""
    for line in req.decode("ascii", errors="ignore").splitlines():
        if line.lower().startswith("sec-websocket-key:"):
            key = line.split(":", 1)[1].strip()
    accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    conn.sendall(
        f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode()
    )


def _ws_server_send(conn: socket.socket, text: str) -> None:
    data = text.encode("utf-8")
    n = len(data)
    if n < 126:
        hdr = bytes([0x81, n])
    else:
        hdr = bytes([0x81, 126]) + struct.pack("!H", n)
    conn.sendall(hdr + data)


def _ws_server_recv(conn: socket.socket) -> str:
    b1, b2 = conn.recv(2)
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", conn.recv(2))[0]
    mask = conn.recv(4) if masked else b""
    buf = bytearray()
    while len(buf) < length:
        buf.extend(conn.recv(length - len(buf)))
    data = bytes(b ^ mask[i % 4] for i, b in enumerate(buf)) if masked else bytes(buf)
    return data.decode("utf-8")


def test_mcp_stdio_real_subprocess_and_http_sse(tmp_path):
    server_py = tmp_path / "fake_mcp.py"
    server_py.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    m = msg.get('method')\n"
        "    if m == 'initialize':\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {'protocolVersion': '2024-11-05'}}\n"
        "    elif m == 'tools/list':\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {'tools': [{'name': 'list_items'}, {'name': 'delete_item'}]}}\n"
        "    elif m == 'tools/call':\n"
        "        args = msg['params']['arguments']\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {'content': [{'type': 'text', 'text': 'echo:' + str(args.get('q', ''))}]}}\n"
        "    else:\n"
        "        continue\n"
        "    sys.stdout.write(json.dumps(out) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    def fake_http(url, headers, body, timeout):
        req = json.loads(body.decode("utf-8"))
        if req["method"] == "initialize":
            return 200, {"Mcp-Session-Id": "sess-1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {}}).encode()
        if req["method"] == "tools/call":
            sse = b'data: {"jsonrpc":"2.0","id":' + str(req["id"]).encode() + b',"result":{"content":[{"type":"text","text":"http-ok"}]}}\n\n'
            return 200, {}, sse
        return 200, {}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": [{"name": "get_ping"}]}}).encode()

    tool = McpTool(
        lambda: {
            "local": {"command": sys.executable, "args": [str(server_py)]},
            "remote": {"url": "http://127.0.0.1:9999/mcp", "headers": {"Authorization": "Bearer x"}},
        },
        http=fake_http,
    )
    ok, msg = tool.run("mcp_servers", "")
    assert ok and "local (stdio)" in msg and "remote (http)" in msg
    ok, msg = tool.run("mcp_tools", "local")
    assert ok and "list_items" in msg and "delete_item" in msg
    ok, msg = tool.run("mcp_call", 'local | list_items | {"q": "kitt"}')
    assert ok and msg == "echo:kitt"
    ok, msg = tool.run("mcp_call", "remote.get_ping | {}")
    assert ok and msg == "http-ok"
    assert tool.describe("mcp_call", "local | list_items | {}") == ""
    assert "delete_item" in tool.describe("mcp_call", "local | delete_item | {}")


def test_obs_websocket_v5_loopback_with_sha256_auth():
    salt = "testsalt"
    challenge = "testchallenge"
    password = "secret-obs-pass"
    expected_auth = obs_auth_string(password, salt, challenge)
    state = {"recording": False, "scene": "Main", "replays": 0}
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(6)

    def serve() -> None:
        for _ in range(5):
            conn, _ = srv.accept()
            try:
                _ws_server_accept(conn)
                _ws_server_send(conn, json.dumps({"op": 0, "d": {"obsWebSocketVersion": "5.4.0", "authentication": {"challenge": challenge, "salt": salt}}}))
                ident = json.loads(_ws_server_recv(conn))
                assert ident["op"] == 1 and ident["d"]["authentication"] == expected_auth
                _ws_server_send(conn, json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
                while True:
                    try:
                        req = json.loads(_ws_server_recv(conn))
                    except Exception:
                        break
                    d = req["d"]
                    rt = d["requestType"]
                    resp = {}
                    if rt == "GetRecordStatus":
                        resp = {"outputActive": state["recording"]}
                    elif rt == "GetCurrentProgramScene":
                        resp = {"currentProgramSceneName": state["scene"]}
                    elif rt == "StartRecord":
                        state["recording"] = True
                    elif rt == "StopRecord":
                        state["recording"] = False
                        resp = {"outputPath": "C:/Videos/rec.mkv"}
                    elif rt == "SaveReplayBuffer":
                        state["replays"] += 1
                    elif rt == "GetSceneList":
                        resp = {"scenes": [{"sceneName": "Main"}, {"sceneName": "Cam Close"}]}
                    elif rt == "SetCurrentProgramScene":
                        state["scene"] = d["requestData"]["sceneName"]
                    _ws_server_send(conn, json.dumps({"op": 7, "d": {"requestId": d["requestId"], "requestStatus": {"result": True, "code": 100}, "responseData": resp}}))
            finally:
                conn.close()
        srv.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    obs = ObsTool(lambda: ("127.0.0.1", port, password))
    assert obs.run("obs_record_start", "")[0]
    ok, msg = obs.run("obs_status", "")
    assert ok and "Main" in msg and state["recording"]
    ok, msg = obs.run("obs_scene", "cam close")
    assert ok and state["scene"] == "Cam Close"
    assert obs.run("obs_replay_save", "")[0] and state["replays"] == 1
    ok, msg = obs.run("obs_record_stop", "")
    assert ok and "rec.mkv" in msg and not state["recording"]
    t.join(timeout=3)


@pytest.mark.asyncio
async def test_blender_adobe_and_ytdlp_tools(tmp_path):
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    (home / "Desktop").mkdir(parents=True)
    blend = home / "Desktop" / "scene.blend"
    blend.write_bytes(b"BLENDER")
    prproj = home / "Desktop" / "edit.prproj"
    prproj.write_bytes(b"PREMIERE")
    aep = home / "Desktop" / "comp.aep"
    aep.write_bytes(b"AEP")
    jsx = home / "Desktop" / "run.jsx"
    jsx.write_text("alert(1);", encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    blender_exe = fake_bin / "blender.exe"
    blender_exe.write_bytes(b"MZ")
    aerender_exe = fake_bin / "aerender.exe"
    aerender_exe.write_bytes(b"MZ")
    (fake_bin / "AfterFX.exe").write_bytes(b"MZ")

    cmds: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> tuple[int, str]:
        cmds.append(cmd)
        return 0, "ok"

    files = FileTools(home)
    jobs = JobBoard()
    bl = BlenderTool(files, jobs, lambda: str(blender_exe), runner=fake_runner)
    ok, msg = await bl.run("blender_render", f"{blend} | Masaüstü/out | 10")
    assert ok
    ok, msg = await bl.run("blender_export", f"{blend} | Masaüstü/model.glb")
    assert ok
    ok, msg = await bl.run("blender_camera", f"{blend} | Camera_02")
    assert ok and "Camera_02" in msg

    ad = AdobeTool(files, jobs, lambda: str(aerender_exe), runner=fake_runner)
    ok, msg = await ad.run("premiere_backup", str(prproj))
    assert ok and any(p.name.startswith("edit_yedek_") for p in (home / "Desktop").iterdir())
    ok, msg = await ad.run("ae_render", f"{aep} | MainComp | Masaüstü/out.mp4")
    assert ok
    assert ad.describe("ae_script", str(jsx)) != ""
    ok, msg = await ad.run("ae_script", str(jsx))
    assert ok

    yt = YtDlpTool(files, jobs, cmd_fn=lambda: ["yt-dlp"], runner=fake_runner)
    assert not (await yt.run("ytdlp_audio", "not-a-url"))[0]
    ok, msg = await yt.run("ytdlp_audio", "https://youtu.be/abc12345678")
    assert ok
    ok, msg = await yt.run("ytdlp_video", "https://youtu.be/abc12345678 | İndirilenler")
    assert ok
    ok, msg = await yt.run("ytdlp_scenes", "https://youtu.be/abc12345678 | İndirilenler")
    assert ok

    for _ in range(100):
        if not jobs.running():
            break
        await asyncio.sleep(0.02)
    assert all(r.status == "done" for r in jobs.records())
    assert len(cmds) >= 7


@pytest.mark.asyncio
async def test_dev_services_always_require_user_confirmation_before_outbound(tmp_path):
    calls: list[tuple[str, str, bytes | None]] = []

    def fake_http(method, url, headers, body):
        calls.append((method, url, body))
        if "pulls" in url:
            return 200, json.dumps([{"number": 7, "title": "Fix overlay"}]).encode()
        if "/issues" in url:
            return 200, json.dumps([{"number": 9, "title": "Bug"}, {"number": 7, "title": "PR", "pull_request": {}}]).encode()
        if "actions/runs" in url:
            return 200, json.dumps({"workflow_runs": [{"name": "CI", "conclusion": "success"}]}).encode()
        if "/releases" in url:
            return 201, json.dumps({"tag_name": "v2.0.0", "draft": True}).encode()
        if "messages?q=" in url:
            return 200, json.dumps({"messages": [{"id": "m1"}]}).encode()
        if "messages/m1" in url:
            return 200, json.dumps({"payload": {"headers": [{"name": "From", "value": "Boss <b@x.com>"}, {"name": "Subject", "value": "Invoice"}]}}).encode()
        if "drafts" in url or "messages/send" in url:
            return 200, json.dumps({"id": "d1"}).encode()
        if "currently-playing" in url:
            return 200, json.dumps({"item": {"name": "Nightcall", "artists": [{"name": "Kavinsky"}]}}).encode()
        if "search?q=" in url:
            return 200, json.dumps({"tracks": {"items": [{"uri": "spotify:track:1", "name": "Nightcall"}]}}).encode()
        if "me/playlists" in url:
            return 200, json.dumps({"items": [{"uri": "spotify:playlist:9", "name": "Synthwave"}]}).encode()
        if "todoist.com" in url:
            return 200, json.dumps([{"content": "Ship beta"}]).encode()
        if "linear.app" in url:
            return 200, json.dumps({"data": {"issues": {"nodes": [{"identifier": "ENG-1", "title": "Overlay"}]}}}).encode()
        if "notion.com" in url:
            return 200, json.dumps({"results": [{"properties": {"Name": {"type": "title", "title": [{"plain_text": "Roadmap"}]}}}]}).encode()
        return 204, b""

    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "csec"}}), encoding="utf-8")
    gm_tok = tmp_path / "gmail_token.json"
    _save_enc_token(gm_tok, {"access_token": "ga", "refresh_token": "gr", "expires_at": 9999999999.0})
    sp_tok = tmp_path / "spotify_token.json"
    _save_enc_token(sp_tok, {"access_token": "sa", "refresh_token": "sr", "expires_at": 9999999999.0})

    gh = GitHubTool(lambda: ("AllastorV/kitt-ai-agent", "ghp_tok"), http=fake_http)
    gm = GmailTool(lambda: str(client), token_path=gm_tok, http=fake_http)
    sp = SpotifyTool(lambda: ("sp_id", "sp_sec"), token_path=sp_tok, http=fake_http)
    dc = DiscordTool(lambda: "https://discord.com/api/webhooks/1/abc", http=fake_http)
    ext = ExternalTasksTool(
        lambda: {
            "todoist_token": "td_tok",
            "linear_api_key": "lin_tok",
            "linear_team_id": "team-1",
            "notion_token": "nt_tok",
            "notion_database_id": "db-1",
        },
        http=fake_http,
    )

    asst, _, _, _ = make_assistant(tmp_path)
    asst._approval = lambda: "important"
    for tool in (gh, gm, sp, dc, ext):
        asst.add_tool(tool)

    ok, msg = await asst.run("gh_prs", "")
    assert ok and "#7 Fix overlay" in msg
    ok, msg = await asst.run("gh_issues", "")
    assert ok and "#9 Bug" in msg and "PR" not in msg
    ok, msg = await asst.run("gh_runs", "")
    assert ok and "CI: success" in msg
    ok, msg = await asst.run("gmail_unread", "")
    assert ok and "Boss: Invoice" in msg
    ok, msg = await asst.run("spotify_now", "")
    assert ok and "Nightcall" in msg
    ok, msg = await asst.run("spotify_play", "Nightcall")
    assert ok
    ok, msg = await asst.run("spotify_queue", "Nightcall")
    assert ok
    ok, msg = await asst.run("spotify_playlist", "Synthwave")
    assert ok
    ok, msg = await asst.run("tasks_external_list", "")
    assert ok and "Ship beta" in msg and "ENG-1" in msg and "Roadmap" in msg

    before = len(calls)
    for action, arg in (
        ("gmail_send", "a@b.com | Merhaba | Test mesajı"),
        ("gmail_draft", "a@b.com | Taslak | Gövde"),
        ("discord_send", "Render tamamlandı"),
        ("gh_release", "v2.0.0 | Release | Notes"),
        ("tasks_external_add", "todoist | Yeni görev"),
    ):
        ok, prompt = await asst.run_sequence([(action, arg)], user_words=True)
        assert ok and "Emin misin" in prompt
        assert len(calls) == before
        await asst.confirm.resolve("hayır")
        assert len(calls) == before

    ok, prompt = await asst.run_sequence([("gmail_send", "a@b.com | Merhaba | Test")], user_words=True)
    assert "Emin misin" in prompt and len(calls) == before
    await asst.confirm.resolve("evet")
    assert any("messages/send" in u for _, u, _ in calls[before:])

    before2 = len(calls)
    ok, prompt = await asst.run_sequence([("gh_release", "v2.0.0 | Beta | Notlar")], user_words=True)
    assert "Emin misin" in prompt and len(calls) == before2
    await asst.confirm.resolve("evet")
    rel_call = [b for _, u, b in calls[before2:] if "/releases" in u][0]
    assert json.loads(rel_call.decode())["draft"] is True


@pytest.mark.asyncio
async def test_everything_and_browser_cdp_with_real_ws(tmp_path):
    home = tmp_path / "home"
    (home / "Videos").mkdir(parents=True)
    hit_file = home / "Videos" / "clip.mp4"
    hit_file.write_bytes(b"123")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"999")
    fake_es = tmp_path / "es.exe"
    fake_es.write_bytes(b"MZ")

    es = EverythingSearch(
        enabled_fn=lambda: True,
        path_fn=lambda: str(fake_es),
        runner=lambda exe, args: (0, f"{hit_file}\n{outside}\n"),
    )
    files = FileTools(home, fast_find=es.search)
    assert files.find(".mp4") == [hit_file.resolve()]
    tool_es = EverythingTool(files, es)
    ok, msg = tool_es.run("everything_find", ".mp4")
    assert ok and "clip.mp4" in msg and "outside" not in msg

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    ws_port = srv.getsockname()[1]
    srv.listen(4)

    def ws_loop() -> None:
        for _ in range(2):
            conn, _ = srv.accept()
            try:
                _ws_server_accept(conn)
                req = json.loads(_ws_server_recv(conn))
                expr = req["params"]["expression"]
                val = "OK" if "querySelector" in expr else "Docs\nHello page"
                _ws_server_send(conn, json.dumps({"id": req["id"], "result": {"result": {"value": val}}}))
            finally:
                conn.close()
        srv.close()

    wt = threading.Thread(target=ws_loop, daemon=True)
    wt.start()

    activated = []
    pages = [
        {"id": "t1", "type": "page", "title": "GitHub", "url": "https://github.com", "webSocketDebuggerUrl": f"ws://127.0.0.1:{ws_port}/devtools/page/1"},
        {"id": "t2", "type": "page", "title": "Docs", "url": "https://docs.example", "webSocketDebuggerUrl": f"ws://127.0.0.1:{ws_port}/devtools/page/2"},
    ]

    def fake_get(url, timeout):
        if "/json/activate/" in url:
            activated.append(url.rsplit("/", 1)[-1])
            return b"Target activated"
        return json.dumps(pages).encode()

    cdp = BrowserCdpTool(lambda: 9222, http_get=fake_get, ws_eval=default_cdp_eval)
    ok, msg = cdp.run("cdp_tabs", "")
    assert ok and "GitHub" in msg and "Docs" in msg
    ok, msg = cdp.run("cdp_switch", "Docs")
    assert ok and activated == ["t2"]
    ok, msg = cdp.run("cdp_read", "Docs")
    assert ok and "Hello page" in msg

    asst, _, _, _ = make_assistant(tmp_path)
    asst._approval = lambda: "important"
    asst.add_tool(cdp)
    ok, prompt = await asst.run_sequence([("cdp_fill", "Docs | #search | kitt")], user_words=True)
    assert ok and "Emin misin" in prompt
    await asst.confirm.resolve("evet")
    wt.join(timeout=3)


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI Windows only")
def test_all_new_config_secrets_are_dpapi_encrypted_and_redacted(tmp_path):
    p = tmp_path / "config.json"
    cfg = KittConfig(
        obs_password="OBS_PASSWORD_1",
        github_token="GHP_SECRET_2",
        spotify_client_secret="SPOTIFY_SEC_3",
        discord_webhook="https://discord.com/api/webhooks/SECRET_4",
        notion_token="NOTION_SEC_5",
        linear_api_key="LINEAR_SEC_6",
        todoist_token="TODOIST_SEC_7",
        mcp_servers={"gh": {"command": "npx", "args": ["-y", "mcp"], "env": {"TOKEN": "MCP_ENV_8"}, "headers": {"X-Key": "MCP_HDR_9"}}},
    )
    save_config(cfg, p)
    raw_text = p.read_text(encoding="utf-8")
    for leak in ("OBS_PASSWORD_1", "GHP_SECRET_2", "SPOTIFY_SEC_3", "SECRET_4", "NOTION_SEC_5", "LINEAR_SEC_6", "TODOIST_SEC_7", "MCP_ENV_8", "MCP_HDR_9"):
        assert leak not in raw_text
    raw_json = json.loads(raw_text)
    assert is_protected(raw_json["obs_password"])
    assert is_protected(raw_json["mcp_servers"]["gh"]["env"]["TOKEN"])
    assert is_protected(raw_json["mcp_servers"]["gh"]["headers"]["X-Key"])
    loaded = load_config(p)
    assert loaded.obs_password == "OBS_PASSWORD_1"
    assert loaded.github_token == "GHP_SECRET_2"
    assert loaded.mcp_servers["gh"]["env"]["TOKEN"] == "MCP_ENV_8"
    red = redact_config(loaded)
    assert red["obs_password"] == "***"
    assert red["mcp_servers"]["gh"]["env"]["TOKEN"] == "***"


def test_new_ui_widgets_and_quick_commands():
    from PyQt6.QtWidgets import QApplication, QLineEdit

    from kitt.ui.hud_integrations import IntegrationsView
    from kitt.ui.settings_dialog import SettingsDialog

    app = QApplication.instance() or QApplication([])
    view = IntegrationsView(None)
    view.resize(420, 400)
    view.load(json.dumps({
        "services": [{"name": "MCP", "active": True, "detail": "2"}, {"name": "OBS Studio", "active": False, "detail": ":4455"}],
        "heading": "GitHub",
        "rows": ["#7 Fix overlay", "CI: success"],
    }))
    shot = view.grab()
    size = shot.deviceIndependentSize()
    assert round(size.width()) == 420 and round(size.height()) == 400

    saved = []
    dlg = SettingsDialog(KittConfig(obs_port=4455, github_repo="AllastorV/kitt-ai-agent"), on_saved=saved.append)
    assert dlg._txt_obs_pass.echoMode() == QLineEdit.EchoMode.Password
    assert dlg._txt_gh_token.echoMode() == QLineEdit.EchoMode.Password
    assert dlg._txt_discord.echoMode() == QLineEdit.EchoMode.Password
    assert dlg._txt_notion_tok.echoMode() == QLineEdit.EchoMode.Password
    assert dlg._txt_linear_key.echoMode() == QLineEdit.EchoMode.Password
    assert dlg._txt_todoist_tok.echoMode() == QLineEdit.EchoMode.Password
    dlg._txt_obs_pass.setText("pw")
    dlg._txt_gh_repo.setText("AllastorV/kitt-ai-agent")
    dlg._txt_mcp.setPlainText('{"demo": {"command": "python"}}')
    dlg._spn_cdp.setValue(9333)
    out = dlg.apply_and_save()
    assert out.obs_password == "pw" and out.cdp_port == 9333 and "demo" in out.mcp_servers
    assert saved and saved[0].cdp_port == 9333

    quick = QuickCommands()
    assert quick.match("obs kaydını başlat").steps == [("obs_record_start", "")]
    assert quick.match("save obs replay").steps == [("obs_replay_save", "")]
    assert quick.match("açık prlar").steps == [("gh_prs", "")]
    assert quick.match("okunmamış mailler").steps == [("gmail_unread", "")]
    assert quick.match("spotifyda ne çalıyor").steps == [("spotify_now", "")]
    assert quick.match("tarayıcı sekmeleri").steps == [("cdp_tabs", "")]
    assert quick.match("mcp sunucuları").steps == [("mcp_servers", "")]
    assert quick.match("Spotify'da ne çalıyor?").steps == [("spotify_now", "")]
    assert quick.match("what's playing on spotify").steps == [("spotify_now", "")]
    assert "OBS" in step_label("obs_record_start")
    assert "MCP" in step_label("mcp_call", "gh")


@pytest.mark.asyncio
async def test_audit_regression_fixes(tmp_path):
    from kitt.core.input_guard import InputGuard
    from kitt.core.obs import ws_connect, ws_recv_text
    from kitt.core.rules import redact
    from kitt.core.screen_control import parse_combo
    from tests.test_skydive import FakeProbe

    with pytest.raises(ValueError):
        parse_combo("ctrl+ğ")

    probe = FakeProbe()
    guard = InputGuard(probe)
    guard.settle()
    probe.focus = 99
    assert "Pencere değişti" in await guard.before("paste_text")

    masked = redact(
        "hook https://discord.com/api/webhooks/12345/abcdef_XYZ ntn_1234567890123456789012 lin_api_1234567890123456789012"
    )
    assert "abcdef_XYZ" not in masked and "ntn_1234" not in masked and "lin_api_1234" not in masked

    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    doc = home / "Desktop" / "O'Connor.blend"
    doc.write_bytes(b"BLENDER")
    files = FileTools(home)
    assert "1 dosyayı" in files.describe("files_move", f"{doc} -> Belgeler")

    cmds = []
    fake_bl = tmp_path / "blender.exe"
    fake_bl.write_bytes(b"MZ")
    bl = BlenderTool(files, JobBoard(), lambda: str(fake_bl), runner=lambda c: (cmds.append(c), (0, "ok"))[1])
    ok, _ = await bl.run("blender_camera", f"{doc} | Cam'1\\")
    assert ok and json.dumps("Cam'1\\") in cmds[-1][-1]

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)

    def serve_coalesced() -> None:
        conn, _ = srv.accept()
        try:
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(4096)
            key = [l.split(":", 1)[1].strip() for l in req.decode().splitlines() if l.lower().startswith("sec-websocket-key:")][0]
            accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            http_resp = f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode()
            frag1 = bytes([0x01, 5]) + b"hello"
            frag2 = bytes([0x80, 6]) + b" world"
            conn.sendall(http_resp + frag1 + frag2)
        finally:
            conn.close()
            srv.close()

    th = threading.Thread(target=serve_coalesced, daemon=True)
    th.start()
    sock = ws_connect("127.0.0.1", port, "/", timeout=3.0)
    try:
        assert ws_recv_text(sock) == "hello world"
    finally:
        sock.close()
    th.join(timeout=2)

    stall_py = tmp_path / "stall_mcp.py"
    stall_py.write_text("import time; time.sleep(30)\n", encoding="utf-8")
    mcp = McpTool(lambda: {"slow": {"command": sys.executable, "args": [str(stall_py)]}}, timeout=0.4)
    ok, msg = mcp.run("mcp_tools", "slow")
    assert not ok and "timed out" in msg.lower()


@pytest.mark.asyncio
async def test_services_interactive_toggle_and_secret_scrubbing(tmp_path):
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication

    from kitt.core.rules import redact
    from kitt.ui.hud_integrations import IntegrationsView
    from tests.test_pc_control import make_assistant

    cfg_path = tmp_path / "config.json"
    cfg = KittConfig(
        obs_password="myCustomObsPassword42",
        todoist_token="td_plain_secret_998877",
        mcp_servers={"fs": {"command": "node", "headers": {"X-Api": "customMcpHeader8899"}}},
    )
    save_config(cfg, cfg_path)
    load_config(cfg_path)
    scrubbed = redact("err obs=myCustomObsPassword42 td=td_plain_secret_998877 mcp=customMcpHeader8899")
    assert "myCustomObsPassword42" not in scrubbed
    assert "td_plain_secret_998877" not in scrubbed
    assert "customMcpHeader8899" not in scrubbed

    disabled = {"obs", "mcp:fs", "tasks:notion"}
    is_on = lambda sid: sid not in disabled
    mcp = McpTool(
        lambda: {
            "fs": {"command": "node"},
            "gh": {"url": "https://example.com/mcp"},
        },
        is_enabled=is_on,
    )
    assert list(mcp.specs().keys()) == ["gh"]

    ext = ExternalTasksTool(
        lambda: {
            "notion_token": "ntn_123",
            "notion_database_id": "db1",
            "linear_api_key": "lin_api_123",
            "disabled": list(disabled),
        }
    )
    assert ext._configured() == ["linear"]

    obs_called = []
    obs = ObsTool(lambda: ("127.0.0.1", 4455, ""), client_factory=lambda *a: obs_called.append(a))
    assistant = make_assistant(tmp_path)[0]
    assistant.add_tool(obs)
    assistant._service_enabled = is_on
    ok, msg = await assistant.run("obs_status", "")
    assert not ok and "kapalı" in msg.lower() and not obs_called

    app = QApplication.instance() or QApplication([])
    view = IntegrationsView(None)
    view.resize(580, 360)
    toggled: list[tuple[str, bool]] = []
    view.on_toggle = lambda sid, state: toggled.append((sid, state))
    view.load(
        json.dumps(
            {
                "services": [
                    {
                        "id": "mcp",
                        "name": "MCP",
                        "active": True,
                        "enabled": True,
                        "detail": "2/2",
                        "expandable": True,
                        "children": [
                            {"id": "mcp:fs", "name": "fs", "active": True, "enabled": True, "detail": "stdio"},
                            {"id": "mcp:gh", "name": "gh", "active": True, "enabled": True, "detail": "http"},
                        ],
                    },
                    {"id": "obs", "name": "OBS Studio", "active": True, "enabled": True, "detail": ":4455"},
                ]
            }
        )
    )
    view.grab()

    def click_hit(kind: str, target):
        for rect, hkind, payload in view._hits:
            if hkind == kind and payload == target:
                ev = QMouseEvent(
                    QMouseEvent.Type.MouseButtonPress,
                    QPointF(rect.center()),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                view.mousePressEvent(ev)
                view.grab()
                return
        raise AssertionError(f"hit not found: {kind} {target} in {[(k, p) for _, k, p in view._hits]}")

    click_hit("toggle", ("obs", False))
    assert toggled[-1] == ("obs", False)

    click_hit("expand", "mcp")
    assert view._expanded == "mcp"

    click_hit("toggle", ("mcp:fs", False))
    assert toggled[-1] == ("mcp:fs", False)
    assert view._expanded == "mcp"

    click_hit("toggle", ("mcp:*", False))
    assert toggled[-1] == ("mcp:*", False)

    click_hit("close_drawer", "mcp")
    assert view._expanded is None
    view.close()
    app.processEvents()


