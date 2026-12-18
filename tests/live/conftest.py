import subprocess
import sys

import pytest

from tests.live.live_kit import HERE, Target, wait_until


@pytest.fixture
def launch(tmp_path):
    started: list[Target] = []

    def start(title: str = "KITT Test", x: int = 120, y: int = 120) -> Target:
        from kitt.core.windows import Win32Windows

        log = tmp_path / f"{title.replace(' ', '_')}.log"
        proc = subprocess.Popen([sys.executable, str(HERE / "target_app.py"), title, str(log), str(x), str(y)])
        target = Target(title, log, proc)
        started.append(target)
        assert target.saw("ready", 20.0), f"{title} penceresi açılmadı"
        found = wait_until(lambda: [w for w in Win32Windows().list_windows() if w.title == title], 10.0)
        assert found, f"{title} pencere listesinde yok"
        target.hwnd = found[0].handle
        target.front()
        return target

    yield start
    for target in started:
        target.close()


@pytest.fixture
def target(launch):
    return launch()


@pytest.fixture
def media_home(tmp_path):
    home = tmp_path / "home"
    for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos"):
        (home / name).mkdir(parents=True)
    return home
