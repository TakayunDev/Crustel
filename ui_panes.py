from __future__ import annotations

import ctypes
import shlex
import shutil
import sys
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageTk

from app_logic import (
    estimate_progress_from_line,
    get_tile_colors,
    make_thumbnail_pil,
    run_classify_process,
    run_similar_search_process,
    scan_images_and_groups,
)
from config_manager import (
    CLASSIFY_SCRIPT,
    DEFAULT_DB_PATH,
    DEFAULT_IMG_DIR,
    DEFAULT_PICK_OUT_DIR,
    FRAME_CHUNK_SIZE,
    IMAGE_EXTS,
    LAZY_ROW_BUFFER,
    SIMILAR_SCRIPT,
    THUMB_SIZE,
    THUMB_WORKERS,
    TILE_PAD,
    VK_XBUTTON1,
    VK_XBUTTON2,
    LauncherSettings,
    TAG_MODELS,
)
from i18n_manager import t
import image_actions
from image_metadata import read_image_metadata
from image_tags import DISPLAY_LIMIT, load_image_tags, matching_images
from theme_manager import center_toplevel_on_parent, get_theme_palette


class ProgressMixin:
    """実行中のみ表示するプログレスバー・コマンド実行状況・ログ制御の共通ミックスイン。"""

    _MODEL_LOAD_KEYWORDS = (
        "モデル",
        "タグ",
        "ロード",
        "読込",
        "load",
        "loading",
        "download",
        "fetch",
        "hub",
    )
    _DOWNLOAD_KEYWORDS = ("download", "fetch", "hub", "ダウンロード", "取得")
    _MAX_LOG_LINES = 120

    @staticmethod
    def _format_mmss(seconds: float) -> str:
        """Describe the purpose of this function."""
        total_sec = max(0, int(round(seconds)))
        hours, rem = divmod(total_sec, 3600)
        minutes, secs = divmod(rem, 60)
        if hours > 0:
            return f"{hours}:{minutes:02d}:{secs:02d}"
        return f"{minutes:02d}:{secs:02d}"

    def _format_eta(self, seconds: float) -> str:
        """Describe the purpose of this function."""
        return f"ETA {self._format_mmss(seconds)}"

    def _reset_eta_timer(self) -> None:
        """Describe the purpose of this function."""
        self._progress_start_time: float | None = None
        self._phase_start_time: float | None = None
        self._in_model_load_phase: bool = False
        self._last_eta_text: str = ""

    def _init_progress_ui(self, parent: tk.Misc, before_widget: tk.Misc) -> None:
        """Describe the purpose of this function."""
        self._progress_value: float = 0.0
        self._progress_before = before_widget
        self._reset_eta_timer()

        self.prog_container = ttk.Frame(parent)

        self.command_status_var = tk.StringVar(value="")
        self.command_status_label = ttk.Label(
            self.prog_container,
            textvariable=self.command_status_var,
            style="Muted.TLabel",
            anchor=tk.W,
        )
        self.command_status_label.pack(fill=tk.X, pady=(0, 2))

        self.prog_row = ttk.Frame(self.prog_container)
        self.prog_row.pack(fill=tk.X)

        self.progress = ttk.Progressbar(
            self.prog_row, mode="determinate", maximum=100, value=0
        )
        self.progress.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.progress_label_var = tk.StringVar(value="0%")
        ttk.Label(
            self.prog_row,
            textvariable=self.progress_label_var,
            style="Muted.TLabel",
            width=32,
            anchor=tk.E,
        ).pack(side=tk.LEFT, padx=(6, 0))

        log_frame = ttk.Frame(self.prog_container)
        log_frame.pack(fill=tk.X, pady=(3, 0))

        self.command_log_text = tk.Text(
            log_frame,
            height=4,
            wrap=tk.NONE,
            font=("Consolas", 8),
            relief=tk.FLAT,
            borderwidth=1,
            highlightthickness=0,
            state=tk.DISABLED,
            cursor="arrow",
        )
        self.command_log_text.pack(side=tk.LEFT, fill=tk.X, expand=True)

        log_scroll = ttk.Scrollbar(
            log_frame, orient=tk.VERTICAL, command=self.command_log_text.yview
        )
        self.command_log_text.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._apply_command_log_theme()

    def _apply_command_log_theme(self) -> None:
        """Describe the purpose of this function."""
        if not hasattr(self, "command_log_text"):
            return
        is_light = getattr(self, "_theme_mode", "dark") == "light"
        bg = "#f8fafc" if is_light else "#12151a"
        fg = "#1e293b" if is_light else "#cbd5e1"
        bd = "#cbd5e1" if is_light else "#262b34"
        self.command_log_text.configure(
            bg=bg,
            fg=fg,
            insertbackground=fg,
            highlightbackground=bd,
        )

    def _clear_command_log(self) -> None:
        """Describe the purpose of this function."""
        if not hasattr(self, "command_log_text"):
            return
        self.command_log_text.configure(state=tk.NORMAL)
        self.command_log_text.delete("1.0", tk.END)
        self.command_log_text.configure(state=tk.DISABLED)

    def _append_command_log(self, line: str) -> None:
        """コマンド実行中のログ行を画面に表示する。"""
        if not hasattr(self, "command_log_text"):
            return
        text = str(line or "").rstrip("\r\n")
        if not text:
            return
        self.command_log_text.configure(state=tk.NORMAL)
        if self.command_log_text.index("end-1c") != "1.0":
            self.command_log_text.insert(tk.END, "\n" + text)
        else:
            self.command_log_text.insert(tk.END, text)

        line_count = int(self.command_log_text.index("end-1c").split(".")[0])
        if line_count > self._MAX_LOG_LINES:
            remove_until = f"{line_count - self._MAX_LOG_LINES + 1}.0"
            self.command_log_text.delete("1.0", remove_until)

        self.command_log_text.see(tk.END)
        self.command_log_text.configure(state=tk.DISABLED)

    def _set_progress_visible(self, visible: bool) -> None:
        """Describe the purpose of this function."""
        if visible:
            self._reset_eta_timer()
            self._clear_command_log()
            self._apply_command_log_theme()
            if not self.prog_container.winfo_ismapped():
                self.prog_container.pack(
                    fill=tk.X, pady=(0, 4), before=self._progress_before
                )
        else:
            self._reset_eta_timer()
            self.command_status_var.set("")
            self._clear_command_log()
            if self.prog_container.winfo_ismapped():
                self.prog_container.pack_forget()

    def _update_command_status(
        self, command: str | list[str] | tuple[str, ...]
    ) -> None:
        """実行中のコマンドや処理内容を画面に表示する。"""
        if isinstance(command, (list, tuple)):
            raw_text = " ".join(
                shlex.quote(str(part)) if " " in str(part) else str(part)
                for part in command
            )
        else:
            raw_text = str(command or "")

        cleaned = " ".join(raw_text.split())
        if not cleaned:
            self.command_status_var.set("")
            return

        max_len = 140
        display_text = (
            cleaned if len(cleaned) <= max_len else cleaned[: max_len - 1] + "…"
        )
        self.command_status_var.set(f"実行中: {display_text}")

    @classmethod
    def _is_model_load_log(cls, detail: str, clamped: float) -> bool:
        """Describe the purpose of this function."""
        low = detail.lower()
        has_kw = any(kw in low for kw in cls._MODEL_LOAD_KEYWORDS)
        if has_kw and clamped < 100.0:
            return True
        return clamped <= 1.0

    @classmethod
    def _estimate_load_duration_from_log(cls, detail: str, elapsed: float) -> float:
        """Describe the purpose of this function."""
        low = detail.lower()
        base_sec = 20.0 if any(kw in low for kw in cls._DOWNLOAD_KEYWORDS) else 10.0
        if elapsed >= base_sec:
            return elapsed + 4.0
        return base_sec

    def _update_progress(self, value: float, detail: str = "") -> None:
        """Describe the purpose of this function."""
        clamped = max(0.0, min(100.0, value))
        now = time.monotonic()
        detail_clean = detail.strip()

        if self._progress_start_time is None:
            self._progress_start_time = now
            self._phase_start_time = now

        is_load = self._is_model_load_log(detail_clean, clamped)
        if is_load != self._in_model_load_phase:
            self._in_model_load_phase = is_load
            self._phase_start_time = now
            self._last_eta_text = ""

        phase_elapsed = max(0.0, now - (self._phase_start_time or now))
        total_elapsed = max(0.0, now - self._progress_start_time)

        status_text = ""
        if clamped >= 100.0:
            status_text = "ETA 00:00"
        elif is_load:
            est_load = self._estimate_load_duration_from_log(
                detail_clean, phase_elapsed
            )
            rem_load = max(0.0, est_load - phase_elapsed)
            status_text = self._format_eta(rem_load)
        else:
            if clamped > 1.0 and total_elapsed >= 0.5:
                remaining = total_elapsed * (100.0 - clamped) / clamped
                self._last_eta_text = self._format_eta(remaining)
            status_text = (
                self._last_eta_text or f"経過 {self._format_mmss(total_elapsed)}"
            )

        self._progress_value = clamped
        self.progress.configure(mode="determinate", maximum=100, value=clamped)
        pct_text = f"{int(round(clamped))}%"
        parts = [pct_text]
        if detail_clean:
            parts.append(detail_clean)
        if status_text:
            parts.append(status_text)
        self.progress_label_var.set(" · ".join(parts))
        if detail_clean:
            self._append_command_log(f"[{pct_text}] {detail_clean}")


def _run_image_action(parent, callback):
    try:
        callback()
    except Exception as exc:
        messagebox.showerror(t("common.error"), str(exc), parent=parent)


class ThemedTileCanvasMixin:
    """テーマ追従・タイルレイアウト・ヒットテスト・遅延サムネイル読込の共通基盤。"""

    canvas: tk.Canvas
    _theme_mode: str = "dark"
    _canvas_bg: str = "#111317"
    _theme_generation: int = 0
    _cols: int = 2
    _lazy_timer: str | None = None
    _executor: ThreadPoolExecutor

    def _init_tile_state(self, thumb_size: int, tile_pad: int) -> None:
        """Describe the purpose of this function."""
        self._thumb_size = thumb_size
        self._tile_pad = tile_pad
        self._pil_thumbs: dict[int, Image.Image] = {}
        self._tk_thumbs: dict[int, ImageTk.PhotoImage] = {}
        self._tile_coords: dict[int, tuple[int, int, int, int]] = {}
        self._inflight_indices: set[int] = set()
        self._load_gen: int = 0
        self._lazy_timer = None
        self._executor = ThreadPoolExecutor(max_workers=THUMB_WORKERS)

    def _tile_colors(self) -> dict[str, object]:
        """Describe the purpose of this function."""
        return get_tile_colors(self._theme_mode)

    def _create_context_menu(self) -> tk.Menu:
        """Create a context menu using the active light or dark palette."""
        pal = get_theme_palette(self._theme_mode)
        return tk.Menu(
            self.canvas,
            tearoff=0,
            background=pal["bg_card"],
            foreground=pal["fg_main"],
            activebackground=pal["bg_selected"],
            activeforeground=(
                pal["fg_heading"] if self._theme_mode == "light" else "#ffffff"
            ),
            disabledforeground=pal["fg_disabled"],
            selectcolor=pal["accent"],
            borderwidth=1,
            relief=tk.SOLID,
            activeborderwidth=0,
        )

    def _image_menu_items(self, path):
        for label, callback in image_actions.menu_items(path):
            yield label, lambda fn=callback: _run_image_action(self, fn)

    def _clear_tile_cache(self, *, clear_pil: bool = True) -> None:
        """Describe the purpose of this function."""
        if clear_pil:
            self._pil_thumbs.clear()
        self._tk_thumbs.clear()
        self._tile_coords.clear()
        self._inflight_indices.clear()

    def _calc_cell_metrics(
        self, min_width: int, label_height: int
    ) -> tuple[int, int, int]:
        """Describe the purpose of this function."""
        cw = self.canvas.winfo_width()
        if cw <= 1:
            cw = max(min_width, self.winfo_width() - 28)
        cell_w = self._thumb_size + self._tile_pad
        cell_h = self._thumb_size + label_height + self._tile_pad
        cols = max(1, (cw - self._tile_pad) // cell_w)
        return cols, cell_w, cell_h

    def _hit_test_tagged_tile(
        self, event: tk.Event, tag_prefixes: tuple[str, ...]
    ) -> int | None:
        """Describe the purpose of this function."""
        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)
        overlapping = self.canvas.find_overlapping(cx - 1, cy - 1, cx + 1, cy + 1)
        for item_id in reversed(overlapping):
            for tag in self.canvas.gettags(item_id):
                for prefix in tag_prefixes:
                    if tag.startswith(prefix) and tag != f"{prefix.rstrip('_')}_item":
                        try:
                            return int(tag.split("_", 1)[1])
                        except ValueError:
                            pass
        for idx, (x0, y0, x1, y1) in self._tile_coords.items():
            if x0 - 4 <= cx <= x1 + 4 and y0 - 4 <= cy <= y1 + 4:
                return idx
        return None

    def _visible_row_indices(
        self, total_items: int, cols: int, cell_h: int
    ) -> list[int]:
        """Describe the purpose of this function."""
        if total_items <= 0:
            return []
        total_rows = (total_items + cols - 1) // cols
        top_y = self.canvas.canvasy(0)
        bot_y = self.canvas.canvasy(max(1, self.canvas.winfo_height()))
        first_visible = max(0, min(total_rows - 1, int(top_y // cell_h)))
        last_visible = max(
            first_visible, min(total_rows - 1, int(bot_y // cell_h))
        )
        visible = list(
            range(
                first_visible * cols,
                min(total_items, (last_visible + 1) * cols),
            )
        )
        before_start = max(0, first_visible - LAZY_ROW_BUFFER) * cols
        before_end = first_visible * cols
        after_start = min(total_items, (last_visible + 1) * cols)
        after_end = min(
            total_items,
            (last_visible + 1 + LAZY_ROW_BUFFER) * cols,
        )
        return (
            visible
            + list(range(before_start, before_end))
            + list(range(after_start, after_end))
        )

    def _submit_lazy_thumbnails(
        self,
        indices: list[int],
        path_resolver,
        on_done_callback,
        context_tag: str,
    ) -> None:
        """Describe the purpose of this function."""
        gen = self._load_gen
        theme_gen = self._theme_generation
        pad_rgb = self._tile_colors()["pad_rgb"]
        for idx in indices:
            if idx in self._pil_thumbs or idx in self._inflight_indices:
                continue
            self._inflight_indices.add(idx)
            path = path_resolver(idx)

            def task(
                i: int = idx,
                p: Path = path,
                g: int = gen,
                tg: int = theme_gen,
                ctx: str = context_tag,
                pr=pad_rgb,
            ) -> None:
                """Describe the purpose of this function."""
                th = make_thumbnail_pil(p, self._thumb_size, pr)
                self.after(
                    0,
                    lambda: on_done_callback(g, ctx, i, th)
                    if tg == self._theme_generation
                    else None,
                )

            self._executor.submit(task)


class SettingsDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        initial_settings: LauncherSettings,
        on_save,
    ) -> None:
        """Describe the purpose of this function."""
        super().__init__(parent)
        self.withdraw()
        self.geometry("680x330")
        self.minsize(580, 330)
        self.transient(parent)

        theme_mode = getattr(parent, "_active_theme_mode", "dark")
        self.apply_theme(get_theme_palette(theme_mode))
        self.on_save = on_save

        self.vars = {
            "img_dir": tk.StringVar(value=initial_settings.img_dir),
            "cache_dir": tk.StringVar(value=initial_settings.cache_dir),
            "db_name": tk.StringVar(value=initial_settings.db_name),
            "tag_model": tk.StringVar(value=initial_settings.tag_model),
        }

        f = ttk.Frame(self, padding=16)
        f.pack(fill=tk.BOTH, expand=True)
        f.columnconfigure(1, weight=1)

        self.lbl_img_dir, self.btn_browse_img = self._add_dir_row(
            f, 0, "settings.img_dir", "img_dir", DEFAULT_IMG_DIR, pady=(0, 10)
        )
        self.lbl_cache_dir, self.btn_browse_cache = self._add_dir_row(
            f, 1, "settings.cache_dir", "cache_dir", DEFAULT_DB_PATH.parent, pady=(0, 6)
        )

        subs = [("settings.db_name", "db_name")]
        self._sub_labels: list[tuple[ttk.Label, str]] = []
        for r, (i18n_key, key) in enumerate(subs, start=2):
            lbl = ttk.Label(f, text="", style="Muted.TLabel")
            lbl.grid(row=r, column=0, sticky=tk.W, padx=(10, 0), pady=3)
            self._sub_labels.append((lbl, i18n_key))
            ttk.Entry(f, textvariable=self.vars[key]).grid(
                row=r, column=1, sticky=tk.EW, padx=(8, 6), pady=3
            )

        model_label = ttk.Label(f)
        model_label.grid(row=3, column=0, sticky=tk.W, pady=(10, 4))
        self._sub_labels.append((model_label, "settings.tag_model"))
        ttk.Combobox(f, values=TAG_MODELS, state="readonly", textvariable=self.vars["tag_model"]).grid(
            row=3, column=1, columnspan=2, sticky=tk.EW, padx=(8, 0), pady=(10, 4)
        )
        hint = ttk.Label(f, style="Muted.TLabel", wraplength=530)
        hint.grid(row=4, column=0, columnspan=3, sticky=tk.W)
        self._sub_labels.append((hint, "settings.tag_model_hint"))
        btns = ttk.Frame(f)
        btns.grid(row=5, column=0, columnspan=3, sticky=tk.E, pady=(14, 0))
        self.btn_cancel = ttk.Button(btns, text="", command=self.destroy)
        self.btn_cancel.pack(side=tk.RIGHT, padx=(8, 0))
        self.btn_save = ttk.Button(
            btns, text="", style="Accent.TButton", command=self._save
        )
        self.btn_save.pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _e: self.destroy())
        self.refresh_language()
        center_toplevel_on_parent(parent, self)
        self.deiconify()
        self.grab_set()

    def apply_theme(self, palette: dict[str, str]) -> None:
        """Update the native window background when the OS theme changes."""
        self.configure(bg=palette["bg_card"])

    def refresh_language(self) -> None:
        """Describe the purpose of this function."""
        self.title(t("settings.title"))
        self.lbl_img_dir.config(text=t("settings.img_dir"))
        self.lbl_cache_dir.config(text=t("settings.cache_dir"))
        self.btn_browse_img.config(text=t("common.browse"))
        self.btn_browse_cache.config(text=t("common.browse"))
        for lbl, key in self._sub_labels:
            lbl.config(text=t(key))
        self.btn_cancel.config(text=t("common.cancel"))
        self.btn_save.config(text=t("common.save"))

    def _add_dir_row(
        self,
        parent: ttk.Frame,
        row: int,
        label_key: str,
        key: str,
        fallback_dir: Path,
        pady,
    ) -> tuple[ttk.Label, ttk.Button]:
        """Describe the purpose of this function."""
        lbl = ttk.Label(parent, text="")
        lbl.grid(row=row, column=0, sticky=tk.W, pady=pady)
        ttk.Entry(parent, textvariable=self.vars[key]).grid(
            row=row, column=1, sticky=tk.EW, padx=(8, 6), pady=pady
        )
        btn = ttk.Button(
            parent,
            text="",
            command=lambda k=key, fb=fallback_dir: self._pick_directory(k, fb),
        )
        btn.grid(row=row, column=2, pady=pady)
        return lbl, btn

    def _pick_directory(self, key: str, fallback_dir: Path) -> None:
        """Describe the purpose of this function."""
        d = filedialog.askdirectory(
            parent=self,
            initialdir=self.vars[key].get() or str(fallback_dir) or str(Path.home()),
        )
        if d:
            self.vars[key].set(d)

    def _save(self) -> None:
        """Describe the purpose of this function."""
        if self.on_save:
            updated = LauncherSettings(
                img_dir=self.vars["img_dir"].get(),
                cache_dir=self.vars["cache_dir"].get(),
                db_name=self.vars["db_name"].get(),
                tag_model=self.vars["tag_model"].get(),
            ).normalized()
            self.on_save(updated)
        self.destroy()


class ImageMetadataBar(ttk.Frame):
    """Show basic properties and load embedded fields only on demand."""

    def __init__(self, parent, executor):
        super().__init__(parent)
        self.executor = executor
        self.path = None
        self.future = self.timer = None
        self.expanded = False
        self.result = None
        row = ttk.Frame(self)
        row.pack(fill=tk.X)
        self.toggle = ttk.Button(row, command=self._toggle)
        self.toggle.pack(side=tk.LEFT, padx=(0, 8))
        self.summary = ttk.Label(row, width=1, style="Muted.TLabel")
        self.summary.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.details = ttk.Frame(self)
        self.text = tk.Text(
            self.details, wrap=tk.WORD, height=6, width=1, state=tk.DISABLED,
            font="TkDefaultFont", borderwidth=0, padx=6, pady=4,
        )
        scroll = ttk.Scrollbar(self.details, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self._links = {}
        self.text.tag_bind("link", "<Enter>", lambda _: self.text.configure(cursor="hand2"))
        self.text.tag_bind("link", "<Leave>", lambda _: self.text.configure(cursor=""))
        self.text.tag_bind("link", "<ButtonRelease-1>", self._activate_link)
        self.text.tag_bind("link", "<Button-3>", self._activate_link)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.pack(fill=tk.X, expand=True)

    def apply_theme(self, palette):
        self.text.tag_configure("link", foreground=palette["accent"], underline=True)
        self.text.configure(bg=palette["bg_input"], fg=palette["fg_main"],
                            selectbackground=palette["accent"], selectforeground="white")

    def _activate_link(self, event):
        if event.num == 1 and self.text.tag_ranges(tk.SEL):
            return
        index = f"@{event.x},{event.y}"
        for tag in self.text.tag_names(index):
            if tag in self._links:
                action, target = self._links[tag]
                _run_image_action(self, lambda: action.run(self.path, target))
                break

    def _insert_field(self, key, value):
        self.text.insert(tk.END, f"\n{key}    ", ())
        start = 0
        for left, right, action, target in image_actions.links(value):
            tag = f"action_{len(self._links)}"
            self._links[tag] = (action, target)
            self.text.insert(tk.END, value[start:left], ())
            self.text.insert(tk.END, value[left:right], ("link", tag))
            start = right
        self.text.insert(tk.END, value[start:], ())

    def _toggle(self):
        self.expanded = not self.expanded
        if self.expanded:
            self.details.pack(fill=tk.X, pady=(4, 0))
            self.show_image(self.path, force=True)
        else:
            self.details.pack_forget()
            self.refresh_language()

    def cancel(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if self.future is not None:
            self.future.cancel()
            self.future = None

    def show_image(self, path, *, force=False):
        if self.path == path and not force:
            return
        self.cancel()
        self.path = path
        self.result = None
        self.refresh_language()
        if path is not None:
            self.future = self.executor.submit(read_image_metadata, path, self.expanded)
            self.timer = self.after(40, self._poll)

    def _poll(self):
        if not self.future.done():
            self.timer = self.after(40, self._poll)
            return
        self.timer = None
        try:
            self.result = self.future.result()
        except Exception as exc:
            self.result = exc
        self.future = None
        self.refresh_language()

    def refresh_language(self):
        self.toggle.configure(text=("▾ " if self.expanded else "▸ ") + t("viewer.metadata"))
        lines = []
        fields = []
        if self.result is None:
            summary = t("viewer.preparing")
        elif isinstance(self.result, Exception):
            summary = t("viewer.load_error", name=self.path.name, err=self.result)
            lines.append(summary)
        else:
            props, modified, fields = self.result
            summary = f"{props}   ·   {t('viewer.modified')} {modified}"
            lines.extend([str(self.path.absolute()), summary])
            if not fields:
                lines.append(t("viewer.no_metadata"))
        self.summary.configure(text=summary)
        self._links.clear()
        self.text.configure(state=tk.NORMAL, cursor="")
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", "\n".join(lines))
        for key, value in fields:
            if value:
                self._insert_field(key, value)
        self.text.yview_moveto(0)
        self.text.configure(state=tk.DISABLED)


ViewerSnapshot = tuple[str, str | None, list[Path], int, dict[Path, str], tuple[str, ...]]


class ViewerPane(ThemedTileCanvasMixin, ttk.LabelFrame):
    def __init__(
        self,
        parent: tk.Misc,
        get_img_dir,
        on_pick_similar=None,
        get_db_path=None,
    ) -> None:
        """Describe the purpose of this function."""
        super().__init__(parent, text="", padding=6)
        self.get_img_dir = get_img_dir
        self.on_pick_similar = on_pick_similar
        self.get_db_path = get_db_path
        self._tag_index = None
        self._tag_future = None
        self._tag_timer = None
        self._result_tags: tuple[str, ...] = ()
        self._visible_tags: list[tuple[str, float]] = []
        self._visible_selection: tuple[str, ...] = ()
        self._tag_message = None

        self.all_image_files: list[Path] = []
        self.image_files: list[Path] = []
        self._rel_folders: dict[Path, str] = {}
        self._search_result_badges: dict[Path, str] = {}
        self.current_idx: int = -1

        self.view_mode: str = "folders"
        self._root_folder: Path = Path(self.get_img_dir())
        self._current_folder_label: str | None = None

        self._folder_groups: list[tuple[str, list[Path]]] = []
        self._selected_folder_idx: int = 0

        self._history_back: list[ViewerSnapshot] = []
        self._history_forward: list[ViewerSnapshot] = []

        self._photo_ref: ImageTk.PhotoImage | None = None
        self._cols: int = 3
        self._chunk_timer: str | None = None
        self._initialized = False

        self._xbtn1_prev_down = False
        self._xbtn2_prev_down = False
        self._mouse_poll_timer: str | None = None

        self._init_tile_state(THUMB_SIZE, TILE_PAD)
        self._build_ui()
        self.refresh_language()
        self.bind("<Configure>", self._on_configure)

        if sys.platform == "win32":
            self._start_mouse_side_button_poll()

    def apply_theme(self, mode: str, canvas_bg: str) -> None:
        """Describe the purpose of this function."""
        changed = (self._theme_mode != mode) or (self._canvas_bg != canvas_bg)
        self._theme_mode = mode
        self._canvas_bg = canvas_bg
        if hasattr(self, "canvas"):
            self.canvas.configure(bg=canvas_bg)
        self._apply_image_details_theme(mode)
        self._apply_breadcrumb_style()
        if changed and self._initialized:
            self._theme_generation += 1
            self._cancel_timers()
            self._clear_tile_cache(clear_pil=True)
            self.canvas.delete("all")
            if self.view_mode == "folders" and self._folder_groups:
                self._render_folder_grid()
            elif self.view_mode == "grid" and self.image_files:
                self._start_chunked_grid_render(self._load_gen)
            elif self.view_mode == "single" and 0 <= self.current_idx < len(
                self.image_files
            ):
                self._render_single()
        self._refresh_breadcrumb()

    def _apply_breadcrumb_style(self) -> None:
        """Describe the purpose of this function."""
        style = ttk.Style(self)
        is_light = self._theme_mode == "light"
        self._bc_bar_bg = "#f8fafc" if is_light else "#16191f"
        self._bc_link_fg = "#2563eb" if is_light else "#7cb8ff"
        self._bc_hover_fg = "#1d4ed8" if is_light else "#a8d1ff"
        self._bc_cur_fg = "#0f172a" if is_light else "#f3f4f6"
        self._bc_sep_fg = "#64748b" if is_light else "#8b949e"

        style.configure("BreadcrumbBar.TFrame", background=self._bc_bar_bg)
        if hasattr(self, "breadcrumb_bar"):
            self.breadcrumb_bar.configure(style="BreadcrumbBar.TFrame")

    def refresh_language(self) -> None:
        """Describe the purpose of this function."""
        self.configure(text=t("viewer.title"))
        self.tag_label.configure(text=f'{t("viewer.tags")}\n{t("viewer.tag_and")}')
        self.metadata_bar.refresh_language()
        self._update_image_details()
        self.reload_btn.config(text=t("common.reload"))
        self.back_folders_btn.config(text=t("viewer.back_folders"))
        self.back_btn.config(text=t("common.back"))
        self.forward_btn.config(text=t("common.forward"))
        self.open_folder_btn.config(text=t("common.open"))
        self.hierarchy_lbl.config(text=t("viewer.hierarchy"))
        if hasattr(self, "to_similar_btn"):
            self.to_similar_btn.config(text=t("viewer.to_similar"))

        prev_val = self.folder_filter_var.get()
        was_all = prev_val in ("すべて", "All", t("common.all"))
        all_text = t("common.all")
        combo_values = [all_text] + [
            f"{d} ({t('viewer.count_suffix', count=len(fl))})"
            for d, fl in self._folder_groups
        ]
        self.folder_combo.configure(values=combo_values)
        if was_all or not prev_val:
            self.folder_filter_var.set(all_text)
        elif self._current_folder_label is not None:
            self._sync_combo_to_folder(self._current_folder_label)

        self._sync_mode_button_text()
        self._refresh_breadcrumb()
        if not self._initialized:
            self.info_var.set(t("viewer.preparing"))

    def _sync_mode_button_text(self) -> None:
        """Describe the purpose of this function."""
        if self.view_mode == "folders":
            self.mode_btn.config(text=t("viewer.to_tiles_mode"))
        elif self.view_mode == "grid":
            self.mode_btn.config(text=t("viewer.to_single_mode"))
        else:
            self.mode_btn.config(text=t("viewer.to_grid_mode"))

    def _build_ui(self) -> None:
        """Describe the purpose of this function."""
        top_bar = ttk.Frame(self)
        top_bar.pack(fill=tk.X, pady=(0, 4))

        self.reload_btn = ttk.Button(
            top_bar, text="", command=lambda: self.reload(None)
        )
        self.reload_btn.pack(side=tk.LEFT)

        self.back_folders_btn = ttk.Button(
            top_bar, text="", command=self.show_folder_grid
        )
        self.back_folders_btn.pack(side=tk.LEFT, padx=(4, 0))

        self.back_btn = ttk.Button(
            top_bar, text="", width=6, command=self.navigate_back
        )
        self.back_btn.pack(side=tk.LEFT, padx=(4, 0))
        self.back_btn.state(["disabled"])

        self.forward_btn = ttk.Button(
            top_bar, text="", width=7, command=self.navigate_forward
        )
        self.forward_btn.pack(side=tk.LEFT, padx=(2, 0))
        self.forward_btn.state(["disabled"])

        self.open_folder_btn = ttk.Button(
            top_bar, text="", command=self._open_selected_folder
        )
        self.open_folder_btn.pack(side=tk.LEFT, padx=(4, 0))

        self.hierarchy_lbl = ttk.Label(top_bar, text="")
        self.hierarchy_lbl.pack(side=tk.LEFT, padx=(8, 2))
        self.folder_filter_var = tk.StringVar(value=t("common.all"))
        self.folder_combo = ttk.Combobox(
            top_bar,
            textvariable=self.folder_filter_var,
            state="readonly",
            width=22,
            values=[t("common.all")],
        )
        self.folder_combo.pack(side=tk.LEFT)
        self.folder_combo.bind("<<ComboboxSelected>>", self._on_folder_filter_changed)

        ttk.Button(top_bar, text="←", width=3, command=self.prev_image).pack(
            side=tk.LEFT, padx=(6, 2)
        )
        ttk.Button(top_bar, text="→", width=3, command=self.next_image).pack(
            side=tk.LEFT
        )

        self.mode_btn = ttk.Button(top_bar, text="", command=self.toggle_view_mode)
        self.mode_btn.pack(side=tk.RIGHT)

        if self.on_pick_similar is not None:
            self.to_similar_btn = ttk.Button(
                top_bar,
                text="",
                command=self._trigger_similar_search,
            )
            self.to_similar_btn.pack(side=tk.RIGHT, padx=(0, 4))

        self.breadcrumb_bar = ttk.Frame(
            self, style="BreadcrumbBar.TFrame", padding=(4, 1)
        )
        self.breadcrumb_bar.pack(fill=tk.X, pady=(0, 2))
        self._apply_breadcrumb_style()

        self.info_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.info_var, style="Muted.TLabel").pack(
            fill=tk.X, pady=(0, 4)
        )

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True)

        self._viewer_body = body
        self.metadata_bar = ImageMetadataBar(self, self._executor)
        self.tag_bar = ttk.Frame(self)
        self.tag_label = ttk.Label(self.tag_bar, style="Muted.TLabel")
        self.tag_label.pack(side=tk.LEFT, anchor=tk.N, padx=(0, 8))
        self.tag_text = tk.Text(
            self.tag_bar, height=2, width=1, wrap=tk.WORD, state=tk.DISABLED,
            font="TkDefaultFont", borderwidth=0, highlightthickness=0,
        )
        tag_scroll = ttk.Scrollbar(self.tag_bar, command=self.tag_text.yview)
        self.tag_text.configure(yscrollcommand=tag_scroll.set)
        tag_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tag_text.pack(fill=tk.X, expand=True)
        self.tag_text.tag_bind("link", "<Enter>", lambda _: self.tag_text.configure(cursor="hand2"))
        self.tag_text.tag_bind("link", "<Leave>", lambda _: self.tag_text.configure(cursor=""))
        self._bound_tag_count = 0
        self._apply_image_details_theme(self._theme_mode)

        self.canvas = tk.Canvas(body, bg=self._canvas_bg, highlightthickness=0)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.v_scroll = ttk.Scrollbar(
            body, orient=tk.VERTICAL, command=self._on_scrollbar
        )
        self.canvas.configure(yscrollcommand=self.v_scroll.set)

        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<Button-3>", self._on_canvas_right_click)
        self.canvas.bind("<Button-2>", self._on_canvas_right_click)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Left>", lambda _e: self._on_arrow_key(-1))
        self.canvas.bind("<Right>", lambda _e: self._on_arrow_key(1))

        for _w in (self, self.canvas):
            try:
                _w.bind("<Alt-Left>", lambda _e: self.navigate_back(), add="+")
                _w.bind("<Alt-Right>", lambda _e: self.navigate_forward(), add="+")
            except tk.TclError:
                pass

        self._refresh_breadcrumb()

    def _build_breadcrumb_nodes(self) -> list[tuple[str, object | None]]:
        """Describe the purpose of this function."""
        nodes: list[tuple[str, object | None]] = []
        if self._folder_groups:
            nodes.append((t("viewer.bc_folders"), self.show_folder_grid))
        else:
            nodes.append((t("viewer.bc_images"), self._switch_to_grid_from_breadcrumb))

        if self.view_mode == "folders":
            return nodes

        if self._search_result_badges:
            title = f'{t("viewer.tags")} · {" AND ".join(self._result_tags)}' if self._result_tags else t("viewer.bc_search")
            nodes.append((title, self._switch_to_grid_from_breadcrumb))
        else:
            active_dir = self._get_active_folder_filter() or self._current_folder_label
            if active_dir:
                parts = [p for p in active_dir.split("/") if p]
                for idx_part, part in enumerate(parts):
                    sub_path = "/".join(parts[: idx_part + 1])
                    nodes.append(
                        (part, lambda sp=sub_path: self._jump_to_folder_label(sp))
                    )
            else:
                nodes.append((t("viewer.bc_all"), self._switch_to_grid_from_breadcrumb))

        if 0 <= self.current_idx < len(self.image_files):
            cur_name = self.image_files[self.current_idx].name
            if self.view_mode == "single":
                nodes.append((cur_name, None))
            else:
                nodes.append((cur_name, self._open_current_in_single))

        return nodes

    def _switch_to_grid_from_breadcrumb(self) -> None:
        """Describe the purpose of this function."""
        if not self.image_files:
            return
        if self.view_mode != "grid":
            self._push_history()
            self.view_mode = "grid"
            self._enter_mode(self._load_gen)

    def _jump_to_folder_label(self, folder_label: str) -> None:
        """Describe the purpose of this function."""
        if not self.all_image_files:
            return
        matched = [
            p
            for p in self.all_image_files
            if self._rel_folders.get(p) == folder_label
            or self._rel_folders.get(p, "").startswith(folder_label + "/")
        ]
        if not matched:
            return
        self._push_history()
        self._current_folder_label = folder_label
        self._sync_combo_to_folder(folder_label)
        self._search_result_badges.clear()
        self._load_gen += 1
        self._apply_image_list(self._load_gen, matched, None, force_mode="grid")

    def _open_current_in_single(self) -> None:
        """Describe the purpose of this function."""
        if not (0 <= self.current_idx < len(self.image_files)):
            return
        if self.view_mode != "single":
            self._push_history()
            self.view_mode = "single"
            self._enter_mode(self._load_gen)

    def _apply_image_details_theme(self, mode):
        pal = get_theme_palette(mode)
        self.metadata_bar.apply_theme(pal)
        self.tag_text.tag_configure("link", foreground=pal["accent"], underline=True)
        self.tag_text.tag_configure("selected_tag", background=pal["bg_selected"], foreground=pal["fg_main"])
        self.tag_text.configure(bg=pal["bg_card"], fg=pal["fg_main"],
                                selectbackground=pal["accent"], selectforeground="white")

    def refresh_tags(self):
        """Invalidate cached labels after classification or a DB change."""
        if self._tag_timer is not None:
            self.after_cancel(self._tag_timer)
            self._tag_timer = None
        if self._tag_future is not None:
            self._tag_future.cancel()
            self._tag_future = None
        self._tag_index = None
        self._update_image_details()

    def _poll_tags(self):
        if not self._tag_future.done():
            self._tag_timer = self.after(80, self._poll_tags)
            return
        self._tag_timer = None
        try:
            self._tag_index = self._tag_future.result()
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile, zlib.error):
            self._tag_index = {}
        self._tag_future = None
        self._update_image_details()

    def _open_tag(self, position: int, *, combine: bool = False):
        if not self._tag_index or position >= len(self._visible_tags):
            return
        tag = self._visible_tags[position][0]
        active = self._result_tags if combine and self._search_result_badges else ()
        if tag in active:
            if len(active) == 1:
                self._on_folder_filter_changed()
                return
            tags = tuple(name for name in active if name != tag)
        else:
            tags = (*active, tag)
        matches = matching_images(self._tag_index, tags, self.all_image_files or self.image_files)
        if matches:
            selected = 0
            if combine:
                current = self.image_files[self.current_idx]
                selected = next((i for i, (path, _) in enumerate(matches) if path == current), 0)
            self.show_search_results(
                [(f"[{score:.0%}]", path) for path, score in matches], selected, result_tags=tags
            )

    def _update_image_details(self):
        if self.view_mode == "folders" or not 0 <= self.current_idx < len(self.image_files):
            self.metadata_bar.show_image(None)
            self.metadata_bar.pack_forget()
            self.tag_bar.pack_forget()
            return
        if not self.metadata_bar.winfo_manager():
            self.metadata_bar.pack(before=self._viewer_body, fill=tk.X, pady=(0, 4))
        self.metadata_bar.show_image(self.image_files[self.current_idx])
        if not self.get_db_path:
            self.tag_bar.pack_forget()
            return
        if not self.tag_bar.winfo_manager():
            self.tag_bar.pack(before=self._viewer_body, fill=tk.X, pady=(0, 4))
        labels = []
        text = ""
        selected = self._result_tags if self._search_result_badges else ()
        if self._tag_index is None:
            if self._tag_future is None:
                self._tag_future = self._executor.submit(load_image_tags, Path(self.get_db_path()))
                self._tag_timer = self.after(80, self._poll_tags)
            text = t("viewer.preparing")
        else:
            path = self.image_files[self.current_idx].absolute()
            scores = self._tag_index.get(path)
            if scores:
                labels = list(scores.items())[:DISPLAY_LIMIT]
                visible = {name for name, _ in labels}
                labels.extend((name, scores[name]) for name in selected if name in scores and name not in visible)
            else:
                text = t("viewer.tags_missing") if scores is None else "—"
        if labels != self._visible_tags or text != self._tag_message or selected != self._visible_selection:
            self._visible_selection = selected
            self._visible_tags = labels
            self._tag_message = text
            self.tag_text.configure(cursor="", state=tk.NORMAL)
            self.tag_text.delete("1.0", tk.END)
            if labels:
                for i in range(self._bound_tag_count, len(labels)):
                    self.tag_text.tag_bind(f"tag{i}", "<Button-1>", lambda _, n=i: self._open_tag(n))
                    self.tag_text.tag_bind(f"tag{i}", "<Control-Button-1>", lambda _, n=i: self._open_tag(n, combine=True))
                self._bound_tag_count = max(self._bound_tag_count, len(labels))
                for i, (name, score) in enumerate(labels):
                    if i:
                        self.tag_text.insert(tk.END, "   ·   ", ())
                    tags = ("link", f"tag{i}")
                    label = f"{name} {score:.0%}"
                    if name in selected:
                        tags += ("selected_tag",)
                        label = f"✓ {label}"
                    self.tag_text.insert(tk.END, label, tags)
            else:
                self.tag_text.insert("1.0", text)
            self.tag_text.yview_moveto(0)
            self.tag_text.configure(state=tk.DISABLED)

    def _refresh_breadcrumb(self) -> None:
        """Describe the purpose of this function."""
        if not hasattr(self, "breadcrumb_bar"):
            return
        for child in self.breadcrumb_bar.winfo_children():
            child.destroy()

        bar_bg = getattr(
            self, "_bc_bar_bg", "#f8fafc" if self._theme_mode == "light" else "#16191f"
        )
        link_fg = getattr(
            self, "_bc_link_fg", "#2563eb" if self._theme_mode == "light" else "#7cb8ff"
        )
        hover_fg = getattr(
            self, "_bc_hover_fg", "#1d4ed8" if self._theme_mode == "light" else "#a8d1ff"
        )
        cur_fg = getattr(
            self, "_bc_cur_fg", "#0f172a" if self._theme_mode == "light" else "#f3f4f6"
        )
        sep_fg = getattr(
            self, "_bc_sep_fg", "#64748b" if self._theme_mode == "light" else "#8b949e"
        )

        nodes = self._build_breadcrumb_nodes()
        for i, (label, cmd) in enumerate(nodes):
            if i > 0:
                sep = tk.Label(
                    self.breadcrumb_bar,
                    text="›",
                    bg=bar_bg,
                    fg=sep_fg,
                    font=("", 8),
                    padx=2,
                    pady=0,
                )
                sep.pack(side=tk.LEFT)

            is_last = i == len(nodes) - 1
            if cmd is None or is_last:
                lbl = tk.Label(
                    self.breadcrumb_bar,
                    text=label,
                    bg=bar_bg,
                    fg=cur_fg,
                    font=("", 8, "bold" if is_last else "normal"),
                    padx=2,
                    pady=0,
                )
                lbl.pack(side=tk.LEFT)
            else:
                link = tk.Label(
                    self.breadcrumb_bar,
                    text=label,
                    bg=bar_bg,
                    fg=link_fg,
                    font=("", 8, "underline"),
                    padx=2,
                    pady=0,
                    cursor="hand2",
                )
                link.pack(side=tk.LEFT)
                link.bind("<Button-1>", lambda _e, fn=cmd: fn())
                link.bind(
                    "<Enter>", lambda _e, w=link, fg=hover_fg: w.configure(fg=fg)
                )
                link.bind(
                    "<Leave>", lambda _e, w=link, fg=link_fg: w.configure(fg=fg)
                )

    def shutdown(self) -> None:
        """Describe the purpose of this function."""
        self._load_gen += 1
        self._cancel_timers()
        self.metadata_bar.cancel()
        if self._tag_timer is not None:
            self.after_cancel(self._tag_timer)
        if self._mouse_poll_timer is not None:
            try:
                self.after_cancel(self._mouse_poll_timer)
            except tk.TclError:
                pass
            self._mouse_poll_timer = None
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _start_mouse_side_button_poll(self) -> None:
        """Describe the purpose of this function."""
        self._poll_mouse_side_buttons()

    def _poll_mouse_side_buttons(self) -> None:
        """Describe the purpose of this function."""
        self._mouse_poll_timer = None
        try:
            if not self.winfo_exists():
                return
            top = self.winfo_toplevel()
            fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
            try:
                app_hwnd = int(top.wm_frame(), 16)
            except Exception:
                app_hwnd = top.winfo_id()

            is_foreground = bool(fg_hwnd) and (
                fg_hwnd == app_hwnd
                or bool(ctypes.windll.user32.IsChild(app_hwnd, fg_hwnd))
                or bool(ctypes.windll.user32.IsChild(fg_hwnd, app_hwnd))
            )

            if is_foreground:
                down1 = bool(
                    ctypes.windll.user32.GetAsyncKeyState(VK_XBUTTON1) & 0x8000
                )
                down2 = bool(
                    ctypes.windll.user32.GetAsyncKeyState(VK_XBUTTON2) & 0x8000
                )

                if down1 and not self._xbtn1_prev_down:
                    self.navigate_back()
                if down2 and not self._xbtn2_prev_down:
                    self.navigate_forward()

                self._xbtn1_prev_down = down1
                self._xbtn2_prev_down = down2
            else:
                self._xbtn1_prev_down = False
                self._xbtn2_prev_down = False

            self._mouse_poll_timer = self.after(60, self._poll_mouse_side_buttons)
        except tk.TclError:
            pass

    def _cancel_timers(self) -> None:
        """Describe the purpose of this function."""
        for timer in (self._lazy_timer, self._chunk_timer):
            if timer is not None:
                self.after_cancel(timer)
        self._lazy_timer = None
        self._chunk_timer = None

    def start_initial_load(self) -> None:
        """Describe the purpose of this function."""
        if not self._initialized:
            self._initialized = True
            self.after(30, lambda: self.reload(None))

    def _update_history_buttons(self) -> None:
        """Describe the purpose of this function."""
        if hasattr(self, "back_btn"):
            self.back_btn.state(["!disabled"] if self._history_back else ["disabled"])
        if hasattr(self, "forward_btn"):
            self.forward_btn.state(
                ["!disabled"] if self._history_forward else ["disabled"]
            )

    def _snapshot_state(self) -> ViewerSnapshot:
        """Describe the purpose of this function."""
        return (
            self.view_mode,
            self._current_folder_label,
            list(self.image_files),
            self.current_idx,
            dict(self._search_result_badges),
            self._result_tags if self._search_result_badges else (),
        )

    def _push_history(self) -> None:
        """Describe the purpose of this function."""
        if self.current_idx < 0 and self.view_mode != "folders":
            return
        snap = self._snapshot_state()
        if not self._history_back or self._history_back[-1] != snap:
            self._history_back.append(snap)
        self._history_forward.clear()
        self._update_history_buttons()

    def _sync_combo_to_folder(self, folder_label: str | None) -> None:
        """Describe the purpose of this function."""
        all_text = t("common.all")
        if folder_label is None:
            self.folder_filter_var.set(all_text)
            return
        for item in self.folder_combo.cget("values"):
            if item.startswith(f"{folder_label} ("):
                self.folder_filter_var.set(item)
                return
        self.folder_filter_var.set(all_text)

    def _restore_snapshot(self, snap: ViewerSnapshot) -> None:
        """Describe the purpose of this function."""
        mode, folder_label, files, idx, badges, self._result_tags = snap
        self._load_gen += 1
        gen = self._load_gen
        self._cancel_timers()
        self._reset_render_state()

        self._current_folder_label = folder_label
        self.image_files = list(files)
        self._search_result_badges = dict(badges)
        self.current_idx = -1 if not files else max(0, min(idx, len(files) - 1))
        self._sync_combo_to_folder(folder_label)

        if mode == "folders" and self._folder_groups:
            for i, (lbl, _) in enumerate(self._folder_groups):
                if lbl == folder_label:
                    self._selected_folder_idx = i
                    break
            self.view_mode = "folders"
        elif mode == "single" and self.image_files and self.current_idx >= 0:
            self.view_mode = "single"
        else:
            self.view_mode = "grid"

        self._enter_mode(gen)
        self._update_history_buttons()
        self._refresh_breadcrumb()

    def navigate_back(self) -> None:
        """Describe the purpose of this function."""
        if not self._history_back:
            self.info_var.set(t("viewer.no_history_back"))
            self._update_history_buttons()
            return
        cur_snap = self._snapshot_state()
        prev_snap = self._history_back.pop()
        self._history_forward.append(cur_snap)
        self._restore_snapshot(prev_snap)

    def navigate_forward(self) -> None:
        """Describe the purpose of this function."""
        if not self._history_forward:
            self.info_var.set(t("viewer.no_history_forward"))
            self._update_history_buttons()
            return
        cur_snap = self._snapshot_state()
        next_snap = self._history_forward.pop()
        self._history_back.append(cur_snap)
        self._restore_snapshot(next_snap)

    def _rel_path_str(self, file_path: Path) -> str:
        """Describe the purpose of this function."""
        try:
            return file_path.relative_to(self._root_folder).as_posix()
        except ValueError:
            return file_path.name

    def _rel_dir_str(self, file_path: Path) -> str:
        """Describe the purpose of this function."""
        rel_str = self._rel_path_str(file_path)
        return (
            t("common.root_folder")
            if "/" not in rel_str
            else rel_str.rsplit("/", 1)[0]
        )

    def reload(self, target_file: Path | None) -> None:
        """Describe the purpose of this function."""
        self._initialized = True
        self.metadata_bar.show_image(None)
        self._load_gen += 1
        gen = self._load_gen
        self._cancel_timers()
        self._reset_render_state()
        self._search_result_badges.clear()
        self._history_back.clear()
        self._history_forward.clear()
        self._current_folder_label = None
        self._update_history_buttons()

        all_text = t("common.all")
        folder = Path(self.get_img_dir())
        self._root_folder = folder
        if not folder.exists():
            self.all_image_files = []
            self.image_files = []
            self._folder_groups = []
            self._rel_folders.clear()
            self.current_idx = -1
            self.folder_combo.configure(values=[all_text])
            self.folder_filter_var.set(all_text)
            self.info_var.set(t("common.folder_not_found", path=folder))
            self._update_image_details()
            self._update_scrollbar()
            self._refresh_breadcrumb()
            return

        self.info_var.set(t("viewer.collecting"))
        self._refresh_breadcrumb()
        threading.Thread(
            target=lambda: self.after(
                0,
                lambda sc=scan_images_and_groups(folder), t_file=target_file, g=gen: (
                    self._on_scan_done(g, sc, t_file)
                ),
            ),
            daemon=True,
        ).start()

    def _reset_render_state(self) -> None:
        """Describe the purpose of this function."""
        self._clear_tile_cache(clear_pil=True)
        self._photo_ref = None
        self.canvas.delete("all")

    def _on_scan_done(
        self,
        gen: int,
        scanned: tuple[list[Path], dict[Path, str], list[tuple[str, list[Path]]]],
        target_file: Path | None,
    ) -> None:
        """Describe the purpose of this function."""
        if gen != self._load_gen:
            return

        files, rel_folders, groups = scanned
        self.all_image_files = files
        self._rel_folders = rel_folders
        self._folder_groups = groups
        self._selected_folder_idx = 0

        all_text = t("common.all")
        root_text = t("common.root_folder")
        grouped_map = dict(groups)
        combo_values = [all_text] + [
            f"{d} ({t('viewer.count_suffix', count=len(fl))})" for d, fl in groups
        ]
        self.folder_combo.configure(values=combo_values)

        if target_file is not None:
            target_dir = self._rel_dir_str(target_file)
            self._current_folder_label = target_dir
            self._sync_combo_to_folder(target_dir)
            self._apply_image_list(
                gen,
                grouped_map.get(target_dir, files),
                target_file,
                force_mode="single",
            )
            self._refresh_breadcrumb()
            return

        self.folder_filter_var.set(all_text)
        self._current_folder_label = None
        has_subfolders = len(self._folder_groups) > 1 or (
            len(self._folder_groups) == 1
            and self._folder_groups[0][0] not in ("(ルート直下)", "(Root)", root_text)
        )
        if has_subfolders:
            self.view_mode = "folders"
            self._enter_mode(gen)
        else:
            self._apply_image_list(gen, files, None, force_mode="grid")
        self._refresh_breadcrumb()

    def show_search_results(
        self, items: list[tuple[str, Path]], selected_idx: int = 0, *, result_tags: tuple[str, ...] = ()
    ) -> None:
        """Describe the purpose of this function."""
        if not items:
            return
        self._push_history()
        self._initialized = True
        self._load_gen += 1
        gen = self._load_gen
        self._cancel_timers()
        self._reset_render_state()
        self._search_result_badges.clear()
        self._current_folder_label = None
        self._result_tags = result_tags
        self._sync_combo_to_folder(None)

        files: list[Path] = []
        default_badge = t("viewer.candidate_badge")
        for raw_line, p in items:
            files.append(p)
            badge = (
                raw_line.split("]", 1)[0].strip() + "]"
                if "]" in raw_line
                else default_badge
            )
            self._search_result_badges[p] = badge

        self.image_files = files
        self.current_idx = max(0, min(selected_idx, len(files) - 1))
        self.view_mode = "grid"
        self._enter_mode(gen)
        self._refresh_breadcrumb()

    def show_folder_path(self, folder_path: Path) -> None:
        """Describe the purpose of this function."""
        target_dir = Path(folder_path)
        if not target_dir.exists():
            self.info_var.set(t("common.folder_not_found", path=target_dir))
            self._refresh_breadcrumb()
            return

        try:
            resolved_target = target_dir.resolve()
        except Exception:
            resolved_target = target_dir

        cached = [
            fp
            for fp in self.all_image_files
            if fp == resolved_target or resolved_target in fp.parents
        ]
        files = sorted(
            cached
            if cached
            else [
                fp
                for fp in target_dir.rglob("*")
                if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS
            ]
        )

        self._push_history()
        self._initialized = True
        self._load_gen += 1
        gen = self._load_gen
        self._cancel_timers()
        self._reset_render_state()
        self._search_result_badges.clear()

        self._root_folder = target_dir
        for fp in files:
            self._rel_folders[fp] = self._rel_dir_str(fp)

        self._current_folder_label = target_dir.name
        self.folder_filter_var.set(t("common.all"))
        self._apply_image_list(gen, files, None, force_mode="grid")
        self._refresh_breadcrumb()

    def show_folder_grid(self) -> None:
        """Describe the purpose of this function."""
        if not self._folder_groups:
            return
        self._push_history()
        self._current_folder_label = None
        self._search_result_badges.clear()
        self._load_gen += 1
        self.view_mode = "folders"
        self._enter_mode(self._load_gen)
        self._refresh_breadcrumb()

    def _open_selected_folder(self) -> None:
        """Describe the purpose of this function."""
        if self.view_mode != "folders" or not self._folder_groups:
            return
        self._push_history()
        idx = max(0, min(self._selected_folder_idx, len(self._folder_groups) - 1))
        label, flist = self._folder_groups[idx]
        self._current_folder_label = label
        self._sync_combo_to_folder(label)
        self._search_result_badges.clear()
        self._load_gen += 1
        self._apply_image_list(self._load_gen, flist, None, force_mode="grid")
        self._refresh_breadcrumb()

    def _on_folder_filter_changed(self, _event=None) -> None:
        """Describe the purpose of this function."""
        if not self.all_image_files:
            return
        self._push_history()
        active_dir = self._get_active_folder_filter()
        self._current_folder_label = active_dir
        filtered = (
            list(self.all_image_files)
            if active_dir is None
            else [
                p
                for p in self.all_image_files
                if self._rel_folders.get(p) == active_dir
            ]
        )
        self._search_result_badges.clear()
        self._load_gen += 1
        self._apply_image_list(self._load_gen, filtered, None, force_mode="grid")
        self._refresh_breadcrumb()

    def _get_active_folder_filter(self) -> str | None:
        """Describe the purpose of this function."""
        val = self.folder_filter_var.get()
        if not val or val in ("すべて", "All", t("common.all")):
            return None
        return val.rsplit(" (", 1)[0] if " (" in val else val

    def _apply_image_list(
        self,
        gen: int,
        files: list[Path],
        target_file: Path | None,
        force_mode: str = "grid",
    ) -> None:
        """Describe the purpose of this function."""
        self.image_files = files
        if not files:
            self.current_idx = -1
            self.info_var.set(t("viewer.no_images"))
            self.view_mode = "grid"
            self._enter_mode(gen)
            self._refresh_breadcrumb()
            return

        if target_file is not None:
            resolved = target_file.resolve()
            self.current_idx = next(
                (
                    i
                    for i, p in enumerate(files)
                    if p.resolve() == resolved or p.name == target_file.name
                ),
                0,
            )
        else:
            self.current_idx = 0
        self.view_mode = force_mode
        self._enter_mode(gen)
        self._refresh_breadcrumb()

    def focus_file(self, target_file: Path) -> None:
        """Describe the purpose of this function."""
        if not self.all_image_files:
            self.reload(target_file)
            return
        self._push_history()
        target_dir = self._rel_dir_str(target_file)
        self._current_folder_label = target_dir
        self._sync_combo_to_folder(target_dir)
        filtered = [
            p for p in self.all_image_files if self._rel_folders.get(p) == target_dir
        ]
        self._search_result_badges.clear()
        self._load_gen += 1
        self._apply_image_list(
            self._load_gen,
            filtered or self.all_image_files,
            target_file,
            force_mode="single",
        )
        self._refresh_breadcrumb()

    def toggle_view_mode(self) -> None:
        """Describe the purpose of this function."""
        if self.view_mode == "folders":
            self._open_selected_folder()
            return
        if not self.image_files:
            return
        self._push_history()
        self.view_mode = "single" if self.view_mode == "grid" else "grid"
        self._enter_mode(self._load_gen)
        self._refresh_breadcrumb()

    def _enter_mode(self, gen: int) -> None:
        """Describe the purpose of this function."""
        self._cancel_timers()
        self._reset_render_state()
        self._update_image_details()
        self.canvas.configure(bg=self._canvas_bg)
        self.update_idletasks()
        self._sync_mode_button_text()

        if self.view_mode == "folders":
            self.back_folders_btn.state(["disabled"])
            self.open_folder_btn.state(["!disabled"])
            self._update_scrollbar()
            self._render_folder_grid()
        elif self.view_mode == "grid":
            self.back_folders_btn.state(
                ["!disabled"] if self._folder_groups else ["disabled"]
            )
            self.open_folder_btn.state(["disabled"])
            self._update_scrollbar()
            self._start_chunked_grid_render(gen)
        else:
            self.back_folders_btn.state(
                ["!disabled"] if self._folder_groups else ["disabled"]
            )
            self.open_folder_btn.state(["disabled"])
            self.v_scroll.pack_forget()
            self.canvas.configure(scrollregion=(0, 0, 0, 0))
            self.canvas.yview_moveto(0.0)
            self.after(10, self._render_single)
        self._refresh_breadcrumb()

    def _update_scrollbar(self) -> None:
        """Describe the purpose of this function."""
        has_items = (self.view_mode == "folders" and bool(self._folder_groups)) or (
            self.view_mode == "grid" and bool(self.image_files)
        )
        if has_items:
            if not self.v_scroll.winfo_ismapped():
                self.v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        else:
            self.v_scroll.pack_forget()

    def _on_scrollbar(self, *args) -> None:
        """Describe the purpose of this function."""
        self.canvas.yview(*args)
        self._schedule_lazy_load()

    def _calc_grid_layout(self) -> tuple[int, int, int]:
        """Describe the purpose of this function."""
        return self._calc_cell_metrics(min_width=240, label_height=38)

    def _draw_tile_box_and_thumb(
        self,
        idx: int,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        bottom_y: int,
        tag: str,
        is_selected: bool,
        sel_bg: str,
        sel_border: str,
    ) -> None:
        """Describe the purpose of this function."""
        tc = self._tile_colors()
        self.canvas.create_rectangle(
            x0 - 2,
            y0 - 2,
            x1 + 2,
            bottom_y,
            fill=sel_bg if is_selected else tc["tile_bg"],
            outline=sel_border if is_selected else tc["tile_border"],
            width=3 if is_selected else 1,
            tags=(tag, "tile_item"),
        )

        pil_img = self._pil_thumbs.get(idx)
        if pil_img is not None:
            tk_img = ImageTk.PhotoImage(pil_img)
            self._tk_thumbs[idx] = tk_img
            self.canvas.create_image(
                x0, y0, image=tk_img, anchor=tk.NW, tags=(tag, "tile_item")
            )
        else:
            self.canvas.create_text(
                (x0 + x1) // 2,
                (y0 + y1) // 2,
                text=t("common.waiting")
                if idx not in self._inflight_indices
                else t("common.loading"),
                fill=tc["text_hint"],
                font=("", 8),
                tags=(tag, "tile_item"),
            )

    def _render_folder_grid(self) -> None:
        """Describe the purpose of this function."""
        if not self._folder_groups:
            self.info_var.set(t("viewer.no_folders"))
            self._refresh_breadcrumb()
            return

        cols, cell_w, cell_h = self._calc_grid_layout()
        self._cols = cols
        total = len(self._folder_groups)
        rows = (total + cols - 1) // cols
        self.canvas.configure(
            scrollregion=(0, 0, cols * cell_w + TILE_PAD, rows * cell_h + TILE_PAD * 2)
        )

        for idx in range(total):
            self._draw_folder_tile(idx)

        self._update_folder_status()
        self._schedule_lazy_load(delay_ms=10)

    def _draw_folder_tile(self, idx: int) -> None:
        """Describe the purpose of this function."""
        if idx < 0 or idx >= len(self._folder_groups):
            return
        tc = self._tile_colors()
        cols, cell_w, cell_h = self._calc_grid_layout()
        r, c = divmod(idx, cols)
        x0 = TILE_PAD + c * cell_w
        y0 = TILE_PAD + r * cell_h
        x1 = x0 + self._thumb_size
        y1 = y0 + self._thumb_size
        bottom_y = y1 + 34
        self._tile_coords[idx] = (x0, y0, x1, bottom_y)

        tag = f"ftile_{idx}"
        self.canvas.delete(tag)
        is_selected = idx == self._selected_folder_idx
        self._draw_tile_box_and_thumb(
            idx,
            x0,
            y0,
            x1,
            y1,
            bottom_y,
            tag,
            is_selected,
            tc["folder_sel_bg"],
            tc["folder_sel_border"],
        )

        folder_label, flist = self._folder_groups[idx]
        short_folder = (
            folder_label if len(folder_label) <= 20 else "…" + folder_label[-19:]
        )
        self.canvas.create_text(
            (x0 + x1) // 2,
            y1 + 10,
            text=short_folder,
            fill=tc["text_sel"] if is_selected else tc["text_main"],
            font=("", 8, "bold"),
            tags=(tag, "tile_item"),
        )
        self.canvas.create_text(
            (x0 + x1) // 2,
            y1 + 23,
            text=t("viewer.count_suffix", count=len(flist)),
            fill=tc["text_sub"],
            font=("", 7),
            tags=(tag, "tile_item"),
        )

    def _update_folder_status(self) -> None:
        """Describe the purpose of this function."""
        if not self._folder_groups:
            return
        idx = max(0, min(self._selected_folder_idx, len(self._folder_groups) - 1))
        label, flist = self._folder_groups[idx]
        self.info_var.set(
            t(
                "viewer.folder_status",
                idx=idx + 1,
                total=len(self._folder_groups),
                label=label,
                count=len(flist),
            )
        )
        self._refresh_breadcrumb()

    def _start_chunked_grid_render(self, gen: int) -> None:
        """Describe the purpose of this function."""
        cols, cell_w, cell_h = self._calc_grid_layout()
        self._cols = cols
        rows = (len(self.image_files) + cols - 1) // cols
        self.canvas.configure(
            scrollregion=(0, 0, cols * cell_w + TILE_PAD, rows * cell_h + TILE_PAD * 2)
        )

        p_start = max(0, self.current_idx - cols * LAZY_ROW_BUFFER)
        p_end = min(
            len(self.image_files), self.current_idx + cols * (LAZY_ROW_BUFFER + 2)
        )
        for idx in range(p_start, p_end):
            self._draw_single_tile(idx)

        self._scroll_to_current_tile()
        self._schedule_lazy_load(delay_ms=10)
        self._render_remaining_chunks(gen, next_idx=0, skip_range=(p_start, p_end))

    def _render_remaining_chunks(
        self, gen: int, next_idx: int, skip_range: tuple[int, int]
    ) -> None:
        """Describe the purpose of this function."""
        self._chunk_timer = None
        if gen != self._load_gen or self.view_mode != "grid":
            return

        total = len(self.image_files)
        drawn = 0
        s_start, s_end = skip_range
        while next_idx < total and drawn < FRAME_CHUNK_SIZE:
            if not (s_start <= next_idx < s_end):
                self._draw_single_tile(next_idx)
                drawn += 1
            next_idx += 1

        self._update_status_label()
        if next_idx < total:
            self._chunk_timer = self.after(
                15,
                lambda g=gen, n=next_idx, sr=skip_range: self._render_remaining_chunks(
                    g, n, sr
                ),
            )

    def _schedule_lazy_load(self, delay_ms: int = 50) -> None:
        """Describe the purpose of this function."""
        if self.view_mode not in {"folders", "grid"}:
            return
        if self._lazy_timer is not None:
            self.after_cancel(self._lazy_timer)
        self._lazy_timer = self.after(delay_ms, self._run_lazy_load)

    def _run_lazy_load(self) -> None:
        """Describe the purpose of this function."""
        self._lazy_timer = None
        if self.view_mode not in {"folders", "grid"}:
            return
        total_items = (
            len(self._folder_groups)
            if self.view_mode == "folders"
            else len(self.image_files)
        )
        cols, _, cell_h = self._calc_grid_layout()
        indices = self._visible_row_indices(total_items, cols, cell_h)
        if self.view_mode == "folders":
            self._submit_lazy_thumbnails(
                indices,
                lambda i: self._folder_groups[i][1][0],
                self._on_lazy_thumb_done,
                "folders",
            )
        else:
            self._submit_lazy_thumbnails(
                indices,
                lambda i: self.image_files[i],
                self._on_lazy_thumb_done,
                "grid",
            )

    def _on_lazy_thumb_done(
        self, gen: int, mode: str, idx: int, pil_img: Image.Image
    ) -> None:
        """Describe the purpose of this function."""
        if gen != self._load_gen or mode != self.view_mode:
            return
        self._inflight_indices.discard(idx)
        self._pil_thumbs[idx] = pil_img
        if mode == "folders" and idx < len(self._folder_groups):
            self._draw_folder_tile(idx)
        elif mode == "grid" and idx < len(self.image_files):
            self._draw_single_tile(idx)

    def _draw_single_tile(self, idx: int) -> None:
        """Describe the purpose of this function."""
        if idx < 0 or idx >= len(self.image_files):
            return
        tc = self._tile_colors()
        cols, cell_w, cell_h = self._calc_grid_layout()
        r, c = divmod(idx, cols)
        x0 = TILE_PAD + c * cell_w
        y0 = TILE_PAD + r * cell_h
        x1 = x0 + self._thumb_size
        y1 = y0 + self._thumb_size
        bottom_y = y1 + 34
        self._tile_coords[idx] = (x0, y0, x1, bottom_y)

        tag = f"tile_{idx}"
        self.canvas.delete(tag)
        is_selected = idx == self.current_idx
        self._draw_tile_box_and_thumb(
            idx,
            x0,
            y0,
            x1,
            y1,
            bottom_y,
            tag,
            is_selected,
            tc["tile_sel_bg"],
            tc["tile_sel_border"],
        )

        file_path = self.image_files[idx]
        name = file_path.name
        short_name = name if len(name) <= 20 else name[:17] + "..."
        self.canvas.create_text(
            (x0 + x1) // 2,
            y1 + 10,
            text=short_name,
            fill=tc["text_sel"] if is_selected else tc["text_main"],
            font=("", 8),
            tags=(tag, "tile_item"),
        )

        search_badge = self._search_result_badges.get(file_path)
        rel_dir = search_badge if search_badge else self._rel_folders.get(file_path, "")
        short_dir = rel_dir if len(rel_dir) <= 22 else "…" + rel_dir[-21:]
        self.canvas.create_text(
            (x0 + x1) // 2,
            y1 + 23,
            text=short_dir,
            fill=tc["badge_fg"]
            if search_badge
            else (tc["text_sel"] if is_selected else tc["text_sub"]),
            font=("", 7),
            tags=(tag, "tile_item"),
        )

    def _scroll_to_current_tile(self) -> None:
        """Describe the purpose of this function."""
        if self.current_idx not in self._tile_coords:
            return
        _, y0, _, _ = self._tile_coords[self.current_idx]
        sr = self.canvas.cget("scrollregion")
        if not sr:
            return
        _, top_s, _, bot_s = [float(v) for v in sr.split()]
        total_h = max(1.0, bot_s - top_s)
        cw = max(1, self.canvas.winfo_height())
        self.canvas.yview_moveto(max(0.0, min(1.0, (y0 - cw * 0.25) / total_h)))
        self._schedule_lazy_load(delay_ms=20)

    def _hit_test_tile(self, event: tk.Event) -> int | None:
        """Describe the purpose of this function."""
        return self._hit_test_tagged_tile(event, ("tile_", "ftile_"))

    def _on_canvas_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        self.canvas.focus_set()
        hit = self._hit_test_tile(event)
        if hit is None:
            return

        if self.view_mode == "folders":
            prev = self._selected_folder_idx
            self._selected_folder_idx = hit
            if prev != hit and 0 <= prev < len(self._folder_groups):
                self._draw_folder_tile(prev)
            self._draw_folder_tile(hit)
            self._update_folder_status()
        elif self.view_mode == "grid":
            prev = self.current_idx
            self.current_idx = hit
            if prev != hit and 0 <= prev < len(self.image_files):
                self._draw_single_tile(prev)
            self._draw_single_tile(hit)
            self._update_status_label()

    def _on_canvas_double_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        hit = self._hit_test_tile(event)
        if hit is None:
            return

        if self.view_mode == "folders":
            self._selected_folder_idx = hit
            self._open_selected_folder()
        elif self.view_mode == "grid":
            self._push_history()
            self.current_idx = hit
            self.view_mode = "single"
            self._enter_mode(self._load_gen)
            self._refresh_breadcrumb()

    def _on_mousewheel(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        if self.view_mode in {"folders", "grid"}:
            steps = int(-1 * (event.delta / 120)) if event.delta else 0
            if steps != 0:
                self.canvas.yview_scroll(steps * 3, "units")
                self._schedule_lazy_load()

    def _render_single(self) -> None:
        """Describe the purpose of this function."""
        if not (0 <= self.current_idx < len(self.image_files)):
            return
        self.canvas.configure(bg=self._canvas_bg)
        path = self.image_files[self.current_idx]
        self._update_image_details()
        cw = max(200, self.canvas.winfo_width() - 16)
        ch = max(200, self.canvas.winfo_height() - 16)

        try:
            with Image.open(path) as img:
                rgb = img.convert("RGB")
                orig_w, orig_h = rgb.size
                scale = min(cw / orig_w, ch / orig_h, 1.0)
                new_w = max(1, int(orig_w * scale))
                new_h = max(1, int(orig_h * scale))
                resized = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)
                self._photo_ref = ImageTk.PhotoImage(resized)

            self.canvas.delete("all")
            self.canvas.create_image(
                cw // 2 + 8, ch // 2 + 8, image=self._photo_ref, anchor=tk.CENTER
            )
            rel_path = self._rel_path_str(path)
            self.info_var.set(
                t(
                    "viewer.single_status",
                    idx=self.current_idx + 1,
                    total=len(self.image_files),
                    path=rel_path,
                    w=orig_w,
                    h=orig_h,
                )
            )
            self._refresh_breadcrumb()
        except Exception as e:
            self.canvas.delete("all")
            self.info_var.set(
                t("viewer.load_error", name=path.name, err=e)
            )
            self._refresh_breadcrumb()

    def _update_status_label(self) -> None:
        """Describe the purpose of this function."""
        if not (0 <= self.current_idx < len(self.image_files)):
            return
        p = self.image_files[self.current_idx]
        self._update_image_details()
        rel_path = self._rel_path_str(p)
        self.info_var.set(
            t(
                "viewer.image_status",
                idx=self.current_idx + 1,
                total=len(self.image_files),
                path=rel_path,
            )
        )
        self._refresh_breadcrumb()

    def _on_configure(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        if event.widget is not self:
            return
        if self.view_mode == "folders" and self._folder_groups:
            new_cols, _, _ = self._calc_grid_layout()
            if new_cols != self._cols:
                self._enter_mode(self._load_gen)
            else:
                self._schedule_lazy_load()
        elif self.view_mode == "grid" and self.image_files:
            new_cols, _, _ = self._calc_grid_layout()
            if new_cols != self._cols:
                self._start_chunked_grid_render(self._load_gen)
            else:
                self._schedule_lazy_load()
        elif (
            self.view_mode == "single"
            and 0 <= self.current_idx < len(self.image_files)
        ):
            self._render_single()

    def _on_arrow_key(self, delta: int) -> None:
        """Describe the purpose of this function."""
        if self.view_mode == "single":
            if delta < 0:
                self.prev_image()
            else:
                self.next_image()

    def prev_image(self) -> None:
        """Describe the purpose of this function."""
        if not self.image_files:
            return
        prev = self.current_idx
        self.current_idx = (self.current_idx - 1) % len(self.image_files)
        self._after_index_change(prev)

    def next_image(self) -> None:
        """Describe the purpose of this function."""
        if not self.image_files:
            return
        prev = self.current_idx
        self.current_idx = (self.current_idx + 1) % len(self.image_files)
        self._after_index_change(prev)

    def _after_index_change(self, prev: int) -> None:
        """Describe the purpose of this function."""
        if self.view_mode == "single":
            self._render_single()
        elif self.view_mode == "grid":
            if 0 <= prev < len(self.image_files):
                self._draw_single_tile(prev)
            self._draw_single_tile(self.current_idx)
            self._update_status_label()
            self._scroll_to_current_tile()

    def _trigger_similar_search(self) -> None:
        """Describe the purpose of this function."""
        if not (0 <= self.current_idx < len(self.image_files)):
            return
        if self.on_pick_similar is not None:
            self.on_pick_similar(str(self.image_files[self.current_idx]))

    def _show_context_menu(self, event: tk.Event, items: list[tuple[str, object]]) -> None:
        """Describe the purpose of this function."""
        if not items:
            return
        menu = self._create_context_menu()
        for label, callback in items:
            menu.add_command(label=str(label), command=callback)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _on_canvas_right_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        self.canvas.focus_set()

        if self.view_mode == "folders":
            hit = self._hit_test_tile(event)
            if hit is None or not (0 <= hit < len(self._folder_groups)):
                return
            prev = self._selected_folder_idx
            self._selected_folder_idx = hit
            if prev != hit and 0 <= prev < len(self._folder_groups):
                self._draw_folder_tile(prev)
            self._draw_folder_tile(hit)
            self._update_folder_status()

            def _open_hit_folder() -> None:
                """Describe the purpose of this function."""
                self._selected_folder_idx = hit
                self._open_selected_folder()

            self._show_context_menu(
                event,
                [(t("viewer.ctx_open_folder"), _open_hit_folder)],
            )
            return

        if self.view_mode == "grid":
            hit = self._hit_test_tile(event)
            if hit is None or not (0 <= hit < len(self.image_files)):
                return
            prev = self.current_idx
            self.current_idx = hit
            if prev != hit and 0 <= prev < len(self.image_files):
                self._draw_single_tile(prev)
            self._draw_single_tile(hit)
            self._update_status_label()
            target_path = self.image_files[hit]
        elif self.view_mode == "single":
            if not (0 <= self.current_idx < len(self.image_files)):
                return
            target_path = self.image_files[self.current_idx]
        else:
            return

        items = []
        if self.on_pick_similar is not None:
            items.append((
                t("viewer.ctx_find_similar"),
                lambda: self.on_pick_similar(str(target_path)),
            ))
        items.extend(self._image_menu_items(target_path))
        self._show_context_menu(event, items)


class PickerPane(ThemedTileCanvasMixin, ProgressMixin, ttk.LabelFrame):
    def __init__(
        self,
        parent: tk.Misc,
        get_img_dir,
        get_db_path,
        get_pick_out_dir=None,
        on_open_in_viewer=None,
        on_open_results_in_viewer=None,
        on_db_missing=None,
    ) -> None:
        """Describe the purpose of this function."""
        super().__init__(parent, text="", padding=6)
        self.get_img_dir = get_img_dir
        self.get_db_path = get_db_path
        self.get_pick_out_dir = get_pick_out_dir or (
            lambda: str(DEFAULT_PICK_OUT_DIR)
        )
        self.on_open_in_viewer = on_open_in_viewer
        self.on_open_results_in_viewer = on_open_results_in_viewer
        self.on_db_missing = on_db_missing

        self.result_items: list[tuple[str, Path]] = []
        self.result_paths: list[Path] = []
        self.selected_idx: int = -1
        self.selected_indices: set[int] = set()
        self._cols: int = 2
        self._status_is_idle = True

        self._init_tile_state(thumb_size=112, tile_pad=8)
        self._build_ui()
        self.refresh_language()
        self.bind("<Configure>", self._on_configure)

    def refresh_language(self) -> None:
        """Describe the purpose of this function."""
        self.configure(text=t("picker.title"))
        self.query_lbl.config(text=t("picker.query_label"))
        self.alpha_lbl.config(text=t("picker.alpha_label"))
        self.top_lbl.config(text=t("picker.top_label"))
        self.choose_btn.config(text=t("common.select"))
        self.run_btn.config(text=t("picker.run"))
        self.view_all_btn.config(text=t("picker.view_all_left"))
        self.open_btn.config(text=t("picker.open_in_viewer"))
        self.copy_btn.config(text=t("picker.copy_selected"))
        if self._status_is_idle:
            self.status_var.set(t("common.waiting"))

    def apply_theme(self, mode: str, canvas_bg: str) -> None:
        """Describe the purpose of this function."""
        changed = (self._theme_mode != mode) or (self._canvas_bg != canvas_bg)
        self._theme_mode = mode
        self._canvas_bg = canvas_bg
        if hasattr(self, "canvas"):
            self.canvas.configure(bg=canvas_bg)
        if changed and self.result_items:
            self._render_result_grid()

    def _build_ui(self) -> None:
        """Describe the purpose of this function."""
        q_row = ttk.Frame(self)
        q_row.pack(fill=tk.X, pady=(0, 4))
        self.query_lbl = ttk.Label(q_row, text="")
        self.query_lbl.pack(side=tk.LEFT)
        self.query_var = tk.StringVar(value="")
        ttk.Entry(q_row, textvariable=self.query_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=4
        )
        self.choose_btn = ttk.Button(q_row, text="", command=self._choose_file)
        self.choose_btn.pack(side=tk.LEFT)

        p_row = ttk.Frame(self)
        p_row.pack(fill=tk.X, pady=(0, 4))

        self.alpha_lbl = ttk.Label(p_row, text="")
        self.alpha_lbl.pack(side=tk.LEFT)
        self.alpha_var = tk.DoubleVar(value=0.65)
        self.alpha_value_var = tk.StringVar(value="0.65")
        ttk.Scale(
            p_row,
            style="TagRatio.Horizontal.TScale",
            from_=0.0,
            to=1.0,
            orient=tk.HORIZONTAL,
            variable=self.alpha_var,
            command=self._on_alpha_change,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 2))
        ttk.Label(p_row, textvariable=self.alpha_value_var, width=4).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        self.top_lbl = ttk.Label(p_row, text="")
        self.top_lbl.pack(side=tk.LEFT)
        self.top_var = tk.StringVar(value="20")
        ttk.Spinbox(
            p_row,
            textvariable=self.top_var,
            from_=1,
            to=1000,
            increment=1,
            width=5,
        ).pack(
            side=tk.LEFT, padx=(2, 8)
        )

        btn_row = ttk.Frame(self)
        btn_row.pack(fill=tk.X, pady=(0, 4))
        self.run_btn = ttk.Button(
            btn_row,
            text="",
            style="Accent.TButton",
            command=self._start_search,
        )
        self.run_btn.pack(side=tk.LEFT)

        self.view_all_btn = ttk.Button(
            btn_row,
            text="",
            command=self._open_all_results_in_viewer,
        )
        self.view_all_btn.pack(side=tk.LEFT, padx=(6, 0))

        self.status_var = tk.StringVar(value="")
        ttk.Label(
            btn_row, textvariable=self.status_var, style="Muted.TLabel"
        ).pack(side=tk.LEFT, padx=8)

        self.grid_frame = ttk.Frame(self)
        self.grid_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 4))
        self._init_progress_ui(self, before_widget=self.grid_frame)

        self.canvas = tk.Canvas(self.grid_frame, bg=self._canvas_bg, highlightthickness=0)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.v_scroll = ttk.Scrollbar(
            self.grid_frame, orient=tk.VERTICAL, command=self._on_scrollbar
        )
        self.v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.configure(yscrollcommand=self.v_scroll.set)

        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<Control-Button-1>", self._on_ctrl_click)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

        act_row = ttk.Frame(self)
        act_row.pack(fill=tk.X)
        self.open_btn = ttk.Button(act_row, text="", command=self._open_selected)
        self.open_btn.pack(side=tk.LEFT)
        self.copy_btn = ttk.Button(
            act_row,
            text="",
            command=self._copy_selected,
        )
        self.copy_btn.pack(side=tk.LEFT, padx=6)

        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<Button-3>", self._on_canvas_right_click)
        self.canvas.bind("<Button-2>", self._on_canvas_right_click)
        self.canvas.bind("<Control-Button-1>", self._on_ctrl_click)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)

    def _on_alpha_change(self, value: str) -> None:
        """Keep the tag weight and its displayed value at two decimals."""
        alpha = round(float(value), 2)
        self.alpha_var.set(alpha)
        self.alpha_value_var.set(f"{alpha:.2f}")

    def shutdown(self) -> None:
        """Describe the purpose of this function."""
        self._load_gen += 1
        if self._lazy_timer is not None:
            self.after_cancel(self._lazy_timer)
            self._lazy_timer = None
        self._executor.shutdown(wait=False, cancel_futures=True)

    def set_query(self, text: str) -> None:
        """Describe the purpose of this function."""
        self.query_var.set(text)

    def set_query_and_search(self, text: str) -> None:
        """Describe the purpose of this function."""
        self.query_var.set(text)
        if str(self.run_btn["state"]) != "disabled":
            self._start_search()

    def _choose_file(self) -> None:
        """Describe the purpose of this function."""
        selected = filedialog.askopenfilename(
            parent=self,
            title=t("picker.choose_dialog_title"),
            initialdir=self.get_img_dir(),
            filetypes=[
                (t("picker.file_type_images"), "*.png *.jpg *.jpeg *.webp"),
                (t("picker.file_type_all"), "*.*"),
            ],
        )
        if selected:
            self.query_var.set(selected)

    def _reset_grid(self) -> None:
        """Describe the purpose of this function."""
        self._clear_tile_cache(clear_pil=True)
        self.selected_idx = -1
        self.selected_indices.clear()
        self.canvas.delete("all")
        self.canvas.configure(scrollregion=(0, 0, 0, 0))

    def clear_results(self) -> None:
        self.result_items = []
        self.result_paths = []
        self._reset_grid()
        self._status_is_idle = True
        self.status_var.set(t("common.waiting"))

    def _start_search(self) -> None:
        """Describe the purpose of this function."""
        query = self.query_var.get().strip()
        if not query:
            messagebox.showwarning(
                t("common.missing_input"), t("picker.enter_query_msg")
            )
            return
        if not getattr(sys, "frozen", False) and not SIMILAR_SCRIPT.exists():
            messagebox.showerror(
                t("common.error"),
                t("common.script_not_found", path=SIMILAR_SCRIPT),
            )
            return

        db_path = self.get_db_path()
        if not zipfile.is_zipfile(db_path):
            if self.on_db_missing is None:
                messagebox.showerror(
                    t("common.error"),
                    t("picker.db_missing", path=db_path),
                )
                return
            if messagebox.askokcancel(
                t("picker.db_missing_title"), t("picker.db_missing_prompt")
            ):
                self.on_db_missing(self._start_search)
            return

        self._load_gen += 1
        if self._lazy_timer is not None:
            self.after_cancel(self._lazy_timer)
            self._lazy_timer = None

        self._status_is_idle = False
        self.run_btn.config(state=tk.DISABLED)
        self.status_var.set(t("picker.searching_status"))
        self._set_progress_visible(True)
        self._update_progress(5.0, t("picker.init_progress"))
        self._reset_grid()
        self.result_items.clear()
        self.result_paths.clear()

        alpha = f"{self.alpha_var.get():.2f}"
        top = self.top_var.get().strip() or "20"
        root_img_dir = Path(self.get_img_dir())

        def handle_line(s: str, step_count: int, hit_count: int) -> None:
            """Describe the purpose of this function."""
            pct = estimate_progress_from_line(s, step_count, self._progress_value)
            short_msg = s if len(s) <= 45 else s[:42] + "..."
            self.after(
                0,
                lambda p_val=pct, msg=short_msg, h_cnt=hit_count, line=s: (
                    self._append_command_log(line),
                    self._update_progress(
                        p_val, t("picker.progress_hits", count=h_cnt)
                    ),
                    self.status_var.set(
                        t("picker.progress_line", count=h_cnt, msg=msg)
                    ),
                ),
            )

        def worker() -> None:
            """Describe the purpose of this function."""
            try:
                parsed, returncode, stderr_out = run_similar_search_process(
                    query=query,
                    db_path=db_path,
                    alpha=alpha,
                    top=top,
                    root_img_dir=root_img_dir,
                    on_line=handle_line,
                )
                self.after(
                    0, lambda: self._on_done(parsed, returncode, stderr_out, db_path)
                )
            except Exception as e:
                self.after(0, lambda err=str(e): self._on_error(err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_done(
        self, parsed: list[tuple[str, Path]], returncode: int, stderr: str, db_path: str
    ) -> None:
        """Describe the purpose of this function."""
        self.run_btn.config(state=tk.NORMAL)
        if db_path != self.get_db_path():
            self.clear_results()
            return
        self.result_items = list(parsed)
        self.result_paths = [p for _, p in parsed]

        if parsed:
            self.selected_idx = 0
            self.selected_indices = {0}
            self._render_result_grid()
        else:
            self._reset_grid()

        if returncode == 0:
            self._update_progress(
                100.0, t("picker.done_count", count=len(parsed))
            )
            self.status_var.set(t("picker.done_count", count=len(parsed)))
        else:
            self.status_var.set(t("picker.exit_code", code=returncode))
            if stderr.strip():
                messagebox.showwarning(
                    t("picker.search_msg_title"), stderr.strip()[-500:]
                )

    def _on_error(self, err_msg: str) -> None:
        """Describe the purpose of this function."""
        self.run_btn.config(state=tk.NORMAL)
        self._append_command_log(err_msg)
        self.status_var.set(t("common.error"))
        messagebox.showerror(t("common.exec_error"), err_msg)

    def _calc_layout(self) -> tuple[int, int, int]:
        """Describe the purpose of this function."""
        return self._calc_cell_metrics(min_width=220, label_height=34)

    def _render_result_grid(self) -> None:
        """Describe the purpose of this function."""
        self._clear_tile_cache(clear_pil=False)
        self.canvas.delete("all")
        self.canvas.configure(bg=self._canvas_bg)
        self.update_idletasks()

        total = len(self.result_items)
        if total == 0:
            return

        cols, cell_w, cell_h = self._calc_layout()
        self._cols = cols
        rows = (total + cols - 1) // cols
        self.canvas.configure(
            scrollregion=(
                0,
                0,
                cols * cell_w + self._tile_pad,
                rows * cell_h + self._tile_pad * 2,
            )
        )

        for idx in range(total):
            self._draw_tile(idx)

        self._schedule_lazy_load(delay_ms=10)

    def _extract_badge(self, raw_line: str) -> str:
        """Describe the purpose of this function."""
        if "]" in raw_line:
            return raw_line.split("]", 1)[0].strip() + "]"
        return raw_line[:22]

    def _draw_tile(self, idx: int) -> None:
        """Describe the purpose of this function."""
        if idx < 0 or idx >= len(self.result_items):
            return
        tc = self._tile_colors()
        cols, cell_w, cell_h = self._calc_layout()
        r, c = divmod(idx, cols)
        x0 = self._tile_pad + c * cell_w
        y0 = self._tile_pad + r * cell_h
        x1 = x0 + self._thumb_size
        y1 = y0 + self._thumb_size
        bottom_y = y1 + 30
        self._tile_coords[idx] = (x0, y0, x1, bottom_y)

        tag = f"ptile_{idx}"
        self.canvas.delete(tag)

        is_selected = (idx in self.selected_indices) or (idx == self.selected_idx)
        self.canvas.create_rectangle(
            x0 - 2,
            y0 - 2,
            x1 + 2,
            bottom_y,
            fill=tc["tile_sel_bg"] if is_selected else tc["tile_bg"],
            outline=tc["tile_sel_border"] if is_selected else tc["tile_border"],
            width=3 if is_selected else 1,
            tags=(tag, "ptile_item"),
        )

        pil_img = self._pil_thumbs.get(idx)
        if pil_img is not None:
            tk_img = ImageTk.PhotoImage(pil_img)
            self._tk_thumbs[idx] = tk_img
            self.canvas.create_image(
                x0, y0, image=tk_img, anchor=tk.NW, tags=(tag, "ptile_item")
            )
        else:
            self.canvas.create_text(
                (x0 + x1) // 2,
                (y0 + y1) // 2,
                text=t("common.waiting")
                if idx not in self._inflight_indices
                else t("common.loading"),
                fill=tc["text_hint"],
                font=("", 8),
                tags=(tag, "ptile_item"),
            )

        raw_line, file_path = self.result_items[idx]
        badge = self._extract_badge(raw_line)
        short_badge = badge if len(badge) <= 20 else badge[:19] + "…"
        self.canvas.create_text(
            (x0 + x1) // 2,
            y1 + 9,
            text=short_badge,
            fill=tc["badge_fg"],
            font=("", 7, "bold"),
            tags=(tag, "ptile_item"),
        )

        name = file_path.name
        short_name = name if len(name) <= 18 else name[:15] + "..."
        self.canvas.create_text(
            (x0 + x1) // 2,
            y1 + 21,
            text=short_name,
            fill=tc["text_sel"] if is_selected else tc["text_main"],
            font=("", 7),
            tags=(tag, "ptile_item"),
        )

    def _schedule_lazy_load(self, delay_ms: int = 40) -> None:
        """Describe the purpose of this function."""
        if not self.result_items:
            return
        if self._lazy_timer is not None:
            self.after_cancel(self._lazy_timer)
        self._lazy_timer = self.after(delay_ms, self._run_lazy_load)

    def _run_lazy_load(self) -> None:
        """Describe the purpose of this function."""
        self._lazy_timer = None
        if not self.result_items:
            return
        cols, _, cell_h = self._calc_layout()
        indices = self._visible_row_indices(len(self.result_items), cols, cell_h)
        self._submit_lazy_thumbnails(
            indices,
            lambda i: self.result_items[i][1],
            self._on_thumb_done,
            "picker",
        )

    def _on_thumb_done(self, gen: int, _ctx: str, idx: int, pil_img: Image.Image) -> None:
        """Describe the purpose of this function."""
        self._inflight_indices.discard(idx)
        if gen != self._load_gen or idx >= len(self.result_items):
            return
        self._pil_thumbs[idx] = pil_img
        self._draw_tile(idx)

    def _on_scrollbar(self, *args) -> None:
        """Describe the purpose of this function."""
        self.canvas.yview(*args)
        self._schedule_lazy_load()

    def _on_mousewheel(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        if self.result_items:
            steps = int(-1 * (event.delta / 120)) if event.delta else 0
            if steps != 0:
                self.canvas.yview_scroll(steps * 3, "units")
                self._schedule_lazy_load()

    def _hit_test_tile(self, event: tk.Event) -> int | None:
        """Describe the purpose of this function."""
        return self._hit_test_tagged_tile(event, ("ptile_",))

    def _on_canvas_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        self.canvas.focus_set()
        hit = self._hit_test_tile(event)
        if hit is None:
            return
        prev_set = set(self.selected_indices) | (
            {self.selected_idx} if self.selected_idx >= 0 else set()
        )
        self.selected_idx = hit
        self.selected_indices = {hit}
        for i in prev_set | {hit}:
            self._draw_tile(i)
        raw_line, _ = self.result_items[hit]
        self._status_is_idle = False
        self.status_var.set(f"[{hit + 1}/{len(self.result_items)}] {raw_line}")

    def _on_ctrl_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        self.canvas.focus_set()
        hit = self._hit_test_tile(event)
        if hit is None:
            return
        if hit in self.selected_indices:
            self.selected_indices.remove(hit)
        else:
            self.selected_indices.add(hit)
        self.selected_idx = hit
        self._draw_tile(hit)
        self._status_is_idle = False
        self.status_var.set(
            t("picker.selected_count", count=len(self.selected_indices))
        )

    def _on_canvas_double_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        hit = self._hit_test_tile(event)
        if hit is None:
            return
        self.selected_idx = hit
        self.selected_indices = {hit}
        self._draw_tile(hit)
        self._open_index(hit)

    def _get_target_indices(self) -> list[int]:
        """Describe the purpose of this function."""
        if self.selected_indices:
            return sorted(
                i for i in self.selected_indices if 0 <= i < len(self.result_paths)
            )
        if 0 <= self.selected_idx < len(self.result_paths):
            return [self.selected_idx]
        return []

    def _open_index(self, idx: int) -> None:
        """Describe the purpose of this function."""
        if not (0 <= idx < len(self.result_paths)):
            return
        if self.on_open_results_in_viewer is not None and self.result_items:
            self.on_open_results_in_viewer(self.result_items, idx)
        elif self.on_open_in_viewer is not None:
            self.on_open_in_viewer(self.result_paths[idx])

    def _open_selected(self, _event=None) -> None:
        """Describe the purpose of this function."""
        targets = self._get_target_indices()
        if targets:
            self._open_index(targets[0])

    def _open_all_results_in_viewer(self) -> None:
        """Describe the purpose of this function."""
        if not self.result_items:
            messagebox.showinfo(
                t("common.no_result"), t("picker.run_search_first")
            )
            return
        if self.on_open_results_in_viewer is not None:
            start_idx = self.selected_idx if self.selected_idx >= 0 else 0
            self.on_open_results_in_viewer(self.result_items, start_idx)

    def _copy_selected(self) -> None:
        """Describe the purpose of this function."""
        targets = self._get_target_indices()
        if not targets:
            messagebox.showinfo(
                t("common.unselected"), t("picker.select_copy_target")
            )
            return
        out_dir = Path(self.get_pick_out_dir())
        out_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for idx in targets:
            src = self.result_paths[idx]
            if src.exists():
                dst = out_dir / src.name
                shutil.copy2(src, dst)
                copied += 1
        messagebox.showinfo(
            t("common.copy_done"),
            t("picker.copied_msg", count=copied, dest=out_dir),
        )

    def _on_configure(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        if event.widget is not self or not self.result_items:
            return
        new_cols, _, _ = self._calc_layout()
        if new_cols != self._cols:
            self._render_result_grid()
        else:
            self._schedule_lazy_load()

    def _on_canvas_right_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        self.canvas.focus_set()
        hit = self._hit_test_tile(event)
        if hit is None or not (0 <= hit < len(self.result_paths)):
            return

        prev_set = set(self.selected_indices) | (
            {self.selected_idx} if self.selected_idx >= 0 else set()
        )
        self.selected_idx = hit
        self.selected_indices = {hit}
        for i in prev_set | {hit}:
            self._draw_tile(i)

        raw_line, target_path = self.result_items[hit]
        self._status_is_idle = False
        self.status_var.set(f"[{hit + 1}/{len(self.result_items)}] {raw_line}")

        menu = self._create_context_menu()
        menu.add_command(
            label=t("picker.ctx_find_similar"),
            command=lambda q=str(target_path): self.set_query_and_search(q),
        )
        menu.add_command(
            label=t("picker.open_in_viewer"),
            command=lambda idx=hit: self._open_index(idx),
        )
        for label, callback in self._image_menu_items(target_path):
            menu.add_command(label=label, command=callback)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass


class ClassifierPane(ProgressMixin, ttk.LabelFrame):
    def __init__(
        self,
        parent: tk.Misc,
        get_img_dir,
        get_db_path,
        get_tag_model,
        on_done_callback=None,
        on_select_folder=None,
    ) -> None:
        """Describe the purpose of this function."""
        super().__init__(parent, text="", padding=6)
        self.get_img_dir = get_img_dir
        self.get_db_path = get_db_path
        self.get_tag_model = get_tag_model
        self.on_done_callback = on_done_callback
        self.on_select_folder = on_select_folder
        self.after_id: str | None = None
        self._tree_paths: dict[str, list[Path]] = {}
        self._suppress_select: bool = False
        self._status_is_idle = True

        self._build_ui()
        self.refresh_language()

    def apply_theme(self, mode: str, _canvas_bg: str = "") -> None:
        """Update the classifier log colors for the active theme."""
        self._theme_mode = mode
        self._apply_command_log_theme()

    def refresh_language(self) -> None:
        """Describe the purpose of this function."""
        self.configure(text=t("classifier.title"))
        self.dry_run_cb.config(text=t("classifier.dry_run"))
        self.run_btn.config(text=t("classifier.run"))
        self.tree.heading("#0", text=t("classifier.col_category"))
        self.tree.heading("count", text=t("classifier.col_count"))
        if self._status_is_idle:
            self.status_var.set(t("common.waiting"))

    def _build_ui(self) -> None:
        """Describe the purpose of this function."""
        opt_row = ttk.Frame(self)
        opt_row.pack(fill=tk.X, pady=(0, 4))
        self.dry_run_var = tk.BooleanVar(value=False)
        self.dry_run_cb = ttk.Checkbutton(
            opt_row, text="", variable=self.dry_run_var
        )
        self.dry_run_cb.pack(side=tk.LEFT)

        self.run_btn = ttk.Button(
            opt_row,
            text="",
            style="Accent.TButton",
            command=self._start_classify,
        )
        self.run_btn.pack(side=tk.LEFT, padx=8)

        self.status_var = tk.StringVar(value="")
        ttk.Label(
            opt_row, textvariable=self.status_var, style="Muted.TLabel"
        ).pack(side=tk.LEFT)

        self.tree_frame = ttk.Frame(self)
        self.tree_frame.pack(fill=tk.BOTH, expand=True)
        self._init_progress_ui(self, before_widget=self.tree_frame)

        self.tree = ttk.Treeview(
            self.tree_frame, columns=("count",), show="tree headings", height=8
        )
        self.tree.heading("#0", text="")
        self.tree.heading("count", text="")
        self.tree.column("count", width=70, anchor=tk.E)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        y_scroll = ttk.Scrollbar(
            self.tree_frame, orient=tk.VERTICAL, command=self.tree.yview
        )
        y_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.configure(yscrollcommand=y_scroll.set)

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<ButtonRelease-1>", self._on_tree_click)

    def _open_tree_item(self, item_id: str) -> None:
        """Describe the purpose of this function."""
        image_paths = self._tree_paths.get(item_id)
        if not image_paths:
            return
        if self.on_select_folder is not None:
            self.on_select_folder(image_paths)

    def _on_tree_select(self, _event=None) -> None:
        """Describe the purpose of this function."""
        if self._suppress_select:
            return
        sel = self.tree.selection()
        if sel:
            self._open_tree_item(sel[0])

    def _on_tree_click(self, event: tk.Event) -> None:
        """Describe the purpose of this function."""
        if self.tree.identify_element(event.x, event.y) == "indicator":
            return
        item_id = self.tree.identify_row(event.y)
        if not item_id:
            return
        self._suppress_select = True
        try:
            self.tree.selection_set(item_id)
        finally:
            self.after_idle(lambda: setattr(self, "_suppress_select", False))
        self._open_tree_item(item_id)

    def _start_classify(
        self, on_success=None, *, force_full: bool = False
    ) -> None:
        """Describe the purpose of this function."""
        if not getattr(sys, "frozen", False) and not CLASSIFY_SCRIPT.exists():
            messagebox.showerror(
                t("common.error"),
                t("common.script_not_found", path=CLASSIFY_SCRIPT),
            )
            return

        img_dir = Path(self.get_img_dir())
        if not img_dir.exists():
            messagebox.showwarning(
                t("common.error"),
                t("common.folder_not_found", path=img_dir),
            )
            return

        self._status_is_idle = False
        self.run_btn.config(state=tk.DISABLED)
        self.status_var.set(t("classifier.running_status"))
        self._set_progress_visible(True)
        self._update_progress(5.0, t("classifier.prep_progress"))
        self.tree.delete(*self.tree.get_children())
        self._tree_paths.clear()

        db_path = self.get_db_path()
        tag_model = self.get_tag_model()
        dry_run = self.dry_run_var.get() and not force_full

        def handle_line(s: str, step_count: int) -> None:
            """Describe the purpose of this function."""
            print(s, flush=True)
            self._append_command_log(s)
            pct = estimate_progress_from_line(s, step_count, self._progress_value)
            short_msg = s if len(s) <= 45 else s[:42] + "..."
            self.after(
                0,
                lambda p_val=pct, msg=short_msg, st_cnt=step_count: (
                    self._update_progress(
                        p_val, t("classifier.progress_step", count=st_cnt)
                    ),
                    self.status_var.set(t("classifier.progress_line", msg=msg)),
                ),
            )

        def worker() -> None:
            """Describe the purpose of this function."""
            try:
                returncode, stdout_text, stderr_out = run_classify_process(
                    img_dir=img_dir,
                    db_path=db_path,
                    dry_run=dry_run,
                    tag_model=tag_model,
                    on_line=handle_line,
                )
                self.after(
                    0,
                    lambda: self._on_done(
                        Path(db_path), returncode, stdout_text, stderr_out,
                        on_success=on_success,
                    ),
                )
            except Exception as e:
                self.after(0, lambda err=str(e): self._on_error(err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_done(
        self,
        out_dir: Path,
        returncode: int,
        stdout: str,
        stderr: str,
        on_success=None,
    ) -> None:
        """Describe the purpose of this function."""
        self.run_btn.config(state=tk.NORMAL)
        self._set_progress_visible(False)
        if out_dir != Path(self.get_db_path()):
            self.status_var.set(t("common.waiting"))
            return
        if returncode == 0:
            self.status_var.set(t("common.done"))
            self._populate_tree(out_dir)
            if self.on_done_callback is not None:
                self.on_done_callback()
            if on_success is not None:
                if zipfile.is_zipfile(out_dir):
                    on_success()
                else:
                    messagebox.showerror(
                        t("common.error"),
                        t("picker.db_missing_after_classify", path=out_dir),
                    )
        else:
            self.status_var.set(t("picker.exit_code", code=returncode))
            if stderr.strip() or stdout.strip():
                messagebox.showwarning(
                    t("classifier.msg_title"), (stderr or stdout).strip()[-600:]
                )

    def start_classify_for_similar_search(self, on_success) -> None:
        """Build the feature database before continuing a similarity search."""
        self._start_classify(on_success, force_full=True)

    def _on_error(self, err_msg: str) -> None:
        """Describe the purpose of this function."""
        self.run_btn.config(state=tk.NORMAL)
        self._set_progress_visible(False)
        self.status_var.set(t("common.error"))
        messagebox.showerror(t("common.exec_error"), err_msg)

    def _populate_tree(self, db_path: Path) -> None:
        """Describe the purpose of this function."""
        self.tree.delete(*self.tree.get_children())
        self._tree_paths.clear()
        if not db_path.exists():
            return
        try:
            with np.load(db_path, allow_pickle=False) as data:
                required = ("files", "top_labels", "sub_labels")
                if any(key not in data for key in required):
                    return
                files = [Path(value) for value in data["files"].tolist()]
                top_labels = data["top_labels"].tolist()
                sub_labels = data["sub_labels"].tolist()
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile, zlib.error):
            self.status_var.set(t("classifier.db_unreadable"))
            return

        grouped: dict[str, dict[str, list[Path]]] = {}
        for path, top_label, sub_label in zip(files, top_labels, sub_labels):
            if not path.is_file():
                continue
            grouped.setdefault(str(top_label), {}).setdefault(str(sub_label), []).append(
                path
            )

        for top_label in sorted(grouped, key=str.lower):
            sub_items = grouped[top_label]
            parent_id = self.tree.insert(
                "",
                tk.END,
                text=top_label,
                values=(f"{sum(map(len, sub_items.values())):,}",),
                open=True,
            )
            self._tree_paths[parent_id] = [
                path for paths in sub_items.values() for path in paths
            ]

            for sub_label in sorted(sub_items, key=str.lower):
                paths = sub_items[sub_label]
                sub_id = self.tree.insert(
                    parent_id, tk.END, text=sub_label, values=(f"{len(paths):,}",)
                )
                self._tree_paths[sub_id] = paths
