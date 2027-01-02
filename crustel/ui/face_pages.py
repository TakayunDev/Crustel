# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""In-panel navigation for face editing and nested photo previews."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from crustel.ui.qt_support import label


def face_workspace(owner, layout):
    owner.face_pages = QStackedWidget()
    layout.addWidget(owner.face_pages)
    home = QWidget()
    owner.face_pages.addWidget(home)
    content = QVBoxLayout(home)
    content.setContentsMargins(0, 0, 0, 0)
    return content


class FacePage(QDialog):
    def present(self, finished=None):
        stack = self.parentWidget().face_pages
        self.face_pages = stack
        previous = stack.currentWidget()
        initial_focus = self.focusWidget() or self
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = label(self.windowTitle())
        heading.setWordWrap(True)
        layout.addWidget(heading)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        layout.addWidget(scroll, 1)
        self.setWindowFlags(Qt.Widget)
        self.setFocusPolicy(Qt.StrongFocus)
        scroll.setWidget(self)

        def leave(result):
            stack.setCurrentWidget(previous)
            stack.removeWidget(page)
            parent_page = previous.findChild(FacePage)
            if parent_page:
                parent_page.setFocus()
            page.deleteLater()
            if finished:
                finished(result)

        self.finished.connect(leave)
        stack.addWidget(page)
        stack.setCurrentWidget(page)
        initial_focus.setFocus()
