# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Hands-on exercises confined to the current walkthrough sample."""

from functools import partial
from threading import Event

import numpy as np
from PySide6.QtCore import QDate, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QPainter, QTransform
from PySide6.QtWidgets import (QDateEdit, QFrame, QHBoxLayout, QLineEdit, QSizePolicy,
                               QToolButton, QVBoxLayout)

from crustel.analysis.face_query import resolve
from crustel.core.cache_cleanup import cache_summary
from crustel.core.config_manager import FACE_DETECTORS, SEMANTIC_MODELS
from crustel.core.i18n_manager import t
from crustel.core.image_tags import matching_images
from crustel.ui.qt_support import button, label


PRACTICE = {"tags", "similar", "dates", "metadata", "world", "faces", "semantic", "cache"}


def rank_scene(scene, photos, settings, stop):
    """Use the viewer's encoder with in-memory thumbnails, never the library index."""
    from crustel.analysis.semantic import get_encoder
    model = settings.semantic_model
    size = SEMANTIC_MODELS[model][1]
    encoder = get_encoder(settings.cache_path() / "models", model)
    if stop.is_set():
        return []
    text = encoder.embed(query=scene)[0]
    scores = []
    for photo in photos:
        if stop.is_set():
            return []
        scaled = photo.image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        rgb = scaled.convertToFormat(scaled.Format.Format_RGB888)
        pixels = np.frombuffer(rgb.constBits(), np.uint8).reshape(size, rgb.bytesPerLine())
        vector = encoder.embed(images=[pixels[:, :size*3].reshape(size, size, 3)])[0]
        scores.append(float(vector @ text))
    return sorted(range(len(photos)), key=scores.__getitem__, reverse=True)


class SampleCard(QToolButton):
    image = None

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.image is None:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            space = self.rect().adjusted(8, 8, -8, -32)
            target = QRect(QPoint(), self.image.size().scaled(space.size(), Qt.KeepAspectRatio))
            target.moveCenter(space.center())
            painter.drawImage(target, self.image)
            painter.setPen(self.palette().text().color())
            text = self.fontMetrics().elidedText(self.accessibleName(), Qt.ElideRight, space.width())
            painter.drawText(8, self.height()-30, space.width(), 24, Qt.AlignCenter, text)


class Practice(QFrame):
    tried = Signal()

    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview
        self.stop = None
        self.step = None
        self.setObjectName("practice")
        self.setStyleSheet("""
            QFrame#practice { background: palette(base); border-radius: 9px; }
            QToolButton { background: palette(window); border-radius: 6px;
                          padding: 4px; border: 2px solid transparent; }
            QToolButton:hover { border-color: palette(link); }
            QToolButton:checked { border-color: palette(highlight); }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        self.prompt = label(heading=True)
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.controls = QHBoxLayout()
        layout.addLayout(self.controls)
        self.models = label()
        self.models.setWordWrap(True)
        self.models.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.models)
        strip = QHBoxLayout()
        self.cards = []
        for i in range(4):
            card = SampleCard()
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            card.setMinimumHeight(92)
            card.setCheckable(True)
            card.setCursor(Qt.PointingHandCursor)
            card.clicked.connect(partial(self.choose, i))
            strip.addWidget(card, 1)
            self.cards.append(card)
        layout.addLayout(strip, 1)
        self.status = label()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.hide()

    def cancel(self):
        if self.stop:
            self.stop.set()
            self.stop = None

    def clear(self):
        self.cancel()
        self.step = None
        self.items = []
        self.order = []
        self.hide()
        self.status.clear()
        self.status.setToolTip("")
        self.models.hide()
        for card in self.cards:
            card.image = None
            card.setToolTip("")
            card.setAccessibleName("")
        while self.controls.count():
            widget = self.controls.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()

    def action(self, text, fn, primary=False):
        control = button(text, fn, primary)
        control.setCursor(Qt.PointingHandCursor)
        self.controls.addWidget(control)
        return control

    def hint_target(self):
        if self.step == "semantic":
            return self.query
        if self.step == "dates":
            return self.start
        if self.step == "tags" and self.tag_buttons:
            return next(iter(self.tag_buttons.values()))
        if self.step == "cache":
            return self.controls.itemAt(0).widget()
        if self.items and self.order:
            return self.cards[0]

    def begin(self, step):
        self.clear()
        if step not in PRACTICE or (not self.preview.samples and step != "cache"):
            return
        self.step = step
        self.show()
        self.prompt.setText(t("tutorial.try." + step))
        self.status.clear()
        self.items = list(self.preview.samples)
        self.selected = None
        self.angle = 0
        self.filters = []
        self.face_keys = []
        if step == "tags":
            self.tag_buttons = {}
            scores = [self.preview.scores(p) or {} for p in self.items]
            top = [max(tags, key=tags.get) for tags in scores if tags]
            more = [name for tags in scores for name in sorted(tags, key=tags.get, reverse=True)]
            for tag in list(dict.fromkeys(top + more))[:4]:
                control = self.action(tag[:16], partial(self.toggle_tag, tag))
                control.setToolTip(tag)
                control.setCheckable(True)
                control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                self.tag_buttons[tag] = control
            if not self.tag_buttons:
                analyzed = all(self.preview.scores(photo) is not None for photo in self.items)
                self.status.setText(t("tutorial.samples.empty" if analyzed else "tutorial.samples"))
            self.action(t("common.all"), partial(self.toggle_tag, None))
        elif step == "dates":
            days = [p.info[0] for p in self.items]
            self.start = self.date_input(min(days), "viewer.date_start")
            self.controls.addWidget(label("—"))
            self.end = self.date_input(max(days), "viewer.date_end")
            self.action(t("viewer.today"), lambda: self.range(QDate.currentDate(), QDate.currentDate()))
            self.action(t("common.all"), lambda: self.range(QDate(min(days)), QDate(max(days))))
        elif step == "metadata":
            self.action("↶  90°", lambda: self.rotate(-90))
            self.action("↷  90°", lambda: self.rotate(90))
            self.controls.addStretch()
        elif step == "faces":
            self.items = []
            for photo in self.preview.samples:
                for key, box in self.preview.photo_faces(photo):
                    if key not in self.face_keys and len(self.items) < 4:
                        self.items.append(photo)
                        self.face_keys.append(key)
            self.name = QLineEdit()
            self.name.setPlaceholderText(t("faces.name"))
            self.name.returnPressed.connect(self.rename)
            self.controls.addWidget(self.name)
            self.action(t("common.save"), self.rename, True).setEnabled(bool(self.items))
            if not self.items:
                self.status.setText(t("tutorial.face_click.empty"))
                self.name.setEnabled(False)
        elif step == "semantic":
            self.query = QLineEdit(self.preview.example)
            self.query.setPlaceholderText(t("viewer.semantic"))
            self.query.returnPressed.connect(self.search)
            self.controls.addWidget(self.query, 1)
            self.submit = self.action(t("tutorial.search"), self.search, True)
            self.action(t("common.all"), self.reset_search)
            self.selected = self.preview.example_index if self.preview.example else None
        elif step == "cache":
            self.items = []
            settings = self.preview.viewer.classifier.settings
            self.models.setText("\n\n".join(f"{t(key)}   ·   {model}" for key, model in (
                ("settings.tag_model", settings.tag_model),
                ("settings.face_detector", FACE_DETECTORS[settings.face_detector]),
                ("settings.face_model", settings.face_encoder),
                ("viewer.semantic", settings.semantic_model),
            )))
            self.models.show()
            for kind in ("models", "results", "faces"):
                self.action(t("cache." + kind).rstrip("…"), partial(self.inspect_cache, kind))
        else:
            self.action(t("common.all"), self.reset_search)
            self.controls.addStretch()
        self.display(range(len(self.items)))
        if self.items and step in ("metadata", "faces"):
            self.choose(0, initial=True)

    def date_input(self, day, key):
        control = QDateEdit(QDate(day))
        control.setDisplayFormat("yyyy-MM-dd")
        control.setCalendarPopup(True)
        control.setAccessibleName(t(key))
        control.dateChanged.connect(self.filter_dates)
        self.controls.addWidget(control)
        return control

    def range(self, start, end):
        self.start.setDate(start)
        self.end.setDate(end)
        self.filter_dates()

    def filter_dates(self):
        self.tried.emit()
        a, b = sorted((self.start.date().toPython(), self.end.date().toPython()))
        self.display([i for i, p in enumerate(self.items) if a <= p.info[0] <= b])
        self.count()

    def count(self):
        self.status.setText(t("viewer.count_suffix", count=len(self.order)))

    def toggle_tag(self, tag):
        self.tried.emit()
        if tag is None:
            self.filters.clear()
        elif tag in self.filters:
            self.filters.remove(tag)
        else:
            self.filters.append(tag)
        for name, control in self.tag_buttons.items():
            control.setChecked(name in self.filters)
        if not self.filters:
            self.display(range(len(self.items)))
        else:
            scores = {p.path.absolute(): self.preview.scores(p) for p in self.items}
            paths = [p.path for p in self.items]
            hits = matching_images(scores, tuple(self.filters), paths)
            self.display([paths.index(path) for path, _ in hits])
        self.count()

    def reset_search(self):
        self.cancel()
        self.selected = None
        if self.step == "semantic":
            self.query.setEnabled(True)
            self.submit.setEnabled(True)
        self.display(range(len(self.items)))
        self.status.clear()

    def display(self, order):
        self.order = list(order)
        for slot, card in enumerate(self.cards):
            card.setVisible(slot < len(self.order))
            if slot >= len(self.order):
                continue
            index = self.order[slot]
            photo = self.items[index]
            image = photo.image
            day, world, name = photo.info
            caption = f"#{self.preview.samples.index(photo)+1}"
            if self.step == "dates":
                caption = day.isoformat()
            elif self.step == "faces":
                key = self.face_keys[index]
                box = dict(self.preview.photo_faces(photo))[key]
                sx, sy = image.width()/photo.original_size[0], image.height()/photo.original_size[1]
                x, y, r, b = box
                image = image.copy(int(x*sx), int(y*sy), max(1, int((r-x)*sx)), max(1, int((b-y)*sy)))
                caption = self.preview.face_name(key) or caption
            elif self.step == "world":
                caption = (name or world or "—")[:15]
            elif self.step == "metadata" and index == self.selected:
                image = image.transformed(QTransform().rotate(self.angle))
            elif self.step == "similar" and index == self.selected:
                caption = "★ " + caption
            card.setAccessibleName(caption)
            card.setToolTip(photo.path.name)
            card.setChecked(index == self.selected)
            card.image = image
            card.update()

    def choose(self, slot, checked=False, *, initial=False):
        if not initial:
            self.tried.emit()
        index = self.order[slot]
        photo = self.items[index]
        self.selected = index
        self.angle = 0
        day, world, name = photo.info
        self.status.setText(photo.path.name)
        order = self.order
        if self.step == "similar":
            # Small, local visual comparison without a library-wide picker scan.
            def difference(i):
                return sum((a-b)**2 for a,b in zip(photo.colors, self.items[i].colors))
            order = [index] + sorted((i for i in range(len(self.items)) if i != index), key=difference)
        elif self.step == "world":
            if world:
                order = [i for i, p in enumerate(self.items) if p.info[1] == world]
                self.status.setText(f"{name or world}  ·  " + t("viewer.count_suffix", count=len(order)))
            else:
                self.status.setText(t("common.no_result"))
        elif self.step == "metadata":
            self.status.setText(f"{photo.path.name}\n{day}  ·  {photo.summary}  {name or world}")
        elif self.step == "dates":
            self.range(QDate(day), QDate(day))
            return
        elif self.step == "faces":
            self.name.setText(self.preview.face_name(self.face_keys[index]))
            self.name.selectAll()
        elif self.step == "tags":
            scores = self.preview.scores(photo) or {}
            self.status.setText("  ·  ".join(f"{k} {scores[k]:.0%}" for k in
                                sorted(scores, key=scores.get, reverse=True)[:5]) or t("common.no_result"))
        self.display(order)

    def rotate(self, delta):
        self.tried.emit()
        self.angle = (self.angle + delta) % 360
        self.display(self.order)

    def rename(self):
        if self.selected is None:
            return
        key = self.face_keys[self.selected]
        self.preview.names[key] = self.name.text().strip()
        self.tried.emit()
        self.status.setText(t("common.done"))
        self.display(self.order)

    def inspect_cache(self, kind):
        settings = self.preview.viewer.classifier.settings
        title = t("cache." + kind).rstrip("…")
        self.run(lambda stop: cache_summary(settings, kind),
                 lambda result: self.status.setText(f"{title}  ·  {result[0]:,}  ·  {result[1]/1048576:,.1f} MiB"))

    def run(self, work, done):
        self.cancel()
        stop = self.stop = Event()
        self.status.setText(t("viewer.image_loading"))
        def finished(value, error=None):
            if self.stop is not stop:
                return
            self.stop = None
            if self.step == "semantic":
                self.submit.setEnabled(True)
                self.query.setEnabled(True)
            if error:
                self.status.setText(t("common.error"))
                self.status.setToolTip(str(error))
            else:
                done(value)
                self.tried.emit()
        self.preview.viewer.tasks.run(lambda: work(stop), finished, lambda error: finished(None, error))

    def search(self):
        if self.stop or not self.query.text().strip():
            return
        groups = {}
        for photo in self.items:
            for key, _ in self.preview.photo_faces(photo):
                name = self.preview.face_name(key)
                groups.setdefault(key, (name, []))[1].append(photo.path)
        scene, _, paths = resolve(self.query.text().strip(), groups, [p.path for p in self.items])
        indices = [i for i, p in enumerate(self.items) if p.path in paths]
        self.selected = None
        if not scene or not indices:
            self.display(indices)
            self.count()
            self.tried.emit()
            return
        self.submit.setEnabled(False)
        self.query.setEnabled(False)
        settings = self.preview.viewer.classifier.settings
        photos = [self.items[i] for i in indices]
        def ranked(order):
            self.display([indices[i] for i in order])
            self.count()
        self.run(lambda stop: rank_scene(scene, photos, settings, stop), ranked)
        self.status.setText(t("viewer.semantic_loading"))
