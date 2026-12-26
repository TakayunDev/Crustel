# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared image folder list for settings and the first tutorial page."""

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QListWidget, QVBoxLayout, QWidget

from crustel.core.i18n_manager import t
from crustel.ui.qt_support import button, row


class FolderControls:
    def init_folder_controls(self, settings, *, primary=False):
        self.folders = QListWidget()
        self.folders.setAccessibleName(t("settings.img_dir"))
        self.folders.itemDoubleClicked.connect(lambda item: self.change_folder())
        self.change_btn = button(t("common.browse"), self.change_folder)
        self.remove_btn = button(t("settings.remove_folder"), self.remove_folder)
        self.add_btn = button(t("settings.add_folder"), self.add_folder, primary)
        self.folders.currentRowChanged.connect(self.update_folder_buttons)
        self.reset_folders(settings)

    def folder_controls(self, settings):
        self.init_folder_controls(settings)
        actions = QWidget()
        buttons = QVBoxLayout(actions)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.change_btn)
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.remove_btn)
        self.folders.setFixedHeight(actions.sizeHint().height())
        return row(self.folders, actions)

    def reset_folders(self, settings):
        self.folders.clear()
        self.folders.addItems(list(map(str, settings.image_roots)))
        self.folders.setCurrentRow(0)
        self.update_folder_buttons()

    def folder_values(self):
        paths = tuple(self.folders.item(i).text() for i in range(self.folders.count()))
        return dict(img_dir=paths[0] if paths else "", extra_img_dirs=paths[1:])

    def update_folder_buttons(self):
        selected = self.folders.currentRow() >= 0
        self.change_btn.setEnabled(selected)
        self.remove_btn.setEnabled(selected)

    def change_folder(self):
        self.choose_folder(self.folders.currentItem())

    def add_folder(self):
        self.choose_folder(None)

    def choose_folder(self, item):
        current = self.folders.currentItem()
        path = QFileDialog.getExistingDirectory(
            self, t("common.select"), current.text() if current else "")
        if not path:
            return
        for i in range(self.folders.count()):
            if Path(self.folders.item(i).text()) == Path(path):
                self.folders.setCurrentRow(i)
                return
        if item is None:
            self.folders.addItem(path)
            self.folders.setCurrentRow(self.folders.count() - 1)
        else:
            item.setText(path)

    def remove_folder(self):
        if self.folders.currentRow() >= 0:
            self.folders.takeItem(self.folders.currentRow())
            self.update_folder_buttons()
