# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Viewer workspace for reviewing and moving individual face detections."""
from bisect import bisect_right
from functools import partial

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QMimeData, QTimer, Qt, Signal
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QDialog, QMenu, QSlider, QVBoxLayout, QWidget,
)

from crustel.analysis import face_groups
from crustel.analysis.face_query import name_key
from crustel.core.i18n_manager import t
from crustel.ui.image_grid import ImageGrid, ImageList, Photo, decode
from crustel.ui.qt_support import button, label, row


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


class SelectionList(ImageList):
    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemIsDragEnabled if index.isValid() else flags

    def supportedDragActions(self):
        return Qt.MoveAction


class SelectionGrid(ImageGrid):
    model_class = SelectionList
    undoRequested = Signal()
    redoRequested = Signal()
    dragStarted = Signal()
    dragFinished = Signal()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Redo) or (event.key() == Qt.Key_Y and event.modifiers() == Qt.ControlModifier):
            self.redoRequested.emit()
            return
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
        self.dragStarted.emit()
        drag = QDrag(self)
        data = QMimeData()
        data.setData("application/x-crustel-avatar-faces", b"1")
        drag.setMimeData(data)
        try:
            drag.exec(Qt.MoveAction)
        finally:
            self.dragFinished.emit()
            drag.deleteLater()


class AvatarEditor(QWidget):
    finished = Signal()

    def __init__(self, pane, group):
        super().__init__()
        self.pane = pane
        self.job = None
        self.history = []
        self.future = []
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
        self.redo = button("↷  Ctrl+Y", self.redo_edit)
        self.redo.setToolTip(t("faces.redo"))
        self.redo.setAccessibleName(t("faces.redo"))
        self.redo.setEnabled(False)
        self.full = QCheckBox(t("faces.full_photo"))
        self.full.toggled.connect(self.change_view)
        self.photos = button(t("faces.photos"), self.finished.emit)
        editing = button(t("faces.edit"), lambda: None)
        editing.setCheckable(True)
        editing.setAutoExclusive(True)
        editing.setChecked(True)
        modes = row(self.photos, editing)
        modes.layout().setSpacing(2)
        layout.addWidget(row(self.title, modes, self.full, self.undo, self.redo))
        self.hint = label(t("faces.edit_hint"), muted=True)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.grid = SelectionGrid(pane.tasks, size=144, multiple=True)
        self.grid.setDragEnabled(True)
        self.grid.setDefaultDropAction(Qt.MoveAction)
        self.grid.setDragDropMode(QAbstractItemView.DragOnly)
        self.grid.doubleClicked.connect(self.preview)
        self.grid.backRequested.connect(self.finished.emit)
        layout.addWidget(self.grid, 1)
        self.targets = ImageGrid(pane.tasks, size=72)
        self.targets.setAccessibleName(t("faces.move_to"))
        self.targets.fit_width = False
        self.targets.setWrapping(False)
        self.targets.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.targets.setFixedHeight(self.targets.gridSize().height() + 24)
        self.targets.hide()
        layout.addWidget(self.targets)
        self.edge_scroll = QTimer(self)
        self.edge_scroll.setInterval(35)
        self.edge_scroll.timeout.connect(self.scroll_targets)
        self.grid.dragStarted.connect(self.show_targets)
        self.grid.dragFinished.connect(self.hide_targets)
        self.manual = button(t("faces.select_similar"), self.manual_mode)
        self.suggest = button(t("faces.auto_split"), self.propose)
        for tab in (self.manual, self.suggest):
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
        self.manual.setChecked(True)
        self.clear = button(t("faces.deselect"), self.reset_selection)
        self.coverage = label(muted=True)
        self.rename_avatar = button(t("faces.avatar_name"), lambda: pane.edit_avatar_name(self.group))
        self.rename_avatar.setToolTip(t("faces.avatar_name") + " (F2)")
        layout.addWidget(row(self.manual, self.suggest, self.coverage, None, self.rename_avatar, self.clear))
        self.prompt = label(t("faces.choose_reference"), muted=True)
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.reference = ImageGrid(pane.tasks, size=52)
        self.reference.setFixedSize(82, 108)
        self.reference.setFocusPolicy(Qt.NoFocus)
        self.reference.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.threshold = QSlider(Qt.Horizontal)
        self.threshold.setRange(1, 100)
        self.threshold.setValue(86)
        self.threshold.setAccessibleName(t("faces.minimum_similarity"))
        self.percent = label("86%")
        self.percent.setMinimumWidth(self.percent.fontMetrics().horizontalAdvance("100%"))
        self.threshold.valueChanged.connect(self.apply_threshold)
        self.similarity_bar = row(self.reference, label(t("faces.minimum_similarity")),
                                  label(t("faces.broad")), self.threshold, label(t("faces.strict")), self.percent)
        layout.addWidget(self.similarity_bar)
        self.detail = QSlider(Qt.Horizontal)
        self.detail.setRange(60, 98)
        self.detail.setValue(86)
        self.detail.setAccessibleName(t("faces.split_detail"))
        self.detail.valueChanged.connect(self.queue_proposal)
        self.recalculate = QTimer(self)
        self.recalculate.setSingleShot(True)
        self.recalculate.timeout.connect(self.calculate_proposal)
        self.detail_bar = row(label(t("faces.split_detail")), label(t("faces.fewer")), self.detail,
                              label(t("faces.more")))
        layout.addWidget(self.detail_bar)
        self.summary = label()
        self.summary.setWordWrap(True)
        self.candidates = ImageGrid(pane.tasks, size=64)
        self.candidates.fit_width = False
        self.candidates.setWrapping(False)
        self.candidates.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.candidates.setFixedHeight(self.candidates.gridSize().height() + 24)
        self.candidates.chosen.connect(self.pick_batch)
        layout.addWidget(self.candidates)
        self.commit = button("", self.apply_proposal, True)
        self.commit.setToolTip(t("faces.apply_hint"))
        self.adjust = button(t("faces.adjust_batch"), self.adjust_batch)
        self.preview_bar = row(self.summary, self.adjust, self.commit)
        layout.addWidget(self.preview_bar)
        self.count = label()
        self.count.setWordWrap(True)
        self.confirm = button("＋ " + t("faces.split"), self.save, True)
        self.move = button(t("faces.move_to"), self.choose_target)
        layout.addWidget(row(self.count, None, self.move, self.confirm))
        self.face_viewport = pane.face_strip.viewport()
        self.previous_drops = self.face_viewport.acceptDrops()
        for widget in (self.targets.viewport(), self.confirm, self.face_viewport):
            widget.setAcceptDrops(True)
            widget.installEventFilter(self)
        self.grid.selectionModel().selectionChanged.connect(self.update_count)
        self.grid.undoRequested.connect(self.revert)
        self.grid.redoRequested.connect(self.redo_edit)
        # Don't reorder the grid between the two clicks of a double click.
        self.reference_timer = QTimer(self)
        self.reference_timer.setSingleShot(True)
        self.reference_timer.timeout.connect(self.select_similar)
        self.grid.dragStarted.connect(self.reference_timer.stop)
        self.grid.clicked.connect(self.schedule_reference)
        self.grid.selectionModel().selectionChanged.connect(self.reference_timer.stop)
        for key, callback in (("Ctrl+Z", self.revert), ("Ctrl+Y", self.redo_edit), ("Esc", self.finished.emit)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.load(group)
        pane.faces_changed.connect(self.sync)
        pane.avatar_selected.connect(self.follow_selection)
        pane.face_load_failed.connect(self.finished.emit)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F2 and not event.modifiers():
            if not event.isAutoRepeat():
                self.rename_avatar.click()
            event.accept()
            return
        super().keyPressEvent(event)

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
        index = self.candidates.currentIndex().row()
        changed = 0 <= index < len(self.batches) and self.selected() != self.batches[index]
        ready = self.job is None and not self.recalculate.isActive() and len(self.batches) > 1
        self.adjust.setEnabled(ready and changed and 0 < count < len(self.choices))
        self.commit.setEnabled(ready and not changed)
        self.undo.setEnabled(bool(self.history) and self.job is None)
        self.redo.setEnabled(bool(self.future) and self.job is None)

    def manual_mode(self):
        self.cancel_job()
        self.manual.setChecked(True)
        self.reset_selection()

    def update_controls(self):
        automatic = self.suggest.isChecked()
        self.grid.setDragEnabled(not automatic)
        self.hint.setText(t("faces.apply_hint" if automatic else "faces.edit_hint"))
        self.prompt.setVisible(not automatic and self.anchor is None)
        self.similarity_bar.setVisible(not automatic and self.anchor is not None)
        self.detail_bar.setVisible(automatic)
        self.candidates.setVisible(automatic and bool(self.batches))
        self.preview_bar.setVisible(automatic and bool(self.batches))
        for widget in (self.move, self.confirm, self.clear):
            widget.setVisible(not automatic)

    def reset_selection(self):
        self.grid.clearSelection()
        if self.anchor is not None or self.batches:
            self.batches = []
            self.preview_bar.hide()
            self.anchor = None
            self.distances = []
            self.threshold.setEnabled(False)
            self.populate({})
        self.update_controls()
        self.update_count()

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
        if self.manual.isChecked() and self.anchor is None and QApplication.keyboardModifiers() == Qt.NoModifier:
            self.reference_timer.start(QApplication.doubleClickInterval())

    def select_similar(self):
        if self.suggest.isChecked() or QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return
        if self.anchor is not None or self.job is not None or len(self.grid.selectedIndexes()) != 1:
            return
        anchor, = self.selected()
        self.grid.setEnabled(False)
        self.full.setEnabled(False)

        def ready(result):
            if self.job is not job:
                return
            self.job = None
            self.grid.setEnabled(True)
            self.full.setEnabled(True)
            scores, count = result
            self.show_coverage(count)
            if anchor not in scores or len(scores) < 2:
                self.update_count()
                self.count.setText(t("faces.no_vectors"))
                return
            self.anchor = anchor
            self.choices.sort(key=lambda pair: (pair[1].id != anchor, -scores.get(pair[1].id, -2)))
            self.distances = [-scores[f.id] for _, f in self.choices[1:] if f.id in scores]
            self.populate(scores)
            path, face = self.choices[0]
            self.reference.images.replace([(t("faces.reference"), (path, face.box, True))])
            self.threshold.setEnabled(True)
            self.update_controls()
            self.apply_threshold()
            self.grid.scrollToTop()

        self.job = job = self.pane.tasks.run(
            partial(face_groups.avatar_scores, self.pane.settings, self.albums, self.group, anchor, with_count=True),
            ready, lambda error: ready(({}, 0)))
        self.update_count()

    def show_coverage(self, count):
        self.coverage.setText(t("faces.feature_count", count=count, total=len(self.choices)))

    def load(self, group, *, focus=True):
        self.coverage.clear()
        self.cancel_job()
        self.cached_vectors = None
        self.albums = albums = self.pane.face_groups
        self.group = group
        name = name_key(albums[group][0])
        self.groups = [group] + [g for g, (other, _) in albums.items()
                                if g != group and name and name_key(other) == name and albums.covers.get(g)]
        self.names = {g: albums[g][0] for g in self.groups}
        self.hide_targets()
        self.destinations = self.groups[1:]
        self.refresh_names()
        self.anchor = None
        self.distances = []
        self.batches = []
        self.threshold.setEnabled(False)
        self.preview_bar.hide()
        self.choices = [(p, f) for p in albums[group][1] for f in albums.faces.get(p, ()) if f.group == group]
        self.manual.setChecked(True)
        self.update_controls()
        self.populate({})
        self.grid.scrollToTop()
        if focus:
            self.grid.setFocus()

    def refresh_names(self):
        group = self.group
        self.aliases = {g: self.pane.avatar_name(g) for g in self.groups}
        self.targets.images.replace([(f"{self.aliases[g]} #{g} · {len(self.albums[g][1])}".strip(),
                                      self.albums.covers[g][0]) for g in self.destinations])
        self.title.setText(f"{self.pane.avatar_title(group)}  #{group}  ·  "
                           f"{len(self.albums[group][1]):,} {t('worker.unit')}")

    def sync(self):
        if self.albums is self.pane.face_groups:
            if any(g not in self.albums or self.albums[g][0] != name for g, name in self.names.items()):
                self.finished.emit()
            elif any(self.pane.avatar_name(g) != alias for g, alias in self.aliases.items()):
                self.future.clear()
                self.redo.setEnabled(False)
                self.refresh_names()
            return
        group = self.pending
        self.pending = None
        if group not in getattr(self.pane.face_groups, "covers", {}):
            self.finished.emit()
            return
        self.setEnabled(True)
        self.load(group)

    def follow_selection(self, group):
        if (self.pending is None and self.albums is self.pane.face_groups
                and group != self.group and group in self.groups):
            automatic = self.suggest.isChecked()
            self.load(group, focus=False)
            if automatic and len(self.choices) > 1:
                self.propose()

    def show_targets(self):
        if self.destinations:
            self.targets.show()
            self.layout().activate()
            self.targets.doItemsLayout()
            self.targets.horizontalScrollBar().setValue(0)

    def hide_targets(self):
        self.edge_scroll.stop()
        self.targets.clearSelection()
        self.targets.hide()

    def scroll_targets(self):
        bar = self.targets.horizontalScrollBar()
        bar.setValue(bar.value() + self.scroll_step)
        self.targets.clearSelection()

    def preview(self, index):
        self.reference_timer.stop()
        path, face = self.choices[index.row()]
        title = f"{self.pane.avatar_title(self.group)}  #{face.id}"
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

    def queue_proposal(self):
        self.cancel_job()
        # Keep the last completed preview visible while the slider is moving.
        self.recalculate.start(180)
        self.adjust.setEnabled(False)
        self.commit.setEnabled(False)

    def propose(self):
        self.cancel_job()
        self.suggest.setChecked(True)
        self.reset_selection()
        self.calculate_proposal()

    def calculate_proposal(self):
        def ready(result):
            if self.job is not job:
                return
            self.job = None
            self.cached_vectors, batches = result
            self.show_coverage(len(self.cached_vectors[0]) if self.cached_vectors else 0)
            if not batches:
                self.reset_selection()
                self.count.setText(t("faces.no_vectors"))
                return
            batches[0].update({f.id for _, f in self.choices}.difference(*batches))
            if self.batches == batches:
                self.update_count()
                return
            index = self.candidates.currentIndex().row() if self.batches else 1
            self.batches = batches
            self.show_batches(min(index, len(batches) - 1))

        self.job = job = self.pane.tasks.run(
            partial(face_groups.avatar_candidates, self.pane.settings, self.albums, self.group,
                    self.detail.value() / 100, self.cached_vectors),
            ready, lambda error: ready((None, [])))
        if not self.batches:
            self.update_count()
            self.count.setText("…")

    def show_batches(self, index=1):
        self.batches = [batch for batch in self.batches if batch]
        order = {fid: i for i, batch in enumerate(self.batches) for fid in batch}
        self.choices.sort(key=lambda pair: order[pair[1].id])
        self.populate({})
        items = []
        photos = [set() for _ in self.batches]
        for path, face in self.choices:
            i = order[face.id]
            photos[i].add(path)
            if i == len(items):
                items.append((path, face.box, True))
        self.candidates.images.replace([(f"[{i+1}]  {len(photos[i]):,} {t('worker.unit')}", item)
                                        for i, item in enumerate(items)])
        self.candidates.select(index)
        count = len(self.batches)
        before = len(self.groups)
        text = t("faces.split_preview", count=count)
        if self.albums[self.group][0].strip():
            text += "   ·   " + t("faces.person_total", before=before, after=before + count - 1)
        self.summary.setText(text)
        self.commit.setText(t("faces.confirm_split", count=count) if count > 1 else t("faces.no_proposal"))
        self.update_controls()
        self.update_count()

    def pick_batch(self, index):
        if index >= 0:
            self.select_ids(self.batches[index])
            self.update_count()

    def adjust_batch(self):
        index = self.candidates.currentIndex().row()
        chosen = self.selected()
        rest = self.batches[index] - chosen
        for batch in self.batches:
            batch.difference_update(chosen)
        self.batches[index] = chosen
        self.batches[0 if index else 1].update(rest)
        self.show_batches()

    def apply_proposal(self):
        if self.commit.isEnabled():
            self.save(batches=self.batches[1:])

    def choose_target(self):
        menu = QMenu(self)
        for group in self.groups[1:]:
            menu.addAction(f"{self.pane.avatar_title(group)}  #{group}", partial(self.save, group))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.move.mapToGlobal(self.move.rect().bottomLeft()))

    def eventFilter(self, watched, event):
        if watched is self.targets.viewport() and event.type() == QEvent.DragLeave:
            self.edge_scroll.stop()
            self.targets.clearSelection()
        if event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop) and event.source() is self.grid:
            target = None
            if watched is not self.confirm:
                strip = watched is self.face_viewport
                view = self.pane.face_strip if strip else self.targets
                groups = self.pane.face_keys if strip else self.destinations
                pos = event.position().toPoint()
                index = view.indexAt(pos)
                if not strip:
                    self.scroll_step = -12 if pos.x() < 24 else 12 if pos.x() > watched.width() - 24 else 0
                    if self.scroll_step and event.type() != QEvent.Drop:
                        if not self.edge_scroll.isActive():
                            self.edge_scroll.start()
                    else:
                        self.edge_scroll.stop()
                    if index.isValid():
                        view.selectionModel().select(index, QItemSelectionModel.ClearAndSelect)
                    else:
                        view.clearSelection()
                target = groups[index.row()] if index.isValid() else None
                if target not in self.groups[1:] or (strip and target in self.pane.people):
                    if event.type() == QEvent.DragEnter:
                        event.acceptProposedAction()
                    else:
                        event.ignore()
                    return True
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
        self.record_edit(self.group, undo, target if isinstance(undo, face_groups.MergeUndo) else self.group)

    def record_edit(self, source, undo, after):
        self.history.append((source, undo, after))
        self.future.clear()
        self.reload(after)

    def can_edit(self):
        return (self.job is None and self.pending is None and self.pane.run_btn.isEnabled()
                and self.albums is self.pane.face_groups and self.group in self.albums)

    def revert(self):
        if not self.history or not self.can_edit():
            return
        source, undo, _ = self.history[-1]
        try:
            if isinstance(undo, face_groups.MergeUndo):
                redo = face_groups.undo_merge(self.pane.settings, undo, capture_redo=True)
            else:
                redo = face_groups.undo_distribution(self.pane.settings, undo, capture_redo=True)
        except Exception as error:
            self.pane.face_error(error)
            return
        self.future.append((self.history.pop(), redo))
        self.reload(source)

    def redo_edit(self):
        if not self.future or not self.can_edit():
            return
        edit, redo = self.future[-1]
        _, undo, after = edit
        try:
            face_groups.redo_avatar_edit(self.pane.settings, undo, redo)
        except Exception as error:
            self.pane.face_error(error)
            return
        self.future.pop()
        self.history.append(edit)
        self.reload(after)

    def reload(self, group):
        self.pending = group
        self.setEnabled(False)
        self.pane.last_merge = None
        if self.pane.avatar_parent is not None:
            self.pane.avatar_parent = group
        self.pane.load_faces(restored_target=group)

    def cancel_job(self):
        self.recalculate.stop()
        self.reference_timer.stop()
        if self.job is not None:
            self.job.cancel()
            self.job = None
        self.grid.setEnabled(True)
        self.full.setEnabled(True)

    def dispose(self):
        self.hide_targets()
        self.face_viewport.removeEventFilter(self)
        self.face_viewport.setAcceptDrops(self.previous_drops)
        self.pane.avatar_selected.disconnect(self.follow_selection)
        self.pane.faces_changed.disconnect(self.sync)
        self.pane.face_load_failed.disconnect(self.finished.emit)
        self.cancel_job()
        self.grid.images.replace([])
        self.targets.images.replace([])
        self.reference.images.replace([])
        self.candidates.images.replace([])
        self.deleteLater()
