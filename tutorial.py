"""Non-modal walkthrough with per-step reference images."""

import tkinter as tk
from tkinter import ttk

from config_manager import DEFAULT_CACHE_DIR
from i18n_manager import t
from theme_manager import center_toplevel_on_parent, get_theme_palette
from tutorial_preview import TutorialPreview


SEEN_FILE = DEFAULT_CACHE_DIR.parent / "tutorial-seen"
STEPS = ("folder", "analysis", "similar", "tags", "metadata", "world")


def step_text(step):
    return t(
        f"tutorial.{step}.body",
        file=t("menu.file"), settings=t("common.settings"),
        folder=t("settings.img_dir").rstrip(":： "), browse=t("common.browse"),
        save=t("common.save"), classifier=t("classifier.title"),
        dry=t("classifier.dry_run"), run=t("classifier.run"),
        similar=t("viewer.ctx_find_similar"), results=t("picker.title"),
        tags=t("viewer.tags"), back=t("common.back"),
        metadata=t("viewer.metadata"), world=t("common.open_world"),
    )


class Tutorial(tk.Toplevel):
    def __init__(self, parent, open_settings):
        super().__init__(parent)
        self.withdraw()
        self.geometry("740x570")
        self.minsize(550, 440)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.bind("<Escape>", lambda _: self.withdraw())
        self.bind("<Left>", lambda _: self.go(self.index - 1))
        self.bind("<Right>", lambda _: self.go(self.index + 1))
        self.index = 0
        self.positioned = False
        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        self.heading = ttk.Label(frame, font=("Yu Gothic UI", 13, "bold"), wraplength=680)
        self.heading.grid(row=0, column=0, sticky="ew")
        self.preview = TutorialPreview(frame)
        self.preview.grid(row=1, column=0, sticky="nsew", pady=14)
        self.body = ttk.Label(frame, justify=tk.LEFT, wraplength=680)
        self.body.grid(row=2, column=0, sticky="ew")
        controls = ttk.Frame(frame)
        controls.grid(row=3, column=0, sticky="ew", pady=(18, 0))
        controls.columnconfigure(2, weight=1)
        self.close = ttk.Button(controls, command=self.withdraw)
        self.close.grid(row=0, column=0)
        self.settings = ttk.Button(controls, command=open_settings)
        self.settings.grid(row=0, column=1, padx=8)
        self.previous = ttk.Button(controls, command=lambda: self.go(self.index - 1))
        self.previous.grid(row=0, column=3, padx=(0, 8))
        self.next = ttk.Button(controls, style="Accent.TButton", command=lambda: self.go(self.index + 1))
        self.next.grid(row=0, column=4)
        frame.bind("<Configure>", self._wrap)
        self.apply_theme(get_theme_palette(parent._active_theme_mode))

    def _wrap(self, event):
        for widget in (self.heading, self.body):
            widget.configure(wraplength=max(300, event.width - 44))

    def apply_theme(self, palette):
        self.configure(bg=palette["bg_card"])
        self.preview.apply_theme(palette)

    def show_first_run(self):
        if SEEN_FILE.is_file():
            return
        self.show()
        try:
            SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            SEEN_FILE.touch()
        except OSError:
            # A read-only profile must not prevent startup.
            pass

    def show(self, _event=None):
        if self.state() == "withdrawn":
            self.go(0)
        if not self.positioned:
            center_toplevel_on_parent(self.master, self)
            self.positioned = True
        self.deiconify()
        self.lift()
        self.focus_set()

    def settings_saved(self):
        if self.state() == "normal" and self.index == 0:
            self.go(1)
            self.after_idle(self.lift)

    def go(self, index):
        if index >= len(STEPS):
            self.withdraw()
            return
        self.index = max(0, index)
        self.refresh_language()

    def refresh_language(self):
        step = STEPS[self.index]
        title = t(f"tutorial.{step}.title")
        self.title(f"Crustel — {t('menu.tutorial')}")
        self.heading.configure(text=f"{self.index + 1} / {len(STEPS)}     {title}")
        self.body.configure(text=step_text(step))
        self.preview.show_step(step)
        self.settings.configure(text=t("common.settings"))
        if self.index == 0:
            self.settings.grid()
        else:
            self.settings.grid_remove()
        self.previous.configure(text=t("common.back"), state="normal" if self.index else "disabled")
        self.next.configure(text=t("common.done" if self.index == len(STEPS) - 1 else "tutorial.next"))
        self.close.configure(text=t("tutorial.close"))
