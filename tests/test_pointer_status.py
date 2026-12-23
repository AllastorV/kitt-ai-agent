import time

import pytest
from PyQt6.QtWidgets import QApplication

from kitt.core import step_labels
from kitt.core.control_session import ControlSession
from kitt.core.events import KittState
from kitt.core.i18n import EN
from kitt.core.step_labels import is_pointer_action, pointer_status
from kitt.ui.control_overlay import ControlOverlay


def test_action_wins_over_state_and_every_status_is_translated():
    assert pointer_status("ui_click", KittState.THINKING) == "Tıklıyor…"
    assert pointer_status("", KittState.THINKING) == "Düşünüyor…"
    assert pointer_status("", KittState.IDLE) == ""
    assert pointer_status("blender_render", KittState.IDLE) == "Çalışıyor…"
    assert is_pointer_action("ui_click") and not is_pointer_action("routine_run")
    texts = [*step_labels._STATUS_ACTIONS, *step_labels._STATE_STATUS.values()]
    assert all(text in EN for text in texts)


def test_activity_returns_to_the_outer_one():
    session = ControlSession()
    seen = []
    session.on_activity(lambda: seen.append(session.activity))
    with session.doing("open_app"):
        with session.doing("wait"):
            pass
    assert seen == ["open_app", "wait", "open_app", ""]


def spin(app, done):
    end = time.monotonic() + 2
    while not done() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert done()


def test_actions_show_at_once_and_gaps_do_not_flicker():
    app = QApplication.instance() or QApplication([])
    overlay = ControlOverlay()
    overlay._apply_status("Tıklıyor…", True)
    overlay._apply_status("Düşünüyor…")
    assert overlay.status == "Tıklıyor…"
    overlay._apply_status("Yazıyor…", True)
    assert overlay.status == "Yazıyor…"
    overlay._apply_status("Düşünüyor…")
    spin(app, lambda: overlay.status == "Düşünüyor…")
    overlay.close()


def test_pending_approval_keeps_the_cursor_until_it_expires():
    app = QApplication.instance() or QApplication([])
    overlay = ControlOverlay()
    overlay._apply_state(True, "kitt")
    overlay._apply_point(200, 200, True)
    spin(app, lambda: not overlay._glide_timer.isActive())
    overlay._apply_waiting(0.3)
    overlay._apply_state(False, "kitt")
    assert overlay.status == "Onay bekliyor…" and not overlay._pointer_timer.isActive()
    spin(app, lambda: not overlay.waiting)
    assert overlay.status != "Onay bekliyor…" and overlay._pointer_timer.isActive()
    overlay._apply_state(True, "kitt")
    assert not overlay._pointer_timer.isActive()
    overlay.close()


@pytest.mark.asyncio
async def test_asking_first_never_claims_to_click(tmp_path):
    from tests.test_pc_control import make_assistant

    assistant, *_ = make_assistant(tmp_path)
    seen = []
    assistant.session.on_activity(lambda: seen.append(assistant.session.activity))
    ok, detail = await assistant.run("shutdown", "")
    assert ok and assistant.confirm.remaining() > 0, detail
    assert seen == []
    assistant.confirm.clear()
    assert assistant.confirm.remaining() == 0


def test_shared_dot_still_fades_while_approval_is_pending():
    app = QApplication.instance() or QApplication([])
    overlay = ControlOverlay()
    overlay._apply_point(200, 200, False)
    spin(app, lambda: overlay._pointer_timer.isActive())
    overlay._apply_waiting(30)
    assert overlay._pointer_timer.isActive()
    overlay.close()
