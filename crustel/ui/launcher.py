# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Main window and desktop application setup."""
import json
from collections import deque
from datetime import datetime
from pathlib import Path
import subprocess
import sys

from dataclasses import replace

from PySide6.QtCore import QByteArray, QEvent, QEvent, QLocale, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCursor, QIcon, QPixmap, QShortcut
from shiboken6 import isValid
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFormLayout, QLabel, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QProgressBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from crustel.core.viewer_limits import PROFILES, RANGES, ViewerLimits, resolve_limits
from crustel.core.runtime import MANIFEST, Runtimes, recommended
from crustel.ui.runtime_setup import ChoiceCard, configure
from crustel.ui.analysis_panes import ClassifierPane, PickerPane
from crustel.ui.library_chrome import SnapWindow
from crustel.collection.discoveries import level
from crustel.collection.transfer import export_collection, read_collection, unpack_state, write_json
from crustel.ui.trophy_room import TrophyRoom
from crustel.core.app_logic import redownload_tag_model, scan_images_and_groups, stop_child_processes
from crustel.collection.memory_collection import scan_library
from crustel.core.config_manager import FACE_DETECTORS, SEMANTIC_MODELS, TRANSLATION_MODELS
from crustel.core.config_manager import CONFIG_DIR, CPU_LITE_MODEL, LauncherSettings, cpu_capacity, cpu_slots, load_settings, save_settings, TAG_MODELS, THEMES
from crustel.core.i18n_manager import set_language, t
from crustel.core.image_tags import load_image_tags
from crustel.core.library_cache import is_local_file, prune_library
from crustel.ui.qt_support import ThemedComboBox, Tasks, YesNoDialog, button, label, open_manual, row
from crustel.ui.theme_manager import apply_theme, apply_window_frame, theme_icon
from crustel.ui.folder_controls import FolderControls
from crustel.ui.tutorial import Tutorial
from crustel.ui.ui_panes import ViewerPane


LANGUAGE_NAMES = {
    "ja": "日本語",
    "en": "English",
    "zh": "简体中文",
    "zh-hant": "繁體中文",
    "ko": "한국어",
    "de": "Deutsch",
    "fr": "Français",
}
def _resource_path(relative_path: str) -> Path:
    """Resolve a bundled resource path in source and PyInstaller builds."""
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return bundle_dir / relative_path


def _app_icon():
    filename = "crustel.ico" if getattr(sys, "frozen", False) else "crustel-dev.ico"
    return QIcon(str(_resource_path(f"assets/{filename}")))


def _load_app_version() -> str:
    """Read the displayed application version from its JSON config file."""
    try:
        version_file = "app_version.json" if getattr(sys, "frozen", False) else "build/app_version.json"
        version_data = json.loads(
            _resource_path(version_file).read_text(encoding="utf-8")
        )
        version = version_data.get("version")
        return version if isinstance(version, str) and version else "v0.0.0"
    except (OSError, json.JSONDecodeError):
        return "v0.0.0"


APP_VERSION = _load_app_version()


def _get_commit_id() -> str:
    """Return the build's short Git commit ID when available."""
    if getattr(sys, "frozen", False):
        try:
            return _resource_path("build_commit.txt").read_text(
                encoding="utf-8"
            ).strip() or "unknown"
        except OSError:
            return "unknown"
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=Path(__file__).resolve().parents[2],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class ViewerPerformanceDialog(QDialog):
    def __init__(self, parent, profile, limits):
        super().__init__(parent)
        self.setWindowTitle(t("performance.title"))
        self.setMinimumWidth(360)
        form = QFormLayout(self)
        form.addRow(label(t("performance." + profile)))
        self.fields = {}
        for name, bounds in RANGES.items():
            field = QSpinBox()
            field.setRange(*bounds)
            field.setValue(getattr(limits, name))
            field.setReadOnly(profile != "custom")
            if profile != "custom":
                field.setButtonSymbols(QSpinBox.NoButtons)
            if name == "memory":
                field.setSuffix(" MiB")
            form.addRow(t("performance." + name), field)
            self.fields[name] = field
        note = label(t("performance.hint"), muted=True)
        note.setWordWrap(True)
        form.addRow(note)
        actions = [button(t("common.cancel"), self.reject)] if profile == "custom" else []
        actions.append(button(t("common.save") if profile == "custom" else "OK", self.accept, True))
        form.addRow(row(None, *actions))

    def values(self):
        return ViewerLimits(**{name: field.value() for name, field in self.fields.items()})


class SettingsDialog(QDialog, FolderControls):
    def __init__(self, parent, settings, launcher=None):
        super().__init__(parent)
        self.launcher = launcher or parent
        self.downloading = False
        self.setWindowTitle(t("settings.title"))
        self.setMinimumWidth(620)
        self.settings = settings
        form = QFormLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setVerticalSpacing(7)
        form.addRow(t("settings.img_dir"), self.folder_controls(settings))
        self.cache = QLineEdit(settings.cache_dir)
        self.db = QLineEdit(settings.db_name)
        self.usage_btn = button(t("usage.title"), self.show_usage)
        form.addRow(t("settings.cache_dir"), row(
            self.cache, button(t("common.browse"), lambda: self.browse(self.cache)), self.usage_btn))
        form.addRow(t("settings.db_name"), self.db)
        self.model = ThemedComboBox()
        for model in TAG_MODELS:
            self.model.addItem(t("settings.cpu_lite") if model == CPU_LITE_MODEL else model, model)
        self.model.setCurrentIndex(self.model.findData(settings.tag_model))
        self.download_btn = button(t("settings.redownload"), self.redownload)
        self.download_btn.setEnabled(self.launcher.classifier.run_btn.isEnabled())
        form.addRow(t("settings.tag_model"), row(self.model, self.download_btn))
        self.detector = ThemedComboBox()
        for filename, title in FACE_DETECTORS.items():
            self.detector.addItem(title, filename)
        self.detector.setCurrentIndex(self.detector.findData(settings.face_detector))
        form.addRow(t("settings.face_detector"), self.detector)
        self.face_model = ThemedComboBox()
        self.face_model.addItem(t("settings.follow_tag"), "")
        for i in range(self.model.count()):
            self.face_model.addItem(self.model.itemText(i), self.model.itemData(i))
        self.face_model.setCurrentIndex(self.face_model.findData(settings.face_model))
        form.addRow(t("settings.face_model"), self.face_model)
        self.semantic_model = ThemedComboBox()
        for model, (_, size) in SEMANTIC_MODELS.items():
            self.semantic_model.addItem(f"SigLIP 2 Base · {size} × {size}", model)
        self.semantic_model.setCurrentIndex(self.semantic_model.findData(settings.semantic_model))
        form.addRow(t("viewer.semantic"), self.semantic_model)
        self.translation_model = ThemedComboBox()
        for model, (_, title) in TRANSLATION_MODELS.items():
            self.translation_model.addItem(title, model)
        self.translation_model.setCurrentIndex(self.translation_model.findData(settings.translation_model))
        form.addRow(t("settings.translation_model"), self.translation_model)
        hint = label(t("settings.tag_model_hint"), muted=True)
        hint.setWordWrap(True)
        form.addRow(hint)
        self.auto_analyze = QCheckBox(t("settings.auto_analyze"))
        self.auto_analyze.setChecked(settings.auto_analyze)
        form.addRow(self.auto_analyze)
        self.compact_home = QCheckBox(t("settings.compact_home"))
        self.compact_home.setChecked(self.launcher.preferences.value("home/compact", False, type=bool))
        self.accepted.connect(lambda: self.launcher.set_home_compact(self.compact_home.isChecked()))
        form.addRow(self.compact_home)
        if getattr(sys, "frozen", False) and MANIFEST.is_file():
            form.addRow(button(t("runtime.title"), lambda: configure(self)))
        self.cpu_limit, self.cpu_percent = self.limit_slider("settings.cpu_limit", 1, settings.cpu_percent)
        self.gpu_limit, self.gpu_percent = self.limit_slider("settings.gpu_limit", 0, settings.gpu_limit)
        self.cpu_count = label("", muted=True)
        self.cpu_count.setMinimumWidth(self.cpu_count.fontMetrics().horizontalAdvance("000 / 000"))
        self.cpu_limit.valueChanged.connect(self.update_cpu_count)
        self.update_cpu_count(settings.cpu_percent)
        form.addRow(row(label(t("settings.cpu_limit")), self.cpu_count), row(self.cpu_limit, self.cpu_percent))
        form.addRow(t("settings.gpu_limit"), row(self.gpu_limit, self.gpu_percent))
        limits_hint = label(t("settings.limits_hint"), muted=True)
        limits_hint.setWordWrap(True)
        form.addRow(limits_hint)
        self.viewer_profile = ThemedComboBox()
        self.viewer_custom = settings.viewer_custom
        for mode in PROFILES:
            self.viewer_profile.addItem(t("performance." + mode), mode)
        self.viewer_profile.setCurrentIndex(self.viewer_profile.findData(settings.viewer_profile))
        form.addRow(t("performance.title"), row(self.viewer_profile,
                    button(t("performance.details"), self.viewer_details)))
        form.addRow(row(None, button(t("common.cancel"), self.reject),
                        button(t("common.save"), self.accept, True)))
        self.usage_panel = QWidget()
        panel = QVBoxLayout(self.usage_panel)
        self.usage_total = label("", heading=True)
        self.usage_path = label("", muted=True)
        self.usage_path.setTextFormat(Qt.PlainText)
        self.usage_path.setWordWrap(True)
        self.usage_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.usage_refresh = button(t("usage.refresh"), self.show_usage)
        panel.addWidget(row(button("‹  " + t("common.back"), self.hide_usage), self.usage_total,
                            None, self.usage_refresh))
        panel.addWidget(self.usage_path)
        self.usage_tree = QTreeWidget()
        self.usage_tree.setHeaderLabels([t("usage.title"), t("usage.size"), "%", ""])
        self.usage_tree.setStyleSheet("QTreeWidget::item { padding: 5px 0; }")
        self.usage_tree.setMinimumHeight(320)
        self.usage_tree.setAlternatingRowColors(True)
        self.usage_tree.header().setStretchLastSection(False)
        self.usage_tree.header().setSectionResizeMode(0, self.usage_tree.header().ResizeMode.Stretch)
        self.usage_tree.setColumnWidth(1, 124)
        self.usage_tree.setColumnWidth(2, 72)
        self.usage_tree.setColumnWidth(3, 112)
        panel.addWidget(self.usage_tree, 1)
        note = label(t("usage.note"), muted=True)
        note.setWordWrap(True)
        panel.addWidget(note)
        form.addRow(self.usage_panel)
        form.setRowVisible(self.usage_panel, False)
        self.usage_request = None

    def hide_usage(self):
        self.usage_request = None
        self.layout().setRowVisible(self.usage_panel, False)
        for i in self.settings_rows:
            self.layout().setRowVisible(i, True)

    def show_usage(self):
        from crustel.core.cache_cleanup import cache_usage
        form = self.layout()
        if self.usage_panel.isHidden():
            self.settings_rows = [i for i in range(form.rowCount()) if form.isRowVisible(i)]
            for i in self.settings_rows:
                form.setRowVisible(i, False)
            form.setRowVisible(self.usage_panel, True)
        settings = replace(self.settings, cache_dir=self.cache.text(), db_name=self.db.text())
        self.usage_path.setText(str(settings.cache_path().absolute()))
        self.usage_tree.clear()
        self.usage_total.setText(t("common.loading"))
        self.usage_refresh.setEnabled(False)
        request = self.usage_request = object()

        def display(usage, error=None):
            if not isValid(self) or self.usage_request is not request:
                return
            self.usage_refresh.setEnabled(True)
            if error:
                self.usage_total.setText(t("common.error"))
                self.usage_path.setText(str(error))
                return
            total = sum(sum(items.values()) for items in usage.values())
            fmt = QLocale().formattedDataSize
            self.usage_total.setText(t("usage.total", size=fmt(total)))

            def item(parent, text, size):
                percent = size * 100 / total if total else 0
                node = QTreeWidgetItem(parent, [text, fmt(size, 2), f"{percent:.1f}%"])
                node.setToolTip(0, text)
                node.setToolTip(1, f"{size:,} B")
                for col in (1, 2):
                    node.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
                return node

            for key, parts in sorted(usage.items(), key=lambda pair: -sum(pair[1].values())):
                size = sum(parts.values())
                group = item(self.usage_tree, t("usage." + key), size)
                bar = QProgressBar()
                bar.setTextVisible(False)
                bar.setRange(0, 1000)
                bar.setValue(round(size * 1000 / total) if total else 0)
                bar.setStyleSheet("QProgressBar { margin: 9px; border: 0; background: rgba(130,135,160,50);"
                                  "border-radius: 3px; } QProgressBar::chunk { background: #817ae8; border-radius: 3px; }")
                self.usage_tree.setItemWidget(group, 3, bar)
                for name, size in parts.most_common():
                    item(group, name, size)
                group.setExpanded(key == "models")

        self.launcher.tasks.run(lambda: cache_usage(settings), display, lambda error: display({}, error))

    def viewer_details(self):
        profile = self.viewer_profile.currentData()
        limits = resolve_limits(profile, self.viewer_custom)
        if profile == self.settings.viewer_profile and profile != "custom":
            limits = self.launcher.tasks.limits
        dialog = ViewerPerformanceDialog(self, profile, limits)
        if dialog.exec() == QDialog.Accepted and profile == "custom":
            self.viewer_custom = dialog.values()
        dialog.deleteLater()

    @staticmethod
    def limit_slider(key, minimum, value):
        slider = QSlider(Qt.Horizontal)
        slider.setAccessibleName(t(key))
        slider.setRange(minimum, 100)
        slider.setValue(value)
        percent = label(f"{value}%")
        percent.setMinimumWidth(percent.fontMetrics().horizontalAdvance("100%"))
        percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        slider.valueChanged.connect(lambda n: percent.setText(f"{n}%"))
        return slider, percent

    def update_cpu_count(self, percent):
        self.cpu_count.setText(f"{cpu_slots(percent)} / {cpu_capacity()}")

    def reject(self):
        if not self.downloading:
            super().reject()

    def redownload(self):
        settings = self.values()
        target = Path(settings.db_path()).parent / "models"
        if YesNoDialog.ask(
            self, t("settings.redownload"),
            t("settings.download_prompt", model=self.model.currentText(), folder=target),
        ) != QMessageBox.Yes:
            return
        self.downloading = True
        self.setEnabled(False)
        self.download_btn.setText(t("settings.downloading"))

        def finish(error=None):
            if not isValid(self):
                return
            self.downloading = False
            self.setEnabled(True)
            self.download_btn.setText(t("settings.redownload"))
            if error is not None:
                QMessageBox.warning(self, t("common.error"), str(error))
            else:
                QMessageBox.information(self, t("settings.redownload"), t("settings.download_done"))

        self.launcher.tasks.run(
            lambda: redownload_tag_model(settings.tag_model, target), finish, finish
        )

    def browse(self, entry):
        path = QFileDialog.getExistingDirectory(self, t("common.select"), entry.text())
        if path:
            entry.setText(path)

    def values(self):
        return replace(self.settings, **self.folder_values(), cache_dir=self.cache.text(),
                       auto_analyze=self.auto_analyze.isChecked(),
                       viewer_profile=self.viewer_profile.currentData(), viewer_custom=self.viewer_custom,
                       cpu_percent=self.cpu_limit.value(), gpu_limit=self.gpu_limit.value(),
                       face_detector=self.detector.currentData(), face_model=self.face_model.currentData(),
                       semantic_model=self.semantic_model.currentData(),
                       translation_model=self.translation_model.currentData(),
                       db_name=self.db.text(), tag_model=self.model.currentData()).normalized()


class LayoutPreview(QLabel):
    def __init__(self, key):
        super().__init__()
        self.images = {
            dark: QPixmap(str(_resource_path(f"assets/layout-{key}{suffix}.png"))).scaledToWidth(
                288, Qt.SmoothTransformation)
            for dark, suffix in ((True, ""), (False, "-light"))
        }
        self.refresh()

    def refresh(self):
        dark = QApplication.palette().window().color().lightness() < 128
        self.setPixmap(self.images[dark])

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange:
            self.refresh()


class SingleWindowLauncher(SnapWindow, QMainWindow):
    DEFAULT_COLUMNS = (860, 455)
    DEFAULT_PANELS = (500, 250)

    def __init__(self, settings=None, first_run=True, *, layout_file=None, choose_layout=False):
        super().__init__()
        layout_path = layout_file or CONFIG_DIR / "window_layout.ini"
        self.layout_store = QSettings(str(layout_path), QSettings.IniFormat)
        # Photo preferences survive a reset of window geometry.
        self.preferences = QSettings(str(Path(layout_path).with_suffix(".library.ini")), QSettings.IniFormat)
        self.settings = settings or load_settings()
        self.apply_current_theme()
        set_language(self.settings.lang)
        self.setWindowIcon(_app_icon())
        self.tasks = Tasks(self, resolve_limits(self.settings.viewer_profile, self.settings.viewer_custom))
        self.tag_generation = 0
        self.tags_loading = False
        self.classifier = ClassifierPane(self.tasks)
        self.viewer = ViewerPane(self.tasks, self.classifier)
        self.viewer.photo.preferences = self.preferences
        self.viewer.outerHistoryRequested.connect(self.travel_library)
        self.viewer.libraryPhotoChanged.connect(self.update_library_photo)
        self.viewer.libraryGalleryRequested.connect(self.open_library_gallery)
        self.picker = PickerPane(self.tasks, self.classifier, self.viewer)
        self.tutorial = Tutorial(self, self.edit_settings)
        self.analysis_prompt = None
        self.viewer.images_loaded.connect(self.clean_library)
        self.viewer.images_loaded.connect(self.library_loaded)
        self.viewer.imageTrashed.connect(self.forget_photo)
        self.viewer.imageTrashed.connect(self.clean_library)
        self.classifier.classified.connect(self.clean_library)
        self.viewer.images_loaded.connect(self.check_new_images)
        self.polling_images = False
        self.image_timer = QTimer(self)
        self.image_timer.timeout.connect(self.poll_images)
        self.image_timer.start(5000)
        self.tutorial.finished.connect(self.check_new_images)
        self.viewer.similar.connect(self.find_similar)
        self.picker.openResults.connect(
            lambda items, index, single: self.viewer.show_search_results(items, index, single=single))
        self.classifier.selected.connect(self.viewer.show_category)
        self.classifier.classified.connect(self.reload_tags)
        self.classifier.tags_updated.connect(self.viewer.add_tags)
        self.classifier.preview_discarded.connect(self.reload_tags)
        self.library = None
        self.home_enabled = False
        self.extra_windows = []
        self.create_menus()
        self.layout_action = None
        self.lang = ThemedComboBox()
        for code, name in LANGUAGE_NAMES.items():
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(self.lang.findData(self.settings.lang))
        self.lang.activated.connect(self.change_language)
        self.info = label(muted=True)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.room_btn = button("", self.show_room)
        self.viewer.explored.connect(self.refresh_level)
        self.reload_btn = button("", self.reload)
        central = QWidget()
        self.setCentralWidget(central)
        box = QVBoxLayout(central)
        self.home_button = button("", lambda: self.set_home(True))
        self.pro_header = row(label("Crustel", heading=True), self.info, self.home_button,
                              self.room_btn, self.reload_btn, self.lang)
        box.addWidget(self.pro_header)
        self.horizontal = horizontal = QSplitter()
        self.sidebar = vertical = QSplitter(Qt.Vertical)
        for splitter in (horizontal, vertical):
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(8)
        horizontal.addWidget(self.viewer)
        horizontal.addWidget(vertical)
        self.panels = (self.picker, self.classifier)
        self.thumbnail_grids = {"zoom/viewer": self.viewer.grid, "zoom/picker": self.picker.grid}
        for pane in self.panels:
            vertical.addWidget(pane)
            pane.toggle_window.connect(lambda pane=pane: self.toggle_panel(pane))
        horizontal.setSizes(self.DEFAULT_COLUMNS)
        vertical.setSizes(self.DEFAULT_PANELS)
        self.face_grid_fitted = False
        self.classifier.faces_changed.connect(self.fit_face_grid, Qt.QueuedConnection)
        self.classifier.expand_faces.clicked.connect(self.fit_face_grid, Qt.QueuedConnection)
        box.addWidget(horizontal, 1)
        self.refresh_language()
        self.reload()
        self.restore_layout()
        self.layout_picker = None
        if choose_layout or (first_run and not self.layout_store.contains("interface/home")):
            self.show_layout_picker()
        elif self.layout_store.value("interface/home", False, type=bool):
            self.set_home(True)
        elif first_run:
            QTimer.singleShot(0, self.tutorial.show_first_run)

    def show_layout_picker(self):
        self.menuBar().hide()
        self.pro_header.hide()
        self.horizontal.hide()
        picker = self.layout_picker = QWidget()
        picker.setMaximumWidth(780)
        picker.setMinimumWidth(min(750, self.width() - 48))
        layout = QVBoxLayout(picker)
        layout.setSpacing(14)
        heading = label(t("layout.choose"), heading=True)
        heading.setStyleSheet("font-size:24px; font-weight:600;")
        layout.addWidget(heading)
        layout.addWidget(label(t("layout.change_later"), muted=True))
        for key in ("home", "pro"):
            preview = LayoutPreview(key)
            card = ChoiceCard(t("home.layout" if key == "home" else "home.pro"),
                              t("layout." + key), key == "home", picker, preview)
            card.setObjectName("choose_" + key)
            layout.addWidget(card)
            if key == "home":
                home = card
                home.setChecked(True)
        confirm = button(t("runtime.use"), lambda: self.choose_layout(home.isChecked()), True)
        confirm.setObjectName("use_layout")
        confirm.setDefault(True)
        layout.addWidget(row(None, confirm))
        self.centralWidget().layout().addWidget(picker, 1, Qt.AlignCenter)
        home.setFocus()

    def choose_layout(self, home):
        if self.layout_picker is None:
            return
        self.layout_picker.hide()
        self.layout_picker.deleteLater()
        self.layout_picker = None
        self.menuBar().show()
        self.pro_header.show()
        self.horizontal.show()
        if home:
            self.set_home(True)
        else:
            self.layout_store.setValue("interface/home", False)
            QTimer.singleShot(0, self.tutorial.show_first_run)
        self.layout_store.sync()

    def find_similar(self, path):
        if self.home_enabled:
            self.library.similar(path)
        else:
            self.picker.search(path)

    def viewer_state(self):
        v = self.viewer
        return (v.scan_id, v.snapshot(), list(v.history), list(v.forward), v.grid.zoom_level,
                v.grid.verticalScrollBar().value())

    def library_loaded(self):
        if self.home_enabled:
            self.pro_viewer = self.viewer_state()
        for window in [self.library, *self.extra_windows]:
            if window:
                window.library_loaded()

    def forget_photo(self, path):
        if self.home_enabled:
            self.pro_viewer = self.viewer_state()
        for window in [self.library, *self.extra_windows]:
            if window:
                window.forget_photo(path)

    def restore_viewer(self, state):
        v = self.viewer
        if state and v.scan_id == state[0]:
            _, snapshot, history, forward, zoom, position = state
            v.history, v.forward = list(history), list(forward)
            v.apply(snapshot)
            v.grid.restore_zoom(zoom)
            v.grid.keep_scroll(position)

    def sync_layout_action(self):
        if self.layout_action is None or not isValid(self.layout_action):
            self.layout_action = QAction(self)
            self.layout_action.setCheckable(True)
            self.layout_action.triggered.connect(self.set_home)
        if self.layout_action not in self.file_menu.actions():
            self.file_menu.addAction(self.layout_action)
        self.layout_action.setText(t("home.layout"))
        self.layout_action.setChecked(self.home_enabled)

    def set_home(self, enabled):
        from crustel.ui.home import Library
        if enabled == self.home_enabled:
            return
        visible = self.isVisible()
        handle = self.windowHandle()
        maximized = self.isMaximized()
        native_switch = (visible and handle is not None and QApplication.platformName() == "windows"
                         and not (self.isFullScreen() or self.isMinimized()))
        if native_switch and maximized:
            # Change the frame on the restored window. Hiding a maximized
            # Quick window can leave its previous surface on screen.
            self.showNormal()
        self.home_enabled = enabled
        # Each layout keeps its own translation toggle when sharing the viewer.
        if enabled:
            self.pro_translate = self.viewer.translate_tags.isChecked()
            self.viewer.translate_tags.setChecked(getattr(self, "home_translate", True))
        else:
            self.home_translate = self.viewer.translate_tags.isChecked()
            self.viewer.translate_tags.setChecked(self.pro_translate)
        if native_switch:
            # Keep the exposed Qt Quick surface alive while Windows changes
            # the caption. QWidget.setWindowFlag would hide the entire window.
            hint = Qt.FramelessWindowHint
            flags = self.windowFlags()
            self.overrideWindowFlags(flags | hint if enabled else flags & ~hint)
            handle.setFlag(hint, enabled)
            self.refresh_native_frame()
        else:
            geometry = self.normalGeometry() if self.isMaximized() else self.geometry()
            state = self.windowState()
            self.setWindowFlag(Qt.FramelessWindowHint, enabled)
            self.setGeometry(geometry)
            self.setWindowState(state)
        self.menuBar().setVisible(not enabled)
        margin = 0 if enabled else self.style().pixelMetric(self.style().PixelMetric.PM_LayoutLeftMargin)
        self.centralWidget().layout().setContentsMargins(margin, margin, margin, margin)
        self.layout_store.setValue("interface/home", enabled)
        self.sync_layout_action()
        self.pro_header.setVisible(not enabled)
        for shortcut in self.viewer.findChildren(QShortcut):
            if shortcut.key().toString() in ("Alt+Left", "Alt+Right"):
                shortcut.setEnabled(not enabled)
        if enabled:
            self.pro_viewer = self.viewer_state()
            self.pro_split = self.horizontal.saveState(), self.sidebar.saveState()
            if self.library is None:
                self.library = Library(self)
                self.centralWidget().layout().insertWidget(1, self.library)
            else:
                self.library.render()
            self.library.show()
            self.library.frame.setVisible(not self.isMaximized())
            self.library.tick()
        else:
            from crustel.ui.popup_menu import style_menu
            for child in self.menuBar().findChildren(QMenu):
                style_menu(child, None)
            self.library.remember()
            self.library.hide()
            self.library.frame.hide()
            self.viewer.set_library_photo(False)
            if self.viewer.avatar_editor is not None and self.library.active.page.kind == "manage":
                self.viewer.close_avatar_editor()
            self.horizontal.show()
            self.viewer.show()
            self.sidebar.setVisible(bool(self.sidebar.count()))
            for pane in self.panels:
                if not pane.isWindow():
                    pane.show()
            self.horizontal.restoreState(self.pro_split[0])
            self.sidebar.restoreState(self.pro_split[1])
            self.restore_viewer(self.pro_viewer)
        if native_switch:
            if maximized:
                self.showMaximized()
            self.library.frame.schedule_fit()
            apply_window_frame(self, self._frame_theme)
            self.update()
        elif visible:
            self.show()
        self.layout_store.sync()

    def open_library_window(self, page):
        from crustel.ui.home import Library
        window = Library(self, detached=True)
        window.setAttribute(Qt.WA_DeleteOnClose)
        window.setWindowTitle("Crustel")
        window.setWindowIcon(self.windowIcon())
        self.extra_windows.append(window)
        window.destroyed.connect(lambda: self.extra_windows.remove(window))
        window.resize(self.size())
        window.show()
        window.navigate(page)

    def open_work_page(self, page):
        self.set_home(True)
        self.library.navigate(page)
        self.raise_()
        self.activateWindow()

    def show_workspace(self, page):
        self.viewer.set_library_photo(page is not None and page.kind == "photo")
        self.horizontal.setVisible(page is not None)
        if page is None:
            return
        v, c = self.viewer, self.classifier
        kind = page.kind
        panel = c if kind == "manage" else None
        for pane in self.panels:
            if not pane.isWindow():
                pane.setVisible(pane is panel)
            elif pane is panel:
                pane.raise_()
        self.sidebar.setVisible(panel is not None and not panel.isWindow())
        if kind != "manage" and v.avatar_editor is not None:
            v.close_avatar_editor()
        if page.viewer and page.viewer[0] == v.scan_id and kind != "manage":
            self.restore_viewer(page.viewer)
            return
        v.history.clear()
        v.forward.clear()
        if kind == "photo":
            files = page.arg
            if page.photo in files:
                v.apply(("single", None, files, files.index(page.photo), {}, ()))
        elif kind == "sentence" and page.query:
            v.semantic_mode.setChecked(True)
            v.tag_input.setText(page.query)
            v.search_sentence(page.query)
        elif kind == "manage" and page.arg in c.face_groups:
            group = page.arg
            if c.face_load_job is not None or not c.run_btn.isEnabled() or c.face_pages.currentIndex():
                return
            c.faces.setChecked(True)
            c.avatar_parent = group
            c.similar_faces.setChecked(False)
            c.refresh_edited_faces([group], navigating=True)
            if group not in c.face_keys:
                return
            c.select_avatar(group)
            if page.section == "cover":
                c.pick_cover(c.face_keys.index(group))
            elif page.section == "merge":
                c.add_to_group(group)
            elif page.section == "similar":
                c.leave_avatars()
                c.similar_faces.setChecked(True)
                c.sort_faces()
            else:
                c.split_avatar(c.face_keys.index(group))


    def fit_face_grid(self):
        grid = self.classifier.face_strip
        if (self.face_grid_fitted or not grid.isVisible() or not grid.isWrapping()
                or self.sidebar.count() != 2):
            return
        self.face_grid_fitted = True
        # The outer splitter can leave both lists at their minimum heights.
        # Give the inner handle room to move on first display.
        self.classifier.layout_box.activate()
        minimum = self.classifier.minimumSizeHint().height()
        picker, analysis = self.sidebar.sizes()
        if analysis <= minimum:
            extra = max(64, grid.sizeHint().height() - grid.minimumHeight())
            target = minimum + extra
            self.sidebar.setSizes([max(1, picker + analysis - target), target])

    def default_geometry(self):
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        bounds = screen.availableGeometry()
        self.resize(min(1480, int(bounds.width()*.92)), min(960, int(bounds.height()*.9)))
        self.move(bounds.center() - self.rect().center())

    def restore_layout(self):
        store = self.layout_store
        self.default_geometry()
        self.classifier.face_check.setChecked(store.value("analysis/faces", True, type=bool))
        self.classifier.category_check.setChecked(store.value("analysis/categories", True, type=bool))
        mode = self.classifier.category_mode
        mode.setCurrentIndex(max(0, mode.findData(store.value("analysis/categoryView", "standard"))))
        expanded = store.value("analysis/faceGrid", True, type=bool)
        order = self.classifier.face_order
        order.setCurrentIndex(max(0, order.findData(store.value("analysis/faceOrder", "photos"))))
        self.classifier.expand_faces.setChecked(expanded)
        self.classifier.face_strip.grid_height = store.value("analysis/faceHeight", 0, type=int)
        self.classifier.toggle_face_grid(store.value("analysis/faceSize", 96, type=int))
        self.classifier.faces.setChecked(store.value("analysis/expanded", True, type=bool))
        self.classifier.face_minimum.setValue(store.value("analysis/minimumPhotos", 3, type=int))
        self.classifier.hide_sparse.setChecked(store.value("analysis/hideSparse", False, type=bool))
        self.classifier.toggle_faces()
        self.classifier.location.setChecked(store.value("analysis/categoriesExpanded", True, type=bool))
        self.classifier.update_location()
        self.viewer.translate_tags.setChecked(store.value("viewer/translateTags", False, type=bool))
        self.viewer.face_toggle.setChecked(store.value("viewer/face_boxes", True, type=bool))
        self.viewer.photo_order = store.value("viewer/photoOrder", "", type=str)
        self.viewer.folder_order = store.value("viewer/folderOrder", "", type=str)
        geometry = store.value("main")
        if isinstance(geometry, QByteArray):
            self.restoreGeometry(geometry)
        for key, splitter in (("columns", self.horizontal), ("panels", self.sidebar)):
            state = store.value(key)
            if isinstance(state, QByteArray):
                splitter.restoreState(state)
        for key, grid in self.thumbnail_grids.items():
            grid.restore_zoom(store.value(key, 0, type=int))
        self.restore_panels_on_show = True

    def save_layout(self):
        if self.layout_picker is not None:
            return
        store = self.layout_store
        store.setValue("main", self.saveGeometry())
        store.setValue("analysis/categories", self.classifier.category_check.isChecked())
        store.setValue("analysis/categoryView", self.classifier.category_mode.currentData())
        store.setValue("analysis/faces", self.classifier.face_check.isChecked())
        store.setValue("analysis/faceGrid", self.classifier.expand_faces.isChecked())
        store.setValue("analysis/faceOrder", self.classifier.face_order.currentData())
        store.setValue("viewer/photoOrder", self.viewer.photo_order)
        store.setValue("viewer/folderOrder", self.viewer.folder_order)
        store.setValue("analysis/faceHeight", self.classifier.face_strip.grid_height)
        store.setValue("analysis/faceSize", self.classifier.face_strip.iconSize().width())
        store.setValue("analysis/categoriesExpanded", self.classifier.location.isChecked())
        store.setValue("analysis/expanded", self.classifier.faces.isChecked())
        store.setValue("analysis/minimumPhotos", self.classifier.face_minimum.value())
        store.setValue("analysis/hideSparse", self.classifier.hide_sparse.isChecked())
        store.setValue("viewer/translateTags", self.viewer.translate_tags.isChecked())
        store.setValue("viewer/face_boxes", self.viewer.face_toggle.isChecked())
        for key, grid in self.thumbnail_grids.items():
            store.setValue(key, grid.zoom_level)
        # Detaching a pane removes its slot from the splitter.
        store.setValue("columns", self.pro_split[0] if self.home_enabled else
                       self.horizontal.saveState() if self.sidebar.count() else self.column_state)
        store.setValue("panels", self.pro_split[1] if self.home_enabled else self.sidebar.saveState() if self.sidebar.count() == 2 else self.panel_state)
        for key, pane in (("picker", self.picker), ("classifier", self.classifier)):
            if pane.isWindow():
                store.setValue(key, pane.saveGeometry())
            else:
                store.remove(key)
        store.sync()

    def reset_layout(self):
        if self.home_enabled:
            self.set_home(False)
        self.layout_store.clear()
        self.classifier.face_strip.grid_height = 0
        self.classifier.toggle_face_grid()
        self.layout_store.sync()
        for pane in self.panels:
            if pane.isWindow():
                self.toggle_panel(pane)
        self.showNormal()
        self.default_geometry()
        self.horizontal.setSizes(self.DEFAULT_COLUMNS)
        self.sidebar.setSizes(self.DEFAULT_PANELS)
        for grid in self.thumbnail_grids.values():
            grid.restore_zoom(0)

    def toggle_panel(self, pane):
        if pane.isWindow():
            pane.setWindowState(Qt.WindowNoState)
            self.sidebar.insertWidget(self.panels.index(pane), pane)
            # Remove the detached caption margin before restoring splitter sizes.
            pane.update_window_button()
            pane.layout_box.activate()
            pane.show()
            if self.sidebar.isHidden():
                self.sidebar.show()
                self.horizontal.restoreState(self.column_state)
            if self.sidebar.count() == 2:
                self.sidebar.restoreState(self.panel_state)
        else:
            if self.sidebar.count() == 2:
                self.panel_state = self.sidebar.saveState()
                self.panel_sizes = self.sidebar.sizes()
            else:
                self.column_state = self.horizontal.saveState()
            main = self.frameGeometry()
            bounds = pane.screen().availableGeometry()
            width = max(480, pane.width())
            height = max(400, self.panel_sizes[self.panels.index(pane)])
            pane.setParent(None, Qt.Window | Qt.FramelessWindowHint)
            pane.setWindowIcon(self.windowIcon())
            if not self.sidebar.count():
                self.sidebar.hide()
            pane.resize(min(width, bounds.width() - 16), min(height, bounds.height() - 48))
            gap = 12
            right_limit = bounds.right() + 1 - pane.width()
            bottom_limit = bounds.bottom() + 1 - pane.height()
            x = min(main.right() + 1 + gap, right_limit)
            y = max(bounds.top(), min(main.top(), bottom_limit))
            other = self.classifier if pane is self.picker else self.picker
            if other.isWindow() and not other.isMinimized():
                frame = other.frameGeometry()
                if frame.intersects(pane.rect().translated(x, y)):
                    below = frame.bottom() + 1 + gap
                    above = frame.top() - gap - pane.height()
                    if below <= bottom_limit:
                        y = below
                    elif above >= bounds.top():
                        y = above
                    elif frame.right() + 1 + gap <= right_limit:
                        x = frame.right() + 1 + gap
                    elif frame.left() - gap - pane.width() >= bounds.left():
                        x = frame.left() - gap - pane.width()
                    else:
                        # Keep both title bars reachable on small screens.
                        y = bottom_limit if frame.top() < bounds.center().y() else bounds.top()
            pane.move(max(bounds.left(), x), max(bounds.top(), y))
            pane.show()
            pane.update_window_button()

    def create_menus(self):
        self.file_menu = self.menuBar().addMenu("")
        self.theme_menu = self.menuBar().addMenu("")
        self.theme_groups = {}
        self.preview_menu = None
        self.preview_active = False
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.preview_theme)
        for field in ("theme", "light_theme", "dark_theme"):
            if field == "light_theme":
                self.theme_menu.addSeparator()
            menu = self.theme_menu if field == "theme" else self.theme_menu.addMenu("")
            menu.installEventFilter(self)
            if menu != self.theme_menu:
                menu.menuAction().hovered.connect(self.cancel_theme_preview)
            group = QActionGroup(menu)
            self.theme_groups[field] = group
            for theme in THEMES:
                icon = field.split("_")[0] if field != "theme" and theme == "system" else theme
                action = menu.addAction(theme_icon(icon), "")
                action.setData(theme)
                action.setCheckable(True)
                group.addAction(action)
                action.setChecked(theme == getattr(self.settings, field))
            group.hovered.connect(lambda action, key=field: self.queue_theme_preview(key, action))
            group.triggered.connect(lambda action, key=field: self.change_theme(key, action))
        self.help_menu = self.menuBar().addMenu("")
        self.cache_menu = QMenu(self.file_menu)
        self.translation_menu = QMenu(self.cache_menu)
        self.actions_by_key = {}
        for menu, key, callback, shortcut in (
            (self.file_menu, "common.settings", self.edit_settings, "Ctrl+,"),
            (self.file_menu, "runtime.title", lambda: configure(self), ""),
            (self.file_menu, "common.reload_images", self.reload, "F5"),
            (self.file_menu, "transfer.export", self.export_records, ""),
            (self.file_menu, "transfer.import", self.import_records, ""),
            (self.cache_menu, "cache.models", lambda: self.delete_cache("models"), ""),
            (self.cache_menu, "cache.results", lambda: self.delete_cache("results"), ""),
            (self.cache_menu, "cache.faces", lambda: self.delete_cache("faces"), ""),
            (self.translation_menu, "cache.translation_categories",
             lambda: self.delete_cache("translation_categories"), ""),
            (self.translation_menu, "cache.translation_tags",
             lambda: self.delete_cache("translation_tags"), ""),
            (self.translation_menu, "cache.translation_all",
             lambda: self.delete_cache("translation_all"), ""),
            (self.file_menu, "menu.reset_layout", self.reset_layout, ""),
            (self.help_menu, "menu.quick_help", self.quick_help, "F1"),
            (self.help_menu, "menu.manual", open_manual, ""),
            (self.help_menu, "menu.tutorial", self.tutorial.show, "Shift+F1"),
            (self.help_menu, "menu.licenses", self.licenses, ""),
            (self.help_menu, "menu.about", self.about, ""),
        ):
            if key == "runtime.title" and not (getattr(sys, "frozen", False) and MANIFEST.exists()):
                continue
            action = menu.addAction("")
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            if shortcut:
                action.setShortcut(shortcut)
            self.actions_by_key[key] = action

        self.cache_menu.addMenu(self.translation_menu)
        self.file_menu.insertMenu(self.actions_by_key["menu.reset_layout"], self.cache_menu)

    def quick_help(self):
        focus = QApplication.focusWidget()
        for pane in (self.classifier, self.picker, self.viewer):
            if focus is pane or (focus and pane.isAncestorOf(focus)):
                pane.show_help()
                return
        self.viewer.show_help()

    def cache_busy(self, kind):
        if (kind in ("models", "results") or kind.startswith("translation_")) \
                and self.classifier.naming_busy():
            return True
        if (not self.classifier.run_btn.isEnabled() or not self.picker.run_btn.isEnabled()
                or self.viewer.semantic_stop is not None):
            return True
        cleanup = getattr(self, "cleanup_job", None)
        return kind == "results" and ((cleanup is not None and not cleanup.done())
                                      or (bool(self.viewer.all_image_files) and not self.viewer.collection.ready))

    def delete_cache(self, kind):
        from crustel.core.cache_cleanup import cache_summary, clear_cache

        title = t("cache." + kind)
        settings = self.settings
        if self.cache_busy(kind):
            QMessageBox.information(self, title, t("cache.busy"))
            return
        try:
            count, size = cache_summary(settings, kind)
        except OSError as error:
            QMessageBox.warning(self, title, str(error))
            return
        translations = kind.startswith("translation_")
        if not count:
            QMessageBox.information(
                self, title, t("cache.empty_translations" if translations else "cache.empty"))
            return
        root = settings.cache_path().absolute()
        from crustel.analysis.category_names import DATABASE
        prompt = t("cache." + kind + "_prompt") + "\n\n" + t(
            "cache.confirm_translations" if translations else "cache.confirm",
            count=count, size=QLocale().formattedDataSize(size),
            path=root / "models" if kind == "models"
            else root / DATABASE if translations else root)
        if YesNoDialog.ask(self, title, prompt) != QMessageBox.Yes:
            return
        if settings is not self.settings or self.cache_busy(kind):
            QMessageBox.information(self, title, t("cache.busy"))
            return
        if kind in ("results", "faces"):
            self.picker.search_session.close()
        success = clear_cache(settings, kind=kind)
        if kind == "faces" and success:
            self.classifier.clear_face_data()
            self.picker.reset_searches()
        if kind == "results":
            # Refresh without triggering automatic analysis or recreating the header cache.
            self.picker.reset_searches()
            self.classifier.refresh_categories()
            self.viewer.clear_analysis_results()
            self.reload_tags()
        if kind.startswith("translation_") and success:
            # Drop the in-memory copies and retranslate from the kept model
            # and analysis results.
            if kind != "translation_tags":
                self.classifier.generated_titles = {}
                self.classifier.refresh_titles()
            if kind != "translation_categories":
                self.viewer.tag_names.translations.clear()
                self.viewer.update_tag_labels()
            self.classifier.schedule_naming()
        if success:
            QMessageBox.information(self, title, t("common.done"))
        else:
            QMessageBox.warning(self, title, t("uninstall.failed"))

    def export_records(self):
        title = t("transfer.export")
        name, _ = QFileDialog.getSaveFileName(self, title, "Crustel-collection.json", "JSON (*.json)")
        if not name:
            return
        try:
            export_collection(Path(name), self.viewer.collection, self.settings.image_roots)
        except (OSError, ValueError, TypeError) as error:
            QMessageBox.warning(self, title, str(error))
            return
        QMessageBox.information(self, title, t("common.done") + "\n" + name)

    def import_records(self):
        title = t("transfer.import")
        name, _ = QFileDialog.getOpenFileName(self, title, "", "JSON (*.json)")
        if not name:
            return
        library = self.viewer.collection
        try:
            roots, state, configured = read_collection(Path(name))
            targets = [p.absolute() for p in self.settings.image_roots]
            if configured != len(targets):
                QMessageBox.warning(self, title, t("transfer.roots", n=configured))
                return
            for folder in roots[configured:]:
                target = QFileDialog.getExistingDirectory(self, f"{title}  ·  {folder}")
                if not target:
                    return
                targets.append(Path(target))
            unpack_state(state, targets)  # Validate all relative paths before replacing any data.
            state["path_roots"] = list(map(str, targets))
            folders = "\n".join(f"{i}. {src}  →  {dst}" for i, (src, dst) in enumerate(zip(roots, targets), 1))
            backup = library.file.with_name(f"Crustel-backup-{datetime.now():%Y%m%d-%H%M%S-%f}.json")
            prompt = YesNoDialog(self, title, t("transfer.confirm", folders=folders, backup=backup))
            prompt.setTextFormat(Qt.PlainText)
            confirmed = prompt.exec() == QMessageBox.Yes
            prompt.deleteLater()
            if not confirmed:
                return
            library.file.parent.mkdir(parents=True, exist_ok=True)
            export_collection(backup, library, self.settings.image_roots)
            write_json(library.file, state)
        except (ValueError, TypeError, OverflowError, RecursionError):
            QMessageBox.warning(self, title, t("transfer.invalid"))
            return
        except OSError as error:
            QMessageBox.warning(self, title, str(error))
            return
        self.reload()
        QMessageBox.information(self, title, t("common.done") + "\n" + str(backup))

    def eventFilter(self, obj, event):
        if obj is self.preview_menu and event.type() in (QEvent.Leave, QEvent.Hide):
            self.cancel_theme_preview()
        return super().eventFilter(obj, event)

    def queue_theme_preview(self, field, action):
        self.preview_menu = self.theme_groups[field].parent()
        self.preview_field = field
        self.preview_action = action
        self.preview_timer.start(100)

    def preview_theme(self):
        menu = self.preview_menu
        if not menu or not menu.isVisible() or menu.activeAction() != self.preview_action:
            self.cancel_theme_preview()
            return
        self.preview_active = True
        theme = self.preview_action.data()
        if theme == "system" and self.preview_field != "theme":
            theme = "dark" if self.preview_field == "dark_theme" else "light"
        self.apply_current_theme(override=theme)

    def cancel_theme_preview(self):
        self.preview_timer.stop()
        self.preview_menu = None
        if self.preview_active:
            self.preview_active = False
            self.apply_current_theme()

    def showEvent(self, event):
        super().showEvent(event)
        apply_window_frame(self, self._frame_theme)
        if self.restore_panels_on_show:
            self.restore_panels_on_show = False
            for key, pane in (("picker", self.picker), ("classifier", self.classifier)):
                geometry = self.layout_store.value(key)
                if isinstance(geometry, QByteArray) and not geometry.isEmpty():
                    self.toggle_panel(pane)
                    if not pane.restoreGeometry(geometry):
                        self.toggle_panel(pane)

    def apply_current_theme(self, scheme=None, *, override=None):
        app = QApplication.instance()
        theme = override or self.settings.theme
        if theme == "system":
            if scheme is None:
                scheme = app.styleHints().colorScheme()
            dark = scheme == Qt.ColorScheme.Dark
            theme = self.settings.dark_theme if dark else self.settings.light_theme
            if theme == "system":
                theme = "dark" if dark else "light"
        self._frame_theme = theme
        apply_theme(app, theme)
        if hasattr(self, "viewer") and self.viewer.library_photo:
            self.viewer.refresh_photo_style()
        for window in [getattr(self, "library", None), *getattr(self, "extra_windows", ())]:
            if window:
                window.refresh_palette()
        if self.isVisible():
            apply_window_frame(self, theme)

    def change_theme(self, field, action):
        self.cancel_theme_preview()
        setattr(self.settings, field, action.data())
        self.apply_current_theme()
        save_settings(self.settings)
        self.refresh_theme_labels()

    def refresh_theme_labels(self):
        for field, group in self.theme_groups.items():
            for action in group.actions():
                key = action.data()
                if field != "theme" and key == "system":
                    key = "default"
                action.setText(t("theme." + key))
            if field != "theme":
                group.parent().setTitle(f"{t('menu.' + field)}  ·  {group.checkedAction().text()}")

    def change_language(self, index):
        self.settings.lang = set_language(self.lang.itemData(index))
        save_settings(self.settings)
        self.refresh_language()

    def refresh_language(self):
        self.setWindowTitle(t("app.title"))
        self.file_menu.setTitle(t("menu.file"))
        self.cache_menu.setTitle(t("cache.title"))
        self.translation_menu.setTitle(t("cache.translations"))
        self.theme_menu.setTitle(t("menu.theme"))
        self.refresh_theme_labels()
        self.help_menu.setTitle(t("menu.help"))
        for key, action in self.actions_by_key.items():
            action.setText(t(key))
        self.sync_layout_action()
        self.home_button.setText(t("home.home"))
        for window in [self.library, *self.extra_windows]:
            if window:
                window.refresh_language()
        self.reload_btn.setText(t("common.reload"))
        self.refresh_level()
        self.update_info()
        for pane in (self.viewer, self.picker, self.classifier, self.tutorial):
            pane.refresh_language()
        for pane in self.panels:
            pane.update_window_button()

    def refresh_level(self):
        library = self.viewer.collection
        book = library.state.get("hunt", {}) if library else {}
        self.room_btn.setText(f"Lv.{level(book)}  {t('hunt.room')}")
        self.room_btn.setToolTip(t("hunt.hint"))

    def show_room(self):
        room = TrophyRoom(self)
        room.exec()
        room.deleteLater()

    def update_info(self):
        images = self.settings.img_dir or t("settings.no_folder")
        if self.settings.extra_img_dirs:
            images += f" (+{len(self.settings.extra_img_dirs)})"
        summary = t("top.summary", img_dir=images,
                    cache_dir=self.settings.cache_path(), db_name=Path(self.settings.db_path()).name)
        self.info.setText(summary)
        self.info.setToolTip("\n".join((summary, *self.settings.extra_img_dirs)))

    def edit_settings(self):
        if self.home_enabled and not self.tutorial.isVisible():
            self.library.open_settings()
            return
        owner = self.tutorial if self.tutorial.isVisible() else self
        dialog = SettingsDialog(owner, self.settings, self)
        if dialog.exec() == QDialog.Accepted:
            self.apply_settings(dialog.values())
        dialog.deleteLater()

    def set_home_compact(self, enabled):
        if self.preferences.value("home/compact", False, type=bool) == enabled:
            return
        self.preferences.setValue("home/compact", enabled)
        for window in [self.library, *self.extra_windows]:
            if window:
                window.apply_density()

    def apply_settings(self, updated):
        if updated != self.settings:
            if (updated.viewer_profile, updated.viewer_custom) != (self.settings.viewer_profile,
                                                                  self.settings.viewer_custom):
                self.tasks.configure(resolve_limits(updated.viewer_profile, updated.viewer_custom))
                self.viewer.reset_prefetch()
                for grid in (self.viewer.grid, self.picker.grid, self.classifier.categories,
                             self.classifier.face_strip):
                    grid.images.trim_icons()
            limits = {name: getattr(updated, name) for name in
                      ("cpu_percent", "gpu_limit", "viewer_profile", "viewer_custom", "translation_model")}
            if replace(self.settings, **limits) == updated:
                # Re-label the existing albums without interrupting image analysis.
                renamed = self.settings.translation_model != updated.translation_model
                for name, value in limits.items():
                    setattr(self.settings, name, value)
                if renamed:
                    self.viewer.update_tag_translation()
                    self.classifier.generated_titles = {}
                    self.classifier.refresh_titles()
                    self.classifier.schedule_naming()
            else:
                self.settings = updated
                self.classifier.result_key = None
                self.reload()
            save_settings(updated)
        self.tutorial.settings_saved()

    def reload(self):
        self.image_stamps = {}
        if self.analysis_prompt is not None:
            self.analysis_prompt.reject()
        self.update_info()
        self.classifier.settings = self.picker.settings = self.settings
        self.viewer.reload(self.settings.image_roots, self.settings.cache_path())
        self.refresh_level()
        self.picker.reset_searches()
        self.picker.grid.images.icons.clear()
        self.classifier.refresh_categories()
        self.reload_tags(check_new=True)

    def clean_library(self):
        db = Path(self.settings.db_path())
        roots = self.settings.image_roots
        if not roots:
            return
        files = self.viewer.all_image_files
        self.cleanup_job = self.tasks.run(
            lambda: prune_library(db, roots, files), lambda _: None,
            lambda error: self.classifier.log.appendPlainText(str(error)))

    def can_poll_images(self):
        return (self.settings.auto_analyze and self.settings.image_roots
                and self.viewer.collection.ready and not self.tags_loading
                and self.classifier.run_btn.isEnabled() and not self.tutorial.isVisible()
                and self.analysis_prompt is None and not self.tasks.closed)

    def poll_images(self):
        if self.polling_images or not self.can_poll_images():
            return
        self.polling_images = True
        viewer = self.viewer
        generation = viewer.scan_id
        files = viewer.all_image_files
        roots, cache = self.settings.image_roots, self.settings.cache_path()
        previous = self.image_stamps
        sort_data = {}

        def stopped():
            return self.tasks.closed or generation != viewer.scan_id

        def scan():
            known = set(files)
            stamps = {}
            _, labels, _ = scan_images_and_groups(roots)
            for path in labels.keys() - known:
                if stopped():
                    return {}, {}, {}
                try:
                    if is_local_file(path):
                        stat = path.stat()
                        if stat.st_size:
                            stamps[path] = (stat.st_size, stat.st_mtime_ns)
                except OSError:
                    continue
            # Wait for copies to settle before handing the directory to the classifier.
            stable = sorted(path for path, stamp in stamps.items() if previous.get(path) == stamp)
            if not stable:
                return stamps, {}, {}
            info = scan_library(stable, cache, stopped, lambda _: None,
                                self.tasks.limits.headers, sort_data=sort_data)
            return stamps, labels, info

        def loaded(result):
            self.polling_images = False
            if stopped() or files is not viewer.all_image_files or not self.can_poll_images():
                return
            self.image_stamps, labels, info = result
            if info:
                viewer.sort_data.update(sort_data)
                viewer.add_images(labels, info)
                if any(path.absolute() not in viewer._tag_index for path in info):
                    self.classifier.start()

        def failed(error):
            self.polling_images = False
            if not stopped():
                viewer.log.appendPlainText(str(error))

        self.tasks.run(scan, loaded, failed)

    def check_new_images(self):
        if (self.pending_index is None
                or not self.viewer.all_image_files or self.tutorial.isVisible()):
            return
        index, self.pending_index = self.pending_index, None
        if not self.classifier.run_btn.isEnabled():
            return
        count = sum(path.absolute() not in index and is_local_file(path)
                    for path in self.viewer.all_image_files)
        if not count:
            return
        if self.settings.auto_analyze:
            self.classifier.start()
            return

        prompt = YesNoDialog(self, t("classifier.title"), t("classifier.new_images", count=count))
        auto = QCheckBox(t("settings.auto_analyze"))
        prompt.setCheckBox(auto)
        self.analysis_prompt = prompt

        def answered(result):
            self.analysis_prompt = None
            prompt.deleteLater()
            if result == QMessageBox.Yes and self.classifier.run_btn.isEnabled():
                if auto.isChecked():
                    self.settings.auto_analyze = True
                    save_settings(self.settings)
                self.classifier.start()

        prompt.finished.connect(answered)
        prompt.open()

    def reload_tags(self, *, check_new=False):
        self.pending_index = None
        self.tag_generation += 1
        generation = self.tag_generation
        if check_new:
            self.viewer.set_tag_index({})
        db = Path(self.settings.db_path())

        def loaded(index):
            if generation == self.tag_generation:
                self.tags_loading = False
                live = self.classifier.live
                if live is not None and live.settings is self.settings:
                    index.update(live.index)
                self.viewer.set_tag_index(index)
                if check_new:
                    self.pending_index = index
                    self.check_new_images()

        def failed(exc):
            if generation == self.tag_generation:
                self.tags_loading = False
                self.classifier.log.appendPlainText(str(exc))
                self.classifier.status.setText(t("classifier.db_unreadable"))

        self.tags_loading = bool(self.settings.image_roots) and db.is_file()
        if self.tags_loading:
            self.tasks.run(lambda: load_image_tags(db), loaded, failed)
        elif not check_new:
            self.viewer.set_tag_index({})
        else:
            self.pending_index = {}
            self.check_new_images()

    def about(self):
        version = t("about.version_commit", version=APP_VERSION, commit=_get_commit_id())
        QMessageBox.about(self, t("about.title"), "Crustel\n" + version + "\n" + t("about.license_label"))

    def licenses(self):
        try:
            if getattr(sys, "frozen", False):
                catalog = json.loads(_resource_path("licenses.json").read_text("utf8"))
            else:
                from crustel.core.license_catalog import collect_licenses
                catalog = collect_licenses()
        except Exception as exc:
            QMessageBox.warning(self, t("common.error"), str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(t("menu.licenses"))
        dialog.resize(800, 580)
        layout = QVBoxLayout(dialog)
        choices = ThemedComboBox()
        body = QPlainTextEdit()
        body.setReadOnly(True)
        choices.currentTextChanged.connect(lambda name: body.setPlainText(catalog.get(name, "")))
        choices.addItems(list(catalog))
        layout.addWidget(choices)
        layout.addWidget(body)
        dialog.exec()
        dialog.deleteLater()

    def open_library_gallery(self, files, caption):
        from crustel.ui.home import Page
        self.library.navigate(Page("subset", list(files), section=caption or "photos"))

    def update_library_photo(self, path):
        home = self.library
        if self.home_enabled and home and home.active.page.kind == "photo":
            home.active.page.photo = path
            home.tabs.setTabText(home.tabs.currentIndex(), path.name)

    def travel_library(self, forward):
        if self.home_enabled:
            home = self.library
            if not forward and not home.active.past and home.active.page.kind == "photo":
                from crustel.ui.home import Page
                home.navigate(Page("photos"))
            else:
                home.travel(forward)

    def mousePressEvent(self, event):
        if self.home_enabled and event.button() in (Qt.BackButton, Qt.ForwardButton):
            self.travel_library(event.button() == Qt.ForwardButton)
            return
        if event.button() == Qt.BackButton:
            self.viewer.navigate_back()
        elif event.button() == Qt.ForwardButton:
            self.viewer.navigate_forward()
        else:
            super().mousePressEvent(event)

    def closeEvent(self, event):
        self.image_timer.stop()
        for window in list(self.extra_windows):
            window.close()
        self.save_layout()
        for pane in self.panels:
            if pane.isWindow():
                self.toggle_panel(pane)
        self.tasks.stop()
        if self.picker.run_btn.isEnabled():
            self.picker.search_session.close()
        stop_child_processes()
        super().closeEvent(event)


def confirm_cache_cleanup():
    from crustel.core.cache_cleanup import clear_cache

    settings = load_settings()
    set_language(settings.lang)
    if YesNoDialog.ask(
        None, "Crustel", t("uninstall.cache", path=settings.cache_path().absolute()),
    ) == QMessageBox.Yes:
        if not clear_cache(settings):
            QMessageBox.warning(None, "Crustel", t("uninstall.failed"))


class WindowedStderr:
    """Keep tqdm writes safe in console-free builds, even during shutdown."""
    encoding = "utf-8"

    def __init__(self):
        self.lines = deque(maxlen=1200)

    def write(self, text):
        # Never call Qt while a worker holds tqdm's display lock.
        for line in text.replace("\x1b[A", "").splitlines():
            if line.strip():
                self.lines.append(line)
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False

    def forward_to(self, log):
        def drain():
            for _ in range(min(50, len(self.lines))):
                log.appendPlainText(self.lines.popleft())

        timer = QTimer(log)
        timer.timeout.connect(drain)
        timer.start(100)


def main():
    app = QApplication(sys.argv)
    app.setWindowIcon(_app_icon())
    app.setApplicationName("Crustel")
    app.setStyle("Fusion")
    if sys.argv[1:] == ["--uninstall-cache"]:
        confirm_cache_cleanup()
        return 0
    if sys.argv[1:] == ["--check-qt"]:
        import PySide6
        import shiboken6
        from PySide6.QtCore import qVersion
        from crustel.analysis.worker import _restore_redirected_stdio
        from crustel.ui.quick_library import check_components
        _restore_redirected_stdio()
        check_components()
        if sys.stdout:
            print(json.dumps({"PySide6": PySide6.__file__, "shiboken6": shiboken6.__file__,
                              "Qt": qVersion(), "platform": app.platformName()}))
        return 0
    if getattr(sys, "frozen", False) and MANIFEST.exists():
        manager = Runtimes()
        variant = manager.selected()
        if not variant or not manager.ready(variant) or (variant == "gpu" and recommended() != "gpu"):
            set_language(load_settings().lang)
            if not configure():
                return 0
            variant = manager.selected()
        # Category and tag translation runs in the GUI process, not --worker.
        manager.activate(variant)
    # PyInstaller console=False leaves stderr unset. A failed display()
    # can strand tqdm's lock and block the GUI during progress bar cleanup.
    if sys.stderr is None:
        sys.stderr = WindowedStderr()
    window = SingleWindowLauncher(choose_layout=True) if "--choose-layout" in sys.argv[1:] else SingleWindowLauncher()
    if isinstance(sys.stderr, WindowedStderr):
        sys.stderr.forward_to(window.classifier.log)
    app.styleHints().colorSchemeChanged.connect(window.apply_current_theme)
    window.show()
    return app.exec()
