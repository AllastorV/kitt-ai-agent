import re
from pathlib import Path

from kitt.brain.providers import build_brain_prompt
from kitt.config import KittConfig
from kitt.core import i18n, naming
from kitt.core.i18n import EN, t
from kitt.ui.hud import norm, parse_target, POSITIONS, SIZES

ROOT = Path(__file__).resolve().parents[1] / "kitt"
TURKISH = re.compile(r"[çğıöşüÇĞİÖŞÜ]")


def test_default_language_is_english() -> None:
    assert KittConfig().language == "en"


def test_every_translated_literal_has_an_english_entry() -> None:
    missing = []
    for path in ROOT.rglob("*.py"):
        src = path.read_text(encoding="utf-8")
        for lit in re.findall(r'\bt\(\s*"((?:[^"\\]|\\.)*)"', src):
            key = lit.encode().decode("unicode_escape").encode("latin-1").decode("utf-8")
            if key not in EN:
                missing.append(f"{path.name}: {key}")
    assert missing == []


def test_english_values_have_no_turkish_letters_and_keep_placeholders() -> None:
    for key, value in EN.items():
        assert not TURKISH.search(value.replace("Türkçe", "")), value
        assert set(re.findall(r"\{\w+\}", key)) == set(re.findall(r"\{\w+\}", value)), key
        assert ("@ad" in key) == ("@ad" in value), key


def test_english_brain_prompt_and_messages() -> None:
    i18n.set_language("en")
    naming.set_user_name("")
    prompt = build_brain_prompt("open the map", "", "", ["claude"])
    assert "K.I.T.T." in prompt and "natural English" in prompt and "User request:\nopen the map" in prompt
    assert not TURKISH.search(prompt) and "_to_delete" in prompt
    karr = build_brain_prompt("x", "", "", [], persona="karr")
    assert "K.A.R.R." in karr and "ROLE BOUNDARY" in karr
    assert naming.fill(t("Panel ekranı hazır değil, @ad.")) == "The panel display isn't ready."
    assert t("Görev {task} ({agent}) bitti: {summary}", task="t1", agent="claude", summary="ok") == "Task t1 (claude) finished: ok"
    i18n.set_language("tr")
    assert t("Tamamlandı.") == "Tamamlandı."


def test_english_panel_words_map_to_internal_names() -> None:
    assert norm("top-right") == "sag_ust"
    assert parse_target("tasks top right", POSITIONS) == ("tasks", "sag_ust")
    assert parse_target("map large", SIZES) == ("map", "buyuk")
    assert norm("left half") == "sol_yari" and norm("center") == "orta"


def test_short_stat() -> None:
    from kitt.ui.hud_tools import short_stat

    i18n.set_language("en")
    assert short_stat(" 1 file changed, 9 insertions(+), 5 deletions(-)") == "1 FILE  ·  +9 −5"
    assert short_stat("") == ""


def test_self_modification_request_switches_to_karr() -> None:
    from kitt.core.orchestrator import SELF_MOD_RE

    for text in ("please modify yourself", "change your settings to dark", "kendini modla", "kendi ayarlarını değiştir", "ayarlarını değiştir"):
        assert SELF_MOD_RE.search(text.lower()), text
    for text in ("change the settings of my app", "modify the map", "ayarlar penceresini aç"):
        assert not SELF_MOD_RE.search(text.lower()), text


def test_caption_bar_shows_user_then_reply_in_one_place() -> None:
    from PyQt6.QtWidgets import QApplication

    from kitt.ui.caption import CaptionBar

    app = QApplication.instance() or QApplication([])
    now = [0.0]
    bar = CaptionBar(clock=lambda: now[0])
    i18n.set_language("en")
    bar._set("user", "show the map")
    assert bar.who == "user" and bar.label() == "YOU" and bar.visible_text() == ""
    now[0] = 1.0
    assert bar.visible_text() == "show the map"
    bar._set("reply", "The map is open.")
    assert bar.who == "kitt" and bar.label() == "K.I.T.T." and bar.text == "The map is open."
    bar.resize(900, 64)
    assert not bar.grab().isNull()
    bar._set("user", "again")
    bar.grab()
    bar._set("reply", "The map is open.")
    bar.text = "The route is on the map. The system load looks nominal."
    assert bar.text_box(1100)[1] == 1
    bar.text = "word " * 80
    assert bar.text_box(1100)[1] >= 2
    bar.text = "The map is open."
    bar._set("_mode", "karr|1.0")
    assert bar.label() == "K.A.R.R."
    now[0] = 100.0
    bar._tick()
    assert bar.who == ""
    bar.set_enabled(False)
    bar._set("user", "hello")
    assert bar.who == ""
    bar.close()
    assert app is not None


def test_crop_follows_the_rotated_view(tmp_path) -> None:
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication, QWidget

    from kitt.ui.hud_tools import ImageView

    app = QApplication.instance() or QApplication([])
    src = QImage(200, 100, QImage.Format.Format_RGB32)
    src.fill(QColor(0, 0, 0))
    path = tmp_path / "wide.png"
    src.save(str(path))
    host = QWidget()
    view = ImageView(host)
    assert view.load(str(path))
    view.apply("rotate", "90")
    view.apply("crop", "sol_yari")
    out = view.processed()
    assert (out.width(), out.height()) == (50, 200)
    view.reset()
    view.apply("crop", "sol_yari")
    assert (view.processed().width(), view.processed().height()) == (100, 100)
    host.close()
    assert app is not None


def test_quarantine_folder_follows_language(tmp_path) -> None:
    from kitt.agents.claude import ClaudeAdapter
    from kitt.config import KittConfig
    from kitt.core.safety import classify_action, ensure_safety_shims, quarantine_name

    i18n.set_language("en")
    assert quarantine_name() == "_to_delete"
    assert "_to_delete" in classify_action("rm -rf build").reason
    assert "_to_delete" in (ensure_safety_shims(tmp_path / "en") / "rm.cmd").read_text(encoding="utf-8")
    assert "_to_delete" in ClaudeAdapter(KittConfig()).guard_prompt("fix it")
    i18n.set_language("tr")
    assert quarantine_name() == "_silinecekler"
    assert "_silinecekler" in ClaudeAdapter(KittConfig()).guard_prompt("düzelt")
