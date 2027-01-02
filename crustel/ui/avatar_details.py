# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Inline avatar details for the selection in the library's avatar grid."""
from PySide6.QtCore import QStringListModel, Qt
from PySide6.QtWidgets import QCheckBox, QCompleter, QFrame, QLineEdit, QStyle, QVBoxLayout

from crustel.core.i18n_manager import t
from crustel.ui.qt_support import button, label, row


class AvatarDetailsPanel(QFrame):
    def __init__(self, library, changed):
        super().__init__()
        self.library = library
        self.changed = changed
        self.groups = ()
        self.albums = library.pane.face_groups
        self.loading = False
        self.setObjectName("avatarDetailsPanel")
        self.setMinimumWidth(260)
        self.setMaximumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)
        layout.addWidget(label(t("home.avatar_details"), section=True))
        self.summary = label(muted=True)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.name_label = label(t("faces.avatar_name"), muted=True)
        self.name = QLineEdit()
        self.name.setObjectName("avatarDetailName")
        self.name.setPlaceholderText(t("faces.avatar_name"))
        self.name.textChanged.connect(self.update_save)
        layout.addWidget(self.name_label)
        layout.addWidget(self.name)
        self.fields = {}
        self.baseline = {}
        for key, caption in (("original", t("home.original_avatar")), ("features", t("home.avatar_features"))):
            field = QLineEdit()
            field.setObjectName("avatarDetail" + key.capitalize())
            field.setAccessibleName(caption)
            if key == "original":
                self.original_candidates = QStringListModel(self)
                self.original_completer = QCompleter(self.original_candidates, self)
                self.original_completer.setCaseSensitivity(Qt.CaseInsensitive)
                self.original_completer.setFilterMode(Qt.MatchContains)
                field.setCompleter(self.original_completer)
                self.original_drop = field.addAction(field.style().standardIcon(QStyle.SP_ArrowDown),
                                                     QLineEdit.TrailingPosition)
                self.original_drop.setToolTip(caption)
                self.original_drop.triggered.connect(self.show_original_candidates)
            apply = QCheckBox(t("home.apply"))
            apply.setAccessibleName(caption + " " + t("home.apply"))
            field.textChanged.connect(lambda _, check=apply: self.edited(check))
            apply.toggled.connect(self.update_save)
            layout.addWidget(label(caption, muted=True))
            layout.addWidget(row(field, apply))
            self.fields[key] = field, apply
        self.note = label(muted=True)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.save = button(t("common.save"), self.flush, True)
        self.save.setObjectName("avatarDetailsSave")
        layout.addWidget(row(self.save, None))
        self.status = label(muted=True)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch(1)
        self.show_groups(())

    def show_original_candidates(self):
        field = self.fields["original"][0]
        field.setFocus()
        self.original_completer.setCompletionPrefix("")
        self.original_completer.complete()

    def update_original_candidates(self, data):
        names = {}
        local = getattr(self.albums, "avatar_details", {})
        for entry in (*data.values(), *local.values()):
            value = entry.get("original") if isinstance(entry, dict) else None
            if isinstance(value, str) and (name := value.strip()):
                names.setdefault(name.casefold(), name)
        self.original_candidates.setStringList(sorted(names.values(), key=str.casefold))
        self.original_drop.setVisible(bool(names))
        self.original_drop.setEnabled(bool(names and self.groups))

    def edited(self, apply):
        if not self.loading and len(self.groups) > 1:
            apply.setChecked(True)
        self.update_save()

    def updates(self):
        bulk = len(self.groups) > 1
        return {key: field.text().strip() for key, (field, apply) in self.fields.items()
                if (apply.isChecked() if bulk else field.text().strip() != self.baseline.get(key, ""))}

    def update_save(self, *_):
        if self.loading:
            return
        changed_name = len(self.groups) == 1 and self.name.text().strip() != self.baseline.get("name", "")
        self.save.setEnabled(bool(self.groups) and (changed_name or bool(self.updates())))

    def flush(self):
        if self.loading or not self.groups:
            return True
        updates = self.updates()
        new_name = self.name.text().strip() if len(self.groups) == 1 else None
        if new_name == self.baseline.get("name"):
            new_name = None
        if not updates and new_name is None:
            return True
        if (self.albums is not self.library.pane.face_groups
                or not self.library.save_avatar_details(self.groups, updates, new_name=new_name)):
            self.status.setText(t("cache.busy"))
            return False
        self.changed()
        self.show_groups(self.groups)
        self.status.setText(t("common.done"))
        return True

    def set_groups(self, groups):
        groups = tuple(groups)
        if groups != self.groups:
            if not self.flush():
                return False
            self.show_groups(groups)
        return True

    def show_groups(self, groups):
        self.loading = True
        self.groups = tuple(groups)
        self.albums = self.library.pane.face_groups
        count = len(groups)
        single = count == 1
        bulk = count > 1
        names = [self.library.pane.avatar_name(g) for g in groups]
        captions = [f"{name or t('home.unnamed_avatars')}  #{g}" for g, name in zip(groups, names)]
        self.summary.setText(", ".join(captions[:4]) + (f" … (+{count-4})" if count > 4 else "")
                             if count else t("home.avatar_details_select"))
        self.summary.setToolTip("\n".join(captions))
        self.name_label.setVisible(single)
        self.name.setVisible(single)
        self.name.setText(names[0] if single else "")
        self.baseline = {"name": names[0] if single else ""}
        data = self.library.avatar_details_map()
        self.update_original_candidates(data)
        entries = [self.library.avatar_details(g, data) for g in groups]
        for key, (field, apply) in self.fields.items():
            values = {entry.get(key, "") for entry in entries}
            value = next(iter(values)) if len(values) == 1 else ""
            self.baseline[key] = value
            field.setText(value)
            field.setPlaceholderText(t("home.avatar_details_mixed") if len(values) > 1 else
                                     t("home.features_example") if key == "features" else "")
            field.setEnabled(bool(count))
            apply.setChecked(False)
            apply.setVisible(bulk)
        self.note.setText((t("home.avatar_details_batch_hint", count=count) + "\n" if bulk else "")
                          + t("home.avatar_details_inline_hint") if count else "")
        self.status.clear()
        self.loading = False
        self.update_save()
