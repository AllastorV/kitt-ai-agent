import time

from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtWidgets import QApplication

from kitt.config import KittConfig
from kitt.core.events import EventBus
from kitt.ui.control_overlay import ControlOverlay
from kitt.ui.orb_dock import DOCK_HEADROOM, DOCK_SIZE, DOCK_TOP, dock_pos
from kitt.ui.orb_window import OrbWindow


def spin(app, done, seconds=4.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        app.processEvents()
        time.sleep(0.005)
    assert done()


def test_dock_pos_centres_the_small_orb_at_the_top():
    pos = dock_pos(QRect(0, 0, 1920, 1080), 230)
    assert pos.x() + 115 == 960
    assert pos.y() + (230 - DOCK_SIZE) // 2 == DOCK_TOP


def test_orb_shrinks_to_the_top_and_returns_home():
    app = QApplication.instance() or QApplication([])
    orb = OrbWindow(KittConfig(), EventBus(), lambda: None, lambda: None)
    orb._intro_done = True
    orb.show()
    home = QPoint(300, 260)
    orb.move(home)
    app.processEvents()
    orb.set_docked(True)
    spin(app, lambda: orb._scale < 0.7)
    orb.set_docked(False)
    orb.set_docked(True)
    spin(app, lambda: abs(orb._scale - DOCK_SIZE / 230) < 1e-6)
    assert orb.pos() == orb._dock_at
    orb.set_docked(False)
    spin(app, lambda: orb._rest is None)
    assert orb.pos() == home and orb._scale == 1.0
    orb.close()


def test_hidden_orb_stays_hidden():
    app = QApplication.instance() or QApplication([])
    orb = OrbWindow(KittConfig(), EventBus(), lambda: None, lambda: None)
    orb.set_docked(True)
    app.processEvents()
    assert not orb.docked and not orb.isVisible()
    orb.close()


def test_status_waits_for_the_orb_and_labels_stay_below_it():
    app = QApplication.instance() or QApplication([])
    overlay = ControlOverlay()
    overlay.follow_dock(0.5)
    assert overlay.headroom == DOCK_HEADROOM
    overlay.callout = "işte"
    overlay.follow_dock(0.0)
    assert overlay.headroom == DOCK_HEADROOM
    assert overlay._status_opacity() == 0.0
    overlay.follow_dock(-1.0)
    assert overlay.headroom == 0 and overlay._status_opacity() == 1.0
    overlay.follow_dock(1.0)
    assert overlay._status_opacity() == 1.0
    overlay.follow_dock(0.0)
    overlay._drop_label()
    assert overlay.headroom == 0
    overlay.close()
    assert app is not None
