# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared UI helpers and a GUI-thread dispatcher for background work."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QMessageBox, QSizePolicy,
                               QWidget, QMenu, QStyle, QComboBox, QStyledItemDelegate)
import image_actions
from crustel.ui.popup_menu import popup_menu, submenu
from crustel.core.i18n_manager import get_language, t
from crustel.ui.image_grid import decode


class YesNoDialog(QMessageBox):
    def __init__(self, parent, title, message, default=QMessageBox.No):
        super().__init__(QMessageBox.Question, title, message, QMessageBox.Yes | QMessageBox.No, parent)
        self.setOption(QMessageBox.Option.DontUseNativeDialog, True)
        self.show_mnemonics(False)
        self.button(QMessageBox.Yes).setToolTip("Alt+Y")
        self.button(QMessageBox.No).setToolTip("Alt+N")
        self.setDefaultButton(default)

    def show_mnemonics(self, visible):
        marker = "&" if visible else ""
        for result, label, key in ((QMessageBox.Yes, "common.yes", "Y"),
                                   (QMessageBox.No, "common.no", "N")):
            button = self.button(result)
            button.setText(f"{t(label)} ({marker}{key})")
            # Keep the explicit Alt handlers in charge of activation and repeat.
            button.setShortcut(QKeySequence())

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.show_mnemonics(False)
        super().changeEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Alt and not event.isAutoRepeat():
            self.show_mnemonics(False)
        super().keyReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Alt and not event.isAutoRepeat():
            self.show_mnemonics(True)
        if event.modifiers() == Qt.AltModifier and event.key() in (Qt.Key_Y, Qt.Key_N):
            event.accept()
            if not event.isAutoRepeat():
                self.button(QMessageBox.Yes if event.key() == Qt.Key_Y else QMessageBox.No).click()
            return
        super().keyPressEvent(event)

    @classmethod
    def ask(cls, parent, title, message, default=QMessageBox.No):
        dialog = cls(parent, title, message, default)
        result = dialog.exec()
        dialog.deleteLater()
        return result


class IconButton(QPushButton):
    """Small palette-aware controls for image browsing and similarity search."""

    def __init__(self, symbol, callback=None):
        super().__init__()
        self.symbol = symbol
        self.setFixedSize(30, 30)
        self.setStyleSheet("padding: 0;")
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        if callback:
            self.clicked.connect(lambda: callback())

    def describe(self, key):
        self.setToolTip(t(key))
        self.setAccessibleName(t(key))

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.translate(15, 15)
            p.setPen(QPen(self.palette().buttonText().color(), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if self.symbol == "home":
                p.drawPolyline([QPoint(x, y) for x, y in [(-9, 0), (0, -8), (9, 0)]])
                p.drawPolyline([QPoint(x, y) for x, y in [(-7, -1), (-7, 8), (-2, 8), (-2, 2),
                                                          (2, 2), (2, 8), (7, 8), (7, -1)]])
            elif self.symbol == "filter":
                for y, x in ((-5, -3), (5, 3)):
                    p.drawLine(-9, y, x - 3, y)
                    p.drawLine(x + 3, y, 9, y)
                    p.drawEllipse(QPoint(x, y), 3, 3)
            elif self.symbol == "search":
                p.drawEllipse(-8, -8, 12, 12)
                p.drawLine(3, 3, 8, 8)
            elif self.symbol in ("rotate_left", "rotate_right"):
                if self.symbol == "rotate_right":
                    p.scale(-1, 1)
                p.drawArc(-7, -7, 14, 14, 145 * 16, -285 * 16)
                p.drawPolyline([QPoint(-7, -9), QPoint(-7, -3), QPoint(-1, -3)])
            elif self.symbol == "sort":
                for y, end in ((-6, 3), (0, 0), (6, -3)):
                    p.drawLine(-9, y, end, y)
                p.drawLine(6, -7, 6, 7)
                p.drawPolyline([QPoint(3, 4), QPoint(6, 7), QPoint(9, 4)])
            elif self.symbol == "calendar":
                p.drawRoundedRect(-8, -7, 16, 15, 2, 2)
                p.drawLine(-8, -2, 8, -2)
                for x in (-4, 4):
                    p.drawLine(x, -9, x, -5)
                for x in (-4, 0, 4):
                    p.drawPoint(x, 3)
            elif self.symbol == "grid":
                for x in (-8, 2):
                    for y in (-8, 2):
                        p.drawRoundedRect(x, y, 6, 6, 1, 1)
            elif self.symbol == "info":
                p.drawEllipse(-8, -8, 16, 16)
                p.drawPoint(0, -4)
                p.drawLine(0, -1, 0, 4)
            elif self.symbol == "folder":
                p.drawPolygon([QPoint(x, y) for x, y in
                               [(-9, -7), (-3, -7), (0, -4), (9, -4), (9, 7), (-9, 7)]])
                p.drawLine(-9, -1, 9, -1)
            elif self.symbol == "down":
                p.drawLine(-5, -2, 0, 3)
                p.drawLine(0, 3, 5, -2)
            elif self.symbol == "more":
                p.setPen(Qt.NoPen)
                p.setBrush(self.palette().buttonText())
                for x in (-6, 0, 6):
                    p.drawEllipse(x - 2, -2, 4, 4)
            elif self.symbol == "settings":
                p.drawEllipse(-6, -6, 12, 12)
                p.drawEllipse(-2, -2, 4, 4)
                for _ in range(8):
                    p.drawLine(0, -6, 0, -8)
                    p.rotate(45)
            elif self.symbol == "view":
                p.drawRoundedRect(-9, -7, 18, 14, 2, 2)
                p.drawEllipse(3, -4, 2, 2)
                p.drawPolyline([QPoint(-8, 5), QPoint(-2, -1), QPoint(5, 6)])
            elif self.symbol == "copy":
                p.drawRoundedRect(-4, -4, 11, 13, 2, 2)
                p.drawPolyline([QPoint(-7, 4), QPoint(-8, 4), QPoint(-8, -8), QPoint(3, -8), QPoint(3, -7)])
            elif self.symbol == "stack":
                p.drawPolygon([QPoint(0, -8), QPoint(9, -4), QPoint(0, 0), QPoint(-9, -4)])
                for y in (0, 4):
                    p.drawPolyline([QPoint(-9, y), QPoint(0, y+4), QPoint(9, y)])
            elif self.symbol in ("back", "forward"):
                if self.symbol == "forward":
                    p.rotate(180)
                p.drawPolyline([QPoint(3, -6), QPoint(-3, 0), QPoint(3, 6)])


def show_popup(popup, anchor, *, align_left=False):
    """Align a floating panel with its button, keeping it on the same screen."""
    popup.adjustSize()
    origin = anchor.mapToGlobal(QPoint(0, 0))
    screen = anchor.screen().availableGeometry()
    x = origin.x() if align_left else origin.x() + anchor.width() - popup.width()
    x = min(x, screen.right() - popup.width() + 1)
    y = origin.y() + anchor.height() + 4
    if y + popup.height() > screen.bottom() + 1:
        y = origin.y() - popup.height() - 4
    popup.move(max(screen.left(), x), max(screen.top(), y))
    popup.show()


class ThemedComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Use the view's stylesheet for both the popup text and selection background.
        self.setItemDelegate(QStyledItemDelegate(self))


class Tasks(QObject):
    completed = Signal(object, object, object)

    def __init__(self, parent, limits):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.configure(limits)
        # A visible photo must not wait behind the thumbnail and library queues.
        self.photos = ThreadPoolExecutor(max_workers=3, thread_name_prefix="photo")
        self.closed = False
        self.completed.connect(self._deliver, Qt.QueuedConnection)

    def configure(self, limits):
        self.limits = limits
        if getattr(self, "thumbnail_workers", None) != limits.thumbnails:
            previous = getattr(self, "thumbnails", None)
            self.thumbnail_workers = limits.thumbnails
            self.thumbnails = ThreadPoolExecutor(max_workers=limits.thumbnails, thread_name_prefix="thumb")
            if previous:
                # Queued thumbnail callbacks still own entries in ImageList.pending.
                previous.shutdown(wait=False)

    def run(self, work, done, failed=None, *, executor=None):
        if self.closed:
            return
        future = (executor or self.pool).submit(work)
        future.add_done_callback(partial(self._finish, done, failed))
        return future

    def _finish(self, done, failed, future):
        if not self.closed and not future.cancelled():
            self.completed.emit(done, failed, future)

    def _deliver(self, done, failed, future):
        if self.closed:
            return
        error = future.exception()
        if error:
            if failed:
                failed(error)
            else:
                QMessageBox.warning(self.parent(), t("common.error"), str(error))
        else:
            done(future.result())

    def stop(self):
        self.closed = True
        self.thumbnails.shutdown(wait=False, cancel_futures=True)
        self.photos.shutdown(wait=False, cancel_futures=True)
        self.pool.shutdown(wait=False, cancel_futures=True)


def label(text="", **properties):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    for key, value in properties.items():
        widget.setProperty(key, value)
    return widget


def button(text, callback, primary=False):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.setProperty("primary", primary)
    widget.clicked.connect(lambda checked=False: callback())
    return widget


def open_manual(page="", fragment=""):
    language = "" if get_language() == "ja" else "en/"
    url = QUrl(f"https://takayundev.github.io/Crustel/{language}" + (f"{page}/" if page else ""))
    if fragment:
        url.setFragment(fragment)
    if not QDesktopServices.openUrl(url):
        QMessageBox.information(None, t("menu.manual"), url.toString())


class HelpPopup(QFrame):
    def dismiss(self):
        self.hide()
        self.parentWidget().window().activateWindow()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)


class ManualButton(QPushButton):
    topics = {
        "viewer": ("viewer.title", "help.viewer", "viewer"),
        "analysis": ("classifier.title", "help.analysis", "analysis"),
        "similar": ("picker.title", "help.similar", "similar"),
        "faces": ("faces.tab", "help.faces", "faces"),
        "review": ("faces.review", "faces.review_hint", "faces"),
        "tags": ("viewer.tag_search", "viewer.tag_and", "search"),
    }

    def __init__(self, topic, parent=None):
        super().__init__("?", parent)
        self.topic = topic
        self.setObjectName("helpIcon")
        self.setAutoDefault(False)
        self.setFixedSize(24, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.popup = HelpPopup(self, Qt.Popup)
        self.popup.setFrameShape(QFrame.StyledPanel)
        self.popup.setFixedWidth(350)
        layout = QVBoxLayout(self.popup)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(12)
        self.heading = label()
        self.heading.setStyleSheet("font-weight: bold; font-size: 15px")
        close = button("×", self.popup.dismiss)
        close.setFixedSize(26, 26)
        close.setStyleSheet("padding: 0")
        self.close_button = close
        layout.addWidget(row(self.heading, None, close))
        self.body = label()
        self.body.setWordWrap(True)
        layout.addWidget(self.body)
        self.link = button("", self.open_details)
        layout.addWidget(self.link)
        self.clicked.connect(self.show_help)
        self.refresh_language()

    def refresh_language(self):
        title, description, _ = self.topics[self.topic]
        self.heading.setText(t(title))
        self.setToolTip(f"{t('menu.help')} · {t(title)}  (F1)")
        self.setAccessibleName(self.toolTip())
        self.close_button.setToolTip(t("tutorial.close"))
        self.link.setText(t("menu.manual") + "  ↗")
        text = t(description)
        if self.topic == "review":
            text += (f"\n\n←  {t('faces.different')}     ↓  {t('faces.hold')}     →  {t('faces.merge')}"
                     f"\nCtrl+Z   {t('faces.review_undo')}\n{t('faces.review_open')}")
        self.body.setText(text)

    def show_help(self):
        self.refresh_language()
        show_popup(self.popup, self)
        self.close_button.setFocus()

    def open_details(self):
        self.popup.hide()
        sections = {"tags": ("タグを組み合わせる", "combine-tags"),
                    "review": ("連続仕分け", "review-faces-in-sequence")}
        section = sections.get(self.topic, ("", ""))[0 if get_language() == "ja" else 1]
        open_manual(self.topics[self.topic][2], section)


class ThumbnailZoom(QWidget):
    def __init__(self, grid):
        super().__init__()
        self.less = button("−", lambda: grid.zoom_by(-1))
        self.more = button("+", lambda: grid.zoom_by(1))
        self.percent = label("100%", muted=True)
        self.percent.setStyleSheet("font-size: 11px;")
        self.percent.setAlignment(Qt.AlignCenter)
        self.percent.ensurePolished()
        self.percent.setFixedWidth(self.percent.fontMetrics().horizontalAdvance("888%") + 2)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        for control in (self.less, self.percent, self.more):
            layout.addWidget(control)
        for btn in (self.less, self.more):
            btn.setFixedSize(22, 22)
            btn.setStyleSheet("padding: 0; border-radius: 4px;")
            btn.setFocusPolicy(Qt.TabFocus)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        grid.zoomChanged.connect(self.show_zoom)
        grid.apply_zoom()

    def show_zoom(self, percent, can_shrink, can_grow):
        self.percent.setText(f"{percent}%")
        self.less.setEnabled(can_shrink)
        self.more.setEnabled(can_grow)

    def refresh_language(self):
        for btn, key in ((self.less, "common.zoom_out"), (self.more, "common.zoom_in")):
            btn.setToolTip(t(key))
            btn.setAccessibleName(t(key))


class AnalysisLog(QPlainTextEdit):
    """Keep stage changes and errors, replacing only consecutive progress lines."""
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(1200)
        self.setMaximumHeight(104)
        self.setMinimumHeight(55)
        self.hide()
        self.stage = None
        self.toggle = LogButton(compact=True)
        self.toggle.toggled.connect(self.setVisible)

    def add_to(self, layout):
        layout.addWidget(self.toggle)
        layout.addWidget(self)

    def appendPlainText(self, text, stage=None):
        text = text.strip()
        if not text:
            return
        if stage is None:
            text = re.sub(r"\[[=>. -]+\]\s*(?=\d+(?:\.\d+)?%)", "", text)
            match = re.match(r"^(.*?)\s*\d+(?:\.\d+)?%\s*(?:\||\([\d,]+/)", text)
            if match:
                stage = match[1]
                text = re.sub(r"%\s*\|[^|]*\|", "%  ", text, count=1)
        scroll = self.verticalScrollBar()
        position = scroll.value()
        follow = position == scroll.maximum()
        line = f"{datetime.now():%H:%M:%S}   {text}"
        if stage is not None and self.stage == stage and not self.document().isEmpty():
            cursor = QTextCursor(self.document().lastBlock())
            cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            cursor.insertText(line)
        else:
            super().appendPlainText(line)
        self.stage = stage
        scroll.setValue(scroll.maximum() if follow else position)


class LogButton(QPushButton):
    def __init__(self, *, compact=False):
        super().__init__()
        self.compact = compact
        self.setAutoDefault(False)
        self.setCheckable(True)
        if compact:
            self.setObjectName("logDisclosure")
            self.setCursor(Qt.PointingHandCursor)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            self.setObjectName("logButton")
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.setIconSize(QSize(12, 12))
            self.setIcon(self.style().standardIcon(QStyle.SP_FileDialogDetailedView))
        self.toggled.connect(self.refresh_language)
        self.refresh_language()

    def refresh_language(self):
        key = "tutorial.analysis.hide_log" if self.isChecked() else "tutorial.analysis.show_log"
        if self.compact:
            arrow = "▼" if self.isChecked() else "▶"
            self.setText(f"{arrow} {t('common.log')}")
        else:
            self.setText(t(key))
        self.setToolTip(t(key))
        self.setAccessibleName(t(key))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.compact:
            with QPainter(self) as painter:
                active = self.underMouse() or self.hasFocus() or self.isChecked()
                color = self.palette().link().color() if active else self.palette().buttonText().color()
                color.setAlpha(155 if active else 75)
                painter.setPen(color)
                gap = self.fontMetrics().horizontalAdvance(self.text()) + 24
                length = (self.width() - gap) // 2
                y = self.height() // 2
                if length > 0:
                    painter.drawLine(0, y, length - 1, y)
                    painter.drawLine(self.width() - length, y, self.width() - 1, y)


def stop_button(callback):
    widget = button("", callback)
    widget.setObjectName("stopButton")
    widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return widget


def row(*items):
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            stretch = item.sizePolicy().horizontalPolicy() == QSizePolicy.Ignored
            layout.addWidget(item, int(stretch))
    return container


def invoke(parent, callback):
    try:
        callback()
    except Exception as exc:
        QMessageBox.warning(parent, t("common.error"), str(exc))


def open_default(path):
    if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.absolute()))):
        raise OSError(t("viewer.open_failed", path=path))


def image_menu(parent, position, path: Path, similar, extra=(), *, trash=None,
               open_viewer=None, file_action=None, face_actions=()):
    menu = popup_menu(parent, QMenu(parent))
    for title, callback in face_actions:
        menu.addAction(title, callback)
    if face_actions:
        menu.addSeparator()
    menu.addAction(t("viewer.copy_image"), lambda: parent.tasks.run(
        partial(decode, path), QGuiApplication.clipboard().setImage))
    menu.addAction(t("viewer.ctx_find_similar"), lambda: similar(path))
    opening = submenu(menu, t("common.open"))
    if open_viewer:
        opening.addAction(t("picker.open_in_viewer"), open_viewer)
    opening.addAction(t("viewer.open_default"), lambda: invoke(parent, partial(open_default, path)))
    for title, callback in image_actions.menu_items(path):
        opening.addAction(title, lambda checked=False, fn=callback: invoke(parent, fn))
    if extra:
        related = submenu(menu, t("viewer.related"))
        for title, callback in extra:
            related.addAction(title, callback)
    if file_action:
        menu.addAction(*file_action)
    if trash is not None:
        menu.addSeparator()
        menu.addAction(t("viewer.trash") + "\tDel", lambda: trash(path, parent))
    menu.exec(position)
    menu.deleteLater()
