"""Fit a local reference image or a localized diagram to the tutorial window."""

from pathlib import Path
import tkinter as tk

from PIL import Image, ImageOps, ImageTk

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


class TutorialPreview(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, highlightthickness=0, width=1, height=1)
        self.step = None
        self.photo = None
        self.timer = None
        self.bind("<Configure>", self._schedule)

    def apply_theme(self, palette):
        self.palette = palette
        self.configure(bg=palette["bg_app"])
        self._schedule()

    def show_step(self, step):
        self.step = step
        self.source = load_preview(step, get_language())
        self._schedule()

    def _schedule(self, _event=None):
        if self.timer is not None:
            self.after_cancel(self.timer)
        self.timer = self.after(35, self._draw)

    def _draw(self):
        self.timer = None
        w, h = self.winfo_width(), self.winfo_height()
        if not self.step or min(w, h) < 2:
            return
        self.delete("all")
        self.photo = None
        if self.source is not None:
            scaled = ImageOps.contain(self.source, (w, h), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(scaled, master=self)
            self.create_image(w / 2, h / 2, image=self.photo)
            return
        self._diagram(w, h)

    def _diagram(self, width, height):
        # Keep all six diagrams in the same coordinate system.
        scale = min(width / 660, height / 270)
        p = self.palette

        def box(x, y, w, h, fill, border=""):
            self.create_rectangle(x, y, x + w, y + h, fill=fill, outline=border, width=2)

        def label(x, y, text, size=15, bold=False, color=None, anchor="w"):
            font = ("Yu Gothic UI", -max(9, round(size * scale)), "bold" if bold else "normal")
            self.create_text(x, y, text=text, font=font, anchor=anchor, fill=color or p["fg_main"])

        def button(x, y, w, text, active=False):
            box(x, y, w, 38, p["bg_selected"] if active else p["bg_btn"],
                p["accent"] if active else "")
            label(x + w / 2, y + 19, text, 15, active, anchor="center")

        def pointer(x, y):
            self.create_polygon(x, y, x + 4, y + 32, x + 11, y + 24, x + 19, y + 38,
                                x + 26, y + 34, x + 18, y + 20, x + 30, y + 19,
                                fill="#152235", outline="white", width=2)

        def thumbnail(x, y):
            box(x, y, 136, 88, "#91caef")
            self.create_oval(x + 91, y + 10, x + 115, y + 34, fill="#fff2b1", outline="")
            self.create_polygon(x, y + 88, x + 54, y + 23, x + 136, y + 88, fill="#427292")
            self.create_polygon(x, y + 88, x + 102, y + 43, x + 136, y + 70,
                                x + 136, y + 88, fill="#297474")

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
        self.scale("all", 0, 0, scale, scale)
        self.move("all", (width - 660 * scale) / 2, (height - 270 * scale) / 2)
