"""The on-screen orb: shows state, captions and approval buttons, and takes typed commands."""
import ctypes
import math
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QIcon, QPainter, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget)

COLORS = {"starting": "#7a8794", "idle": "#3b82a6", "listening": "#38e0c0", "thinking": "#f2b84b",
          "acting": "#ff8a3d", "speaking": "#4cc4ff", "confirming": "#ff5d73", "muted": "#59616b",
          "error": "#ff4040"}
LABELS = {"starting": "Starting", "idle": "", "listening": "Listening", "thinking": "Thinking",
          "acting": "Working", "speaking": "", "confirming": "Your call", "muted": "Muted",
          "error": "Problem"}


def icon(color: str) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color), 7))
    p.drawEllipse(9, 9, 46, 46)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(23, 23, 18, 18)
    p.end()
    return QIcon(pix)


class Orb(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedSize(120, 120)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Drag to move. Right-click for options.")
        self.mode, self.level, self.phase = "starting", 0.0, 0.0
        self._press = None
        self._moved = False
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self._tick)

    def animate(self, on: bool):
        self.timer.start() if on else self.timer.stop()

    def _tick(self):
        self.phase += {"thinking": 0.16, "acting": 0.2, "starting": 0.1}.get(self.mode, 0.04)
        self.level *= 0.86
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color, c = QColor(COLORS[self.mode]), QPointF(60, 60)
        pulse = min(1.0, self.level * 9) + 0.08 * math.sin(self.phase * 1.5)
        radius = 21 + 9 * pulse
        glow = QRadialGradient(c, 58)
        for stop, alpha in ((0, 150), (0.45, 60), (1, 0)):
            shade = QColor(color)
            shade.setAlpha(alpha)
            glow.setColorAt(stop, shade)
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, 58, 58)
        p.setBrush(QColor(8, 14, 20, 225))
        p.drawEllipse(c, 44, 44)
        core = QRadialGradient(c, radius)
        core.setColorAt(0, QColor("#ffffff"))
        core.setColorAt(0.35, color.lighter(135))
        core.setColorAt(1, color.darker(170))
        p.setBrush(core)
        p.drawEllipse(c, radius, radius)
        p.setBrush(Qt.NoBrush)
        for r, width, speed, spans in ((38, 3, 1, 3), (43, 1.5, -0.6, 5)):
            p.setPen(QPen(color, width, Qt.SolidLine, Qt.FlatCap))
            for n in range(spans):
                start = math.degrees(self.phase * speed) + n * 360 / spans
                p.drawArc(QRectF(60 - r, 60 - r, 2 * r, 2 * r), int(start * 16), int(210 / spans * 16))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.globalPosition().toPoint() - self.window().pos()
            self._moved = False
            self._origin = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e):
        if self._press is not None:
            here = e.globalPosition().toPoint()
            if (here - self._origin).manhattanLength() > 6:
                self._moved = True
            if self._moved:
                self.window().move(here - self._press)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._press is not None:
            self._press = None
            if not self._moved:
                self.clicked.emit()


class HUD(QWidget):
    # Signals let the audio and worker threads update the window safely.
    _state, _caption, _heard = Signal(str, str), Signal(str), Signal(str)
    _level, _confirm, _pass = Signal(float), Signal(str, str), Signal(bool)
    _show, _leave, _fail, _off = Signal(bool), Signal(int), Signal(str), Signal()

    def __init__(self, name: str):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle(name)
        self.name, self.assistant = name, None
        self.setFixedWidth(380)
        self.setStyleSheet("""
            #card { background: rgba(8,14,20,232); border: 1px solid rgba(120,170,200,70); border-radius: 12px; }
            QLabel { color: #dbe7ef; font: 10.5pt 'Segoe UI'; background: transparent; }
            #heard { color: #8fa6b5; font-size: 9.5pt; }
            #detail { color: #ffd9a0; font: 9pt 'Consolas'; }
            #status { color: #a9bdca; font: 9pt 'Segoe UI Semibold'; background: rgba(8,14,20,200);
                      border-radius: 8px; padding: 3px 9px; }
            QLineEdit { background: rgba(8,14,20,240); color: white; border: 1px solid #3b82a6;
                        border-radius: 8px; padding: 7px; font: 10.5pt 'Segoe UI'; }
            QPushButton { color: white; border: 0; border-radius: 7px; padding: 7px 20px; font: 10pt 'Segoe UI Semibold'; }
            #yes { background: #1f8f6b; } #yes:hover { background: #27ad82; }
            #no { background: #7d3040; } #no:hover { background: #a03c50; }""")

        self.card = QFrame(objectName="card")
        self.heard_label = QLabel(objectName="heard", wordWrap=True)
        self.caption_label = QLabel(wordWrap=True)
        self.detail_label = QLabel(objectName="detail", wordWrap=True)
        for label in (self.heard_label, self.caption_label, self.detail_label):
            label.setTextFormat(Qt.PlainText)
        self.yes, self.no = QPushButton("Yes", objectName="yes"), QPushButton("No", objectName="no")
        self.buttons = QWidget()
        row = QHBoxLayout(self.buttons)
        row.setContentsMargins(0, 4, 0, 0)
        row.addStretch()
        row.addWidget(self.no)
        row.addWidget(self.yes)
        inside = QVBoxLayout(self.card)
        inside.setContentsMargins(14, 11, 14, 12)
        for w in (self.heard_label, self.caption_label, self.detail_label, self.buttons):
            inside.addWidget(w)
        self.input = QLineEdit(placeholderText=f"Type to {name}, then Enter")
        self.status = QLabel(objectName="status")
        self.orb = Orb()
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(self.status, 0, Qt.AlignVCenter)
        bottom.addWidget(self.orb)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch()
        layout.addWidget(self.card)
        layout.addWidget(self.input)
        layout.addLayout(bottom)
        for w in (self.card, self.input, self.detail_label, self.buttons, self.status):
            w.hide()

        self.fade = QTimer(self, singleShot=True, interval=9000)
        self.fade.timeout.connect(self._hide_card)
        self._state.connect(self._set_state)
        self._caption.connect(self._set_caption)
        self._heard.connect(self._set_heard)
        self._level.connect(lambda v: setattr(self.orb, "level", max(v, self.orb.level)))
        self._confirm.connect(self._set_confirm)
        self._pass.connect(self._set_passthrough)
        # Called by other threads:
        self.state, self.caption, self.heard = self._state.emit, self._caption.emit, self._heard.emit
        self.level, self.confirm, self.passthrough = self._level.emit, self._confirm.emit, self._pass.emit
        self._show.connect(self._set_visible)
        self._leave.connect(lambda code: QApplication.exit(code))
        self._fail.connect(self._set_failed)
        self._off.connect(self._screen_off)
        self.visible, self.leave, self.fail, self.screen_off = \
            self._show.emit, self._leave.emit, self._fail.emit, self._off.emit

    def attach(self, assistant):
        self.assistant = assistant
        self.orb.clicked.connect(lambda: assistant.talk())
        self.yes.clicked.connect(lambda: self._clicked(True))
        self.no.clicked.connect(lambda: self._clicked(False))
        self.input.returnPressed.connect(self._typed)
        self.menu = QMenu()
        self.menu.addAction("Type a command").triggered.connect(lambda: self.show_input())
        self.menu.addAction("Stop").triggered.connect(lambda: assistant.stop())
        self.mute = QAction("Mute microphone", self.menu, checkable=True)
        self.mute.toggled.connect(lambda on: assistant.set_muted(on))
        self.menu.addAction(self.mute)
        self.menu.addSeparator()
        self.menu.addAction("Hide").triggered.connect(lambda: assistant.show(False))
        self.menu.addAction("Quit").triggered.connect(lambda: QApplication.quit())
        self.tray = QSystemTrayIcon(icon(COLORS["idle"]), self)
        self.tray.setToolTip(self.name)
        self.tray.setContextMenu(self.menu)

    def _set_visible(self, on: bool):
        """Appear in the corner with the tray icon, or leave the screen completely."""
        self.tray.setVisible(on)
        self.orb.animate(on)
        if not on:
            self.hide()
        elif not self.isVisible():
            self.place()

    def _set_failed(self, label: str):
        """Without a voice, the screen is the only way left to say what is wrong."""
        self._set_visible(True)
        self._set_state("error", label)

    def _screen_off(self):
        user32 = ctypes.windll.user32
        user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.DefWindowProcW(int(self.winId()), 0x0112, 0xF170, 2)      # WM_SYSCOMMAND, SC_MONITORPOWER, off

    def place(self):
        area = QApplication.primaryScreen().availableGeometry()
        self.show()
        self._refit()
        self.move(area.right() - self.width() - 12, area.bottom() - self.height() - 12)
        # Keep the orb out of screenshots, so it never hides what is being worked on.
        ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(int(self.winId())), 0x11)

    def _refit(self):
        bottom = self.geometry().bottom()
        self.layout().activate()
        layout = self.layout()
        self.setFixedHeight(layout.totalHeightForWidth(self.width()) if layout.hasHeightForWidth()
                            else layout.totalSizeHint().height())
        self.move(self.x(), bottom - self.height() + 1)

    def _hide_card(self):
        if not self.buttons.isVisible():
            self.card.hide()
            self.heard_label.clear()
            self.caption_label.clear()
            self._refit()

    def _show_card(self):
        self.heard_label.setVisible(bool(self.heard_label.text()))
        self.caption_label.setVisible(bool(self.caption_label.text()))
        self.card.show()
        self._refit()
        self.fade.start()

    def _set_state(self, mode, label):
        self.orb.mode = mode
        text = label or LABELS[mode]
        self.status.setText(text if len(text) < 38 else text[:36] + "\u2026")
        self.status.setVisible(bool(text))
        if self.assistant:
            self.tray.setIcon(icon(COLORS[mode]))
            if mode in ("muted", "idle", "listening") and self.mute.isChecked() != self.assistant.muted:
                self.mute.blockSignals(True)
                self.mute.setChecked(self.assistant.muted)
                self.mute.blockSignals(False)

    def _set_caption(self, text):
        self.caption_label.setText(text)
        self._show_card()

    def _set_heard(self, text):
        self.heard_label.setText(f"\u201c{text}\u201d")
        self.caption_label.clear()
        self._show_card()

    def _clicked(self, yes):
        # A second click meant for the last question must not answer the next one.
        if time.monotonic() - self._asked_at > 0.7:
            self.assistant.answer(yes)

    _asked_at = 0.0

    def _set_confirm(self, question, detail):
        self._asked_at = time.monotonic()
        self.detail_label.setText(detail if len(detail) < 600 else detail[:600] + "\n\u2026")
        self.detail_label.setVisible(bool(question and detail))
        self.buttons.setVisible(bool(question))
        self.caption_label.setText(question)
        self._show_card()

    def _set_passthrough(self, on):
        """Let the assistant's own clicks land on whatever is behind the orb."""
        if not self.isVisible():
            return
        user32, hwnd = ctypes.windll.user32, wintypes.HWND(int(self.winId()))
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x20 if on else style & ~0x20)

    def show_input(self):
        self.input.show()
        self._refit()
        self.activateWindow()
        self.input.setFocus()

    def _typed(self):
        text = self.input.text()
        self.input.clear()
        self.input.hide()
        self._refit()
        self.assistant.submit(text)

    def contextMenuEvent(self, e):
        self.menu.popup(e.globalPos())


def hotkeys(bindings: dict[str, callable], on_error):
    """Register global hotkeys. Uses RegisterHotKey, so no other key presses are ever seen."""
    from .tools.computer import parse_keys
    modifiers = {0x12: 1, 0x11: 2, 0x10: 4, 0x5B: 8}

    def loop():
        user32 = ctypes.windll.user32
        actions = {}
        for n, (combo, action) in enumerate(bindings.items(), 1):
            codes = parse_keys(combo)
            mods = sum(modifiers[c] for c in codes[:-1])
            if user32.RegisterHotKey(None, n, mods | 0x4000, codes[-1]):
                actions[n] = action
            else:
                on_error(combo)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in actions:
                actions[msg.wParam]()
    threading.Thread(target=loop, daemon=True, name="hotkeys").start()
