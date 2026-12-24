# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared UI helpers and a GUI-thread dispatcher for background work."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Signal, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QMessageBox, QSizePolicy,
                               QWidget, QMenu, QStyle, QComboBox, QStyledItemDelegate)
import image_actions
from crustel.core.i18n_manager import t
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


class ThemedComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Use the view's stylesheet for both the popup text and selection background.
        self.setItemDelegate(QStyledItemDelegate(self))


class Tasks(QObject):
    completed = Signal(object, object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.closed = False
        self.completed.connect(self._deliver, Qt.QueuedConnection)

    def run(self, work, done, failed=None):
        if self.closed:
            return
        future = self.pool.submit(work)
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
               open_viewer=None, file_action=None):
    menu = QMenu(parent)
    menu.addAction(t("viewer.copy_image"), lambda: parent.tasks.run(
        partial(decode, path), QGuiApplication.clipboard().setImage))
    menu.addAction(t("viewer.ctx_find_similar"), lambda: similar(path))
    opening = menu.addMenu(t("common.open"))
    if open_viewer:
        opening.addAction(t("picker.open_in_viewer"), open_viewer)
    opening.addAction(t("viewer.open_default"), lambda: invoke(parent, partial(open_default, path)))
    for title, callback in image_actions.menu_items(path):
        opening.addAction(title, lambda checked=False, fn=callback: invoke(parent, fn))
    if extra:
        related = menu.addMenu(t("viewer.related"))
        for title, callback in extra:
            related.addAction(title, callback)
    if file_action:
        menu.addAction(*file_action)
    if trash is not None:
        menu.addSeparator()
        menu.addAction(t("viewer.trash") + "\tDel", lambda: trash(path, parent))
    menu.exec(position)
    menu.deleteLater()
