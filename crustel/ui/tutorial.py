# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Window-modal walkthrough with per-step reference images."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QPlainTextEdit, QVBoxLayout
from crustel.ui.qt_support import LogButton, button, label, row, stop_button

from crustel.core.config_manager import DEFAULT_CACHE_DIR
from crustel.core.i18n_manager import t
from crustel.ui.tutorial_preview import TutorialPreview


SEEN_FILE = DEFAULT_CACHE_DIR.parent / "tutorial-seen"
STEPS = ("folder", "analysis", "similar", "tags", "metadata", "world")


def step_text(step):
    return t(
        f"tutorial.{step}.body",
        file=t("menu.file"), settings=t("common.settings"),
        folder=t("settings.img_dir").rstrip(":： "), browse=t("common.browse"),
        save=t("common.save"), classifier=t("classifier.title"),
        next=t("tutorial.next"), run=t("classifier.run"),
        similar=t("viewer.ctx_find_similar"), results=t("picker.title"),
        tags=t("viewer.tags"), back=t("common.back"),
        metadata=t("viewer.metadata"), world=t("common.open_world"),
    )


class Tutorial(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowModality(Qt.WindowModal)
        self.resize(720, 520)
        self.index = 0
        self.heading = label(heading=True)
        self.body = label()
        self.body.setWordWrap(True)
        self.preview = TutorialPreview()
        self.previous = button("", lambda: self.go(self.index - 1))
        self.next = button("", lambda: self.go(self.index + 1), True)
        self.folder_status = label()
        self.folder_status.setWordWrap(True)
        self.folder_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.settings = button("", settings, True)
        self.settings.setMinimumHeight(42)
        self.classifier = parent.classifier
        self.log_toggle = LogButton()
        self.log_toggle.toggled.connect(self.refresh_log)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setDocument(self.classifier.log.document())
        self.log.textChanged.connect(self.follow_log)
        self.run = button("", self.start_analysis, True)
        self.run.setMinimumHeight(42)
        self.stop = stop_button(self.classifier.cancel)
        self.background = button("", self.continue_to_search)
        self.analysis_actions = row(None, self.background, self.log_toggle, self.stop)
        self.analysis_status = label()
        self.analysis_status.setWordWrap(True)
        self.classifier.state_changed.connect(self.refresh_analysis)
        self.classifier.progress.valueChanged.connect(self.refresh_analysis)
        self.confirm = button("", lambda: self.go(1))
        self.dismiss = button("", self.close)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.addWidget(self.heading)
        layout.addWidget(self.folder_status)
        layout.addWidget(self.settings)
        layout.addWidget(self.run)
        layout.addWidget(self.analysis_actions)
        layout.addWidget(self.analysis_status)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.log, 1)
        layout.addWidget(self.body)
        layout.addWidget(row(None, self.previous, self.confirm, self.next, self.dismiss))
        self.refresh_language()

    def show_first_run(self):
        if SEEN_FILE.is_file():
            return
        self.show()
        try:
            SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            SEEN_FILE.touch()
        except OSError:
            # A read-only profile must not prevent startup.
            pass

    def show(self):
        if not self.isVisible():
            self.go(0)
        super().show()
        self.raise_()

    def settings_saved(self):
        if self.isVisible() and self.index == 0:
            self.go(1)

    def go(self, index):
        if self.navigation_locked():
            return
        if self.index == 0 and index == 1 and not self.folder_exists():
            self.refresh_language()
            return
        if index >= len(STEPS):
            self.close()
            return
        self.index = max(index, 0)
        self.refresh_language()

    def folder_exists(self):
        path = self.parent().settings.img_dir.strip()
        return bool(path) and Path(path).is_dir()

    def continue_to_search(self):
        if self.navigation_locked():
            self.index = STEPS.index("similar")
            self.refresh_language()

    def start_analysis(self):
        self.log_toggle.setChecked(True)
        self.classifier.start()

    def follow_log(self):
        bar = self.log.verticalScrollBar()
        if bar.value() >= bar.maximum() - 1 and not self.log.textCursor().hasSelection():
            bar.setValue(bar.maximum())

    def refresh_log(self):
        analysis = STEPS[self.index] == "analysis"
        show = analysis and self.log_toggle.isChecked()
        self.analysis_actions.setVisible(analysis)
        self.log.setPlaceholderText(t("tutorial.analysis.empty_log"))
        self.log_toggle.refresh_language()
        self.preview.setVisible(not show)
        self.log.setVisible(show)
        if show:
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())

    def navigation_locked(self):
        return STEPS[self.index] == "analysis" and not self.classifier.run_btn.isEnabled()

    def reject(self):
        # QDialog handles Escape independently of the window's close event.
        if not self.navigation_locked():
            super().reject()

    def closeEvent(self, event):
        if self.navigation_locked():
            event.ignore()
            return
        super().closeEvent(event)

    def refresh_analysis(self):
        analysis = STEPS[self.index] == "analysis"
        running = self.navigation_locked()
        # The setup instructions mention skipping, which is unavailable during a run.
        self.body.setVisible(not running)
        self.previous.setEnabled(self.index > 0 and not running)
        self.next.setEnabled(not running)
        self.dismiss.setEnabled(not running)
        self.stop.setVisible(running)
        self.background.setVisible(running)
        self.background.setText(t("worker.background"))
        stopping = self.classifier.cancel_event.is_set()
        self.stop.setEnabled(not stopping)
        self.stop.setText(t("classifier.stopping") if stopping else "■  " + t("classifier.stop"))
        self.run.setVisible(analysis)
        self.analysis_status.hide()
        if not analysis:
            return
        self.run.setEnabled(not running)
        self.run.setText(t("classifier.run"))
        if running:
            self.run.setText(f"{t('classifier.running_status')} {self.classifier.progress.value()}%")
        elif self.classifier.result_key:
            self.analysis_status.setText(t(self.classifier.result_key))
            self.analysis_status.show()

    def refresh_language(self):
        step = STEPS[self.index]
        self.setWindowTitle(t("menu.tutorial"))
        self.heading.setText(f"{self.index + 1} / {len(STEPS)}     " + t(f"tutorial.{step}.title"))
        self.body.setText(step_text(step))
        self.preview.show_step(step)
        self.refresh_log()
        self.refresh_analysis()
        first = self.index == 0
        self.folder_status.setVisible(first)
        self.settings.setVisible(first)
        self.confirm.setVisible(first)
        self.next.setVisible(not first)
        self.previous.setVisible(not first)
        if first:
            path = self.parent().settings.img_dir
            exists = self.folder_exists()
            self.folder_status.setText(
                f"{t('settings.img_dir')} {path}" if exists else t("common.folder_not_found", path=path)
            )
            self.settings.setText(t("tutorial.folder.setup"))
            self.confirm.setText(t("tutorial.folder.confirm"))
            self.confirm.setEnabled(exists)
        self.previous.setText(t("common.back"))
        self.next.setText(t("common.done" if self.index == len(STEPS)-1 else "tutorial.next"))
        self.dismiss.setText(t("tutorial.close"))
