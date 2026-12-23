import time

from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtWidgets import QApplication

from kitt.config import KittConfig, load_config, save_config
from kitt.core.events import EventBus
from kitt.core.i18n import language, set_language
from kitt.ui.orb_dock import DOCK_SIZE, dock_pos, orb_px, resized_pos
from kitt.ui.orb_window import OrbWindow
from kitt.ui.settings_dialog import SettingsDialog


def make_orb(scale=1.0):
    app = QApplication.instance() or QApplication([])
    orb = OrbWindow(KittConfig(orb_scale=scale), EventBus(), lambda: None, lambda: None)
    orb._intro_done = True
    return app, orb


def spin(app, done, seconds=4.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        app.processEvents()
        time.sleep(0.005)
    assert done()


def test_size_is_limited():
    assert [orb_px(s) for s in (0.0, 0.5, 1.0, 2.0, 9.0)] == [115, 115, 230, 460, 460]


def test_resize_keeps_the_centre_and_stays_on_screen():
    area = QRect(0, 0, 1920, 1040)
    assert resized_pos(QPoint(500, 400), 230, 460, area) == QPoint(385, 285)
    assert resized_pos(QPoint(1666, 24), 230, 460, area) == QPoint(1460, 0)
    assert resized_pos(QPoint(-1900, 900), 230, 460, QRect(-1920, 0, 1920, 1040)) == QPoint(-1920, 580)


def test_scale_applies_at_start_and_live():
    app, orb = make_orb(0.5)
    assert orb.width() == orb.height() == 115
    orb.show()
    orb.move(400, 300)
    app.processEvents()
    orb.set_scale(1.0)
    app.processEvents()
    assert (orb.width(), orb.height()) == (230, 230) and orb.pos() == QPoint(342, 242)
    orb.close()


def test_resizing_while_docked_keeps_the_dock_and_returns_home():
    app, orb = make_orb()
    orb.show()
    orb.move(400, 300)
    app.processEvents()
    orb.set_docked(True)
    spin(app, lambda: orb._dock_k == 1.0)
    orb.set_scale(1.5)
    assert abs(orb.width() * orb._scale - DOCK_SIZE) < 1e-6
    assert orb.pos() == dock_pos(QApplication.primaryScreen().geometry(), 345)
    orb.set_docked(False, 0)
    spin(app, lambda: orb._rest is None)
    assert orb._scale == 1.0 and orb.pos() == QPoint(342, 242)
    orb.close()


def test_resizing_during_the_screensaver_moves_its_home():
    app, orb = make_orb()
    orb.show()
    orb.move(400, 300)
    app.processEvents()
    orb._set_screensaver(True)
    orb.set_scale(0.5)
    orb._set_screensaver(False)
    assert orb.pos() == QPoint(457, 357)
    orb.close()


def test_settings_save_the_size(tmp_path):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    dlg = SettingsDialog(KittConfig(orb_scale=0.8), on_saved=lambda cfg: None)
    assert dlg._cmb_orb_size.currentData() == 80
    assert dlg.apply_and_save().orb_scale == 0.8
    dlg._cmb_orb_size.setCurrentIndex(dlg._cmb_orb_size.findData(150))
    out = dlg.apply_and_save()
    path = tmp_path / "config.json"
    save_config(out, path)
    assert load_config(path).orb_scale == 1.5


def test_percent_follows_the_language():
    app = QApplication.instance() or QApplication([])
    assert app is not None
    before = language()
    try:
        texts = {}
        for lang in ("tr", "en"):
            set_language(lang)
            texts[lang] = SettingsDialog(KittConfig(), on_saved=lambda cfg: None)._cmb_orb_size.currentText()
    finally:
        set_language(before)
    assert texts == {"tr": "%100", "en": "100%"}
