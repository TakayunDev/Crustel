from __future__ import annotations

from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from app_logic import stop_child_processes
from config_manager import LauncherSettings, load_settings, save_settings
from i18n_manager import get_language, set_language, t
from theme_manager import ThemeWatcher, apply_ttk_theme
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


class SingleWindowLauncher(tk.Tk):
    def __init__(self) -> None:
        """Describe the purpose of this function."""
        super().__init__()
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

        self._build_top_settings()
        self._build_main_layout()
        self._on_os_theme_changed(self._active_theme_mode)
        self._apply_settings_to_panes(reload_viewer=False)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.viewer_pane.start_initial_load()

    def _on_os_theme_changed(
        self, mode: str, _pal: dict[str, str] | None = None
    ) -> None:
        """Describe the purpose of this function."""
        self._active_theme_mode = mode
        pal = apply_ttk_theme(self, mode)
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

        self.settings_btn = ttk.Button(
            bar,
            text="",
            style="Accent.TButton",
            command=self._open_settings_dialog,
        )
        self.settings_btn.pack(side=tk.LEFT)

        self.reload_images_btn = ttk.Button(
            bar,
            text="",
            command=lambda: self.viewer_pane.reload(None),
        )
        self.reload_images_btn.pack(side=tk.LEFT, padx=(8, 14))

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
        for pane in (
            getattr(self, "viewer_pane", None),
            getattr(self, "picker_pane", None),
            getattr(self, "classifier_pane", None),
        ):
            if pane is not None and hasattr(pane, "refresh_language"):
                pane.refresh_language()

    def _refresh_top_bar_texts(self) -> None:
        """Describe the purpose of this function."""
        if hasattr(self, "settings_btn"):
            self.settings_btn.config(text=t("common.settings"))
        if hasattr(self, "reload_images_btn"):
            self.reload_images_btn.config(text=t("common.reload_images"))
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
                    db_name=self.settings.db_name,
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
        self.settings = updated.normalized()
        self.settings.lang = get_language()
        save_settings(self.settings)
        self._refresh_summary()
        self._apply_settings_to_panes(
            reload_viewer=(self.settings.img_dir != prev_img_dir)
        )

    def _apply_settings_to_panes(self, reload_viewer: bool = False) -> None:
        """Describe the purpose of this function."""
        db_path = Path(self.settings.db_path())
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

        self.viewer_pane = ViewerPane(
            h_split,
            get_img_dir=lambda: self.settings.img_dir,
            on_pick_similar=self._set_similar_query,
        )
        h_split.add(self.viewer_pane, weight=3)

        v_split = ttk.PanedWindow(h_split, orient=tk.VERTICAL)
        h_split.add(v_split, weight=2)

        self.picker_pane = PickerPane(
            v_split,
            get_img_dir=lambda: self.settings.img_dir,
            get_db_path=self.settings.db_path,
            get_pick_out_dir=self.settings.pick_out_path,
            on_open_in_viewer=self.viewer_pane.focus_file,
            on_open_results_in_viewer=self.viewer_pane.show_search_results,
            on_db_missing=self._prepare_db_for_similar_search,
        )
        v_split.add(self.picker_pane, weight=3)

        self.classifier_pane = ClassifierPane(
            v_split,
            get_img_dir=lambda: self.settings.img_dir,
            get_db_path=self.settings.db_path,
            on_done_callback=None,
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
    app = SingleWindowLauncher()
    app.mainloop()
