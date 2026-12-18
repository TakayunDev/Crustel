# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Fit a local reference image or a localized diagram to the tutorial window."""

from pathlib import Path
from PySide6.QtCore import Qt, QPoint, QRect
from PySide6.QtGui import QPainter, QPolygon, QColor, QPen
from PySide6.QtWidgets import QWidget
from PIL.ImageQt import ImageQt

from PIL import Image, ImageOps

from i18n_manager import get_language, t


IMAGE_DIR = Path(__file__).resolve().parent / "assets" / "tutorial"


def load_preview(step, language):
    for folder in (IMAGE_DIR / language, IMAGE_DIR):
        for extension in (".png", ".jpg", ".jpeg", ".webp"):
            try:
                with Image.open(folder / (step + extension)) as source:
                    return ImageOps.exif_transpose(source).convert("RGBA")
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
    return None


class TutorialPreview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 175)
        self.step = "folder"
        self.source = None

    def show_step(self, step):
        self.step = step
        image = load_preview(step, get_language())
        self.source = ImageQt(image).copy() if image else None
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            if self.source is not None:
                size = self.source.size().scaled(self.size(), Qt.KeepAspectRatio)
                target = QRect(QPoint(), size)
                target.moveCenter(self.rect().center())
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(target, self.source)
            else:
                self._diagram(painter)

    def _diagram(self, painter):
        scale = min(self.width() / 660, self.height() / 270)
        painter.translate((self.width() - 660 * scale) / 2, (self.height() - 270 * scale) / 2)
        painter.scale(scale, scale)
        painter.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        p = dict(bg_card=pal.base().color(), bg_btn_active=pal.mid().color(),
                 bg_input=pal.window().color(), fg_sub=pal.text().color(),
                 bg_btn=pal.alternateBase().color(), accent=pal.highlight().color())

        def box(x, y, w, h, fill, border=None):
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(border, 2) if border else Qt.NoPen)
            painter.drawRect(x, y, w, h)

        def label(x, y, text, size=15, bold=False, color=None, center=False):
            font = painter.font()
            font.setPixelSize(size)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(color or pal.text().color())
            width = painter.fontMetrics().horizontalAdvance(text)
            painter.drawText(int(x - width / 2 if center else x), y + size // 3, text)

        def button(x, y, w, text, active=False):
            box(x, y, w, 38, p["accent"] if active else p["bg_btn"])
            label(x + w / 2, y + 19, text, 15, active, QColor("white") if active else None, True)

        def polygon(points, fill, outline=None):
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(QColor(outline), 2) if outline else Qt.NoPen)
            painter.drawPolygon(QPolygon([QPoint(x, y) for x, y in points]))

        def pointer(x, y):
            polygon([(x, y), (x+3, y+33), (x+11, y+24), (x+19, y+38),
                     (x+26, y+34), (x+18, y+20), (x+30, y+19)], "#152235", "white")

        def thumbnail(x, y):
            box(x, y, 136, 88, "#91caef")
            painter.setBrush(QColor("#fff2b1"))
            painter.drawEllipse(x+91, y+10, 24, 24)
            polygon([(x, y+88), (x+54, y+23), (x+136, y+88)], "#427292")
            polygon([(x, y+88), (x+102, y+43), (x+136, y+70), (x+136, y+88)], "#297474")

        step = self.step
        box(14, 12, 632, 246, p["bg_card"])
        heading = {"folder": "common.settings", "analysis": "classifier.title"}.get(step, "viewer.title")
        label(36, 40, t(heading), 18, True)
        box(36, 62, 588, 1, p["bg_btn_active"])
        if step == "folder":
            label(38, 91, t("settings.img_dir"), bold=True)
            box(38, 114, 408, 38, p["bg_input"], p["bg_btn_active"])
            label(50, 133, r"C:\Games\Screenshots")
            button(460, 114, 160, t("common.browse"), True)
            button(302, 193, 150, t("common.save"), True)
            button(468, 193, 152, t("common.cancel"))
            pointer(568, 138)
        elif step == "analysis":
            box(40, 89, 16, 16, p["bg_input"], p["fg_sub"])
            label(68, 97, t("classifier.dry_run"))
            button(40, 125, 260, t("classifier.run"), True)
            box(40, 201, 580, 8, p["bg_btn"])
            box(40, 201, 370, 8, p["accent"])
            pointer(239, 149)
        elif step in ("similar", "world"):
            thumbnail(38, 90)
            label(38, 200, "Screenshot.png", 14)
            menu = ["viewer.ctx_find_similar", "common.open_location", "common.open_world"]
            box(183, 77, 444, 149, p["bg_input"], p["bg_btn_active"])
            selected = 0 if step == "similar" else 2
            for index, key in enumerate(menu):
                button(191, 85 + index * 47, 428, t(key), index == selected)
            pointer(563, 109 + selected * 47)
        elif step == "tags":
            label(38, 103, t("viewer.tags"), bold=True)
            button(154, 84, 123, "sky 96%", True)
            label(303, 103, "cloud 89%      ·      mountain 72%")
            for x in (38, 187, 336, 485):
                thumbnail(x, 151)
            pointer(242, 110)
        else:
            button(38, 80, 188, "▾ " + t("viewer.metadata"), True)
            label(254, 99, "PNG    ·    1920 × 1080 px    ·    RGB")
            box(38, 136, 584, 100, p["bg_input"])
            label(52, 158, r"C:\Games\Screenshots\Screenshot.png")
            label(52, 186, "XMP · xmp:CreateDate             2026-01-15 18:30")
            label(52, 214, "XMP · vrc:WorldDisplayName    Sunset Hills")
            pointer(203, 108)
