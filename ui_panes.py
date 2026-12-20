# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""PySide6 viewer and image details."""
from functools import partial
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QStringListModel, Qt, Signal
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QComboBox, QCompleter, QGroupBox, QLineEdit, QMenu, QSizePolicy,
    QStackedWidget, QTextBrowser, QVBoxLayout, QWidget,
)

import image_actions
from app_logic import scan_images_and_groups
from i18n_manager import t
from image_grid import ImageGrid, Photo, decode
from image_metadata import read_image_metadata
from image_tags import DISPLAY_LIMIT, matching_images
from qt_support import button, image_menu, invoke, label, row


class ViewerPane(QGroupBox):
    similar = Signal(object)

    def __init__(self, tasks):
        super().__init__()
        self.tasks = tasks
        self.all_image_files = []
        self.image_files = []
        self.groups = {}
        self._tag_index = {}
        self._visible_tags = []
        self._result_tags = ()
        self._search_result_badges = {}
        self.mode = "grid"
        self.folder = None
        self.current_idx = -1
        self.history = []
        self.forward = []
        self.scan_id = self.detail_id = 0
        self.photo_job = self.metadata_job = None
        self.callbacks = []
        self.back_btn = button("←", self.navigate_back)
        self.next_btn = button("→", self.navigate_forward)
        self.folders_btn = button("", self.show_folders)
        self.combo = QComboBox()
        self.combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo.setMinimumContentsLength(8)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.activated.connect(self._on_folder_filter_changed)
        self.toggle = button("", self.switch_mode)
        self.tag_input = QLineEdit()
        self.tag_input.setClearButtonEnabled(True)
        self.tag_names = QStringListModel(self)
        self.tag_candidates = QCompleter(self.tag_names, self)
        self.tag_candidates.setCaseSensitivity(Qt.CaseInsensitive)
        self.tag_candidates.setFilterMode(Qt.MatchContains)
        self.tag_input.setCompleter(self.tag_candidates)
        self.tag_candidates.activated[str].connect(self.search_tag)
        self.tag_input.returnPressed.connect(self.search_tag)
        self.tag_button = button("", lambda: self.search_tag())
        self.tag_feedback = label(muted=True)
        self.tag_input.textChanged.connect(self.tag_feedback.clear)
        self.crumb = label(heading=True)
        self.crumb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.meta_btn = button("", self.update_details)
        self.meta_btn.setCheckable(True)
        self.summary = label(muted=True)
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.metadata = QTextBrowser()
        self.metadata.setMaximumHeight(150)
        self.metadata.setOpenLinks(False)
        self.metadata.anchorClicked.connect(self._open_link)
        self.tags = QTextBrowser()
        self.tags.setFixedHeight(65)
        self.tags.setOpenLinks(False)
        self.tags.anchorClicked.connect(lambda url: self._open_tag(
            int(url.path()), combine=bool(QApplication.keyboardModifiers() & Qt.ControlModifier)))
        self.tag_label = label(muted=True)
        self.details = QWidget()
        block = QVBoxLayout(self.details)
        block.setContentsMargins(0, 0, 0, 0)
        block.addWidget(row(self.meta_btn, self.summary))
        block.addWidget(self.metadata)
        block.addWidget(row(self.tag_label, self.tags))
        self.details.hide()
        self.stack = QStackedWidget()
        self.grid = ImageGrid(tasks)
        self.photo = Photo()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.photo)
        # Scroll-area viewports can consume side buttons before the main window sees them.
        for area in (self.grid, self.photo, self.tags, self.metadata):
            area.viewport().installEventFilter(self)
        self.grid.chosen.connect(self.select)
        self.grid.doubleClicked.connect(lambda index: self.open_at(index.row()))
        self.grid.menuRequested.connect(self.context)
        self.photo.closeRequested.connect(self.switch_mode)
        self.photo.menuRequested.connect(lambda pos: self.context(self.current_idx, pos))
        self.status = label(muted=True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.prev_image = button("‹", lambda: self.move_image(-1))
        self.next_image = button("›", lambda: self.move_image(1))
        self.find_btn = button("", self.find)
        layout = QVBoxLayout(self)
        layout.addWidget(row(self.back_btn, self.next_btn, self.folders_btn, self.combo, self.toggle))
        layout.addWidget(row(self.tag_input, self.tag_button, self.tag_feedback))
        layout.addWidget(self.crumb)
        layout.addWidget(self.details)
        layout.addWidget(self.stack, 1)
        layout.addWidget(row(self.status, self.prev_image, self.next_image, self.find_btn))
        for key, callback in [("Alt+Left", self.navigate_back), ("Alt+Right", self.navigate_forward),
                              ("Left", lambda: self.move_image(-1)), ("Right", lambda: self.move_image(1)),
                              ("Esc", self.switch_mode)]:
            shortcut = QShortcut(QKeySequence(key), self.photo if "+" not in key else self)
            if "+" not in key:
                shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.refresh_language()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease):
            button = event.button()
            if button in (Qt.BackButton, Qt.ForwardButton):
                if kind != QEvent.MouseButtonRelease:
                    if button == Qt.BackButton:
                        self.navigate_back()
                    else:
                        self.navigate_forward()
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def refresh_language(self):
        self.setTitle(t("viewer.title"))
        self.back_btn.setToolTip(t("common.back"))
        self.next_btn.setToolTip(t("common.forward"))
        self.folders_btn.setText(t("viewer.bc_folders"))
        self.meta_btn.setText(t("viewer.metadata"))
        self.tag_input.setPlaceholderText(t("viewer.tag_keyword"))
        self.tag_button.setText(t("viewer.tag_search"))
        self.tag_feedback.clear()
        self.tag_label.setText(t("viewer.tags") + "\n" + t("viewer.tag_and"))
        self.find_btn.setText(t("viewer.to_similar"))
        self.combo.clear()
        self.combo.addItem(t("common.all"))
        for name, files in self.groups.items():
            self.combo.addItem(f"{name} ({len(files):,})", name)
        self.render()

    def reload(self, root):
        self.scan_id += 1
        scan_id = self.scan_id
        self.root = Path(root)
        self.history.clear()
        self.forward.clear()
        self.grid.images.icons.clear()
        self.groups = {}
        self.all_image_files = []
        self.apply(("grid", None, [], -1, {}, ()))
        self.combo.clear()
        self.status.setText(t("viewer.collecting"))

        def loaded(result):
            if scan_id != self.scan_id:
                return
            files, _, groups = result
            self.groups = dict(groups)
            self.all_image_files = files
            folders = len(groups) > 1 or (groups and files[0].parent != self.root)
            self.mode = "folders" if folders else "grid"
            self.image_files = [paths[0] for _, paths in groups] if folders else files
            self.current_idx = 0 if files else -1
            self.refresh_language()
            if not self.root.is_dir():
                self.status.setText(t("common.folder_not_found", path=self.root))

        self.tasks.run(partial(scan_images_and_groups, self.root), loaded)

    def snapshot(self):
        return (self.mode, self.folder, self.image_files, self.current_idx,
                self._search_result_badges, self._result_tags)

    def apply(self, state):
        (self.mode, self.folder, self.image_files, self.current_idx,
         self._search_result_badges, self._result_tags) = state
        self.render()

    def go(self, mode, files, number=0, folder=None, badges=None, tags=()):
        if self.image_files:
            self.history.append(self.snapshot())
            self.history = self.history[-40:]
        self.forward.clear()
        self.apply((mode, folder, files, number if files else -1, badges or {}, tags))

    def navigate_back(self):
        if self.history:
            self.forward.append(self.snapshot())
            self.apply(self.history.pop())

    def navigate_forward(self):
        if self.forward:
            self.history.append(self.snapshot())
            self.apply(self.forward.pop())

    def show_category(self, level, paths, number):
        self.go("single" if number >= 0 else "grid", paths, max(0, number), folder=level)

    def show_folders(self):
        if self.groups:
            self.go("folders", [paths[0] for paths in self.groups.values()])

    def _on_folder_filter_changed(self, index=0):
        name = self.combo.itemData(index)
        self.go("grid", self.groups.get(name, self.all_image_files), folder=name)

    def render(self):
        folders = self.mode == "folders"
        single = self.mode == "single"
        self.back_btn.setEnabled(bool(self.history))
        self.next_btn.setEnabled(bool(self.forward))
        self.toggle.setEnabled(bool(self.image_files))
        self.toggle.setText(t("viewer.to_grid_mode" if single or folders else "viewer.to_single"))
        category = isinstance(self.folder, tuple)
        self.combo.setCurrentIndex(self.combo.findData(self.folder) if self.folder and not category else 0)
        title = " / ".join(self.folder) if category else self.folder or t("viewer.bc_all")
        if self._result_tags:
            title = " AND ".join(self._result_tags)
        elif self._search_result_badges:
            title = t("viewer.bc_search")
        if folders:
            title = t("viewer.bc_folders")
        self.crumb.setText(f"{title}   ·   {len(self.image_files):,}")
        self.crumb.setToolTip(title)
        self.stack.setCurrentWidget(self.photo if single else self.grid)
        if single:
            self.photo.setFocus()
        else:
            if folders:
                items = [(f"{name}\n{len(paths):,}", paths[0]) for name, paths in self.groups.items()]
            else:
                items = [(self._search_result_badges.get(p, "") + p.name, p) for p in self.image_files]
            self.grid.images.replace(items)
            self.grid.select(self.current_idx)
        if single or self.current_idx < 0:
            self.select(self.current_idx)

    def select(self, number):
        self.current_idx = number
        self.prev_image.setEnabled(number > 0)
        self.next_image.setEnabled(0 <= number < len(self.image_files) - 1)
        self.find_btn.setEnabled(number >= 0 and self.mode != "folders")
        if number < 0:
            text = t("viewer.no_images")
        elif self.mode == "folders":
            name = self.combo.itemData(number + 1)
            text = t("viewer.folder_status", idx=number + 1, total=len(self.groups),
                     label=name, count=len(self.groups[name]))
        else:
            text = t("viewer.image_status", idx=number + 1, total=len(self.image_files),
                     path=self.image_files[number])
        self.status.setText(text)
        self.status.setToolTip(text)
        self.update_details()

    def move_image(self, step):
        number = self.current_idx + step
        if 0 <= number < len(self.image_files):
            if self.mode == "single":
                self.select(number)
            else:
                self.grid.select(number)

    def switch_mode(self):
        if self.mode == "folders":
            self._on_folder_filter_changed()
        elif self.current_idx >= 0:
            self.open_at(self.current_idx)

    def open_at(self, number):
        if self.mode == "folders":
            self._on_folder_filter_changed(number + 1)
        else:
            self.go("grid" if self.mode == "single" else "single", self.image_files,
                    number, self.folder, self._search_result_badges, self._result_tags)

    def show_search_results(self, items, selected_idx=0, *, result_tags=(), single=False):
        if items:
            badges = {path: raw.partition("]")[0] + "] " if "]" in raw else raw + " "
                      for raw, path in items}
            self.go("single" if single else "grid", [p for _, p in items],
                    max(0, min(selected_idx, len(items)-1)), badges=badges, tags=result_tags)

    def find(self):
        if self.current_idx >= 0:
            self.similar.emit(self.image_files[self.current_idx])

    def context(self, number, pos):
        if self.mode == "folders":
            menu = QMenu(self)
            menu.addAction(t("viewer.ctx_open_folder"), lambda: self.open_at(number))
            menu.exec(pos)
            menu.deleteLater()
        elif number >= 0:
            image_menu(self, pos, self.image_files[number], self.similar.emit)

    def set_tag_index(self, index):
        self._tag_index = index
        names = {name for scores in index.values() for name in scores}
        self.tag_names.setStringList(sorted(names, key=str.casefold))
        self.tag_feedback.clear()
        self.refresh_tags()

    def search_tag(self, keyword=None):
        query = (keyword or self.tag_input.text()).strip()
        if not query:
            return
        self.tag_candidates.setCompletionPrefix(query)
        model = self.tag_candidates.completionModel()
        names = [model.index(i, 0).data() for i in range(model.rowCount())]
        tag = next((name for name in names if name.casefold() == query.casefold()), None)
        if not tag and len(names) > 1:
            self.tag_candidates.complete()
            return
        if not names:
            self.tag_feedback.setText(t("common.no_result"))
            return
        tag = tag or names[0]
        self.tag_input.setText(tag)
        if self.mode == "grid" and self._result_tags == (tag,):
            self.tag_feedback.clear()
            return
        self._search_tags((tag,))

    def _open_tag(self, position: int, *, combine: bool = False):
        if not self._tag_index or position >= len(self._visible_tags):
            return
        tag = self._visible_tags[position][0]
        active = self._result_tags if combine and self._search_result_badges else ()
        if tag in active:
            if len(active) == 1:
                self._on_folder_filter_changed()
                return
            tags = tuple(name for name in active if name != tag)
        else:
            tags = (*active, tag)
        self._search_tags(tags, combine)

    def _search_tags(self, tags, combine=False):
        matches = matching_images(self._tag_index, tags, self.all_image_files or self.image_files)
        self.tag_feedback.setText("" if matches else t("common.no_result"))
        if matches:
            selected = 0
            if combine:
                current = self.image_files[self.current_idx]
                selected = next((i for i, (path, _) in enumerate(matches) if path == current), 0)
            self.show_search_results(
                [(f"[{score:.0%}]", path) for path, score in matches], selected, result_tags=tags
            )

    def refresh_tags(self):
        self._visible_tags = []
        if self.mode == "folders" or self.current_idx < 0:
            return
        scores = self._tag_index.get(self.image_files[self.current_idx].absolute())
        if not scores:
            self.tags.setPlainText(t("viewer.tags_missing") if scores is None else "—")
            return
        names = list(scores)[:DISPLAY_LIMIT]
        names.extend(name for name in self._result_tags if name in scores and name not in names)
        self._visible_tags = [(name, scores[name]) for name in names]
        links = []
        for i, (name, score) in enumerate(self._visible_tags):
            text = f"{escape(name)} {score:.0%}"
            if name in self._result_tags:
                text = f'<b style="background:#295ab9;color:white"> ✓ {text} </b>'
            links.append(f'<a href="{i}">{text}</a>')
        self.tags.setHtml(" &nbsp; · &nbsp; ".join(links))

    def update_details(self):
        for job in (self.photo_job, self.metadata_job):
            if job:
                job.cancel()
        self.detail_id += 1
        token = self.detail_id
        visible = self.mode != "folders" and self.current_idx >= 0
        self.details.setVisible(visible)
        if not visible:
            return
        path = self.image_files[self.current_idx]
        self.refresh_tags()
        self.summary.clear()
        self.metadata.clear()
        self.callbacks.clear()
        expanded = self.meta_btn.isChecked()
        self.metadata.setVisible(expanded)

        def loaded(result):
            if token != self.detail_id:
                return
            summary, modified, fields = result
            self.summary.setText(summary)
            self.summary.setToolTip(summary)
            lines = [f"<b>{escape(t('viewer.modified'))}</b> &nbsp; {escape(modified)}"]
            for key, value in fields:
                parts = []
                pos = 0
                for left, right, action, target in image_actions.links(value):
                    parts.append(escape(value[pos:left]))
                    parts.append(f'<a href="{len(self.callbacks)}">{escape(value[left:right])}</a>')
                    self.callbacks.append(partial(action.run, path, target))
                    pos = right
                parts.append(escape(value[pos:]))
                lines.append(f"<b>{escape(key)}</b> &nbsp; " + "".join(parts).replace("\n", "<br>"))
            self.metadata.setHtml("<br>".join(lines))

        def failed(exc):
            if token == self.detail_id:
                self.summary.setText(t("viewer.load_error", name=path.name, err=exc))

        self.metadata_job = self.tasks.run(partial(read_image_metadata, path, expanded), loaded, failed)
        if self.mode == "single":
            def photo_failed(exc):
                if token == self.detail_id:
                    self.photo.show_status(failed=True)
                    failed(exc)

            self.photo.show_status()
            self.photo_job = self.tasks.run(
                partial(decode, path),
                lambda image: self.photo.show_image(image) if token == self.detail_id else None,
                photo_failed)

    def _open_link(self, url):
        index = int(url.path())
        if 0 <= index < len(self.callbacks):
            invoke(self, self.callbacks[index])
