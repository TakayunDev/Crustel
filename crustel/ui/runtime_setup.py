# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import subprocess
import sys
from PySide6.QtCore import QLockFile, QThread, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QLabel,
                               QMessageBox, QPushButton, QVBoxLayout)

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

        def report(size):
            nonlocal last
            if self.isInterruptionRequested():
                raise InterruptedError()
            percent = size * 100 // total
            if percent != last:
                last = percent
                self.progress.emit(percent)

        try:
            total = sum(p["size"] for p in self.manager.data[self.variant])
            if self.repair or not self.manager.ready(self.variant):
                self.manager.install(self.variant, report)
            report(total)
            subprocess.run([sys.executable, "--check-runtime", self.variant],
                           check=True, timeout=120, capture_output=True)
            report(total)
            self.manager.select(self.variant)
        except Exception as exc:
            self.error = exc


def configure(parent=None):
    manager = Runtimes()
    dialog = QDialog(parent)
    dialog.setWindowTitle(t("runtime.title"))
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(t("runtime.help")))
    choices = QComboBox()
    layout.addWidget(choices)
    status = QLabel()
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    repair = QPushButton(t("runtime.repair"))
    remove = QPushButton(t("runtime.remove"))
    buttons.addButton(repair, QDialogButtonBox.ActionRole)
    buttons.addButton(remove, QDialogButtonBox.ActionRole)
    layout.addWidget(buttons)
    preferred = recommended()
    variants = ("cpu", "gpu")

    def refresh(current):
        choices.clear()
        for variant in variants:
            size = sum(p["size"] for p in manager.data[variant]) / 1e6
            state = "✓" if manager.ready(variant) else f"{size:.0f} MB"
            hint = t("runtime.recommended") if variant == preferred else ""
            choices.addItem(f"{variant.upper()}  ·  {state}  {hint}", variant)
        choices.setCurrentIndex(variants.index(current))

    def update_buttons(*_):
        variant = choices.currentData()
        repair.setEnabled(bool(variant and manager.ready(variant)))
        remove.setEnabled(bool(variant and variant != manager.selected()))

    choices.currentIndexChanged.connect(update_buttons)
    selected = manager.selected()
    refresh("cpu" if selected == "gpu" and preferred == "cpu" else selected or preferred)
    lock = QLockFile(str(manager.root / "setup.lock"))
    lock.setStaleLockTime(0)

    def start(action):
        variant = choices.currentData()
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
