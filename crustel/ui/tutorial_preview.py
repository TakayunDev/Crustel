# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Draw localized walkthroughs using a small in-memory sample of the library."""

from dataclasses import dataclass
from pathlib import Path
from PySide6.QtCore import Qt, QPoint, QRect, QRectF, Signal
from PySide6.QtGui import QPainter, QPolygon, QColor, QPen, QImage
from PySide6.QtWidgets import QVBoxLayout, QWidget
from PIL.ImageQt import ImageQt

from PIL import Image, ImageOps

from crustel.core.i18n_manager import get_language, t
from crustel.core.tag_aliases import japanese_terms
from crustel.collection.memory_collection import photo_info
from crustel.ui.tutorial_practice import Practice


IMAGE_DIR = Path(__file__).resolve().parents[2] / "assets" / "tutorial"


def load_preview(step, language):
    for folder in (IMAGE_DIR / language, IMAGE_DIR):
        for extension in (".png", ".jpg", ".jpeg", ".webp"):
            try:
                with Image.open(folder / (step + extension)) as source:
                    return ImageOps.exif_transpose(source).convert("RGBA")
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
    return None


@dataclass
class Sample:
    path: Path
    summary: str
    image: QImage
    original_size: tuple[int, int]
    info: tuple
    colors: bytes


def load_samples(paths):
    samples = []
    for path in paths:
        try:
            with Image.open(path) as source:
                summary = f"{source.format}  ·  {source.width} × {source.height} px  ·  {source.mode}"
                original = source.size
                if source.getexif().get(274) in (5, 6, 7, 8):
                    original = original[::-1]
                source.thumbnail((640, 400))
                image = ImageOps.exif_transpose(source).convert("RGBA")
                info = photo_info(path, path.stat().st_mtime)
                colors = image.convert("RGB").resize((12, 8), Image.Resampling.BOX).tobytes()
                samples.append(Sample(path, summary, ImageQt(image).copy(), original, info, colors))
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            continue
        if len(samples) == 4:
            break
    return samples


class TutorialPreview(QWidget):
    faceTried = Signal()

    def __init__(self, viewer):
        super().__init__()
        self.viewer = viewer
        self.samples = []
        self.results = {"tags": {}, "faces": {}}
        self.example = ""
        self.example_index = 0
        self.face_target = None
        self.selected_face = None
        self.setMouseTracking(True)
        self.setMinimumSize(420, 175)
        self.step = "samples"
        self.source = None
        self.names = {}
        self.practice = Practice(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.practice)

    def photo_faces(self, photo):
        albums = self.viewer.classifier.face_groups
        rows = getattr(albums, "faces", {}).get(photo.path)
        if rows is not None:
            return [(face.group, face.box) for face in rows if face.group in albums]
        return [((photo.path, i), box) for i, box in enumerate(self.results["faces"].get(photo.path, ()))]

    def face_name(self, key):
        return self.names.get(key, self.viewer.classifier.face_groups.get(key, ("", ()))[0]).strip()

    def show_step(self, step):
        if step != self.step:
            self.face_target = self.selected_face = None
            self.unsetCursor()
        self.step = step
        if step == "semantic":
            self.build_example()
        self.practice.begin(step)
        image = load_preview(step, get_language())
        self.source = ImageQt(image).copy() if image else None
        self.update()

    def scores(self, photo):
        return self.viewer._tag_index.get(photo.path.absolute(), self.results["tags"].get(photo.path))

    def tag_explanation(self):
        for photo in self.samples:
            scores = self.scores(photo)
            if scores:
                name, score = max(scores.items(), key=lambda item: item[1])
                terms = japanese_terms(name) if get_language() == "ja" else ()
                tag = f"{name} {score:.0%}"
                if terms:
                    tag += f"（{terms[0]}）"
                return t("tutorial.samples.result", tag=tag)
        return t("tutorial.samples.empty")

    def build_example(self):
        ja = get_language() == "ja"
        self.example, self.example_index = "", 0
        best = None
        for index, photo in enumerate(self.samples):
            scores = self.scores(photo)
            if not scores:
                continue
            ranked = sorted(scores, key=scores.get, reverse=True)
            translated = [terms[0] for name in ranked if (terms := japanese_terms(name))] if ja else []
            words = translated or [name.replace("_", " ") for name in ranked]
            words = list(dict.fromkeys(words))[:2]
            person = next((self.face_name(key) for key, _ in self.photo_faces(photo)
                           if self.face_name(key)), "")
            priority = (bool(translated), bool(person), len(words), scores[ranked[0]])
            if best is not None and priority <= best:
                continue
            best = priority
            if len(person) == 1:
                person = "@" + person
            scene = ("と" if ja else ", ").join(words)
            self.example = (person + " " + t("tutorial.semantic.scene", scene=scene)).strip()
            self.example_index = index
        return self.example

    def mouseMoveEvent(self, event):
        if self.face_target and self.face_target[0].contains(event.position()):
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if self.face_target and event.button() == Qt.LeftButton:
            rect, group = self.face_target
            if rect.contains(event.position()):
                self.selected_face = group
                self.faceTried.emit()
                self.update()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        if self.practice.step:
            return
        with QPainter(self) as painter:
            if self.source is not None and not self.samples:
                size = self.source.size().scaled(self.size(), Qt.KeepAspectRatio)
                target = QRect(QPoint(), size)
                target.moveCenter(self.rect().center())
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(target, self.source)
            else:
                self._diagram(painter)

    def _diagram(self, painter):
        samples = self.step == "samples"
        height = 208 if samples else 270
        if samples:
            painter.fillRect(self.rect(), self.palette().base())
        scale = min(self.width() / 660, self.height() / height)
        painter.translate((self.width() - 660 * scale) / 2, (self.height() - height * scale) / 2)
        painter.scale(scale, scale)
        if samples:
            painter.translate(0, -62)
        painter.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        p = dict(bg_card=pal.base().color(), bg_btn_active=pal.mid().color(),
                 bg_input=pal.window().color(), fg_sub=pal.text().color(),
                 bg_btn=pal.alternateBase().color(), accent=pal.highlight().color())

        def box(x, y, w, h, fill, border=None):
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(border, 2) if border else Qt.NoPen)
            painter.drawRect(x, y, w, h)

        def label(x, y, text, size=15, bold=False, color=None, center=False, limit=588):
            font = painter.font()
            font.setPixelSize(size)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(color or pal.text().color())
            text = painter.fontMetrics().elidedText(text, Qt.ElideRight, limit)
            width = painter.fontMetrics().horizontalAdvance(text)
            painter.drawText(int(x - width / 2 if center else x), y + size // 3, text)

        def button(x, y, w, text, active=False):
            box(x, y, w, 38, p["accent"] if active else p["bg_btn"])
            label(x + w / 2, y + 19, text, 15, active, pal.highlightedText().color() if active else None, True, w-12)

        def polygon(points, fill, outline=None):
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(QColor(outline), 2) if outline else Qt.NoPen)
            painter.drawPolygon(QPolygon([QPoint(x, y) for x, y in points]))

        def pointer(x, y):
            polygon([(x, y), (x+3, y+33), (x+11, y+24), (x+19, y+38),
                     (x+26, y+34), (x+18, y+20), (x+30, y+19)], "#152235", "white")

        def thumbnail(x, y, index=0):
            if self.samples:
                if index >= len(self.samples):
                    return
                photo = self.samples[index]
                image = photo.image
                target = QRect(QPoint(), image.size().scaled(136, 88, Qt.KeepAspectRatio))
                target.moveCenter(QPoint(x+68, y+44))
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(target, image)
                if self.step in ("faces", "samples"):
                    w, h = photo.original_size
                    painter.save()
                    painter.setClipRect(target)
                    painter.translate(target.topLeft())
                    painter.scale(target.width() / w, target.height() / h)
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(p["accent"], 0))
                    faces = getattr(self.viewer.classifier.face_groups, "faces", {})
                    boxes = ([face.box for face in faces[photo.path]] if photo.path in faces
                             else self.results["faces"].get(photo.path, ()))
                    for left, top, right, bottom in boxes:
                        painter.drawRect(left, top, right-left, bottom-top)
                    painter.restore()
                return
            box(x, y, 136, 88, "#91caef")
            painter.setBrush(QColor("#fff2b1"))
            painter.drawEllipse(x+91, y+10, 24, 24)
            polygon([(x, y+88), (x+54, y+23), (x+136, y+88)], "#427292")
            polygon([(x, y+88), (x+102, y+43), (x+136, y+70), (x+136, y+88)], "#297474")

        step = self.step
        first = self.samples[0] if self.samples else None
        info = self.viewer.collection.info if first else {}
        box(14, 12, 632, 246, p["bg_card"])
        if not samples:
            heading = {"analysis": "classifier.title", "cache": "cache.title",
                       "faces": "faces.tab"}.get(step, "viewer.title")
            label(36, 40, t(heading), 18, True)
            box(36, 62, 588, 1, p["bg_btn_active"])
        if step == "face_click":
            self.face_target = None
            button(36, 81, 209, "✓ " + t("viewer.face_boxes"), True)
            albums = self.viewer.classifier.face_groups
            choices = []
            for photo in self.samples:
                choices.extend((photo, box, key) for key, box in self.photo_faces(photo))
            if choices:
                def priority(entry):
                    _, (x, y, r, b), group = entry
                    return group in self.names, group in albums, (r-x)*(b-y)

                photo, (x, y, r, b), group = max(choices, key=priority)
                w, h = photo.original_size
                zoom = 83 / max(1, r-x, b-y)
                cx, cy = 450, 161
                painter.save()
                painter.setClipRect(274, 76, 346, 169)
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(QRectF(cx-(x+r)*zoom/2, cy-(y+b)*zoom/2, w*zoom, h*zoom), photo.image)
                painter.restore()
                frame = QRectF(0, 0, (r-x)*zoom, (b-y)*zoom)
                frame.moveCenter(QPoint(cx, cy))
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(pal.link().color(), 2))
                painter.drawRoundedRect(frame, 5, 5)
                pointer(int(frame.right()-8), int(frame.bottom()-10))
                if group in albums or self.face_name(group):
                    self.face_target = (painter.transform().mapRect(frame), group)
                    if self.selected_face == group:
                        title = self.face_name(group) or f"{t('faces.tab')} {group}"
                        count = len(albums[group][1]) if group in albums else 1
                        label(38, 158, title, bold=True, limit=205)
                        label(38, 193, t("viewer.count_suffix", count=count), limit=205)
                    else:
                        label(38, 165, t("tutorial.face_click.try"), limit=220)
                else:
                    label(38, 165, t("tutorial.face_click.preview"), limit=220)
            else:
                label(272, 144, t("tutorial.face_click.empty"), limit=345)
        elif step == "analysis":
            label(40, 97, t("classifier.categories"))
            button(40, 125, 260, t("classifier.run"), True)
            thumbnail(478, 88)
            box(40, 201, 580, 8, p["bg_btn"])
            box(40, 201, 370, 8, p["accent"])
            pointer(239, 149)
        elif step in ("similar", "world"):
            index = 0
            if step == "world":
                index = next((i for i, photo in enumerate(self.samples)
                              if photo.path in info and info[photo.path][1]), 0)
            thumbnail(38, 90, index)
            caption = self.samples[index].path.name if first else "Screenshot.png"
            label(38, 200, caption, 14, limit=136)
            menu = ["viewer.ctx_find_similar", "common.open_location", "common.open_world"]
            box(183, 77, 444, 149, p["bg_input"], p["bg_btn_active"])
            selected = 0 if step == "similar" else 2
            for index, key in enumerate(menu):
                button(191, 85 + index * 47, 428, t(key), index == selected)
            pointer(563, 109 + selected * 47)
        elif step in ("tags", "dates", "semantic", "faces", "samples"):
            if step in ("tags", "samples"):
                label(38, 78, t("viewer.tags"), 13, bold=True)
                for index, photo in enumerate(self.samples):
                    scores = self.scores(photo)
                    caption = "—" if scores is None else t("common.no_result")
                    if scores:
                        name, score = max(scores.items(), key=lambda item: item[1])
                        caption = f"{name} {score:.0%}"
                    button(38 + index * 149, 94, 136, caption, bool(scores))
                if not first:
                    label(38, 111, t("viewer.no_images"))
            elif step == "dates":
                button(38, 84, 180, t("viewer.dates"))
                button(230, 84, 180, t("viewer.today"), True)
                button(422, 84, 200, t("viewer.date_range"))
            elif step == "faces":
                button(38, 84, 180, t("faces.run"), True)
                button(230, 84, 180, t("faces.similar"))
                button(422, 84, 200, t("faces.merge"))
            else:
                button(38, 84, 240, "✓ " + t("viewer.semantic"), True)
                box(290, 84, 330, 38, p["bg_input"], p["bg_btn_active"])
                label(302, 103, self.example + "   ↵" if self.example else "—", limit=306)
            for index, x in enumerate((38, 187, 336, 485)):
                thumbnail(x, 151, index)
                if step == "semantic" and self.example and index == self.example_index:
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(pal.link().color(), 2))
                    painter.drawRoundedRect(x-3, 148, 142, 94, 4, 4)
            if step != "samples":
                pointer({"tags": 127, "faces": 173}.get(step, 323), 117)
        elif step == "cache":
            for index, key in enumerate(("cache.models", "cache.results", "cache.faces")):
                button(38, 78 + index * 57, 420, t(key), index == 1)
            thumbnail(486, 105)
            pointer(402, 152)
        else:
            button(38, 80, 188, "▾ " + t("viewer.metadata"), True)
            if first:
                label(245, 99, first.summary, limit=375)
            box(38, 136, 584, 100, p["bg_input"])
            thumbnail(46, 142)
            if first:
                label(195, 166, first.path.name, limit=412)
                if first.path in info:
                    day, world, name = info[first.path]
                    label(195, 202, f"{day}    {name or world}", limit=412)
                else:
                    label(195, 202, str(first.path.parent), limit=412)
            pointer(203, 108)
