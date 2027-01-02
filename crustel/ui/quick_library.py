# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Load local library art on the existing thumbnail pool for the Quick surfaces."""
from collections import OrderedDict
from functools import partial
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Property, Qt, QUrl, QObject, Slot, QSize, QEvent, QTimer
from PySide6.QtGui import QGuiApplication, QColor, QPainter, QPainterPath, QPalette
from PySide6.QtQml import qmlRegisterType
from PySide6.QtQuick import QQuickPaintedItem
from PySide6.QtQuickWidgets import QQuickWidget
from shiboken6 import isValid

from crustel.ui.image_grid import decode


def load_thumbnail(source, limit):
    from crustel.ui.face_covers import FaceCover
    for path in source if isinstance(source, list) else (source,):
        try:
            if isinstance(path, FaceCover):
                image = path.cached(limit)
                if image is None:
                    image = path.remember(limit, path.thumbnail(limit))
            else:
                image = decode(path, limit)
            if image is not None and not image.isNull():
                return image
        except (OSError, ValueError):
            continue


class Artwork(QQuickPaintedItem):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self._radius = 0
        self.setAntialiasing(True)

    @Property(float)
    def radius(self):
        return self._radius

    @radius.setter
    def radius(self, value):
        self._radius = value
        self.update()

    def receive(self, image):
        if isValid(self) and image is not None:
            self.image = image
            self.update()
            self.setProperty("ready", True)

    def paint(self, painter):
        if self.image is None or not self.width() or not self.height():
            return
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = self.boundingRect()
        mask = QPainterPath()
        mask.addRoundedRect(rect, self.radius, self.radius)
        painter.setClipPath(mask)
        target = self.image.size().scaled(rect.size().toSize(), Qt.KeepAspectRatioByExpanding)
        destination = rect.toRect()
        destination.setSize(target)
        destination.moveCenter(rect.center().toPoint())
        painter.drawImage(destination, self.image)


qmlRegisterType(Artwork, "Crustel", 1, 0, "Artwork")
QML_DIR = Path(__file__).resolve().parents[2] / "assets" / "qml"


def check_components():
    """Verify both the bundled QML files and their Qt imports on the release runner."""
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    engine = QQmlEngine()
    for filename in ("Home.qml", "Profile.qml", "Faces.qml", "Gallery.qml"):
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / filename)))
        if not component.isReady():
            raise RuntimeError(component.errorString())


class QuickSection(QQuickWidget):
    last_click = None

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.last_click = (event.globalPosition(), monotonic())
        super().mouseReleaseEvent(event)

    def __init__(self, library, source, data, images, callback):
        super().__init__(library.body.parentWidget())
        self.home_scroll = library.scroll if source == "Home.qml" else None
        self.setResizeMode(QQuickWidget.SizeRootObjectToView)
        self.setMinimumWidth(0)
        self.setFocusPolicy(Qt.StrongFocus)
        if source == "Gallery.qml":
            self.rootContext().setContextProperty("gallerySource", self)
        self.rootContext().setContextProperty("pageData", data)
        self.setSource(QUrl.fromLocalFile(str(QML_DIR / source)))
        root = self.rootObject()
        if not root:
            raise RuntimeError("\n".join(error.toString() for error in self.errors()))
        if source in ("Home.qml", "Profile.qml"):
            root.setProperty("dense", library.compact)
        self.refresh_palette()
        # Let Qt Quick finish delivering the pointer event before changing pages.
        self._callback = callback
        root.action.connect(self.dispatch, Qt.QueuedConnection)
        if source == "Gallery.qml":
            return
        if self.home_scroll is not None:
            # Resize after Qt Quick has laid out the new width, outside resizeEvent.
            root.pageHeightChanged.connect(self.sync_height, Qt.QueuedConnection)
        else:
            root.implicitHeightChanged.connect(self.sync_height)
        self.sync_height()
        self.jobs = []
        if source == "Faces.qml":
            root.requestArt.connect(partial(self.load_art, images=images, tasks=library.host.tasks))
        self.load_art(root, images, library.host.tasks)
        self.destroyed.connect(partial(cancel_jobs, self.jobs))

    def update_home(self, data, images, callback, tasks):
        # Keep the scroll container and Quick render target alive while indexing.
        cancel_jobs(self.jobs)
        self.jobs.clear()
        root = self.rootObject()
        if root.property("heroIndex") >= len(data["heroes"]):
            root.setProperty("heroIndex", 0)
        self._callback = callback
        self.rootContext().setContextProperty("pageData", data)
        self.load_art(root, images, tasks)

    def sizeHint(self):
        return QSize(500, self.minimumHeight())

    @Slot()
    def sync_height(self):
        root = self.rootObject()
        height = root.property("pageHeight") if self.home_scroll is not None else round(root.implicitHeight())
        if self.minimumHeight() != height:
            self.setFixedHeight(height)

    def wheelEvent(self, event):
        if self.home_scroll is not None:
            QGuiApplication.sendEvent(self.home_scroll.viewport(), event)
            event.accept()
            return
        super().wheelEvent(event)

    @Slot(str, int)
    def dispatch(self, key, mode):
        if self.isVisible():
            self._callback(key, mode)

    def refresh_palette(self):
        dark = QGuiApplication.palette().color(QPalette.Window).lightness() < 128
        self.rootObject().setProperty("dark", dark)
        self.setClearColor(QColor("#10121a" if dark else "#f7f8fc"))

    def load_art(self, item, images, tasks):
        if isinstance(item, Artwork):
            path = images.get(item.property("artKey"))
            if path:
                if callable(path):
                    path = images[item.property("artKey")] = path()
                limit = item.property("resolution")
                job = tasks.run(partial(load_thumbnail, path, limit), item.receive, lambda error: None,
                                executor=tasks.thumbnails)
                if job:
                    self.jobs.append(job)
        for child in item.childItems():
            self.load_art(child, images, tasks)


def cancel_jobs(jobs, *_):
    for job in jobs:
        job.cancel()


class QuickGallery(QuickSection):
    opening_click = None

    def wheelEvent(self, event):
        if (event.modifiers() == Qt.NoModifier and event.pixelDelta().isNull()
                and event.angleDelta().y() and event.phase() == Qt.NoScrollPhase):
            self.rootObject().scrollWheel(event.angleDelta().y() / 120)
            event.accept()
            return
        super().wheelEvent(event)

    def event(self, event):
        # A double click can span two different Quick widgets after navigation.
        if (self.opening_click and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)
                and event.button() == Qt.LeftButton):
            pos, started = self.opening_click
            self.opening_click = None
            hints = QGuiApplication.styleHints()
            if ((monotonic() - started) * 1000 < hints.mouseDoubleClickInterval()
                    and (event.globalPosition() - pos).manhattanLength() <= hints.mouseDoubleClickDistance()):
                event.accept()
                return True
        return super().event(event)

    def __init__(self, library, page, files, callback):
        from crustel.core.i18n_manager import t
        self.files = files
        self.library = library
        self.thumbnails = OrderedDict()
        self.days = []
        info = library.viewer.collection.info
        if page.order != 2:
            last = None
            for index, path in enumerate(files):
                day = info[path][0] if path in info else None
                if not index or day != last:
                    self.days.append((index, str(day) if day else ""))
                    last = day
        else:
            self.days.append((0, ""))
        super().__init__(library, "Gallery.qml", dict(zoom=page.zoom, favorite=t("memory.favorites")),
                         {}, callback)
        self.setMinimumHeight(270)
        self.setFocusPolicy(Qt.StrongFocus)
        self.rootObject().setProperty("initialPosition", float(page.grid_scroll))

    @Slot(int, result=str)
    def photoDate(self, index):
        info = self.library.viewer.collection.info.get(self.files[index])
        return str(info[0]) if info and info[0] else ""

    @Slot(int, result="QVariantList")
    def rows(self, columns):
        result = []
        for i, (start, day) in enumerate(self.days):
            end = self.days[i+1][0] if i+1 < len(self.days) else len(self.files)
            for n in range(start, end, columns):
                result.append(dict(start=n, count=min(columns, end - n), day=day if n == start else ""))
        return result

    @Slot(QObject, int, bool)
    def request(self, item, number, moving):
        if item is None:
            return
        if not hasattr(item, "jobs"):
            item.jobs = []
            item.destroyed.connect(partial(cancel_jobs, item.jobs))
        cancel_jobs(item.jobs)
        item.jobs.clear()
        token = item.request_token = object()
        item.image = None
        item.setProperty("ready", False)
        item.update()
        if not 0 <= number < len(self.files):
            return
        path = self.files[number]
        if path in self.thumbnails:
            self.thumbnails.move_to_end(path)
            item.receive(self.thumbnails[path])
            return

        def loaded(image):
            if not isValid(item) or item.request_token is not token:
                return
            item.jobs.clear()
            if image is None:
                return
            self.thumbnails[path] = image
            if len(self.thumbnails) > 64:
                self.thumbnails.popitem(last=False)
            item.receive(image)

        def start():
            if item.request_token is not token:
                return
            tasks = self.library.host.tasks
            job = tasks.run(partial(decode, path, 480), loaded, lambda error: loaded(None), executor=tasks.thumbnails)
            if job:
                item.jobs.append(job)

        if moving:
            QTimer.singleShot(85, item, start)
        else:
            start()

    @Slot(int, result=str)
    def name(self, number):
        return self.files[number].name

    @Slot(int, result=bool)
    def liked(self, number):
        return "photo:" + str(self.files[number]) in self.library.viewer.collection.favorites

    @Slot(int, result=bool)
    def favorite(self, number):
        self.library.viewer._toggle_favorite_key("photo:" + str(self.files[number]))
        return self.liked(number)
