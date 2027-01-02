# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import subprocess
import sys
from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtCore import QLockFile, QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMenu,
                               QMessageBox, QProgressBar, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from crustel.core.i18n_manager import t
from crustel.core.runtime import Runtimes, recommended


class Installer(QThread):
    progress = Signal(int)
    stage = Signal(str)

    def __init__(self, manager, variant, repair):
        super().__init__()
        self.manager = manager
        self.variant = variant
        self.repair = repair
        self.error = None

    def run(self):
        last = -1

        def checkpoint():
            if self.isInterruptionRequested():
                raise InterruptedError()

        def report(fraction):
            nonlocal last
            checkpoint()
            percent = int(fraction * 100)
            if percent != last:
                last = percent
                self.progress.emit(percent)

        try:
            if self.repair or not self.manager.ready(self.variant):
                self.stage.emit("download")
                self.manager.install(self.variant, report, on_extract=lambda: self.stage.emit("extract"))
            checkpoint()
            self.stage.emit("check")
            subprocess.run([sys.executable, "--check-runtime", self.variant],
                           check=True, timeout=120, capture_output=True)
            checkpoint()
            self.manager.select(self.variant)
        except Exception as exc:
            self.error = exc


class SetupProgress(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.steps = {}
        self.captions = {}
        self.row = row
        self.active_steps = []
        self.current = 0
        for key in ("download", "extract", "check"):
            column = QVBoxLayout()
            column.setSpacing(4)
            marker = QLabel()
            marker.setAlignment(Qt.AlignCenter)
            marker.setFixedSize(30, 30)
            caption = QLabel(t("runtime." + key))
            self.steps[key] = marker
            self.captions[key] = caption
            column.addWidget(marker, 0, Qt.AlignHCenter)
            column.addWidget(caption, 0, Qt.AlignHCenter)
            row.addLayout(column, 1)
        layout.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.bar)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        for index, (left, right) in enumerate(zip(self.active_steps, self.active_steps[1:])):
            color = QColor("#168458") if index < self.current else self.palette().mid().color()
            painter.setPen(QPen(color, 3))
            painter.drawLine(self.steps[left].geometry().center(), self.steps[right].geometry().center())

    def show_stage(self, stage, *, failed=False):
        if stage == "download" or (stage == "check" and self.isHidden()):
            self.active_steps = list(self.steps) if stage == "download" else ["check"]
            for index, (key, marker) in enumerate(self.steps.items()):
                self.row.setStretch(index, int(key in self.active_steps))
                marker.setVisible(key in self.active_steps)
                self.captions[key].setVisible(key in self.active_steps)
        self.stage = stage
        self.current = self.active_steps.index(stage) if stage else len(self.active_steps)
        for index, key in enumerate(self.active_steps):
            marker = self.steps[key]
            caption = self.captions[key]
            symbol = str(index + 1)
            color = "palette(mid)"
            text = "palette(window-text)"
            if index < self.current:
                symbol, color, text = "✓", "#168458", "white"
            elif index == self.current:
                symbol, color, text = ("×", "#c63737", "white") if failed else (symbol, "#245ac8", "white")
            marker.setText(symbol)
            marker.setStyleSheet(f"background: {color}; color: {text}; border-radius: 15px;"
                                 "font: bold 16px 'Segoe UI Symbol';")
            caption.setEnabled(index <= self.current)
            font = caption.font()
            font.setBold(index == self.current)
            caption.setFont(font)
        self.update()
        self.bar.setAccessibleName(t("runtime." + (stage or self.active_steps[-1])))
        if failed:
            self.bar.setRange(0, 100)
            self.bar.reset()
        elif stage in ("extract", "check"):
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(0 if stage else 100)
        self.show()


class ChoiceCard(QRadioButton):
    def __init__(self, name, description, preferred, parent, preview=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QRadioButton { background: palette(base); border: 2px solid palette(mid);
                           border-radius: 10px; padding-left: 14px; }
            QRadioButton:hover { border-color: palette(dark); }
            QRadioButton:focus { border-style: dashed; }
            QRadioButton:checked { border: 2px solid palette(highlight); background: rgba(64, 150, 235, 28); }
            QRadioButton::indicator { width: 17px; height: 17px; }
            QLabel { background: transparent; border: none; }
            QLabel#recommendation { background: palette(highlight); color: palette(highlighted-text);
                                    border-radius: 5px; padding: 2px 8px; }
        """)
        content = QHBoxLayout(self)
        content.setContentsMargins(46, 14, 18, 14)
        content.setSpacing(18)
        layout = QVBoxLayout()
        content.addLayout(layout, 1)
        layout.setSpacing(6)
        if preview is not None:
            content.addWidget(preview)
            layout.addStretch()
        header = QHBoxLayout()
        header.setSpacing(12)
        title = QLabel(name)
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        header.addWidget(title)
        if preferred:
            badge = QLabel(t("runtime.recommended"))
            badge.setObjectName("recommendation")
            header.addWidget(badge)
            name += " " + badge.text()
        self.setAccessibleName(name)
        header.addStretch()
        self.state = QLabel()
        header.addWidget(self.state)
        layout.addLayout(header)
        self.detail = QLabel(description)
        self.detail.setWordWrap(preview is not None)
        layout.addWidget(self.detail)
        if preview is not None:
            layout.addStretch()
        self.setAccessibleDescription(description)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)

    def sizeHint(self):
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)


class RuntimeCard(ChoiceCard):
    def __init__(self, variant, preferred, parent):
        name = "CPU" if variant == "cpu" else "NVIDIA GPU"
        super().__init__(name, t("runtime." + variant), preferred, parent)
        self.variant = variant

    def set_ready(self, ready):
        self.state.setText(t("runtime.installed" if ready else "runtime.missing"))
        self.setAccessibleDescription(self.state.text() + " " + self.detail.text())


def configure(parent=None):
    manager = Runtimes()
    dialog = QDialog(parent)
    dialog.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[2] / "assets/crustel.ico")))
    dialog.setWindowTitle(t("runtime.title"))
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(12)
    layout.addWidget(QLabel(t("runtime.help")))
    preferred = recommended()
    choices = QWidget()
    stack = QVBoxLayout(choices)
    stack.setContentsMargins(0, 0, 0, 0)
    stack.setSpacing(10)
    cards = {v: RuntimeCard(v, v == preferred, choices) for v in ("cpu", "gpu")}
    for card in cards.values():
        stack.addWidget(card)
    layout.addWidget(choices)
    status = QLabel()
    layout.addWidget(status)
    progress = SetupProgress()
    progress.hide()
    layout.addWidget(progress)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    primary = buttons.button(QDialogButtonBox.Ok)
    cancel_button = buttons.button(QDialogButtonBox.Cancel)
    cancel_button.setText(t("common.cancel"))
    manage = QPushButton(t("runtime.manage"))
    manage.setAutoDefault(False)
    menu = QMenu(manage)
    repair = menu.addAction(t("runtime.repair"))
    remove = menu.addAction(t("runtime.remove"))
    manage.setMenu(menu)
    footer = QHBoxLayout()
    footer.addWidget(manage)
    footer.addStretch()
    footer.addWidget(buttons)
    layout.addLayout(footer)

    def current_variant():
        return next(v for v, card in cards.items() if card.isChecked())

    def update_buttons():
        variant = current_variant()
        ready = manager.ready(variant)
        primary.setText(t("runtime.use" if ready else "runtime.install"))
        removable = variant != manager.selected() and manager.has_files(variant)
        repair.setVisible(ready)
        remove.setVisible(removable)
        manage.setVisible(ready or removable)

    def refresh(current):
        for variant, card in cards.items():
            card.set_ready(manager.ready(variant))
        cards[current].setChecked(True)
        cards[current].setFocus()
        update_buttons()

    for card in cards.values():
        card.toggled.connect(lambda checked: checked and update_buttons())
    selected = manager.selected()
    refresh("cpu" if selected == "gpu" and preferred == "cpu" else selected or preferred)
    lock = QLockFile(str(manager.root / "setup.lock"))
    lock.setStaleLockTime(0)

    def start(action):
        variant = current_variant()
        try:
            manager.root.mkdir(parents=True, exist_ok=True)
            if not lock.tryLock(0):
                status.setText(t("runtime.busy"))
                return
            if action == "remove":
                try:
                    if QMessageBox.question(dialog, dialog.windowTitle(),
                                            t("runtime.remove") + f" {variant.upper()}?") == QMessageBox.Yes:
                        manager.remove(variant)
                        refresh(variant)
                finally:
                    lock.unlock()
                return
        except OSError as exc:
            QMessageBox.warning(dialog, dialog.windowTitle(), str(exc))
            return

        job = Installer(manager, variant, action == "repair")
        dialog.job = job
        choices.setEnabled(False)
        primary.hide()
        manage.hide()
        cancel_button.setText(t("classifier.stop"))
        status.hide()

        def finished():
            lock.unlock()
            if job.error is None:
                progress.show_stage(None)
                buttons.hide()
                QTimer.singleShot(450, dialog, dialog.accept)
                return
            choices.setEnabled(True)
            primary.show()
            cancel_button.setEnabled(True)
            cancel_button.setText(t("common.cancel"))
            refresh("cpu" if variant == "gpu" and isinstance(job.error, subprocess.SubprocessError)
                    else variant)
            status.clear()
            status.show()
            if not isinstance(job.error, InterruptedError):
                progress.show_stage(progress.stage, failed=True)
                QMessageBox.warning(dialog, dialog.windowTitle(),
                                    t("runtime.failed") + "\n" + str(job.error))
            progress.hide()

        job.stage.connect(progress.show_stage)
        job.progress.connect(progress.bar.setValue)
        job.finished.connect(finished)
        job.start()

    def cancel():
        if hasattr(dialog, "job") and dialog.job.isRunning():
            cancel_button.setEnabled(False)
            cancel_button.setText(t("classifier.stopping"))
            dialog.job.requestInterruption()
        else:
            dialog.reject()

    buttons.accepted.connect(lambda: start("select"))
    buttons.rejected.connect(cancel)
    repair.triggered.connect(lambda: start("repair"))
    remove.triggered.connect(lambda: start("remove"))
    result = dialog.exec()
    if hasattr(dialog, "job"):
        dialog.job.requestInterruption()
        dialog.job.wait()
    return bool(result)
