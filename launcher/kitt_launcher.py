import os
import subprocess
import sys
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)


def app_root() -> Path:
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    for candidate in (here, here.parent):
        if (candidate / "kitt" / "app.py").is_file():
            return candidate
    return here


def desktop_dir() -> Path:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
        capture_output=True, text=True, creationflags=NO_WINDOW,
    ).stdout.strip()
    return Path(out) if out else Path.home() / "Desktop"


def ensure_shortcut(root: Path, exe: Path) -> Path:
    link = desktop_dir() / "K.I.T.T..lnk"
    if link.exists():
        return link
    icon = root / "assets" / "kitt.ico"
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:KITT_LINK); "
        "$s.TargetPath = $env:KITT_EXE; $s.WorkingDirectory = $env:KITT_ROOT; "
        "$s.IconLocation = $env:KITT_ICON; $s.Description = 'K.I.T.T. AI Agent'; $s.Save()"
    )
    env = dict(os.environ, KITT_LINK=str(link), KITT_EXE=str(exe), KITT_ROOT=str(root), KITT_ICON=f"{icon},0")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, creationflags=NO_WINDOW, check=False)
    return link


def install(root: Path) -> bool:
    script = root / "install.ps1"
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        cwd=root, creationflags=NEW_CONSOLE,
    )
    return proc.returncode == 0


def main() -> int:
    root = app_root()
    pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.is_file() and not install(root):
        return 1
    exe = Path(sys.executable) if getattr(sys, "frozen", False) else pythonw
    ensure_shortcut(root, exe)
    env = dict(os.environ, PYTHONUTF8="1")
    subprocess.Popen([str(pythonw), "-m", "kitt.app"], cwd=root, env=env, creationflags=NO_WINDOW)
    return 0


if __name__ == "__main__":
    sys.exit(main())
