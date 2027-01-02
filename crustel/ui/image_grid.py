# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Virtualized image lists. Decode off-thread and create pixmaps on the GUI thread."""
from collections import OrderedDict
from functools import partial
from random import shuffle
from threading import Event
from time import monotonic

from shiboken6 import isValid
from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from PySide6.QtCore import (QAbstractListModel, QEvent, QItemSelection, QItemSelectionModel,
                            QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QLineEdit, QListView, QAbstractItemView, QGraphicsScene, QGraphicsView, QStyledItemDelegate, QStyle, QLabel, QStyleOptionViewItem,
)

from crustel.ui.popup_menu import popup_menu
from crustel.core.i18n_manager import t
from crustel.ui.face_covers import FaceCover, crop_face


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


def decode(path, size=None, *, max_pixels=None):
    if isinstance(path, FaceCover):
        return path.thumbnail(size or 160)
    if isinstance(path, tuple):
        photo, box, *options = path
        with Image.open(photo) as source:
            crop = crop_face(ImageOps.exif_transpose(source), box, wide=bool(options and options[0]))
            if size:
                crop.thumbnail((size, size))
            return ImageQt(crop.convert("RGBA")).copy()
    with Image.open(path) as source:
        if max_pixels is not None and source.width * source.height > max_pixels:
            return None
        if size:
            source.draft("RGB", (size, size))
            source.thumbnail((size, size))
        # Avoid a full-resolution copy when there is no EXIF rotation.
        if source.getexif().get(274, 1) != 1:
            source = ImageOps.exif_transpose(source)
        return ImageQt(source.convert("RGBA")).copy()


class ImageList(QAbstractListModel):
    def __init__(self, parent, tasks, size, icon_height):
        super().__init__(parent)
        self.tasks = tasks
        self.size = size
        self.items = []
        self.folders = self.cards = None
        self.pending = {}
        self.icons = OrderedDict()
        self.ready_rows = set()
        self.scroll_idle = QTimer(self)
        self.scroll_idle.setSingleShot(True)
        self.scroll_idle.timeout.connect(self.finish_scroll)
        self.scroll_retry = QTimer(self)
        self.scroll_retry.setSingleShot(True)
        self.scroll_retry.timeout.connect(self.finish_scroll)
        self.scroll_retries = 0
        self.scroll_start = 0
        self.preview_after = 0
        self.preview_slots = 0
        self.scroll_distance = 0
        self.repaint_timer = QTimer(self)
        self.repaint_timer.setSingleShot(True)
        self.repaint_timer.timeout.connect(self.publish_thumbnails)
        self.placeholder = QPixmap(size, icon_height)
        self.placeholder.fill(Qt.transparent)

    def cancel_pending(self):
        for _, job in self.pending.values():
            job.cancel()
        self.pending.clear()

    def ensure_resolution(self, size):
        if size > self.size:
            self.cancel_pending()
            self.icons.clear()
            # Avoid decoding again for every pixel while dragging a splitter.
            self.size = ((size + 31) // 32) * 32

    def replace(self, items, *, cards=None):
        self.cancel_pending()
        self.scroll_idle.stop()
        self.scroll_retry.stop()
        self.scroll_retries = 0
        self.scroll_distance = 0
        self.repaint_timer.stop()
        self.ready_rows.clear()
        self.beginResetModel()
        self.items = items
        self.cards = cards
        self.folders = [c.paths for c in cards] if cards is not None else None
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
            if self.cards is None:
                if isinstance(path, (FaceCover, tuple)):
                    return None
                return str(path)
            card = self.cards[index.row()]
            if card.folder:
                return card.folder_tip()
            return f"{card.title}  ·  {card.subtitle}"
        if role != Qt.DecorationRole:
            return None
        if path in self.icons:
            self.icons.move_to_end(path)
            if not self.icons[path].isNull():
                return self.icons[path]
        return QIcon(self.placeholder)

    def request(self, index):
        if self.folders is not None:
            for path in self.covers(index.row()):
                self.request_path(index, path)
        else:
            self.request_path(index, self.items[index.row()][1])

    def covers(self, row):
        paths = self.folders[row]
        if len(paths) <= 3:
            return paths
        return (paths[0], paths[len(paths) // 2], paths[-1])

    def request_path(self, index, path):
        if path in self.icons:
            self.icons.move_to_end(path)
        elif path not in self.pending and not self.tasks.closed:
            # Short jumps skip intermediate rows. During a sustained scroll, let
            # a few previews through without queuing a whole viewport at once.
            if self.scroll_idle.isActive():
                if not self.preview_slots or len(self.pending) >= 3:
                    return
                self.preview_slots -= 1
            token = self.items
            done = partial(self._loaded, token, self.size, index.row(), path)
            job = self.submit_thumbnail(path, done)
            self.pending[path] = (index.row(), job)

    def submit_thumbnail(self, path, done):
        return self.tasks.run(partial(decode, path, self.size), done, lambda error: done(None),
                              executor=self.tasks.thumbnails)

    def scrolling(self, view, distance):
        # Small trackpad deltas can add up to a fast fling. Keep slow browsing live.
        self.scroll_retry.stop()
        self.scroll_retries = 0
        now = monotonic()
        if now - self.scroll_start > .055:
            if self.scroll_idle.isActive() and self.scroll_distance < 72:
                self.scroll_idle.stop()
                self.finish_scroll()
            self.scroll_start = now
            self.scroll_distance = 0
        self.scroll_distance += distance
        if self.scroll_idle.isActive():
            if now >= self.preview_after:
                self.preview_slots = 3
                self.preview_after = now + .08
            self.scroll_idle.start(65)
            return
        if self.scroll_distance >= 72:
            self.preview_slots = 0
            self.preview_after = now + .08
            self.scroll_idle.start(65)
        if self.pending:
            self.cancel_outside(view)

    def finish_scroll(self):
        if self.scroll_idle.isActive():
            # A newer scroll is in flight; its idle timeout re-runs this.
            # Requesting now would be dropped by the preview gate anyway.
            return
        view = self.parent()
        self.cancel_outside(view)
        # Request the final viewport directly. Relying on the paint that
        # update() schedules leaves placeholders forever when that paint is
        # coalesced away or the viewport is not exposed (offscreen tests,
        # minimized window), because nothing else retries the request.
        viewport = view.viewport().rect()
        rows = [view.indexAt(QPoint(x, y)).row()
                for x in (viewport.left(), viewport.center().x(), viewport.right())
                for y in (viewport.top(), viewport.center().y(), viewport.bottom())]
        rows = [row for row in rows if row >= 0]
        start = end = None
        if rows:
            # Probes can miss the ends of a partially filled final row;
            # extend over every neighbouring row the viewport intersects.
            start, end = min(rows), max(rows)
            while start > 0 and viewport.intersects(view.visualRect(self.index(start - 1))):
                start -= 1
            while end + 1 < self.rowCount() and viewport.intersects(view.visualRect(self.index(end + 1))):
                end += 1
            for row in range(start, end + 1):
                self.request(self.index(row))
        # Batched layout may not have settled when this runs (seen on the
        # Windows runner): probes return no row, or miss the final row even
        # though the scrollbar is already at the bottom, and no paint may
        # follow to request them. Request the edge row directly and retry
        # briefly until the geometry settles, instead of leaving
        # placeholders forever.
        bar = (view.horizontalScrollBar() if view.flow() == QListView.LeftToRight and not view.isWrapping()
               else view.verticalScrollBar())
        count = self.rowCount()
        at_bottom = bar.maximum() > 0 and bar.value() >= bar.maximum()
        at_top = bar.value() <= bar.minimum()
        incomplete = bool(count) and (not rows
                                      or (at_bottom and end < count - 1)
                                      or (at_top and start > 0))
        if count and at_bottom and (not rows or end < count - 1):
            self.request(self.index(count - 1))
        if count and at_top and (not rows or start > 0):
            self.request(self.index(0))
        if incomplete and self.scroll_retries < 40:
            self.scroll_retries += 1
            self.scroll_retry.start(50)
        else:
            self.scroll_retries = 0
        view.viewport().update()

    def cancel_outside(self, view):
        viewport = view.viewport().rect()
        for path, (number, job) in list(self.pending.items()):
            rect = view.visualRect(self.index(number))
            # An unlaid row has no valid rect yet; cancelling on that guess
            # can drop the final viewport's thumbnails for good.
            if rect.isValid() and not viewport.intersects(rect) and job.cancel():
                del self.pending[path]

    def _loaded(self, items, size, number, path, image):
        if not isValid(self) or self.items is not items or self.size != size:
            return
        self.pending.pop(path, None)
        self.icons[path] = QIcon(QPixmap.fromImage(image)) if image else QIcon()
        self.trim_icons()
        # Publish completed cells together, without waiting for earlier slow files.
        self.ready_rows.add(number)
        if not self.pending:
            self.publish_thumbnails()
        elif not self.repaint_timer.isActive():
            self.repaint_timer.start(16)

    def trim_icons(self):
        # Limit the pixel footprint when zooming beyond normal thumbnail size.
        count = self.tasks.limits.icons
        capacity = min(count, max(64, count * 192**2 // self.size**2))
        while len(self.icons) > capacity:
            self.icons.popitem(last=False)

    def publish_thumbnails(self):
        self.repaint_timer.stop()
        if not self.ready_rows:
            return
        rows = self.ready_rows
        self.ready_rows = set()
        view = self.parent()
        viewport = view.viewport().rect()
        if self.scroll_idle.isActive():
            for number in rows:
                rect = view.visualRect(self.index(number))
                if viewport.intersects(rect):
                    view.viewport().update(rect)
            return
        visible = [r for r in rows if viewport.intersects(view.visualRect(self.index(r)))]
        if visible:
            self.dataChanged.emit(self.index(min(visible)), self.index(max(visible)), [Qt.DecorationRole])


class ThumbnailDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        # The placeholder and cached icons can be smaller than the zoomed cell.
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        # Layout and size queries also read DecorationRole, even for off-screen rows.
        index.model().request(index)
        super().paint(painter, option, index)
        model = index.model()
        path = model.items[index.row()][1]
        icon = model.icons.get(path)
        if icon is None and model.scroll_idle.isActive():
            area = option.rect.adjusted(6, 4, -6, 0)
            area.setHeight(option.decorationSize.height())
            painter.fillRect(area, option.palette.alternateBase())
            return
        if icon is None or icon.isNull():
            rect = option.rect
            area = QRect(rect.left(), rect.top(), rect.width(), option.decorationSize.height())
            draw_status(painter, area, option.palette, icon is not None,
                        bool(option.state & QStyle.State_Selected))
        elif self.parent().explored is not None:
            self.parent().draw_marker(painter, option.rect.adjusted(5, 5, -5, 0),
                                      path in self.parent().explored)
        self.parent().draw_search(painter, option)


class PreviewDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        # Portrait, landscape and placeholder icons must share one scroll geometry.
        return QSize(1, max(self.view.iconSize().height(), option.fontMetrics.height()) + 8)

    @property
    def preview_enabled(self):
        return bool(self.albums)

    def paint(self, painter, option, index):
        index.model().request(index)
        super().paint(painter, option, index)

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.albums = []
        self.remaining = []
        self.unreadable = set()
        self.current_path = None
        self.job = None
        self.generation = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.next_slide)
        self.hover = QModelIndex()
        self.popup = QLabel(view, Qt.ToolTip | Qt.WindowTransparentForInput)
        self.popup.setAttribute(Qt.WA_ShowWithoutActivating)
        self.popup.setStyleSheet("background: #202631; padding: 3px; border-radius: 3px")
        view.setMouseTracking(True)
        self.viewport = view.viewport()
        self.viewport.installEventFilter(self)
        view.images.modelAboutToBeReset.connect(self.dismiss)
        view.verticalScrollBar().valueChanged.connect(self.dismiss)

    def dismiss(self):
        self.generation += 1
        self.timer.stop()
        if self.job:
            self.job.cancel()
            self.job = None
        self.remaining.clear()
        self.unreadable.clear()
        self.current_path = None
        self.hover = QModelIndex()
        self.popup.hide()

    def next_slide(self):
        if not self.hover.isValid():
            return
        album = self.albums[self.hover.row()]
        if not self.remaining:
            self.remaining = [path for path in album if path not in self.unreadable]
            if not self.remaining or self.remaining == [self.current_path]:
                return
            shuffle(self.remaining)
            if len(self.remaining) > 1 and self.remaining[-1] == self.current_path:
                self.remaining[0], self.remaining[-1] = self.remaining[-1], self.remaining[0]
        path = self.remaining.pop()
        generation = self.generation

        def loaded(image):
            if generation != self.generation:
                return
            self.job = None
            if image is None:
                self.unreadable.add(path)
                self.timer.start(100)
                return
            self.current_path = path
            self.show_preview(QPixmap.fromImage(image))
            if len(album) - len(self.unreadable) > 1:
                self.timer.start(2000)

        model = self.view.images
        self.job = model.tasks.run(partial(decode, path, model.size), loaded, lambda exc: loaded(None))

    def eventFilter(self, obj, event):
        if obj is self.viewport:
            kind = event.type()
            if kind == QEvent.ToolTip and self.preview_enabled:
                return True
            if kind in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress, QEvent.Resize):
                self.dismiss()
            elif kind == QEvent.MouseMove and self.preview_enabled and not event.buttons():
                pos = event.position().toPoint()
                index = self.view.indexAt(pos)
                if index.isValid() and self.icon_rect(index).contains(pos):
                    if index != self.hover:
                        self.dismiss()
                        self.hover = index
                        self.next_slide()
                else:
                    self.dismiss()
        return super().eventFilter(obj, event)

    def icon_rect(self, index):
        option = QStyleOptionViewItem()
        self.view.initViewItemOption(option)
        self.initStyleOption(option, index)
        option.rect = self.view.visualRect(index)
        return self.view.style().subElementRect(QStyle.SE_ItemViewItemDecoration, option, self.view)

    def show_preview(self, pixmap):
        self.popup.setPixmap(pixmap)
        self.popup.adjustSize()
        rect = self.icon_rect(self.hover)
        anchor = self.view.viewport().mapToGlobal(rect.center())
        screen = self.view.screen().availableGeometry()
        x = anchor.x() + rect.width() // 2 + 10
        if x + self.popup.width() > screen.right():
            x = anchor.x() - rect.width() // 2 - 10 - self.popup.width()
        y = min(anchor.y() - self.popup.height() // 2, screen.bottom() - self.popup.height())
        self.popup.move(max(screen.left(), x), max(screen.top(), y))
        self.popup.show()


class _ImageKeys:
    def __init__(self):
        super().__init__()
        self.space_timer = QTimer(self)
        self.space_timer.setSingleShot(True)

    def focusOutEvent(self, event):
        self.space_timer.stop()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.NoModifier and event.key() in (Qt.Key_Space, Qt.Key_Backspace, Qt.Key_Delete):
            event.accept()
            if event.isAutoRepeat():
                return
            double = self.space_timer.isActive()
            self.space_timer.stop()
            if event.key() == Qt.Key_Delete:
                self.deleteRequested.emit()
            elif event.key() == Qt.Key_Backspace:
                self.backRequested.emit()
            else:
                if not double:
                    self.space_timer.start(QApplication.doubleClickInterval())
                self.space_click(double)
            return
        self.space_timer.stop()
        super().keyPressEvent(event)


class ImageGrid(_ImageKeys, QListView):
    model_class = ImageList
    searchRequested = Signal(object)
    zoomStarted = Signal()
    deleteRequested = Signal()
    zoomChanged = Signal(int, bool, bool)
    menuRequested = Signal(int, object)
    chosen = Signal(int)
    backRequested = Signal()

    def space_click(self, double):
        index = self.currentIndex()
        if index.isValid():
            self.setCurrentIndex(index)
            if double:
                self.doubleClicked.emit(index)
            else:
                self.clicked.emit(index)

    def __init__(self, tasks, size=144, multiple=False, icon_height=None):
        super().__init__()
        self.explored = None
        self.quick_search = False
        self.reserve_heart = False
        self.reward = QLabel(self.viewport())
        self.reward.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.reward.setStyleSheet("background:#172945; color:#ffdc84; border-radius:8px; padding:4px; font-size:11px;")
        self.reward.hide()
        self.animation = QTimer(self)
        self.animation.setInterval(30)
        self.animation.timeout.connect(self.float_reward)
        icon_height = icon_height or size
        self.images = self.model_class(self, tasks, size, icon_height)
        self.images.modelAboutToBeReset.connect(self.reward.hide)
        self.setModel(self.images)
        self.images.modelAboutToBeReset.connect(self.space_timer.stop)
        self.selectionModel().currentChanged.connect(self.space_timer.stop)
        self.thumbnails = ThumbnailDelegate(self)
        self.setItemDelegate(self.thumbnails)
        self.setMouseTracking(True)
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setLayoutMode(QListView.Batched)
        self.setUniformItemSizes(True)
        self.setIconSize(QSize(size, icon_height))
        self.setGridSize(QSize(size + 24, size + 54))
        self.zoom_level = 0
        self.wheel_delta = 0
        self.base_grid = self.gridSize()
        self.thumbnail_size = self.iconSize()
        self.base_icon = self.thumbnail_size
        self.fit_width = True
        self.images.modelReset.connect(self.refresh_columns)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.scroll_anchor = None
        self.scroll_timer = QTimer(self)
        self.scroll_timer.setSingleShot(True)
        self.scroll_timer.timeout.connect(self.restore_scroll)
        self.verticalScrollBar().rangeChanged.connect(self.queue_scroll_restore)
        self.verticalScrollBar().actionTriggered.connect(self.cancel_scroll_restore)
        self.images.modelAboutToBeReset.connect(self.cancel_scroll_restore)
        self.selectionModel().currentChanged.connect(self.cancel_scroll_restore)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideMiddle)
        if multiple:
            self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.selectionModel().currentChanged.connect(
            lambda current, old: self.chosen.emit(current.row()) if current.isValid() else None)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    @staticmethod
    def draw_marker(painter, rect, explored):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        center = rect.topLeft()
        center.setX(center.x()+12)
        center.setY(center.y()+12)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(16, 30, 55, 190))
        radius = 9 if explored else 6
        painter.drawEllipse(center, radius, radius)
        if explored:
            painter.setPen(QPen(QColor("#83f5c4"), 2, Qt.SolidLine, Qt.RoundCap))
            painter.translate(center)
            painter.drawLine(-4, 0, -1, 3)
            painter.drawLine(-1, 3, 4, -3)
        else:
            painter.setBrush(QColor("#ffda73"))
            painter.drawEllipse(center, 3, 3)
        painter.restore()

    def show_xp(self, index, xp, combo):
        self.reward.setText(f"+{xp} XP  ·  ×{combo}")
        self.reward.adjustSize()
        center = self.visualRect(index).center()
        self.reward.move(center.x()-self.reward.width()//2, center.y())
        self.reward.raise_()
        self.reward.show()
        self.frame = 0
        self.animation.start()

    def float_reward(self):
        self.frame += 1
        if self.frame >= 32 or not self.reward.isVisible():
            self.animation.stop()
            self.reward.hide()
        elif self.frame <= 22:
            self.reward.move(self.reward.x(), self.reward.y()-1)

    def set_thumbnail_layout(self, grid, *, cards=False, fit_width=True):
        self.base_grid = grid
        self.base_icon = None if cards else self.thumbnail_size
        self.fit_width = fit_width
        self.apply_zoom()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_columns()

    def refresh_columns(self):
        if self.viewMode() == QListView.IconMode:
            self.apply_zoom()

    def zoom_columns(self):
        # A vertical scrollbar appearing must not change the number of columns.
        width = self.maximumViewportSize().width()
        cell = self.base_grid.width()
        if self.base_icon is None and self.fit_width:
            return max(1, round(width / cell)), max(1, round(width / (2 * cell)))
        # First enlargement fills the unused space, then remove one column per step.
        return max(1, (width + cell - 1) // cell), max(1, round(width / (2 * cell)))

    def zoom_metrics(self, level):
        scale = 1 + level / 8
        policy = Qt.ScrollBarAsNeeded
        card_height = None
        if self.fit_width or level > 0:
            start, minimum = self.zoom_columns()
            columns = max(minimum, start - level)
            # QListView reserves scrollbar space even when all rows fit. Decide
            # using the full viewport before laying out the first row.
            viewport = self.maximumViewportSize()
            available = max(1, viewport.width() - 1)
            min_width = 64 if self.base_icon is not None else 84
            if self.base_icon is None and self.fit_width:
                # Leave room for the folder name and rank badge on narrow panes.
                min_width = max(min_width, round(self.base_grid.width() * .70))
            columns = min(columns, max(1, available // min_width))
            base = self.base_icon or self.base_grid
            margins = self.base_grid - base
            scale = max(1, available // columns - margins.width()) / base.width()
            rows = (self.images.rowCount() + columns - 1) // columns
            row_height = (base * scale).height() + margins.height()
            if rows * row_height <= viewport.height():
                policy = Qt.ScrollBarAlwaysOff
            else:
                # Keep the row height stable so narrowing the cards cannot hide
                # the scrollbar again and leave its reserved width empty.
                card_height = row_height
                available -= self.verticalScrollBar().sizeHint().width()
                scale = max(1, available // columns - margins.width()) / base.width()
        size = (self.base_icon or self.base_grid) * scale
        if self.base_icon is None and self.fit_width and card_height is not None:
            size.setHeight(card_height)
        return size, policy

    def zoom_limits(self):
        start, fewest = self.zoom_columns()
        return (-4 if self.base_icon is not None else -1), start - fewest

    def apply_zoom(self):
        minimum, maximum = self.zoom_limits()
        level = max(minimum, min(maximum, self.zoom_level))
        size, policy = self.zoom_metrics(level)
        self.setVerticalScrollBarPolicy(policy)
        self.images.ensure_resolution(size.width())
        if self.base_icon is not None:
            # Leave the caption and margins at their original size.
            self.setIconSize(size)
            self.setGridSize(self.base_grid - self.base_icon + size)
        else:
            self.setGridSize(size)
        normal, _ = self.zoom_metrics(0)
        percent = round(100 * size.width() / normal.width())
        can_shrink = level > minimum and self.zoom_metrics(level - 1)[0].width() < size.width()
        can_grow = level < maximum and self.zoom_metrics(level + 1)[0].width() > size.width()
        self.zoomChanged.emit(percent, can_shrink, can_grow)

    def restore_zoom(self, level):
        # The final viewport width is only known after the panels are restored.
        self.zoom_level = max(-4, level)
        self.wheel_delta = 0
        self.apply_zoom()

    def cancel_scroll_restore(self, *_):
        self.scroll_timer.stop()
        self.scroll_anchor = None

    def queue_scroll_restore(self, *_):
        # Batched layouts can initially expose only a fraction of the scroll range.
        if self.scroll_anchor is not None:
            self.scroll_timer.start(0)

    def keep_scroll(self, offset, row=None):
        self.scroll_anchor = (row, offset)
        self.restore_scroll()
        self.queue_scroll_restore()

    def restore_scroll(self):
        if self.scroll_anchor is None:
            return
        row, offset = self.scroll_anchor
        bar = self.verticalScrollBar()
        if row is None:
            bar.setValue(offset)
        else:
            rect = self.visualRect(self.images.index(row))
            if rect.isValid():
                bar.setValue(bar.value() + rect.top() - offset)

    def zoom_by(self, steps, anchor=None):
        minimum, maximum = self.zoom_limits()
        current = max(minimum, min(maximum, self.zoom_level))
        level = max(minimum, min(maximum, current + steps))
        if level != current:
            self.zoomStarted.emit()
            if anchor is None or not anchor.isValid():
                anchor = self.indexAt(QPoint(self.gridSize().width() // 2, 0))
            offset = self.visualRect(anchor).top() if anchor.isValid() else 0
            self.zoom_level = level
            self.apply_zoom()
            if anchor.isValid():
                self.keep_scroll(offset, anchor.row())

    def wheelEvent(self, event):
        if self.viewMode() == QListView.IconMode and event.modifiers() == Qt.ControlModifier:
            self.wheel_delta += event.angleDelta().y()
            steps = int(self.wheel_delta / 120)
            self.wheel_delta -= steps * 120
            if steps:
                self.zoom_by(steps, self.indexAt(event.position().toPoint()))
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        modifiers = event.modifiers() & ~Qt.KeypadModifier
        if self.viewMode() == QListView.IconMode and modifiers in (
                Qt.ControlModifier, Qt.ControlModifier | Qt.ShiftModifier):
            if event.key() in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
                self.zoom_by(-1 if event.key() == Qt.Key_Minus else 1)
                event.accept()
                return
        super().keyPressEvent(event)

    def use_preview_list(self):
        self.setViewMode(QListView.ListMode)
        # Uniform rows have a cheap layout. Publish the full scroll range at once.
        self.setLayoutMode(QListView.SinglePass)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setFlow(QListView.TopToBottom)
        self.setWrapping(False)
        self.setWordWrap(False)
        self.setGridSize(QSize())
        self.setIconSize(QSize(32, 24))
        self.setItemDelegate(PreviewDelegate(self))

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if dx or dy:
            self.images.scrolling(self, abs(dx) + abs(dy))

    def action_rect(self, rect):
        size = min(23, (rect.height() - 17) // 2) if self.reserve_heart else 23
        return QRect(rect.right() - size - 6, rect.top() + 7, size, size)

    def search_rect(self, rect):
        area = self.action_rect(rect)
        if self.reserve_heart:
            area.translate(0, area.height() + 3)
        return area

    def draw_search(self, painter, option):
        if not self.quick_search or not option.state & QStyle.State_MouseOver:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        area = self.search_rect(option.rect)
        painter.translate(area.topLeft())
        painter.scale(area.width() / 23, area.height() / 23)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(10, 20, 35, 210))
        painter.drawEllipse(0, 0, 23, 23)
        painter.setPen(QPen(Qt.white, 2, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(5, 5, 10, 10)
        painter.drawLine(14, 14, 18, 18)
        painter.restore()

    def search_index(self, pos):
        if self.quick_search and self.images.cards is None:
            index = self.indexAt(pos)
            if index.isValid() and self.search_rect(self.visualRect(index)).contains(pos):
                return index
        return QModelIndex()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            index = self.search_index(event.position().toPoint())
            if index.isValid():
                self.searchRequested.emit(self.images.items[index.row()][1])
                return
        super().mousePressEvent(event)

    def _menu(self, pos):
        index = self.indexAt(pos)
        if index.isValid():
            self.menuRequested.emit(index.row(), self.viewport().mapToGlobal(pos))

    def select(self, number):
        index = self.images.index(number)
        if index.isValid():
            self.setCurrentIndex(index)
            self.scrollTo(index)


class FaceList(ImageList):
    renameRequested = Signal(int, str)
    referenceReady = Signal()

    def __init__(self, *args):
        super().__init__(*args)
        self.names = []
        self.editable = True
        self.previews = {}
        self.deferred = {}
        self.dragging = False
        self.fast_scroll = False
        self.stop_comparison = Event()
        self.trim_timer = QTimer(self)
        self.trim_timer.setSingleShot(True)
        self.trim_timer.timeout.connect(lambda: self.cancel_outside(self.parent()))
        self.neighbor_timer = QTimer(self)
        self.neighbor_timer.setSingleShot(True)
        self.neighbor_timer.timeout.connect(self.load_neighbors)
        self.neighbors = set()
        self.last_offset = 0

    def load_neighbors(self):
        view = self.parent()
        if self.dragging or self.tasks.closed or not view.isVisible() or self.scroll_retry.isActive():
            return
        if self.pending:
            self.neighbor_timer.start(120)
            return
        viewport = view.viewport().rect()
        first = view.indexAt(QPoint(1, 1))
        if not first.isValid():
            return
        bar = view.verticalScrollBar() if view.isWrapping() else view.horizontalScrollBar()
        reverse = bar.value() < self.last_offset
        self.last_offset = bar.value()
        cell = view.visualRect(first)
        columns = max(1, viewport.width() // max(1, cell.width()))
        count = min(columns, 4, self.tasks.limits.thumbnails)
        row = first.row()
        if reverse:
            row = max(0, row - count)
        else:
            while row < self.rowCount() and viewport.intersects(view.visualRect(self.index(row))):
                row += 1
        self.neighbors = set(range(row, min(row + count, self.rowCount())))
        for number in self.neighbors:
            if isinstance(self.items[number][1], FaceCover):
                self.request(self.index(number))

    def begin_drag(self):
        self.dragging = True
        self.stop_comparison.set()
        self.neighbor_timer.stop()
        self.neighbors.clear()
        self.trim_timer.stop()
        self.scroll_retry.stop()
        self.repaint_timer.stop()
        # Keep running jobs registered until their callbacks arrive.
        for path, (_, job) in list(self.pending.items()):
            if job.cancel():
                del self.pending[path]
                self.previews.pop(path, None)

    def end_drag(self):
        self.dragging = False
        self.neighbor_timer.start(160)
        self.scroll_retries = 0
        self.scroll_retry.start(0)
        self.repaint_timer.start(0)
        if self.parent().organizing:
            self.referenceReady.emit()

    def request(self, index):
        if self.dragging:
            return
        if self.stop_comparison.is_set() and isinstance(self.items[index.row()][1], FaceCover):
            if self.fast_scroll or len(self.pending) >= 3 or self.items[index.row()][1] in self.deferred:
                return
        super().request(index)

    def finish_scroll(self):
        if self.dragging:
            return
        self.fast_scroll = False
        self.scroll_distance = 0
        if self.stop_comparison.is_set():
            self.stop_comparison = Event()
        super().finish_scroll()

    def scrolling(self, view, distance):
        if self.dragging:
            return
        self.stop_comparison.set()
        now = monotonic()
        if now - self.scroll_start > .05:
            self.scroll_start = now
            self.scroll_distance = 0
        self.scroll_distance += distance
        if not self.fast_scroll and self.scroll_distance >= view.row_height():
            self.fast_scroll = True
            self.cancel_outside(view)
        self.neighbors.clear()
        self.neighbor_timer.start(160)
        # Paint requests newly exposed cells immediately. Only do a full
        # viewport scan once wheel movement settles.
        self.scroll_retries = 0
        if self.pending and not self.trim_timer.isActive():
            self.trim_timer.start(32)
        self.scroll_retry.start(65)

    def publish_thumbnails(self):
        # Face cells have fixed geometry. Avoid triggering a full list layout
        # for every preview and final icon while the scrollbar is moving.
        self.repaint_timer.stop()
        if self.dragging:
            return
        rows, self.ready_rows = self.ready_rows, set()
        view = self.parent()
        viewport = view.viewport()
        for row in rows:
            rect = view.visualRect(self.index(row))
            if viewport.rect().intersects(rect):
                viewport.update(rect)
        if 0 in rows and view.organizing:
            self.referenceReady.emit()

    def cancel_pending(self):
        self.stop_comparison.set()
        self.stop_comparison = Event()
        self.fast_scroll = False
        self.neighbor_timer.stop()
        self.neighbors.clear()
        self.last_offset = 0
        self.trim_timer.stop()
        super().cancel_pending()
        self.previews.clear()
        self.deferred.clear()

    def cancel_outside(self, view):
        super().cancel_outside(view)
        for path, (row, _) in list(self.deferred.items()):
            if not view.viewport().rect().intersects(view.visualRect(self.index(row))):
                del self.deferred[path]
        for path in self.previews.keys() - self.pending.keys() - self.deferred.keys():
            del self.previews[path]

    def submit_thumbnail(self, path, done):
        if not isinstance(path, FaceCover):
            return super().submit_thumbnail(path, done)
        items, size = self.items, self.size

        def refine(preview):
            if self.tasks.closed or self.items is not items or self.size != size:
                return
            if isinstance(preview, QImage) or len(path.candidates) == 1:
                done(preview)
                return
            row, _ = self.pending[path]
            if self.dragging:
                self.pending.pop(path, None)
                return
            view = self.parent()
            rect = view.visualRect(self.index(row))
            if (row not in self.neighbors and rect.isValid() and not view.viewport().rect().intersects(rect)
                    and not (row == 0 and view.organizing)):
                self.pending.pop(path, None)
                return
            if preview is not None:
                self.previews[path] = QIcon(QPixmap.fromImage(preview[0]))
            stop = self.stop_comparison
            if stop.is_set():
                self.pending.pop(path, None)
                self.deferred[path] = (row, preview)
                view.viewport().update(rect)
                return

            def finished(image):
                if image is None and stop.is_set():
                    if items is self.items and size == self.size:
                        self.pending.pop(path, None)
                        self.previews.pop(path, None)
                        if not self.dragging and not self.stop_comparison.is_set():
                            view.viewport().update(view.visualRect(self.index(row)))
                    return
                done(image)

            # Queue the remaining comparisons behind the other visible first crops.
            job = self.tasks.run(partial(path.finish_image, size, preview, stop), finished,
                                 lambda error: done(preview[0] if preview else None),
                                 executor=self.tasks.thumbnails)
            self.pending[path] = (row, job)
            self.ready_rows.add(row)
            if not self.repaint_timer.isActive():
                self.repaint_timer.start(16)

        saved = self.deferred.pop(path, None)
        work = (lambda: saved[1]) if saved else partial(path.first_image, size)
        return self.tasks.run(work, refine, lambda error: refine(None),
                              executor=self.tasks.thumbnails)

    def _loaded(self, items, size, number, path, image):
        if items is self.items and size == self.size:
            self.previews.pop(path, None)
            if not self.dragging and number not in self.neighbors and isinstance(path, FaceCover):
                self.neighbor_timer.start(160)
        super()._loaded(items, size, number, path, image)

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and self.editable:
            flags |= Qt.ItemIsEditable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DecorationRole and index.isValid() and self.previews:
            preview = self.previews.get(self.items[index.row()][1])
            if preview is not None:
                return preview
        if role == Qt.ToolTipRole and index.isValid():
            return super().data(index)
        if role == Qt.EditRole and index.isValid() and index.row() < len(self.names):
            return self.names[index.row()]
        return super().data(index, role)

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not self.editable or not index.isValid():
            return False
        if value.strip() != self.names[index.row()]:
            self.renameRequested.emit(index.row(), value.strip())
        return True


class FaceDelegate(PreviewDelegate):
    @property
    def preview_enabled(self):
        return not self.view.images.stop_comparison.is_set() and super().preview_enabled

    avatar_edit = None

    def edit_avatar(self, index, name, save):
        self.avatar_edit = name, save
        try:
            self.view.edit(index)
        finally:
            self.avatar_edit = None

    def setModelData(self, editor, model, index):
        if hasattr(editor, "save_avatar"):
            editor.save_avatar(editor.text().strip())
        else:
            super().setModelData(editor, model, index)

    def setEditorData(self, editor, index):
        # Qt also calls this when a background thumbnail finishes loading.
        if not editor.property("nameInitialized"):
            super().setEditorData(editor, index)
            editor.setProperty("nameInitialized", True)

    def createEditor(self, parent, option, index):
        self.dismiss()
        editor = QLineEdit(parent)
        if self.avatar_edit is not None:
            name, editor.save_avatar = self.avatar_edit
            editor.setText(name)
            editor.selectAll()
            editor.setProperty("nameInitialized", True)
            editor.setToolTip(t("faces.avatar_name_hint"))
        else:
            editor.setMaxLength(80)
        editor.setAlignment(Qt.AlignCenter)
        editor.setPlaceholderText(t("faces.avatar_name" if self.avatar_edit else "faces.name"))
        editor.setStyleSheet("QLineEdit { padding: 0; margin: 0; min-height: 0; }")
        return editor

    def sizeHint(self, option, index):
        side = self.view.iconSize().width()
        width = side + 12
        if self.view.isWrapping():
            available = self.view.viewport().width()
            # QListView wraps even at an exact fit. Leave one pixel at the edge.
            columns = max(1, available // width)
            width = max(1, (available - 1) // columns)
        return QSize(width, side + 12 + 2 * option.fontMetrics.height())

    def icon_rect(self, index):
        rect = self.view.visualRect(index)
        size = self.view.iconSize()
        return QRect(rect.topLeft() + QPoint((rect.width() - size.width()) // 2, 5), size)

    def caption_rect(self, rect, metrics):
        return QRect(rect.left() + 1, rect.top() + self.view.iconSize().height() + 6, rect.width() - 2, metrics.height() + 4)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(self.caption_rect(option.rect, option.fontMetrics))

    def avatar_rect(self, index):
        if not index.isValid() or index.row() not in self.view.avatar_counts:
            return QRect()
        photo = self.icon_rect(index)
        text = str(self.view.avatar_counts[index.row()])
        width = max(26, self.view.fontMetrics().horizontalAdvance(text) + 14)
        return QRect(photo.right() - width - 3, photo.top() + 4, width, 24)

    def pencil_rect(self, index):
        if not index.isValid() or index.data(Qt.EditRole) or not index.model().editable:
            return QRect()
        rect = self.caption_rect(self.view.visualRect(index), self.view.fontMetrics())
        rect.setLeft(rect.right() - rect.height() - 2)
        return rect

    def paint_name(self, painter, option, index, name, rect):
        painter.save()
        rect = rect.adjusted(3, 0, -3, 0)
        if index.data(Qt.EditRole):
            font = painter.font()
            font.setBold(True)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            name = metrics.elidedText(name, Qt.ElideRight, rect.width() - 12)
            center = rect.center()
            rect.setWidth(metrics.horizontalAdvance(name) + 12)
            rect.moveCenter(center)
            tint = option.palette.highlight().color()
            tint.setAlpha(55)
            painter.setBrush(tint)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(option.palette.text().color())
        else:
            if option.state & QStyle.State_MouseOver and index.model().editable:
                pencil = self.pencil_rect(index)
                rect.setRight(pencil.left() - 1)
                painter.save()
                painter.translate(pencil.center())
                painter.rotate(-45)
                painter.setPen(Qt.NoPen)
                painter.setBrush(option.palette.text())
                painter.drawRect(-4, -2, 9, 4)
                painter.drawRect(6, -2, 2, 4)
                painter.drawPolygon([QPoint(-8, 0), QPoint(-5, -2), QPoint(-5, 2)])
                painter.restore()
            name = option.fontMetrics.elidedText(name, Qt.ElideRight, rect.width())
            muted = option.palette.text().color()
            muted.setAlpha(175)
            painter.setPen(muted)
        painter.drawText(rect, Qt.AlignCenter, name)
        painter.restore()

    def paint(self, painter, option, index):
        model = index.model()
        if model.dragging or model.fast_scroll:
            # Use the supplied cell geometry; avoid layout queries and decoding.
            text, path = model.items[index.row()]
            size = self.view.iconSize()
            photo = QRect(option.rect.topLeft() + QPoint((option.rect.width() - size.width()) // 2, 5), size)
            icon = model.icons.get(path) or model.previews.get(path)
            if icon is not None:
                icon.paint(painter, photo, Qt.AlignCenter)
            else:
                painter.fillRect(photo, option.palette.alternateBase())
            painter.save()
            painter.setPen(option.palette.text().color())
            rect = self.caption_rect(option.rect, option.fontMetrics)
            painter.drawText(rect, Qt.AlignCenter, option.fontMetrics.elidedText(
                text.rpartition("\n")[0], Qt.ElideRight, rect.width()))
            painter.restore()
            return
        model.request(index)
        painter.save()
        painter.setClipRect(option.rect)
        grid = self.view
        row = index.row()
        selected = row in grid.checked if grid.organizing else bool(option.state & QStyle.State_Selected)
        highlight = option.palette.highlight().color()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected or option.state & QStyle.State_MouseOver:
            tint = QColor(highlight)
            tint.setAlpha(48 if selected else 24)
            painter.setBrush(tint)
            painter.setPen(QPen(highlight, 2) if selected else Qt.NoPen)
            painter.drawRoundedRect(option.rect.adjusted(1, 1, -1, -1), 7, 7)
        photo = self.icon_rect(index)
        index.data(Qt.DecorationRole).paint(painter, photo, Qt.AlignCenter)
        name, _, details = index.data().rpartition("\n")
        count, _, score = details.partition(" · ")
        rect = self.caption_rect(option.rect, option.fontMetrics)
        self.paint_name(painter, option, index, name, rect)
        painter.setPen(option.palette.text().color())
        font = painter.font()
        font.setPixelSize(max(11, option.fontMetrics.height() * 2 // 3))
        painter.setFont(font)

        def badge(text, corner, color=Qt.white):
            metrics = painter.fontMetrics()
            box = QRect(0, 0, metrics.horizontalAdvance(text) + 8, metrics.height() + 2)
            box.moveTopLeft(photo.topLeft())
            if corner & Qt.AlignBottom:
                box.moveBottom(photo.bottom())
            if corner & Qt.AlignRight:
                box.moveRight(photo.right())
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(12, 17, 24, 215))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(color)
            painter.drawText(box, Qt.AlignCenter, text)

        painter.drawText(rect.translated(0, option.fontMetrics.height()), Qt.AlignCenter, count)
        if row == grid.reference:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(highlight, 3))
            painter.drawRoundedRect(photo.adjusted(-1, -1, 1, 1), 4, 4)
        if score:
            badge(score, Qt.AlignBottom | Qt.AlignRight)
        if row in grid.avatar_counts:
            box = self.avatar_rect(index)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(20, 25, 36, 225))
            painter.drawRoundedRect(box, 10, 10)
            painter.setPen(Qt.white)
            painter.setFont(option.font)
            painter.drawText(box, Qt.AlignCenter, str(grid.avatar_counts[row]))
        if grid.organizing or selected:
            if not grid.organizing or row:
                box = QRect(photo.topLeft(), QSize(18, 18))
                painter.setBrush(highlight if selected else QColor(12, 17, 24, 200))
                painter.setPen(QPen(Qt.white, 1))
                painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 3, 3)
                if selected:
                    painter.setPen(QPen(option.palette.highlightedText().color(), 2))
                    origin = box.topLeft()
                    painter.drawPolyline([origin + QPoint(4, 9), origin + QPoint(8, 13), origin + QPoint(14, 5)])
            if grid.organizing and row in grid.sparse:
                badge(" ! ", Qt.AlignBottom, QColor("#ffcc65"))
        painter.restore()


class FaceStrip(ImageGrid):
    selectionFinished = Signal()
    historyRequested = Signal(int)
    avatarsRequested = Signal(int)
    manageRequested = Signal(int)
    avatarNameRequested = Signal(int)
    coverRequested = Signal(int)
    splitRequested = Signal(int)
    checksChanged = Signal()
    mergeRequested = Signal()
    addRequested = Signal(int)
    deleteGroupRequested = Signal(int)
    model_class = FaceList

    def __init__(self, tasks):
        super().__init__(tasks, size=160, multiple=True)
        self.scroll_frame = QTimer(self)
        self.scroll_frame.setSingleShot(True)
        self.scroll_frame.setTimerType(Qt.PreciseTimer)
        self.scroll_frame.timeout.connect(self.viewport().update)
        self.setViewMode(QListView.ListMode)
        self.setFlow(QListView.LeftToRight)
        self.setGridSize(QSize())
        self.grid_height = 0
        self.reference = -1
        self.avatar_counts = {}
        self.avatar_management = False
        self.organizing = False
        self.range_anchor = QPersistentModelIndex()
        self.range_press = False
        self.range_base = None
        self.selecting_with_mouse = False
        self.checked = set()
        self.sparse = set()
        self.setResizeMode(QListView.Adjust)
        self.setIconSize(QSize(96, 96))
        self.setLayoutMode(QListView.SinglePass)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setEditTriggers(QAbstractItemView.EditKeyPressed)
        self.menuRequested.connect(self.context_menu)
        self.setItemDelegate(FaceDelegate(self))
        for bar in (self.horizontalScrollBar(), self.verticalScrollBar()):
            bar.sliderPressed.connect(self.images.begin_drag)
            bar.sliderReleased.connect(self.images.end_drag)
        self.horizontalScrollBar().valueChanged.connect(self.itemDelegate().dismiss)
        self.expand(False)
        self.rename_hover = QShortcut(QKeySequence("F2"), self)
        self.rename_hover.setAutoRepeat(False)
        self.rename_hover.setEnabled(False)
        self.rename_hover.activated.connect(self.edit_hovered)
        self.add_hover = QShortcut(QKeySequence("F3"), self)
        self.add_hover.setAutoRepeat(False)
        self.add_hover.setEnabled(False)
        self.add_hover.activated.connect(self.add_hovered)
        self.hover_point = None
        self.setMouseTracking(True)

    def scrollContentsBy(self, dx, dy):
        if not hasattr(self, "scroll_frame") or self.state() == QAbstractItemView.EditingState:
            super().scrollContentsBy(dx, dy)
            return
        # Per-pixel QListView geometry follows the scrollbar value directly.
        # Avoid copying old viewport pixels for every intermediate position.
        self.images.scrolling(self, abs(dx) + abs(dy))
        if self.images.dragging or self.images.fast_scroll:
            if not self.scroll_frame.isActive():
                self.scroll_frame.start(16)
        else:
            QListView.scrollContentsBy(self, dx, dy)

    @staticmethod
    def history_step(event):
        if event.modifiers() == Qt.AltModifier:
            return {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if not event.modifiers():
            return {Qt.Key_Back: -1, Qt.Key_Forward: 1}.get(event.key())

    def event(self, event):
        # The viewer also registers Alt+Left/Right at window scope.
        if event.type() == QEvent.ShortcutOverride and self.history_step(event):
            event.accept()
            return True
        return super().event(event)

    def viewportEvent(self, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease):
            if event.button() in (Qt.BackButton, Qt.ForwardButton):
                if event.type() != QEvent.MouseButtonRelease:
                    self.setFocus()
                    self.historyRequested.emit(-1 if event.button() == Qt.BackButton else 1)
                event.accept()
                return True
        if event.type() in (QEvent.UngrabMouse, QEvent.Hide, QEvent.WindowDeactivate):
            self.finish_mouse_selection()
        if hasattr(self, "add_hover") and event.type() in (QEvent.MouseMove, QEvent.Leave, QEvent.Hide):
            self.hover_point = event.position().toPoint() if event.type() == QEvent.MouseMove else None
            self.rename_hover.setEnabled(self.hover_point is not None and self.indexAt(self.hover_point).isValid())
            self.add_hover.setEnabled(self.rename_hover.isEnabled())
        return super().viewportEvent(event)

    def edit_hovered(self):
        if self.hover_point is not None and self.images.editable and self.state() != QAbstractItemView.EditingState:
            index = self.indexAt(self.hover_point)
            if index.isValid():
                self.setFocus()
                # Changing selection would re-sort similar faces and close the editor.
                if self.avatar_management:
                    self.avatarNameRequested.emit(index.row())
                else:
                    self.edit(index)

    def add_hovered(self):
        if self.hover_point is not None:
            self.request_add(self.indexAt(self.hover_point))

    def request_add(self, index):
        if index.isValid() and self.images.editable and self.state() != QAbstractItemView.EditingState:
            if index.row() in self.avatar_counts:
                self.manageRequested.emit(index.row())
            else:
                self.addRequested.emit(index.row())

    def context_menu(self, number, position):
        index = self.images.index(number)
        if not index.isValid() or not self.images.editable:
            return
        menu = popup_menu(self)
        person_key = "faces.rename_person" if number in self.avatar_counts else "faces.person_name"
        rename = menu.addAction(t(person_key) + ("" if self.avatar_management else "\tF2"))
        items = self.images.items
        def begin_edit():
            if items is self.images.items and self.images.editable:
                self.edit(index)

        rename.triggered.connect(begin_edit)
        if number in self.avatar_counts:
            menu.addAction(t("faces.edit"), lambda: items is self.images.items and self.splitRequested.emit(number))
            menu.addAction(t("faces.manage_avatars"), lambda: items is self.images.items and
                           self.manageRequested.emit(number))
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(position)
            return

        avatar_action = t("faces.avatar_name") + ("\tF2" if self.avatar_management else "")
        menu.addAction(avatar_action, lambda: items is self.images.items and self.avatarNameRequested.emit(number))

        def add_to_group():
            if items is self.images.items and self.images.editable:
                self.addRequested.emit(number)

        menu.addAction(t("faces.add") + "\tF3", add_to_group)

        def delete_group():
            if items is self.images.items and self.images.editable:
                self.deleteGroupRequested.emit(number)

        menu.addAction(t("faces.cover"), lambda: items is self.images.items and self.coverRequested.emit(number))
        split = menu.addAction(t("faces.edit"))
        split.triggered.connect(lambda: items is self.images.items and self.splitRequested.emit(number))
        menu.addAction(t("faces.delete_group"), delete_group)
        if not self.organizing and self.selectionModel().isSelected(index) and len(self.selectedIndexes()) > 1:
            menu.addAction(t("faces.merge")).triggered.connect(lambda: self.mergeRequested.emit())
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(position)

    def toggle_candidate(self, index, extend=False):
        if not index.isValid():
            return
        if extend:
            start, end = sorted((max(0, self.range_anchor.row()), index.row()))
            if self.range_base is None:
                self.range_base = self.checked.copy()
            self.checked = self.range_base.union(range(start, end + 1))
            self.viewport().update()
        else:
            self.range_base = None
            self.range_anchor = QPersistentModelIndex(index)
            if index.row() == 0:
                return
            self.checked.symmetric_difference_update({index.row()})
            self.viewport().update(self.visualRect(index))
        self.checksChanged.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not event.modifiers():
            pos = event.position().toPoint()
            index = self.indexAt(pos)
            if self.itemDelegate().avatar_rect(index).contains(pos):
                self.avatarsRequested.emit(index.row())
                event.accept()
                return
            if (self.avatar_management and index.isValid() and self.images.editable
                    and self.itemDelegate().caption_rect(self.visualRect(index), self.fontMetrics()).contains(pos)):
                self.avatarNameRequested.emit(index.row())
                event.accept()
                return
            if self.itemDelegate().pencil_rect(index).contains(pos):
                self.edit(index)
                event.accept()
                return
        if self.organizing and event.button() == Qt.LeftButton:
            self.range_press = True
            self.toggle_candidate(self.indexAt(event.position().toPoint()),
                                  bool(event.modifiers() & Qt.ShiftModifier))
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            index = self.indexAt(event.position().toPoint())
            self.selecting_with_mouse = True
            if index.isValid() and event.modifiers() & Qt.ShiftModifier:
                # Select in display order, including across wrapped rows.
                self.range_press = True
                selected = self.selectedIndexes()
                if len(selected) == 1:
                    self.range_anchor = QPersistentModelIndex(selected[0])
                elif not self.range_anchor.isValid():
                    anchor = max(0, self.currentIndex().row())
                    self.range_anchor = QPersistentModelIndex(self.images.index(anchor))
                anchor = self.range_anchor.row()
                start, end = sorted((anchor, index.row()))
                selection = QItemSelection(self.images.index(start), self.images.index(end))
                flags = (QItemSelectionModel.Select if event.modifiers() & Qt.ControlModifier
                         else QItemSelectionModel.ClearAndSelect)
                self.selectionModel().setCurrentIndex(index, QItemSelectionModel.NoUpdate)
                self.selectionModel().select(selection, flags)
                event.accept()
                return
            self.range_anchor = QPersistentModelIndex(index)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # The custom Shift press bypasses QListView. Its drag selection would
        # otherwise use the previous native press position, even after a reset.
        if self.range_press and event.buttons() & Qt.LeftButton:
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.range_press and event.button() == Qt.LeftButton:
            event.accept()
        else:
            super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self.finish_mouse_selection()

    def finish_mouse_selection(self):
        self.range_press = False
        if getattr(self, "selecting_with_mouse", False):
            self.selecting_with_mouse = False
            self.selectionFinished.emit()

    def keyPressEvent(self, event):
        step = self.history_step(event)
        if step:
            if not event.isAutoRepeat():
                self.historyRequested.emit(step)
            event.accept()
            return
        if self.avatar_management and event.key() == Qt.Key_F2 and not event.modifiers():
            if not event.isAutoRepeat() and self.images.editable and self.state() != QAbstractItemView.EditingState:
                selected = self.selectedIndexes()
                index = selected[0] if len(selected) == 1 else self.currentIndex()
                if index.isValid():
                    self.avatarNameRequested.emit(index.row())
            event.accept()
            return
        if event.key() == Qt.Key_F3 and not event.modifiers():
            if not event.isAutoRepeat():
                self.request_add(self.currentIndex())
            return
        if self.organizing and event.key() == Qt.Key_Space:
            self.toggle_candidate(self.currentIndex())
            return
        super().keyPressEvent(event)

    def row_height(self):
        return self.iconSize().height() + 12 + 2 * self.fontMetrics().height()

    def refresh_columns(self):
        if not self.isWrapping():
            return
        # AsNeeded reserves scrollbar space during layout even for one row.
        viewport = self.maximumViewportSize()
        columns = max(1, viewport.width() // (self.iconSize().width() + 12))
        fits = self.images.rowCount() <= columns * (viewport.height() // self.row_height())
        policy = Qt.ScrollBarAlwaysOff if fits else Qt.ScrollBarAsNeeded
        if self.verticalScrollBarPolicy() != policy:
            self.setVerticalScrollBarPolicy(policy)

    def sizeHint(self):
        hint = super().sizeHint()
        if self.isWrapping():
            hint.setHeight(self.grid_height or 2 * self.row_height() + 2 * self.frameWidth())
        else:
            hint.setHeight(self.minimumHeight())
        return hint

    def expand(self, expanded, size=None):
        first = self.indexAt(QPoint(2, 2))
        if size is not None:
            side = max(64, min(144, size))
            self.setIconSize(QSize(side, side))
        self.setWrapping(expanded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff if expanded else Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if expanded else Qt.ScrollBarAlwaysOff)
        height = self.row_height() + 2 * self.frameWidth()
        if expanded:
            self.setMaximumHeight(16777215)
            self.setMinimumHeight(height)
        else:
            self.setFixedHeight(height + self.horizontalScrollBar().sizeHint().height())
        self.refresh_columns()
        self.updateGeometry()

        self.doItemsLayout()
        if first.isValid():
            if expanded:
                self.scrollTo(first, QListView.PositionAtTop)
            else:
                bar = self.horizontalScrollBar()
                bar.setValue(bar.value() + self.visualRect(first).left())

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier and event.angleDelta().y():
            self.expand(self.isWrapping(), self.iconSize().width() + (16 if event.angleDelta().y() > 0 else -16))
            event.accept()
            return
        if not self.isWrapping() and event.angleDelta().y() and self.horizontalScrollBar().maximum():
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - (event.pixelDelta().y() or round(event.angleDelta().y() * (self.iconSize().width() + 12) / 120)))
            event.accept()
        else:
            super().wheelEvent(event)


class Photo(_ImageKeys, QGraphicsView):
    faceClicked = Signal(int)
    readyChanged = Signal(bool)
    deleteRequested = Signal()
    closeRequested = Signal()
    menuRequested = Signal(object)
    backRequested = Signal()

    def space_click(self, double):
        if double:
            self.closeRequested.emit()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.zoom = 0
        self.status = None
        self.face_labels = ()
        self.face_press = None
        self.face_pointer = None
        self.setMouseTracking(True)

    def show_status(self, failed=False):
        self.face_labels = ()
        self.face_press = None
        self.scene().clear()
        self.readyChanged.emit(False)
        self.status = "failed" if failed else "loading"
        self.viewport().update()

    def face_rects(self):
        if self.status or not self.face_labels:
            return
        item = self.scene().items()[0]
        for (x, y, right, bottom), title, group in self.face_labels:
            box = self.mapFromScene(item.mapToScene(QRect(x, y, right-x, bottom-y))).boundingRect()
            yield box, title, group

    def face_at(self, pos):
        for box, _, group in reversed(list(self.face_rects())):
            if box.contains(pos):
                return group
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            group = self.face_at(pos)
            self.face_press = (pos, group) if group is not None else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self.face_labels:
            self.face_pointer = None
        else:
            pos = event.position().toPoint()
            if self.face_pointer != pos:
                old, self.face_pointer = self.face_pointer, pos
                for box, _, _ in self.face_rects():
                    if box.contains(pos) != (old is not None and box.contains(old)):
                        self.viewport().update()
                        break
        if self.face_press and (event.position().toPoint() - self.face_press[0]).manhattanLength() >= QApplication.startDragDistance():
            self.face_press = None
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        press, self.face_press = self.face_press, None
        super().mouseReleaseEvent(event)
        if press and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if (pos - press[0]).manhattanLength() < QApplication.startDragDistance() and self.face_at(pos) == press[1]:
                self.faceClicked.emit(press[1])

    def leaveEvent(self, event):
        if self.face_pointer is not None:
            self.face_pointer = None
            self.viewport().update()
        super().leaveEvent(event)

    def draw_faces(self, painter):
        painter.setRenderHint(QPainter.Antialiasing)
        hovered = None
        for box, title, _ in self.face_rects():
            if not box.intersects(self.viewport().rect()):
                continue
            if self.face_pointer is not None and box.contains(self.face_pointer):
                hovered = box, title
            length = min(16, box.width() // 5, box.height() // 5)
            # A faint backing keeps the corners visible over bright backgrounds.
            for color, width in ((QColor(0, 0, 0, 48), 2.5), (QColor(255, 255, 255, 140), 1.25)):
                painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                for corner, dx, dy in ((box.topLeft(), 1, 1), (box.topRight(), -1, 1),
                                       (box.bottomLeft(), 1, -1), (box.bottomRight(), -1, -1)):
                    painter.drawPolyline([corner + QPoint(dx * length, 0), corner,
                                          corner + QPoint(0, dy * length)])
        if hovered is None:
            return
        box, title = hovered
        painter.setPen(QPen(QColor(255, 255, 255, 165), 1))
        painter.drawRoundedRect(box, 4, 4)
        visible = box.intersected(self.viewport().rect())
        metrics = painter.fontMetrics()
        text = metrics.elidedText(title, Qt.ElideRight, max(1, self.viewport().width() - 24))
        area = QRect(0, 0, metrics.horizontalAdvance(text) + 14, metrics.height() + 6)
        area.moveLeft(max(4, min(visible.center().x() - area.width() // 2,
                                 self.viewport().width() - area.width() - 4)))
        area.moveTop(max(4, visible.top() - area.height() - 5) if visible.top() > area.height() + 8
                     else visible.top() + 5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(20, 23, 28, 175))
        painter.drawRoundedRect(area, 5, 5)
        painter.setPen(Qt.white)
        painter.drawText(area, Qt.AlignCenter, text)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.status and self.face_labels:
            with QPainter(self.viewport()) as painter:
                self.draw_faces(painter)
        if self.status:
            with QPainter(self.viewport()) as painter:
                draw_status(painter, self.viewport().rect(), self.palette(), self.status == "failed")

    preferences = None
    rotation_key = None

    def show_image(self, image, faces=(), *, path=None):
        self.face_press = None
        self.face_labels = faces
        self.status = None
        self.scene().clear()
        item = self.scene().addPixmap(QPixmap.fromImage(image))
        item.setTransformationMode(Qt.SmoothTransformation)
        self.rotation_key = None
        if path is not None and self.preferences is not None:
            from hashlib import sha256
            self.rotation_key = "rotation/" + sha256(str(path).encode("utf8")).hexdigest()
            angle = self.preferences.value(self.rotation_key, 0, type=int)
            if angle in (90, 180, 270):
                item.setRotation(angle)
        self.setSceneRect(item.sceneBoundingRect())
        self.zoom = 0
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
        self.readyChanged.emit(True)

    def turn(self, degrees):
        items = self.scene().items()
        if not items:
            return
        item = items[0]
        center = item.mapFromScene(self.mapToScene(self.viewport().rect().center()))
        item.setRotation((item.rotation() + degrees) % 360)
        if self.rotation_key:
            if item.rotation():
                self.preferences.setValue(self.rotation_key, int(item.rotation()))
            else:
                self.preferences.remove(self.rotation_key)
        self.setSceneRect(item.sceneBoundingRect())
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
        if self.zoom:
            self.scale(1.2 ** self.zoom, 1.2 ** self.zoom)
            self.centerOn(item.mapToScene(center))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_R and event.modifiers() in (Qt.NoModifier, Qt.ShiftModifier):
            if not event.isAutoRepeat():
                self.turn(-90 if event.modifiers() == Qt.ShiftModifier else 90)
            event.accept()
            return
        super().keyPressEvent(event)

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
