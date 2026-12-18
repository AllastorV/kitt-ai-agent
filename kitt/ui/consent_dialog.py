from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QMessageBox

from kitt.core.i18n import t

TIMEOUT_MS = 30_000


def ask_screen_consent(on_answer: Callable[[str], None]) -> QMessageBox:
    box = QMessageBox()
    box.setWindowTitle("K.I.T.T.")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(t("K.I.T.T. ekranına bakmak istiyor. Görüntü okunduktan sonra silinir."))
    box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    once = box.addButton(t("İzin ver"), QMessageBox.ButtonRole.AcceptRole)
    five = box.addButton(t("5 dk izin ver"), QMessageBox.ButtonRole.AcceptRole)
    deny = box.addButton(t("Reddet"), QMessageBox.ButtonRole.RejectRole)
    done = {"sent": False}

    def answer(value: str) -> None:
        if done["sent"]:
            return
        done["sent"] = True
        on_answer(value)

    def clicked(button) -> None:
        answer("once" if button is once else "five" if button is five else "no")

    box.buttonClicked.connect(clicked)
    box.finished.connect(lambda _code: answer("no"))
    QTimer.singleShot(TIMEOUT_MS, lambda: (answer("no"), box.close()))
    box.setDefaultButton(deny)
    box.open()
    box.raise_()
    box.activateWindow()
    return box
