import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
AREAS = {
    "test_live_env": "Ortam",
    "test_live_ui": "Arayüz ağacı, rozet, DPI",
    "test_live_input": "Klavye, fare, Esc, girdi koruması",
    "test_live_own": "Kendi faresi ve klavyesi",
    "test_live_screen": "Ekran görüntüsü, tıklama kontrolü, çerçeve",
    "test_live_windows": "Pencere düzeni",
    "test_live_files": "Dosya işlemleri",
    "test_live_media": "ffmpeg ve Whisper",
    "test_live_net": "YouTube",
    "test_live_apps": "DaVinci Resolve ve Photoshop",
}


def precheck() -> list[str]:
    from kitt.voice.stt import discover_whisper_paths

    def has(module: str) -> str:
        return "var" if importlib.util.find_spec(module) else "YOK"

    cli, model = discover_whisper_paths()
    return [
        f"Python {platform.python_version()}, Windows {platform.version()}",
        f"comtypes: {has('comtypes')}, PyQt6: {has('PyQt6')}, Pillow: {has('PIL')}, pytest-asyncio: {has('pytest_asyncio')}",
        f"ffmpeg: {'var' if shutil.which('ffmpeg') else 'YOK'}, ffprobe: {'var' if shutil.which('ffprobe') else 'YOK'}",
        f"whisper-cli: {cli or 'YOK'}, model: {model or 'YOK'}, faster-whisper: {has('faster_whisper')}",
    ]


def run_pytest(args: list[str], env: dict, xml: Path) -> int:
    cmd = [sys.executable, "-m", "pytest", *args, "-p", "no:cacheprovider", "-q", "-rfE", f"--junitxml={xml}"]
    return subprocess.call(cmd, cwd=ROOT, env=env)


def outcome(case: ET.Element) -> tuple[str, str]:
    for tag, label in (("failure", "KALDI"), ("error", "HATA"), ("skipped", "ATLANDI")):
        node = case.find(tag)
        if node is not None:
            text = (node.get("message") or node.text or "").strip().splitlines()
            return label, text[0][:200] if text else ""
    return "GEÇTİ", ""


def summarize(xml: Path) -> tuple[list[str], int]:
    rows: dict[str, list[tuple[str, str, str]]] = {}
    failed = 0
    for case in ET.parse(xml).getroot().iter("testcase"):
        module = case.get("classname", "").split(".")[-1]
        label, why = outcome(case)
        failed += label in ("KALDI", "HATA")
        rows.setdefault(AREAS.get(module, module), []).append((case.get("name", ""), label, why))
    lines = []
    for area, cases in rows.items():
        counts = {k: sum(1 for _, l, _ in cases if l == k) for k in ("GEÇTİ", "KALDI", "HATA", "ATLANDI")}
        lines.append(f"## {area}: {counts['GEÇTİ']} geçti, {counts['KALDI'] + counts['HATA']} kaldı, {counts['ATLANDI']} atlandı")
        for name, label, why in cases:
            lines.append(f"- {label} {name}" + (f": {why}" if why and label != "GEÇTİ" else ""))
        lines.append("")
    return lines, failed


def main() -> int:
    parser = argparse.ArgumentParser(description="KITT Windows test paketi")
    parser.add_argument("--resolve", action="store_true", help="DaVinci Resolve zincirini dene (geçici proje açar ve siler)")
    parser.add_argument("--photoshop", action="store_true", help="Photoshop COM testlerini çalıştır")
    parser.add_argument("--etkilesimli", action="store_true", help="gerçek Esc, Ctrl+Enter ve fare testlerini sor")
    parser.add_argument("--agsiz", action="store_true", help="YouTube testlerini atla")
    parser.add_argument("--hepsi", action="store_true", help="tüm seçenekleri aç")
    parser.add_argument("--sadece-canli", action="store_true", help="birim testlerini atla")
    parser.add_argument("-k", dest="pick", default="", help="yalnız adı eşleşen testler")
    opts = parser.parse_args()
    if sys.platform != "win32":
        print("Bu paket yalnız Windows'ta çalışır.")
        return 2
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    apps = [name for name, on in (("resolve", opts.resolve or opts.hepsi), ("photoshop", opts.photoshop or opts.hepsi)) if on]
    env = dict(os.environ, KITT_LIVE="1", KITT_LIVE_APPS=",".join(apps), PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               KITT_LIVE_INTERACTIVE="1" if opts.etkilesimli or opts.hepsi else "0",
               KITT_LIVE_NET="0" if opts.agsiz else "1")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    print("Ön kontrol:")
    checks = precheck()
    for line in checks:
        print("  " + line)
    if apps:
        print("Not: Resolve testi açık projeni kaydeder, geçici proje açıp sonunda siler. Photoshop testi yalnız kendi açtığı belgeleri kapatır.")
    print("Testler sırasında fareye ve klavyeye dokunma; pencereler açılıp kapanacak.\n")
    report = [f"# KITT Windows testi {stamp}", "", *[f"- {c}" for c in checks], ""]
    failed = 0
    if not opts.sadece_canli:
        unit_xml = out / f"birim_{stamp}.xml"
        run_pytest(["tests", "--ignore=tests/live", *(["-k", opts.pick] if opts.pick else [])], env, unit_xml)
        lines, bad = summarize(unit_xml)
        failed += bad
        report += ["# Birim testleri", "", *[l for l in lines if l.startswith(("##", "- KALDI", "- HATA"))], ""]
    live_xml = out / f"canli_{stamp}.xml"
    run_pytest(["tests/live", *(["-k", opts.pick] if opts.pick else [])], env, live_xml)
    lines, bad = summarize(live_xml)
    failed += bad
    report += ["# Canlı testler", "", *lines]
    path = out / f"windows_testi_{stamp}.md"
    path.write_text("\n".join(report), encoding="utf-8")
    print("\n" + "\n".join(lines))
    print(f"Toplam kalan: {failed}. Rapor: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
