import json
import sys

import pytest

from kitt.config import KittConfig, load_config, save_config
from kitt.core.gcal import GoogleCalendar, import_client_secret
from kitt.core.secret_store import is_protected, protect, unprotect

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI Windows only")


def test_dpapi_roundtrip_idempotency_and_corrupt_handling():
    secret = "123456:ABC-DEF_çğıöşü!@#"
    enc = protect(secret)
    assert is_protected(enc)
    assert secret not in enc
    assert protect(enc) == enc
    assert unprotect(enc) == secret
    assert protect("") == ""
    assert unprotect("") == ""
    assert unprotect("plain-legacy-value") == "plain-legacy-value"
    assert unprotect("enc:dpapi:not-valid-base64!!!") == ""


def test_config_encrypts_telegram_and_ha_tokens_on_disk(tmp_path):
    path = tmp_path / "config.json"
    cfg = KittConfig(
        telegram_token="987654:TG_SECRET_XYZ",
        ha_token="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.HA_SECRET",
        allowed_user_id=42,
    )
    save_config(cfg, path)
    raw_text = path.read_text(encoding="utf-8")
    assert "TG_SECRET_XYZ" not in raw_text
    assert "HA_SECRET" not in raw_text
    raw_json = json.loads(raw_text)
    assert is_protected(raw_json["telegram_token"])
    assert is_protected(raw_json["ha_token"])
    loaded = load_config(path)
    assert loaded.telegram_token == cfg.telegram_token
    assert loaded.ha_token == cfg.ha_token
    assert loaded.allowed_user_id == 42


def test_config_auto_migrates_legacy_plaintext_tokens(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"telegram_token": "111:OLD_PLAIN_TG", "ha_token": "OLD_PLAIN_HA"}),
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded.telegram_token == "111:OLD_PLAIN_TG"
    assert loaded.ha_token == "OLD_PLAIN_HA"
    migrated = path.read_text(encoding="utf-8")
    assert "OLD_PLAIN_TG" not in migrated
    assert "OLD_PLAIN_HA" not in migrated
    assert is_protected(json.loads(migrated)["telegram_token"])
    assert is_protected(json.loads(migrated)["ha_token"])


def test_calendar_encrypts_oauth_tokens_and_auto_migrates_legacy(tmp_path):
    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {"client_id": "cid-1", "client_secret": "csec-1"}}), encoding="utf-8")
    token_path = tmp_path / "google_token.json"
    token_path.write_text(
        json.dumps({"access_token": "PLAIN_ACCESS", "refresh_token": "PLAIN_REFRESH", "expires_at": 99999.0}),
        encoding="utf-8",
    )
    cal = GoogleCalendar(str(client), token_path=token_path)
    loaded = cal._load_token()
    assert loaded["access_token"] == "PLAIN_ACCESS"
    assert loaded["refresh_token"] == "PLAIN_REFRESH"
    migrated = token_path.read_text(encoding="utf-8")
    assert "PLAIN_ACCESS" not in migrated
    assert "PLAIN_REFRESH" not in migrated
    data = json.loads(migrated)
    assert is_protected(data["access_token"]) and is_protected(data["refresh_token"])


def test_import_client_secret_encrypts_client_id_and_secret(tmp_path):
    src = tmp_path / "downloaded_client_secret.json"
    src.write_text(
        json.dumps({"installed": {"client_id": "MY_CLIENT_ID.apps.googleusercontent.com", "client_secret": "GOCSPX-MY_SECRET"}}),
        encoding="utf-8",
    )
    dest = tmp_path / "stored" / "google_client.json"
    out = import_client_secret(src, dest)
    assert out == dest
    raw_text = dest.read_text(encoding="utf-8")
    assert "MY_CLIENT_ID" not in raw_text
    assert "GOCSPX-MY_SECRET" not in raw_text
    cal = GoogleCalendar(str(dest), token_path=tmp_path / "tok.json")
    assert cal._client() == ("MY_CLIENT_ID.apps.googleusercontent.com", "GOCSPX-MY_SECRET")
