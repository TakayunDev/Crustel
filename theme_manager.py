# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Qt palette and shared controls, with system and fox color schemes."""
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap


# Window, surface, text, secondary text, border, accent, hover, link.
PALETTES = {
    "dark": ("#151920", "#202632", "#edf2fb", "#a7b4c9", "#384354", "#375ec5", "#303c51", "#91bcff"),
    "light": ("#f0f3f8", "#ffffff", "#182439", "#53647b", "#ccd5e2", "#245ac8", "#e5edfb", "#245ac8"),
    "pink": ("#ffe7ef", "#fff9fb", "#491c37", "#86506b", "#edb5cc", "#bc2868", "#ffd1e4", "#ac205a"),
    "arctic": ("#dff4fb", "#f7fdff", "#0e3449", "#416880", "#a4d7e7", "#006c91", "#c0eafa", "#006088"),
    "bond": ("#101113", "#202124", "#fff5df", "#cdbfa7", "#574d39", "#88621f", "#403625", "#f6ce83"),
    "nine": ("#210e15", "#35151d", "#fff2d7", "#e0b3a1", "#794134", "#b72e24", "#60272a", "#ffbe59"),
    "snow": ("#f3f2fc", "#ffffff", "#292940", "#615e80", "#d4d2ec", "#6656a4", "#e4dffc", "#5a4a9a"),
    "cosmic": ("#0e1029", "#1d1e42", "#f1efff", "#bcb9e4", "#45467b", "#7550cf", "#35346a", "#78e4f7"),
}


def apply_window_corners(widget):
    """Let Windows handle normal, snapped and maximized corner shapes."""
    if QGuiApplication.platformName() != "windows" or sys.getwindowsversion().build < 22000:
        return False
    from ctypes import byref, c_int, c_void_p, sizeof, windll

    dwmwa_window_corner_preference = 33
    round_corners = c_int(2)  # DWMWCP_ROUND
    result = windll.dwmapi.DwmSetWindowAttribute(
        c_void_p(int(widget.winId())), dwmwa_window_corner_preference,
        byref(round_corners), sizeof(round_corners))
    return result == 0


def windows_caption_colors(dark, active):
    background = QColor("#202020" if dark else "#ffffff")
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
                if winreg.QueryValueEx(key, "ColorPrevalence")[0]:
                    name = "AccentColor" if active else "AccentColorInactive"
                    value = winreg.QueryValueEx(key, name)[0]
                    # DWM stores the red channel in the low byte.
                    background = QColor(value & 255, (value >> 8) & 255, (value >> 16) & 255)
        except OSError:
            pass  # Inactive accent and other personalization values are optional.
    channels = (background.redF(), background.greenF(), background.blueF())
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    luminance = sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
    foreground = QColor("white" if luminance < .179 else "black")
    if not active:
        foreground.setAlpha(160)
    return background, foreground


def theme_icon(theme):
    colors = PALETTES.get(theme, PALETTES["light"])
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        for x, color in zip((0, 5, 10), (colors[0], colors[5], colors[7] if theme != "system" else "#151920")):
            painter.fillRect(x, 2, 5, 12, QColor(color))
    return QIcon(pixmap)


def apply_theme(app, theme="system"):
    system = "dark" if app.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"
    bg, card, fg, muted, border, accent, hover, link = PALETTES.get(theme, PALETTES[system])
    pal = QPalette()
    for role, color in {
        "Window": bg, "WindowText": fg, "Base": card, "AlternateBase": bg,
        "Text": fg, "Button": card, "ButtonText": fg, "Highlight": accent,
        "HighlightedText": "#ffffff", "Link": link,
        "ToolTipBase": card, "ToolTipText": fg, "PlaceholderText": muted,
        "Light": border, "Mid": border, "Dark": border,
    }.items():
        pal.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    for role in (QPalette.ButtonText, QPalette.WindowText, QPalette.Text):
        pal.setColor(QPalette.Disabled, role, QColor(muted))
    app.setPalette(pal)
    app.setStyleSheet(f"""
        QWidget {{ font-size: 13px; }}
        QMenuBar, QMenu {{ background: {card}; }}
        QMenuBar::item, QMenu::item {{ padding: 6px 12px; }}
        QMenu::item:selected, QMenuBar::item:selected {{ background: {hover}; }}
        QGroupBox {{ background: {card}; border: 1px solid {border}; border-radius: 9px;
                     padding: 30px 9px 9px; font-weight: 600; }}
        QGroupBox::title {{ subcontrol-origin: padding; left: 12px; top: 8px; }}
        QLineEdit, QComboBox, QAbstractSpinBox, QPushButton, QTextEdit, QPlainTextEdit {{
            background: {card}; border: 1px solid {border}; border-radius: 5px; padding: 5px 8px;
        }}
        QPushButton:hover, QComboBox:hover {{ background: {hover}; }}
        QPushButton[primary="true"], QPushButton:checked {{
            color: white; background: {accent}; border-color: {accent}; font-weight: 600;
        }}
        QPushButton:disabled {{ background: {bg}; color: {muted}; border-color: {border}; }}
        QPushButton#windowButton {{ padding: 0; border-color: transparent; background: transparent; }}
        QPushButton#windowButton:hover, QPushButton#windowButton:focus {{ background: {hover}; }}
        QPushButton#captionButton, QPushButton#captionClose {{
            padding: 0; border: none; border-radius: 0; background: transparent;
        }}
        QPushButton#captionButton:hover, QPushButton#captionButton:focus {{ background: rgba(128,128,128,45); }}
        QPushButton#captionButton:pressed {{ background: rgba(128,128,128,80); }}
        QPushButton#captionClose:hover {{ background: #c42b1c; color: white; }}
        QPushButton#captionClose:pressed {{ background: #a52216; color: white; }}
        QPushButton#logButton, QPushButton#stopButton {{
            padding: 3px 7px; font-size: 12px; border-radius: 4px;
        }}
        QPushButton#logButton:!checked {{ color: {link}; border-color: {link}; }}
        QPushButton#logDisclosure {{
            background: transparent; color: {muted}; border: none;
            padding: 1px 8px; font-size: 11px; font-weight: 400;
        }}
        QPushButton#logDisclosure:checked {{ color: {link}; }}
        QPushButton#logDisclosure:hover, QPushButton#logDisclosure:focus {{
            background: {hover}; color: {link};
        }}
        QPushButton#stopButton:enabled {{
            background: #bd3040; color: white; border-color: #bd3040; font-weight: 600;
        }}
        QPushButton#stopButton:hover:enabled {{ background: #a22032; }}
        QListView, QTreeView {{ border: none; border-radius: 6px; background: {bg}; }}
        QListView::item, QTreeView::item {{ padding: 4px; border-radius: 5px; }}
        QListView::item:hover, QTreeView::item:hover {{ background: {hover}; }}
        QListView::item:selected, QTreeView::item:selected {{ background: {accent}; color: white; }}
        QLabel[muted="true"] {{ color: {muted}; }}
        QWidget#imageDetails {{ background: {bg}; border-radius: 8px; }}
        QTextBrowser#imageTags {{ background: transparent; border: none; padding: 0; }}
        QPushButton#tagMore {{
            padding: 1px 8px; color: {fg}; background: {card}; border: 1px solid {border};
            border-radius: 5px; font-size: 12px; font-weight: 600;
        }}
        QPushButton#tagMore:hover, QPushButton#tagMore:focus {{
            background: {hover}; border-color: {link};
        }}
        QPushButton#tagMore:pressed {{ background: {border}; }}
        QLabel#crumbCount {{ background: {bg}; border-radius: 8px; padding: 2px 7px; }}
        QLabel#helpIcon {{
            color: {muted}; border: 1px solid {muted}; border-radius: 9px;
            font-size: 12px; font-weight: 600;
        }}
        QLabel#helpIcon:hover {{ background: {hover}; color: {link}; border-color: {link}; }}
        QLabel#levelToast {{
            background: {card}; color: {fg}; border: 2px solid {link};
            border-radius: 10px; padding: 12px 18px 19px;
        }}
        QLabel[heading="true"] {{ font-weight: 600; font-size: 17px; }}
        QSplitter::handle {{ background: {bg}; }}
        QProgressBar {{ border: none; background: {border}; border-radius: 3px; }}
        QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
    """)
