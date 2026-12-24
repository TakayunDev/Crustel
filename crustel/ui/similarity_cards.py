# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Similarity result cards, local exploration filters and side-by-side previews."""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from random import shuffle
import re

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QLinearGradient
from PySide6.QtWidgets import QStyledItemDelegate, QStyle, QLabel, QVBoxLayout

from crustel.ui.collection_cards import draw_cover
from crustel.core.i18n_manager import t
from crustel.ui.image_grid import decode
from crustel.ui.qt_support import label, row


MODES = ("precise", "look", "other", "time", "random", "hidden", "liked")


def score(raw):
    match = re.search(r"\[\s*(?:総合\s*)?([0-9.]+)(%?)", raw)
    if not match:
        return 0.
    return min(100., round(float(match[1]) * (1 if match[2] else 100), 2))


@dataclass
class Search:
    source: Path
    weight: int
    limit: int
    mode: str
    items: list
    trail: tuple
    preset: str = "balanced"


def difference(info, a, b):
    if a not in info or b not in info:
        return None, False
    day, world, _ = info[a]
    other, destination, _ = info[b]
    return abs((day-other).days), bool(world and destination and world != destination)


def candidate_count(mode, limit):
    return limit if mode == "precise" else max(200, limit * 3)


def filter_results(items, source, mode, limit, library, tags):
    pool = list(items)
    if mode == "look":
        features = {tag for tag in tags.get(source, {}) if tag.endswith(
            ("_hair", "_eyes", "_ears", "_dress", "_uniform", "_horns", "_tail"))}
        pool = [item for item in pool if not features.isdisjoint(tags.get(item[1], {}))]
    elif mode in ("other", "time"):
        def matches(item):
            days, different = difference(library.info, source, item[1])
            return different if mode == "other" else days is not None and days >= 365
        pool = [item for item in pool if matches(item)]
    elif mode == "hidden":
        pool.sort(key=lambda item: (item[1] in library.explored, str(item[1]) in library.seen))
    elif mode == "liked":
        profile = Counter()
        for key in library.favorites:
            if key.startswith("photo:"):
                profile.update(tags.get(Path(key[6:]), {}))
        pool = [item for item in pool if "photo:"+str(item[1]) not in library.favorites]
        def affinity(item):
            return sum(profile[tag]*weight for tag, weight in tags.get(item[1], {}).items())
        pool = sorted((item for item in pool if affinity(item)), key=affinity, reverse=True)
    elif mode == "random":
        shuffle(pool)
    return pool[:limit]


class MatchDelegate(QStyledItemDelegate):
    def __init__(self, pane):
        super().__init__(pane.grid)
        self.pane = pane
        self.viewport = pane.grid.viewport()
        self.viewport.installEventFilter(self)
        self.preview = QLabel(pane, Qt.ToolTip | Qt.WindowTransparentForInput)
        self.preview.setAttribute(Qt.WA_ShowWithoutActivating)
        self.preview.setStyleSheet("QLabel { background:#192335; color:white; border-radius:6px; }")
        layout = QVBoxLayout(self.preview)
        self.left, self.right = QLabel(), QLabel()
        for image in (self.left, self.right):
            image.setAlignment(Qt.AlignCenter)
            image.setFixedSize(224, 148)
        self.caption = label()
        self.caption.setAlignment(Qt.AlignCenter)
        layout.addWidget(row(self.left, self.right))
        layout.addWidget(self.caption)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(260)
        self.delay.timeout.connect(self.compare)
        self.number = -1
        self.generation = 0
        self.job = None
        self.reference = None
        self.reveal = QTimer(self)
        self.reveal.setInterval(25)
        self.reveal.timeout.connect(self.animate)
        self.frame = 18
        pane.grid.images.modelReset.connect(self.reveal_cards)
        pane.grid.images.modelAboutToBeReset.connect(self.dismiss)
        pane.grid.verticalScrollBar().valueChanged.connect(self.dismiss)

    def reveal_cards(self):
        if self.pane.items:
            self.frame = 0
            self.reveal.start()

    def animate(self):
        self.frame += 1
        if self.frame >= 18:
            self.reveal.stop()
        self.viewport.update()

    def dismiss(self):
        self.delay.stop()
        self.number = -1
        self.generation += 1
        if self.job:
            self.job.cancel()
            self.job = None
        self.preview.hide()

    def eventFilter(self, obj, event):
        if obj is self.viewport:
            kind = event.type()
            if kind == QEvent.ToolTip:
                return True
            if kind in (QEvent.Hide, QEvent.Leave, QEvent.MouseButtonPress, QEvent.Resize, QEvent.Wheel):
                self.dismiss()
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                pos = event.position().toPoint()
                index = self.pane.grid.indexAt(pos)
                if index.isValid() and self.heart(self.pane.grid.visualRect(index)).contains(pos):
                    self.pane.heart_result(index.row())
                    return True
            elif kind == QEvent.MouseMove and not event.buttons():
                pos = event.position().toPoint()
                number = -1 if self.pane.grid.search_index(pos).isValid() else self.pane.grid.indexAt(pos).row()
                if number != self.number:
                    self.dismiss()
                    if number >= 0:
                        self.number = number
                        self.delay.start()
        return False

    def compare(self):
        pane = self.pane
        current = pane.current
        if not current or not 0 <= self.number < len(pane.items) or not self.reference:
            return
        raw, path = pane.items[self.number]
        token = self.generation

        def loaded(image):
            if token != self.generation:
                return
            self.left.setPixmap(self.reference)
            self.right.setPixmap(QPixmap.fromImage(image))
            tags = pane.viewer._tag_index
            common = tags.get(current.source, {}).keys() & tags.get(path, {}).keys()
            days, _ = difference(pane.viewer.collection.info, current.source, path)
            value = score(raw)
            parts = [f"{t('picker.query_label').rstrip(':：')}  →  {value:.2f}%"]
            if current.source in tags and path in tags:
                parts.append(t("match.common", n=len(common)))
            if days is not None:
                parts.append(t("match.days", n=days))
            self.caption.setText("   ·   ".join(parts))
            self.preview.adjustSize()
            rect = pane.grid.visualRect(pane.grid.images.index(self.number))
            pos = self.viewport.mapToGlobal(rect.center())
            screen = pane.grid.screen().availableGeometry()
            x = self.viewport.mapToGlobal(rect.topLeft()).x() - self.preview.width() - 8
            if x < screen.left():
                x = self.viewport.mapToGlobal(rect.topRight()).x() + 8
            y = pos.y()-self.preview.height()//2
            self.preview.move(max(screen.left(), min(x, screen.right()-self.preview.width())),
                              max(screen.top(), min(y, screen.bottom()-self.preview.height())))
            self.preview.show()

        self.job = pane.tasks.run(lambda: preview_image(path),
                                  loaded, lambda error: None)

    def sizeHint(self, option, index):
        return self.pane.grid.gridSize()

    def heart(self, rect):
        return self.pane.grid.action_rect(rect)

    def paint(self, p, option, index):
        model = index.model()
        model.request(index)
        raw, path = self.pane.items[index.row()]
        value = score(raw)
        r = option.rect.adjusted(4, 4, -4, -4)
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if self.reveal.isActive():
            progress = min(1, max(0, (self.frame - min(8, index.row())) / 9))
            p.setOpacity(.3 + .7 * progress)
            p.translate(0, 3 * (1-progress))
        if option.state & QStyle.State_Selected:
            p.setPen(QPen(option.palette.highlight().color(), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(-2, -2, 2, 2), 9, 9)
        clip = QPainterPath()
        clip.addRoundedRect(r.toRectF(), 7, 7)
        p.setClipPath(clip)
        p.fillRect(r, QColor("#253552"))
        icon = model.icons.get(path)
        if icon and not icon.isNull():
            draw_cover(p, icon, r)
        gradient = QLinearGradient(r.topLeft(), r.bottomLeft())
        gradient.setColorAt(.48, Qt.transparent)
        gradient.setColorAt(1, QColor(4, 9, 22, 224))
        p.fillRect(r, gradient)
        font = option.font
        font.setBold(True)
        font.setPixelSize(10 if r.width() < 86 else 12)
        p.setFont(font)
        p.setPen(Qt.white)
        p.drawText(r.adjusted(6, 0, -5, -4), Qt.AlignBottom | Qt.AlignLeft, f"{value:.2f}%")
        heart = self.heart(option.rect)
        hearted = "photo:"+str(path) in self.pane.viewer.collection.favorites
        p.save()
        p.translate(heart.topLeft())
        p.scale(heart.width() / 23, heart.height() / 23)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 20, 35, 210))
        p.drawEllipse(0, 0, 23, 23)
        shape = QPainterPath()
        shape.moveTo(11.5, 18)
        shape.cubicTo(0, 10, 7, 2, 11.5, 8)
        shape.cubicTo(16, 2, 23, 10, 11.5, 18)
        color = QColor("#ff6888") if hearted else QColor(Qt.white)
        p.setPen(QPen(color, 1.6))
        p.setBrush(color if hearted else Qt.NoBrush)
        p.drawPath(shape)
        p.restore()
        self.pane.grid.draw_marker(p, r, path in self.pane.viewer.collection.explored)
        p.restore()
        self.pane.grid.draw_search(p, option)


def preview_image(path):
    return decode(path, 224).scaled(224, 148, Qt.KeepAspectRatio, Qt.SmoothTransformation)
