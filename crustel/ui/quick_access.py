# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Library bookmarks, shown below the global search box."""
import base64
import json
from functools import partial

from PySide6.QtCore import QMimeData, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QDrag, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QAbstractItemView, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton,
                               QSizePolicy, QToolTip, QVBoxLayout, QWidget)

from shiboken6 import isValid

from crustel.ui.popup_menu import SHADOW, popup_menu
from crustel.core.i18n_manager import t
from crustel.ui.qt_support import button, label, row


SHORTCUT = "Ctrl+Shift+B"
DEFAULTS = ("photos", "favorites", "folders", "people", "categories", "worlds", "organize")
OPTIONS = DEFAULTS + ("memories", "awards", "room", "similar", "month")
# All paths use the same 24-unit stroke grid, including the larger home cards.
PATHS = {
    "photos": "M3 4H21V20H3Z M3 16L9 10L15 16L18 13L21 16 M16 8a1 1 0 1 0 .01 0",
    "favorites": "M12 21L4 13C-3 6 7 0 12 7C17 0 27 6 20 13Z",
    "folders": "M2 6Q2 4 4 4H9L12 7H20Q22 7 22 9V18Q22 20 20 20H4Q2 20 2 18Z M2 10H22",
    "people": "M13 8a4 4 0 1 1 -8 0a4 4 0 1 1 8 0 M2 20C2 12 16 12 16 20 M16 5Q22 8 16 11 M18 14Q22 15 22 20",
    "categories": "M3 3H12L22 13L13 22L3 12Z M9 8a1 1 0 1 1 -2 0a1 1 0 1 1 2 0",
    "worlds": "M22 12a10 10 0 1 1 -20 0a10 10 0 1 1 20 0 M2 12H22 M12 2C6 7 6 17 12 22C18 17 18 7 12 2",
    "organize": "M10 3Q11 11 19 12Q11 13 10 21Q9 13 1 12Q9 11 10 3Z M19 2V8 M16 5H22",
    "memories": "M22 12a10 10 0 1 1 -20 0a10 10 0 1 1 20 0 M12 6V12L16 15",
    "awards": "M6 3H18V9C18 18 6 18 6 9Z M6 5H2Q2 12 7 12 M18 5H22Q22 12 17 12 M12 16V21 M7 21H17",
    "room": "M22 12a10 10 0 1 1 -20 0a10 10 0 1 1 20 0 M17 7L14 14L7 17L10 10Z",
    "similar": "M17 10a7 7 0 1 1 -14 0a7 7 0 1 1 14 0 M15 15L22 22",
    "month": "M3 5H21V21H3Z M3 10H21 M8 3V7 M16 3V7",
    "edit": "M4 16L17 3L21 7L8 20L3 21Z M14 6L18 10",
}
COLORS = {"favorites": "#ea618b", "memories": "#e99640", "folders": "#518dec",
          "awards": "#d5a12a", "room": "#9772e6"}


def svg(key, color):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 24 24">'
            f'<path d="{PATHS[key]}" fill="none" stroke="{color}" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round"/></svg>').encode()


def collection_icon(key):
    return "data:image/svg+xml;base64," + base64.b64encode(svg(key, COLORS[key])).decode()


RAIL_DRAG = "application/x-crustel-quick-access"


class RailButton(QPushButton):
    """Keep ordinary clicks while allowing a drag to reorder the rail."""
    def __init__(self, key, callback):
        super().__init__()
        self.key = key
        self.press = None
        self.setAutoDefault(False)
        self.clicked.connect(lambda checked=False: callback())

    def mousePressEvent(self, event):
        self.press = event.position().toPoint() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self.press is not None and event.buttons() & Qt.LeftButton
                and (event.position().toPoint() - self.press).manhattanLength() >= QApplication.startDragDistance()):
            hotspot = self.press
            self.press = None
            self.setDown(False)
            mime = QMimeData()
            mime.setData(RAIL_DRAG, self.key.encode("utf-8"))
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.setPixmap(self.grab())
            drag.setHotSpot(hotspot)
            drag.exec(Qt.MoveAction)
            if isValid(drag):
                drag.deleteLater()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.press = None
        super().mouseReleaseEvent(event)


class QuickAccess(QWidget):
    def __init__(self, library):
        super().__init__(library)
        self.library = library
        self.store = library.host.preferences
        self.setObjectName("quickAccess")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(40)
        box = QHBoxLayout(self)
        box.setContentsMargins(22, 0, 22, 2)
        box.setSpacing(4)
        box.addStretch()
        self.buttons = {}
        self.person_icons = {}
        self.icon_jobs = {}
        self.drop_x = None
        self.setAcceptDrops(True)
        self.overflow = button("»", self.show_overflow)
        self.add = button("＋", self.add_menu)
        self.edit = button("", self.edit_items)
        for control in (self.overflow, self.add, self.edit):
            control.setFixedSize(34, 34)
            box.addWidget(control)
        self.editor = QWidget(library)
        panel = QVBoxLayout(self.editor)
        panel.setContentsMargins(24, 4, 24, 8)
        self.hint = label("", muted=True)
        self.hint.setWordWrap(True)
        panel.addWidget(self.hint)
        self.items = QListWidget()
        self.items.setDragDropMode(QAbstractItemView.InternalMove)
        self.items.setDefaultDropAction(Qt.MoveAction)
        self.items.setFixedHeight(176)
        panel.addWidget(self.items)
        self.reset = button("", lambda: self.populate(DEFAULTS))
        self.cancel = button("", self.editor.hide)
        self.save = button("", self.save_items, True)
        panel.addWidget(row(self.reset, None, self.cancel, self.save))
        self.editor.hide()
        self.reload()

    def reload(self):
        try:
            data = json.loads(self.store.value("quick/access", "{}"))
            self.pins = {key: text for key, text in data.get("pins", {}).items()
                         if isinstance(text, str) and (key.startswith("folder:") or
                            (key.startswith("person:") and key[7:].isdecimal()))}
            if data.get("roots") != list(map(str, self.library.roots)):
                self.pins.clear()
            self.order = list(dict.fromkeys(k for k in data.get("order", DEFAULTS)
                                            if k in OPTIONS or k in self.pins))
        except (ValueError, TypeError, AttributeError):
            self.order, self.pins = list(DEFAULTS), {}
        self.refresh()

    def persist(self, order):
        data = dict(order=order, pins=self.pins, roots=list(map(str, self.library.roots)))
        self.store.setValue("quick/access", json.dumps(data, ensure_ascii=False))
        for window in self.library.windows():
            window.rail.reload()

    def name(self, key):
        from crustel.ui.home import Page
        if key.startswith("person:"):
            group = int(key.split(":", 1)[1])
            if group in self.library.pane.face_groups:
                return self.library.pane.face_title(group)
        if key in self.pins:
            return self.pins[key]
        return self.library.caption(Page(key))

    def icon(self, key):
        if key in self.person_icons:
            return self.person_icons[key][1]
        kind = "people" if key.startswith("person:") else "folders" if key.startswith("folder:") else key
        pixmap = QPixmap()
        color = COLORS.get(kind, self.palette().windowText().color().name())
        pixmap.loadFromData(svg(kind, color), "SVG")
        return QIcon(pixmap)

    def refresh(self):
        for b in self.buttons.values():
            self.layout().removeWidget(b)
            b.hide()
            b.deleteLater()
        self.buttons.clear()
        self.person_icons = {k: v for k, v in self.person_icons.items() if k in self.order}
        self.icon_jobs = {k: v for k, v in self.icon_jobs.items() if k in self.order}
        for key in self.order:
            name = self.name(key)
            b = RailButton(key, lambda k=key: self.open(k))
            b.setText(b.fontMetrics().elidedText(name, Qt.ElideRight, 165).replace("&", "&&"))
            b.setIcon(self.icon(key))
            b.setIconSize(QSize(22, 22) if key.startswith("person:") else QSize(18, 18))
            b.setFixedHeight(30 if self.library.compact else 36)
            b.setToolTip(key[7:] if key.startswith("folder:") else name)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, k=key: self.remove_menu(k))
            self.layout().insertWidget(len(self.buttons), b)
            self.buttons[key] = b
            if key.startswith("person:"):
                self.request_person_icon(key)
        self.edit.setIcon(self.icon("edit"))
        self.overflow.setToolTip(t("home.shortcuts"))
        self.add.setToolTip(t("home.pin"))
        self.edit.setToolTip(t("home.edit_access"))
        self.hint.setText(t("home.arrange") + "  " + t("home.pin_hint"))
        self.reset.setText(t("menu.reset_layout"))
        self.cancel.setText(t("common.cancel"))
        self.save.setText(t("common.save"))
        self.sync()

    def request_person_icon(self, key):
        group = int(key.split(":", 1)[1])
        albums = self.library.pane.face_groups
        if group not in albums or not albums[group][1]:
            self.person_icons.pop(key, None)
            self.icon_jobs.pop(key, None)
            self.buttons[key].setIcon(self.icon(key))
            return
        source = self.library.portrait(group)
        cached = self.person_icons.get(key)
        if cached and cached[0] == source:
            self.buttons[key].setIcon(cached[1])
            return
        if key in self.icon_jobs and self.icon_jobs[key][0] == source:
            return
        self.person_icons.pop(key, None)
        self.buttons[key].setIcon(self.icon(key))
        token = object()
        self.icon_jobs[key] = (source, token)
        from crustel.ui.quick_library import load_thumbnail

        def loaded(image):
            if not isValid(self) or self.icon_jobs.get(key) != (source, token):
                return
            self.icon_jobs.pop(key, None)
            if key not in self.buttons or image is None or image.isNull():
                return
            pixmap = QPixmap(48, 48)
            pixmap.fill(Qt.transparent)
            scaled = QPixmap.fromImage(image).scaled(48, 48, Qt.KeepAspectRatioByExpanding,
                                                     Qt.SmoothTransformation)
            with QPainter(pixmap) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                mask = QPainterPath()
                mask.addRoundedRect(QRectF(0, 0, 48, 48), 10, 10)
                painter.setClipPath(mask)
                painter.drawPixmap((48 - scaled.width()) // 2, (48 - scaled.height()) // 2, scaled)
            pixmap.setDevicePixelRatio(2)
            icon = QIcon(pixmap)
            self.person_icons[key] = (source, icon)
            self.buttons[key].setIcon(icon)
            for i in range(self.items.count()):
                item = self.items.item(i)
                if item.data(Qt.UserRole) == key:
                    item.setIcon(icon)

        tasks = self.library.host.tasks
        tasks.run(partial(load_thumbnail, source, 48), loaded, lambda error: loaded(None),
                  executor=tasks.thumbnails)

    def drag_key(self, event):
        if not event.mimeData().hasFormat(RAIL_DRAG):
            return None
        try:
            key = bytes(event.mimeData().data(RAIL_DRAG)).decode("utf-8")
        except UnicodeError:
            return None
        return key if key in self.buttons and event.source() in (None, self.buttons[key]) else None

    def drop_position(self, key, x):
        order = [k for k in self.order if k != key]
        visible = [(k, b) for k, b in self.buttons.items() if k != key and not b.isHidden()]
        for k, b in visible:
            if x < b.geometry().center().x():
                return order.index(k), b.geometry().left() - 2
        if visible:
            k, b = visible[-1]
            return order.index(k) + 1, b.geometry().right() + 2
        return self.order.index(key), self.buttons[key].geometry().left()

    def move_key(self, key, index):
        if key not in self.order:
            return
        order = [k for k in self.order if k != key]
        order.insert(index, key)
        if order != self.order:
            self.persist(order)

    def dragEnterEvent(self, event):
        if self.drag_key(event):
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        key = self.drag_key(event)
        if key:
            _, self.drop_x = self.drop_position(key, event.position().x())
            self.update()
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.drop_x = None
        self.update()
        event.accept()

    def dropEvent(self, event):
        key = self.drag_key(event)
        self.drop_x = None
        self.update()
        if key:
            index, _ = self.drop_position(key, event.position().x())
            event.setDropAction(Qt.MoveAction)
            event.accept()
            QTimer.singleShot(0, self, lambda: self.move_key(key, index))
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.drop_x is not None:
            with QPainter(self) as painter:
                painter.setPen(QPen(self.palette().highlight().color(), 3, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(self.drop_x, 4, self.drop_x, self.height() - 4)

    @staticmethod
    def pin_key(page):
        if page.kind == "person":
            return f"person:{page.arg}"
        if page.kind == "subset" and page.folder:
            return "folder:" + page.folder
        return ""

    def sync(self):
        if not self.library.active:
            return
        page = self.library.active.page
        self.setVisible(page.kind != "photo" and self.store.value("home/rail", True, type=bool))
        if self.isHidden():
            self.editor.hide()
        key = self.pin_key(page)
        if key not in self.buttons:
            key = "people" if page.kind == "person" else "folders" if page.folder else page.kind
        for name, b in self.buttons.items():
            b.setChecked(name == key)
        self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        available = self.width() - 44 - 2 * 38
        widths = [b.sizeHint().width() + 4 for b in self.buttons.values()]
        overflow = sum(widths) > available
        self.overflow.setVisible(overflow)
        if overflow:
            available -= 38
        for b, width in zip(self.buttons.values(), widths):
            available -= width
            b.setVisible(available >= 0)

    def open(self, key):
        from crustel.ui.home import Page
        if key.startswith("person:"):
            page = Page("person", int(key.split(":", 1)[1]))
        elif key.startswith("folder:"):
            page = Page("subset", [], folder=key[7:], section=self.name(key))
        else:
            page = Page(key)
        self.editor.hide()
        self.sync()
        if key in self.pins and not self.library.restore_target(page):
            QToolTip.showText(self.add.mapToGlobal(self.add.rect().bottomLeft()), t("home.unavailable"), self)
            return
        self.library.open(page)

    def popup(self, anchor, menu):
        menu.aboutToHide.connect(menu.deleteLater)
        point = anchor.mapToGlobal(anchor.rect().bottomRight())
        point.setX(point.x() + 1 + SHADOW - menu.sizeHint().width())
        point.setY(point.y() + 5 - SHADOW)
        menu.popup(point)

    def show_overflow(self):
        menu = popup_menu(self)
        for key, b in self.buttons.items():
            if b.isHidden():
                action = menu.addAction(b.icon(), self.name(key))
                action.setCheckable(True)
                action.setChecked(b.isChecked())
                action.triggered.connect(lambda checked=False, k=key: self.open(k))
        self.popup(self.overflow, menu)

    def remove_menu(self, key):
        menu = popup_menu(self)
        menu.addAction(t("home.unpin"), lambda: self.remove(key))
        self.popup(self.buttons[key], menu)

    def remove(self, key):
        self.pins.pop(key, None)
        self.persist([k for k in self.order if k != key])

    def pin_action(self, menu, page):
        key = self.pin_key(page)
        if not key:
            return
        if key in self.order:
            menu.addAction(t("home.unpin"), lambda: self.remove(key))
        else:
            def pin():
                self.pins[key] = self.library.caption(page)
                self.persist(self.order + [key])
                self.library.set_access_visible(True)
            menu.addAction(t("home.pin"), pin)

    def add_menu(self):
        menu = popup_menu(self)
        self.pin_action(menu, self.library.active.page)
        for key in OPTIONS:
            if key not in self.order:
                action = menu.addAction(self.icon(key), self.name(key))
                action.triggered.connect(lambda checked=False, k=key: self.persist(self.order + [k]))
        if menu.actions():
            menu.addSeparator()
        menu.addAction(self.edit.icon(), t("home.edit_access"), self.edit_items)
        self.popup(self.add, menu)

    def populate(self, order):
        self.items.clear()
        for key in dict.fromkeys([*order, *OPTIONS, *self.pins]):
            item = QListWidgetItem(self.icon(key), self.name(key), self.items)
            item.setData(Qt.UserRole, key)
            item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsDropEnabled)
            item.setCheckState(Qt.Checked if key in order else Qt.Unchecked)

    def edit_items(self):
        if self.editor.isVisible():
            self.editor.hide()
            return
        self.populate(self.order)
        self.editor.show()

    def save_items(self):
        selected = [self.items.item(i).data(Qt.UserRole) for i in range(self.items.count())
                    if self.items.item(i).checkState() == Qt.Checked]
        self.editor.hide()
        self.persist(selected)
