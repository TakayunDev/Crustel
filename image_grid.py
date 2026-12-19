# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Virtualized image lists. Decode off-thread and create pixmaps on the GUI thread."""
from collections import OrderedDict
from functools import partial

from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QListView, QAbstractItemView, QGraphicsScene, QGraphicsView, QStyledItemDelegate, QStyle,
)

from i18n_manager import t


def draw_status(painter, rect, palette, failed, selected=False):
    """Draw in viewport coordinates so zoom and image dimensions don't affect the hint."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    x, y = rect.center().x(), rect.center().y() - 11
    color = palette.highlightedText().color() if selected else palette.text().color()
    painter.setPen(QPen(color if selected or failed else palette.link().color(), 3, Qt.SolidLine, Qt.RoundCap))
    if failed:
        painter.drawLine(x-6, y-6, x+6, y+6)
        painter.drawLine(x-6, y+6, x+6, y-6)
    else:
        painter.drawArc(x-10, y-10, 20, 20, 60*16, 285*16)
    painter.setPen(color)
    message = t("viewer.image_failed" if failed else "viewer.image_loading")
    painter.drawText(QRect(rect.left(), y+16, rect.width(), 40),
                     Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, message)
    painter.restore()


def decode(path, size=None):
    with Image.open(path) as source:
        if size:
            source.draft("RGB", (size, size))
            source.thumbnail((size, size))
        return ImageQt(ImageOps.exif_transpose(source).convert("RGBA")).copy()


class ImageList(QAbstractListModel):
    def __init__(self, parent, tasks, size):
        super().__init__(parent)
        self.tasks = tasks
        self.size = size
        self.items = []
        self.pending = {}
        self.icons = OrderedDict()
        self.placeholder = QPixmap(size, size)
        self.placeholder.fill(Qt.transparent)

    def replace(self, items):
        for _, job in self.pending.values():
            job.cancel()
        self.pending.clear()
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.items):
            return None
        text, path = self.items[index.row()]
        if role == Qt.DisplayRole:
            return text
        if role == Qt.ToolTipRole:
            return str(path)
        if role != Qt.DecorationRole:
            return None
        if path in self.icons:
            self.icons.move_to_end(path)
            if not self.icons[path].isNull():
                return self.icons[path]
        return QIcon(self.placeholder)

    def request(self, index):
        _, path = self.items[index.row()]
        if path not in self.icons and path not in self.pending and not self.tasks.closed:
            token = self.items
            done = partial(self._loaded, token, index.row(), path)
            job = self.tasks.run(partial(decode, path, self.size), done, lambda error: done(None))
            self.pending[path] = (index.row(), job)

    def cancel_outside(self, view):
        viewport = view.viewport().rect()
        for path, (number, job) in list(self.pending.items()):
            if not viewport.intersects(view.visualRect(self.index(number))) and job.cancel():
                del self.pending[path]

    def _loaded(self, items, number, path, image):
        if self.items is not items:
            return
        self.pending.pop(path, None)
        self.icons[path] = QIcon(QPixmap.fromImage(image)) if image else QIcon()
        if len(self.icons) > 384:
            self.icons.popitem(last=False)
        index = self.index(number)
        self.dataChanged.emit(index, index, [Qt.DecorationRole])


class ThumbnailDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        # Layout and size queries also read DecorationRole, even for off-screen rows.
        index.model().request(index)
        super().paint(painter, option, index)
        model = index.model()
        path = model.items[index.row()][1]
        icon = model.icons.get(path)
        if icon is None or icon.isNull():
            rect = option.rect
            area = QRect(rect.left(), rect.top(), rect.width(), model.size)
            draw_status(painter, area, option.palette, icon is not None,
                        bool(option.state & QStyle.State_Selected))


class ImageGrid(QListView):
    menuRequested = Signal(int, object)
    chosen = Signal(int)

    def __init__(self, tasks, size=144, multiple=False):
        super().__init__()
        self.images = ImageList(self, tasks, size)
        self.setModel(self.images)
        self.setItemDelegate(ThumbnailDelegate(self))
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setLayoutMode(QListView.Batched)
        self.setUniformItemSizes(True)
        self.setIconSize(QSize(size, size))
        self.setGridSize(QSize(size + 24, size + 54))
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideMiddle)
        if multiple:
            self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.selectionModel().currentChanged.connect(
            lambda current, old: self.chosen.emit(current.row()) if current.isValid() else None)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.images.cancel_outside(self)

    def _menu(self, pos):
        index = self.indexAt(pos)
        if index.isValid():
            self.menuRequested.emit(index.row(), self.viewport().mapToGlobal(pos))

    def select(self, number):
        index = self.images.index(number)
        if index.isValid():
            self.setCurrentIndex(index)
            self.scrollTo(index)


class Photo(QGraphicsView):
    closeRequested = Signal()
    menuRequested = Signal(object)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.zoom = 0
        self.status = None

    def show_status(self, failed=False):
        self.scene().clear()
        self.status = "failed" if failed else "loading"
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.status:
            with QPainter(self.viewport()) as painter:
                draw_status(painter, self.viewport().rect(), self.palette(), self.status == "failed")

    def show_image(self, image):
        self.status = None
        self.scene().clear()
        item = self.scene().addPixmap(QPixmap.fromImage(image))
        item.setTransformationMode(Qt.SmoothTransformation)
        self.setSceneRect(item.boundingRect())
        self.zoom = 0
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.zoom and not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def wheelEvent(self, event):
        step = 1 if event.angleDelta().y() > 0 else -1
        if 0 <= self.zoom + step <= 16:
            self.zoom += step
            self.scale(1.2 ** step, 1.2 ** step)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.closeRequested.emit()

    def contextMenuEvent(self, event):
        self.menuRequested.emit(event.globalPos())
