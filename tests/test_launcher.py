import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "launcher"))

import kitt_launcher


def test_payload_extracts_and_rejects_paths_outside_the_target(tmp_path):
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("kitt/app.py", "x")
    kitt_launcher.extract_payload(good, tmp_path / "app")
    assert (tmp_path / "app" / "kitt" / "app.py").read_text() == "x"
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(RuntimeError):
        kitt_launcher.extract_payload(bad, tmp_path / "app2")
    assert not (tmp_path / "evil.txt").exists()


def test_installed_folder_needs_app_and_venv(tmp_path):
    assert not kitt_launcher.is_installed(tmp_path)
    (tmp_path / "kitt").mkdir()
    (tmp_path / "kitt" / "app.py").write_text("")
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    (tmp_path / ".venv" / "Scripts" / "pythonw.exe").write_text("")
    assert kitt_launcher.is_installed(tmp_path)
