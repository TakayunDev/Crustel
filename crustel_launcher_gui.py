from __future__ import annotations

import ctypes
import json
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import ttk

from app_logic import stop_child_processes
from config_manager import LauncherSettings, load_settings, save_settings
from i18n_manager import get_language, set_language, t
from theme_manager import (
    ThemeWatcher,
    apply_ttk_theme,
    center_toplevel_on_parent,
    get_theme_palette,
)
from tutorial import Tutorial
from ui_panes import ClassifierPane, PickerPane, SettingsDialog, ViewerPane

LANGUAGE_NAMES = {
    "ja": "日本語",
    "en": "English",
    "zh": "简体中文",
    "zh-hant": "繁體中文",
    "ko": "한국어",
    "de": "Deutsch",
    "fr": "Français",
}
def _resource_path(relative_path: str) -> Path:
    """Resolve a bundled resource path in source and PyInstaller builds."""
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_dir / relative_path


def _load_app_version() -> str:
    """Read the displayed application version from its JSON config file."""
    try:
        version_data = json.loads(
            _resource_path("app_version.json").read_text(encoding="utf-8")
        )
        version = version_data.get("version")
        return version if isinstance(version, str) and version else "v0.0.0"
    except (OSError, json.JSONDecodeError):
        return "v0.0.0"


APP_VERSION = _load_app_version()


def _get_commit_id() -> str:
    """Return the build's short Git commit ID when available."""
    if getattr(sys, "frozen", False):
        try:
            return _resource_path("build_commit.txt").read_text(
                encoding="utf-8"
            ).strip() or "unknown"
        except OSError:
            return "unknown"
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class SingleWindowLauncher(tk.Tk):
    def __init__(self) -> None:
        """Describe the purpose of this function."""
        super().__init__()
        self.withdraw()
        icon_path = _resource_path("assets/crustel.ico")
        self.iconbitmap(str(icon_path))
        self.iconbitmap(default=str(icon_path))
        self.geometry("1520x940")
        self.minsize(1060, 700)

        self.settings: LauncherSettings = load_settings()
        set_language(self.settings.lang)
        self.title(t("app.title"))

        self._active_theme_mode: str = "dark"
        self._theme_watcher = ThemeWatcher(self, on_change=self._on_os_theme_changed)
        self._theme_watcher.start(initial_apply=True)

        self._about_dialog: tk.Toplevel | None = None
        self._build_menu()
        self._build_top_settings()
        self._build_main_layout()
        self._on_os_theme_changed(self._active_theme_mode)
        self._apply_settings_to_panes(reload_viewer=False)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.update_idletasks()
        self._place_on_pointer_monitor()
        self.deiconify()
        self.tutorial.show_first_run()
        self.viewer_pane.start_initial_load()

    def _place_on_pointer_monitor(self) -> None:
        """Center the window in the work area containing the mouse pointer."""
        if sys.platform != "win32":
            return

        try:
            from ctypes import wintypes

            class MonitorInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            user32.GetCursorPos.restype = wintypes.BOOL
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(MonitorInfo),
            ]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetParent.restype = ctypes.c_void_p
            user32.GetWindowRect.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(wintypes.RECT),
            ]
            user32.GetWindowRect.restype = wintypes.BOOL
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.SetWindowPos.restype = wintypes.BOOL

            pointer = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(pointer)):
                return
            monitor = user32.MonitorFromPoint(pointer, 2)
            if not monitor:
                return
            monitor_info = MonitorInfo()
            monitor_info.cbSize = ctypes.sizeof(MonitorInfo)
            if not user32.GetMonitorInfoW(monitor, ctypes.byref(monitor_info)):
                return

            hwnd = user32.GetParent(ctypes.c_void_p(self.winfo_id()))
            hwnd = hwnd or ctypes.c_void_p(self.winfo_id())
            window_rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(window_rect)):
                return

            work = monitor_info.rcWork
            width = window_rect.right - window_rect.left
            height = window_rect.bottom - window_rect.top
            x = work.left + max(0, (work.right - work.left - width) // 2)
            y = work.top + max(0, (work.bottom - work.top - height) // 2)
            user32.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
        except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
            pass

    def _on_os_theme_changed(
        self, mode: str, _pal: dict[str, str] | None = None
    ) -> None:
        """Describe the purpose of this function."""
        self._active_theme_mode = mode
        pal = apply_ttk_theme(self, mode)
        self._apply_menu_theme(pal)
        if hasattr(self, "tutorial"):
            self.tutorial.apply_theme(pal)
        for pane_attr in ("viewer_pane", "picker_pane", "classifier_pane"):
            pane = getattr(self, pane_attr, None)
            if pane is not None and hasattr(pane, "apply_theme"):
                pane.apply_theme(mode, pal["canvas_bg"])
            elif pane is not None and hasattr(pane, "canvas"):
                pane.canvas.configure(bg=pal["canvas_bg"])
        dialog = getattr(self, "_settings_dialog", None)
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.apply_theme(pal)
            except tk.TclError:
                self._settings_dialog = None

    def _build_top_settings(self) -> None:
        """Describe the purpose of this function."""
        bar = ttk.Frame(self, style="TopBar.TFrame", padding=(12, 8, 12, 4))
        bar.pack(fill=tk.X)

        lang_box = ttk.Frame(bar, style="TopBar.TFrame")
        lang_box.pack(side=tk.RIGHT)
        self.lang_lbl = ttk.Label(lang_box, text="", style="TopBar.TLabel")
        self.lang_lbl.pack(side=tk.LEFT, padx=(0, 4))

        self.lang_var = tk.StringVar(value=LANGUAGE_NAMES[get_language()])
        self.lang_combo = ttk.Combobox(
            lang_box,
            textvariable=self.lang_var,
            state="readonly",
            style="TopBar.TCombobox",
            width=9,
            values=list(LANGUAGE_NAMES.values()),
        )
        self.lang_combo.pack(side=tk.LEFT)
        self.lang_combo.bind("<<ComboboxSelected>>", self._on_lang_selected)

        self.summary_var = tk.StringVar(value="")
        ttk.Label(
            bar, textvariable=self.summary_var, style="TopBar.TLabel"
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._refresh_top_bar_texts()

    def _build_menu(self) -> None:
        """Create a themed in-window menu bar with File and Help menus."""
        self.menu_bar = ttk.Frame(self, style="MenuBar.TFrame")
        self.menu_bar.pack(side=tk.TOP, fill=tk.X)

        self.file_menu = tk.Menu(self, tearoff=0)
        self.file_menu.add_command(
            label=t("common.reload_images"),
            command=lambda: self.viewer_pane.reload(None),
        )
        self.file_menu.add_separator()
        self.file_menu.add_command(
            label=t("common.settings"), command=self._open_settings_dialog
        )
        self.file_menu_button = ttk.Menubutton(
            self.menu_bar,
            text=t("menu.file"),
            menu=self.file_menu,
            style="MenuBar.TMenubutton",
        )
        self.file_menu_button.pack(side=tk.LEFT)

        self.help_menu = tk.Menu(self, tearoff=0)
        self.help_menu.add_command(
            label=t("menu.tutorial"), accelerator="F1", command=lambda: self.tutorial.show()
        )
        self.help_menu.add_separator()
        self.help_menu.add_command(
            label=t("menu.about"), command=self._show_about_dialog
        )
        self.help_menu.add_command(
            label=t("menu.licenses"), command=lambda: self._show_about_dialog(licenses=True)
        )
        self.help_menu_button = ttk.Menubutton(
            self.menu_bar,
            text=t("menu.help"),
            menu=self.help_menu,
            style="MenuBar.TMenubutton",
        )
        self.help_menu_button.pack(side=tk.LEFT)
        self.bind("<Alt-f>", lambda _: self.file_menu_button.event_generate("<<Invoke>>"))
        self.bind("<Alt-h>", lambda _: self.help_menu_button.event_generate("<<Invoke>>"))
        self.bind("<F10>", lambda _: self.file_menu_button.event_generate("<<Invoke>>"))
        self._apply_menu_theme(get_theme_palette(self._active_theme_mode))

    def _apply_menu_theme(self, palette: dict[str, str]) -> None:
        """Apply the active palette to Tk's native menu widgets."""
        menu_options = {
            "background": palette["bg_card"],
            "foreground": palette["fg_main"],
            "activebackground": palette["bg_hover"],
            "activeforeground": palette["fg_main"],
            "disabledforeground": palette["fg_disabled"],
            "borderwidth": 0,
            "activeborderwidth": 0,
            "relief": tk.FLAT,
        }
        for menu in (
            getattr(self, "file_menu", None),
            getattr(self, "help_menu", None),
        ):
            if menu is not None:
                menu.configure(**menu_options)

    def _refresh_menu_texts(self) -> None:
        """Update menu labels after the display language changes."""
        self.file_menu_button.config(text=t("menu.file"))
        self.help_menu_button.config(text=t("menu.help"))
        self.file_menu.entryconfigure(0, label=t("common.reload_images"))
        self.file_menu.entryconfigure(2, label=t("common.settings"))
        self.help_menu.entryconfigure(0, label=t("menu.tutorial"))
        self.help_menu.entryconfigure(2, label=t("menu.about"))
        self.help_menu.entryconfigure(3, label=t("menu.licenses"))

    def _show_about_dialog(self, licenses=False) -> None:
        """Show the application details or browse the bundled licenses."""
        attr = "_licenses_dialog" if licenses else "_about_dialog"
        existing = getattr(self, attr, None)
        if existing is not None and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            existing.focus_force()
            return

        dialog = tk.Toplevel(self)
        dialog.withdraw()
        setattr(self, attr, dialog)
        dialog.title(t("menu.licenses" if licenses else "about.title"))
        dialog.geometry("980x640" if licenses else "760x620")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.minsize(620, 460)
        dialog.transient(self)

        palette = get_theme_palette(self._active_theme_mode)
        dialog.configure(bg=palette["bg_card"])
        content = ttk.Frame(dialog, padding=14)
        content.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            content,
            text=t("menu.licenses") if licenses else "Crustel",
            font=("Yu Gothic UI", 14, "bold"),
        ).pack(anchor=tk.W)
        if not licenses:
            self._add_about_details(content)

        license_frame = ttk.Frame(content)
        license_frame.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        try:
            body = _resource_path("LICENSE").read_text(encoding="utf-8")
        except OSError as exc:
            body = str(exc)
        entries = {f"Crustel {APP_VERSION}": body}
        if licenses:
            if getattr(sys, "frozen", False):
                try:
                    entries.update(json.loads(_resource_path("licenses.json").read_text(encoding="utf-8")))
                except (OSError, ValueError) as exc:
                    entries["licenses.json"] = str(exc)
            else:
                from license_catalog import collect_licenses
                entries.update(collect_licenses())
            listing = ttk.Treeview(license_frame, show="tree", selectmode="browse")
            listing.column("#0", width=235, stretch=False)
            scroll = ttk.Scrollbar(license_frame, command=listing.yview)
            listing.configure(yscrollcommand=scroll.set)
            listing.pack(side=tk.LEFT, fill=tk.Y)
            scroll.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
            for name in entries:
                listing.insert("", tk.END, text=name)

        license_text = tk.Text(
            license_frame, wrap=tk.WORD, font=("Consolas", 9), relief=tk.FLAT,
            borderwidth=0, padx=10, pady=8, bg=palette["bg_input"],
            fg=palette["fg_main"], selectbackground=palette["accent"],
            selectforeground="#ffffff",
        )
        scrollbar = ttk.Scrollbar(license_frame, command=license_text.yview)
        license_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        license_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        def display(name):
            license_text.configure(state=tk.NORMAL)
            license_text.delete("1.0", tk.END)
            license_text.insert("1.0", entries[name])
            license_text.yview_moveto(0)
            license_text.configure(state=tk.DISABLED)

        if licenses:
            def select_license(_event):
                selected = listing.selection()
                if selected:
                    display(listing.item(selected[0], "text"))

            listing.bind("<<TreeviewSelect>>", select_license)
            first = listing.get_children()[0]
            listing.selection_set(first)
            listing.focus(first)
            listing.focus_set()
        else:
            display(next(iter(entries)))
        center_toplevel_on_parent(self, dialog)
        dialog.deiconify()

    def _add_about_details(self, content):
        ttk.Label(
            content,
            text=t(
                "about.version_commit",
                version=APP_VERSION,
                commit=_get_commit_id(),
            ),
            style="Muted.TLabel",
        ).pack(anchor=tk.W, pady=(2, 4))
        ttk.Label(
            content,
            text=t("about.license_label"),
            style="Muted.TLabel",
        ).pack(anchor=tk.W, pady=(2, 8))

    def _on_lang_selected(self, _event=None) -> None:
        """Describe the purpose of this function."""
        chosen = self.lang_var.get().strip().lower()
        target_lang = next(
            (code for code, name in LANGUAGE_NAMES.items() if name.lower() == chosen),
            "ja",
        )
        active = set_language(target_lang)
        self.lang_var.set(LANGUAGE_NAMES[active])
        self.settings.lang = active
        save_settings(self.settings)

        self.title(t("app.title"))
        self._refresh_top_bar_texts()
        self._refresh_menu_texts()
        self.tutorial.refresh_language()
        for pane in (
            getattr(self, "viewer_pane", None),
            getattr(self, "picker_pane", None),
            getattr(self, "classifier_pane", None),
        ):
            if pane is not None and hasattr(pane, "refresh_language"):
                pane.refresh_language()

    def _refresh_top_bar_texts(self) -> None:
        """Describe the purpose of this function."""
        if hasattr(self, "lang_lbl"):
            self.lang_lbl.config(text=t("top.lang_label"))
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        """Describe the purpose of this function."""
        if hasattr(self, "summary_var"):
            self.summary_var.set(
                t(
                    "top.summary",
                    img_dir=self.settings.img_dir,
                    cache_dir=self.settings.cache_path(),
                    db_name=Path(self.settings.db_path()).name,
                )
            )

    def _open_settings_dialog(self) -> None:
        """Describe the purpose of this function."""
        self._settings_dialog = SettingsDialog(
            self,
            initial_settings=self.settings,
            on_save=self._on_settings_saved,
        )

    def _on_settings_saved(self, updated: LauncherSettings) -> None:
        """Describe the purpose of this function."""
        prev_img_dir = self.settings.img_dir
        prev_db = self.settings.db_path()
        self.settings = updated.normalized()
        self.settings.lang = get_language()
        save_settings(self.settings)
        self._refresh_summary()
        db_changed = self.settings.db_path() != prev_db
        if db_changed:
            self.picker_pane.clear_results()
        self._apply_settings_to_panes(
            reload_viewer=(db_changed or self.settings.img_dir != prev_img_dir)
        )
        self.tutorial.settings_saved()

    def _apply_settings_to_panes(self, reload_viewer: bool = False) -> None:
        """Describe the purpose of this function."""
        db_path = Path(self.settings.db_path())
        self.viewer_pane.refresh_tags()
        if hasattr(self.classifier_pane, "_populate_tree"):
            if db_path.exists():
                self.classifier_pane._populate_tree(db_path)
            elif hasattr(self.classifier_pane, "tree"):
                self.classifier_pane.tree.delete(
                    *self.classifier_pane.tree.get_children()
                )

        if reload_viewer:
            self.viewer_pane.reload(None)

    def _build_main_layout(self) -> None:
        """Describe the purpose of this function."""
        h_split = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        h_split.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 10))
        self.tutorial = Tutorial(self, self._open_settings_dialog)
        self.bind("<F1>", self.tutorial.show)

        self.viewer_pane = ViewerPane(
            h_split,
            get_img_dir=lambda: self.settings.img_dir,
            get_db_path=lambda: self.settings.db_path(),
            on_pick_similar=self._set_similar_query,
        )
        h_split.add(self.viewer_pane, weight=3)

        v_split = ttk.PanedWindow(h_split, orient=tk.VERTICAL)
        h_split.add(v_split, weight=2)

        self.picker_pane = PickerPane(
            v_split,
            get_img_dir=lambda: self.settings.img_dir,
            get_db_path=lambda: self.settings.db_path(),
            get_pick_out_dir=self.settings.pick_out_path,
            on_open_in_viewer=self.viewer_pane.focus_file,
            on_open_results_in_viewer=self.viewer_pane.show_search_results,
            on_db_missing=self._prepare_db_for_similar_search,
        )
        v_split.add(self.picker_pane, weight=3)

        self.classifier_pane = ClassifierPane(
            v_split,
            get_tag_model=lambda: self.settings.tag_model,
            get_img_dir=lambda: self.settings.img_dir,
            get_db_path=lambda: self.settings.db_path(),
            on_done_callback=self.viewer_pane.refresh_tags,
            on_select_folder=lambda paths: self.viewer_pane.show_search_results(
                [("[分類]", path) for path in paths]
            ),
        )
        v_split.add(self.classifier_pane, weight=2)

    def _set_similar_query(self, query_text: str) -> None:
        """Describe the purpose of this function."""
        self.picker_pane.set_query_and_search(query_text)

    def _prepare_db_for_similar_search(self, on_success) -> None:
        """Create the feature database before resuming a similarity search."""
        self.classifier_pane.start_classify_for_similar_search(on_success)

    def _on_close(self) -> None:
        """Describe the purpose of this function."""
        stop_child_processes()
        if hasattr(self, "_theme_watcher"):
            self._theme_watcher.stop()
        self.viewer_pane.shutdown()
        self.picker_pane.shutdown()
        self.destroy()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        from crustel_worker import main as run_worker

        run_worker(sys.argv[2:])
    else:
        app = SingleWindowLauncher()
        app.mainloop()
