# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Collection cards drawn directly in the virtualized viewer grid."""
from PySide6.QtCore import QEvent, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QStyledItemDelegate, QStyle, QToolTip

from crustel.core.i18n_manager import t


RANK_COLORS = {
    "Common": ("#8798ae", "#506177"),
    "Rare": ("#418dee", "#1955a8"),
    "Epic": ("#a472ea", "#7236aa"),
    "Legendary": ("#edaa37", "#92550a"),
    "Mythic": ("#ed71b4", "#ab347f"),
}


def rank_brush(rank, rect):
    if rank != "Mythic":
        return QBrush(QColor(RANK_COLORS[rank][0]))
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    for i, shade in enumerate(("#ff88ad", "#aa78ff", "#49acfc", "#47ceb2", "#fabc57", "#ef73bb")):
        gradient.setColorAt(i / 5, QColor(shade))
    return QBrush(gradient)


def draw_cover(painter, icon, photo):
    extent = max(208, photo.width(), photo.height())
    pix = icon.pixmap(extent, extent)
    size = pix.size().scaled(photo.size(), Qt.KeepAspectRatioByExpanding)
    target = QRect(photo.topLeft(), size)
    target.moveCenter(photo.center())
    painter.drawPixmap(target, pix)


class CollectionNotice(QLabel):
    """Brief, non-blocking celebration of a newly unlocked achievement."""

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setTextFormat(Qt.PlainText)
        self.setProperty("heading", True)
        self.hide()
        self.life = QTimer(self)
        self.life.setSingleShot(True)
        self.life.timeout.connect(self.hide)
        self.burst = QTimer(self)
        self.burst.setInterval(35)
        self.burst.timeout.connect(self.advance)

    def announce(self, text, celebrate=False):
        self.setText(text)
        self.show()
        self.life.start(3000)
        self.burst.stop()
        if celebrate:
            self.frame = 0
            self.burst.start()

    def advance(self):
        self.frame += 1
        if self.frame >= 20:
            self.burst.stop()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.burst.isActive():
            return
        radius = self.fontMetrics().horizontalAdvance(self.text()) // 2 + 12
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setOpacity(1 - self.frame / 20)
            painter.setPen(Qt.NoPen)
            for sign in (-1, 1):
                for i, color in enumerate(("#ffad35", "#34c4ac", "#518aff", "#ffad35")):
                    painter.setBrush(QColor(color))
                    x = self.width() // 2 + sign * (radius + (2 + i) * self.frame)
                    y = self.height() // 2 + (i - 2) * self.frame // 2
                    painter.drawEllipse(x, y, 4, 4)


class LevelToast(CollectionNotice):
    """Overlay the window where the XP was earned without moving its contents."""

    def __init__(self):
        super().__init__()
        self.setObjectName("levelToast")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setWordWrap(True)
        self.life.setTimerType(Qt.PreciseTimer)
        self.countdown = QTimer(self)
        self.countdown.setInterval(33)
        self.countdown.timeout.connect(self.update)
        self.life.timeout.connect(self.countdown.stop)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.life.isActive():
            return
        track = QRect(12, self.height() - 10, self.width() - 24, 4)
        remaining = self.life.remainingTime() / self.life.interval()
        with QPainter(self) as painter:
            painter.fillRect(track, self.palette().mid())
            track.setWidth(round(track.width() * remaining))
            painter.fillRect(track, self.palette().highlight())

    def present(self, window, text):
        if self.parentWidget() is not window:
            if self.parentWidget() is not None:
                self.parentWidget().removeEventFilter(self)
            self.setParent(window)
            window.installEventFilter(self)
        self.announce(text, celebrate=True)
        self.countdown.start()
        self.reposition()
        self.raise_()

    def reposition(self):
        window = self.parentWidget()
        width = min(self.sizeHint().width() + 40, max(1, window.width() - 32))
        height = self.heightForWidth(width)
        self.setGeometry(window.width() - width - 16, max(0, window.height() - height - 16),
                         width, height)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and self.isVisible():
            self.reposition()
        return super().eventFilter(obj, event)


class CardDelegate(QStyledItemDelegate):
    favorite = Signal(int)

    def __init__(self, grid, *, show_folder_path=False):
        super().__init__(grid)
        self.show_folder_path = show_folder_path
        self.grid = grid
        self.viewport = grid.viewport()
        self.viewport.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.advance)
        self.fade = QTimer(self)
        self.fade.setInterval(25)
        self.fade.timeout.connect(self.blend)
        self.previous = None
        self.row = -1
        self.slide = 0
        self.shine = 0
        self.spark = QTimer(self)
        self.spark.setInterval(35)
        self.spark.timeout.connect(self.animate_star)
        self.spark_row = -1
        grid.images.modelAboutToBeReset.connect(self.stop)
        grid.verticalScrollBar().valueChanged.connect(self.stop)

    def stop(self):
        if self.row < 0 and self.spark_row < 0:
            return
        self.timer.stop()
        self.fade.stop()
        self.previous = None
        self.spark.stop()
        self.spark_row = -1
        self.row = -1
        self.slide = 0
        self.viewport.update()

    def animate_star(self):
        self.frame += 1
        if self.frame >= 12:
            self.spark.stop()
            self.spark_row = -1
        self.viewport.update()

    def advance(self):
        paths = self.grid.images.folders[self.row]
        self.previous = paths[self.slide]
        self.slide = (self.slide + 1) % len(paths)
        self.grid.images.request_path(self.grid.images.index(self.row), paths[self.slide])
        self.opacity = 0
        self.fade.start()
        self.viewport.update(self.grid.visualRect(self.grid.images.index(self.row)))

    def blend(self):
        model = self.grid.images
        path = model.folders[self.row][self.slide]
        if path not in model.icons:
            return
        self.opacity = min(1, self.opacity + .1)
        if self.opacity >= 1:
            self.fade.stop()
            self.previous = None
        self.viewport.update(self.grid.visualRect(model.index(self.row)))

    def eventFilter(self, obj, event):
        if obj is not self.viewport or self.grid.images.cards is None:
            return False
        kind = event.type()
        if kind == QEvent.ToolTip:
            index = self.grid.indexAt(event.pos())
            if index.isValid() and self.grid.images.cards[index.row()].folder:
                rect = self.grid.visualRect(index)
                if event.pos().y() < rect.bottom() - 68:
                    QToolTip.hideText()
                    return True
                QToolTip.showText(event.globalPos(), index.data(Qt.ToolTipRole), self.viewport,
                                  rect.adjusted(0, rect.height()-69, 0, 0))
                return True
        if kind in (QEvent.Leave, QEvent.Hide, QEvent.Wheel):
            self.stop()
        elif kind in (QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            pos = event.position().toPoint()
            index = self.grid.indexAt(pos)
            if not index.isValid():
                self.stop()
                return False
            rect = self.grid.visualRect(index)
            if kind == QEvent.MouseMove:
                if self.row != index.row():
                    self.stop()
                    self.row = index.row()
                    if len(self.grid.images.folders[self.row]) > 1:
                        self.timer.start()
                self.shine = pos.x() - rect.left()
                self.viewport.update(rect)
            elif event.button() == Qt.LeftButton and self.star(rect).contains(pos):
                if kind == QEvent.MouseButtonPress:
                    if not self.grid.images.cards[index.row()].favorite:
                        self.spark_row = index.row()
                        self.frame = 0
                        self.spark.start()
                    self.favorite.emit(index.row())
                return True
        return False

    def sizeHint(self, option, index):
        return self.grid.gridSize()

    @staticmethod
    def star(rect):
        return QRect(rect.right()-38, rect.top()+11, 26, 26)

    def paint(self, p, option, index):
        model = index.model()
        card = model.cards[index.row()]
        hover = index.row() == self.row
        selected = bool(option.state & QStyle.State_Selected)
        dark = option.palette.base().color().lightness() < 128
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = option.rect.adjusted(5, 6, -5, -6)
        if hover and card.folder:
            r.translate(0, -3)
        frame = "#ffb93e" if card.complete else ("#455570" if dark else "#cbd9eb")
        p.setPen(QPen(option.palette.highlight().color(), 2) if selected else QPen(QColor(frame), 1))
        if card.folder:
            rank = card.rank
            if selected or hover:
                p.setBrush(Qt.NoBrush)
                color = option.palette.highlight().color() if selected else QColor(RANK_COLORS[rank][0])
                p.setPen(QPen(color, 2 if selected else 1))
                p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 13, 13)
            p.setPen(QPen(rank_brush(rank, r), 2))
        p.setBrush(option.palette.base())
        p.drawRoundedRect(r, 11, 11)
        photo = r.adjusted(4, 4, -4, -62)
        clip = QPainterPath()
        clip.addRoundedRect(photo.toRectF(), 8, 8)
        p.save()
        p.setClipPath(clip)
        p.fillRect(photo, QColor("#253552"))
        if card.paths:
            model.request(index)
            path = card.paths[self.slide if hover else 0]
            model.request_path(index, path)
            icon = model.icons.get(path)
            previous = model.icons.get(self.previous) if hover and self.previous else None
            if previous and not previous.isNull():
                draw_cover(p, previous, photo)
                p.setOpacity(self.opacity)
            elif not icon or icon.isNull():
                icon = model.icons.get(card.paths[0])
            if icon and not icon.isNull():
                draw_cover(p, icon, photo)
            p.setOpacity(1)
        else:
            p.setPen(QColor("#879bb9"))
            p.drawText(photo, Qt.AlignCenter, "—")
        shade = QLinearGradient(photo.topLeft(), photo.bottomLeft())
        shade.setColorAt(0, QColor(7, 16, 35, 78))
        shade.setColorAt(.45, QColor(7, 16, 35, 0))
        shade.setColorAt(1, QColor(7, 16, 35, 216))
        p.fillRect(photo, shade)
        if hover:
            x = option.rect.left() + self.shine
            glow = QLinearGradient(x-65, photo.top(), x+35, photo.bottom())
            glow.setColorAt(0, Qt.transparent)
            glow.setColorAt(1, Qt.transparent)
            glow.setColorAt(.5, QColor(255, 255, 255, 78))
            if card.folder:
                tint = QColor(RANK_COLORS[rank][0])
                tint.setAlpha(68)
                glow.setColorAt(.27, tint)
                glow.setColorAt(.68, QColor(94, 248, 255, 52))
                glow.setColorAt(.8, QColor(255, 143, 223, 42))
            p.fillRect(photo, glow)
        p.restore()
        font = option.font
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        p.setPen(Qt.white)
        p.drawText(photo.adjusted(8, 0, -7, -5), Qt.AlignBottom | Qt.AlignLeft,
                   t("viewer.folder_count", count=len(card.paths)))
        if card.world_count:
            p.drawText(photo.adjusted(8, 0, -7, -5), Qt.AlignBottom | Qt.AlignRight,
                       t("memory.world_count", n=card.world_count))
        star = self.star(option.rect)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(13, 22, 40, 175))
        p.drawEllipse(star)
        p.setPen(QColor("#ffcf50") if card.favorite else Qt.white)
        font.setPixelSize(17)
        p.setFont(font)
        p.drawText(star, Qt.AlignCenter, "★" if card.favorite else "☆")
        if index.row() == self.spark_row:
            p.save()
            p.translate(star.center())
            p.setPen(QPen(QColor(255, 199, 47, 255 - self.frame * 20), 2, Qt.SolidLine, Qt.RoundCap))
            for _ in range(8):
                p.rotate(45)
                p.drawLine(9+self.frame, 0, 13+self.frame, 0)
            p.restore()
        if card.folder:
            p.save()
            p.translate(photo.left()+7, photo.top()+9)
            p.setPen(QPen(QColor(255, 255, 255, 205), 1))
            p.setBrush(QColor("#ffbf50"))
            p.drawRoundedRect(0, 0, 9, 7, 2, 2)
            p.drawRoundedRect(0, 3, 20, 13, 2, 2)
            p.restore()
        if card.complete or card.new:
            badge = QRect(photo.left()+(32 if card.folder else 6), photo.top()+6, 44, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffcb5c" if card.complete else "#74efd4"))
            p.drawRoundedRect(badge, 6, 6)
            p.setPen(QColor("#142842"))
            font.setPixelSize(11)
            p.setFont(font)
            p.drawText(badge, Qt.AlignCenter, "✓" if card.complete else "NEW")
        line = QRect(r.left()+10, photo.bottom()+4, r.width()-20, 21)
        title_line = QRect(line)
        if card.folder:
            font.setPixelSize(10)
            p.setFont(font)
            width = p.fontMetrics().horizontalAdvance(rank.upper()) + 12
            badge = QRect(line.right()-width+1, line.top()+2, width, 17)
            accent, ink = RANK_COLORS[rank]
            fill = QColor(accent)
            fill.setAlpha(42)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(badge, 5, 5)
            p.setPen(QColor(accent).lighter(135) if dark else QColor(ink))
            p.drawText(badge, Qt.AlignCenter, rank.upper())
            title_line.setRight(badge.left()-4)
        font.setPixelSize(13)
        p.setFont(font)
        p.setPen(option.palette.text().color())
        p.drawText(title_line, Qt.AlignVCenter, p.fontMetrics().elidedText(card.title, Qt.ElideRight, title_line.width()))
        line.translate(0, 18)
        font.setBold(False)
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(QColor("#bbcee7" if dark else "#52647e"))
        show_path = card.folder and self.show_folder_path
        detail = card.key if show_path else card.theme or card.subtitle
        if card.folder and card.show_progress:
            pct = f"{card.value * 100 // card.goal}%"
            p.drawText(line, Qt.AlignRight | Qt.AlignVCenter, pct)
            line.setRight(line.right()-39)
        elide = Qt.ElideMiddle if show_path else Qt.ElideRight
        p.drawText(line, Qt.AlignVCenter, p.fontMetrics().elidedText(detail, elide, line.width()))
        if card.show_progress:
            bar = QRect(r.left()+10, r.bottom()-10, r.width()-20, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#384961" if dark else "#e3ebf6"))
            p.drawRoundedRect(bar, 2, 2)
            bar.setWidth(round(bar.width()*min(1, card.value/card.goal)))
            p.setBrush(QColor("#f5ab32" if card.complete else "#4398f5"))
            p.drawRoundedRect(bar, 2, 2)
        p.restore()
