# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Qt controls for classification and similarity worker processes."""
from datetime import datetime
from collections import Counter
from dataclasses import dataclass
from functools import partial
from html import escape
from pathlib import Path
import shutil
from threading import Event
from time import monotonic
from math import ceil
import zipfile

import numpy as np
from PySide6.QtCore import QEvent, QPersistentModelIndex, QItemSelectionModel, QPoint, QSize, QSignalBlocker, QSortFilterProxyModel, QStringListModel, QTimer, QVariantAnimation, Signal, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QDialog, QListWidgetItem, QSlider, QFileDialog, QGroupBox, QListWidget, QStyledItemDelegate, QFrame,
    QLineEdit, QListView, QMessageBox, QProgressBar, QSizePolicy,
    QPushButton, QSpinBox, QSplitter, QTreeWidget, QTreeWidgetItem, QHeaderView, QStackedWidget, QVBoxLayout, QWidget,
)

from crustel.ui.popup_menu import popup_menu
from crustel.core.app_logic import (
    SimilaritySession, estimate_progress_from_line, remaining_seconds_from_line,
    run_classify_process, run_face_groups, run_similar_search_process,
)
from crustel.analysis import category_names, face_groups
from crustel.analysis.face_query import name_key
from crustel.core.i18n_manager import get_language, t
from crustel.core import category_views
from crustel.core.config_manager import TRANSLATION_MODELS
from crustel.core.live_tags import LiveTags, READY
from crustel.ui.face_covers import representative
from crustel.ui.image_grid import FaceStrip, ImageGrid, Photo, decode
from crustel.collection.discoveries import combo, save_pair
from crustel.ui.theme_manager import apply_window_corners, windows_caption_colors
from crustel.ui.similarity_cards import MODES, MatchDelegate, Search, candidate_count, filter_results, preview_image, score
from crustel.ui.face_pages import FacePage, face_workspace
from crustel.ui.qt_support import AnalysisLog, IconButton, ManualButton, show_popup, ThemedComboBox, ThumbnailZoom, YesNoDialog, button, image_menu, label, row, stop_button


def load_categories(db):
    labels = {}
    grouped = {}
    locations = {}
    if db.exists():
        with db.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if not {"files", "top_labels", "sub_labels"}.issubset(data.files):
                return grouped, locations
            for name, top, sub in zip(data["files"].tolist(), data["top_labels"].tolist(),
                                      data["sub_labels"].tolist(), strict=True):
                path = Path(name)
                if not path.is_file():
                    continue
                if (top,) not in labels:
                    labels[top,] = category_views.StandardCategory(top)
                if (top, sub) not in labels:
                    labels[top, sub] = category_views.StandardCategory(sub, (top,))
                top, sub = labels[top,], labels[top, sub]
                album = grouped.setdefault(top, {}).setdefault(sub, [])
                locations[path] = (top, sub, len(album))
                album.append(path)
    return grouped, locations


class WindowButton(QPushButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("windowButton")
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            pane = self.parentWidget()
            color = pane.caption_fg if pane.isWindow() else self.palette().link().color()
            painter.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(13, 7, 6, 7)
            painter.drawLine(6, 7, 6, 20)
            painter.drawLine(6, 20, 19, 20)
            painter.drawLine(19, 20, 19, 13)
            painter.drawLine(12, 14, 20, 6)
            if self.parentWidget().isWindow():
                painter.drawLine(12, 14, 12, 9)
                painter.drawLine(12, 14, 17, 14)
            else:
                painter.drawLine(20, 6, 15, 6)
                painter.drawLine(20, 6, 20, 11)


CAPTION_HEIGHT = 34


class CaptionButton(QPushButton):
    def __init__(self, parent, action, callback):
        super().__init__(parent)
        self.action = action
        self.setObjectName("captionClose" if action == "close" else "captionButton")
        self.setFixedSize(46, CAPTION_HEIGHT - 1)
        self.setCursor(Qt.ArrowCursor)
        self.clicked.connect(callback)
        self.hide()

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.translate(self.width() // 2, self.height() // 2)
            closing = self.action == "close" and (self.underMouse() or self.isDown())
            painter.setPen(QColor("white") if closing else self.parentWidget().caption_fg)
            if self.action == "minimize":
                painter.drawLine(-5, 0, 5, 0)
            elif self.action == "close":
                painter.setRenderHint(QPainter.Antialiasing)
                painter.drawLine(-5, -5, 5, 5)
                painter.drawLine(-5, 5, 5, -5)
            elif self.parentWidget().isMaximized():
                painter.drawRect(-5, -3, 8, 8)
                painter.drawPolyline([QPoint(-3, -3), QPoint(-3, -5), QPoint(5, -5),
                                      QPoint(5, 3), QPoint(3, 3)])
            else:
                painter.drawRect(-5, -5, 10, 10)


class TaskProgressBar(QProgressBar):
    """Show ongoing activity independently of progress reported by the worker."""

    def __init__(self):
        super().__init__()
        self.setTextVisible(False)
        self.setFixedHeight(5)
        self.sweep = QVariantAnimation(self)
        self.sweep.setStartValue(0.0)
        self.sweep.setEndValue(1.0)
        self.sweep.setDuration(1600)
        self.sweep.setLoopCount(-1)
        self.sweep.valueChanged.connect(lambda _: self.update())

    def set_running(self, running):
        if running:
            self.sweep.start()
        else:
            self.sweep.stop()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.sweep.state() == QVariantAnimation.State.Stopped:
            return
        width = self.width() * 0.35
        x = (self.width() + width) * self.sweep.currentValue() - width
        glow = QLinearGradient(x, 0, x + width, 0)
        color = self.palette().highlight().color()
        color.setAlpha(0)
        glow.setColorAt(0, color)
        glow.setColorAt(1, color)
        color.setAlpha(160)
        glow.setColorAt(0.3, color)
        glow.setColorAt(0.7, color)
        glow.setColorAt(0.5, QColor(255, 255, 255, 190))
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawRoundedRect(self.rect(), 2.5, 2.5)


class WorkerPane(QGroupBox):
    toggle_window = Signal()
    line = Signal(str, int)
    remaining_changed = Signal(str)
    state_changed = Signal()

    def __init__(self, tasks, *, icon_controls=False):
        super().__init__()
        self.tasks = tasks
        self.result_key = None
        self.layout_box = QVBoxLayout(self)
        self.docked_margins = self.layout_box.contentsMargins()
        self.native_corners = False
        self.caption_bg, self.caption_fg = QColor(), QColor()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.refresh_caption)
        self.help_shortcut = QShortcut(QKeySequence("F1"), self)
        self.help_shortcut.setEnabled(False)
        self.help_shortcut.activated.connect(self.show_help)
        self.window_btn = WindowButton(self)
        self.window_btn.clicked.connect(self.toggle_window.emit)
        self.setMouseTracking(True)
        self.min_btn = CaptionButton(self, "minimize", self.showMinimized)
        self.max_btn = CaptionButton(self, "maximize", self.toggle_maximized)
        self.close_btn = CaptionButton(self, "close", self.close)
        self.run_btn = IconButton("search", self.start) if icon_controls else button("", self.start)
        self.run_btn.setProperty("primary", True)
        self.cancel_event = Event()
        self.stop_btn = stop_button(self.cancel)
        self.state_changed.connect(self.refresh_stop)
        self.log = AnalysisLog()
        self.status = label(muted=True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.log_btn = self.log.toggle
        self.progress = TaskProgressBar()
        self.remaining = label(muted=True)
        self.remaining.hide()
        self.eta_deadline = 0
        self.eta_timer = QTimer(self)
        self.eta_timer.setInterval(1000)
        self.eta_timer.timeout.connect(self.refresh_remaining)
        self.line.connect(self.on_line, Qt.QueuedConnection)

    def showEvent(self, event):
        super().showEvent(event)
        self.native_corners = self.isWindow() and apply_window_corners(self)

    def refresh_caption(self, scheme=None):
        if self.isWindow():
            if scheme is None:
                scheme = QGuiApplication.styleHints().colorScheme()
            self.caption_bg, self.caption_fg = windows_caption_colors(
                scheme == Qt.ColorScheme.Dark, self.isActiveWindow())
            self.update(0, 0, self.width(), CAPTION_HEIGHT)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isWindow():
            return
        with QPainter(self) as painter:
            palette = self.palette()
            painter.fillRect(0, 0, self.width(), CAPTION_HEIGHT, self.caption_bg)
            painter.setPen(palette.link().color() if self.isActiveWindow() else palette.mid().color())
            if self.native_corners and not self.isMaximized():
                painter.setRenderHint(QPainter.Antialiasing)
                painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)
                painter.setRenderHint(QPainter.Antialiasing, False)
            else:
                painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
            painter.setPen(palette.mid().color())
            painter.drawLine(1, CAPTION_HEIGHT, self.width() - 2, CAPTION_HEIGHT)
            self.windowIcon().paint(painter, 10, 9, 16, 16)
            painter.setPen(self.caption_fg)
            font = self.font()
            font.setBold(False)
            painter.setFont(font)
            width = max(0, self.manual.x() - 40)
            title = painter.fontMetrics().elidedText(self.windowTitle(), Qt.ElideRight, width)
            painter.drawText(34, 0, width, CAPTION_HEIGHT, Qt.AlignLeft | Qt.AlignVCenter, title)

    def toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            self.refresh_caption()
        if event.type() == QEvent.WindowStateChange:
            self.update_window_button()

    def resize_edges(self, pos):
        edges = Qt.Edge(0)
        if self.isWindow() and not self.isMaximized():
            if pos.x() < 5:
                edges |= Qt.LeftEdge
            elif pos.x() >= self.width() - 5:
                edges |= Qt.RightEdge
            if pos.y() < 5:
                edges |= Qt.TopEdge
            elif pos.y() >= self.height() - 5:
                edges |= Qt.BottomEdge
        return edges

    def mouseMoveEvent(self, event):
        edges = self.resize_edges(event.position().toPoint())
        if edges in (Qt.LeftEdge, Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif edges in (Qt.TopEdge, Qt.BottomEdge):
            self.setCursor(Qt.SizeVerCursor)
        elif edges:
            diagonal = edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge)
            self.setCursor(Qt.SizeFDiagCursor if diagonal else Qt.SizeBDiagCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if self.isWindow() and event.button() == Qt.LeftButton:
            edges = self.resize_edges(event.position().toPoint())
            if edges:
                self.windowHandle().startSystemResize(edges)
                return
            if event.position().toPoint().y() < CAPTION_HEIGHT:
                self.windowHandle().startSystemMove()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.isWindow() and event.button() == Qt.LeftButton and event.position().toPoint().y() < CAPTION_HEIGHT:
            self.toggle_maximized()
            return
        super().mouseDoubleClickEvent(event)

    def show_help(self):
        self.manual.show_help()

    def update_window_button(self):
        self.help_shortcut.setEnabled(self.isWindow())
        self.refresh_caption()
        self.unsetCursor()
        margins = self.docked_margins
        self.layout_box.setContentsMargins(margins.left(), margins.top() + (9 if self.isWindow() else 0),
                                           margins.right(), margins.bottom())
        self.max_btn.update()
        self.update()
        for control, key in ((self.min_btn, "common.minimize"),
                             (self.max_btn, "common.restore" if self.isMaximized() else "common.maximize"),
                             (self.close_btn, "tutorial.close")):
            control.setVisible(self.isWindow())
            control.setToolTip(t(key))
            control.setAccessibleName(t(key))
        self.setWindowTitle(f"{self.title()} — Crustel")
        action = t("common.dock" if self.isWindow() else "common.detach")
        self.window_btn.setObjectName("captionButton" if self.isWindow() else "windowButton")
        self.window_btn.style().unpolish(self.window_btn)
        self.window_btn.style().polish(self.window_btn)
        self.window_btn.setToolTip(action)
        self.window_btn.setAccessibleName(action)
        self.window_btn.update()
        self.position_window_button()

    def position_window_button(self):
        right = self.width() - 10
        if self.isWindow():
            right = self.width() - 1
            for control in (self.close_btn, self.max_btn, self.min_btn):
                right -= control.width()
                control.move(right, 1)
            right -= 6
        self.window_btn.move(right - self.window_btn.width(), 5)
        if hasattr(self, "manual"):
            self.manual.move(self.window_btn.x() - self.manual.width() - 6, 6)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.position_window_button()

    def closeEvent(self, event):
        if self.isWindow():
            event.ignore()
            self.toggle_window.emit()
        else:
            super().closeEvent(event)

    def refresh_stop(self):
        stopping = self.cancel_event.is_set()
        if stopping or self.run_btn.isEnabled():
            self.eta_deadline = 0
        self.refresh_remaining()
        self.stop_btn.setVisible(not self.run_btn.isEnabled())
        self.stop_btn.setEnabled(not stopping)
        self.stop_btn.setText(t("classifier.stopping") if stopping else "■  " + t("classifier.stop"))

    def cancel(self):
        if not self.run_btn.isEnabled() and not self.cancel_event.is_set():
            self.cancel_event.set()
            self.state_changed.emit()

    def add_progress(self, *actions):
        self.layout_box.addWidget(self.progress)
        self.layout_box.addWidget(row(self.status, self.remaining, *actions))
        self.log.add_to(self.layout_box)

    def refresh_remaining(self):
        seconds = ceil(self.eta_deadline - monotonic())
        text = ""
        if seconds > 0:
            hours, rest = divmod(seconds, 3600)
            minutes, seconds = divmod(rest, 60)
            prefix = f"{hours}:" if hours else ""
            text = f"{t('worker.remaining')} {prefix}{minutes:02d}:{seconds:02d}"
            if not self.eta_timer.isActive():
                self.eta_timer.start()
        else:
            self.eta_timer.stop()
        if text != self.remaining.text():
            self.remaining.setText(text)
            self.remaining.setVisible(bool(text))
            self.remaining_changed.emit(text)

    def on_line(self, text, step):
        self.log.appendPlainText(text)
        if not self.run_btn.isEnabled() and not self.cancel_event.is_set():
            seconds = remaining_seconds_from_line(text)
            if seconds is not None:
                self.eta_deadline = monotonic() + seconds
                self.refresh_remaining()
        self.status.setText(text)
        self.status.setToolTip(text)
        self.progress.setValue(int(estimate_progress_from_line(text, step, self.progress.value())))

    def run(self, work, done, message, *, continuing=False):
        self.result_key = None
        self.run_btn.setEnabled(False)
        if not continuing:
            self.log.clear()
        else:
            self.log.appendPlainText(message)
            self.eta_deadline = 0
        self.progress.setValue(0)
        self.progress.set_running(True)
        self.status.setText(message)
        self.state_changed.emit()

        def finish(result):
            self.run_btn.setEnabled(True)
            self.progress.set_running(False)
            self.progress.setValue(100)
            done(result)
            self.state_changed.emit()

        self.tasks.run(work, finish, self.failed)

    def failed(self, error):
        self.result_key = "common.error"
        self.progress.set_running(False)
        self.run_btn.setEnabled(True)
        self.progress.setValue(0)
        self.status.setText(t("common.error"))
        self.log.appendPlainText(str(error))
        self.log_btn.setChecked(True)
        self.log.show()
        self.state_changed.emit()


class MergeCandidateItem(QTreeWidgetItem):
    def __init__(self, pane, candidate):
        c = self.candidate = candidate
        kind = t("faces.suggest_auto" if c.automatic else "faces.suggest_review")
        super().__init__([kind, pane.avatar_title(c.source), pane.avatar_title(c.target), f"{c.similarity:.1%}"])
        self.setCheckState(0, Qt.Checked if c.automatic else Qt.Unchecked)
        self.sort_keys = (not c.automatic, c.source, self.text(2).casefold(), c.similarity)

    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        return self.sort_keys[column] < other.sort_keys[column]


class MergeCandidateList(QTreeWidget):
    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and not event.modifiers():
            item = self.currentItem()
            if item is not None and not event.isAutoRepeat():
                item.setCheckState(0, Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked)
            event.accept()
            return
        super().keyPressEvent(event)


class SuggestedMergesDialog(FacePage):
    def __init__(self, pane, candidates):
        super().__init__(pane)
        self.pane = pane
        self.setWindowTitle(t("faces.suggest"))
        self.resize(570, 600)
        layout = QVBoxLayout(self)
        auto = sum(c.automatic for c in candidates)
        unnamed = sum(not name.strip() for name, _ in pane.face_groups.values())
        summary = label(t("faces.suggest_summary", auto=auto, review=len(candidates)-auto,
                          skipped=unnamed-len(candidates)))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        hint = label(t("faces.suggest_hint"), muted=True)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.select_all = button(t("faces.select_all"), lambda: self.set_checks("all"))
        self.clear_all = button(t("faces.clear_all"), lambda: self.set_checks("none"))
        self.select_auto = button(t("faces.select_auto"), lambda: self.set_checks("auto"))
        self.selection_count = label()
        layout.addWidget(row(self.select_all, self.clear_all, self.select_auto, None, self.selection_count))
        self.kind_filter = ThemedComboBox()
        self.kind_filter.addItems([t("common.all"), t("faces.suggest_auto"), t("faces.suggest_review")])
        self.source_filter, self.target_filter = QLineEdit(), QLineEdit()
        for field, key in ((self.source_filter, "source"), (self.target_filter, "target")):
            field.setClearButtonEnabled(True)
            field.setPlaceholderText(t("faces.suggest_" + key))
            field.setAccessibleName(field.placeholderText())
            field.setMinimumWidth(66)
        self.score_filter = QSpinBox()
        self.score_filter.setRange(0, 100)
        self.score_filter.setPrefix("≥ ")
        self.score_filter.setSuffix(" %")
        self.score_filter.setAccessibleName(t("faces.suggest_score"))
        self.kind_filter.setAccessibleName(t("faces.suggest_kind"))
        self.reset_filters = button(t("analysis.clear"), self.clear_filters)
        filters = row(self.kind_filter, self.source_filter, self.target_filter, self.score_filter, self.reset_filters)
        layout.addWidget(filters)
        self.listing = MergeCandidateList()
        self.listing.setObjectName("mergeCandidates")
        self.listing.setMinimumHeight(148)
        self.listing.setAlternatingRowColors(True)
        self.listing.setRootIsDecorated(False)
        self.listing.setUniformRowHeights(True)
        self.listing.setHeaderLabels([t("faces.suggest_" + key) for key in ("kind", "source", "target", "score")])
        header = self.listing.header()
        header.setStretchLastSection(False)
        for column in (0, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        for column in (1, 2):
            header.setSectionResizeMode(column, QHeaderView.Stretch)
        layout.addWidget(self.listing)
        self.rows = [MergeCandidateItem(pane, c) for c in candidates]
        self.listing.addTopLevelItems(self.rows)
        header.setSectionsClickable(True)
        header.setSortIndicator(3, Qt.DescendingOrder)
        header.setSortIndicatorShown(True)
        self.listing.setSortingEnabled(True)
        self.kind_filter.currentIndexChanged.connect(self.filter_rows)
        self.source_filter.textChanged.connect(self.filter_rows)
        self.target_filter.textChanged.connect(self.filter_rows)
        self.score_filter.valueChanged.connect(self.filter_rows)
        self.pair = ImageGrid(pane.tasks, size=112)
        self.pair.set_thumbnail_layout(QSize(190, 166), fit_width=False)
        self.pair.setFixedSize(398, 174)
        source, target = label(t("faces.suggest_source")), label(t("faces.suggest_target"))
        for heading in (source, target):
            heading.setFixedWidth(170)
            heading.setAlignment(Qt.AlignCenter)
        layout.addWidget(row(source, label("→"), target), 0, Qt.AlignHCenter)
        layout.addWidget(self.pair, 0, Qt.AlignHCenter)
        self.confirm = button("", self.accept, True)
        layout.addWidget(row(None, button(t("common.cancel"), self.reject), self.confirm))
        self.listing.currentItemChanged.connect(self.show_pair)
        self.listing.itemChanged.connect(self.update_count)
        if self.rows:
            self.listing.setCurrentItem(self.listing.topLevelItem(0))
        self.update_count()

    def clear_filters(self):
        for widget in (self.kind_filter, self.source_filter, self.target_filter, self.score_filter):
            with QSignalBlocker(widget):
                if widget is self.kind_filter:
                    widget.setCurrentIndex(0)
                elif widget is self.score_filter:
                    widget.setValue(0)
                else:
                    widget.clear()
        self.filter_rows()

    def filter_rows(self):
        kind = self.kind_filter.currentIndex()
        source, target = name_key(self.source_filter.text()), name_key(self.target_filter.text())
        minimum = self.score_filter.value() / 100
        current = self.listing.currentItem()
        with QSignalBlocker(self.listing):
            for item in self.rows:
                c = item.candidate
                match = (not kind or c.automatic == (kind == 1)) and (not minimum or c.similarity >= minimum)
                match = match and (not source or source in name_key(item.text(1)) or source == str(c.source))
                match = match and (not target or target in name_key(item.text(2)) or target == str(c.target))
                item.setHidden(not match)
        if current is None or current.isHidden():
            ordered = (self.listing.topLevelItem(i) for i in range(len(self.rows)))
            self.listing.setCurrentItem(next((item for item in ordered if not item.isHidden()), None))
            if self.listing.currentItem() is None:
                self.pair.images.replace([])
        elif current is not self.listing.currentItem():
            self.show_pair(self.listing.currentItem())
        self.update_count()

    def show_pair(self, item):
        if item is None or item.isHidden():
            self.pair.images.replace([])
            return
        c = item.candidate
        self.pair.images.replace([
            (self.pane.avatar_title(g), representative(self.pane.settings, self.pane.face_groups, g))
            for g in (c.source, c.target)])

    def selected(self):
        return [item.candidate for item in self.rows if not item.isHidden() and item.checkState(0) == Qt.Checked]

    def set_checks(self, mode):
        with QSignalBlocker(self.listing):
            for item in self.rows:
                if item.isHidden():
                    continue
                checked = mode == "all" or (mode == "auto" and item.candidate.automatic)
                item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        self.update_count()
        self.listing.setFocus()

    def update_count(self):
        selected = self.selected()
        count = len(selected)
        review = sum(not c.automatic for c in selected)
        text = t("faces.selected_count", count=count)
        visible = sum(not item.isHidden() for item in self.rows)
        if visible < len(self.rows):
            text = f"{visible:,} / {len(self.rows):,}   ·   {text}"
        if review:
            text += "  (" + t("faces.review_count", count=review) + ")"
        self.selection_count.setText(text)
        self.selection_count.setStyleSheet("color: #b45309; background: #fff1d6; padding: 3px;"
                                          if review else "")
        self.confirm.setEnabled(bool(count))
        self.confirm.setText(f"{t('faces.merge')} ({count})")

    def accept(self):
        selected = self.selected()
        if not selected:
            return
        review = sum(not c.automatic for c in selected)
        if review:
            prompt = t("faces.confirm_review", count=len(selected), review=review)
            if YesNoDialog.ask(self, self.windowTitle(), prompt) != QMessageBox.Yes:
                return
        super().accept()


class ReviewGrid(ImageGrid):
    def zoom_limits(self):
        return 0, 0


class ReviewComparison(QWidget):
    """Keep both 2x2 grids aligned, including the preloaded next candidate."""

    def __init__(self, stack, grids):
        super().__init__()
        self.stack, self.grids = stack, grids
        stack.setParent(self)
        grids[2].setParent(self)
        self.setMinimumSize(300, 186)
        self.setMaximumHeight(378)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        side = min(144, (self.width() - 12) // 4 - 23, (self.height() - 10) // 2 - 40)
        side = max(48, side)
        cell = QSize(side + 18, side + 40)
        width, height = 2 * cell.width() + 10, 2 * cell.height() + 10
        for grid in self.grids:
            grid.thumbnail_size = QSize(side, side)
            grid.set_thumbnail_layout(cell, fit_width=False)
            grid.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        center = self.width() // 2
        self.stack.setGeometry(center - width - 6, 0, width, height)
        self.grids[2].setGeometry(center + 6, 0, width, height)


class FaceReviewDialog(FacePage):
    """Keep a fixed queue while committing each explicit choice independently."""

    def __init__(self, pane, candidates, current):
        super().__init__(pane)
        self.pane = pane
        self.albums = pane.face_groups
        self.settings = pane.settings
        self.current = current
        self.setWindowTitle(t("faces.review"))
        held = {pair: i for i, pair in enumerate(self.albums.decisions)}
        # Keep each destination contiguous, starting with the selected person.
        groups = {}
        for c in sorted(candidates, key=lambda c: held.get((c.source, c.target), -1)):
            groups.setdefault(c.target, []).append(c)
        selected = pane.chosen_faces()
        self.queue = []
        self.starts = {}
        self.totals = {}
        for target in sorted(groups, key=lambda g: g not in selected):
            self.starts[target] = len(self.queue)
            self.totals[target] = len(groups[target])
            self.queue.extend(groups[target])
        self.reference = None
        self.position = 0
        self.undo_stack = []
        self.merged = 0
        self.setMaximumSize(710, 630)
        outer = QVBoxLayout(self)
        self.review_page = QWidget()
        outer.addWidget(self.review_page, 1)
        layout = QVBoxLayout(self.review_page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.progress = label()
        self.progress.setWordWrap(True)
        self.manual = ManualButton("review")
        layout.addWidget(row(self.progress, self.manual))
        hint = label(t("faces.review_hint"), muted=True)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.reference_title = label()
        self.reference_title.setWordWrap(True)
        self.reference_title.setAlignment(Qt.AlignCenter)
        self.reference_title.setStyleSheet("font-weight: bold; font-size: 16px")
        layout.addWidget(self.reference_title)
        self.wide = QCheckBox(t("faces.review_wide"))
        self.wide.setChecked(True)
        self.wide.toggled.connect(self.refresh_crops)
        instructions = label(t("faces.review_open"), muted=True)
        instructions.setWordWrap(True)
        layout.addWidget(row(self.wide, None, instructions))
        self.stack = QStackedWidget()
        self.grids = []
        for _ in range(3):
            grid = ReviewGrid(pane.tasks, size=144)
            grid.setMinimumWidth(144)
            grid.setMaximumWidth(334)
            grid.setSelectionMode(QListView.NoSelection)
            grid.setFocusPolicy(Qt.NoFocus)
            grid.clicked.connect(partial(self.open_photo, grid))
            self.grids.append(grid)
        for grid in self.grids[:2]:
            self.stack.addWidget(grid)
        for number in range(1, 9):
            shortcut = QShortcut(QKeySequence(str(number)), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(partial(self.open_numbered_photo, number))
        self.comparison = ReviewComparison(self.stack, self.grids)
        layout.addWidget(self.comparison, 1)
        self.next_person = button(t("tutorial.next") + "  (Enter)", self.show_current, True)
        self.bind("Return", self.next_person)
        layout.addWidget(self.next_person)
        self.actions = []
        for key, action, caption in (("Left", "different", "←  " + t("faces.different")),
                                     ("Down", "hold", "↓  " + t("faces.hold")),
                                     ("Right", "merge", "→  " + t("faces.merge"))):
            control = button(caption, partial(self.decide, action), action == "merge")
            self.bind(key, control)
            self.actions.append(control)
        layout.addWidget(row(*self.actions))
        self.summary = QWidget()
        summary = QVBoxLayout(self.summary)
        summary.setContentsMargins(20, 16, 20, 16)
        summary.setSpacing(16)
        title = label(t("faces.review_done" if self.queue else "faces.review_empty"))
        title.setStyleSheet("font-size: 18px; font-weight: bold")
        summary.addWidget(title, 0, Qt.AlignCenter)
        self.totals_labels = {}
        if self.queue:
            for action, key in (("merge", "review_merged"), ("different", "different"), ("hold", "hold")):
                count = label()
                count.setStyleSheet("font-weight: bold")
                self.totals_labels[action] = count
                summary.addWidget(row(label(t("faces." + key)), None, count))
        outer.addWidget(self.summary)
        self.undo = button("", self.revert)
        self.bind("Ctrl+Z", self.undo)
        outer.addWidget(row(self.undo, None, button(t("tutorial.close"), self.accept, True)))
        self.show_current()

    def bind(self, key, control):
        shortcut = QShortcut(QKeySequence(key), self)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(control.click)

    def refresh_crops(self):
        if self.position >= len(self.queue):
            return
        c = self.queue[self.position]
        self.prepare(self.grids[2], c.target)
        for i in range(self.position, min(len(self.queue), self.position + 2)):
            self.prepare(self.grids[i % 2], self.queue[i].source)

    def open_numbered_photo(self, number):
        if self.position >= len(self.queue):
            return
        grid = self.stack.currentWidget() if number <= 4 else self.grids[2]
        index = grid.images.index((number - 1) % 4)
        if index.isValid():
            self.open_photo(grid, index)

    def open_photo(self, grid, index):
        group, originals = grid.review_source
        source = originals[index.row()]
        title = self.pane.avatar_title(group)
        path, faces = (source[0], [(source[1], title, group)]) if isinstance(source, tuple) else (source, ())
        from crustel.ui.avatar_editor import preview_photo
        preview_photo(self, self.pane.tasks, title, path, faces)

    def prepare(self, grid, group):
        covers = self.albums.covers.get(group, ())
        cover = representative(self.settings, self.albums, group)
        if getattr(cover, "candidates", ()):
            photo, face, _ = cover.candidates[0]
            cover = (photo, face.box)
        items = [(self.pane.avatar_title(group), cover)]
        others = [crop for crop in covers if crop != cover]
        if others:
            items.extend(("", others[i]) for i in np.linspace(0, len(others)-1, min(3, len(others)), dtype=int))
        grid.review_source = group, [source for _, source in items]
        start = 5 if grid is self.grids[2] else 1
        items = [(f"[{i}] {title}".rstrip(), source) for i, (title, source) in enumerate(items, start)]
        if self.wide.isChecked():
            items = [(title, (*source, True) if isinstance(source, tuple) else source) for title, source in items]
        if grid.images.items != items:
            grid.images.replace(items)
            for i in range(len(items)):
                grid.images.request(grid.images.index(i))

    def show_current(self, *, pause=False):
        active = self.position < len(self.queue)
        changing = active and pause and self.queue[self.position].target != self.reference
        self.next_person.setVisible(changing)
        self.next_person.setEnabled(changing)
        switch = self.review_page.isHidden() == active
        self.review_page.setVisible(active)
        self.summary.setVisible(not active)
        self.undo.setVisible(bool(self.queue))
        self.undo.setEnabled(bool(self.undo_stack))
        self.undo.setText(f"Ctrl+Z  {t('faces.review_undo')} ({len(self.undo_stack)})")
        for control in self.actions:
            control.setEnabled(active and not changing)
        if not active:
            counts = Counter(entry[0] for entry in self.undo_stack)
            for action, value in self.totals_labels.items():
                value.setText(str(counts[action]))
            self.fit_page()
            return
        c = self.queue[self.position]
        number = self.position - self.starts[c.target] + 1
        self.reference_title.setText(f"{t('faces.reference')}  {self.pane.avatar_title(c.target)}"
                                     f"     {number} / {self.totals[c.target]}")
        if self.reference != c.target:
            self.prepare(self.grids[2], c.target)
            self.reference = c.target
        kind = t("faces.suggest_auto" if c.automatic else "faces.suggest_review")
        if self.albums.decisions.get((c.source, c.target)) == "hold":
            kind = t("faces.hold")
        count = len(self.albums[c.source][1])
        self.progress.setText(f"{self.position+1} / {len(self.queue)}    {kind}  {c.similarity:.0%}    "
                              f"{self.pane.avatar_title(c.source)} ({count})  →  {self.pane.avatar_title(c.target)}")
        if switch:
            self.fit_page()
        self.prepare(self.grids[self.position % 2], c.source)
        self.stack.setCurrentIndex(self.position % 2)
        if self.position + 1 < len(self.queue):
            self.prepare(self.grids[(self.position + 1) % 2], self.queue[self.position + 1].source)

    def fit_page(self):
        if not self.isWindow():
            self.updateGeometry()
            return
        center = self.geometry().center()
        self.layout().activate()
        self.adjustSize()
        if self.isVisible():
            self.move(self.pos() + center - self.geometry().center())

    def decide(self, action):
        if not self.current():
            self.reject()
            return
        c = self.queue[self.position]
        pair = (c.source, c.target)
        old = self.albums.decisions.get(pair)
        prior_merge = self.pane.last_merge
        try:
            if action == "merge":
                self.pane.last_merge = face_groups.merge_suggestions(
                    self.settings, self.albums, [c], include_review=True)
                self.merged += 1
            else:
                face_groups.set_decision(self.settings, self.albums, pair, action)
        except Exception as error:
            QMessageBox.warning(self, t("common.error"), str(error))
            return
        self.undo_stack.append((action, pair, old, prior_merge))
        self.position += 1
        self.show_current(pause=True)

    def revert(self):
        if not self.undo_stack:
            return
        if not self.current():
            self.reject()
            return
        action, pair, old, prior_merge = self.undo_stack[-1]
        try:
            if action == "merge":
                face_groups.undo_merge(self.settings, self.pane.last_merge)
                self.pane.last_merge = prior_merge
                self.merged -= 1
            else:
                face_groups.set_decision(self.settings, self.albums, pair, old)
        except Exception as error:
            QMessageBox.warning(self, t("common.error"), str(error))
            return
        self.undo_stack.pop()
        self.position -= 1
        self.show_current()


class MergeFacesDialog(FacePage):
    def __init__(self, pane, groups):
        super().__init__(pane)
        self.setWindowTitle(t("faces.merge"))
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        count = len({path for group in groups for path in pane.face_groups[group][1]})
        prompt = label(t("faces.merge_prompt", groups=len(groups), photos=count))
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        self.targets = QListWidget()
        self.targets.setIconSize(QSize(44, 44))
        self.targets.setAccessibleName(prompt.text())
        layout.addWidget(self.targets)
        threshold = pane.face_minimum.value()
        sparse = [g for g in groups if len(pane.face_groups[g][1]) < threshold]
        if sparse:
            self.caution = label(t("faces.sparse_warning", threshold=threshold, count=len(sparse)))
            self.caution.setWordWrap(True)
            self.caution.setStyleSheet("background: #fff1c2; color: #633900; padding: 8px; border-radius: 5px;")
            layout.addWidget(self.caution)
        rows = {group: i for i, group in enumerate(pane.face_keys)}
        for group in groups:
            name, paths = pane.face_groups[group]
            title = f"{pane.avatar_title(group)}  #{group}" if name else pane.avatar_title(group)
            index = pane.face_strip.images.index(rows[group])
            mark = "⚠ " if group in sparse else ""
            item = QListWidgetItem(index.data(Qt.DecorationRole), f"{mark}{title}  ({len(paths):,})")
            item.setData(Qt.UserRole, group)
            self.targets.addItem(item)
        self.targets.setCurrentRow(next((i for i, g in enumerate(groups) if pane.face_groups[g][0]), 0))
        warning = label(t("faces.merge_warning"), muted=True)
        warning.setWordWrap(True)
        layout.addWidget(warning)
        layout.addWidget(row(None, button(t("common.cancel"), self.reject),
                             button(t("faces.merge"), self.accept, True)))


class FaceTargetDialog(FacePage):
    def __init__(self, pane, source, single):
        super().__init__(pane)
        self.setWindowTitle(t("faces.add"))
        self.resize(410, 420)
        layout = QVBoxLayout(self)
        title = pane.avatar_title(source)
        scope = t("faces.single") if single else t("viewer.count_suffix", count=len(pane.face_groups[source][1]))
        layout.addWidget(label(f"{title}  ·  {scope}"))
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("faces.search"))
        self.query.setClearButtonEnabled(True)
        self.query.installEventFilter(self)
        layout.addWidget(self.query)
        albums = pane.face_groups
        self.groups = sorted((g for g in albums if g != source),
                             key=lambda g: (not albums[g][0], albums[g][0].casefold(), g))
        self.proxy = QSortFilterProxyModel(self)
        names = [f"{pane.avatar_title(g)}   #{g}" for g in self.groups]
        self.proxy.setSourceModel(QStringListModel(names, self))
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.targets = QListView()
        self.targets.setEditTriggers(QListView.NoEditTriggers)
        self.targets.setModel(self.proxy)
        self.targets.doubleClicked.connect(self.accept)
        layout.addWidget(self.targets)
        self.empty = label(t("common.no_result"), muted=True)
        layout.addWidget(self.empty)
        self.avatar_only = False
        self.confirm = button(t("faces.add") if single else t("faces.merge"), self.accept, True)
        if not single:
            self.avatar_btn = button(t("faces.link_avatar"), self.link_avatar)
            hint = label(t("faces.avatar_hint"), muted=True)
            hint.setWordWrap(True)
            layout.addWidget(self.avatar_btn)
            layout.addWidget(hint)
            threshold = pane.face_minimum.value()
            caution = label()
            caution.setWordWrap(True)
            layout.addWidget(caution)
            def warn():
                group = self.target()
                self.avatar_btn.setEnabled(group is not None and bool(albums[group][0].strip()))
                sparse = sum(len(albums[g][1]) < threshold for g in (source, group) if g is not None)
                caution.setText(t("faces.sparse_warning", threshold=threshold, count=sparse))
                caution.setVisible(bool(group and sparse))
            self.targets.selectionModel().currentChanged.connect(warn)
            warn()
            warning = label(t("faces.merge_warning"), muted=True)
            warning.setWordWrap(True)
            layout.addWidget(warning)
        layout.addWidget(row(None, button(t("common.cancel"), self.reject), self.confirm))
        self.query.textChanged.connect(self.filter_targets)
        self.query.returnPressed.connect(self.accept)
        self.filter_targets("")
        self.query.setFocus()

    def link_avatar(self):
        self.avatar_only = True
        self.accept()

    def filter_targets(self, text):
        text = text.strip()
        self.proxy.setFilterFixedString(text)
        index = self.proxy.index(0, 0)
        if text.startswith("#"):
            for row_number in range(self.proxy.rowCount()):
                candidate = self.proxy.index(row_number, 0)
                if candidate.data().endswith(" " + text):
                    index = candidate
                    break
        self.targets.setCurrentIndex(index)
        self.empty.setVisible(not self.proxy.rowCount())
        self.confirm.setEnabled(bool(self.proxy.rowCount()))

    def eventFilter(self, watched, event):
        if watched is self.query and event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Up, Qt.Key_Down):
            step = 1 if event.key() == Qt.Key_Down else -1
            row_number = self.targets.currentIndex().row() + step
            if 0 <= row_number < self.proxy.rowCount():
                self.targets.setCurrentIndex(self.proxy.index(row_number, 0))
            return True
        return super().eventFilter(watched, event)

    def target(self):
        index = self.proxy.mapToSource(self.targets.currentIndex())
        return self.groups[index.row()] if index.isValid() else None

    def accept(self):
        if self.target() is not None:
            super().accept()


@dataclass
class FaceLocation:
    parent: int | None
    groups: tuple
    choices: dict
    count: int
    query: str
    search_open: bool
    filter_index: int
    similar: bool
    anchor: int | None
    offset: int


class ClassifierPane(WorkerPane):
    classified = Signal()
    tags_ready = Signal(object, object)
    tags_updated = Signal(object)
    preview_discarded = Signal()
    titles_ready = Signal(int, object)
    translated_tags = Signal(int, object)
    categories_changed = Signal()
    faces_changed = Signal()
    edit_avatar = Signal(int)
    avatar_selected = Signal(int)
    face_load_failed = Signal()
    selected = Signal(object, object, int)

    def __init__(self, tasks):
        super().__init__(tasks)
        self.live = None
        self.tags_ready.connect(self.merge_batch)
        self.state_changed.connect(self.finish_preview)
        self.rebuild_btn = button("", self.rebuild_from_menu)
        self.categories = ImageGrid(tasks, size=256)
        self.categories.use_preview_list()
        self.categories.setMinimumHeight(64)
        self.categories.clicked.connect(self.choose)
        self.categories.activated.connect(self.choose)
        self.categories.setContextMenuPolicy(Qt.NoContextMenu)
        self.up = button("↑", self.go_up)
        self.categories.backRequested.connect(self.up.click)
        self.location = button("", self.update_location)
        self.location.setCheckable(True)
        self.location.setChecked(True)
        self.category_mode = ThemedComboBox()
        for mode in category_views.MODES:
            self.category_mode.addItem("", mode)
        self.category_mode.currentIndexChanged.connect(self.switch_categories)
        self.generated_titles = {}
        self.translation_tags = ()
        self.naming_version = 0
        self.naming_jobs = set()
        self.deferred_downloads = set()
        self.active_downloads = set()
        self.download_translation = button("", self.retry_translation)
        self.download_translation.hide()
        self.titles_ready.connect(self.update_titles)
        self.naming_timer = QTimer(self)
        self.naming_timer.setSingleShot(True)
        self.naming_timer.timeout.connect(self.start_naming)
        self.category_search = IconButton("search", self.toggle_category_search)
        self.category_search.setCheckable(True)
        self.category_query = QLineEdit()
        self.category_query.setClearButtonEnabled(True)
        self.category_query.textChanged.connect(lambda: self.show_level(self.level))
        self.category_tags = {}
        self.saved_categories = ({}, {})
        self.view_generation = 0
        self.category_language = get_language()
        self.groups = {}
        self.locations = {}
        self.level = ()
        self.keys = []
        self.albums = []
        self.layout_box.setSpacing(3)
        self.layout_box.setContentsMargins(5, 4, 5, 4)
        self.docked_margins = self.layout_box.contentsMargins()
        self.category_check = QCheckBox()
        self.category_check.setChecked(True)
        self.face_check = QCheckBox()
        self.category_check.toggled.connect(lambda on: self.ensure_choice(on, self.face_check))
        self.face_check.toggled.connect(lambda on: self.ensure_choice(on, self.category_check))
        self.faces = button("", self.toggle_faces)
        self.faces.setCheckable(True)
        self.faces.setChecked(True)
        self.face_strip = FaceStrip(tasks)
        self.face_strip.selectionModel().selectionChanged.connect(self.filter_faces)
        self.face_options = QFrame(self, Qt.Popup)
        self.face_options.setFrameShape(QFrame.StyledPanel)
        options = QVBoxLayout(self.face_options)
        self.avatar_parent = None
        self.avatar_choices = {}
        self.people = {}
        self.person_for = {}
        self.person_paths = {}
        self.avatar_back = button("", self.leave_avatars)
        self.avatar_back.hide()
        self.face_history = []
        self.face_future = []
        self.face_location = None
        self.face_strip.historyRequested.connect(self.navigate_faces)
        self.face_strip.backRequested.connect(self.leave_avatars)
        self.face_strip.avatarsRequested.connect(self.show_avatars)
        self.face_strip.manageRequested.connect(self.enter_avatars)
        self.face_strip.avatarNameRequested.connect(self.edit_avatar_name)
        self.face_strip.doubleClicked.connect(lambda index: self.enter_avatars(index.row()))
        self.face_strip.clicked.connect(self.reset_avatar_choice)
        self.hide_sparse = QCheckBox()
        self.face_minimum = QSpinBox()
        self.face_minimum.setRange(1, 9999)
        self.face_minimum.setValue(3)
        self.face_minimum.setKeyboardTracking(False)
        self.minimum_label = label()
        options.addWidget(row(self.minimum_label, self.face_minimum))
        options.addWidget(self.hide_sparse)
        self.suggest_btn = button("", self.suggest_merges)
        options.addWidget(self.suggest_btn)
        self.review_btn = button("", partial(self.suggest_merges, review=True))
        self.different_btn = button("", self.manage_different)
        self.hide_different = QCheckBox()
        self.hide_different.toggled.connect(self.refresh_face_visibility)
        options.addWidget(self.review_btn)
        options.addWidget(self.different_btn)
        options.addWidget(self.hide_different)
        self.face_options_btn = IconButton("more", lambda: show_popup(self.face_options, self.face_options_btn))
        self.hide_sparse.toggled.connect(self.refresh_face_visibility)
        self.face_minimum.valueChanged.connect(self.refresh_face_visibility)
        self.face_query = QLineEdit()
        self.face_query.setClearButtonEnabled(True)
        self.face_query.textChanged.connect(self.filter_face_query)
        self.reveal_face = QTimer(self)
        self.reveal_face.setSingleShot(True)
        self.reveal_face.timeout.connect(self.center_selected_face)
        self.face_strip.images.modelAboutToBeReset.connect(self.reveal_face.stop)
        for bar in (self.face_strip.verticalScrollBar(), self.face_strip.horizontalScrollBar()):
            bar.actionTriggered.connect(self.reveal_face.stop)
            bar.sliderPressed.connect(self.reveal_face.stop)
        self.face_filter = ThemedComboBox()
        self.face_order = ThemedComboBox()
        for control, keys in ((self.face_filter, ("all", "named", "unnamed", "sparse")),
                              (self.face_order, ("photos", "name", "taken", "added", "id",
                                                 "fewest", "name_desc", "taken_asc", "added_asc", "id_desc"))):
            for key in keys:
                control.addItem("", key)
            control.currentIndexChanged.connect(self.change_face_view)
        self.face_sort_btn = button("", self.show_face_sort)
        self.face_sort_btn.setCursor(Qt.PointingHandCursor)
        self.face_search = IconButton("search", self.toggle_face_search)
        self.face_search.setCheckable(True)
        self.organize = button("", self.toggle_organize)
        self.organize.setCheckable(True)
        self.reference_icon = label()
        self.reference_icon.setFixedSize(48, 48)
        self.reference_text = label()
        self.reference_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.combine_checked = button("", self.merge_faces)
        self.reference_row = row(self.reference_icon, self.reference_text, self.combine_checked)
        self.face_strip.checksChanged.connect(self.update_reference)
        self.face_strip.images.dataChanged.connect(self.update_reference)
        self.face_strip.images.referenceReady.connect(self.update_reference)
        self.face_strip.coverRequested.connect(self.pick_cover)
        self.face_strip.splitRequested.connect(self.split_avatar)
        self.loading_vectors = False
        self.similar_faces = button("", self.sort_faces)
        self.similar_faces.setCheckable(True)
        self.similar_faces.toggled.connect(self.update_sort_label)
        self.face_anchor = None
        self.face_scores = {}
        self.sort_timer = QTimer(self)
        self.sort_timer.setSingleShot(True)
        self.sort_timer.timeout.connect(self.sort_faces)
        self.face_sort_pending = False
        self.face_strip.selectionFinished.connect(self.finish_face_selection)
        self.expand_faces = QCheckBox()
        self.expand_faces.clicked.connect(lambda: self.toggle_face_grid())
        options.insertWidget(0, self.expand_faces)
        self.empty_faces = label(muted=True)
        self.empty_faces.setWordWrap(True)
        self.category_filter = ()
        self.filters = QListWidget()
        self.filters.setFlow(QListWidget.LeftToRight)
        self.filters.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.filters.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.filters.setFixedHeight(36)
        self.filters.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.filters.clicked.connect(self.remove_filter)
        self.clear_btn = button("", self.clear_filters)
        self.merge_btn = button("", self.merge_faces)
        self.last_merge = None
        self.undo_merge_btn = IconButton("rotate_left", self.undo_merge)
        self.undo_merge_btn.hide()
        self.merge_btn.hide()
        self.face_strip.mergeRequested.connect(self.merge_faces)
        self.face_strip.addRequested.connect(lambda row: self.add_to_group(self.face_keys[row]))
        self.face_strip.deleteGroupRequested.connect(lambda row: self.delete_face(self.face_keys[row]))
        self.filter_row = row(self.filters, self.merge_btn, self.clear_btn)
        self.filter_row.hide()
        self.replacing = False
        self.face_keys = []
        self.face_groups = {}
        self.shared_names = set()
        self.face_generation = 0
        self.face_load_job = None
        self.face_reload_pending = False
        self.face_strip.images.renameRequested.connect(self.rename_face)
        self.face_strip.itemDelegate().closeEditor.connect(self.face_editor_closed)
        self.face_count = QSpinBox()
        self.face_count.setRange(-1, 8)
        self.face_count.setValue(-1)
        self.face_count.valueChanged.connect(self.filter_faces)
        self.run_menu, self.run_more = self.options_popup("down", self.rebuild_btn, align_left=True)
        self.analysis_options, self.analysis_settings = self.options_popup(
            "settings", self.category_check, self.face_check)
        self.category_options, self.category_more = self.options_popup("more", self.category_mode, self.download_translation)
        options.insertWidget(0, self.face_count)
        options.insertWidget(1, self.face_filter)
        self.face_order.setParent(self.face_options)
        self.face_order.hide()
        self.category_mode.activated.connect(self.category_options.hide)
        for header in (self.faces, self.location):
            header.setObjectName("analysisSection")
            header.setFixedHeight(30)
            header.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        run = row(self.run_btn, self.run_more)
        run.layout().setSpacing(2)
        self.manual = ManualButton("analysis", self)
        self.face_help = ManualButton("faces")
        content = face_workspace(self, self.layout_box)
        content.setSpacing(3)
        content.addWidget(row(run, self.status, self.remaining, self.stop_btn, self.analysis_settings))
        content.addWidget(self.progress)
        content.addWidget(self.filter_row)
        header = row(self.faces, self.face_sort_btn, self.similar_faces, self.undo_merge_btn,
                     self.face_search, self.organize, self.face_help, self.face_options_btn)
        header.layout().setSpacing(4)
        header.layout().insertSpacing(3, 8)
        content.addWidget(header)
        content.addWidget(self.avatar_back)
        content.addWidget(self.face_query)
        content.addWidget(self.reference_row)
        content.addWidget(self.empty_faces)
        self.face_splitter = QSplitter(Qt.Vertical)
        self.face_splitter.setObjectName("faceSplitter")
        self.face_splitter.setChildrenCollapsible(False)
        self.face_splitter.setHandleWidth(8)
        self.face_splitter.addWidget(self.face_strip)
        panel = QWidget()
        self.category_layout = QVBoxLayout(panel)
        self.category_layout.setContentsMargins(0, 0, 0, 0)
        self.category_layout.addWidget(row(self.location, self.up, self.category_search, self.category_more))
        self.category_layout.addWidget(self.category_query)
        self.category_layout.addWidget(self.categories, 1)
        self.category_spacer = self.category_layout.count()
        self.category_layout.addStretch(0)
        self.face_splitter.addWidget(panel)
        self.face_splitter.setStretchFactor(1, 1)
        self.face_splitter.splitterMoved.connect(self.remember_face_height)
        content.addWidget(self.face_splitter, 1)
        self.log.add_to(content)
        self.generation = 0
        self.refresh_language()

    def options_popup(self, symbol, *controls, align_left=False):
        panel = QFrame(self, Qt.Popup)
        panel.setFrameShape(QFrame.StyledPanel)
        layout = QVBoxLayout(panel)
        for control in controls:
            layout.addWidget(control)
        trigger = IconButton(symbol, lambda: show_popup(panel, trigger, align_left=align_left))
        return panel, trigger

    def rebuild_from_menu(self):
        self.run_menu.hide()
        self.confirm_rebuild()

    def toggle_face_search(self):
        opened = self.face_search.isChecked()
        self.face_query.setVisible(opened)
        if opened:
            self.face_query.setFocus()
        else:
            self.face_query.clear()

    def refresh_language(self):
        self.analysis_settings.describe("settings.title")
        self.run_more.describe("classifier.rebuild")
        self.download_translation.setText(t("runtime.download") + " · " + t("settings.translation_model"))
        self.category_more.describe("category.mode")
        self.category_search.describe("category.search")
        self.category_query.setPlaceholderText(t("category.search"))
        self.face_search.describe("faces.query")
        self.category_check.setText(t("analysis.categories"))
        self.face_check.setText(t("faces.run"))
        self.empty_faces.setText(t("faces.empty"))
        self.expand_faces.setText(t("faces.grid"))
        self.expand_faces.setAccessibleName(t("faces.grid"))
        self.expand_faces.setToolTip(f"{t('faces.grid')}\n{t('faces.zoom')}")
        self.face_query.setPlaceholderText(t("faces.query"))
        self.organize.setText(t("faces.organize"))
        for control in (self.face_filter, self.face_order):
            for i in range(control.count()):
                key = control.itemData(i)
                text = t("common.all" if key == "all" else "faces." + key)
                if control is self.face_order:
                    text = ("↑ " if key in ("name", "id", "fewest", "taken_asc", "added_asc") else "↓ ") + text
                control.setItemText(i, text)
        self.update_sort_label()
        self.face_help.refresh_language()
        self.face_options_btn.describe("faces.options")
        self.suggest_btn.setText(t("faces.suggest"))
        self.review_btn.setText(t("faces.review"))
        self.different_btn.setText(t("faces.different_list"))
        self.hide_different.setText(t("faces.hide_different"))
        self.minimum_label.setText(t("faces.minimum"))
        self.face_minimum.setAccessibleName(t("faces.minimum"))
        self.hide_sparse.setText(t("faces.hide_sparse"))
        self.similar_faces.setText(t("faces.similar"))
        self.similar_faces.setToolTip(t("faces.similar_hint"))
        self.clear_btn.setText(t("analysis.clear"))
        self.merge_btn.setText(t("faces.merge"))
        self.undo_merge_btn.describe("faces.undo_merge")
        self.face_strip.setToolTip(t("faces.filter"))
        self.toggle_faces()
        self.face_count.setSpecialValueText(t("faces.any"))
        self.face_count.setPrefix(t("faces.tab") + " ")
        self.face_count.setToolTip(t("faces.filter"))
        self.setTitle(t("classifier.title"))
        self.log_btn.refresh_language()
        self.manual.refresh_language()
        self.run_btn.setText("▶  " + t("classifier.run"))
        self.rebuild_btn.setText(t("classifier.rebuild"))
        self.refresh_stop()
        self.up.setToolTip(t("common.back"))
        for i, mode in enumerate(category_views.MODES):
            self.category_mode.setItemText(i, t("category." + mode))
        self.category_mode.setAccessibleName(t("category.mode"))
        self.category_mode.setToolTip(t("category.mode"))
        if self.category_language != get_language():
            self.category_language = get_language()
            if self.category_mode.currentIndex():
                self.switch_categories()
            else:
                self.refresh_titles()
                self.schedule_naming()
        self.update_location()

    def toggle_category_search(self):
        self.category_query.setVisible(self.category_search.isChecked())
        if self.category_search.isChecked():
            self.category_query.setFocus()
        else:
            self.category_query.clear()

    def category_label(self, key):
        if get_language() == "ja" and isinstance(key, category_views.StandardCategory):
            return self.generated_titles.get(key.path, key)
        return key

    def category_path(self, parts):
        return " / ".join(map(self.category_label, parts))

    def naming_busy(self):
        return any(not job.done() for job in self.naming_jobs)

    def translation_key(self):
        return self.settings.cache_path(), self.settings.translation_model

    def retry_translation(self):
        self.category_options.hide()
        self.deferred_downloads.discard(self.translation_key())
        self.schedule_naming()

    def request_translation_download(self, root, model):
        key = root, model
        if key in self.active_downloads or key in self.deferred_downloads:
            return
        self.active_downloads.add(key)
        prompt = t("category.download_prompt", model=TRANSLATION_MODELS[model][1],
                   repo=model, folder=root / "models")
        answer = YesNoDialog.ask(self, t("settings.translation_model"), prompt)

        def finish(error=None, *, declined=False):
            self.active_downloads.discard(key)
            if declined or error is not None:
                self.deferred_downloads.add(key)
            if self.tasks.closed or self.translation_key() != key:
                return
            if declined or error is not None:
                self.download_translation.setVisible(True)
                if error is not None:
                    self.log.appendPlainText(f"{model}: {error}")
                    self.log_btn.setChecked(True)
            else:
                self.schedule_naming()

        if answer != QMessageBox.Yes or self.tasks.closed or self.translation_key() != key:
            finish(declined=True)
            return
        work = partial(category_names.model_folder, root, model, download=True)
        job = self.tasks.run(work, lambda _: finish(), finish)
        if job is not None:
            self.naming_jobs.add(job)

    def schedule_naming(self):
        self.naming_version += 1
        self.naming_timer.stop()
        enabled = get_language() == "ja" and (bool(self.translation_tags) or (not self.category_mode.currentIndex() and bool(self.saved_categories[1])))
        self.download_translation.setVisible(bool(enabled and self.translation_key() in self.deferred_downloads))
        if enabled:
            self.naming_timer.start(350)

    def start_naming(self):
        version = self.naming_version
        root = self.settings.cache_path()
        locations = {} if self.category_mode.currentIndex() else self.saved_categories[1]
        model = self.settings.translation_model
        tags = self.category_tags

        def stopped():
            return self.tasks.closed or version != self.naming_version

        def publish(titles):
            if not stopped():
                self.titles_ready.emit(version, titles)

        def failed(error):
            if stopped():
                return
            if isinstance(error, category_names.DownloadRequired):
                self.request_translation_download(root, model)
            else:
                self.log.appendPlainText(f"{t('settings.translation_model')} · {model}: {error}")
                self.log_btn.setChecked(True)

        self.naming_jobs = {job for job in self.naming_jobs if not job.done()}
        job = self.tasks.run(partial(category_names.generate, root, locations, tags, stopped, publish, model,
                                     tags=self.translation_tags, publish_tags=partial(self.translated_tags.emit, version)),
                             lambda _: None, failed)
        if job is not None:
            self.naming_jobs.add(job)

    def update_titles(self, version, titles):
        if version == self.naming_version:
            counts = Counter((path[:-1], title) for path, title in titles.items())
            self.generated_titles = {}
            numbers = Counter()
            for path, title in sorted(titles.items()):
                group = path[:-1], title
                numbers[group] += 1
                self.generated_titles[path] = title if counts[group] == 1 else f"{title} ({numbers[group]})"
            self.refresh_titles()

    def refresh_titles(self):
        if self.category_query.text().strip():
            self.show_level(self.level)
        else:
            model = self.categories.images
            for i, key in enumerate(self.keys):
                model.items[i] = self.category_item(key, self.albums[i])
            if model.items:
                model.dataChanged.emit(model.index(0), model.index(len(model.items) - 1), [Qt.DisplayRole])
            self.update_location()
        self.update_filters()
        self.categories_changed.emit()

    def update_location(self):
        title = self.category_path(self.level) or t("classifier.categories")
        opened = self.location.isChecked()
        count = len(self.groups.get(self.level[0], {})) if self.level else len(self.groups)
        total = f"{len(self.keys)}/{count}" if len(self.keys) != count else str(count)
        self.location.setText(f"{'▾' if opened else '▸'} {title}  {total}")
        self.location.setToolTip(title)
        self.categories.setVisible(opened)
        self.up.setVisible(opened and bool(self.level))
        self.up.setEnabled(bool(self.level))
        self.category_more.setVisible(opened)
        self.category_search.setVisible(opened)
        self.category_query.setVisible(opened and self.category_search.isChecked())
        self.category_layout.setStretch(self.category_spacer, 0 if opened else 1)

    def ensure_choice(self, checked, other):
        if not checked and not other.isChecked():
            other.setChecked(True)

    def remember_face_height(self, position, index):
        if self.face_strip.isWrapping():
            self.face_strip.grid_height = position

    def toggle_face_grid(self, size=None):
        grid = self.face_strip
        expanded = self.expand_faces.isChecked()
        grid.expand(expanded, size)
        self.face_splitter.handle(1).setEnabled(expanded)
        height = grid.sizeHint().height()
        self.face_splitter.setSizes([height, max(1, self.face_splitter.height() - height)])

    def show_help(self):
        review = self.face_pages.currentWidget().findChild(FaceReviewDialog)
        if review:
            review.manual.show_help()
            return
        focus = QApplication.focusWidget()
        if focus and self.faces.isChecked() and (self.face_strip.isAncestorOf(focus) or focus in (
                self.face_strip, self.face_query, self.faces, self.face_help, self.face_options_btn,
                self.similar_faces, self.face_search, self.face_sort_btn, self.organize, self.expand_faces)):
            self.face_help.show_help()
        else:
            super().show_help()

    def toggle_faces(self):
        opened = self.faces.isChecked()
        count = len(self.face_groups) - sum(len(ids)-1 for ids in self.people.values())
        if self.avatar_parent is not None:
            count = len(self.face_keys)
            self.avatar_back.setText(f"←  {t('faces.tab')}   /   {self.face_title(self.avatar_parent)}   ({count})")
        self.avatar_back.setVisible(opened and self.avatar_parent is not None)
        shown = len(self.face_keys)
        total = str(count) if shown == count else f"{shown}/{count}"
        self.faces.setText(f"{'▾' if opened else '▸'} {t('faces.tab')}  {total}")
        self.face_search.setVisible(opened and bool(count) and self.avatar_parent is None)
        self.face_query.setVisible(opened and bool(count) and self.face_search.isChecked() and self.avatar_parent is None)
        self.organize.setVisible(opened and (shown > 1 or self.organize.isChecked()))
        self.organize.setEnabled(not self.loading_vectors and (shown > 1 or self.organize.isChecked()))
        self.reference_row.setVisible(opened and self.face_strip.organizing)
        self.face_help.setVisible(opened)
        self.face_options_btn.setVisible(opened)
        self.face_sort_btn.setVisible(opened and bool(count))
        self.suggest_btn.setVisible(bool(count))
        self.review_btn.setVisible(bool(count))
        self.different_btn.setVisible(bool(count))
        self.hide_different.setVisible(bool(count))
        self.undo_merge_btn.setVisible(opened and self.last_merge is not None)
        self.face_strip.setVisible(opened and bool(shown))
        self.face_count.setVisible(opened and bool(getattr(self.face_groups, "faces", {})))
        self.expand_faces.setVisible(opened and bool(shown))
        self.similar_faces.setVisible(opened and shown > 1)
        self.empty_faces.setText(t("faces.hidden" if count else "faces.empty"))
        self.empty_faces.setVisible(opened and not shown)
        self.faces_changed.emit()

    def keep_face_scroll(self, refresh):
        grid = self.face_strip
        bar = grid.verticalScrollBar() if grid.isWrapping() else grid.horizontalScrollBar()
        offset = bar.value()
        refresh()
        grid.doItemsLayout()
        bar.setValue(offset)

    def load_faces(self, *, preserve_scroll=False, restored_target=None):
        self.face_generation += 1
        generation = self.face_generation
        if not self.settings.image_roots:
            self.face_load_job = None
            return

        def loaded(groups):
            if generation == self.face_generation:
                self.face_load_job = None
                if self.face_strip.state() == QAbstractItemView.EditingState:
                    # Resetting the model would orphan the name editor and
                    # silently discard the rename being typed. Reload fresh
                    # data once editing ends instead of showing this result,
                    # which may predate the rename.
                    self.face_reload_pending = True
                    return
                self.face_groups = groups
                if restored_target is not None:
                    self.refresh_edited_faces([restored_target])
                    self.apply_filters()
                    card = self.person_for.get(restored_target, restored_target)
                    if card in self.face_keys:
                        self.face_strip.scrollTo(self.face_strip.images.index(self.face_keys.index(card)))
                elif preserve_scroll:
                    self.keep_face_scroll(self.display_faces)
                else:
                    self.display_faces()

        def failed(error):
            if generation == self.face_generation:
                self.face_load_job = None
                self.face_load_failed.emit()
                self.face_error(error)

        self.face_load_job = self.tasks.run(partial(face_groups.albums, self.settings), loaded, failed)

    def face_editor_closed(self, editor, hint):
        if self.face_reload_pending:
            self.face_reload_pending = False
            QTimer.singleShot(0, partial(self.load_faces, preserve_scroll=True))

    def face_error(self, error):
        self.status.setText(t("common.error"))
        self.log.appendPlainText(str(error))
        self.log_btn.setChecked(True)

    def face_title(self, group):
        return self.face_groups[group][0] or f"{t('faces.tab')} {group}"

    def avatar_name(self, group):
        return getattr(self.face_groups, "avatar_names", {}).get(group, "")

    def has_custom_avatar_name(self, group):
        alias = name_key(self.avatar_name(group))
        return bool(alias) and alias != name_key(self.face_groups[group][0])

    def avatar_title(self, group):
        name = self.avatar_name(group)
        title = self.face_title(group)
        return f"{title} / {name}" if name else title

    def edit_avatar_name(self, row):
        albums = self.face_groups
        group = self.face_keys[row]
        if group not in albums or not self.run_btn.isEnabled() or self.face_load_job is not None:
            return
        self.face_strip.itemDelegate().edit_avatar(
            self.face_strip.images.index(row), self.avatar_name(group), partial(self.save_avatar_name, albums, group))

    def save_avatar_name(self, albums, group, name, *, preserve_details=None):
        if (albums is not self.face_groups or group not in albums
                or not self.run_btn.isEnabled() or self.face_load_job is not None or name == self.avatar_name(group)):
            return
        was_custom = self.has_custom_avatar_name(group)
        try:
            face_groups.rename_avatar(self.settings, group, name, preserve_details=preserve_details)
        except Exception as error:
            self.face_error(error)
            return
        if preserve_details is not None:
            albums.avatar_details[group] = dict(preserve_details)
        if name:
            albums.avatar_names[group] = name
        else:
            albums.avatar_names.pop(group, None)
        if group in self.face_keys:
            number = self.face_keys.index(group)
            model = self.face_strip.images
            model.items[number] = self.face_caption(group), model.items[number][1]
            index = model.index(number)
            model.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.ToolTipRole])
        self.faces_changed.emit()
        if self.avatar_parent is not None and was_custom != self.has_custom_avatar_name(group):
            # Let the inline editor close before replacing its model rows.
            self.sort_timer.start(0)
        if self.face_query.text() and self.avatar_parent is None:
            self.refresh_face_visibility()
        elif self.chosen_faces():
            self.apply_filters()

    def face_caption(self, group):
        title = self.face_title(group)
        count = f"{len(self.paths_for_card(group)):,}"
        if group not in self.people and self.face_groups[group][0] and name_key(title) in self.shared_names:
            count += f"  #{group}"
        if group == self.face_anchor:
            count += " · " + t("faces.reference")
        elif group in self.face_scores:
            count += f" · {self.face_scores[group]:.0%}"
        if group not in self.people and self.avatar_name(group):
            title = self.avatar_name(group) if self.avatar_parent is not None else self.avatar_title(group)
        return f"{title}\n{count}"

    def split_avatar(self, number):
        group = self.face_keys[number]
        if not self.run_btn.isEnabled():
            return
        if group in self.people:
            chosen = self.avatar_choices.get(group, ())
            if len(chosen) == 1:
                group = chosen[0]
            self.enter_avatars(number)
        if self.avatar_parent is not None and group in self.face_keys:
            self.select_avatar(group)
        self.edit_avatar.emit(group)

    def select_avatar(self, group):
        index = self.face_strip.images.index(self.face_keys.index(group))
        self.face_strip.selectionModel().setCurrentIndex(index, QItemSelectionModel.ClearAndSelect)
        self.face_strip.scrollTo(index)

    def pick_cover(self, number):
        albums = self.face_groups
        group = self.face_keys[number]
        choices = [(p, f) for p in albums[group][1] for f in getattr(albums, "faces", {}).get(p, ())
                   if f.group == group]
        if not choices or not self.run_btn.isEnabled():
            return
        dialog = FacePage(self)
        dialog.setWindowTitle(t("faces.cover") + " · " + self.avatar_title(group))
        dialog.resize(620, 440)
        layout = QVBoxLayout(dialog)
        grid = ImageGrid(self.tasks, size=112)
        grid.images.replace([(f"#{f.id}", (p, f.box)) for p, f in choices])
        layout.addWidget(grid)
        grid.select(next((i for i, (_, f) in enumerate(choices) if f.id == albums.pins.get(group)), 0))
        grid.doubleClicked.connect(dialog.accept)
        layout.addWidget(row(button(t("faces.auto"), lambda: dialog.done(2)), None,
                             button(t("common.save"), dialog.accept), button(t("common.cancel"), dialog.reject)))

        def save(result):
            index = grid.currentIndex()
            grid.images.replace([])
            if not result or albums is not self.face_groups or not self.run_btn.isEnabled():
                return
            if result == 1 and not index.isValid():
                return
            pin = choices[index.row()][1].id if result == 1 else None
            try:
                face_groups.pin_face(self.settings, group, pin)
            except Exception as error:
                self.face_error(error)
                return
            if pin is None:
                albums.pins.pop(group, None)
            else:
                albums.pins[group] = pin
            albums.representatives.pop(group, None)
            if group in self.face_keys:
                model = self.face_strip.images
                n = self.face_keys.index(group)
                model.items[n] = self.face_caption(group), representative(self.settings, albums, group)
                model.dataChanged.emit(model.index(n), model.index(n), [Qt.DecorationRole])

        dialog.present(save)

    def update_sort_label(self):
        similar = self.similar_faces.isChecked()
        text = t("faces.similar") if similar else self.face_order.currentText()
        self.face_sort_btn.setText((t("faces.sort") if similar else text) + "  ▾")
        self.face_sort_btn.setToolTip(f"{t('faces.sort')} · {text}")
        self.face_sort_btn.setAccessibleName(self.face_sort_btn.toolTip())

    def show_face_sort(self):
        menu = popup_menu(self)
        order = self.face_order
        for key, reverse in (("photos", "fewest"), ("name", "name_desc"), ("taken", "taken_asc"),
                             ("added", "added_asc"), ("id", "id_desc")):
            if menu.actions():
                menu.addSeparator()
            for value in (key, reverse):
                index = order.findData(value)
                action = menu.addAction(order.itemText(index))
                action.setCheckable(True)
                action.setChecked(index == order.currentIndex() and not self.similar_faces.isChecked())
                action.triggered.connect(lambda checked=False, i=index: self.set_face_order(i))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.face_sort_btn.mapToGlobal(self.face_sort_btn.rect().bottomLeft()))

    def set_face_order(self, index):
        if index == self.face_order.currentIndex():
            self.similar_faces.setChecked(False)
            self.refresh_face_visibility()
        else:
            self.face_order.setCurrentIndex(index)

    def change_face_view(self):
        if self.sender() is self.face_order:
            self.similar_faces.setChecked(False)
            self.update_sort_label()
        self.refresh_face_visibility()

    def paths_for_card(self, group):
        return self.person_paths.get(group, self.face_groups[group][1])

    def build_people(self):
        by_name = {}
        for group, (name, _) in self.face_groups.items():
            if name.strip():
                by_name.setdefault(name_key(name), []).append(group)
        self.people = {}
        self.person_for = {}
        self.person_paths = {}
        children = None
        if self.avatar_parent in self.face_groups:
            ids = by_name.get(name_key(self.face_title(self.avatar_parent)), [])
            if ids:
                children = set(ids)
        if not children:
            self.avatar_parent = None
        self.shared_names = {key for key, ids in by_name.items() if len(ids) > 1}
        for ids in by_name.values():
            if len(ids) < 2:
                continue
            ids.sort(key=lambda g: (-len(self.face_groups[g][1]), g))
            if self.avatar_parent is None and not self.organize.isChecked():
                root = ids[0]
                self.people[root] = ids
                self.person_for.update((g, root) for g in ids)
                self.person_paths[root] = list(dict.fromkeys(p for g in ids for p in self.face_groups[g][1]))
        return children

    def enter_avatars(self, number):
        if not 0 <= number < len(self.face_keys):
            return
        root = self.face_keys[number]
        if root not in self.people:
            return
        self.avatar_parent = root
        self.avatar_choices.clear()
        self.similar_faces.setChecked(False)
        self.refresh_edited_faces(self.people[root], navigating=True)
        self.apply_filters()
        self.face_strip.setFocus()
        self.face_strip.scrollToTop()
        self.face_strip.horizontalScrollBar().setValue(0)

    def leave_avatars(self):
        if self.avatar_parent is None:
            return
        root = self.avatar_parent
        self.avatar_parent = None
        self.similar_faces.setChecked(False)
        self.refresh_edited_faces([root], navigating=True)
        self.apply_filters()
        self.face_strip.setFocus()
        root = self.person_for.get(root, root)
        if root in self.face_keys:
            index = self.face_strip.images.index(self.face_keys.index(root))
            self.face_strip.selectionModel().setCurrentIndex(index, QItemSelectionModel.NoUpdate)
            self.face_strip.scrollTo(index)

    def reset_avatar_choice(self, index):
        if index.isValid() and self.avatar_choices.pop(self.face_keys[index.row()], None):
            self.apply_filters()
            if self.similar_faces.isChecked():
                self.sort_timer.start(0)

    def show_avatars(self, number):
        root = self.face_keys[number]
        ids = sorted(self.people[root], key=self.has_custom_avatar_name)
        strip = self.face_strip
        items = strip.images.items
        strip.itemDelegate().dismiss()
        popup = QDialog(strip, Qt.Popup)
        popup.setAttribute(Qt.WA_DeleteOnClose)
        layout = QVBoxLayout(popup)
        grid = ImageGrid(self.tasks, size=96, multiple=True)
        grid.setFixedSize(120 * min(4, len(ids)) + 24, 150 * min(2, (len(ids)+3)//4) + 8)
        grid.images.replace([(f"{self.avatar_name(g)}  #{g}  ({len(self.face_groups[g][1])})".strip(),
                              representative(self.settings, self.face_groups, g)) for g in ids])
        for group in self.avatar_choices.get(root, ()):
            if group in ids:
                grid.selectionModel().select(grid.images.index(ids.index(group)), QItemSelectionModel.Select)

        def choose(groups):
            if strip.images.items is not items:
                popup.close()
                return
            if groups:
                self.avatar_choices[root] = groups
            else:
                self.avatar_choices.pop(root, None)
            with QSignalBlocker(strip.selectionModel()):
                strip.selectionModel().setCurrentIndex(strip.images.index(number), QItemSelectionModel.ClearAndSelect)
            self.apply_filters()

        def clicked(index):
            choose([ids[i.row()] for i in grid.selectedIndexes()])
            if not QApplication.keyboardModifiers() & Qt.ControlModifier:
                popup.close()

        def manage():
            popup.close()
            if strip.images.items is items:
                self.enter_avatars(number)

        grid.clicked.connect(clicked)
        layout.addWidget(row(label(self.face_title(root)), None, button(t("faces.manage_avatars"), manage)))
        layout.addWidget(grid)
        def show_all():
            choose([])
            popup.close()

        layout.addWidget(button(t("common.all"), show_all))
        def finish(_):
            # Invalidate callbacks from thumbnails already decoding when the popup closes.
            grid.images.replace([])
            if self.similar_faces.isChecked() and strip.images.items is items:
                self.sort_timer.start(0)

        popup.finished.connect(finish)
        popup.adjustSize()
        rect = strip.visualRect(strip.images.index(number))
        screen = strip.screen().availableGeometry()
        pos = strip.viewport().mapToGlobal(rect.bottomLeft())
        if pos.y() + popup.height() > screen.bottom():
            pos.setY(strip.viewport().mapToGlobal(rect.topLeft()).y() - popup.height())
        popup.move(max(screen.left(), min(pos.x(), screen.right()-popup.width())), max(screen.top(), pos.y()))
        popup.show()

    def visible_face_keys(self):
        albums = self.face_groups
        mode = self.face_filter.currentData()
        children = self.build_people()
        query = name_key(self.face_query.text())
        minimum = self.face_minimum.value()
        keys = []
        for group, (name, _) in albums.items():
            if children is not None:
                if group in children:
                    keys.append(group)
                continue
            if self.person_for.get(group, group) != group:
                continue
            paths = self.paths_for_card(group)
            if query and query not in name_key(self.face_title(group)) and not any(
                    query in f"#{g}" or query in name_key(self.avatar_name(g))
                    for g in self.people.get(group, (group,))):
                continue
            if (mode == "named" and not name) or (mode == "unnamed" and name):
                continue
            if mode == "sparse":
                if len(paths) >= minimum:
                    continue
            elif self.hide_sparse.isChecked() and len(paths) < minimum:
                continue
            keys.append(group)
        order = self.face_order.currentData()

        def taken(path):
            if path.name.lower().startswith("vrchat_"):
                try:
                    return datetime.strptime(path.name[7:26], "%Y-%m-%d_%H-%M-%S").timestamp()
                except (ValueError, OSError, OverflowError):
                    pass
            return getattr(albums, "stamps", {}).get(path, (0,))[0] / 1e9

        def rank(group):
            name = albums[group][0]
            paths = self.paths_for_card(group)
            if order in ("name", "name_desc"):
                return not name, name.casefold(), group
            if order in ("taken", "taken_asc"):
                latest = max(map(taken, paths))
                return (-latest if order == "taken" else latest), group
            if order in ("added", "added_asc"):
                latest = max(getattr(albums, "added", {}).get(p, 0) for p in paths)
                return (-latest if order == "added" else latest), group
            if order in ("id", "id_desc"):
                return group if order == "id" else -group
            return (-len(paths) if order == "photos" else len(paths)), group

        if order == "name_desc":
            # Keep unnamed groups at the end in both directions.
            named = [g for g in keys if albums[g][0]]
            return sorted(named, key=rank, reverse=True) + sorted(g for g in keys if not albums[g][0])
        return sorted(keys, key=rank)

    def set_organizing(self, active):
        grid = self.face_strip
        self.organize.setChecked(active)
        grid.organizing = active
        grid.checked = {0} if active else set()
        grid.range_base = None
        grid.setSelectionMode(QListView.NoSelection if active else QListView.ExtendedSelection)
        for control in (self.face_order, self.face_filter, self.face_query, self.face_search,
                        self.face_sort_btn, self.face_options_btn):
            control.setEnabled(not active)
        self.similar_faces.setEnabled(not active and not self.loading_vectors)
        self.reference_row.setVisible(active and self.faces.isChecked())
        self.update_reference()
        grid.viewport().update()

    def toggle_organize(self):
        if self.organize.isChecked():
            self.avatar_choices.clear()
            self.similar_faces.setChecked(True)
        else:
            self.set_organizing(False)
        self.sort_faces()

    def update_reference(self, *_):
        grid = self.face_strip
        if not grid.organizing or not self.face_keys:
            return
        index = grid.images.index(0)
        grid.images.request(index)
        self.reference_icon.setPixmap(index.data(Qt.DecorationRole).pixmap(48, 48))
        group = self.face_keys[0]
        caption = f"{t('faces.reference')} · {self.avatar_title(group)} ({len(self.face_groups[group][1])})"
        self.reference_text.setText(caption)
        self.reference_text.setToolTip(caption)
        self.combine_checked.setText(f"{t('faces.merge')} ({len(grid.checked)})")
        self.combine_checked.setEnabled(len(grid.checked) > 1)

    def filter_face_query(self, text):
        self.refresh_face_visibility()
        if not text.strip() and self.face_strip.selectedIndexes():
            # Closing the search field changes the viewport after the model reset.
            self.reveal_face.start(0)

    def center_selected_face(self):
        grid = self.face_strip
        index = grid.currentIndex()
        if not index.isValid() or not grid.selectionModel().isSelected(index):
            return
        grid.doItemsLayout()
        bar = grid.verticalScrollBar() if grid.isWrapping() else grid.horizontalScrollBar()
        rect = grid.visualRect(index)
        if grid.isWrapping():
            offset = rect.top() - (grid.viewport().height() - rect.height()) // 2
        else:
            offset = rect.left() - (grid.viewport().width() - rect.width()) // 2
        bar.setValue(bar.value() + offset)

    def refresh_face_visibility(self):
        if not self.face_groups:
            return
        previous = set(self.chosen_faces())
        self.sort_faces()
        if set(self.chosen_faces()) != previous:
            self.apply_filters()

    def finish_face_selection(self):
        if self.face_sort_pending:
            self.face_sort_pending = False
            self.sort_timer.start(0)

    def sort_faces(self, *, restore=None):
        self.sort_timer.stop()
        # Reordering between press and release changes the row under the mouse.
        if self.face_strip.selecting_with_mouse:
            self.face_sort_pending = True
            return
        self.face_sort_pending = False
        albums = self.face_groups
        if not albums:
            return
        keys = self.visible_face_keys()
        visible = set(keys)
        requested = self.chosen_faces() if restore is None else restore
        selected = list(dict.fromkeys(self.person_for.get(g, g) for g in requested
                                      if self.person_for.get(g, g) in visible))
        if len(keys) < 2:
            self.similar_faces.setChecked(False)
        anchor = None
        scores = {}
        if self.similar_faces.isChecked() and self.loading_vectors:
            return
        if self.similar_faces.isChecked():
            if getattr(albums, "vectors", None) is None:
                generation = self.face_generation
                self.loading_vectors = True
                self.organize.setEnabled(False)
                self.similar_faces.setEnabled(False)
                self.similar_faces.setText("…")

                def ready(vectors):
                    if generation != self.face_generation or albums is not self.face_groups:
                        return
                    self.loading_vectors = False
                    self.similar_faces.setEnabled(True)
                    self.similar_faces.setText(t("faces.similar"))
                    if vectors:
                        albums.vectors = vectors
                        if hasattr(albums, "representatives"):
                            albums.representatives.clear()
                        self.sort_faces()
                    else:
                        self.similar_faces.setChecked(False)
                        self.set_organizing(False)
                        self.sort_faces()
                        self.status.setText(t("faces.no_vectors"))

                def failed(error):
                    if generation == self.face_generation and albums is self.face_groups:
                        ready({})
                        self.face_error(error)

                self.tasks.run(partial(face_groups.group_vectors, self.settings, albums), ready, failed)
                return
            if not selected:
                anchor = next((g for g in keys if g in albums.vectors), None)
            else:
                anchor = self.face_anchor if self.face_anchor in selected else selected[0]
            scores = {}
            for ref in self.avatar_choices.get(anchor) or self.people.get(anchor, [anchor]):
                for g, score in face_groups.similarity_scores(albums.vectors, ref).items():
                    person = self.person_for.get(g, g)
                    scores[person] = max(scores.get(person, -2), score)
            if len(visible.intersection(scores)) < 2:
                self.similar_faces.setChecked(False)
                self.status.setText(t("faces.no_vectors"))
                anchor, scores = None, {}
            else:
                if self.hide_different.isChecked():
                    decisions = getattr(albums, "decisions", {})
                    keys = [g for g in keys if g in selected or
                            decisions.get((g, anchor)) != "different" and decisions.get((anchor, g)) != "different"]
                keys.sort(key=lambda g: (g != anchor, -scores.get(g, -2)))
        self.face_anchor, self.face_scores = anchor, scores
        organizing = self.organize.isChecked() and anchor is not None
        self.replacing = True
        self.populate_strip(keys)
        grid = self.face_strip
        for group in selected:
            index = grid.images.index(self.face_keys.index(group))
            grid.selectionModel().select(index, QItemSelectionModel.Select)
        if selected:
            index = grid.images.index(self.face_keys.index(selected[0]))
            grid.selectionModel().setCurrentIndex(index, QItemSelectionModel.NoUpdate)
            grid.scrollTo(index)
        else:
            grid.scrollToTop()
            grid.horizontalScrollBar().setValue(0)
        self.set_organizing(organizing)
        if organizing:
            grid.scrollTo(grid.images.index(0))
        self.replacing = False
        self.toggle_faces()
        self.update_filters()
        if self.face_location and self.face_location.groups == tuple(self.chosen_faces()) and restore is None:
            self.face_location = self.face_snapshot()

    def shared_avatar_names(self):
        counts = Counter(name_key(name) for name, _ in self.face_groups.values() if name)
        return {name for name, count in counts.items() if count > 1}

    def populate_strip(self, keys):
        if self.avatar_parent is not None:
            keys = sorted(keys, key=self.has_custom_avatar_name)
        self.face_keys = keys
        covers = getattr(self.face_groups, "covers", {})
        previews = [covers.get(g, self.face_groups[g][1]) if g not in self.people else
                    [crop for child in self.people[g] for crop in covers.get(child, self.face_groups[child][1])]
                    for g in self.face_keys]
        self.face_strip.reference = keys.index(self.face_anchor) if self.face_anchor in keys else -1
        self.face_strip.avatar_management = self.avatar_parent is not None
        self.face_strip.avatar_counts = {i: len(self.people[g]) for i, g in enumerate(keys) if g in self.people}
        self.face_strip.images.names = [self.face_groups[g][0] for g in self.face_keys]
        self.face_strip.sparse = {i for i, g in enumerate(keys) if len(self.paths_for_card(g)) < self.face_minimum.value()}
        self.face_strip.images.replace([(self.face_caption(g), representative(self.settings, self.face_groups, g))
                                        for g in keys])
        self.face_strip.itemDelegate().albums = previews

    def display_faces(self, *, avatar_parent=None):
        self.reset_face_history()
        self.avatar_parent = avatar_parent
        self.avatar_choices.clear()
        self.face_sort_pending = False
        self.loading_vectors = False
        self.set_organizing(False)
        self.sort_timer.stop()
        self.similar_faces.setEnabled(True)
        self.similar_faces.setChecked(False)
        self.similar_faces.setText(t("faces.similar"))
        self.face_anchor = None
        self.face_scores = {}
        self.replacing = True
        self.populate_strip(self.visible_face_keys())
        self.face_count.setValue(-1)
        self.replacing = False
        self.face_location = self.face_snapshot()
        self.toggle_faces()
        self.update_filters()

    def face_labels(self, path):
        rows = getattr(self.face_groups, "faces", {}).get(path, ())
        return [(f.box, f"{self.avatar_title(f.group)}  #{f.id}", f.group) for f in rows]

    def open_face(self, group):
        if group not in self.face_groups:
            return
        if self.avatar_parent is not None and group not in self.face_keys:
            self.leave_avatars()
        self.reset_filters()
        self.show_level(())
        group = self.person_for.get(group, group)
        if group in self.face_keys:
            self.face_strip.select(self.face_keys.index(group))
        else:
            # Hiding small groups affects the strip only, not photo navigation.
            self.selected.emit((self.face_title(group),), self.paths_for_card(group), -1)

    def chosen_faces(self):
        return [self.face_keys[i.row()] for i in self.face_strip.selectedIndexes()]

    def face_bar(self):
        grid = self.face_strip
        return grid.verticalScrollBar() if grid.isWrapping() else grid.horizontalScrollBar()

    def face_snapshot(self):
        return FaceLocation(self.avatar_parent, tuple(self.chosen_faces()), self.avatar_choices.copy(),
                            self.face_count.value(), self.face_query.text(), self.face_search.isChecked(),
                            self.face_filter.currentIndex(), self.similar_faces.isChecked(),
                            self.face_anchor, self.face_bar().value())

    def reset_face_history(self):
        self.face_location = None
        self.face_history.clear()
        self.face_future.clear()

    def remember_faces(self):
        current = self.face_snapshot()
        previous = self.face_location
        if previous and (previous.parent, previous.groups, previous.choices, previous.count) != (
                current.parent, current.groups, current.choices, current.count):
            self.face_history.append(previous)
            del self.face_history[:-40]
            self.face_future.clear()
        self.face_location = current

    def navigate_faces(self, step):
        grid = self.face_strip
        if (self.loading_vectors or grid.organizing or grid.selecting_with_mouse
                or grid.state() == QAbstractItemView.EditingState):
            return
        source, destination = ((self.face_history, self.face_future) if step < 0
                               else (self.face_future, self.face_history))
        if not source:
            return
        state = source.pop()
        current = self.face_snapshot()
        destination.append(current)
        self.sort_timer.stop()
        self.reveal_face.stop()
        self.avatar_parent = state.parent
        self.avatar_choices = state.choices.copy()
        self.face_anchor = state.anchor
        with QSignalBlocker(self.face_query), QSignalBlocker(self.face_filter), QSignalBlocker(self.face_count):
            self.face_search.setChecked(state.search_open)
            self.face_query.setText(state.query)
            self.face_filter.setCurrentIndex(state.filter_index)
            self.face_count.setValue(state.count)
        self.similar_faces.setChecked(state.similar)
        if (not current.similar and not state.similar and current.parent == state.parent
                and current.query == state.query and current.filter_index == state.filter_index):
            # A history step within the same list should not discard thumbnail jobs.
            selection = grid.selectionModel()
            with QSignalBlocker(selection):
                selection.clear()
                wanted = set(state.groups)
                for row_number, group in enumerate(self.face_keys):
                    if group in wanted:
                        index = grid.images.index(row_number)
                        selection.select(index, QItemSelectionModel.Select)
                        selection.setCurrentIndex(index, QItemSelectionModel.NoUpdate)
                        wanted.remove(group)
                        if not wanted:
                            break
            grid.viewport().update()
            self.toggle_faces()
        else:
            self.sort_faces(restore=state.groups)
            grid.doItemsLayout()
        self.face_bar().setValue(state.offset)
        index = grid.currentIndex()
        grid.range_anchor = QPersistentModelIndex(index)
        if index.isValid() and not grid.viewport().rect().intersects(grid.visualRect(index)):
            grid.scrollTo(index)
        self.face_location = self.face_snapshot()
        self.apply_filters()
        grid.setFocus()

    def filter_faces(self, *_):
        if self.replacing:
            return
        selected = self.chosen_faces()
        self.avatar_choices = {g: ids for g, ids in self.avatar_choices.items() if g in selected}
        self.apply_filters()
        if (self.similar_faces.isChecked() and self.similar_faces.isEnabled()
                and len(selected) == 1 and selected[0] != self.face_anchor):
            # Do not reset the model from inside Qt's selectionChanged handler.
            self.sort_timer.start(0)

    def update_filters(self):
        self.filters.clear()
        self.conditions = []
        selected = self.chosen_faces()
        self.merge_btn.setVisible(len(selected) > 1 and not self.face_strip.organizing
                                  and not any(g in self.people for g in selected))
        for group in selected:
            self.conditions.append(("face", group))
            choice = self.avatar_choices.get(group, ())
            ids = choice or ([group] if self.avatar_parent is not None else [])
            suffix = "".join(f"  {self.avatar_name(g)} #{g}" if self.avatar_name(g) else f"  #{g}" for g in ids)
            self.filters.addItem(self.face_title(group) + suffix + "  ×")
        if self.face_count.value() >= 0:
            self.conditions.append(("count", None))
            self.filters.addItem(self.face_count.text() + "  ×")
        for depth, title in enumerate(self.category_filter):
            self.conditions.append(("category", depth))
            self.filters.addItem(self.category_label(title) + "  ×")
        self.filter_row.setVisible(bool(self.conditions))

    def remove_filter(self, index):
        kind, value = self.conditions[index.row()]
        if kind == "face":
            selection = self.face_strip.selectionModel()
            selection.select(self.face_strip.images.index(self.face_keys.index(value)), QItemSelectionModel.Deselect)
        elif kind == "count":
            self.face_count.setValue(-1)
        else:
            self.category_filter = self.category_filter[:value]
            self.show_level(self.category_filter[:1])
            self.apply_filters()

    def clear_filters(self):
        self.reset_filters()
        self.show_level(())
        self.apply_filters()

    def reset_filters(self):
        self.replacing = True
        self.category_filter = ()
        self.avatar_choices.clear()
        self.face_strip.clearSelection()
        self.face_count.setValue(-1)
        self.replacing = False
        self.update_filters()

    def apply_filters(self):
        self.remember_faces()
        self.update_filters()
        groups = self.chosen_faces()
        count = self.face_count.value()
        photos = getattr(self.face_groups, "faces", {})
        labels = list(self.category_filter)
        # Same-name avatars are alternatives. Distinct people are still AND filters.
        paths = None
        if labels:
            top = self.groups[labels[0]]
            paths = top[labels[1]] if len(labels) == 2 else [p for child in top.values() for p in child]
        people = {}
        for group in groups:
            variants = self.avatar_choices.get(group) or self.people.get(group, [group])
            people.setdefault(self.avatar_parent if self.avatar_parent is not None else group, []).extend(variants)
        descriptions = []
        if len(people) == 1:
            variants = next(iter(people.values()))
            if len(variants) == 1:
                self.avatar_selected.emit(variants[0])
        for root, variants in people.items():
            matches = self.face_groups[variants[0]][1]
            title = self.avatar_title(variants[0]) if len(variants) == 1 else self.face_title(variants[0])
            if len(variants) == 1 and (self.avatar_parent or variants[0] in self.person_for):
                title += f" #{variants[0]}"
            if len(variants) > 1:
                matches = self.person_paths[root] if self.people.get(root) == variants else list(
                    dict.fromkeys(p for g in variants for p in self.face_groups[g][1]))
                title += f" ×{len(variants)}"
            descriptions.append(title)
            if paths is None:
                paths = matches
            else:
                included = set(matches)
                paths = [p for p in paths if p in included]
        if paths is None:
            if count < 0:
                self.selected.emit((), [], -1)
                return
            paths = list(photos)
        if count >= 0:
            paths = [p for p in paths if p in photos and len(photos[p]) == count]
            labels.append(self.face_count.text())
        if groups:
            labels.append(" AND ".join(descriptions))
        self.selected.emit(tuple(labels), paths, -1)

    def merge_faces(self):
        groups = ([self.face_keys[i] for i in sorted(self.face_strip.checked)]
                  if self.face_strip.organizing else self.chosen_faces())
        if len(groups) < 2 or any(g in self.people for g in groups) or not self.run_btn.isEnabled():
            return
        albums = self.face_groups
        dialog = MergeFacesDialog(self, groups)
        if self.face_strip.organizing:
            dialog.targets.setCurrentRow(0)

        def merge(result):
            if result and albums is self.face_groups and self.run_btn.isEnabled():
                self.commit_merge(groups, dialog.targets.currentItem().data(Qt.UserRole))

        dialog.present(merge)

    def add_to_group(self, group, path=None, face=None):
        albums = self.face_groups
        if not self.run_btn.isEnabled() or group not in albums:
            return
        if face is not None and face not in albums.faces.get(path, ()):
            return
        dialog = FaceTargetDialog(self, group, face is not None)

        def apply_target(result):
            if not result or albums is not self.face_groups or not self.run_btn.isEnabled():
                return
            target = dialog.target()
            if group in albums and target in albums and (face is None or face in albums.faces.get(path, ())):
                self.assign_face(albums, group, target, path, face, dialog.avatar_only)

        dialog.present(apply_target)

    def assign_face(self, albums, group, target, path, face, avatar_only):
        if face is None and avatar_only:
            name = albums[target][0].strip()
            if not name:
                return
            old = albums[group][0].strip()
            if old and name_key(old) != name_key(name) and YesNoDialog.ask(self, t("faces.link_avatar"),
                                                       f"{old} → {name} ?") != QMessageBox.Yes:
                return
            if albums is not self.face_groups or group not in albums or albums[group][0].strip() != old:
                return
            self.rename_group(group, name)
            return
        if face is None:
            self.commit_merge([group, target], target)
            return
        try:
            face_groups.move_face(self.settings, face, target)
        except Exception as error:
            self.face_error(error)
            return
        selected = self.chosen_faces()
        albums.move_face(path, face, target)
        self.refresh_edited_faces(selected)

    def clear_face_data(self):
        self.last_merge = None
        self.face_strip.images.icons.clear()
        filtered = bool(self.chosen_faces()) or self.face_count.value() >= 0
        self.face_generation += 1
        self.face_load_job = None
        self.face_groups = face_groups.Albums()
        self.display_faces()
        if filtered:
            self.apply_filters()

    def delete_face(self, group, path=None, face=None):
        albums = self.face_groups
        if not self.run_btn.isEnabled() or group not in albums:
            return
        if face is not None and face not in albums.faces.get(path, ()):
            return
        key = "faces.delete_one" if face is not None else "faces.delete_group"
        title = f"{self.avatar_title(group)}  #{group}"
        prompt = t(key + "_prompt", name=title, count=len(albums[group][1]))
        if YesNoDialog.ask(self, t(key), prompt) != QMessageBox.Yes:
            return
        if albums is not self.face_groups or not self.run_btn.isEnabled():
            return
        try:
            face_groups.delete_faces(self.settings, group, face)
        except Exception as error:
            self.face_error(error)
            return
        selected = self.chosen_faces()
        albums.remove_faces(group, path, face)
        self.refresh_edited_faces(selected)
        if face is None and (group in selected or self.face_count.value() >= 0):
            self.apply_filters()

    def refresh_edited_faces(self, selected, *, navigating=False):
        if not navigating:
            self.reset_face_history()
        self.loading_vectors = False
        self.set_organizing(False)
        self.face_load_job = None
        self.face_generation += 1
        self.sort_timer.stop()
        self.similar_faces.setEnabled(True)
        self.similar_faces.setText(t("faces.similar"))
        self.replacing = True
        self.avatar_choices.clear()
        self.populate_strip(self.visible_face_keys())
        for key in selected:
            key = self.person_for.get(key, key)
            if key in self.face_keys:
                index = self.face_strip.images.index(self.face_keys.index(key))
                self.face_strip.selectionModel().select(index, QItemSelectionModel.Select)
        self.replacing = False
        self.toggle_faces()
        self.update_filters()
        if self.similar_faces.isChecked():
            self.sort_faces()

    def manage_different(self):
        self.face_options.hide()
        albums = self.face_groups
        dialog = FacePage(self)
        dialog.setWindowTitle(t("faces.different_list"))
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for pair, decision in albums.decisions.items():
            if decision == "different" and all(g in albums for g in pair):
                item = QListWidgetItem("  ↔  ".join(self.avatar_title(g) for g in pair), listing)
                item.setData(Qt.UserRole, pair)
        selection_count = label()
        layout.addWidget(row(button(t("faces.select_all"), listing.selectAll),
                             button(t("faces.deselect"), listing.clearSelection), None, selection_count))
        layout.addWidget(listing)

        def restore():
            selected = listing.selectedItems()
            if not selected or albums is not self.face_groups:
                return
            try:
                face_groups.clear_decisions(self.settings, albums, [tuple(item.data(Qt.UserRole)) for item in selected])
            except Exception as error:
                QMessageBox.warning(dialog, t("common.error"), str(error))
                return
            with QSignalBlocker(listing):
                for i in sorted((listing.row(item) for item in selected), reverse=True):
                    listing.takeItem(i)
                listing.clearSelection()
            update_count()
            self.refresh_face_visibility()

        def update_count():
            count = len(listing.selectedItems())
            selection_count.setText(t("faces.selected_count", count=count))
            clear.setEnabled(bool(count))

        clear = button(t("faces.restore_selected"), restore, True)
        listing.itemSelectionChanged.connect(update_count)
        update_count()
        layout.addWidget(row(clear, None, button(t("tutorial.close"), dialog.accept)))
        dialog.resize(480, 480)
        dialog.present()

    def suggest_merges(self, *, review=False, workspace=None):
        self.face_options.hide()
        albums = self.face_groups
        settings = self.settings
        if not self.run_btn.isEnabled() or not albums:
            return
        generation = self.face_generation
        names = {g: name for g, (name, _) in albums.items()}
        pins = albums.pins.copy()
        self.review_btn.setEnabled(False)
        self.suggest_btn.setEnabled(False)
        progress = t("faces.review" if review else "faces.suggest") + "…"
        self.status.setText(progress)

        def current():
            return (albums is self.face_groups and settings is self.settings
                    and generation == self.face_generation and self.run_btn.isEnabled()
                    and pins == albums.pins and names == {g: name for g, (name, _) in albums.items()})

        def finish():
            self.review_btn.setEnabled(True)
            self.suggest_btn.setEnabled(True)
            if self.status.text() == progress:
                self.status.setText(t("common.done"))

        def failed(error):
            finish()
            if current():
                self.face_error(error)

        def ready(candidates):
            finish()
            if not current():
                return
            if workspace is not None:
                from shiboken6 import isValid
                if not isValid(workspace) or not workspace.active:
                    return
            if review:
                dialog = FaceReviewDialog(self, candidates, current)

                def reviewed(result):
                    for grid in dialog.grids:
                        grid.images.replace([])
                    if dialog.merged and settings is self.settings:
                        self.face_groups = face_groups.Albums()
                        self.refresh_edited_faces([])
                        self.apply_filters()
                        self.load_faces()
                    elif current() and self.hide_different.isChecked():
                        self.refresh_face_visibility()

                if workspace is not None:
                    dialog.setParent(workspace)
                dialog.present(reviewed)
                return
            dialog = SuggestedMergesDialog(self, candidates)

            def apply_selection(result):
                dialog.pair.images.replace([])
                if not result or not current():
                    return
                selected = dialog.selected()
                if not selected:
                    return
                try:
                    self.last_merge = face_groups.merge_suggestions(settings, albums, selected, include_review=True)
                except Exception as error:
                    self.face_error(error)
                    return
                for target in {c.target for c in selected}:
                    albums.combine([target, *(c.source for c in selected if c.target == target)], target)
                self.refresh_edited_faces([])
                self.apply_filters()

            if workspace is not None:
                dialog.setParent(workspace)
            dialog.present(apply_selection)

        self.tasks.run(partial(face_groups.suggest_merges, settings, albums), ready, failed)

    def undo_merge(self):
        undo = self.last_merge
        if undo is None or not self.run_btn.isEnabled():
            return
        try:
            face_groups.undo_merge(self.settings, undo)
        except Exception as error:
            self.face_error(error)
            return
        self.last_merge = None
        self.face_groups = face_groups.Albums()
        self.refresh_edited_faces([])
        self.load_faces(restored_target=undo.target)

    def commit_merge(self, groups, target):
        albums = self.face_groups
        target_name = name_key(albums[target][0])
        names = [albums[g][0] for g in groups if albums[g][0].strip()
                 and name_key(albums[g][0]) != target_name]
        if names:
            summary = ", ".join(names[:5]) + ("…" if len(names) > 5 else "")
            key = "faces.merge_named" if albums[target][0].strip() else "faces.merge_unnamed"
            prompt = t(key, target=self.face_title(target), names=summary)
            warning = YesNoDialog(self, t("faces.merge"), prompt)
            warning.setIcon(QMessageBox.Warning)
            warning.setTextFormat(Qt.PlainText)
            if len(names) > 5:
                warning.setDetailedText("\n".join(names))
            answer = warning.exec()
            warning.deleteLater()
            if answer != QMessageBox.Yes or albums is not self.face_groups or not self.run_btn.isEnabled():
                return
        try:
            self.last_merge = face_groups.merge(self.settings, groups, target)
        except Exception as error:
            self.face_error(error)
            return
        albums.combine(groups, target)
        self.face_load_job = None
        self.face_generation += 1
        count = self.face_count.value()
        by_similarity = self.similar_faces.isChecked()
        self.display_faces(avatar_parent=target if self.avatar_parent is not None else None)
        self.replacing = True
        self.face_count.setValue(count)
        if target in self.face_keys:
            self.face_strip.select(self.face_keys.index(target))
        self.replacing = False
        if by_similarity and len(self.face_keys) > 1:
            self.similar_faces.setChecked(True)
            self.sort_faces()
        self.apply_filters()

    def rename_face(self, number, name):
        group = self.face_keys[number]
        self.rename_group(group, name, person=True)

    def rename_group(self, group, name, *, keep_photo=False, person=False):
        if group not in self.face_groups or not self.run_btn.isEnabled():
            return
        name = name.strip()
        targets = self.people.get(group, [group]) if person else [group]
        try:
            if len(targets) > 1:
                face_groups.rename_groups(self.settings, targets, name)
            else:
                face_groups.rename(self.settings, group, name)
        except Exception as error:
            self.face_error(error)
            return
        old = name_key(self.face_groups[group][0])
        for target in targets:
            self.face_groups[target] = name, self.face_groups[target][1]
        shared = self.shared_avatar_names()
        regroup = old in self.shared_names or name_key(name) in shared
        self.shared_names = shared
        if self.face_load_job is not None:
            # A load already in flight may hold the old name; do not let it
            # overwrite this rename, but reload after editing to pick up
            # any other changes it carried.
            self.face_generation += 1
            self.face_load_job = None
            if self.face_strip.state() == QAbstractItemView.EditingState:
                self.face_reload_pending = True
            else:
                QTimer.singleShot(0, partial(self.load_faces, preserve_scroll=True))
        if regroup:
            albums = self.face_groups

            def refresh_people():
                if self.face_groups is not albums:
                    return
                selected = self.chosen_faces()
                self.keep_face_scroll(lambda: self.refresh_edited_faces(selected))
                if selected and not keep_photo:
                    self.apply_filters()

            if self.face_strip.state() == QAbstractItemView.EditingState:
                QTimer.singleShot(0, refresh_people)
            else:
                refresh_people()
            return
        if not self.face_strip.organizing and (self.face_query.text() or self.face_filter.currentIndex()
                                               or self.face_order.currentData() in ("name", "name_desc")):
            QTimer.singleShot(0, partial(self.keep_face_scroll, self.refresh_face_visibility))
        if group not in self.face_keys:
            self.faces_changed.emit()
            return
        number = self.face_keys.index(group)
        model = self.face_strip.images
        model.names[number] = name
        model.items[number] = (self.face_caption(group), model.items[number][1])
        index = model.index(number)
        model.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        self.faces_changed.emit()
        if group in self.chosen_faces():
            if keep_photo:
                self.update_filters()
            else:
                self.apply_filters()

    def classify_faces(self, rebuild=False, *, continuing=False):
        settings = self.settings
        self.cancel_event = Event()

        def done(success):
            if settings is not self.settings:
                return
            self.result_key = "common.done" if success else "classifier.stopped"
            self.status.setText(t(self.result_key))
            if success:
                self.load_faces()
            else:
                self.progress.setValue(0)

        work = partial(run_face_groups, settings, lambda line: self.line.emit(line, 0),
                       self.cancel_event, rebuild=rebuild)
        self.run(work, done, t("worker.avatar"), continuing=continuing)

    def category_item(self, key, paths):
        return f"{self.category_label(key)}  ({len(paths):,})", paths[0]

    def show_level(self, level):
        self.level = level
        groups = self.groups[level[0]] if level else self.groups
        query = self.category_query.text().strip().casefold()

        def matches(key):
            return query in key.casefold() or query in self.category_label(key).casefold()

        self.keys = sorted(key for key in groups if not query or matches(key)
                           or (level and matches(level[0]))
                           or (not level and any(map(matches, groups[key]))))
        if self.category_mode.currentIndex():
            def size(key):
                return len(groups[key]) if level else sum(map(len, groups[key].values()))
            self.keys.sort(key=lambda key: (key == t("category.unknown"), -size(key)))
        self.update_location()
        self.albums = []
        items = []
        for key in self.keys:
            group = groups[key]
            paths = group if level else [p for child in group.values() for p in child]
            self.albums.append(paths)
            items.append(self.category_item(key, paths))
        self.categories.images.replace(items)
        self.categories.itemDelegate().albums = self.albums
        self.categories.scrollToTop()

    def choose(self, index):
        if not index.isValid():
            return
        self.category_filter = (*self.level, self.keys[index.row()])
        if not self.level:
            self.show_level(self.category_filter)
        self.apply_filters()

    def go_up(self):
        if self.level:
            self.show_level(())

    def category_actions(self, path):
        if path not in self.locations:
            return []
        return [(t("viewer.ctx_open_category"), partial(self.open_category, path))]

    def open_category(self, path):
        location = self.locations.get(path)
        if location is None:
            return
        top, sub, number = location
        self.reset_filters()
        self.category_filter = (top, sub)
        self.update_filters()
        self.show_level((top,))
        if sub not in self.keys:
            self.category_query.clear()
        self.categories.select(self.keys.index(sub))
        self.selected.emit((top, sub), self.groups[top][sub], number)

    def set_category_tags(self, index):
        self.category_tags = index
        if self.category_mode.currentIndex():
            self.switch_categories()
        else:
            self.schedule_naming()

    def switch_categories(self):
        self.schedule_naming()
        self.view_generation += 1
        generation = self.view_generation
        mode = self.category_mode.currentData()
        if self.category_filter:
            self.category_filter = ()
            self.apply_filters()

        def display(result):
            if generation != self.view_generation:
                return
            self.groups, self.locations = result
            self.show_level(())
            self.categories_changed.emit()

        if mode == "standard":
            display(self.saved_categories)
            return
        display(({}, {}))
        paths = self.saved_categories[1]
        if paths and self.category_tags:
            self.location.setText(t("viewer.image_loading"))
            work = partial(category_views.build_categories, mode, paths, self.category_tags, get_language())
            def failed(error):
                if generation == self.view_generation:
                    self.update_location()
                    self.log.appendPlainText(str(error))
            self.tasks.run(work, display, failed)

    def refresh_categories(self):
        self.last_merge = None
        self.generated_titles = {}
        self.naming_version += 1
        self.naming_timer.stop()
        self.generation += 1
        self.view_generation += 1
        self.saved_categories = ({}, {})
        token = self.generation
        self.reset_filters()
        self.face_groups = {}
        self.shared_names = set()
        self.display_faces()
        self.load_faces()
        self.groups = {}
        self.locations = {}
        self.categories_changed.emit()
        self.categories.images.icons.clear()
        self.show_level(())
        if not self.settings.image_roots:
            self.status.setText(t("settings.no_folder"))
            return

        def loaded(result):
            if token != self.generation:
                return
            self.saved_categories = result
            self.switch_categories()

        def failed(exc):
            if token == self.generation:
                self.status.setText(t("classifier.db_unreadable"))
                self.log.appendPlainText(str(exc))

        self.tasks.run(partial(load_categories, Path(self.settings.db_path())), loaded, failed)

    def refresh_stop(self):
        self.category_check.setEnabled(self.run_btn.isEnabled())
        self.face_check.setEnabled(self.run_btn.isEnabled())
        self.merge_btn.setEnabled(self.run_btn.isEnabled())
        self.undo_merge_btn.setEnabled(self.run_btn.isEnabled())
        self.face_strip.images.editable = self.run_btn.isEnabled()
        self.rebuild_btn.setEnabled(self.run_btn.isEnabled())
        self.run_more.setVisible(self.run_btn.isEnabled())
        self.analysis_settings.setVisible(self.run_btn.isEnabled())
        self.progress.setVisible(not self.run_btn.isEnabled())
        super().refresh_stop()

    def confirm_rebuild(self):
        settings = self.settings
        if not settings.image_roots:
            self.status.setText(t("settings.no_folder"))
            return
        models = [settings.tag_model] if self.category_check.isChecked() else []
        if self.face_check.isChecked():
            models.extend([settings.face_detector.split("/")[0], settings.face_encoder])
        answer = YesNoDialog.ask(
            self, t("classifier.rebuild"),
            t("classifier.rebuild_prompt", folder="\n".join(map(str, settings.image_roots)), model=" · ".join(dict.fromkeys(models))),
        )
        if answer == QMessageBox.Yes and settings is self.settings:
            self.start(no_cache=True)

    def merge_batch(self, live, index):
        if self.live is live and self.settings is live.settings:
            live.index.update(index)
            self.tags_updated.emit(index)

    def finish_preview(self):
        if self.run_btn.isEnabled() and self.live is not None:
            live, self.live = self.live, None
            if live.index and live.settings is self.settings and self.result_key != "common.done":
                self.preview_discarded.emit()

    def start(self, resume=None, *, no_cache=False):
        if not self.run_btn.isEnabled():
            return
        settings = self.settings
        if not settings.image_roots:
            self.status.setText(t("settings.no_folder"))
            return
        include_faces = self.face_check.isChecked() and resume is None
        if include_faces and not self.category_check.isChecked():
            self.classify_faces(no_cache)
            return
        db = settings.db_path()
        self.cancel_event = Event()
        try:
            live = self.live = LiveTags(settings, rebuild=no_cache)
        except OSError:
            # A missing temporary directory must not prevent normal classification.
            live = self.live = None

        def report(text, step):
            if live and text.startswith(READY) and text[len(READY):].isdigit():
                try:
                    index = live.read(int(text[len(READY):]))
                except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
                    self.line.emit(str(error), step)
                else:
                    self.tags_ready.emit(live, index)
                return
            self.line.emit(text, step)

        work = partial(run_classify_process, Path(settings.img_dir), db, False,
                       report, settings.tag_model, cancel_event=self.cancel_event, settings=settings, live=live)
        if no_cache:
            work = partial(work, no_cache=True)

        def done(result):
            if result is None:
                self.result_key = "classifier.stopped"
                self.progress.setValue(0)
                self.status.setText(t(self.result_key))
                self.log.appendPlainText(t(self.result_key))
                return
            code, output, errors = result
            if settings is not self.settings:
                return
            if code:
                self.failed(errors or output or t("picker.exit_code", code=code))
                return
            if not zipfile.is_zipfile(db):
                self.failed(t("picker.db_missing_after_classify", path=db))
                return
            self.status.setText(t("common.done"))
            self.result_key = "common.done"
            self.live = None
            self.refresh_categories()
            self.classified.emit()
            if include_faces:
                self.classify_faces(no_cache, continuing=True)
            elif resume:
                resume()

        self.run(work, done, t("classifier.running_status"))


PRESETS = {"balanced": 65, "color": 10, "composition": 15, "outfit": 90, "mood": 55, "avatar": 20}


class HistoryThumbnail(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.text = ""

    def sizeHint(self, option, index):
        return QSize(62, 38)


class PickerPane(WorkerPane):
    openResults = Signal(object, int, bool)

    def __init__(self, tasks, classifier, viewer):
        super().__init__(tasks, icon_controls=True)
        self.viewer = viewer
        self.classifier = classifier
        self.search_session = SimilaritySession()
        self.current = None
        self.history = []
        self.generation = 0
        self.history_strip = QListWidget()
        self.history_strip.setItemDelegate(HistoryThumbnail(self.history_strip))
        self.history_strip.setFlow(QListWidget.LeftToRight)
        self.history_strip.setIconSize(QSize(54, 32))
        self.history_strip.setFixedHeight(58)
        self.history_strip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.history_strip.setHorizontalScrollMode(QListWidget.ScrollPerPixel)
        self.history_strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history_strip.clicked.connect(lambda index: self.restore_search(index.row()))
        self.history_strip.activated.connect(lambda index: self.restore_search(index.row()))
        self.preset_box = ThemedComboBox()
        self.preset_box.addItems(list(PRESETS))
        self.preset_box.activated.connect(self.apply_preset)
        self.mode_box = ThemedComboBox()
        self.mode_box.addItems(MODES)
        self.mode_box.setToolTipDuration(15000)
        for box in (self.preset_box, self.mode_box):
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.mode_box.currentIndexChanged.connect(self.update_mode_help)
        self.back_btn = IconButton("back", self.back)
        self.forward_btn = IconButton("forward", lambda: self.restore_search(self.history_strip.currentRow()+1))
        self.chain_count = label(muted=True)
        self.stack_btn = IconButton("stack")
        self.stack_btn.setCheckable(True)
        self.stack_btn.toggled.connect(self.stack_history)
        self.state_changed.connect(self.refresh_actions)
        self.items = []
        self.query = QLineEdit()
        self.query.returnPressed.connect(self.start)
        self.browse = IconButton("folder", self.pick)
        self.weight = QSlider(Qt.Horizontal)
        self.weight.setRange(0, 100)
        self.weight.setMinimumWidth(90)
        self.weight_value = label()
        self.weight_value.setMinimumWidth(self.weight_value.fontMetrics().horizontalAdvance("100%"))
        self.weight_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.weight.valueChanged.connect(lambda value: self.weight_value.setText(f"{value}%"))
        self.weight.setValue(65)
        self.limit = QSpinBox()
        self.limit.setRange(1, 10000)
        self.limit.setValue(20)
        self.limit.valueChanged.connect(self.refresh_mode_flows)
        self.weight_label = label()
        self.limit_label = label()
        self.grid = ImageGrid(tasks, 156, multiple=True)
        self.grid.quick_search = self.grid.reserve_heart = True
        self.grid.searchRequested.connect(self.search)
        self.grid.set_thumbnail_layout(QSize(116, 86), cards=True)
        self.matches = MatchDelegate(self)
        self.grid.clicked.connect(self.explore_result)
        self.grid.backRequested.connect(self.back_btn.click)
        self.viewer.explored.connect(self.update_exploration)
        self.viewer.photoFavoritesChanged.connect(self.refresh_actions)
        self.viewer.photoFavoritesChanged.connect(self.grid.viewport().update)
        self.viewer.imageTrashed.connect(self.remove_image)
        self.grid.deleteRequested.connect(self.trash_current)
        self.grid.setItemDelegate(self.matches)
        self.grid.doubleClicked.connect(lambda index: self.open(index.row(), True))
        self.grid.menuRequested.connect(self.context)
        self.view_btn = IconButton("view", lambda: self.open(self.grid.currentIndex().row(), False))
        self.copy_btn = IconButton("copy", self.copy_selected)
        self.settings_btn = IconButton("settings", self.show_search_settings)
        self.settings_popup = QFrame(self, Qt.Popup)
        self.settings_popup.setFrameShape(QFrame.StyledPanel)
        popup = QVBoxLayout(self.settings_popup)
        popup.addWidget(row(self.weight_label, self.weight, self.weight_value))
        popup.addWidget(row(self.limit_label, None, self.limit))
        self.history_row = row(self.back_btn, self.history_strip, self.forward_btn, self.chain_count, self.stack_btn)
        self.layout_box.addWidget(row(self.query, self.browse, self.run_btn))
        self.manual = ManualButton("similar", self)
        self.layout_box.addWidget(row(self.preset_box, self.mode_box, self.settings_btn))
        self.layout_box.addWidget(self.history_row)
        self.layout_box.addWidget(self.grid, 1)
        self.zoom_controls = ThumbnailZoom(self.grid)
        self.add_progress(self.stop_btn, self.view_btn, self.copy_btn, self.zoom_controls)
        self.refresh_language()

    def show_search_settings(self):
        show_popup(self.settings_popup, self.settings_btn)
        self.weight.setFocus()

    def refresh_language(self):
        self.setTitle(t("picker.title"))
        self.zoom_controls.refresh_language()
        self.back_btn.describe("common.back")
        self.settings_btn.describe("common.settings")
        self.stack_btn.describe("match.stack")
        self.history_strip.setAccessibleName(t("match.history"))
        self.forward_btn.describe("common.forward")
        self.preset_box.setAccessibleName(t("match.preset"))
        self.preset_box.setToolTip(t("match.preset"))
        for i, key in enumerate(PRESETS):
            self.preset_box.setItemText(i, t("preset."+key))
            if key == "avatar":
                self.preset_box.setItemData(i, t("picker.avatar_hint"), Qt.ToolTipRole)
        for i, entry in enumerate(self.history):
            self.history_strip.item(i).setToolTip(self.history_tip(entry))
        for i, key in enumerate(MODES):
            self.mode_box.setItemText(i, t("match."+key))
        self.refresh_mode_flows()
        self.refresh_actions()
        self.log_btn.refresh_language()
        self.manual.refresh_language()
        self.query.setPlaceholderText(t("picker.query_label"))
        self.browse.describe("common.browse")
        self.run_btn.describe("picker.run")
        self.refresh_stop()
        self.weight_label.setText(t("picker.alpha_label"))
        self.weight.setAccessibleName(t("picker.alpha_label"))
        self.limit_label.setText(t("picker.top_label"))
        self.limit.setAccessibleName(t("picker.top_label"))
        self.view_btn.describe("picker.view_all_left")
        self.copy_btn.describe("picker.copy_selected")

    def apply_preset(self, index):
        key = tuple(PRESETS)[index]
        self.weight.setValue(PRESETS[key])
        if self.current and self.query.text() == str(self.current.source):
            self.start(chain=True)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, t("picker.choose_dialog_title"),
            self.settings.img_dir, t("picker.file_type_images") + " (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.query.setText(path)

    def search(self, path):
        if not self.run_btn.isEnabled():
            return
        if self.isWindow():
            if self.isMinimized():
                self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.raise_()
            self.activateWindow()
        self.query.setText(str(path))
        self.start(chain=any(item[1] == path for item in self.items))

    def refresh_mode_flows(self):
        limit = self.limit.value()
        for i, mode in enumerate(MODES):
            steps = [t("match.flow.source")]
            if mode != "precise":
                steps.append(t("match.flow.pool", n=candidate_count(mode, limit)))
            steps.extend([t("match.flow." + mode), t("match.flow.results", n=limit)])
            title = escape(self.mode_box.itemText(i))
            flow = "<br>↓<br>".join(escape(step) for step in steps)
            tip = f'<div align="center"><b>{title}</b><br><br>{flow}</div>'
            self.mode_box.setItemData(i, tip, Qt.ToolTipRole)
            self.mode_box.setItemData(i, " → ".join(steps), Qt.AccessibleDescriptionRole)
        self.update_mode_help()

    def update_mode_help(self):
        self.mode_box.setToolTip(self.mode_box.currentData(Qt.ToolTipRole))
        self.mode_box.setAccessibleName(self.mode_box.currentText())
        self.mode_box.setAccessibleDescription(self.mode_box.currentData(Qt.AccessibleDescriptionRole))

    def context(self, number, pos):
        path = self.items[number][1]
        image_menu(self, pos, path, self.search, self.viewer.image_navigation_actions(path),
                   open_viewer=lambda: self.open(number, True),
                   file_action=(t("picker.copy_selected"), self.copy_selected), trash=self.viewer.trash_image)

    def trash_current(self):
        index = self.grid.currentIndex()
        if index.isValid() and self.grid.selectionModel().isSelected(index):
            self.viewer.trash_image(self.items[index.row()][1], self)

    def remove_image(self, path):
        self.matches.dismiss()
        scroll = self.grid.verticalScrollBar().value()
        if self.query.text() == str(path):
            self.query.clear()
        number = self.grid.currentIndex().row()
        for i in reversed(range(len(self.history))):
            entry = self.history[i]
            if entry.source == path:
                self.history.pop(i)
                self.history_strip.takeItem(i)
                continue
            entry.items = [item for item in entry.items if item[1] != path]
            self.history_strip.item(i).setText(self.search_summary(entry))
        if self.current and self.current.source == path:
            self.present(None)
            self.status.clear()
            self.history_strip.setCurrentRow(-1)
        elif self.current:
            self.present(self.current)
            if self.items:
                self.grid.select(min(max(number, 0), len(self.items)-1))
                self.grid.keep_scroll(scroll)

    def open(self, number, single):
        if self.items:
            captions = [(f"[{score(raw):.2f}%]", path) for raw, path in self.items]
            self.openResults.emit(captions, max(0, number), single)

    def refresh_actions(self):
        idle = self.run_btn.isEnabled()
        number = self.history_strip.currentRow()
        self.back_btn.setEnabled(idle and (number > 0 or (number < 0 and bool(self.history))))
        self.forward_btn.setEnabled(idle and 0 <= number < len(self.history)-1)
        self.history_row.setVisible(len(self.history) > 1 or (idle and bool(self.history) and not self.current))
        self.history_strip.setEnabled(idle)
        self.preset_box.setEnabled(idle)
        self.settings_btn.setEnabled(idle)
        self.view_btn.setVisible(idle)
        self.copy_btn.setVisible(idle)
        if not idle:
            self.settings_popup.hide()
        self.stack_btn.setEnabled(idle)
        for widget in (self.mode_box, self.weight, self.limit, self.query, self.browse):
            widget.setEnabled(idle)
        depth = len(self.current.trail)-1 if self.current else 0
        self.chain_count.setVisible(depth > 0)
        self.chain_count.setText(t("match.chain", n=depth))

    def update_exploration(self):
        self.grid.viewport().update()
        self.refresh_actions()
        book = self.viewer.collection.state["hunt"]
        self.status.setText(f"{book['xp'] % 100}/100 XP   ·   {combo(book)} COMBO")

    def explore_result(self, index):
        if self.current and index.isValid():
            raw, path = self.items[index.row()]
            self.viewer.explore(self.grid, index, path, self.current, score(raw))

    def heart_result(self, number):
        raw, path = self.items[number]
        key = "photo:" + str(path)
        library = self.viewer.collection
        previous = library.state.get("hunt", {})
        adding = key not in library.favorites
        library.favorites.symmetric_difference_update({key})
        if adding:
            library.ensure_info(path, self.current.source)
            save_pair(library, self.current, path, score(raw), self.viewer._tag_index)
        if not library.save():
            library.favorites.symmetric_difference_update({key})
            library.state["favorites"] = sorted(library.favorites)
            library.state["hunt"] = previous
            self.status.setText(t("memory.failed"))
            return
        self.viewer.photoFavoritesChanged.emit()
        if self.viewer.mode == "favorites":
            self.viewer.render()
        if adding:
            self.status.setText("♥  " + t("hunt.pairs"))
        else:
            self.status.setText(t("picker.done_count", count=len(self.items)))

    def reset_searches(self):
        self.generation += 1
        self.history.clear()
        self.history_strip.clear()
        self.present(None)

    def stack_history(self, stacked):
        strip = self.history_strip
        strip.setWrapping(stacked)
        strip.setResizeMode(QListWidget.Adjust)
        strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff if stacked else Qt.ScrollBarAsNeeded)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if stacked else Qt.ScrollBarAlwaysOff)
        strip.setFixedHeight(2 * 38 + 2 * strip.frameWidth() if stacked else 58)
        strip.doItemsLayout()
        strip.scrollTo(strip.currentIndex())

    def back(self):
        number = self.history_strip.currentRow()
        self.restore_search((number if number >= 0 else len(self.history)) - 1)

    def restore_search(self, number):
        if not 0 <= number < len(self.history):
            return
        self.history_strip.setCurrentRow(number)
        entry = self.history[number]
        self.query.setText(str(entry.source))
        self.weight.setValue(entry.weight)
        self.preset_box.setCurrentIndex(tuple(PRESETS).index(entry.preset))
        self.limit.setValue(entry.limit)
        self.mode_box.setCurrentIndex(MODES.index(entry.mode))
        self.present(entry)

    @staticmethod
    def history_tip(entry):
        return f"{entry.source}\n{t('preset.'+entry.preset)} · {t('match.'+entry.mode)} · {entry.weight}%"

    @staticmethod
    def search_summary(entry):
        if not entry.items:
            return entry.source.name
        best = max(score(raw) for raw, _ in entry.items)
        count = t("viewer.folder_count", count=len(entry.items))
        return f"{best:.2f}%  ·  {count}  ·  {entry.source.name}"

    def present(self, entry):
        self.current = entry
        self.matches.reference = None
        self.items = entry.items if entry else []
        self.grid.images.replace([(f"{score(raw):.2f}%  {path.name}", path) for raw, path in self.items])
        if self.items:
            self.grid.select(0)
        self.copy_btn.setEnabled(bool(self.items))
        self.view_btn.setEnabled(bool(self.items))
        self.refresh_actions()
        if not entry:
            return
        self.status.setText(t("picker.done_count", count=len(self.items)))
        def loaded(image):
            pixmap = QPixmap.fromImage(image)
            for i, item in enumerate(self.history):
                if item.source == entry.source:
                    self.history_strip.item(i).setIcon(QIcon(pixmap))
            if self.current is entry:
                self.matches.reference = pixmap
                if self.matches.number >= 0:
                    self.matches.delay.start()
        self.tasks.run(partial(preview_image, entry.source), loaded, lambda error: None)

    def start(self, *, chain=False):
        if not self.run_btn.isEnabled():
            return
        settings = self.settings
        if not settings.image_roots:
            self.status.setText(t("settings.no_folder"))
            return
        query = self.query.text().strip().strip('"')
        if not query:
            self.query.setFocus()
            self.status.setText(t("picker.enter_query_msg"))
            return
        db = settings.db_path()
        live = self.classifier.live
        if live is not None and (live.settings is not settings or not live.index):
            live = None
        if live and Path(query).is_file() and Path(query).absolute() not in self.viewer._tag_index:
            self.status.setText(t("worker.pending"))
            return
        if live is None and not zipfile.is_zipfile(db):
            if not self.classifier.run_btn.isEnabled():
                self.status.setText(t("worker.pending"))
                return
            if YesNoDialog.ask(self, t("picker.db_missing_title"),
                               t("picker.db_missing_prompt"), QMessageBox.Yes) == QMessageBox.Yes:
                pending = self.generation

                def resume():
                    # A live search may have consumed the request before analysis ended.
                    if pending == self.generation and self.query.text().strip().strip('"') == query:
                        self.start(chain=chain)

                self.classifier.start(resume)
            return
        mode = MODES[self.mode_box.currentIndex()]
        if mode == "liked" and not any(key.startswith("photo:") for key in self.viewer.collection.favorites):
            self.status.setText(t("hunt.hint"))
            return
        if mode in ("other", "time") and not self.viewer.collection.ready:
            self.status.setText(t("viewer.collecting"))
            return
        weight, limit = self.weight.value(), self.limit.value()
        preset = tuple(PRESETS)[self.preset_box.currentIndex()]
        previous = self.current.trail if chain and self.current else ()
        source = Path(query).absolute()
        self.generation += 1
        generation = self.generation
        self.present(None)
        self.history_strip.setCurrentRow(-1)

        query_prefix = t("picker.query_label") + " "

        def report(text, step, count):
            nonlocal source
            if text.startswith(query_prefix):
                source = Path(text.removeprefix(query_prefix)).absolute()
            self.line.emit(text, step)

        self.cancel_event = Event()
        pool_size = candidate_count(mode, limit)
        work = partial(run_similar_search_process, query, db, str(weight / 100),
                       str(pool_size), Path(settings.img_dir), report, settings=settings, live=live,
                       cancel_event=self.cancel_event, session=self.search_session, preset=preset)

        def done(result):
            if settings is not self.settings or generation != self.generation:
                return
            if result is None or self.cancel_event.is_set():
                self.result_key = "picker.stopped"
                self.progress.setValue(0)
                self.status.setText(t(self.result_key))
                self.log.appendPlainText(t(self.result_key))
                return
            items, code, errors = result
            if code:
                self.failed(errors or t("picker.exit_code", code=code))
                return
            items = [item for item in items if item[1].is_file()]
            if not items or not source.is_file():
                self.status.setText(t("common.no_result"))
                return
            filtered = filter_results(items, source, mode, limit, self.viewer.collection,
                                      self.viewer._tag_index)
            if previous and previous[-1] == source:
                trail = previous
            else:
                trail = (*previous, source) if source not in previous else (source,)
            entry = Search(source, weight, limit, mode, filtered, trail, preset)
            self.history.append(entry)
            if len(self.history) > 30:
                self.history.pop(0)
                self.history_strip.takeItem(0)
            self.history_strip.addItem(self.search_summary(entry))
            self.history_strip.setCurrentRow(len(self.history)-1)
            self.history_strip.currentItem().setToolTip(self.history_tip(entry))
            self.present(entry)

        self.run(work, done, t("picker.searching_status"))

    def copy_selected(self):
        paths = [self.items[index.row()][1] for index in self.grid.selectedIndexes()]
        if not paths:
            self.status.setText(t("picker.select_copy_target"))
            return
        dest = Path(self.settings.pick_out_path())

        def copy():
            dest.mkdir(parents=True, exist_ok=True)
            for path in paths:
                target = dest / path.name
                n = 1
                while target.exists():
                    target = dest / f"{path.stem} ({n}){path.suffix}"
                    n += 1
                shutil.copy2(path, target)
            return len(paths)

        self.tasks.run(copy, lambda count: self.status.setText(t("picker.copied_msg", count=count, dest=dest)))
