from __future__ import annotations

import base64
import email.message
import hashlib
import http.server
import json
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Callable

from kitt.config import default_config_path
from kitt.core.gcal import AUTH_URL as GOOGLE_AUTH_URL
from kitt.core.gcal import TOKEN_URL as GOOGLE_TOKEN_URL
from kitt.core.i18n import t
from kitt.core.secret_store import protect_fields, unprotect, unprotect_fields
from kitt.core.windows import fold

GITHUB_ACTIONS = frozenset({"gh_prs", "gh_issues", "gh_runs", "gh_release"})
GMAIL_ACTIONS = frozenset({"gmail_unread", "gmail_search", "gmail_draft", "gmail_send"})
SPOTIFY_ACTIONS = frozenset({"spotify_now", "spotify_play", "spotify_queue", "spotify_playlist"})
DISCORD_ACTIONS = frozenset({"discord_send"})
EXT_TASK_ACTIONS = frozenset({"tasks_external_list", "tasks_external_add"})

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.compose https://www.googleapis.com/auth/gmail.send"
SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API = "https://api.spotify.com/v1"
TODOIST_API = "https://api.todoist.com/api/v1"
SPOTIFY_SCOPE = "user-read-playback-state user-modify-playback-state playlist-read-private"
_TOKEN_SECRET_FIELDS = ("access_token", "refresh_token")
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

HttpFn = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def default_http(method: str, url: str, headers: dict[str, str], body: bytes | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def default_gmail_token_path() -> Path:
    return default_config_path().parent / "gmail_token.json"


def default_spotify_token_path() -> Path:
    return default_config_path().parent / "spotify_token.json"


def _load_enc_token(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    decrypted, had_plain = unprotect_fields(raw, _TOKEN_SECRET_FIELDS)
    if had_plain:
        try:
            _save_enc_token(path, decrypted)
        except OSError:
            pass
    return decrypted


def _save_enc_token(path: Path, token: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(protect_fields(token, _TOKEN_SECRET_FIELDS)), encoding="utf-8")


def _oauth_callback(auth_url: str, state: str, port: int = 0, timeout: float = 180.0) -> tuple[str, str]:
    box: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if "code" not in params and "error" not in params:
                self.send_response(404)
                self.end_headers()
                return
            box["code"] = params.get("code", "")
            box["state"] = params.get("state", "")
            box["error"] = params.get("error", "")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<html><body><h3>K.I.T.T. connected. You can close this tab.</h3></body></html>")

        def log_message(self, *args) -> None:
            return None

    try:
        server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 1.0
    bound = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{bound}/callback"
    webbrowser.open(auth_url.replace("__REDIRECT__", urllib.parse.quote(redirect_uri, safe="")))
    deadline = time.monotonic() + timeout
    try:
        while not box and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if box.get("error"):
        raise RuntimeError(box["error"])
    if not box.get("code") or box.get("state") != state:
        raise RuntimeError("OAuth callback failed")
    return box["code"], redirect_uri


class GitHubTool:
    always_confirm = frozenset({"gh_release"})

    def __init__(
        self,
        settings_fn: Callable[[], tuple[str, str]],
        http: HttpFn = default_http,
    ) -> None:
        self._settings_fn = settings_fn
        self._http = http

    @property
    def actions(self) -> frozenset[str]:
        return GITHUB_ACTIONS

    def _repo(self, arg_repo: str = "") -> str:
        repo, _ = self._settings_fn()
        return (arg_repo or repo or "").strip()

    def _headers(self) -> dict[str, str]:
        _, token = self._settings_fn()
        h = {"Accept": "application/vnd.github+json", "User-Agent": "KITT-desktop/1.0"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        return h

    def _api(self, method: str, endpoint: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
        url = f"https://api.github.com/{endpoint.lstrip('/')}"
        headers = self._headers()
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        if "Authorization" not in headers and shutil.which("gh") and method == "GET":
            try:
                done = subprocess.run(["gh", "api", endpoint], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=_NO_WIN)
                if done.returncode == 0:
                    return 200, json.loads(done.stdout or "{}")
            except Exception:
                pass
        try:
            status, raw = self._http(method, url, headers, body)
        except Exception:
            return 599, {}
        try:
            return status, json.loads(raw.decode("utf-8", errors="replace") or "{}")
        except ValueError:
            return status, {}

    def describe(self, action: str, arg: str) -> str:
        if action != "gh_release":
            return ""
        parts = [p.strip() for p in (arg or "").split("|")]
        tag = parts[0] if parts else "?"
        title = parts[1] if len(parts) > 1 and parts[1] else tag
        return t("GitHub'da {tag} ({title}) sürüm taslağı oluşturmak", tag=tag, title=title)

    def snapshot(self) -> list[str]:
        repo = self._repo()
        if not repo:
            return []
        lines: list[str] = []
        ok_p, msg_p = self.run("gh_prs", repo)
        if ok_p:
            lines.append(msg_p)
        ok_r, msg_r = self.run("gh_runs", repo)
        if ok_r:
            lines.append(msg_r)
        return lines

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        if action == "gh_release":
            parts = [p.strip() for p in (arg or "").split("|")]
            if not parts or not parts[0]:
                return False, t("\"v1.0.0 | başlık | notlar\" biçiminde söyle.")
            repo = self._repo(parts[3] if len(parts) > 3 else "")
            if not repo:
                return False, t("GitHub deposu (sahip/repo) ayarlı değil.")
            tag = parts[0]
            title = parts[1] if len(parts) > 1 and parts[1] else tag
            notes = parts[2] if len(parts) > 2 else ""
            status, data = self._api(
                "POST",
                f"repos/{repo}/releases",
                {"tag_name": tag, "name": title, "body": notes, "draft": True},
            )
            if status >= 400:
                return False, t("GitHub sürüm taslağı oluşturulamadı ({code}).", code=status)
            return True, t("GitHub sürüm taslağı hazır: {tag}", tag=data.get("tag_name") or tag)

        repo = self._repo(arg)
        if not repo:
            return False, t("GitHub deposu (sahip/repo) ayarlı değil.")
        if action == "gh_prs":
            status, data = self._api("GET", f"repos/{repo}/pulls?state=open&per_page=8")
            if status >= 400 or not isinstance(data, list):
                return False, t("GitHub PR listesi alınamadı ({code}).", code=status)
            if not data:
                return True, t("{repo} deposunda açık PR yok.", repo=repo)
            items = "; ".join(f"#{p.get('number')} {p.get('title')}" for p in data[:6])
            return True, t("{n} açık PR: {items}", n=len(data), items=items)
        if action == "gh_issues":
            status, data = self._api("GET", f"repos/{repo}/issues?state=open&per_page=10")
            if status >= 400 or not isinstance(data, list):
                return False, t("GitHub issue listesi alınamadı ({code}).", code=status)
            issues = [i for i in data if "pull_request" not in i]
            if not issues:
                return True, t("{repo} deposunda açık issue yok.", repo=repo)
            items = "; ".join(f"#{i.get('number')} {i.get('title')}" for i in issues[:6])
            return True, t("{n} açık issue: {items}", n=len(issues), items=items)
        status, data = self._api("GET", f"repos/{repo}/actions/runs?per_page=5")
        runs = (data.get("workflow_runs") or []) if isinstance(data, dict) else []
        if status >= 400:
            return False, t("GitHub Actions durumu alınamadı ({code}).", code=status)
        if not runs:
            return True, t("{repo} için çalışma kaydı yok.", repo=repo)
        items = "; ".join(f"{r.get('name')}: {r.get('conclusion') or r.get('status')}" for r in runs[:4])
        return True, t("Son CI koşuları: {items}", items=items)


class GmailTool:
    always_confirm = frozenset({"gmail_send", "gmail_draft"})

    def __init__(
        self,
        client_path_fn: Callable[[], str],
        token_path: Path | None = None,
        http: HttpFn = default_http,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client_path_fn = client_path_fn
        self.token_path = token_path or default_gmail_token_path()
        self._http = http
        self._clock = clock

    @property
    def actions(self) -> frozenset[str]:
        return GMAIL_ACTIONS

    @property
    def configured(self) -> bool:
        p = self._client_path_fn()
        return bool(p) and Path(p).is_file()

    @property
    def connected(self) -> bool:
        return bool(_load_enc_token(self.token_path).get("refresh_token"))

    def disconnect(self) -> None:
        try:
            self.token_path.unlink()
        except OSError:
            pass

    def _client(self) -> tuple[str, str]:
        if not self.configured:
            raise RuntimeError("client")
        data = json.loads(Path(self._client_path_fn()).read_text(encoding="utf-8"))
        info = data.get("installed") or data.get("web") or data
        cid = unprotect(str(info.get("client_id", "")))
        if not cid:
            raise RuntimeError("client_id")
        return cid, unprotect(str(info.get("client_secret", "")))

    def authorize(self) -> None:
        cid, csec = self._client()
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        params = urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": "__REDIRECT__", "response_type": "code",
            "scope": GMAIL_SCOPE, "access_type": "offline", "prompt": "consent",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        }).replace(urllib.parse.quote("__REDIRECT__", safe=""), "__REDIRECT__")
        code, redirect_uri = _oauth_callback(f"{GOOGLE_AUTH_URL}?{params}", state)
        fields = {
            "client_id": cid, "code": code, "code_verifier": verifier,
            "grant_type": "authorization_code", "redirect_uri": redirect_uri,
        }
        if csec:
            fields["client_secret"] = csec
        status, raw = self._http("POST", GOOGLE_TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(fields).encode())
        data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
        if status >= 400 or "access_token" not in data:
            raise RuntimeError(data.get("error_description") or data.get("error") or f"HTTP {status}")
        _save_enc_token(self.token_path, {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token", ""),
            "expires_at": self._clock() + float(data.get("expires_in", 3600)),
        })

    def _access_token(self, force: bool = False) -> str:
        tok = _load_enc_token(self.token_path)
        if not tok.get("refresh_token"):
            raise RuntimeError("not_connected")
        if force or float(tok.get("expires_at", 0)) - 60 <= self._clock():
            cid, csec = self._client()
            fields = {"client_id": cid, "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}
            if csec:
                fields["client_secret"] = csec
            status, raw = self._http("POST", GOOGLE_TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(fields).encode())
            data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            if status >= 400 or "access_token" not in data:
                raise RuntimeError(f"token refresh {status}")
            _save_enc_token(self.token_path, {
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or tok["refresh_token"],
                "expires_at": self._clock() + float(data.get("expires_in", 3600)),
            })
            return str(data["access_token"])
        return str(tok["access_token"])

    def _api(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token(force=attempt > 0)}"}
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload).encode("utf-8")
            status, raw = self._http(method, f"{GMAIL_API}/{path.lstrip('/')}", headers, body)
            if status == 401 and attempt == 0:
                continue
            if status >= 400:
                raise RuntimeError(f"Gmail HTTP {status}")
            return json.loads(raw.decode("utf-8", errors="replace") or "{}")
        raise RuntimeError("Gmail auth failed")

    @staticmethod
    def _encode_mime(to_addr: str, subject: str, body: str) -> str:
        msg = email.message.EmailMessage()
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.set_content(body)
        return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

    def describe(self, action: str, arg: str) -> str:
        parts = [p.strip() for p in (arg or "").split("|", 2)]
        to_addr = parts[0] if parts else "?"
        subject = parts[1] if len(parts) > 1 else "?"
        preview = (parts[2] if len(parts) > 2 else "")[:60]
        if action == "gmail_send":
            return t("{to} adresine \"{sub}\" konulu e-postayı göndermek ({body})", to=to_addr, sub=subject, body=preview)
        if action == "gmail_draft":
            return t("{to} için \"{sub}\" konulu e-posta taslağı oluşturmak", to=to_addr, sub=subject)
        return ""

    def _list_query(self, query: str) -> tuple[bool, str]:
        res = self._api("GET", f"messages?q={urllib.parse.quote(query)}&maxResults=5")
        ids = [m["id"] for m in (res.get("messages") or []) if m.get("id")]
        if not ids:
            return True, t("Eşleşen e-posta yok.")
        rows = []
        for mid in ids[:5]:
            meta = self._api("GET", f"messages/{mid}?format=metadata&metadataHeaders=From&metadataHeaders=Subject")
            hdrs = {h["name"].lower(): h["value"] for h in ((meta.get("payload") or {}).get("headers") or [])}
            sender = (hdrs.get("from") or "?").split("<")[0].strip().strip('"')
            subj = hdrs.get("subject") or t("(konusuz)")
            rows.append(f"{sender}: {subj}")
        return True, t("{n} e-posta: {items}", n=len(rows), items="; ".join(rows))

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        if not self.connected:
            return False, t("Gmail bağlı değil. Ayarlar > Geliştirici & Servisler'den bağlan.")
        try:
            if action == "gmail_unread":
                return self._list_query("is:unread")
            if action == "gmail_search":
                q = (arg or "").strip() or "is:unread"
                return self._list_query(q)
            parts = [p.strip() for p in (arg or "").split("|", 2)]
            if len(parts) < 3 or not parts[0] or not parts[1]:
                return False, t("\"alıcı@mail.com | konu | mesaj\" biçiminde söyle.")
            raw_mime = self._encode_mime(parts[0], parts[1], parts[2])
            if action == "gmail_draft":
                self._api("POST", "drafts", {"message": {"raw": raw_mime}})
                return True, t("{to} için e-posta taslağı kaydedildi.", to=parts[0])
            self._api("POST", "messages/send", {"raw": raw_mime})
            return True, t("E-posta {to} adresine gönderildi.", to=parts[0])
        except Exception as exc:
            return False, t("Gmail işlemi başarısız: {err}", err=str(exc)[:140])


class SpotifyTool:
    def __init__(
        self,
        client_fn: Callable[[], tuple[str, str]],
        token_path: Path | None = None,
        http: HttpFn = default_http,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client_fn = client_fn
        self.token_path = token_path or default_spotify_token_path()
        self._http = http
        self._clock = clock

    @property
    def actions(self) -> frozenset[str]:
        return SPOTIFY_ACTIONS

    @property
    def connected(self) -> bool:
        return bool(_load_enc_token(self.token_path).get("refresh_token"))

    def disconnect(self) -> None:
        try:
            self.token_path.unlink()
        except OSError:
            pass

    def authorize(self) -> None:
        cid, csec = self._client_fn()
        if not cid:
            raise RuntimeError("Spotify Client ID missing")
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        params = urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": "__REDIRECT__", "response_type": "code",
            "scope": SPOTIFY_SCOPE, "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
        }).replace(urllib.parse.quote("__REDIRECT__", safe=""), "__REDIRECT__")
        code, redirect_uri = _oauth_callback(f"{SPOTIFY_AUTH_URL}?{params}", state, port=8888)
        fields = {
            "client_id": cid, "grant_type": "authorization_code",
            "code": code, "redirect_uri": redirect_uri, "code_verifier": verifier,
        }
        if csec:
            fields["client_secret"] = csec
        status, raw = self._http("POST", SPOTIFY_TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(fields).encode())
        data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
        if status >= 400 or "access_token" not in data:
            raise RuntimeError(data.get("error_description") or f"HTTP {status}")
        _save_enc_token(self.token_path, {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token", ""),
            "expires_at": self._clock() + float(data.get("expires_in", 3600)),
        })

    def _access_token(self, force: bool = False) -> str:
        tok = _load_enc_token(self.token_path)
        if not tok.get("refresh_token"):
            raise RuntimeError("not_connected")
        if force or float(tok.get("expires_at", 0)) - 60 <= self._clock():
            cid, csec = self._client_fn()
            fields = {"client_id": cid, "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}
            if csec:
                fields["client_secret"] = csec
            status, raw = self._http("POST", SPOTIFY_TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(fields).encode())
            data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            if status >= 400 or "access_token" not in data:
                raise RuntimeError(f"Spotify refresh {status}")
            _save_enc_token(self.token_path, {
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token") or tok["refresh_token"],
                "expires_at": self._clock() + float(data.get("expires_in", 3600)),
            })
            return str(data["access_token"])
        return str(tok["access_token"])

    def _api(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token(force=attempt > 0)}"}
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload).encode("utf-8")
            if body is None and method in ("POST", "PUT"):
                body = b""
            status, raw = self._http(method, f"{SPOTIFY_API}/{path.lstrip('/')}", headers, body)
            if status == 401 and attempt == 0:
                continue
            if status == 204 or not raw:
                return status, {}
            try:
                return status, json.loads(raw.decode("utf-8", errors="replace") or "{}")
            except ValueError:
                return status, {}
        raise RuntimeError("Spotify auth failed")

    def describe(self, action: str, arg: str) -> str:
        return ""

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        if not self.connected:
            return False, t("Spotify bağlı değil. Ayarlar > Geliştirici & Servisler'den bağlan.")
        try:
            if action == "spotify_now":
                status, data = self._api("GET", "me/player/currently-playing")
                item = data.get("item") if isinstance(data, dict) else None
                if status == 204 or not item:
                    return True, t("Spotify'da şu an çalan parça yok.")
                artists = ", ".join(a.get("name", "") for a in (item.get("artists") or []))
                return True, t("Spotify çalıyor: {track} — {artist}", track=item.get("name", "?"), artist=artists)
            query = (arg or "").strip()
            if not query:
                return False, t("Ne çalayım?")
            if action == "spotify_playlist":
                _, data = self._api("GET", "me/playlists?limit=50")
                items = data.get("items") or []
                want = fold(query)
                hit = next((p for p in items if want in fold(str(p.get("name", "")))), None)
                if not hit:
                    return False, t("{name} çalma listesini bulamadım.", name=query)
                status, _ = self._api("PUT", "me/player/play", {"context_uri": hit["uri"]})
                return (True, t("{name} çalma listesi çalıyor.", name=hit["name"])) if status < 400 else (False, t("Aktif Spotify cihazı bulunamadı."))
            _, found = self._api("GET", f"search?q={urllib.parse.quote(query)}&type=track&limit=1")
            tracks = ((found.get("tracks") or {}).get("items") or [])
            if not tracks:
                return False, t("\"{q}\" için Spotify'da parça bulamadım.", q=query)
            track = tracks[0]
            uri = track["uri"]
            name = track.get("name", query)
            if action == "spotify_queue":
                status, _ = self._api("POST", f"me/player/queue?uri={urllib.parse.quote(uri)}")
                return (True, t("{name} sıraya eklendi.", name=name)) if status < 400 else (False, t("Aktif Spotify cihazı bulunamadı."))
            status, _ = self._api("PUT", "me/player/play", {"uris": [uri]})
            return (True, t("Spotify'da {name} çalıyor.", name=name)) if status < 400 else (False, t("Aktif Spotify cihazı bulunamadı."))
        except Exception as exc:
            return False, t("Spotify hatası: {err}", err=str(exc)[:140])


class DiscordTool:
    always_confirm = frozenset({"discord_send"})

    def __init__(self, webhook_fn: Callable[[], str], http: HttpFn = default_http) -> None:
        self._webhook_fn = webhook_fn
        self._http = http

    @property
    def actions(self) -> frozenset[str]:
        return DISCORD_ACTIONS

    def describe(self, action: str, arg: str) -> str:
        return t("Discord kanalına şu mesajı göndermek: {text}", text=(arg or "").strip()[:80])

    def send_direct(self, content: str) -> bool:
        url = (self._webhook_fn() or "").strip()
        if not url.startswith("https://"):
            return False
        try:
            status, _ = self._http("POST", url, {"Content-Type": "application/json", "User-Agent": "KITT-desktop/1.0"}, json.dumps({"content": content[:1900]}).encode("utf-8"))
            return status < 400
        except Exception:
            return False

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        url = (self._webhook_fn() or "").strip()
        if not url.startswith("https://"):
            return False, t("Discord webhook ayarlı değil. Ayarlar > Geliştirici & Servisler'den gir.")
        text = (arg or "").strip()
        if not text:
            return False, t("Gönderilecek mesaj boş.")
        ok = self.send_direct(text)
        return (True, t("Mesaj Discord'a gönderildi.")) if ok else (False, t("Discord mesajı gönderilemedi."))


class ExternalTasksTool:
    always_confirm = frozenset({"tasks_external_add"})

    def __init__(
        self,
        settings_fn: Callable[[], dict[str, str]],
        http: HttpFn = default_http,
    ) -> None:
        self._settings_fn = settings_fn
        self._http = http

    @property
    def actions(self) -> frozenset[str]:
        return EXT_TASK_ACTIONS

    def _configured(self) -> list[str]:
        cfg = self._settings_fn() or {}
        disabled = set(cfg.get("disabled") or ())
        if "tasks" in disabled:
            return []
        out = []
        if cfg.get("notion_token") and cfg.get("notion_database_id") and "tasks:notion" not in disabled:
            out.append("notion")
        if cfg.get("linear_api_key") and "tasks:linear" not in disabled:
            out.append("linear")
        if cfg.get("todoist_token") and "tasks:todoist" not in disabled:
            out.append("todoist")
        return out

    def _parse_add(self, arg: str) -> tuple[str, str]:
        parts = [p.strip() for p in (arg or "").split("|", 1)]
        avail = self._configured()
        if len(parts) == 2 and parts[0].lower() in ("notion", "linear", "todoist"):
            return parts[0].lower(), parts[1]
        return (avail[0] if avail else ""), (arg or "").strip()

    def describe(self, action: str, arg: str) -> str:
        if action != "tasks_external_add":
            return ""
        svc, title = self._parse_add(arg)
        return t("{svc} üzerine \"{title}\" görevini eklemek", svc=svc or "servis", title=title[:70])

    def _list_service(self, svc: str, cfg: dict[str, str]) -> list[str]:
        if svc == "todoist":
            st, raw = self._http("GET", f"{TODOIST_API}/tasks?limit=8", {"Authorization": f"Bearer {cfg['todoist_token']}"}, None)
            if st >= 400:
                raise RuntimeError(f"Todoist {st}")
            data = json.loads(raw.decode("utf-8", errors="replace") or "[]")
            items = (data.get("results") or []) if isinstance(data, dict) else data
            return [str(x.get("content", "")) for x in items[:8] if isinstance(x, dict)]
        if svc == "linear":
            q = {"query": "{ issues(first: 8, filter: { state: { type: { nin: [\"completed\", \"canceled\"] } } }) { nodes { identifier title } } }"}
            st, raw = self._http("POST", "https://api.linear.app/graphql", {"Authorization": cfg["linear_api_key"], "Content-Type": "application/json"}, json.dumps(q).encode())
            if st >= 400:
                raise RuntimeError(f"Linear {st}")
            nodes = (((json.loads(raw.decode() or "{}").get("data") or {}).get("issues") or {}).get("nodes") or [])
            return [f"{n.get('identifier')} {n.get('title')}" for n in nodes]
        st, raw = self._http(
            "POST",
            f"https://api.notion.com/v1/databases/{cfg['notion_database_id']}/query",
            {"Authorization": f"Bearer {cfg['notion_token']}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"},
            json.dumps({"page_size": 8}).encode(),
        )
        if st >= 400:
            raise RuntimeError(f"Notion {st}")
        out = []
        for page in (json.loads(raw.decode() or "{}").get("results") or []):
            for prop in (page.get("properties") or {}).values():
                if prop.get("type") == "title":
                    txt = "".join(x.get("plain_text", "") for x in (prop.get("title") or []))
                    if txt:
                        out.append(txt)
                    break
        return out

    def _notion_title_prop(self, cfg: dict[str, str]) -> str:
        try:
            st, raw = self._http(
                "GET",
                f"https://api.notion.com/v1/databases/{cfg['notion_database_id']}",
                {"Authorization": f"Bearer {cfg['notion_token']}", "Notion-Version": "2022-06-28"},
                None,
            )
            if st < 400:
                props = (json.loads(raw.decode("utf-8", errors="replace") or "{}").get("properties") or {})
                for pname, pval in props.items():
                    if isinstance(pval, dict) and pval.get("type") == "title":
                        return str(pname)
        except Exception:
            pass
        return "Name"

    def _add_service(self, svc: str, title: str, cfg: dict[str, str]) -> None:
        if svc == "todoist":
            st, _ = self._http("POST", f"{TODOIST_API}/tasks", {"Authorization": f"Bearer {cfg['todoist_token']}", "Content-Type": "application/json"}, json.dumps({"content": title}).encode())
            if st >= 400:
                raise RuntimeError(f"Todoist {st}")
            return
        if svc == "linear":
            team = cfg.get("linear_team_id", "")
            if not team:
                raise RuntimeError("Linear Team ID eksik")
            q = {"query": "mutation($t:String!,$team:String!){issueCreate(input:{title:$t,teamId:$team}){success}}", "variables": {"t": title, "team": team}}
            st, raw = self._http("POST", "https://api.linear.app/graphql", {"Authorization": cfg["linear_api_key"], "Content-Type": "application/json"}, json.dumps(q).encode())
            if st >= 400:
                raise RuntimeError(f"Linear {st}")
            body = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            if body.get("errors") or not ((body.get("data") or {}).get("issueCreate") or {}).get("success", True):
                raise RuntimeError(str(body.get("errors") or "Linear create failed")[:100])
            return
        title_prop = self._notion_title_prop(cfg)
        payload = {
            "parent": {"database_id": cfg["notion_database_id"]},
            "properties": {title_prop: {"title": [{"text": {"content": title}}]}},
        }
        st, _ = self._http(
            "POST",
            "https://api.notion.com/v1/pages",
            {"Authorization": f"Bearer {cfg['notion_token']}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"},
            json.dumps(payload).encode(),
        )
        if st >= 400:
            raise RuntimeError(f"Notion {st}")

    def run(self, action: str, arg: str) -> tuple[bool, str]:
        cfg = self._settings_fn() or {}
        avail = self._configured()
        if not avail:
            return False, t("Notion, Linear veya Todoist bağlı değil. Ayarlar > Geliştirici & Servisler'den ekle.")
        if action == "tasks_external_list":
            want = (arg or "").strip().lower()
            targets = [want] if want in avail else avail
            lines = []
            try:
                for svc in targets:
                    items = self._list_service(svc, cfg)
                    lines.append(f"{svc.title()}: " + ("; ".join(items[:5]) if items else t("görev yok")))
            except Exception as exc:
                return False, t("Görev listesi alınamadı: {err}", err=str(exc)[:120])
            return True, " | ".join(lines)
        svc, title = self._parse_add(arg)
        if not svc or svc not in avail or not title:
            return False, t("\"todoist|linear|notion | görev başlığı\" biçiminde söyle.")
        try:
            self._add_service(svc, title, cfg)
        except Exception as exc:
            return False, t("Görev eklenemedi: {err}", err=str(exc)[:120])
        return True, t("{svc} üzerine \"{title}\" eklendi.", svc=svc.title(), title=title)
