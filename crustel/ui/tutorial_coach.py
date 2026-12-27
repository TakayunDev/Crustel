# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Non-interactive spotlight over the walkthrough's current action."""

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


class TutorialCoach(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.target = None
        self.message = ""
        self.stage = 0
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.advance)
        self.automatic = True
        self.pulse = QVariantAnimation(self)
        self.pulse.setDuration(2100)
        self.pulse.setLoopCount(-1)
        self.pulse.setStartValue(0.0)
        self.pulse.setKeyValueAt(.5, 1.0)
        self.pulse.setEndValue(0.0)
        self.pulse.setEasingCurve(QEasingCurve.InOutSine)
        self.pulse.valueChanged.connect(self.repaint_ring)
        self.hide()

    def point_to(self, target=None, message="", *, automatic=True):
        if (self.target, self.message, self.automatic) == (target, message, automatic):
            return
        self.target = target
        self.message = message
        self.automatic = automatic
        self.restart()

    def restart(self):
        self.stage = 0
        self.delay.stop()
        self.hide()
        if self.target and self.automatic:
            self.delay.start(5000)

    def eventFilter(self, watched, event):
        if self.target and event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel,
                                             QEvent.MouseMove) and isinstance(watched, QWidget):
            dialog = self.parentWidget()
            if watched.window() is dialog and watched is not dialog.hint_button:
                self.restart()
        return False

    def advance(self, manual=False):
        self.delay.stop()
        if not self.target or not self.target.isVisible():
            return
        if manual and self.stage == 3:
            self.restart()
            return
        self.stage = 3 if manual else self.stage + 1
        if self.stage == 1:
            self.delay.start(5000)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        if self.isVisible():
            self.pulse.start()
        self.update()

    def hideEvent(self, event):
        self.pulse.stop()
        super().hideEvent(event)

    def focus_rect(self):
        top = self.target.mapTo(self.parentWidget(), QPoint())
        return QRectF(top.x(), top.y(), self.target.width(), self.target.height()).adjusted(-4, -4, 4, 4)

    def repaint_ring(self):
        if self.target:
            self.update(self.focus_rect().adjusted(-10, -10, 10, 10).toAlignedRect())

    def paintEvent(self, event):
        if not self.target or not self.target.isVisible():
            return
        focus = self.focus_rect()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            if self.stage == 3 and self.message:
                shade = QPainterPath()
                panel = self.parentWidget().operation_panel()
                shade.addRect(QRectF(panel.geometry()))
                shade.addRoundedRect(focus, 8, 8)
                painter.save()
                painter.setClipRect(panel.geometry())
                painter.fillPath(shade, QColor(0, 0, 0, 51))
                painter.restore()
            strength = self.pulse.currentValue() or 0
            color = self.palette().link().color()
            glow = QColor(color)
            glow.setAlphaF(.12 + .2 * strength)
            painter.setPen(QPen(glow, 5 + 7 * strength))
            painter.drawRoundedRect(focus, 8, 8)
            color.setAlphaF(.72 + .28 * strength)
            painter.setPen(QPen(color, 2))
            painter.drawRoundedRect(focus, 8, 8)
            if self.stage >= 2 and self.message:
                self.draw_bubble(painter, focus)

    def draw_bubble(self, painter, focus):
        font = painter.font()
        font.setPixelSize(14)
        font.setBold(True)
        painter.setFont(font)
        flags = Qt.AlignCenter | Qt.TextWordWrap
        measured = painter.fontMetrics().boundingRect(0, 0, min(320, self.width()-72), 500,
                                                       flags, self.message)
        width, height = measured.width() + 32, measured.height() + 20
        center = focus.center().x()
        # Place navigation hints in the free space between Back and Next.
        if self.height() - focus.bottom() < 48 and focus.left() > width + 135:
            y = focus.center().y()
            edge = focus.left() - 19
            rect = QRectF(edge - width, y - height / 2, width, height)
            tail = QPainterPath()
            tail.moveTo(edge - 1, y - 10)
            tail.lineTo(edge + 11, y)
            tail.lineTo(edge - 1, y + 10)
        else:
            left = max(12, min(center - width / 2, self.width() - width - 12))
            above = focus.top() > height + 32
            top = focus.top() - height - 19 if above else focus.bottom() + 19
            rect = QRectF(left, top, width, height)
            tail = QPainterPath()
            edge = rect.bottom() if above else rect.top()
            sign = 1 if above else -1
            tail.moveTo(center - 10, edge - sign)
            tail.lineTo(center, edge + sign * 11)
            tail.lineTo(center + 10, edge - sign)
        tail.closeSubpath()
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        path = path.united(tail)
        painter.fillPath(path.translated(0, 3), QColor(0, 0, 0, 60))
        painter.fillPath(path, self.palette().link())
        painter.setPen(self.palette().window().color())
        painter.drawText(rect, flags, self.message)
