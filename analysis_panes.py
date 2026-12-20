# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Qt controls for classification and similarity worker processes."""
from functools import partial
from pathlib import Path
import shutil
from threading import Event
import zipfile

import numpy as np
from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QSlider, QFileDialog, QGroupBox,
    QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QSizePolicy,
    QPushButton, QSpinBox, QVBoxLayout,
)

from app_logic import estimate_progress_from_line, run_classify_process, run_similar_search_process
from i18n_manager import t
from image_grid import ImageGrid
from qt_support import LogButton, button, image_menu, label, row, stop_button


def load_categories(db):
    grouped = {}
    if db.exists():
        with db.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if not {"files", "top_labels", "sub_labels"}.issubset(data.files):
                return grouped
            for name, top, sub in zip(data["files"].tolist(), data["top_labels"].tolist(),
                                      data["sub_labels"].tolist(), strict=True):
                path = Path(name)
                if path.is_file():
                    grouped.setdefault(top, {}).setdefault(sub, []).append(path)
    return grouped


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
            painter.setPen(QPen(self.palette().link().color(), 1.6, Qt.SolidLine, Qt.RoundCap))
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


class WorkerPane(QGroupBox):
    toggle_window = Signal()
    line = Signal(str, int)
    state_changed = Signal()

    def __init__(self, tasks):
        super().__init__()
        self.tasks = tasks
        self.result_key = None
        self.layout_box = QVBoxLayout(self)
        self.window_btn = WindowButton(self)
        self.window_btn.clicked.connect(self.toggle_window.emit)
        self.run_btn = button("", self.start, primary=True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1200)
        self.log.setMaximumHeight(104)
        self.log.setMinimumHeight(55)
        self.log.hide()
        self.status = label(muted=True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.log_btn = LogButton(compact=True)
        self.log_btn.toggled.connect(self.log.setVisible)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.line.connect(self.on_line, Qt.QueuedConnection)

    def update_window_button(self):
        self.setWindowTitle(f"{self.title()} — Crustel")
        action = t("common.dock" if self.isWindow() else "common.detach")
        self.window_btn.setToolTip(action)
        self.window_btn.setAccessibleName(action)
        self.window_btn.update()
        self.position_window_button()

    def position_window_button(self):
        self.window_btn.move(self.width() - self.window_btn.width() - 10, 4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.position_window_button()

    def closeEvent(self, event):
        if self.isWindow():
            event.ignore()
            self.toggle_window.emit()
        else:
            super().closeEvent(event)

    def add_progress(self, *actions):
        self.layout_box.addWidget(self.progress)
        self.layout_box.addWidget(row(self.status, *actions))
        self.layout_box.addWidget(self.log_btn)
        self.layout_box.addWidget(self.log)

    def on_line(self, text, step):
        self.log.appendPlainText(text)
        self.status.setText(text)
        self.status.setToolTip(text)
        self.progress.setValue(int(estimate_progress_from_line(text, step, self.progress.value())))

    def run(self, work, done, message):
        self.result_key = None
        self.run_btn.setEnabled(False)
        self.log.clear()
        self.progress.setValue(0)
        self.status.setText(message)
        self.state_changed.emit()

        def finish(result):
            self.run_btn.setEnabled(True)
            self.progress.setValue(100)
            done(result)
            self.state_changed.emit()

        self.tasks.run(work, finish, self.failed)

    def failed(self, error):
        self.result_key = "common.error"
        self.run_btn.setEnabled(True)
        self.progress.setValue(0)
        self.status.setText(t("common.error"))
        self.log.appendPlainText(str(error))
        self.log_btn.setChecked(True)
        self.log.show()
        self.state_changed.emit()


class ClassifierPane(WorkerPane):
    classified = Signal()
    selected = Signal(object, object, int)

    def __init__(self, tasks):
        super().__init__(tasks)
        self.cancel_event = Event()
        self.stop_btn = stop_button(self.cancel)
        self.state_changed.connect(self.refresh_stop)
        self.categories = ImageGrid(tasks, size=256)
        self.categories.use_preview_list()
        self.categories.setMinimumHeight(104)
        self.categories.clicked.connect(self.choose)
        self.categories.activated.connect(self.choose)
        self.categories.setContextMenuPolicy(Qt.NoContextMenu)
        self.up = button("↑", self.go_up)
        self.location = label()
        self.location.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.groups = {}
        self.level = ()
        self.layout_box.setSpacing(3)
        self.layout_box.setContentsMargins(5, 4, 5, 4)
        self.layout_box.addWidget(row(self.up, self.location, self.run_btn))
        self.layout_box.addWidget(self.categories, 1)
        self.add_progress(self.stop_btn)
        self.generation = 0
        self.refresh_language()

    def refresh_language(self):
        self.setTitle(t("classifier.title"))
        self.log_btn.refresh_language()
        self.run_btn.setText(t("classifier.run"))
        self.refresh_stop()
        self.up.setToolTip(t("common.back"))
        self.update_location()

    def update_location(self):
        title = " / ".join(self.level) or t("classifier.categories")
        self.location.setText(title)
        self.location.setToolTip(title)
        self.up.setEnabled(bool(self.level))

    def show_level(self, level):
        self.level = level
        self.update_location()
        albums = []
        if len(level) == 2:
            paths = self.groups[level[0]][level[1]]
            items = [(p.name, p) for p in paths]
        else:
            groups = self.groups[level[0]] if level else self.groups
            self.keys = sorted(groups)
            items = []
            for key in self.keys:
                group = groups[key]
                paths = group if level else [p for child in group.values() for p in child]
                albums.append(paths)
                items.append((f"{key}  ({len(paths):,})", paths[0]))
        self.categories.images.replace(items)
        self.categories.itemDelegate().albums = albums
        self.categories.scrollToTop()

    def choose(self, index):
        if not index.isValid():
            return
        if len(self.level) == 2:
            paths = self.groups[self.level[0]][self.level[1]]
            self.selected.emit(self.level, paths, index.row())
            return
        self.show_level((*self.level, self.keys[index.row()]))
        self.preview_category()

    def preview_category(self):
        children = self.groups[self.level[0]]
        paths = (children[self.level[1]] if len(self.level) == 2 else
                 [path for group in children.values() for path in group])
        self.selected.emit(self.level, paths, -1)

    def go_up(self):
        if self.level:
            self.show_level(self.level[:-1])
            if self.level:
                self.preview_category()

    def refresh_categories(self):
        self.generation += 1
        token = self.generation
        self.groups = {}
        self.categories.images.icons.clear()
        self.show_level(())

        def loaded(groups):
            if token != self.generation:
                return
            self.groups = groups
            self.show_level(())

        def failed(exc):
            if token == self.generation:
                self.status.setText(t("classifier.db_unreadable"))
                self.log.appendPlainText(str(exc))

        self.tasks.run(partial(load_categories, Path(self.settings.db_path())), loaded, failed)

    def refresh_stop(self):
        stopping = self.cancel_event.is_set()
        self.stop_btn.setVisible(not self.run_btn.isEnabled())
        self.stop_btn.setEnabled(not stopping)
        self.stop_btn.setText(t("classifier.stopping") if stopping else "■  " + t("classifier.stop"))

    def cancel(self):
        if not self.run_btn.isEnabled() and not self.cancel_event.is_set():
            self.cancel_event.set()
            self.state_changed.emit()

    def start(self, resume=None):
        if not self.run_btn.isEnabled():
            return
        settings = self.settings
        db = settings.db_path()
        self.cancel_event = Event()
        work = partial(run_classify_process, Path(settings.img_dir), db, False,
                       self.line.emit, settings.tag_model, cancel_event=self.cancel_event)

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
            self.refresh_categories()
            self.classified.emit()
            if resume:
                resume()

        self.run(work, done, t("classifier.running_status"))


class PickerPane(WorkerPane):
    openResults = Signal(object, int, bool)

    def __init__(self, tasks, classifier):
        super().__init__(tasks)
        self.classifier = classifier
        self.items = []
        self.query = QLineEdit()
        self.query.returnPressed.connect(self.start)
        self.browse = button("…", self.pick)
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
        self.weight_label = label()
        self.limit_label = label()
        self.grid = ImageGrid(tasks, 100, multiple=True)
        self.grid.doubleClicked.connect(lambda index: self.open(index.row(), True))
        self.grid.menuRequested.connect(self.context)
        self.view_btn = button("", lambda: self.open(self.grid.currentIndex().row(), False))
        self.copy_btn = button("", self.copy_selected)
        self.layout_box.addWidget(row(self.query, self.browse, self.run_btn))
        self.layout_box.addWidget(row(self.weight_label, self.weight, self.weight_value,
                                       self.limit_label, self.limit))
        self.layout_box.addWidget(self.grid, 1)
        self.layout_box.addWidget(row(self.view_btn, self.copy_btn))
        self.add_progress()
        self.refresh_language()

    def refresh_language(self):
        self.setTitle(t("picker.title"))
        self.log_btn.refresh_language()
        self.query.setPlaceholderText(t("picker.query_label"))
        self.browse.setToolTip(t("common.browse"))
        self.run_btn.setText(t("picker.run"))
        self.weight_label.setText(t("picker.alpha_label"))
        self.weight.setAccessibleName(t("picker.alpha_label"))
        self.limit_label.setText(t("picker.top_label"))
        self.view_btn.setText(t("picker.view_all_left"))
        self.copy_btn.setText(t("picker.copy_selected"))

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, t("picker.choose_dialog_title"),
            self.settings.img_dir, t("picker.file_type_images") + " (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.query.setText(path)

    def search(self, path):
        if self.isWindow():
            if self.isMinimized():
                self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.raise_()
            self.activateWindow()
        self.query.setText(str(path))
        self.start()

    def context(self, number, pos):
        extra = [(t("picker.open_in_viewer"), lambda: self.open(number, True)),
                 (t("picker.copy_selected"), self.copy_selected)]
        image_menu(self, pos, self.items[number][1], self.search, extra)

    def open(self, number, single):
        if self.items:
            self.openResults.emit(self.items, max(0, number), single)

    def show_results(self, items):
        self.items = items
        self.grid.images.replace([(raw.partition("]")[0] + "]\n" + path.name
                                   if "]" in raw else path.name, path) for raw, path in items])
        if items:
            self.grid.select(0)
        self.copy_btn.setEnabled(bool(items))
        self.view_btn.setEnabled(bool(items))

    def start(self):
        if not self.run_btn.isEnabled():
            return
        settings = self.settings
        query = self.query.text().strip().strip('"')
        if not query:
            self.query.setFocus()
            self.status.setText(t("picker.enter_query_msg"))
            return
        db = settings.db_path()
        if not zipfile.is_zipfile(db):
            if not self.classifier.run_btn.isEnabled():
                self.status.setText(t("classifier.running_status"))
                return
            if QMessageBox.question(self, t("picker.db_missing_title"),
                                    t("picker.db_missing_prompt")) == QMessageBox.Yes:
                self.classifier.start(self.start)
            return
        self.show_results([])
        work = partial(run_similar_search_process, query, db, str(self.weight.value() / 100),
                       str(self.limit.value()), Path(settings.img_dir),
                       lambda text, step, count: self.line.emit(text, step))

        def done(result):
            items, code, errors = result
            if settings is not self.settings:
                return
            if code:
                self.failed(errors or t("picker.exit_code", code=code))
                return
            self.show_results(items)
            self.status.setText(t("picker.done_count", count=len(items)))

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
