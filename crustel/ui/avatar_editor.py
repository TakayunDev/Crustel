# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Viewer workspace for reviewing and moving individual face detections."""
from bisect import bisect_right
from functools import partial

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QMimeData, QTimer, Qt, Signal
from PySide6.QtGui import QDrag, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QFrame, QHBoxLayout, QLineEdit, QSlider,
    QStackedWidget, QVBoxLayout, QWidget, QTreeWidget, QTreeWidgetItem, QHeaderView,
)

from shiboken6 import isValid

from crustel.ui.popup_menu import popup_menu
from crustel.analysis import avatar_matching, face_groups
from crustel.analysis.face_query import name_key
from crustel.core.i18n_manager import t
from crustel.ui.image_grid import ImageGrid, ImageList, Photo, decode
from crustel.ui.face_pages import FacePage, face_workspace
from crustel.ui.qt_support import ThemedComboBox, button, label, row


def preview_photo(parent, tasks, title, path, faces):
    dialog = FacePage(parent)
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

    def close(result):
        nonlocal closed
        closed = True
        if job is not None:
            job.cancel()

    dialog.present(close)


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


class AvatarMergePage(FacePage):
    """Choose the destination and the avatars which will be absorbed."""
    def __init__(self, editor, target, others, *, preselected=()):
        super().__init__(editor)
        self.target = target
        self.preselected = set(preselected)
        self.bulk = len(self.preselected) > 1
        self.target_was_selected = target in self.preselected
        self.groups = (target, *others)
        self.others = tuple(others)
        self.pane = pane = editor.pane
        albums = editor.albums
        self.cover_revision = 0
        self.cover_job = None
        self.destroyed.connect(lambda *_: self.cancel_cover())
        self.albums = albums
        self.setWindowTitle(t("faces.merge_avatars"))
        layout = QVBoxLayout(self)

        card = QFrame()
        card.setObjectName("avatarMergeTarget")
        card.setStyleSheet("QFrame#avatarMergeTarget { background: palette(base); "
                           "border: 2px solid palette(highlight); border-radius: 10px; }")
        target_layout = QHBoxLayout(card)
        target_layout.setContentsMargins(12, 10, 12, 10)
        target_layout.setSpacing(14)
        self.target_photo = label("…")
        self.target_photo.setFixedSize(108, 108)
        self.target_photo.setAlignment(Qt.AlignCenter)
        self.target_photo.setAccessibleName(t("faces.merge_keep_avatar"))
        target_layout.addWidget(self.target_photo, 0, Qt.AlignTop)

        details = QVBoxLayout()
        details.setSpacing(5)
        details.addWidget(label(t("faces.merge_keep_avatar"), muted=True))
        self.destination = label(f"{pane.avatar_title(target)}  #{target}", heading=True)
        self.destination.setWordWrap(True)
        self.target_photo.setToolTip(self.destination.text())
        details.addWidget(self.destination)
        self.target_selector = ThemedComboBox()
        self.target_selector.setAccessibleName(t("faces.merge_keep_avatar"))
        for group in self.groups:
            self.target_selector.addItem(f"{pane.avatar_title(group)}  #{group}", group)
        self.target_selector.setCurrentIndex(self.target_selector.findData(target))
        details.addWidget(row(self.target_selector, None))
        self.summary = label()
        self.summary.setWordWrap(True)
        details.addWidget(self.summary)
        self.confirm = button(t("faces.merge_into_avatar"), self.accept, True)
        self.confirm.setMinimumHeight(40)
        self.confirm.setEnabled(False)
        self.confirm.setToolTip("Ctrl+Enter")
        self.cancel = button(t("common.cancel"), self.reject)
        details.addWidget(row(self.confirm, self.cancel, None))
        target_layout.addLayout(details, 1)
        layout.addWidget(card)

        layout.addWidget(label(t("faces.merge_source_avatars"), heading=True))
        hint = label(t("faces.merge_avatar_hint"), muted=True)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.grid = ImageGrid(pane.tasks, size=128, multiple=True)
        self.grid.setObjectName("avatarMergeSources")
        self.grid.setAccessibleName(t("faces.merge_source_avatars"))
        self.grid.setSelectionMode(QAbstractItemView.MultiSelection)
        self.grid.setMinimumHeight(180)
        layout.addWidget(self.grid, 1)
        self.grid.selectionModel().selectionChanged.connect(self.update_summary)
        self.target_selector.currentIndexChanged.connect(self.change_target)
        self.change_target()
        for i, group in enumerate(self.others):
            if group in self.preselected:
                self.grid.selectionModel().select(self.grid.images.index(i), QItemSelectionModel.Select)
        self.update_summary()
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self.confirm.click)

    def change_target(self, *_):
        target = self.target_selector.currentData()
        if target not in self.groups:
            return
        chosen = set(self.selected_groups())
        if self.bulk and target != self.target:
            if self.target_was_selected:
                chosen.add(self.target)
            self.target_was_selected = target in chosen
        chosen.discard(target)
        self.grid.clearSelection()
        self.target = target
        self.others = tuple(g for g in self.groups if g != target)
        pane, albums = self.pane, self.albums
        self.destination.setText(f"{pane.avatar_title(target)}  #{target}")
        self.target_photo.setToolTip(self.destination.text())
        self.grid.images.replace([
            (f"{pane.avatar_title(g)}  #{g} · {len(albums[g][1]):,}", albums.covers[g][0])
            for g in self.others
        ])
        for i, group in enumerate(self.others):
            if group in chosen:
                self.grid.selectionModel().select(self.grid.images.index(i), QItemSelectionModel.Select)
        self.update_summary()
        self.load_cover()

    def load_cover(self):
        from crustel.ui.face_covers import representative
        self.cancel_cover()
        revision = self.cover_revision
        self.target_photo.setText("…")
        pane = self.pane
        cover = representative(pane.settings, self.albums, self.target)

        def loaded(image):
            if not isValid(self.target_photo) or revision != self.cover_revision:
                return
            if image is not None and not image.isNull():
                pixmap = QPixmap.fromImage(image).scaled(
                    self.target_photo.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.target_photo.setPixmap(pixmap)
            else:
                self.target_photo.setText("?")

        self.cover_job = pane.tasks.run(partial(decode, cover, 216), loaded, lambda error: loaded(None),
                                       executor=pane.tasks.thumbnails)

    def cancel_cover(self):
        self.cover_revision += 1
        if self.cover_job is not None:
            self.cover_job.cancel()
            self.cover_job = None

    def selected_groups(self):
        return [self.others[index.row()] for index in self.grid.selectedIndexes()]

    def update_summary(self):
        chosen = self.selected_groups()
        albums = self.albums
        if self.target not in albums or any(group not in albums for group in chosen):
            self.confirm.setEnabled(False)
            return
        paths = set(albums[self.target][1])
        before = len(paths)
        for group in chosen:
            paths.update(albums[group][1])
        count = t("faces.selected_count", count=len(chosen))
        result = t("faces.merge_photo_count", count=before)
        if chosen:
            result += f" → {len(paths):,}"
        self.summary.setText(f"{count}  ·  {result}")
        self.confirm.setEnabled(bool(chosen))


class AvatarTargetReview(FacePage):
    """Choose individual unsorted detections whose best match is this avatar."""

    def __init__(self, editor, source, target, candidates):
        super().__init__(editor)
        self.pane = editor.pane
        self.target = target
        albums = editor.albums
        self.faces = {f.id: (path, f) for path in albums[source][1]
                      for f in albums.faces.get(path, ()) if f.group == source}
        self.candidates = sorted((c for c in candidates if c.target == target),
                                 key=lambda c: (not c.automatic, -c.score))
        title = f"{self.pane.avatar_title(target)}  #{target}"
        self.setWindowTitle(f"{t('faces.for_avatar')} · {title}")
        self.resize(850, 720)
        layout = QVBoxLayout(self)
        layout.addWidget(label(f"{self.pane.avatar_title(source)}  →  {title}", heading=True))
        samples = [(path, f) for path in albums[target][1] for f in albums.faces.get(path, ())
                   if f.group == target]
        samples.sort(key=lambda pair: pair[1].id != albums.pins.get(target))
        self.samples = samples[:4]
        self.references = ImageGrid(self.pane.tasks, size=88)
        self.references.fit_width = False
        self.references.setFixedHeight(150)
        self.references.images.replace([(t("faces.reference"), (path, face.box, True))
                                        for path, face in self.samples])
        self.references.doubleClicked.connect(lambda index: self.open_photo(*self.samples[index.row()]))
        layout.addWidget(self.references)
        auto = sum(c.automatic for c in self.candidates)
        review = len(self.candidates) - auto
        self.include_review = QCheckBox(f"{t('faces.include_review')} ({review})")
        self.include_review.setEnabled(bool(review))
        self.include_review.setChecked(not auto and bool(review))
        self.include_review.toggled.connect(self.refresh)
        layout.addWidget(row(label(f"{t('faces.suggest_auto')} ({auto})"), self.include_review, None,
                             button(t("faces.select_auto"), self.select_auto),
                             button(t("faces.clear_all"), self.clear_selection)))
        self.preview = SelectionGrid(self.pane.tasks, size=138, multiple=True)
        self.preview.setSelectionMode(QAbstractItemView.MultiSelection)
        self.preview.setDragEnabled(False)
        self.preview.doubleClicked.connect(
            lambda index: self.open_photo(*self.faces[self.visible[index.row()].face_id]))
        layout.addWidget(self.preview, 1)
        self.count = label()
        self.confirm = button(t("faces.move_checked"), self.accept, True)
        layout.addWidget(row(self.count, None, button(t("common.cancel"), self.reject), self.confirm))
        self.visible = []
        self.preview.selectionModel().selectionChanged.connect(self.update_count)
        self.refresh()

    def open_photo(self, path, face):
        title = f"{self.pane.avatar_title(face.group)}  #{face.id}"
        preview_photo(self, self.pane.tasks, title, path, [(face.box, title, face.group)])

    def refresh(self):
        keep = self.selected().get(self.target, set())
        self.visible = [c for c in self.candidates if c.automatic or self.include_review.isChecked()]
        items = []
        for c in self.visible:
            path, face = self.faces[c.face_id]
            kind = t("faces.suggest_auto" if c.automatic else "faces.suggest_review")
            items.append((f"{kind}  {c.score:.1%}\n#{face.id}", (path, face.box, True)))
        self.preview.images.replace(items)
        self.select_ids(keep)

    def select_ids(self, ids):
        selection = QItemSelection()
        for i, c in enumerate(self.visible):
            if c.face_id in ids:
                index = self.preview.images.index(i)
                selection.select(index, index)
        self.preview.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)
        self.update_count()

    def select_auto(self):
        self.select_ids({c.face_id for c in self.visible if c.automatic})

    def clear_selection(self):
        self.preview.clearSelection()

    def update_count(self):
        count = len(self.preview.selectedIndexes())
        self.count.setText(t("faces.selected_count", count=count) if self.visible else t("common.no_result"))
        self.confirm.setEnabled(count > 0)

    def selected(self):
        ids = {self.visible[i.row()].face_id for i in self.preview.selectedIndexes()}
        return {self.target: ids} if ids else {}

    def dispose(self):
        self.references.images.replace([])
        self.preview.images.replace([])
        self.deleteLater()


class AvatarReview(FacePage):
    """Review individual detections before one reversible multi-target move."""

    def __init__(self, editor, source, candidates):
        super().__init__(editor)
        self.setWindowTitle(t("faces.reassign"))
        self.resize(700, 640)
        self.pane = editor.pane
        self.albums = editor.albums
        self.source = source
        self.faces = {f.id: (path, f) for path in self.albums[source][1]
                      for f in self.albums.faces.get(path, ()) if f.group == source}
        layout = QVBoxLayout(self)
        layout.addWidget(label(f"{self.pane.avatar_title(source)}  #{source}", heading=True))
        auto = sum(c.automatic for c in candidates)
        layout.addWidget(label(t("faces.reassign_summary", auto=auto, review=len(candidates)-auto,
                                 skipped=len(self.faces)-len(candidates))))
        self.preview = ImageGrid(self.pane.tasks, size=128)
        self.preview.setFixedHeight(192)
        self.preview.doubleClicked.connect(self.open_photo)
        layout.addWidget(self.preview)
        layout.addWidget(row(button(t("faces.select_auto"), lambda: self.check("auto")),
                             button(t("faces.select_all"), lambda: self.check("all")),
                             button(t("faces.clear_all"), lambda: self.check("none")), None))
        self.listing = QTreeWidget()
        self.listing.setRootIsDecorated(False)
        self.listing.setUniformRowHeights(True)
        self.listing.setHeaderLabels([t("faces.suggest_kind"), "ID", t("faces.move_to"),
                                      t("faces.suggest_score"), t("faces.gap")])
        self.listing.header().setStretchLastSection(False)
        for column in range(5):
            self.listing.header().setSectionResizeMode(column, QHeaderView.Stretch if column == 2
                                                      else QHeaderView.ResizeToContents)
        layout.addWidget(self.listing)
        self.count = label()
        self.confirm = button(t("faces.move_checked"), self.accept, True)
        layout.addWidget(row(self.count, None, button(t("common.cancel"), self.reject), self.confirm))
        self.rows = []
        by_id = {c.face_id: c for c in candidates}
        for fid in [*by_id, *(i for i in self.faces if i not in by_id)]:
            c = by_id.get(fid)
            if c:
                text = t("faces.suggest_auto" if c.automatic else "faces.suggest_review")
                target = f"{self.pane.avatar_title(c.target)}  #{c.target}"
                item = QTreeWidgetItem([text, f"#{fid}", target, f"{c.score:.1%}", f"{c.gap:.1%}"])
                item.setCheckState(0, Qt.Checked if c.automatic else Qt.Unchecked)
                self.rows.append((item, c))
            else:
                item = QTreeWidgetItem([t("faces.unmatched"), f"#{fid}", "—"])
            item.setData(0, Qt.UserRole, fid)
            self.listing.addTopLevelItem(item)
        self.by_id = by_id
        self.listing.currentItemChanged.connect(self.show_pair)
        self.listing.itemChanged.connect(self.update_count)
        self.listing.setCurrentItem(self.listing.topLevelItem(0))
        self.update_count()

    def dispose(self):
        self.preview.images.replace([])
        self.deleteLater()

    def show_pair(self, item, previous):
        if item is None:
            return
        fid = item.data(0, Qt.UserRole)
        path, face = self.faces[fid]
        self.originals = [(path, face.box)]
        items = [(f"#{fid}", (path, face.box, True))]
        candidate = self.by_id.get(fid)
        if candidate:
            group = candidate.target
            covers = self.albums.covers[group]
            pin = self.albums.pins.get(group)
            if pin:
                covers = [(p, f.box) for p in self.albums[group][1] for f in self.albums.faces[p]
                          if f.id == pin] or covers
            path, box = covers[0]
            self.originals.append((path, box))
            items.append((self.pane.avatar_title(group), (path, box, True)))
        self.preview.images.replace(items)

    def open_photo(self, index):
        path, box = self.originals[index.row()]
        title = index.data()
        preview_photo(self, self.pane.tasks, title, path, [(box, title, self.source)])

    def check(self, mode):
        self.listing.blockSignals(True)
        for item, c in self.rows:
            selected = mode == "all" or (mode == "auto" and c.automatic)
            item.setCheckState(0, Qt.Checked if selected else Qt.Unchecked)
        self.listing.blockSignals(False)
        self.update_count()

    def selected(self):
        batches = {}
        for item, c in self.rows:
            if item.checkState(0) == Qt.Checked:
                batches.setdefault(c.target, set()).add(c.face_id)
        return batches

    def update_count(self):
        count = sum(map(len, self.selected().values()))
        self.count.setText(t("faces.selected_count", count=count))
        self.confirm.setEnabled(count > 0)


class AvatarEditor(QWidget):
    finished = Signal()
    groupChanged = Signal(int)

    def __init__(self, pane, group, *, embedded=False, rename_avatar=None):
        super().__init__()
        self.pane = pane
        self.rename_avatar_callback = rename_avatar or pane.save_avatar_name
        self.embedded = embedded
        self.merge_page = None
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
        layout = face_workspace(self, layout)
        if embedded:
            layout.setSpacing(4)
        self.title = label()
        self.title.setMinimumWidth(0)
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.PlainText)
        self.title.setCursor(Qt.IBeamCursor)
        self.title.setToolTip(t("faces.avatar_name") + " (F2)")
        self.name_field = QLineEdit()
        self.name_field.setPlaceholderText(t("faces.avatar_name"))
        self.name_field.setToolTip(t("faces.avatar_name_hint"))
        self.name_field.hide()
        self.name_field.editingFinished.connect(self.finish_name)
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
        self.selector = ThemedComboBox() if embedded else None
        if embedded:
            self.selector.setAccessibleName(t("faces.manage_avatars"))
            self.selector.activated.connect(lambda i: self.follow_selection(self.selector.itemData(i)))
            modes.hide()
        layout.addWidget(row(*([self.selector] if embedded else []), self.title, self.name_field,
                             modes, self.full, self.undo, self.redo))
        workspace = layout
        if embedded:
            self.content_stack = QStackedWidget()
            self.edit_content = QWidget()
            self.content_stack.addWidget(self.edit_content)
            workspace.addWidget(self.content_stack, 1)
            layout = QVBoxLayout(self.edit_content)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(4)
        self.hint = label(t("faces.edit_hint"), muted=True)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.grid = SelectionGrid(pane.tasks, size=112 if embedded else 144, multiple=True)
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
        self.merge = button(t("faces.merge_avatars"), self.merge_avatars)
        for tab in (self.manual, self.suggest, self.merge) if embedded else (self.manual, self.suggest):
            tab.setCheckable(True)
            tab.setAutoExclusive(True)
        self.manual.setChecked(True)
        self.clear = button(t("faces.deselect"), self.reset_selection)
        self.coverage = label(muted=True)
        self.rename_avatar = button(t("faces.avatar_name"), self.edit_name)
        self.for_avatar = button(t("faces.for_avatar"), lambda: self.review_unsorted(self.group))
        self.reassign = button(t("faces.reassign"), self.review_unsorted)
        self.rename_avatar.setToolTip(t("faces.avatar_name") + " (F2)")
        if embedded:
            self.mode_bar = row(self.manual, self.suggest, self.merge, None)
            self.mode_bar.setObjectName("avatarModeBar")
            self.mode_bar.layout().setContentsMargins(10, 0, 10, 0)
            self.mode_bar.layout().setSpacing(12)
            workspace.insertWidget(0, self.mode_bar)
            layout.addWidget(row(self.coverage, None, self.for_avatar, self.reassign))
        else:
            layout.addWidget(row(self.manual, self.suggest, self.merge, self.coverage, None, self.for_avatar, self.reassign))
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
        self.unclassify = button(t("faces.unclassify_avatar"), self.unclassify_selected)
        self.unclassify.setToolTip(t("faces.unclassify_avatar_hint"))
        self.unclassify.setObjectName("unclassifyAvatar")
        layout.addWidget(row(self.count, self.clear, None, self.rename_avatar, self.unclassify, self.move, self.confirm))
        self.face_viewport = None if embedded else pane.face_strip.viewport()
        drops = [self.targets.viewport(), self.confirm]
        if self.face_viewport is not None:
            self.previous_drops = self.face_viewport.acceptDrops()
            drops.append(self.face_viewport)
        for widget in drops:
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
        for key, callback in (("Ctrl+Z", self.revert), ("Ctrl+Y", self.redo_edit), ("Esc", self.escape)):
            shortcut = QShortcut(QKeySequence(key), self.face_pages.widget(0))
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.title.installEventFilter(self)
        self.name_field.installEventFilter(self)
        self.load(group)
        pane.faces_changed.connect(self.sync)
        if not embedded:
            pane.avatar_selected.connect(self.follow_selection)
        pane.face_load_failed.connect(self.finished.emit)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F2 and not event.modifiers():
            if not event.isAutoRepeat():
                self.rename_avatar.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def escape(self):
        if self.merge_page is not None:
            self.manual_mode()
        else:
            self.finished.emit()

    def edit_name(self):
        if self.merge_page is not None or not self.can_edit() or self.name_field.isVisible():
            return
        self.name_field.setText(self.pane.avatar_name(self.group))
        self.title.hide()
        self.name_field.show()
        self.name_field.setFocus()
        self.name_field.selectAll()

    def finish_name(self, *, cancel=False):
        if self.name_field.isHidden():
            return
        name = self.name_field.text().strip()
        self.name_field.hide()
        self.title.show()
        if not cancel:
            self.rename_avatar_callback(self.albums, self.group, name)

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
        self.unclassify.setEnabled(count > 0 and self.can_edit()
                                   and bool(name_key(self.albums[self.group][0]))
                                   and not avatar_matching.unsorted(self.pane.avatar_name(self.group)))
        self.suggest.setEnabled(len(self.choices) > 1 and self.job is None)
        index = self.candidates.currentIndex().row()
        changed = 0 <= index < len(self.batches) and self.selected() != self.batches[index]
        ready = self.job is None and not self.recalculate.isActive() and len(self.batches) > 1
        self.adjust.setEnabled(ready and changed and 0 < count < len(self.choices))
        self.commit.setEnabled(ready and not changed)
        self.undo.setEnabled(bool(self.history) and self.job is None)
        self.redo.setEnabled(bool(self.future) and self.job is None)
        can_review = self.job is None and not self.recalculate.isActive()
        self.merge.setEnabled(can_review and len(self.groups) > 1)
        self.reassign.setEnabled(can_review)
        self.for_avatar.setEnabled(can_review)

    def manual_mode(self):
        self.close_merge()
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
        self.unclassify.setVisible(self.embedded and not automatic)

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
        self.close_merge()
        self.finish_name(cancel=True)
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
        self.groupChanged.emit(group)
        if focus:
            self.grid.setFocus()

    def refresh_names(self):
        self.cancel_ranking()
        self.destination_scores = {}
        group = self.group
        self.aliases = {g: self.pane.avatar_name(g) for g in self.groups}
        if self.selector is not None:
            self.selector.clear()
            for g in sorted(self.groups, key=lambda g: (self.pane.has_custom_avatar_name(g), g)):
                self.selector.addItem(f"{self.aliases[g] or self.pane.face_title(g)}  #{g}", g)
            self.selector.setCurrentIndex(self.selector.findData(group))
            self.selector.setVisible(len(self.groups) > 1)
        self.unsorted = next((g for g in self.groups if avatar_matching.unsorted(self.aliases[g])), None)
        # A person may still have one original group without an avatar name.
        unnamed = [g for g, alias in self.aliases.items() if not alias.strip()]
        self.candidate_source = self.unsorted
        if self.unsorted is None and len(unnamed) == 1:
            self.candidate_source = unnamed[0]
        self.for_avatar.setVisible(self.candidate_source is not None and self.candidate_source != group
                                   and not avatar_matching.unsorted(self.aliases[group]))
        self.for_avatar.setToolTip(f"{self.pane.avatar_title(group)}  #{group}")
        self.reassign.setVisible(self.unsorted is not None and any(
            not avatar_matching.unsorted(alias) for alias in self.aliases.values()))
        self.destinations.sort(key=self.pane.has_custom_avatar_name)
        self.update_targets()
        if len(self.destinations) > 1:
            def ready(scores):
                if self.rank_job is job:
                    self.rank_job = None
                    self.destination_scores = scores

            self.rank_job = job = self.pane.tasks.run(
                partial(face_groups.avatar_destination_scores, self.pane.settings, self.albums, group),
                ready, lambda error: ready({}))
        self.title.setText(f"✎  {self.pane.avatar_title(group)}  #{group}  ·  "
                           f"{len(self.albums[group][1]):,} {t('worker.unit')}")

    def cancel_ranking(self):
        job = getattr(self, "rank_job", None)
        self.rank_job = None
        if job is not None:
            job.cancel()

    def update_targets(self):
        self.targets.images.replace([(f"{self.aliases[g]} #{g} · {len(self.albums[g][1])}".strip(),
                                      self.albums.covers[g][0]) for g in self.destinations])

    def sync(self):
        if self.albums is self.pane.face_groups:
            if any(g not in self.albums or self.albums[g][0] != name for g, name in self.names.items()):
                self.finished.emit()
            elif any(self.pane.avatar_name(g) != alias for g, alias in self.aliases.items()):
                if self.merge_page is not None:
                    self.manual_mode()
                self.future.clear()
                self.redo.setEnabled(False)
                self.refresh_names()
                self.update_count()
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
            # Freeze the order for the entire drag, including when ranking finishes late.
            rows = [self.destination_scores[f] for f in self.selected() if f in self.destination_scores]

            def priority(group):
                scores = [row[group] for row in rows if group in row]
                return (self.pane.has_custom_avatar_name(group), avatar_matching.unsorted(self.aliases[group]),
                        -sum(scores) / len(scores) if scores else float("inf"))

            order = sorted(self.groups[1:], key=priority)
            if order != self.destinations:
                self.destinations = order
                self.update_targets()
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
        self.close_merge()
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

    def review_unsorted(self, target=None):
        source = self.unsorted if target is None else self.candidate_source
        if not self.can_edit() or source is None or source == target:
            return
        albums = self.albums
        self.reference_timer.stop()
        self.setEnabled(False)

        def ready(result):
            if self.job is not job:
                return
            self.job = None
            self.setEnabled(True)
            if isinstance(result, Exception):
                self.pane.face_error(result)
                return
            current_source = self.unsorted if target is None else self.candidate_source
            if not self.can_edit() or albums is not self.albums or source != current_source:
                return
            if target is not None and target != self.group:
                return
            dialog = (AvatarReview(self, source, result) if target is None else
                      AvatarTargetReview(self, source, target, result))

            def apply_moves(result):
                try:
                    if not result or not self.can_edit() or self.albums is not albums:
                        return
                    moves = dialog.selected()
                    if not moves:
                        return
                    undo = face_groups.distribute_faces(self.pane.settings, albums, source, moves.values(),
                                                         destinations=moves.keys())
                    remaining = len(dialog.faces) - len(undo.moved)
                    after = target if target is not None else (source if remaining else undo.targets[0])
                    self.record_edit(source, undo, after)
                except Exception as error:
                    self.pane.face_error(error)
                finally:
                    dialog.dispose()

            dialog.present(apply_moves)

        self.job = job = self.pane.tasks.run(
            partial(face_groups.suggest_avatars, self.pane.settings, albums, source), ready, ready)

    def close_merge(self):
        page = self.merge_page
        if page is None:
            return
        self.merge_page = None
        page.cancel_cover()
        page.grid.images.replace([])
        self.content_stack.setCurrentWidget(self.edit_content)
        self.content_stack.removeWidget(page)
        page.hide()
        page.deleteLater()
        self.selector.setVisible(len(self.groups) > 1)
        self.title.show()
        self.full.show()
        self.manual.setChecked(True)

    def merge_avatars(self, *, preselected=()):
        if self.merge_page is not None:
            return
        if not self.can_edit() or len(self.groups) < 2:
            if self.embedded:
                self.manual.setChecked(True)
            return
        initial, albums = self.group, self.albums
        page = AvatarMergePage(self, initial, self.groups[1:], preselected=preselected)

        def finish(result):
            chosen, target = page.selected_groups(), page.target
            if self.embedded:
                if self.merge_page is not page:
                    return
                self.manual_mode()
            else:
                page.cancel_cover()
                page.grid.images.replace([])
            if (not result or not chosen or not self.can_edit() or self.albums is not albums
                    or self.group != initial or target not in self.groups or target not in albums
                    or target in chosen or not set(chosen).issubset(self.groups)
                    or any(g not in albums or name_key(albums[g][0]) != name_key(albums[target][0])
                           for g in chosen)):
                return
            try:
                undo = face_groups.merge(self.pane.settings, [target, *chosen], target)
            except Exception as error:
                self.pane.face_error(error)
                return
            self.record_edit(initial, undo, target)

        if self.embedded:
            self.finish_name(cancel=True)
            self.cancel_job()
            self.merge_page = page
            self.merge.setChecked(True)
            self.selector.hide()
            self.title.hide()
            self.full.hide()
            page.setWindowFlags(Qt.Widget)
            page.layout().setContentsMargins(0, 0, 0, 0)
            self.content_stack.addWidget(page)
            self.content_stack.setCurrentWidget(page)
            page.finished.connect(finish)
            page.target_selector.setFocus()
        else:
            page.present(finish)

    def unclassify_selected(self):
        if not self.can_edit() or not self.manual.isChecked():
            return
        chosen = self.selected()
        if not chosen:
            return
        try:
            undo = face_groups.unclassify_avatar_faces(self.pane.settings, self.albums, self.group, chosen)
        except Exception as error:
            self.pane.face_error(error)
            return
        after = undo.targets[0] if len(chosen) == len(self.choices) else self.group
        self.record_edit(self.group, undo, after)

    def choose_target(self):
        menu = popup_menu(self)
        for group in self.groups[1:]:
            menu.addAction(f"{self.pane.avatar_title(group)}  #{group}", partial(self.save, group))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.move.mapToGlobal(self.move.rect().bottomLeft()))

    def eventFilter(self, watched, event):
        if watched is self.title and event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self.edit_name()
            return True
        if watched is self.name_field and event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress):
            if event.key() == Qt.Key_Escape:
                event.accept()
                if event.type() == QEvent.KeyPress:
                    self.finish_name(cancel=True)
                    self.grid.setFocus()
                return True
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
        self.close_merge()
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
        self.setEnabled(True)
        self.grid.setEnabled(True)
        self.full.setEnabled(True)

    def dispose(self):
        self.close_merge()
        self.cancel_ranking()
        self.hide_targets()
        if self.face_viewport is not None:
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
