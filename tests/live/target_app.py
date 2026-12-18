import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QApplication, QGridLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QWidget

TITLE, LOG = sys.argv[1], Path(sys.argv[2])
X, Y = int(sys.argv[3]), int(sys.argv[4])


def log(line: str) -> None:
    with LOG.open("a", encoding="utf-8") as out:
        out.write(line + "\n")


def native_rect(widget: QWidget) -> tuple[int, int, int, int]:
    top = widget.window()
    ratio = top.devicePixelRatioF()
    origin = wintypes.POINT(0, 0)
    ctypes.windll.user32.ClientToScreen(int(top.winId()), ctypes.byref(origin))
    pos = widget.mapTo(top, widget.rect().topLeft())
    left = origin.x + round(pos.x() * ratio)
    up = origin.y + round(pos.y() * ratio)
    return left, up, left + round(widget.width() * ratio), up + round(widget.height() * ratio)


class Target(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(TITLE)
        self.move(X, Y)
        self.resize(560, 520)
        grid = QGridLayout(self)
        self.save = QPushButton("Kaydet")
        self.settings = QPushButton("Ayarlar")
        self.delete = QPushButton("Sil")
        self.note = QLineEdit()
        self.note.setAccessibleName("Not kutusu")
        self.items = QPlainTextEdit("\n".join(f"Satır {i}" for i in range(400)))
        self.items.setAccessibleName("Liste")
        self.items.setReadOnly(True)
        self.still = QLabel("Sabit alan")
        self.still.setFixedSize(220, 90)
        self.still.setStyleSheet("background:#777777;color:#777777")
        self.green = False
        self.save.setMinimumHeight(70)
        self.save.setStyleSheet("background:#c0392b;color:white")
        for col, button in enumerate((self.save, self.settings, self.delete)):
            grid.addWidget(button, 0, col)
            button.clicked.connect(lambda _=False, b=button: self.clicked(b))
        grid.addWidget(self.note, 1, 0, 1, 3)
        grid.addWidget(self.items, 2, 0, 1, 3)
        grid.addWidget(self.still, 3, 0, 1, 3)
        self.note.textChanged.connect(lambda text: log(f"text {text}"))
        self.items.verticalScrollBar().valueChanged.connect(lambda v: log(f"scroll {v}"))
        QShortcut(QKeySequence("Ctrl+S"), self, activated=lambda: log("key ctrl+s"))
        QTimer.singleShot(400, self.announce)

    def clicked(self, button: QPushButton) -> None:
        if button is self.save:
            self.green = not self.green
            self.save.setStyleSheet(f"background:{'#27ae60' if self.green else '#c0392b'};color:white")
        log(f"click {button.text()}")

    def announce(self) -> None:
        for name, widget in (("Kaydet", self.save), ("Ayarlar", self.settings), ("Sil", self.delete),
                             ("Not", self.note), ("Liste", self.items), ("Sabit", self.still)):
            log("geom {} {} {} {} {}".format(name, *native_rect(widget)))
        log(f"dpr {self.devicePixelRatioF()}")
        log("ready")


if __name__ == "__main__":
    app = QApplication(sys.argv[:1])
    window = Target()
    window.show()
    sys.exit(app.exec())
