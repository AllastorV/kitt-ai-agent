import os
import queue
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
APP_NAME = "K.I.T.T. AI Agent"
BG = "#0b0b0e"
PANEL = "#141418"
RED = "#ff2a2a"
TEXT = "#ebe8e4"
DIM = "#8a8682"
BANNER_MS = 5000


def bundle_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def exe_path() -> Path:
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()


def is_installed(root: Path) -> bool:
    return (root / "kitt" / "app.py").is_file() and (root / ".venv" / "Scripts" / "pythonw.exe").is_file()


def default_target() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / "KITT"


def run_hidden(cmd: list[str], cwd: Path, log) -> int:
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="replace",
    )
    for line in proc.stdout:
        if line.strip():
            log(line.rstrip())
    return proc.wait()


def find_uv(log) -> str | None:
    uv = shutil.which("uv")
    if uv:
        return uv
    local = Path.home() / ".local" / "bin" / "uv.exe"
    if local.is_file():
        return str(local)
    log("uv not found, installing it from astral.sh")
    run_hidden(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://astral.sh/uv/install.ps1 | iex"],
        Path.home(), log,
    )
    return str(local) if local.is_file() else shutil.which("uv")


def desktop_dir() -> Path:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
        capture_output=True, text=True, creationflags=NO_WINDOW,
    ).stdout.strip()
    return Path(out) if out else Path.home() / "Desktop"


def make_shortcut(root: Path, exe: Path) -> Path:
    link = desktop_dir() / "K.I.T.T..lnk"
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:KITT_LINK); "
        "$s.TargetPath = $env:KITT_EXE; $s.WorkingDirectory = $env:KITT_ROOT; "
        "$s.IconLocation = $env:KITT_ICON; $s.Description = 'K.I.T.T. AI Agent'; $s.Save()"
    )
    env = dict(os.environ, KITT_LINK=str(link), KITT_EXE=str(exe), KITT_ROOT=str(root),
               KITT_ICON=f"{root / 'assets' / 'kitt.ico'},0")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, creationflags=NO_WINDOW, check=False)
    return link


def launch(root: Path) -> None:
    env = dict(os.environ, PYTHONUTF8="1")
    subprocess.Popen([str(root / ".venv" / "Scripts" / "pythonw.exe"), "-m", "kitt.app"],
                     cwd=root, env=env, creationflags=NO_WINDOW)


def extract_payload(payload: Path, target: Path) -> None:
    root = target.resolve()
    with zipfile.ZipFile(payload) as zf:
        for member in zf.infolist():
            dest = (root / member.filename).resolve()
            if root != dest and root not in dest.parents:
                raise RuntimeError(f"unsafe path in payload: {member.filename}")
            zf.extract(member, root)


def install(target: Path, step, log) -> None:
    payload = bundle_dir() / "payload.zip"
    if not payload.is_file():
        raise RuntimeError("payload.zip is missing from this build")
    step(0.05, "Copying K.I.T.T. files")
    target.mkdir(parents=True, exist_ok=True)
    extract_payload(payload, target)
    log(f"Files copied to {target}")
    step(0.12, "Preparing Python 3.11")
    uv = find_uv(log)
    if not uv:
        raise RuntimeError("uv could not be installed. Get it from https://docs.astral.sh/uv/ and run setup again.")
    py = target / ".venv" / "Scripts" / "python.exe"
    if not py.is_file() and run_hidden([uv, "venv", "--python", "3.11", ".venv"], target, log) != 0:
        raise RuntimeError("Could not create the Python 3.11 environment")
    step(0.2, "Installing packages, the first run downloads a few GB")
    if run_hidden([uv, "pip", "install", "--python", str(py), "-r", "requirements.txt"], target, log) != 0:
        raise RuntimeError("Package installation failed, see the log")
    step(0.94, "Creating the desktop shortcut")
    installed_exe = target / "KITT.exe"
    if getattr(sys, "frozen", False) and exe_path() != installed_exe.resolve():
        shutil.copy2(exe_path(), installed_exe)
    log(f"Shortcut: {make_shortcut(target, installed_exe if installed_exe.is_file() else exe_path())}")
    step(1.0, "K.I.T.T. is ready")


class Setup:
    def __init__(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.q: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} Setup")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        icon = bundle_dir() / "kitt.ico"
        if icon.is_file():
            self.root.iconbitmap(str(icon))
        self.banners = [tk.PhotoImage(file=str(p)) for p in sorted((bundle_dir() / "banners").glob("*.png"))]
        self.banner_i = 0
        self.banner = tk.Label(self.root, bg=BG, bd=0)
        self.banner.pack()
        self._show_banner()
        body = tk.Frame(self.root, bg=BG, padx=28, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="INSTALL LOCATION", bg=BG, fg=RED, font=("Bahnschrift SemiBold", 9)).pack(anchor="w")
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(4, 12))
        self.path = tk.StringVar(value=str(default_target()))
        self.entry = tk.Entry(row, textvariable=self.path, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                              font=("Consolas", 10), highlightthickness=1, highlightbackground="#2a2a30",
                              highlightcolor=RED, disabledbackground=PANEL, disabledforeground=DIM)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.browse = self._button(row, "Browse", self._browse, primary=False)
        self.browse.pack(side="left", padx=(8, 0))
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("K.Horizontal.TProgressbar", troughcolor=PANEL, background=RED, bordercolor=BG,
                        lightcolor=RED, darkcolor=RED, thickness=6)
        self.bar = ttk.Progressbar(body, style="K.Horizontal.TProgressbar", maximum=1.0)
        self.bar.pack(fill="x")
        self.status = tk.Label(body, text="Ready to install.", bg=BG, fg=TEXT, font=("Bahnschrift", 10), anchor="w")
        self.status.pack(fill="x", pady=(8, 4))
        self.log = tk.Text(body, height=5, bg=PANEL, fg=DIM, relief="flat", font=("Consolas", 8), wrap="none",
                           highlightthickness=0, padx=8, pady=6, state="disabled")
        self.log.pack(fill="x")
        foot = tk.Frame(body, bg=BG)
        foot.pack(fill="x", pady=(14, 0))
        self.close = self._button(foot, "Close", self.root.destroy, primary=False)
        self.close.pack(side="right")
        self.go = self._button(foot, "Install", self._start)
        self.go.pack(side="right", padx=(0, 8))
        self.root.after(100, self._drain)

    def _button(self, parent, text, cmd, primary=True):
        return self.tk.Button(
            parent, text=text, command=cmd, relief="flat", cursor="hand2", padx=18, pady=6,
            font=("Bahnschrift SemiBold", 10), bd=0,
            bg=RED if primary else PANEL, fg="#ffffff" if primary else TEXT,
            activebackground="#ff5a5a" if primary else "#22222a", activeforeground="#ffffff",
            disabledforeground="#5a5652",
        )

    def _show_banner(self) -> None:
        if self.banners:
            self.banner.configure(image=self.banners[self.banner_i % len(self.banners)])
            self.banner_i += 1
            self.root.after(BANNER_MS, self._show_banner)

    def _browse(self) -> None:
        from tkinter import filedialog

        chosen = filedialog.askdirectory(initialdir=self.path.get())
        if chosen:
            self.path.set(chosen if Path(chosen).name.lower().startswith("kitt") else str(Path(chosen) / "KITT"))

    def _start(self) -> None:
        target = Path(self.path.get().strip())
        for w in (self.go, self.browse, self.entry):
            w.configure(state="disabled")
        threading.Thread(target=self._work, args=(target,), daemon=True).start()

    def _work(self, target: Path) -> None:
        try:
            install(target, lambda f, s: self.q.put(("step", f, s)), lambda line: self.q.put(("log", line)))
            self.q.put(("done", target))
        except Exception as exc:
            self.q.put(("fail", str(exc)))

    def _drain(self) -> None:
        while not self.q.empty():
            kind, *rest = self.q.get()
            if kind == "step":
                self.bar["value"], text = rest
                self.status.configure(text=text, fg=TEXT)
            elif kind == "log":
                self.log.configure(state="normal")
                self.log.insert("end", rest[0][-160:] + "\n")
                self.log.see("end")
                self.log.configure(state="disabled")
            elif kind == "done":
                target = rest[0]
                self.status.configure(text="Installed. The K.I.T.T. shortcut is on your desktop.", fg=TEXT)
                self.go.configure(text="Launch K.I.T.T.", state="normal",
                                  command=lambda: (launch(target), self.root.destroy()))
            elif kind == "fail":
                self.status.configure(text=f"Setup failed: {rest[0]}", fg=RED)
                for w in (self.go, self.browse, self.entry):
                    w.configure(state="normal")
                self.go.configure(text="Retry")
        self.root.after(100, self._drain)


def main() -> int:
    here = exe_path().parent
    if is_installed(here):
        launch(here)
        return 0
    Setup().root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
