# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Crustel desktop entry point. Workers never initialize Qt."""
import json
from pathlib import Path
import subprocess
import sys

if __name__ == "__main__" and sys.argv[1:2] == ["--worker"]:
    from crustel_worker import main as run_worker
    run_worker(sys.argv[2:])
    raise SystemExit(0)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCursor, QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QSizePolicy, QSplitter,
    QVBoxLayout, QWidget,
)

from analysis_panes import ClassifierPane, PickerPane
from app_logic import stop_child_processes
from config_manager import LauncherSettings, load_settings, save_settings, TAG_MODELS
from i18n_manager import set_language, t
from image_tags import load_image_tags
from qt_support import Tasks, button, label, row
from theme_manager import apply_theme
from tutorial import Tutorial
from ui_panes import ViewerPane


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
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_dir / relative_path


def _load_app_version() -> str:
    """Read the displayed application version from its JSON config file."""
    try:
        version_data = json.loads(
            _resource_path("app_version.json").read_text(encoding="utf-8")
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
            cwd=Path(__file__).resolve().parent,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class SettingsDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowTitle(t("settings.title"))
        self.setMinimumWidth(620)
        self.lang = settings.lang
        form = QFormLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setVerticalSpacing(12)
        self.images = QLineEdit(settings.img_dir)
        self.cache = QLineEdit(settings.cache_dir)
        self.db = QLineEdit(settings.db_name)
        for key, entry in [("img_dir", self.images), ("cache_dir", self.cache)]:
            browse = button(t("common.browse"), lambda field=entry: self.browse(field))
            form.addRow(t("settings." + key), row(entry, browse))
        form.addRow(t("settings.db_name"), self.db)
        self.model = QComboBox()
        self.model.addItems(TAG_MODELS)
        self.model.setCurrentText(settings.tag_model)
        form.addRow(t("settings.tag_model"), self.model)
        hint = label(t("settings.tag_model_hint"), muted=True)
        hint.setWordWrap(True)
        form.addRow(hint)
        form.addRow(row(None, button(t("common.cancel"), self.reject),
                        button(t("common.save"), self.accept, True)))

    def browse(self, entry):
        path = QFileDialog.getExistingDirectory(self, t("common.select"), entry.text())
        if path:
            entry.setText(path)

    def values(self):
        return LauncherSettings(self.images.text(), self.cache.text(), self.db.text(),
                                self.lang, self.model.currentText()).normalized()


class SingleWindowLauncher(QMainWindow):
    def __init__(self, settings=None, first_run=True):
        super().__init__()
        self.settings = settings or load_settings()
        set_language(self.settings.lang)
        self.setWindowIcon(QIcon(str(_resource_path("assets/crustel.ico"))))
        self.tasks = Tasks(self)
        self.tag_generation = 0
        self.viewer = ViewerPane(self.tasks)
        self.classifier = ClassifierPane(self.tasks)
        self.picker = PickerPane(self.tasks, self.classifier, self.viewer)
        self.tutorial = Tutorial(self, self.edit_settings)
        self.viewer.similar.connect(self.picker.search)
        self.picker.openResults.connect(
            lambda items, index, single: self.viewer.show_search_results(items, index, single=single))
        self.classifier.selected.connect(self.viewer.show_category)
        self.classifier.classified.connect(self.reload_tags)
        self.create_menus()
        self.lang = QComboBox()
        for code, name in LANGUAGE_NAMES.items():
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(self.lang.findData(self.settings.lang))
        self.lang.activated.connect(self.change_language)
        self.info = label(muted=True)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.reload_btn = button("", self.reload)
        central = QWidget()
        self.setCentralWidget(central)
        box = QVBoxLayout(central)
        box.addWidget(row(label("Crustel", heading=True), self.info, self.reload_btn, self.lang))
        self.horizontal = horizontal = QSplitter()
        self.sidebar = vertical = QSplitter(Qt.Vertical)
        for splitter in (horizontal, vertical):
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(8)
        horizontal.addWidget(self.viewer)
        horizontal.addWidget(vertical)
        self.panels = (self.picker, self.classifier)
        for pane in self.panels:
            vertical.addWidget(pane)
            pane.toggle_window.connect(lambda pane=pane: self.toggle_panel(pane))
        horizontal.setSizes([860, 455])
        vertical.setSizes([500, 250])
        box.addWidget(horizontal, 1)
        self.refresh_language()
        self.reload()
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        bounds = screen.availableGeometry()
        self.resize(min(1480, int(bounds.width()*.92)), min(960, int(bounds.height()*.9)))
        self.move(bounds.center() - self.rect().center())
        if first_run:
            QTimer.singleShot(0, self.tutorial.show_first_run)

    def toggle_panel(self, pane):
        if pane.isWindow():
            pane.setWindowState(Qt.WindowNoState)
            self.sidebar.insertWidget(self.panels.index(pane), pane)
            pane.show()
            if self.sidebar.isHidden():
                self.sidebar.show()
                self.horizontal.setSizes(self.column_sizes)
            if self.sidebar.count() == 2:
                self.sidebar.setSizes(self.panel_sizes)
        else:
            if self.sidebar.count() == 2:
                self.panel_sizes = self.sidebar.sizes()
            else:
                self.column_sizes = self.horizontal.sizes()
            position = pane.mapToGlobal(pane.rect().topLeft())
            bounds = pane.screen().availableGeometry()
            width = max(480, pane.width())
            height = max(400, self.panel_sizes[self.panels.index(pane)])
            pane.setParent(None, Qt.Window)
            pane.setWindowIcon(self.windowIcon())
            if not self.sidebar.count():
                self.sidebar.hide()
            pane.resize(min(width, bounds.width() - 16), min(height, bounds.height() - 48))
            x = min(position.x(), bounds.right() - pane.width() - 16)
            y = min(position.y(), bounds.bottom() - pane.height() - 48)
            other = self.classifier if pane is self.picker else self.picker
            if other.isWindow() and other.frameGeometry().intersects(pane.rect().translated(x, y)):
                frame = other.frameGeometry()
                if frame.left() - bounds.left() >= pane.width() + 24:
                    x = frame.left() - pane.width() - 24
                else:
                    x = min(frame.right() + 16, bounds.right() - pane.width() - 16)
            pane.move(max(bounds.left(), x), max(bounds.top(), y))
            pane.show()
        pane.update_window_button()

    def create_menus(self):
        self.file_menu = self.menuBar().addMenu("")
        self.help_menu = self.menuBar().addMenu("")
        self.actions_by_key = {}
        for menu, key, callback, shortcut in (
            (self.file_menu, "common.settings", self.edit_settings, "Ctrl+,"),
            (self.file_menu, "common.reload_images", self.reload, "F5"),
            (self.help_menu, "menu.tutorial", self.tutorial.show, "F1"),
            (self.help_menu, "menu.licenses", self.licenses, ""),
            (self.help_menu, "menu.about", self.about, ""),
        ):
            action = menu.addAction("")
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            if shortcut:
                action.setShortcut(shortcut)
            self.actions_by_key[key] = action

    def change_language(self, index):
        self.settings.lang = set_language(self.lang.itemData(index))
        save_settings(self.settings)
        self.refresh_language()

    def refresh_language(self):
        self.setWindowTitle(t("app.title"))
        self.file_menu.setTitle(t("menu.file"))
        self.help_menu.setTitle(t("menu.help"))
        for key, action in self.actions_by_key.items():
            action.setText(t(key))
        self.reload_btn.setText(t("common.reload"))
        self.update_info()
        for pane in (self.viewer, self.picker, self.classifier, self.tutorial):
            pane.refresh_language()
        for pane in self.panels:
            pane.update_window_button()

    def update_info(self):
        summary = t("top.summary", img_dir=self.settings.img_dir,
                    cache_dir=self.settings.cache_path(), db_name=Path(self.settings.db_path()).name)
        self.info.setText(summary)
        self.info.setToolTip(summary)

    def edit_settings(self):
        owner = self.tutorial if self.tutorial.isVisible() else self
        dialog = SettingsDialog(owner, self.settings)
        if dialog.exec() == QDialog.Accepted:
            updated = dialog.values()
            if updated != self.settings:
                self.settings = updated
                self.classifier.result_key = None
                save_settings(updated)
                self.reload()
            self.tutorial.settings_saved()
        dialog.deleteLater()

    def reload(self):
        self.update_info()
        self.classifier.settings = self.picker.settings = self.settings
        self.viewer.reload(self.settings.img_dir, self.settings.cache_path())
        self.picker.reset_searches()
        self.picker.grid.images.icons.clear()
        self.classifier.refresh_categories()
        self.reload_tags()

    def reload_tags(self):
        self.tag_generation += 1
        generation = self.tag_generation
        self.viewer.set_tag_index({})
        db = Path(self.settings.db_path())

        def loaded(index):
            if generation == self.tag_generation:
                self.viewer.set_tag_index(index)

        def failed(exc):
            if generation == self.tag_generation:
                self.classifier.log.appendPlainText(str(exc))
                self.classifier.status.setText(t("classifier.db_unreadable"))

        if db.is_file():
            self.tasks.run(lambda: load_image_tags(db), loaded, failed)

    def about(self):
        version = t("about.version_commit", version=APP_VERSION, commit=_get_commit_id())
        QMessageBox.about(self, t("about.title"), "Crustel\n" + version + "\n" + t("about.license_label"))

    def licenses(self):
        try:
            if getattr(sys, "frozen", False):
                catalog = json.loads(_resource_path("licenses.json").read_text("utf8"))
            else:
                from license_catalog import collect_licenses
                catalog = collect_licenses()
        except Exception as exc:
            QMessageBox.warning(self, t("common.error"), str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(t("menu.licenses"))
        dialog.resize(800, 580)
        layout = QVBoxLayout(dialog)
        choices = QComboBox()
        body = QPlainTextEdit()
        body.setReadOnly(True)
        choices.currentTextChanged.connect(lambda name: body.setPlainText(catalog.get(name, "")))
        choices.addItems(list(catalog))
        layout.addWidget(choices)
        layout.addWidget(body)
        dialog.exec()
        dialog.deleteLater()

    def mousePressEvent(self, event):
        if event.button() == Qt.BackButton:
            self.viewer.navigate_back()
        elif event.button() == Qt.ForwardButton:
            self.viewer.navigate_forward()
        else:
            super().mousePressEvent(event)

    def closeEvent(self, event):
        for pane in self.panels:
            if pane.isWindow():
                self.toggle_panel(pane)
        self.tasks.stop()
        stop_child_processes()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Crustel")
    app.setStyle("Fusion")
    apply_theme(app)
    if sys.argv[1:] == ["--check-qt"]:
        import PySide6
        import shiboken6
        from PySide6.QtCore import qVersion
        from crustel_worker import _restore_redirected_stdio
        _restore_redirected_stdio()
        if sys.stdout:
            print(json.dumps({"PySide6": PySide6.__file__, "shiboken6": shiboken6.__file__,
                              "Qt": qVersion(), "platform": app.platformName()}))
        return 0
    app.styleHints().colorSchemeChanged.connect(lambda scheme: apply_theme(app))
    window = SingleWindowLauncher()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
