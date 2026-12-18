import subprocess
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "launcher" / "build"
BANNERS = ROOT / "launcher" / "banners"
SKIP = ("media/", "tests/", "launcher/", "KITT.exe")
W, H = 720, 240
SLIDES = (
    ("hero.png", 0.0, (0.62, 0.2, 1.0, 0.85), "K.I.T.T. AI AGENT", "Your desktop partner is getting ready."),
    ("demo-voice.gif", 0.4, (0.22, 0.0, 1.0, 0.8), "VOICE IN, VOICE OUT", "Press the hotkey and talk. It answers out loud."),
    ("panels.png", 0.0, (0.0, 0.0, 0.36, 0.33), "HUD PANELS", "Weather, clock, system, notes and more on demand."),
    ("demo-pet.gif", 0.5, (0.5, 0.0, 1.0, 1.0), "TASKBAR PETS", "K.I.T.T. and K.A.R.R. drive along your taskbar."),
    ("demo-agents.gif", 0.9, (0.48, 0.05, 1.0, 0.95), "CODE AGENTS", "Hand work to Claude, Codex or Antigravity."),
    ("demo-karr.gif", 0.9, (0.45, 0.0, 1.0, 0.8), "K.A.R.R. MODE", "Switch personas. Same power, darker attitude."),
)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for name in (("bahnschrift.ttf",) if not bold else ("bahnschrift.ttf", "segoeuib.ttf")):
        try:
            f = ImageFont.truetype(name, size)
            if bold:
                f.set_variation_by_name("Bold")
            return f
        except (OSError, AttributeError):
            continue
    return ImageFont.load_default()




def banner(src: str, frame: float, box: tuple, title: str, line: str, index: int) -> Image.Image:
    im = Image.open(ROOT / "media" / src)
    if getattr(im, "n_frames", 1) > 1:
        im.seek(int((im.n_frames - 1) * frame))
    im = im.convert("RGB")
    im = im.crop((round(box[0] * im.width), round(box[1] * im.height), round(box[2] * im.width), round(box[3] * im.height)))
    im = im.resize((round(im.width * H / im.height), H), Image.LANCZOS)
    base = Image.new("RGB", (W, H), (11, 11, 14))
    base.paste(im, (W - im.width, 0))
    left = W - im.width
    shade = Image.new("L", (W, H))
    for x in range(W):
        k = min(max((x - left) / 220.0, 0.0), 1.0)
        ImageDraw.Draw(shade).line([(x, 0), (x, H)], fill=int(255 - 205 * k * k * (3 - 2 * k)))
    dark = Image.new("RGB", (W, H), (11, 11, 14))
    base = Image.composite(dark, base, shade)
    d = ImageDraw.Draw(base)
    accent = (255, 196, 26) if title.startswith("K.A.R.R.") else (255, 42, 42)
    d.text((32, 86), title, font=font(34, True), fill=accent)
    d.text((32, 132), line, font=font(16), fill=(235, 232, 228))
    for i in range(len(SLIDES)):
        d.rectangle([32 + i * 22, 176, 48 + i * 22, 179], fill=accent if i == index else (70, 66, 64))
    glow = Image.new("RGB", (W, 6), (0, 0, 0))
    g = ImageDraw.Draw(glow)
    for x in range(W):
        k = max(0.0, 1.0 - abs(x - W * 0.5) / (W * 0.5))
        g.point((x, 3), fill=(int(255 * k), int(30 * k), int(30 * k)))
    base.paste(glow.filter(ImageFilter.GaussianBlur(1.5)), (0, H - 6))
    return base


def make_banners() -> None:
    BANNERS.mkdir(parents=True, exist_ok=True)
    for i, slide in enumerate(SLIDES):
        banner(*slide, i).save(BANNERS / f"{i + 1:02d}.png")


def make_payload() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    payload = OUT / "payload.zip"
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in files:
            if not name.startswith(SKIP):
                zf.write(ROOT / name, name)
    return payload


def build() -> None:
    payload = make_payload()
    sep = ";"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--noconsole", "--name", "KITT",
        "--icon", str(ROOT / "assets" / "kitt.ico"),
        "--add-data", f"{payload}{sep}.",
        "--add-data", f"{ROOT / 'assets' / 'kitt.ico'}{sep}.",
        "--add-data", f"{BANNERS}{sep}banners",
        "--distpath", str(ROOT), "--workpath", str(OUT / "work"), "--specpath", str(OUT),
        str(ROOT / "launcher" / "kitt_launcher.py"),
    ], check=True)


if __name__ == "__main__":
    if "--banners" in sys.argv:
        make_banners()
    build()
