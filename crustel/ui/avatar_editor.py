# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Viewer workspace for reviewing and moving individual face detections."""
from bisect import bisect_right
from functools import partial

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QMimeData, QTimer, Qt, Signal
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QMenu, QSlider, QVBoxLayout, QWidget,
)

from crustel.analysis import face_groups
from crustel.analysis.face_query import name_key
from crustel.core.i18n_manager import t
from crustel.ui.image_grid import ImageGrid, Photo, decode
from crustel.ui.qt_support import ThemedComboBox, button, label, row


def preview_photo(parent, tasks, title, path, faces):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(960, 700)
    layout = QVBoxLayout(dialog)
    photo = Photo()
    photo.show_status()
    photo.closeRequested.connect(dialog.accept)
    photo.backRequested.connect(dialog.accept)
    layout.addWidget(photo)
    layout.addWidget(button(t("tutorial.close"), dialog.accept))

    closed = False

    def loaded(image):
        if not closed:
            if image is None:
                photo.show_status(failed=True)
            else:
                photo.show_image(image, faces)

    job = tasks.run(partial(decode, path), loaded, lambda error: loaded(None))
    dialog.exec()
    closed = True
    if job is not None:
        job.cancel()
    dialog.deleteLater()


class SelectionGrid(ImageGrid):
    undoRequested = Signal()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Undo):
            self.undoRequested.emit()
            return
        super().keyPressEvent(event)

    def space_click(self, double):
        if self.currentIndex().isValid():
            self.selectionModel().select(self.currentIndex(), QItemSelectionModel.Toggle)

    def startDrag(self, actions):
        if not self.selectedIndexes():
            return
        drag = QDrag(self)
        data = QMimeData()
        data.setText(str(len(self.selectedIndexes())))
        drag.setMimeData(data)
        drag.exec(Qt.MoveAction)


class AvatarEditor(QWidget):
    finished = Signal()

    def __init__(self, pane, group):
        super().__init__()
        self.pane = pane
        self.job = None
        self.history = []
        self.pending = None
        self.albums = None
        self.choices = []
        self.anchor = None
        self.distances = []
        self.scores = {}
        self.batches = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = label()
        self.title.setMinimumWidth(0)
        self.title.setWordWrap(True)
        self.undo = button("↶  Ctrl+Z", self.revert)
        self.undo.setToolTip(t("faces.review_undo"))
        self.undo.setEnabled(False)
        self.full = QCheckBox(t("faces.full_photo"))
        self.full.toggled.connect(self.change_view)
        layout.addWidget(row(self.title, None, self.full, self.undo, button(t("tutorial.close"), self.finished.emit)))
        hint = label(t("faces.edit_hint"), muted=True)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.grid = SelectionGrid(pane.tasks, size=144, multiple=True)
        self.grid.setDragEnabled(True)
        self.grid.setDefaultDropAction(Qt.MoveAction)
        self.grid.setDragDropMode(QAbstractItemView.DragOnly)
        self.grid.doubleClicked.connect(self.preview)
        self.grid.backRequested.connect(self.finished.emit)
        self.targets = ImageGrid(pane.tasks, size=80)
        self.targets.setFixedWidth(132)
        self.targets.clicked.connect(self.switch)
        body = QHBoxLayout()
        body.addWidget(self.targets)
        body.addWidget(self.grid, 1)
        layout.addLayout(body, 1)
        self.suggest = button(t("faces.propose"), self.propose)
        self.candidates = ThemedComboBox()
        self.candidates.currentIndexChanged.connect(self.pick_batch)
        self.commit = button(t("faces.apply_proposal"), self.apply_proposal, True)
        self.commit.setToolTip(t("faces.apply_hint"))
        self.adjust = button(t("faces.adjust_batch"), self.adjust_batch)
        self.preview_bar = row(self.candidates, self.adjust, self.commit)
        layout.addWidget(self.preview_bar)
        self.threshold = QSlider(Qt.Horizontal)
        self.threshold.setRange(1, 100)
        self.threshold.setValue(86)
        self.threshold.setAccessibleName(t("faces.split_similar"))
        self.threshold.setToolTip(t("faces.split_similar"))
        self.threshold.setEnabled(False)
        self.percent = label("86%")
        self.percent.setMinimumWidth(self.percent.fontMetrics().horizontalAdvance("100%"))
        self.threshold.valueChanged.connect(self.apply_threshold)
        self.clear = button(t("faces.deselect"), self.reset_selection)
        layout.addWidget(row(self.suggest, self.threshold, self.percent, self.clear))
        self.count = label()
        self.count.setWordWrap(True)
        self.confirm = button("＋ " + t("faces.split"), self.save, True)
        self.move = button(t("faces.move_to"), self.choose_target)
        layout.addWidget(row(self.count, None, self.move, self.confirm))
        for widget in (self.targets.viewport(), self.confirm):
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)
        self.grid.selectionModel().selectionChanged.connect(self.update_count)
        self.grid.undoRequested.connect(self.revert)
        # Don't reorder the grid between the two clicks of a double click.
        self.reference_timer = QTimer(self)
        self.reference_timer.setSingleShot(True)
        self.reference_timer.timeout.connect(self.select_similar)
        self.grid.clicked.connect(self.schedule_reference)
        self.grid.selectionModel().selectionChanged.connect(self.reference_timer.stop)
        for key, callback in (("Ctrl+Z", self.revert), ("Esc", self.finished.emit)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.load(group)
        pane.faces_changed.connect(self.sync)
        pane.face_load_failed.connect(self.finished.emit)

    def populate(self, scores):
        self.scores = scores
        items = []
        labels = {fid: i for i, batch in enumerate(self.batches, 1) for fid in batch}
        for path, face in self.choices:
            score = f"  {scores[face.id]:.0%}" if face.id in scores else ""
            caption = t("faces.reference") if face.id == self.anchor else f"#{face.id}{score}"
            if labels:
                caption = f"[{labels[face.id]}] {caption}"
            # A photo with multiple detections must keep distinguishable thumbnails.
            wide = not self.full.isChecked() or len(self.albums.faces[path]) > 1
            items.append((caption, (path, face.box, True) if wide else path))
        self.grid.images.replace(items)
        self.update_count()

    def selected(self):
        return {self.choices[index.row()][1].id for index in self.grid.selectedIndexes()}

    def update_count(self):
        count = sum(r.height() for r in self.grid.selectionModel().selection())
        self.count.setText(f"{t('faces.selected_count', count=count)} / {len(self.choices)}")
        self.confirm.setEnabled(0 < count < len(self.choices) and self.job is None)
        self.clear.setEnabled(bool(count or self.anchor or self.batches) and self.job is None)
        self.move.setEnabled(count > 0 and len(self.groups) > 1 and self.job is None)
        self.suggest.setEnabled(len(self.choices) > 1 and self.job is None)
        index = self.candidates.currentIndex()
        changed = 0 <= index < len(self.batches) and self.selected() != self.batches[index]
        self.adjust.setEnabled(changed and 0 < count < len(self.choices))
        self.commit.setEnabled(not changed and len(self.batches) > 1)
        self.undo.setEnabled(bool(self.history) and self.job is None)

    def reset_selection(self):
        self.grid.clearSelection()
        if self.anchor is not None or self.batches:
            self.batches = []
            self.preview_bar.hide()
            self.anchor = None
            self.distances = []
            self.threshold.setEnabled(False)
            self.populate({})

    def apply_threshold(self):
        value = self.threshold.value()
        self.percent.setText(f"{value}%")
        if not self.distances:
            return
        # The reference occupies row zero. The remaining scored rows are
        # sorted once, so dragging only changes one contiguous selection.
        last = bisect_right(self.distances, -value / 100)
        model = self.grid.images
        self.grid.selectionModel().setCurrentIndex(model.index(0), QItemSelectionModel.NoUpdate)
        self.grid.selectionModel().select(QItemSelection(model.index(0), model.index(last)),
                                          QItemSelectionModel.ClearAndSelect)

    def schedule_reference(self):
        if not self.batches and self.anchor is None and QApplication.keyboardModifiers() == Qt.NoModifier:
            self.reference_timer.start(QApplication.doubleClickInterval())

    def select_similar(self):
        if self.batches or QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return
        if self.anchor is not None or self.job is not None or len(self.grid.selectedIndexes()) != 1:
            return
        anchor, = self.selected()
        self.grid.setEnabled(False)
        self.full.setEnabled(False)

        def ready(scores):
            if self.job is not job:
                return
            self.job = None
            self.grid.setEnabled(True)
            self.full.setEnabled(True)
            if anchor not in scores or len(scores) < 2:
                self.update_count()
                self.count.setText(t("faces.no_vectors"))
                return
            self.anchor = anchor
            self.choices.sort(key=lambda pair: (pair[1].id != anchor, -scores.get(pair[1].id, -2)))
            self.distances = [-scores[f.id] for _, f in self.choices[1:] if f.id in scores]
            self.populate(scores)
            self.threshold.setEnabled(True)
            self.apply_threshold()
            self.grid.scrollToTop()

        self.job = job = self.pane.tasks.run(
            partial(face_groups.avatar_scores, self.pane.settings, self.albums, self.group, anchor),
            ready, lambda error: ready({}))
        self.update_count()


    def load(self, group):
        self.cancel_job()
        self.albums = albums = self.pane.face_groups
        self.group = group
        name = name_key(albums[group][0])
        self.groups = [group] + [g for g, (other, _) in albums.items()
                                if g != group and name and name_key(other) == name and albums.covers.get(g)]
        self.names = {g: albums[g][0] for g in self.groups}
        self.targets.images.replace([(f"#{g} · {len(albums[g][1])}", albums.covers[g][0])
                                     for g in self.groups])
        self.targets.select(0)
        self.targets.setVisible(len(self.groups) > 1)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setText(f"{t('faces.edit')} · {self.pane.face_title(group)}  #{group}")
        self.anchor = None
        self.distances = []
        self.batches = []
        self.threshold.setEnabled(False)
        self.preview_bar.hide()
        self.choices = [(p, f) for p in albums[group][1] for f in albums.faces.get(p, ()) if f.group == group]
        self.populate({})
        self.grid.scrollToTop()
        self.grid.setFocus()

    def sync(self):
        if self.albums is self.pane.face_groups:
            if any(g not in self.albums or self.albums[g][0] != name for g, name in self.names.items()):
                self.finished.emit()
            return
        group = self.pending
        self.pending = None
        if group not in getattr(self.pane.face_groups, "covers", {}):
            self.finished.emit()
            return
        self.setEnabled(True)
        self.load(group)

    def switch(self, index):
        if index.row() > 0:
            self.load(self.groups[index.row()])

    def preview(self, index):
        self.reference_timer.stop()
        path, face = self.choices[index.row()]
        title = f"{self.pane.face_title(self.group)}  #{face.id}"
        preview_photo(self, self.pane.tasks, title, path, [(face.box, title, self.group)])

    def change_view(self):
        selected = self.selected()
        self.populate(self.scores)
        self.select_ids(selected)

    def select_ids(self, ids):
        selection = QItemSelection()
        for i, (_, face) in enumerate(self.choices):
            if face.id in ids:
                index = self.grid.images.index(i)
                selection.select(index, index)
        self.grid.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)
        if selection:
            first = selection[0].topLeft()
            self.grid.selectionModel().setCurrentIndex(first, QItemSelectionModel.NoUpdate)
            self.grid.scrollTo(first, QAbstractItemView.PositionAtTop)

    def propose(self):
        self.reset_selection()
        self.grid.setEnabled(False)
        self.full.setEnabled(False)

        def ready(batches):
            if self.job is not job:
                return
            self.job = None
            self.grid.setEnabled(True)
            self.full.setEnabled(True)
            self.update_count()
            if len(batches) < 2:
                self.count.setText(t("faces.no_proposal" if batches else "faces.no_vectors"))
                return
            batches[0].update({f.id for _, f in self.choices}.difference(*batches))
            self.batches = batches
            self.show_batches()

        self.job = job = self.pane.tasks.run(
            partial(face_groups.avatar_candidates, self.pane.settings, self.albums, self.group),
            ready, lambda error: ready([]))
        self.update_count()

    def show_batches(self):
        self.batches = [batch for batch in self.batches if batch]
        order = {fid: i for i, batch in enumerate(self.batches) for fid in batch}
        self.choices.sort(key=lambda pair: order[pair[1].id])
        self.populate({})
        self.candidates.clear()
        for i, batch in enumerate(self.batches, 1):
            self.candidates.addItem(f"[{i}]  {len(batch)}")
        self.candidates.setCurrentIndex(1)
        self.update_count()
        self.preview_bar.show()

    def pick_batch(self, index):
        if index >= 0:
            self.select_ids(self.batches[index])
            self.update_count()

    def adjust_batch(self):
        index = self.candidates.currentIndex()
        chosen = self.selected()
        rest = self.batches[index] - chosen
        for batch in self.batches:
            batch.difference_update(chosen)
        self.batches[index] = chosen
        self.batches[0 if index else 1].update(rest)
        self.show_batches()

    def apply_proposal(self):
        self.save(batches=self.batches[1:])

    def choose_target(self):
        menu = QMenu(self)
        for group in self.groups[1:]:
            menu.addAction(f"{self.pane.face_title(group)}  #{group}", partial(self.save, group))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.move.mapToGlobal(self.move.rect().bottomLeft()))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop) and event.source() is self.grid:
            target = None
            if watched is self.targets.viewport():
                index = self.targets.indexAt(event.position().toPoint())
                if index.row() <= 0:
                    if event.type() == QEvent.DragEnter:
                        event.acceptProposedAction()
                    else:
                        event.ignore()
                    return True
                target = self.groups[index.row()]
            event.acceptProposedAction()
            if event.type() == QEvent.Drop:
                self.save(target)
            return True
        return super().eventFilter(watched, event)

    def save(self, target=None, *, batches=None):
        if not self.can_edit() or (target is not None and target not in self.groups[1:]):
            return
        if target is not None and (target not in self.albums or
                                   name_key(self.albums[target][0]) != name_key(self.albums[self.group][0])):
            return
        batches = batches or [self.selected()]
        try:
            if target is not None and len(batches[0]) == len(self.choices):
                undo = face_groups.merge(self.pane.settings, [self.group, target], target)
            else:
                undo = face_groups.distribute_faces(self.pane.settings, self.albums, self.group, batches, target)
        except Exception as error:
            self.pane.face_error(error)
            return
        self.history.append((self.group, undo))
        self.reload(target if isinstance(undo, face_groups.MergeUndo) else self.group)

    def can_edit(self):
        return (self.job is None and self.pending is None and self.pane.run_btn.isEnabled()
                and self.albums is self.pane.face_groups and self.group in self.albums)

    def revert(self):
        if not self.history or not self.can_edit():
            return
        source, undo = self.history[-1]
        try:
            if isinstance(undo, face_groups.MergeUndo):
                face_groups.undo_merge(self.pane.settings, undo)
            else:
                face_groups.undo_distribution(self.pane.settings, undo)
        except Exception as error:
            self.pane.face_error(error)
            return
        self.history.pop()
        self.reload(source)

    def reload(self, group):
        self.pending = group
        self.setEnabled(False)
        self.pane.last_merge = None
        if self.pane.avatar_parent is not None:
            self.pane.avatar_parent = group
        self.pane.load_faces(restored_target=group)

    def cancel_job(self):
        self.reference_timer.stop()
        if self.job is not None:
            self.job.cancel()
            self.job = None
        self.grid.setEnabled(True)
        self.full.setEnabled(True)

    def dispose(self):
        self.pane.faces_changed.disconnect(self.sync)
        self.pane.face_load_failed.disconnect(self.finished.emit)
        self.cancel_job()
        self.grid.images.replace([])
        self.targets.images.replace([])
        self.deleteLater()
