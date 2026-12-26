# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Window-modal walkthrough with per-step reference images."""

from dataclasses import replace
from html import escape
from pathlib import Path
from random import sample
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget
from crustel.ui.folder_controls import FolderControls
from crustel.ui.tutorial_coach import TutorialCoach
from crustel.ui.qt_support import LogButton, button, label, row, stop_button

from crustel.core.config_manager import DEFAULT_CACHE_DIR
from crustel.core.app_logic import run_tutorial_samples
from crustel.core.i18n_manager import t
from crustel.ui.tutorial_preview import TutorialPreview, load_samples


SEEN_FILE = DEFAULT_CACHE_DIR.parent / "tutorial-seen"
STEPS = ("folder", "samples", "tags", "semantic", "similar", "dates", "faces", "face_click",
         "metadata", "world", "cache", "analysis")


def step_text(step, example=""):
    return t(
        f"tutorial.{step}.body",
        file=t("menu.file"), settings=t("common.settings"),
        add=t("settings.add_folder"), samples=t("tutorial.samples"),
        save=t("common.save"), classifier=t("classifier.title"),
        next=t("common.done"), run=t("classifier.run"),
        similar=t("viewer.ctx_find_similar"), results=t("picker.title"),
        tags=t("viewer.tags"), back=t("common.back"),
        metadata=t("viewer.metadata"), world=t("common.open_world"),
        faces=t("faces.run"), semantic=t("viewer.semantic"), dates=t("viewer.dates"),
        today=t("viewer.today"), period=t("viewer.date_range"), cache=t("cache.title"),
        example=example, boxes=t("viewer.face_boxes"),
    )


class Tutorial(QDialog, FolderControls):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowModality(Qt.WindowModal)
        self.resize(800, 600)
        self.index = 0
        self.store = parent.layout_store
        self.completed = set(self.store.value("tutorial/completed", "", type=str).split(",")) & set(STEPS)
        self.contents = button("", self.show_contents)
        self.badge = label()
        self.badge.setStyleSheet("color: palette(link); font-weight: bold;")
        self.progress = QProgressBar()
        self.progress.setRange(0, len(STEPS))
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.heading = label(heading=True)
        self.body = label()
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.body.linkActivated.connect(lambda link: settings() if link == "folders" else None)
        self.preview = TutorialPreview(parent.viewer)
        self.preview.practice.tried.connect(self.mark_done)
        self.preview.faceTried.connect(self.mark_done)
        self.sample_job = None
        self.sample_cancel = None
        self.sample_pending = []
        self.sample_errors = []
        self.samples_done = False
        self.sample_timer = QTimer(self)
        self.sample_timer.setSingleShot(True)
        self.sample_timer.timeout.connect(self.analyze_samples)
        self.sample_status = label()
        self.sample_status.setWordWrap(True)
        self.sample_button = button("", self.toggle_samples)
        self.sample_actions = row(self.sample_button, self.sample_status, None)
        parent.viewer.images_loaded.connect(self.refresh_samples)
        self.previous = button("", lambda: self.go(self.index - 1))
        self.next = button("", lambda: self.go(self.index + 1), True)
        self.folder_status = label()
        self.folder_status.setWordWrap(True)
        self.folder_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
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
        self.confirm = button("", self.confirm_folder, True)
        self.build_folder_panel(parent.settings)
        for control in (self.empty_folder, self.add_btn, self.change_btn, self.remove_btn,
                        self.save_btn, self.cancel_btn, self.sample_button, self.confirm):
            control.setCursor(Qt.PointingHandCursor)
        model = self.folders.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.dataChanged, model.modelReset):
            signal.connect(self.folder_changed)
        self.dismiss = button("", self.close)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.addWidget(row(self.heading, None, self.badge, self.contents))
        layout.addWidget(self.progress)
        layout.addWidget(self.body)
        layout.addWidget(self.folder_status)
        layout.addWidget(self.folder_panel, 1)
        layout.addWidget(self.run)
        layout.addWidget(self.analysis_actions)
        layout.addWidget(self.analysis_status)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.sample_actions)
        layout.addWidget(self.log, 1)
        self.coach = TutorialCoach(self)
        self.hint_button = button("", lambda: self.coach.advance(manual=True))
        self.navigation = row(self.previous, self.hint_button, None, self.dismiss, self.confirm, self.next)
        layout.addWidget(self.navigation)
        self.refresh_language()

    def operation_panel(self):
        target = self.coach.target
        for panel in (self.folder_panel, self.preview, self.sample_actions, self.navigation):
            if target and panel.isAncestorOf(target):
                return panel
        return self.preview

    def confirm_folder(self):
        if self.folder_exists():
            self.mark_done()
        self.go(1)

    def mark_done(self, step=None):
        self.completed.add(step or STEPS[self.index])
        self.store.setValue("tutorial/completed", ",".join(sorted(self.completed)))
        if step is None or step == STEPS[self.index]:
            self.coach.automatic = False
            self.coach.restart()

    def show_contents(self):
        menu = QMenu(self)
        resume = self.store.value("tutorial/page", "", type=str)
        if resume in STEPS and resume != STEPS[self.index]:
            menu.addAction(t("tutorial.resume") + " · " + t(f"tutorial.{resume}.title"),
                           lambda: self.go(STEPS.index(resume)))
            menu.addSeparator()
        for index, step in enumerate(STEPS):
            prefix = "✓ " if step in self.completed else ""
            menu.addAction(f"{prefix}{index+1}   " + t(f"tutorial.{step}.title"),
                           lambda checked=False, i=index: self.go(i))
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(self.contents.mapToGlobal(self.contents.rect().bottomLeft()))

    def build_folder_panel(self, settings):
        self.init_folder_controls(settings, primary=True)
        self.folder_panel = QWidget()
        self.folder_panel.setObjectName("tutorialFolders")
        self.folder_panel.setStyleSheet("""
            QWidget#tutorialFolders { background: palette(base); }
            QLabel#settingsHeading { font-size: 18px; font-weight: bold; }
            QLabel#folderHeading { font-size: 15px; font-weight: bold; }
            QWidget#folderDivider { background: palette(mid); }
            QPushButton { font-size: 15px; border-radius: 0; }
            QPushButton#emptyFolder, QListWidget {
                background: palette(window); border: 2px solid palette(mid);
                text-align: left; padding-left: 10px; font-size: 15px;
            }
            QPushButton#emptyFolder:hover, QPushButton#emptyFolder:focus {
                border-color: palette(highlight);
            }
        """)
        panel = QVBoxLayout(self.folder_panel)
        panel.setContentsMargins(24, 16, 24, 16)
        panel.setSpacing(0)
        self.settings_heading = label()
        self.settings_heading.setObjectName("settingsHeading")
        panel.addWidget(self.settings_heading)
        panel.addSpacing(12)
        divider = QWidget()
        divider.setObjectName("folderDivider")
        divider.setFixedHeight(1)
        panel.addWidget(divider)
        panel.addStretch()
        self.folder_heading = label()
        self.folder_heading.setObjectName("folderHeading")
        self.folder_heading.setBuddy(self.folders)
        panel.addWidget(self.folder_heading)
        panel.addSpacing(6)
        self.empty_folder = button("", self.add_folder)
        self.empty_folder.setObjectName("emptyFolder")
        self.empty_folder.setFixedHeight(40)
        self.folders.setMinimumHeight(40)
        self.folders.setMaximumHeight(92)
        self.folders.setTextElideMode(Qt.ElideMiddle)
        self.folders.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.add_btn.setFixedSize(160, 40)
        self.folder_fields = row(self.empty_folder, self.folders, self.add_btn)
        self.folder_fields.layout().setSpacing(14)
        self.folder_fields.layout().setAlignment(self.add_btn, Qt.AlignTop)
        panel.addWidget(self.folder_fields)
        panel.addSpacing(6)
        panel.addStretch()
        panel.addSpacing(6)
        self.save_btn = button("", self.save_folders, True)
        self.cancel_btn = button("", self.restore_folders)
        for control in (self.save_btn, self.cancel_btn):
            control.setFixedSize(150, 40)
        actions = row(self.change_btn, self.remove_btn, None, self.save_btn, self.cancel_btn)
        actions.layout().setSpacing(12)
        panel.addWidget(actions)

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

    def showEvent(self, event):
        super().showEvent(event)
        QApplication.instance().installEventFilter(self.coach)
        self.restore_folders()
        self.refresh_samples()

    def restore_folders(self):
        self.reset_folders(self.parent().settings)
        self.folder_changed()

    def folder_changed(self):
        settings = self.parent().settings
        dirty = replace(settings, **self.folder_values()).image_roots != settings.image_roots
        populated = bool(self.folders.count())
        self.folder_fields.setFixedHeight(40 + 26 * min(2, max(0, self.folders.count() - 1)))
        self.empty_folder.setVisible(not populated)
        self.folders.setVisible(populated)
        self.change_btn.setVisible(populated)
        self.remove_btn.setVisible(populated)
        self.confirm.setEnabled(not dirty and (not settings.image_roots or self.folder_exists()))
        self.contents.setEnabled(not dirty and not self.navigation_locked())
        self.sample_button.setEnabled(bool(self.sample_pending) or
                                      (not dirty and bool(self.preview.samples) and not self.samples_done))
        self.update_coach()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.coach.setGeometry(self.rect())

    def update_coach(self):
        if not self.isVisible():
            self.coach.point_to()
            return
        self.refresh_examples()
        self.hint_button.setVisible(True)
        automatic = STEPS[self.index] not in self.completed
        if self.index == 0:
            settings = self.parent().settings
            if replace(settings, **self.folder_values()).image_roots != settings.image_roots:
                self.coach.point_to(self.save_btn, t("tutorial.coach.save"))
            elif not self.folders.count():
                self.coach.point_to(self.add_btn, t("tutorial.coach.add"))
            elif not self.confirm.isEnabled():
                self.coach.point_to(self.change_btn, t("tutorial.folder.setup"))
            else:
                self.coach.point_to(self.confirm, t("tutorial.coach.next"), automatic=automatic)
        elif STEPS[self.index] == "samples" and not self.sample_pending and not self.sample_errors:
            if self.samples_done:
                self.coach.point_to()
            elif self.sample_button.isEnabled():
                self.coach.point_to(self.sample_button, t("tutorial.coach.try"), automatic=automatic)
            else:
                self.coach.point_to()
        elif self.preview.practice.step and not self.sample_pending:
            practice = self.preview.practice
            target = practice.hint_target()
            self.coach.point_to(target, t("tutorial.try." + practice.step), automatic=automatic)
        else:
            self.coach.point_to()
        self.hint_button.setVisible(self.coach.target is not None)

    def refresh_examples(self):
        step = STEPS[self.index]
        if step == "analysis":
            self.badge.setText(t("tutorial.optional"))
        elif step not in ("folder", "cache") and not self.preview.samples:
            self.badge.setText(t("tutorial.guide"))
        else:
            self.badge.setText(t("tutorial.practice"))
        if step == "semantic":
            example = self.preview.build_example()
            if example:
                self.body.setText(step_text(step, example))
            elif self.samples_done:
                self.body.setText(t("tutorial.samples.empty"))
            else:
                self.body.setText(t("tutorial.semantic.pending", samples=t("tutorial.samples")))
        elif step == "samples":
            ready = self.samples_done or ("faces" in self.sample_pending and "tags" not in self.sample_pending
                                          and any(self.preview.scores(p) for p in self.preview.samples))
            self.body.setText(self.preview.tag_explanation() if ready else step_text(step))
        self.preview.update()

    def save_folders(self):
        window = self.parent()
        updated = replace(window.settings, **self.folder_values())
        if updated != window.settings:
            window.apply_settings(updated)

    def clear_samples(self):
        self.stop_sample_analysis()
        self.coach.point_to()
        self.preview.practice.clear()
        self.preview.names.clear()
        self.samples_done = False
        for results in self.preview.results.values():
            results.clear()
        if self.sample_job:
            self.sample_job.cancel()
            self.sample_job = None
        self.preview.samples = []
        self.sample_button.setEnabled(False)
        self.update_coach()
        self.preview.update()

    def refresh_samples(self):
        if not self.isVisible():
            return
        self.clear_samples()
        viewer = self.parent().viewer
        files = viewer.all_image_files
        if not files:
            if STEPS[self.index] == "cache":
                self.preview.show_step("cache")
                self.update_coach()
            return
        paths = sample(files, min(12, len(files)))

        def loaded(samples):
            if self.sample_job is job:
                self.sample_job = None
                self.preview.samples = samples
                self.preview.show_step(STEPS[self.index])
                self.preview.update()
                self.folder_changed()

        job = self.parent().tasks.run(lambda: load_samples(paths), loaded)
        self.sample_job = job

    def stop_sample_analysis(self):
        self.sample_timer.stop()
        self.sample_pending.clear()
        self.sample_errors.clear()
        if self.sample_cancel:
            self.sample_cancel.set()
            self.sample_cancel = None
        self.sample_status.hide()
        self.sample_button.setText(t("tutorial.samples"))
        self.update_coach()

    def toggle_samples(self):
        if self.sample_pending:
            self.stop_sample_analysis()
            return
        self.sample_errors.clear()
        self.sample_pending = list(self.preview.results)
        self.update_coach()
        self.sample_button.setText(t("classifier.stop"))
        self.sample_status.hide()
        self.analyze_samples()

    def analyze_samples(self):
        window = self.parent()
        if not self.isVisible() or self.sample_cancel or not self.preview.samples:
            return
        if not self.sample_pending:
            self.sample_button.setText(t("tutorial.samples"))
            self.sample_status.setText(t("common.done"))
            self.sample_status.show()
            self.samples_done = not self.sample_errors
            if self.samples_done:
                self.mark_done("samples")
            self.folder_changed()
            if self.sample_errors:
                self.sample_status.setText(t("common.error") + " · " + " / ".join(self.sample_errors))
            return
        kind = self.sample_pending[0]
        if (not self.classifier.run_btn.isEnabled() or
                (window.tags_loading if kind == "tags" else self.classifier.face_load_job is not None)):
            self.sample_timer.start(350)
            return
        results = self.preview.results[kind]
        known = (window.viewer._tag_index if kind == "tags"
                 else getattr(self.classifier.face_groups, "faces", {}))
        paths = [photo.path for photo in self.preview.samples
                 if photo.path not in results and
                 (photo.path.absolute() if kind == "tags" else photo.path) not in known]
        self.preview.update()
        if not paths:
            self.sample_pending.pop(0)
            self.analyze_samples()
            return
        cancel = self.sample_cancel = Event()
        settings = window.settings
        title = t("viewer.tags" if kind == "tags" else "faces.tab")
        self.sample_status.setText(title + " · " + t("tutorial.analyzing", count=len(paths)))
        self.sample_status.show()

        def done(data):
            if cancel is not self.sample_cancel:
                return
            self.sample_cancel = None
            self.sample_pending.pop(0)
            results.update(data)
            step = STEPS[self.index]
            practice = self.preview.practice
            if step == kind or (step == "semantic" and not practice.stop and not practice.query.isModified()):
                self.preview.show_step(step)
            self.refresh_examples()
            if len(data) < len(paths):
                self.sample_errors.append(title)
            self.preview.update()
            self.analyze_samples()

        window.tasks.run(lambda: run_tutorial_samples(settings, kind, paths, cancel),
                         done, lambda error: done({}))

    def settings_saved(self):
        if self.isVisible():
            self.restore_folders()
            self.refresh_language()
            self.refresh_samples()

    def go(self, index):
        if self.navigation_locked():
            return
        if self.index == 0 and index == 1 and self.parent().settings.image_roots and not self.folder_exists():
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
        self.preview.practice.cancel()
        self.stop_sample_analysis()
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
        self.preview.setVisible(not show and self.index != 0)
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

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self.coach)
        self.store.setValue("tutorial/page", STEPS[self.index])
        self.clear_samples()
        super().hideEvent(event)

    def refresh_analysis(self):
        analysis = STEPS[self.index] == "analysis"
        running = self.navigation_locked()
        # The setup instructions mention skipping, which is unavailable during a run.
        self.body.setVisible(not running)
        self.previous.setEnabled(self.index > 0 and not running)
        if self.index != 0:
            self.contents.setEnabled(not running)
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
        self.run.setEnabled(not running and bool(self.parent().settings.image_roots))
        self.run.setText(t("classifier.run"))
        if not self.parent().settings.image_roots:
            self.analysis_status.setText(t("settings.no_folder"))
            self.analysis_status.show()
            return
        if running:
            self.run.setText(f"{t('classifier.running_status')} {self.classifier.progress.value()}%")
        elif self.classifier.result_key:
            self.analysis_status.setText(t(self.classifier.result_key))
            self.analysis_status.show()

    def refresh_language(self):
        step = STEPS[self.index]
        self.setWindowTitle(t("menu.tutorial"))
        self.heading.setText(t(f"tutorial.{step}.title"))
        self.heading.setWordWrap(True)
        self.contents.setText(f"{self.index + 1} / {len(STEPS)}  ·  " + t("tutorial.contents") + "  ▾")
        self.progress.setValue(self.index + 1)
        self.hint_button.setText(t("tutorial.hint"))
        first = self.index == 0
        self.body.setTextFormat(Qt.RichText if first else Qt.PlainText)
        body = step_text(step)
        if first:
            body = f'{escape(body)}<br><a href="folders">{escape(t("tutorial.folder.setup"))}</a>'
        self.body.setText(body)
        self.coach.point_to()
        self.preview.show_step(step)
        self.sample_actions.setVisible(step in ("folder", "samples", "tags", "faces", "face_click", "semantic")
                                       or bool(self.sample_pending))
        self.sample_button.setText(t("classifier.stop" if self.sample_pending else "tutorial.samples"))
        self.refresh_log()
        self.refresh_analysis()
        self.folder_status.setVisible(first)
        self.folder_panel.setVisible(first)
        self.confirm.setVisible(first)
        self.next.setVisible(not first)
        self.previous.setVisible(not first)
        if first:
            self.settings_heading.setText(t("common.settings"))
            self.folder_heading.setText(t("settings.img_dir"))
            self.empty_folder.setText(t("settings.no_folder"))
            self.folders.setAccessibleName(t("settings.img_dir"))
            self.add_btn.setText(t("settings.add_folder"))
            self.change_btn.setText(t("common.browse"))
            self.remove_btn.setText(t("settings.remove_folder"))
            self.save_btn.setText(t("common.save"))
            self.cancel_btn.setText(t("common.cancel"))
            path = self.parent().settings.img_dir
            exists = self.folder_exists()
            if not path:
                self.folder_status.setText(t("settings.no_folder"))
            else:
                self.folder_status.setText(
                    f"{t('settings.img_dir')} {path}" if exists else t("common.folder_not_found", path=path)
                )
            self.confirm.setText(t("tutorial.folder.confirm" if path else "tutorial.next"))
            self.folder_changed()
        self.previous.setText(t("common.back"))
        self.next.setText(t("common.done" if self.index == len(STEPS)-1 else "tutorial.next"))
        self.dismiss.setText(t("tutorial.close"))
        self.update_coach()
