import os
from pathlib import Path

from kitt.core.file_tools import FileTools
from tests.live.live_kit import only_live

pytestmark = only_live()


def test_real_home_places_resolve_with_onedrive_fallback():
    files = FileTools()
    desktop = files.resolve("Masaüstü")
    assert desktop is not None and desktop.is_dir(), desktop
    assert files.resolve("İndirilenler") is not None
    assert files.resolve("Belgeler\\Alt Klasör") is not None
    assert files.resolve(os.environ.get("WINDIR", r"C:\Windows")) is None
    assert files.resolve(r"C:\Program Files") is None
    assert files.resolve("..\\..\\..") is None


def test_windows_paths_round_trip_in_a_temp_home(media_home):
    files = FileTools(media_home)
    pack = media_home / "Downloads" / "Paket Çok Uzun İsim"
    (pack / "alt").mkdir(parents=True)
    (pack / "Sıcak Ton.CUBE").write_text("lut", encoding="utf-8")
    (pack / "alt" / "soğuk.cube").write_text("lut", encoding="utf-8")
    (media_home / "AppData" / "x").mkdir(parents=True)
    (media_home / "AppData" / "x" / "gizli.cube").write_text("x")
    ok, msg = files.run("folder_create", "Masaüstü\\LUT Arşivi")
    assert ok and (media_home / "Desktop" / "LUT Arşivi").is_dir()
    ok, msg = files.run("file_find", ".cube")
    assert ok and "2 dosya" in msg and "gizli" not in msg
    ok, msg = files.run("files_copy", "son -> Masaüstü\\LUT Arşivi")
    assert ok, msg
    assert sorted(p.name for p in (media_home / "Desktop" / "LUT Arşivi").iterdir()) == ["Sıcak Ton.CUBE", "soğuk.cube"]
    ok, msg = files.run("files_move", f"{pack / 'alt' / 'soğuk.cube'} -> Belgeler")
    assert ok and (media_home / "Documents" / "soğuk.cube").exists()
    assert not files.run("folder_create", str(Path(os.environ.get("TEMP", "C:/")) / "kitt_disari"))[0]
