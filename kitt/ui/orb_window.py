from __future__ import annotations

import ctypes
import math
import time
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QImage,
    QMouseEvent,
    QSurfaceFormat,
    QVector2D,
    QVector4D,
)
from PyQt6.QtOpenGL import (
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLVertexArrayObject,
)
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import QMenu

from kitt.config import KittConfig
from kitt.core.events import EventBus, KittState
from kitt.core.i18n import t
from kitt.ui.bounce import Bouncer
from kitt.ui.control_overlay import LINGER_MS, _exclude_window
from kitt.ui.orb_dock import DOCK_MS, DOCK_SIZE, dock_pos, orb_px, resized_pos
from kitt.ui.orb_motion import OrbMotion
from kitt.ui.orb_intro import INTRO_DELAY_MS, INTRO_GLIDE_MS, intro_positions, should_glide

STATE_TO_SHADER_ID: dict[KittState, int] = {
    KittState.BOOT: 0,
    KittState.IDLE: 1,
    KittState.LISTENING: 2,
    KittState.THINKING: 3,
    KittState.SEARCHING: 4,
    KittState.WORKING: 5,
    KittState.SPEAKING: 6,
    KittState.APPROVAL_WAIT: 7,
    KittState.ERROR: 8,
}

_VERT_SRC = (
    "#version 330 core\n"
    "const vec2 POS[4] = vec2[4](vec2(-1.0,-1.0), vec2(1.0,-1.0), vec2(-1.0,1.0), vec2(1.0,1.0));\n"
    "void main() { gl_Position = vec4(POS[gl_VertexID], 0.0, 1.0); }\n"
)


def _load_gl32():
    gl = ctypes.windll.opengl32
    gl.glClearColor.argtypes = [ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
    gl.glClear.argtypes = [ctypes.c_uint]
    gl.glEnable.argtypes = [ctypes.c_uint]
    gl.glBlendFunc.argtypes = [ctypes.c_uint, ctypes.c_uint]
    gl.glDrawArrays.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_int]
    return gl


class OrbWindow(QOpenGLWidget):
    _sig_state = pyqtSignal(object, str)
    _sig_amp = pyqtSignal(float)
    _sig_bands = pyqtSignal(object)
    _sig_mode = pyqtSignal(str, float)
    _sig_dock = pyqtSignal(bool, int)
    dock_moved = pyqtSignal(float)

    def __init__(
        self,
        cfg: KittConfig,
        bus: EventBus,
        on_open_settings: Callable[[], None],
        on_quit: Callable[[], None],
        on_files_dropped: Callable[[list[str]], None] | None = None,
        context_files_provider: Callable[[], list[str]] | None = None,
        on_clear_context: Callable[[], None] | None = None,
        silent_provider: Callable[[], bool] | None = None,
        on_toggle_silent: Callable[[bool], None] | None = None,
    ) -> None:
        super().__init__()
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setAlphaBufferSize(8)
        self.setFormat(fmt)
        self._cfg = cfg
        self._bus = bus
        self._on_open_settings = on_open_settings
        self._on_quit = on_quit
        self._silent_provider = silent_provider
        self._on_toggle_silent = on_toggle_silent
        self._on_files_dropped = on_files_dropped
        self._context_files_provider = context_files_provider
        self._on_clear_context = on_clear_context
        self._program: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._gl = _load_gl32()
        self._gl_error = ""
        self._locs: dict[str, int] = {}
        self._start_t = time.monotonic()
        self._boot_until = self._start_t + 1.8
        self._drag_offset: QPoint | None = None
        self.target_state = bus.current_state
        self.target_amp = 0.0
        self._smooth_amp = 0.0
        self.target_bands = [0.0] * 16
        self._smooth_bands = [0.0] * 16
        self._spec_weight = 0.0
        self._last_bands_t = 0.0
        self._override_time: float | None = None
        self._override_boot: float | None = None
        self.target_modes = {"karr": 0.0, "scan": 0.0}
        self._smooth_modes = {"karr": 0.0, "scan": 0.0}
        self._turbo_t = -1e9
        self._turbo_phase = 0.0
        self._last_tick = time.monotonic()
        self._override_turbo: float | None = None
        self._override_flash: float | None = None
        self._bouncer = Bouncer()
        self.motion = OrbMotion()
        self._home: QPoint | None = None
        self._intro_done = False
        self._intro_center: QPoint | None = None
        self._intro_corner: QPoint | None = None
        self._intro_anim: QPropertyAnimation | None = None
        self.docked = False
        self._scale = 1.0
        self._dock_k = 0.0
        self._rest: QPoint | None = None
        self._from = QPoint()
        self._dock_at = QPoint()
        self._dock_anim = QVariantAnimation(self)
        self._dock_anim.setStartValue(0.0)
        self._dock_anim.setEndValue(1.0)
        self._dock_anim.setDuration(DOCK_MS)
        self._dock_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._dock_anim.valueChanged.connect(self._dock_step)
        self._dock_anim.finished.connect(self._dock_settled)
        self._undock_timer = QTimer(self)
        self._undock_timer.setSingleShot(True)
        self._undock_timer.timeout.connect(self._undock)

        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if cfg.orb_always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setWindowTitle("K.I.T.T.")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop, cfg.orb_always_on_top)
        self.setFixedSize(orb_px(cfg.orb_scale), orb_px(cfg.orb_scale))
        self.setAcceptDrops(True)

        self._sig_state.connect(self._apply_state)
        self._sig_amp.connect(self._apply_amp)
        self._sig_bands.connect(self._apply_bands)
        self._sig_mode.connect(self._apply_mode)
        self._sig_dock.connect(self._apply_dock)
        bus.subscribe_state(self._on_bus_state)
        bus.subscribe_amplitude(self._on_bus_amp)
        bus.subscribe_spectrum(self._on_bus_bands)
        bus.subscribe_mode(lambda name, value: self._sig_mode.emit(name, value))

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_always_on_top(self, on: bool) -> None:
        on = bool(on)
        if bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) == on:
            return
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop, on)
        if visible:
            self.show()
        if self._rest is not None:
            self._float(True)

    def set_scale(self, scale: float) -> None:
        old, new = self.width(), orb_px(scale)
        if new == old:
            return
        self._stop_intro()

        def fit(pos: QPoint) -> QPoint:
            screen = QGuiApplication.screenAt(pos + QPoint(old // 2, old // 2)) or self.screen()
            return resized_pos(pos, old, new, screen.availableGeometry())

        pos = fit(self.pos())
        self.setFixedSize(new, new)
        if self._home is not None:
            self._home = fit(self._home)
        if self._rest is None:
            self.move(pos)
            return
        self._rest = fit(self._rest)
        self._from = fit(self._from)
        self._dock_at = dock_pos(QGuiApplication.primaryScreen().geometry(), new)
        self._dock_step(self._dock_k)

    def set_docked(self, on: bool, linger_ms: int = LINGER_MS) -> None:
        self._sig_dock.emit(on, linger_ms)

    def _apply_dock(self, on: bool, linger_ms: int) -> None:
        if not on:
            if self.docked:
                self._undock_timer.start(linger_ms)
            return
        self._undock_timer.stop()
        screen = QGuiApplication.primaryScreen()
        if self.docked or not self.isVisible() or screen is None:
            return
        self.docked = True
        self._drag_offset = None
        if self._rest is None:
            self._rest = self._rest_pos()
            self._from = self.pos()
        self._stop_intro()
        self._home = None
        self._float(True)
        self._dock_at = dock_pos(screen.geometry(), self.width())
        self._dock_run(QVariantAnimation.Direction.Forward)

    def _rest_pos(self) -> QPoint:
        if self._home is not None:
            return self._home
        if self._intro_corner is not None and (self._intro_anim is not None or self.pos() == self._intro_center):
            return self._intro_corner
        return self.pos()

    def _undock(self) -> None:
        self.docked = False
        if self._rest is not None:
            self._from = self._rest
            self._dock_run(QVariantAnimation.Direction.Backward)

    def _dock_run(self, direction: QVariantAnimation.Direction) -> None:
        self._dock_anim.setDirection(direction)
        if self._dock_anim.state() != QVariantAnimation.State.Running:
            self._dock_anim.start()

    def _dock_step(self, k: float) -> None:
        self._dock_k = k
        self.dock_moved.emit(k if self.isVisible() else -1.0)
        self._scale = 1.0 + (DOCK_SIZE / self.width() - 1.0) * k
        self.move((QPointF(self._from) * (1.0 - k) + QPointF(self._dock_at) * k).toPoint())
        self.update()

    def _dock_settled(self) -> None:
        if self.docked:
            return
        self._rest = None
        self._float(False)
        if self.target_modes["scan"]:
            self._set_screensaver(True)

    def _float(self, on: bool) -> None:
        handle = self.windowHandle()
        if handle is None:
            return
        handle.setFlag(Qt.WindowType.WindowStaysOnTopHint, on or self._always_on_top())
        handle.setFlag(Qt.WindowType.WindowTransparentForInput, on)
        _exclude_window(self, on)
        if on:
            self.raise_()

    def _always_on_top(self) -> bool:
        return bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

    def _on_bus_state(self, state: KittState, detail: str) -> None:
        self.target_state = state
        self._sig_state.emit(state, detail)

    def _on_bus_amp(self, rms: float) -> None:
        self.target_amp = rms
        self._sig_amp.emit(rms)

    def _apply_state(self, state: KittState, _detail: str) -> None:
        self.target_state = state
        if state == KittState.BOOT:
            self._boot_until = time.monotonic() + 1.8

    def _apply_amp(self, rms: float) -> None:
        self.target_amp = rms

    def _on_bus_bands(self, bands: list[float]) -> None:
        self._sig_bands.emit(list(bands))

    def _apply_bands(self, bands: list[float]) -> None:
        self.target_bands = (list(bands) + [0.0] * 16)[:16]
        if any(b > 0.0 for b in self.target_bands):
            self._last_bands_t = time.monotonic()

    def _apply_mode(self, name: str, value: float) -> None:
        if name in self.target_modes:
            self.target_modes[name] = 1.0 if value >= 0.5 else 0.0
            if name == "scan":
                self._set_screensaver(value >= 0.5)
        elif name == "turbo" and value >= 0.5:
            self._turbo_t = time.monotonic()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._intro_done:
            return
        self._intro_done = True
        screen = self.screen()
        if screen is None:
            return
        self._intro_center, self._intro_corner = intro_positions(screen.availableGeometry(), self.width(), self.height())
        self.move(self._intro_center)
        QTimer.singleShot(INTRO_DELAY_MS, self._intro_glide)

    def _intro_glide(self) -> None:
        if not should_glide(self.isVisible(), self._home is not None, self._drag_offset is not None, self.pos(), self._intro_center):
            return
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(INTRO_GLIDE_MS)
        anim.setStartValue(self.pos())
        anim.setEndValue(self._intro_corner)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(self._stop_intro)
        self._intro_anim = anim
        anim.start()

    def _stop_intro(self) -> None:
        if self._intro_anim is not None:
            self._intro_anim.stop()
            self._intro_anim = None

    def _set_screensaver(self, on: bool) -> None:
        if on:
            self._stop_intro()
        if on and self._home is None and self._rest is None and self.isVisible():
            self._home = self.pos()
            self._bouncer.reset(self.x(), self.y())
        elif not on and self._home is not None:
            home, self._home = self._home, None
            self.move(home)

    def _bounce(self, dt: float) -> None:
        if self._home is None or self._drag_offset is not None:
            return
        screen = self.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x, y, hit = self._bouncer.step(
            dt, (self.width(), self.height()), (area.x(), area.y(), area.x() + area.width(), area.y() + area.height())
        )
        self.move(x, y)
        if hit:
            self._boot_until = max(self._boot_until, time.monotonic() + 0.25)

    def turbo_level(self, now: float | None = None) -> float:
        if self._override_turbo is not None:
            return self._override_turbo
        age = (now if now is not None else time.monotonic()) - self._turbo_t
        if age < 0.0 or age > 2.6:
            return 0.0
        if age < 0.3:
            return (age / 0.3) ** 0.6
        return math.exp(-(age - 0.3) * 1.6) * (1.0 - (age - 0.3) / 2.3)

    def turbo_flash(self, now: float | None = None) -> float:
        if self._override_flash is not None:
            return self._override_flash
        age = (now if now is not None else time.monotonic()) - self._turbo_t
        return 0.0 if age < 0.0 or age > 0.12 else 1.0 - age / 0.12

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.1, now - self._last_tick)
        self._last_tick = now
        self._bounce(dt)
        self._turbo_phase += dt * 14.0 * self.turbo_level(now)
        for key, target in self.target_modes.items():
            self._smooth_modes[key] += (target - self._smooth_modes[key]) * 0.06
        alpha = 0.34 if self.target_amp > self._smooth_amp else 0.16
        self._smooth_amp += (self.target_amp - self._smooth_amp) * alpha
        self._smooth_bands = [
            s + (t - s) * (0.45 if t > s else 0.12) for s, t in zip(self._smooth_bands, self.target_bands)
        ]
        spec_on = 1.0 if (time.monotonic() - self._last_bands_t) < 0.25 else 0.0
        self._spec_weight += (spec_on - self._spec_weight) * 0.12
        self.motion.step(dt, self.target_state, self._smooth_amp, self._cursor_offset(), self.width() / 2.0)
        self.update()

    def _cursor_offset(self) -> tuple[float, float] | None:
        try:
            pos = QCursor.pos()
            center = self.mapToGlobal(QPoint(self.width() // 2, self.height() // 2))
        except Exception:
            return None
        return float(pos.x() - center.x()), float(pos.y() - center.y())

    def initializeGL(self) -> None:
        try:
            frag_path = Path(__file__).with_name("orb.frag")
            frag_src = frag_path.read_text(encoding="utf-8")
            prog = QOpenGLShaderProgram(self)
            if not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERT_SRC):
                self._gl_error = prog.log()
                return
            if not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, frag_src):
                self._gl_error = prog.log()
                return
            if not prog.link():
                self._gl_error = prog.log()
                return
            self._program = prog
            self._locs = {
                name: prog.uniformLocation(name)
                for name in ("u_resolution", "u_origin", "u_dock", "u_time", "u_amp", "u_state", "u_boot", "u_spec", "u_b0", "u_b1", "u_b2", "u_b3", "u_karr", "u_scan", "u_turbo", "u_tphase", "u_flash", "u_pulse", "u_gaze")
            }
            vao = QOpenGLVertexArrayObject(self)
            vao.create()
            self._vao = vao
            self._gl_error = ""
        except Exception as exc:
            self._gl_error = str(exc)

    def paintGL(self) -> None:
        if self._program is None:
            return
        try:
            self._gl.glClearColor(0.0, 0.0, 0.0, 0.0)
            self._gl.glClear(0x00004000)
            self._gl.glEnable(0x0BE2)
            self._gl.glBlendFunc(0x0302, 0x0303)

            dpr = self.devicePixelRatioF()
            w = max(1.0, self.width() * dpr)
            h = max(1.0, self.height() * dpr)
            now = time.monotonic()
            t = self._override_time if self._override_time is not None else (now - self._start_t)
            if self._override_boot is not None:
                boot_v = self._override_boot
            else:
                rem = self._boot_until - now
                boot_v = max(0.0, min(1.0, rem / 1.8))

            self._program.bind()
            self._program.setUniformValue(self._locs["u_resolution"], QVector2D(float(w * self._scale), float(h * self._scale)))
            self._program.setUniformValue(self._locs["u_origin"], QVector2D(float(w * (1.0 - self._scale) / 2.0), float(h * (1.0 - self._scale) / 2.0)))
            self._program.setUniformValue(self._locs["u_dock"], float(self._dock_k))
            self._program.setUniformValue(self._locs["u_time"], float(t))
            self._program.setUniformValue(self._locs["u_amp"], float(self._smooth_amp))
            self._program.setUniformValue(self._locs["u_state"], int(STATE_TO_SHADER_ID.get(self.target_state, 1)))
            self._program.setUniformValue(self._locs["u_boot"], float(boot_v))
            self._program.setUniformValue(self._locs["u_spec"], float(self._spec_weight))
            self._program.setUniformValue(self._locs["u_karr"], float(self._smooth_modes["karr"]))
            self._program.setUniformValue(self._locs["u_scan"], float(self._smooth_modes["scan"]))
            self._program.setUniformValue(self._locs["u_turbo"], float(self.turbo_level(now)))
            self._program.setUniformValue(self._locs["u_tphase"], float(self._turbo_phase))
            self._program.setUniformValue(self._locs["u_flash"], float(self.turbo_flash(now)))
            self._program.setUniformValue(self._locs["u_pulse"], float(self.motion.pulse))
            self._program.setUniformValue(self._locs["u_gaze"], QVector2D(float(self.motion.gaze[0]), float(self.motion.gaze[1])))
            b = self._smooth_bands
            for i in range(4):
                self._program.setUniformValue(
                    self._locs[f"u_b{i}"], QVector4D(b[i * 4], b[i * 4 + 1], b[i * 4 + 2], b[i * 4 + 3])
                )
            if self._vao is not None:
                self._vao.bind()
            self._gl.glDrawArrays(0x0005, 0, 4)
            if self._vao is not None:
                self._vao.release()
            self._program.release()
        except Exception as exc:
            self._gl_error = str(exc)

    def render_preview(
        self,
        state: KittState,
        amp: float,
        t: float = 2.4,
        boot: float = 0.0,
        bands: list[float] | None = None,
        karr: float = 0.0,
        scan: float = 0.0,
        turbo: float = 0.0,
        flash: float = 0.0,
    ) -> QImage:
        self._override_flash = flash
        self._smooth_modes = {"karr": karr, "scan": scan}
        self._override_turbo = turbo
        self._turbo_phase = turbo * 6.0
        self.target_state = state
        self._smooth_bands = (list(bands or []) + [0.0] * 16)[:16]
        self._spec_weight = 1.0 if bands else 0.0
        self.target_amp = amp
        self._smooth_amp = amp
        self._override_time = t
        self._override_boot = boot
        self.show()
        self.repaint()
        img = self.grabFramebuffer()
        self._override_time = None
        self._override_boot = None
        self._override_turbo = None
        self._override_flash = None
        return img

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._stop_intro()
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        elif event.button() == Qt.MouseButton.RightButton:
            menu = QMenu(self)
            act_set = QAction(t("Ayarlar"), self)
            act_hide = QAction(t("Gizle"), self)
            act_quit = QAction(t("Çıkış"), self)
            act_set.triggered.connect(self._on_open_settings)
            act_hide.triggered.connect(self.hide)
            act_quit.triggered.connect(self._on_quit)
            menu.addAction(act_set)
            if self._on_toggle_silent is not None:
                act_silent = QAction(t("Sessiz Mod"), self)
                act_silent.setCheckable(True)
                act_silent.setChecked(bool(self._silent_provider()) if self._silent_provider else False)
                act_silent.toggled.connect(self._on_toggle_silent)
                menu.addAction(act_silent)
            ctx_files = self._context_files_provider() if self._context_files_provider else []
            if ctx_files and self._on_clear_context is not None:
                act_clear = QAction(t("Bağlam Dosyalarını Temizle ({n})", n=len(ctx_files)), self)
                act_clear.triggered.connect(self._on_clear_context)
                menu.addAction(act_clear)
            menu.addAction(act_hide)
            menu.addSeparator()
            menu.addAction(act_quit)
            menu.exec(event.globalPosition().toPoint())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime is not None and mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]
        if not paths:
            event.ignore()
            return
        self._boot_until = time.monotonic() + 0.7
        if self._on_files_dropped is not None:
            self._on_files_dropped(paths)
        event.acceptProposedAction()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_open_settings()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
