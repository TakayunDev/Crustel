# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import subprocess
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtCore import QLockFile, QThread, Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from crustel.core.i18n_manager import t
from crustel.core.runtime import Runtimes, recommended


class Installer(QThread):
    progress = Signal(int)

    def __init__(self, manager, variant, repair):
        super().__init__()
        self.manager = manager
        self.variant = variant
        self.repair = repair
        self.error = None

    def run(self):
        last = -1

        def report(fraction):
            nonlocal last
            if self.isInterruptionRequested():
                raise InterruptedError()
            percent = int(fraction * 100)
            if percent != last:
                last = percent
                self.progress.emit(percent)

        try:
            if self.repair or not self.manager.ready(self.variant):
                self.manager.install(self.variant, report)
            report(1)
            subprocess.run([sys.executable, "--check-runtime", self.variant],
                           check=True, timeout=120, capture_output=True)
            report(1)
            self.manager.select(self.variant)
        except Exception as exc:
            self.error = exc


class RuntimeCard(QRadioButton):
    def __init__(self, variant, preferred, parent):
        super().__init__(parent)
        self.variant = variant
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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(46, 14, 18, 14)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(12)
        name = "CPU" if variant == "cpu" else "NVIDIA GPU"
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
        self.detail = QLabel(t("runtime." + variant))
        layout.addWidget(self.detail)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_ready(self, ready):
        self.state.setText(t("runtime.installed" if ready else "runtime.missing"))
        self.setAccessibleDescription(self.state.text() + " " + self.detail.text())

    def sizeHint(self):
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)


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
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    repair = QPushButton(t("runtime.repair"))
    remove = QPushButton(t("runtime.remove"))
    buttons.addButton(repair, QDialogButtonBox.ActionRole)
    buttons.addButton(remove, QDialogButtonBox.ActionRole)
    layout.addWidget(buttons)
    buttons.button(QDialogButtonBox.Cancel).setText(t("common.cancel"))

    def current_variant():
        return next(v for v, card in cards.items() if card.isChecked())

    def update_buttons():
        variant = current_variant()
        ready = manager.ready(variant)
        buttons.button(QDialogButtonBox.Ok).setText(t("runtime.use" if ready else "runtime.install"))
        repair.setEnabled(ready)
        remove.setEnabled(variant != manager.selected())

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
        buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        remove.setEnabled(False)
        repair.setEnabled(False)
        status.setText("…")

        def finished():
            lock.unlock()
            if job.error is None:
                dialog.accept()
                return
            choices.setEnabled(True)
            buttons.button(QDialogButtonBox.Ok).setEnabled(True)
            refresh("cpu" if variant == "gpu" and isinstance(job.error, subprocess.SubprocessError)
                    else variant)
            status.clear()
            if not isinstance(job.error, InterruptedError):
                QMessageBox.warning(dialog, dialog.windowTitle(),
                                    t("runtime.failed") + "\n" + str(job.error))

        job.progress.connect(lambda n: status.setText(f"{n}%" if n < 100 else t("runtime.check")))
        job.finished.connect(finished)
        job.start()

    def cancel():
        if hasattr(dialog, "job") and dialog.job.isRunning():
            dialog.job.requestInterruption()
        else:
            dialog.reject()

    buttons.accepted.connect(lambda: start("select"))
    buttons.rejected.connect(cancel)
    repair.clicked.connect(lambda: start("repair"))
    remove.clicked.connect(lambda: start("remove"))
    result = dialog.exec()
    if hasattr(dialog, "job"):
        dialog.job.requestInterruption()
        dialog.job.wait()
    return bool(result)
