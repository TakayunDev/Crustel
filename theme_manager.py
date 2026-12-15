from __future__ import annotations

import os
import subprocess
import sys
import ctypes
import tkinter as tk
from tkinter import ttk


def detect_os_theme() -> str:
    """OSの現在のカラーテーマを検出し 'dark' または 'light' を返す。"""
    if sys.platform == "win32":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) == 1 else "dark"
        except Exception:
            return "dark"
    elif sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if proc.returncode == 0 and "dark" in proc.stdout.strip().lower():
                return "dark"
            return "light"
        except Exception:
            return "dark"
    else:
        env_theme = (
            os.environ.get("GTK_THEME", "")
            + " "
            + os.environ.get("XDG_CURRENT_DESKTOP", "")
        ).lower()
        if "light" in env_theme and "dark" not in env_theme:
            return "light"
        try:
            proc = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if proc.returncode == 0 and "light" in proc.stdout.lower():
                return "light"
        except Exception:
            pass
        return "dark"


def get_theme_palette(mode: str) -> dict[str, str]:
    """指定されたテーマモード ('dark' / 'light') の配色辞書を返す。"""
    if mode == "light":
        return {
            "mode": "light",
            "bg_app": "#f3f5f8",
            "bg_card": "#ffffff",
            "bg_input": "#f8fafc",
            "bg_hover": "#e8edf5",
            "bg_btn": "#eef2f6",
            "bg_btn_active": "#dfe6ee",
            "bg_selected": "#d8e7ff",
            "bg_disabled": "#93c5fd",
            "border": "#d0d7de",
            "fg_main": "#1f2328",
            "fg_heading": "#0f172a",
            "fg_sub": "#57606a",
            "fg_disabled": "#9ca3af",
            "accent": "#2563eb",
            "accent_hover": "#3b82f6",
            "accent_active": "#1d4ed8",
            "canvas_bg": "#eef1f5",
        }
    return {
        "mode": "dark",
        "bg_app": "#121417",
        "bg_card": "#1a1d22",
        "bg_input": "#111317",
        "bg_hover": "#262b34",
        "bg_btn": "#252a32",
        "bg_btn_active": "#303642",
        "bg_selected": "#264373",
        "bg_disabled": "#2b3a55",
        "border": "#2b303a",
        "fg_main": "#e6edf3",
        "fg_heading": "#f0f6fc",
        "fg_sub": "#9aa4b2",
        "fg_disabled": "#656d76",
        "accent": "#4f8cff",
        "accent_hover": "#699eff",
        "accent_active": "#3b76e8",
        "canvas_bg": "#111317",
    }


def apply_native_window_theme(root: tk.Misc, mode: str) -> None:
    """Ask Windows to render the native title bar in the active theme."""
    if sys.platform != "win32":
        return
    try:
        root.after(100, _set_native_window_theme, root, mode)
    except tk.TclError:
        pass


def _set_native_window_theme(root: tk.Misc, mode: str) -> None:
    """Set DWM's dark-title-bar attribute on Tk's outer Windows window."""
    try:
        if not root.winfo_exists():
            return
        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        hwnd = user32.GetParent(ctypes.c_void_p(root.winfo_id()))
        hwnd = hwnd or ctypes.c_void_p(root.winfo_id())
        dark = ctypes.c_int(1 if mode == "dark" else 0)
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        # Attribute 20 is supported on current Windows; 19 covers older builds.
        for attribute in (20, 19):
            result = dwmapi.DwmSetWindowAttribute(
                hwnd,
                attribute,
                ctypes.byref(dark),
                ctypes.sizeof(dark),
            )
            if result == 0:
                break
    except (AttributeError, OSError, tk.TclError):
        pass


def center_toplevel_on_parent(parent: tk.Misc, window: tk.Toplevel) -> None:
    """Center a child window on its parent's display and keep it on-screen."""
    try:
        window.update_idletasks()
        if sys.platform == "win32":
            from ctypes import wintypes

            class MonitorInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetParent.restype = ctypes.c_void_p
            user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(MonitorInfo),
            ]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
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

            parent_hwnd = user32.GetParent(ctypes.c_void_p(parent.winfo_id()))
            parent_hwnd = parent_hwnd or ctypes.c_void_p(parent.winfo_id())
            window_hwnd = user32.GetParent(ctypes.c_void_p(window.winfo_id()))
            window_hwnd = window_hwnd or ctypes.c_void_p(window.winfo_id())
            monitor = user32.MonitorFromWindow(parent_hwnd, 2)
            if monitor:
                monitor_info = MonitorInfo()
                monitor_info.cbSize = ctypes.sizeof(MonitorInfo)
                parent_rect = wintypes.RECT()
                window_rect = wintypes.RECT()
                if (
                    user32.GetMonitorInfoW(monitor, ctypes.byref(monitor_info))
                    and user32.GetWindowRect(parent_hwnd, ctypes.byref(parent_rect))
                    and user32.GetWindowRect(window_hwnd, ctypes.byref(window_rect))
                ):
                    work = monitor_info.rcWork
                    parent_width = parent_rect.right - parent_rect.left
                    parent_height = parent_rect.bottom - parent_rect.top
                    window_width = window_rect.right - window_rect.left
                    window_height = window_rect.bottom - window_rect.top
                    max_x = max(work.left, work.right - window_width)
                    max_y = max(work.top, work.bottom - window_height)
                    x = min(
                        max(parent_rect.left + (parent_width - window_width) // 2, work.left),
                        max_x,
                    )
                    y = min(
                        max(parent_rect.top + (parent_height - window_height) // 2, work.top),
                        max_y,
                    )
                    user32.SetWindowPos(
                        window_hwnd, None, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010
                    )
                    return

        x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_width()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_height()) // 2
        window.geometry(f"+{max(0, x)}+{max(0, y)}")
    except (AttributeError, OSError, ctypes.ArgumentError, tk.TclError):
        pass


def apply_ttk_theme(root: tk.Tk, mode: str) -> dict[str, str]:
    """ルートウィンドウと ttk スタイルにテーマを適用し、パレット辞書を返す。"""
    pal = get_theme_palette(mode)
    root.configure(bg=pal["bg_app"])
    apply_native_window_theme(root, mode)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(
        ".",
        background=pal["bg_card"],
        foreground=pal["fg_main"],
        font=("Yu Gothic UI", 9),
    )
    style.configure("TFrame", background=pal["bg_card"])
    style.configure("TopBar.TFrame", background=pal["bg_app"])
    style.configure("MenuBar.TFrame", background=pal["bg_app"])
    # A flat menu heading without the dropdown indicator or button border.
    style.layout("MenuBar.TMenubutton", [
        ("Menubutton.padding", {
            "sticky": "nswe",
            "children": [("Menubutton.label", {"sticky": "nswe"})],
        }),
    ])
    style.configure(
        "MenuBar.TMenubutton",
        background=pal["bg_app"],
        foreground=pal["fg_main"],
        font="TkMenuFont",
        padding=(7, 2),
        anchor="center",
    )
    style.map(
        "MenuBar.TMenubutton",
        background=[
            ("pressed", pal["bg_btn_active"]),
            ("active", pal["bg_hover"]),
        ],
        foreground=[("disabled", pal["fg_disabled"])],
    )
    style.configure("TLabel", background=pal["bg_card"], foreground=pal["fg_main"])
    style.configure(
        "TopBar.TLabel",
        background=pal["bg_app"],
        foreground=pal["fg_sub"],
        font=("Yu Gothic UI", 9),
    )
    style.configure(
        "Muted.TLabel",
        background=pal["bg_card"],
        foreground=pal["fg_sub"],
        font=("Yu Gothic UI", 8),
    )

    style.configure(
        "TLabelframe",
        background=pal["bg_card"],
        foreground=pal["fg_main"],
        bordercolor=pal["border"],
        lightcolor=pal["border"],
        darkcolor=pal["border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "TLabelframe.Label",
        background=pal["bg_card"],
        foreground=pal["fg_heading"],
        font=("Yu Gothic UI", 10, "bold"),
    )

    style.configure(
        "TButton",
        background=pal["bg_btn"],
        foreground=pal["fg_main"],
        bordercolor=pal["border"],
        lightcolor=pal["bg_btn_active"],
        darkcolor=pal["bg_btn"],
        padding=(10, 5),
        relief="flat",
    )
    style.map(
        "TButton",
        background=[
            ("active", pal["bg_btn_active"]),
            ("disabled", pal["bg_card"]),
        ],
        foreground=[("disabled", pal["fg_disabled"])],
    )

    style.configure(
        "Accent.TButton",
        background=pal["accent"],
        foreground="#ffffff",
        bordercolor=pal["accent"],
        lightcolor=pal["accent_hover"],
        darkcolor=pal["accent_active"],
        padding=(12, 5),
        relief="flat",
        font=("Yu Gothic UI", 9, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[
            ("active", pal["accent_hover"]),
            ("pressed", pal["accent_active"]),
            ("disabled", pal["bg_disabled"]),
        ],
        foreground=[("disabled", "#ffffff")],
    )

    style.configure(
        "TEntry",
        fieldbackground=pal["bg_input"],
        foreground=pal["fg_main"],
        insertcolor=pal["fg_main"],
        bordercolor=pal["border"],
        lightcolor=pal["border"],
        darkcolor=pal["border"],
        padding=(6, 4),
    )
    style.map("TEntry", bordercolor=[("focus", pal["accent"])])

    style.configure(
        "TSpinbox",
        background=pal["bg_btn"],
        foreground=pal["fg_main"],
        fieldbackground=pal["bg_input"],
        bordercolor=pal["border"],
        arrowcolor=pal["fg_main"],
        insertcolor=pal["fg_main"],
        lightcolor=pal["border"],
        darkcolor=pal["bg_btn"],
        padding=(4, 3),
    )
    style.map(
        "TSpinbox",
        fieldbackground=[("disabled", pal["bg_card"])],
        foreground=[("disabled", pal["fg_disabled"])],
        arrowcolor=[("disabled", pal["fg_disabled"]), ("pressed", pal["accent"])],
        bordercolor=[("focus", pal["accent"])],
    )

    style.configure(
        "TScale",
        background=pal["bg_card"],
        troughcolor=pal["bg_input"],
        bordercolor=pal["border"],
        lightcolor=pal["bg_card"],
        darkcolor=pal["bg_btn"],
    )
    style.map("TScale", background=[("disabled", pal["bg_card"])])
    style.configure(
        "TagRatio.Horizontal.TScale",
        background=pal["bg_card"],
        troughcolor=pal["bg_hover"],
        bordercolor=pal["accent"],
        lightcolor=pal["accent_hover"],
        darkcolor=pal["accent_active"],
        sliderthickness=18,
    )
    style.map(
        "TagRatio.Horizontal.TScale",
        background=[("active", pal["accent_hover"]), ("disabled", pal["bg_card"])],
    )

    style.configure(
        "TCombobox",
        fieldbackground=pal["bg_input"],
        foreground=pal["fg_main"],
        selectbackground=pal["accent"],
        selectforeground="#ffffff",
        background=pal["bg_btn"],
        bordercolor=pal["border"],
        arrowcolor=pal["fg_main"],
        padding=(4, 3),
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("readonly", pal["bg_input"]),
            ("disabled", pal["bg_card"]),
        ],
        foreground=[
            ("readonly", pal["fg_main"]),
            ("disabled", pal["fg_disabled"]),
        ],
        background=[("active", pal["bg_btn_active"]), ("readonly", pal["bg_btn"])],
        arrowcolor=[("disabled", pal["fg_disabled"])],
        bordercolor=[("focus", pal["accent"])],
    )

    style.configure(
        "TopBar.TCombobox",
        fieldbackground=pal["bg_app"],
        foreground=pal["fg_main"],
        selectbackground=pal["accent"],
        selectforeground="#ffffff",
        background=pal["bg_app"],
        bordercolor=pal["border"],
        arrowcolor=pal["fg_main"],
        padding=(4, 3),
    )
    style.map(
        "TopBar.TCombobox",
        fieldbackground=[
            ("readonly", pal["bg_app"]),
            ("disabled", pal["bg_app"]),
        ],
        foreground=[("disabled", pal["fg_disabled"])],
        background=[
            ("active", pal["bg_hover"]),
            ("readonly", pal["bg_app"]),
        ],
        arrowcolor=[("disabled", pal["fg_disabled"])],
        bordercolor=[("focus", pal["accent"])],
    )

    style.configure(
        "TCheckbutton",
        background=pal["bg_card"],
        foreground=pal["fg_main"],
    )
    style.map("TCheckbutton", background=[("active", pal["bg_card"])])

    style.configure(
        "TPanedwindow",
        background=pal["bg_app"],
        sashrelief="flat",
        sashwidth=6,
    )

    style.configure(
        "Treeview",
        background=pal["bg_input"],
        foreground=pal["fg_main"],
        fieldbackground=pal["bg_input"],
        bordercolor=pal["border"],
        rowheight=24,
    )
    style.configure(
        "Treeview.Heading",
        background=pal["bg_btn"],
        foreground=pal["fg_heading"],
        bordercolor=pal["border"],
        relief="flat",
        font=("Yu Gothic UI", 9, "bold"),
    )
    style.map(
        "Treeview",
        background=[("selected", pal["bg_selected"])],
        foreground=[
            ("selected", pal["fg_heading"] if mode == "light" else "#ffffff")
        ],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", pal["bg_hover"])],
        foreground=[("active", pal["fg_heading"])],
    )

    style.configure(
        "Horizontal.TProgressbar",
        troughcolor=pal["bg_input"],
        background=pal["accent"],
        bordercolor=pal["border"],
        lightcolor=pal["accent_hover"],
        darkcolor=pal["accent_active"],
        thickness=8,
    )

    style.configure(
        "Vertical.TScrollbar",
        background=pal["bg_btn"],
        troughcolor=pal["bg_input"],
        bordercolor=pal["bg_input"],
        arrowcolor=pal["fg_sub"],
        relief="flat",
    )
    style.map("Vertical.TScrollbar", background=[("active", pal["bg_btn_active"])])

    return pal


class ThemeWatcher:
    """OSテーマの変化を定期監視し、変化時にコールバックへ (mode, palette) を渡す。"""

    def __init__(self, root: tk.Misc, on_change, interval_ms: int = 1500) -> None:
        """Describe the purpose of this function."""
        self.root = root
        self.on_change = on_change
        self.interval_ms = interval_ms
        self._timer: str | None = None
        self._last_mode: str | None = None

    def start(self, initial_apply: bool = True) -> None:
        """Describe the purpose of this function."""
        mode = detect_os_theme()
        self._last_mode = mode
        if initial_apply and self.on_change is not None:
            self.on_change(mode, get_theme_palette(mode))
        self._schedule()

    def _schedule(self) -> None:
        """Describe the purpose of this function."""
        self.stop()
        try:
            if self.root.winfo_exists():
                self._timer = self.root.after(self.interval_ms, self._poll)
        except tk.TclError:
            self._timer = None

    def _poll(self) -> None:
        """Describe the purpose of this function."""
        self._timer = None
        try:
            if not self.root.winfo_exists():
                return
            mode = detect_os_theme()
            if mode != self._last_mode:
                self._last_mode = mode
                if self.on_change is not None:
                    self.on_change(mode, get_theme_palette(mode))
            self._schedule()
        except tk.TclError:
            pass

    def stop(self) -> None:
        """Describe the purpose of this function."""
        if self._timer is not None:
            try:
                self.root.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
