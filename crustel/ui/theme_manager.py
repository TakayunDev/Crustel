# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Qt palette and shared controls, with system and fox color schemes."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap


# Window, surface, text, secondary text, border, accent, hover, link.
PALETTES = {
    "dark": ("#202632", "#151920", "#edf2fb", "#a7b4c9", "#384354", "#375ec5", "#303c51", "#91bcff"),
    "light": ("#ffffff", "#f0f3f8", "#182439", "#53647b", "#ccd5e2", "#245ac8", "#e5edfb", "#245ac8"),
    "pink": ("#f2f5fc", "#fefafc", "#443f40", "#665e60", "#dedce0", "#477e62", "#e8f3ec", "#695451"),
    "arctic": ("#e3f4ff", "#d9efff", "#0e3449", "#416880", "#91c6e8", "#006c91", "#acdfff", "#006088"),
    "bond": ("#202124", "#101113", "#fff5df", "#cdbfa7", "#574d39", "#88621f", "#403625", "#f6ce83"),
    "nine": ("#ffffff", "#fdfbfa", "#302326", "#70595c", "#dfcfcd", "#c21f30", "#ffe4e5", "#ac1426"),
    "snow": ("#ffffff", "#f3f2fc", "#292940", "#615e80", "#d4d2ec", "#6656a4", "#e4dffc", "#5a4a9a"),
    "cosmic": ("#1d1e42", "#0e1029", "#f1efff", "#bcb9e4", "#45467b", "#7550cf", "#35346a", "#78e4f7"),
}


def window_border_color(theme, active):
    dark = QColor(PALETTES.get(theme, PALETTES["light"])[0]).lightness() < 128
    if dark:
        return QColor("#414551" if active else "#383b45")
    return QColor("#c9ccd6" if active else "#d5d7df")


def apply_window_frame(widget, theme):
    """Use the system shadow and keep borders out of maximized workspaces."""
    if QGuiApplication.platformName() != "windows":
        return
    from ctypes import byref, c_int, c_uint32, c_void_p, sizeof, windll

    hwnd = c_void_p(int(widget.winId()))
    custom = bool(widget.windowFlags() & Qt.FramelessWindowHint)
    expanded = widget.isMaximized() or widget.isFullScreen()
    # Extend one physical pixel for DWM's shadow on custom title bars.
    inset = int(custom and not expanded)
    margins = (c_int * 4)(inset, inset, inset, inset)
    windll.dwmapi.DwmExtendFrameIntoClientArea(hwnd, byref(margins))
    if sys.getwindowsversion().build < 22000:
        return
    apply_window_corners(widget)
    # The native widget palette can still hold the OS colors during startup.
    _, card, fg, *_ = PALETTES.get(theme, PALETTES["light"])
    border = window_border_color(theme, widget.isActiveWindow())
    for attribute, name in (
        (34, border),  # DWMWA_BORDER_COLOR
        (35, card),    # DWMWA_CAPTION_COLOR
        (36, fg),      # DWMWA_TEXT_COLOR
    ):
        color = QColor(name)
        # Windows COLORREF stores red in the least significant byte.
        value = c_uint32(color.red() | color.green() << 8 | color.blue() << 16)
        if attribute == 34 and expanded:
            value.value = 0xfffffffe  # DWMWA_COLOR_NONE
        result = windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, byref(value), sizeof(value))
        if attribute == 34:
            # Keep the outline and the rounded clipping edge in the same compositor.
            widget._native_border = result == 0


def apply_window_corners(widget):
    """Let Windows handle normal, snapped and maximized corner shapes."""
    if QGuiApplication.platformName() != "windows" or sys.getwindowsversion().build < 22000:
        return False
    from ctypes import byref, c_int, c_void_p, sizeof, windll

    dwmwa_window_corner_preference = 33
    round_corners = c_int(1 if widget.isMaximized() or widget.isFullScreen() else 2)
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
    # Keep the controls distinct from the surrounding panel and its content.
    light = QColor(card).lightness() > 127
    if theme == "pink":
        panel, content = "#fff8fb", "#fdf3f7"
    else:
        panel = QColor(card).darker(103 if light else 115).name()
        content = QColor(card).darker(106 if light else 135).name()
    button_bg = {"pink": "#eee9e6", "arctic": "#c3e6ff"}.get(theme, card)
    button_disabled = "#f1f1f3" if theme == "pink" else bg
    tool_bg = button_bg if theme == "pink" else "transparent"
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
    assets = (Path(__file__).resolve().parents[2] / "assets").as_posix()
    arrow = "dark" if light else "light"
    app.setStyleSheet(f"""
        QWidget {{ font-size: 13px; }}
        QMenuBar, QMenu {{ background: {card}; }}
        QMenuBar::item, QMenu::item {{ padding: 6px 12px; }}
        QMenu::item:selected, QMenuBar::item:selected {{ background: {hover}; }}
        QGroupBox {{ background: {panel}; border: 1px solid {border}; border-radius: 9px;
                     padding: 30px 9px 9px; font-weight: 600; }}
        QGroupBox::title {{ subcontrol-origin: padding; left: 12px; top: 8px; }}
        QLineEdit, QComboBox, QAbstractSpinBox, QPushButton, QTextEdit, QPlainTextEdit {{
            background: {card}; border: 1px solid {border}; border-radius: 5px; padding: 5px 8px;
        }}
        QPushButton {{ background: {button_bg}; }}
        QPushButton:hover, QComboBox:hover {{ background: {hover}; }}
        QComboBox:enabled, QAbstractSpinBox:enabled {{ color: {fg}; }}
        QComboBox, QAbstractSpinBox {{ padding-right: 24px; }}
        QComboBox::drop-down, QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            subcontrol-origin: padding; width: 21px; border: none; background: transparent;
        }}
        QComboBox::drop-down {{ subcontrol-position: center right; }}
        QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 4px; }}
        QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 4px; }}
        QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {hover}; }}
        QComboBox::down-arrow, QAbstractSpinBox::down-arrow {{
            image: url("{assets}/chevron-down-{arrow}.svg"); width: 12px; height: 8px;
        }}
        QAbstractSpinBox::up-arrow {{
            image: url("{assets}/chevron-up-{arrow}.svg"); width: 12px; height: 8px;
        }}
        QPushButton[primary="true"], QPushButton:checked {{
            color: white; background: {accent}; border-color: {accent}; font-weight: 600;
        }}
        QPushButton:disabled {{ background: {button_disabled}; color: {muted}; border-color: {border}; }}
        ShelfButton:checked {{ background: {accent}; border-color: {accent}; color: white; }}
        QPushButton#windowButton {{ padding: 0; border-color: transparent; background: {tool_bg}; }}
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
        QPushButton#analysisSection {{
            background: transparent; border: none; color: {link}; font-weight: 600;
            text-align: left; padding: 0 6px;
        }}
        QPushButton#analysisSection:hover, QPushButton#analysisSection:focus {{ background: {hover}; }}
        QPushButton#logDisclosure {{
            background: {tool_bg}; color: {muted}; border: none;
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
        QListView, QTreeView {{ border: none; border-radius: 6px; background: {content}; }}
        QGraphicsView, QPlainTextEdit {{ background: {content}; }}
        QListView::item, QTreeView::item {{ padding: 4px; border-radius: 5px; }}
        QListView::item:hover, QTreeView::item:hover {{ background: {hover}; }}
        QListView::item:selected, QTreeView::item:selected {{ background: {accent}; color: white; }}
        QComboBox QAbstractItemView {{
            background: {card}; color: {fg}; border: 1px solid {border};
            selection-background-color: {accent}; selection-color: white;
        }}
        QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected {{
            background: {accent}; color: white;
        }}
        QLabel[muted="true"] {{ color: {muted}; }}
        QWidget#imageDetails {{ background: {content}; border-radius: 8px; }}
        QLabel#similarityPreview {{
            background: {card}; border: 1px solid {border}; border-radius: 6px;
        }}
        QLabel#similarityPreview QLabel {{ color: {fg}; background: transparent; }}
        QTextBrowser#imageTags {{ background: transparent; border: none; padding: 0; }}
        QPushButton#tagMore {{
            padding: 1px 8px; color: {fg}; background: {button_bg}; border: 1px solid {border};
            border-radius: 5px; font-size: 12px; font-weight: 600;
        }}
        QPushButton#tagMore:hover, QPushButton#tagMore:focus {{
            background: {hover}; border-color: {link};
        }}
        QPushButton#tagMore:pressed {{ background: {border}; }}
        QLabel#crumbCount {{ background: {bg}; border-radius: 8px; padding: 2px 7px; }}
        QPushButton#helpIcon {{
            color: {muted}; border: 1px solid {muted}; border-radius: 12px; padding: 0;
            font-size: 12px; font-weight: 600;
        }}
        QPushButton#helpIcon:hover, QPushButton#helpIcon:focus {{ background: {hover}; color: {link}; border-color: {link}; }}
        QLabel#levelToast {{
            background: {card}; color: {fg}; border: 2px solid {link};
            border-radius: 10px; padding: 12px 18px 19px;
        }}
        QLabel[heading="true"] {{ font-weight: 600; font-size: 17px; }}
        QSplitter::handle {{ background: {bg}; }}
        QSplitter#faceSplitter::handle:enabled {{ background: {muted}; margin: 2px 35px; border-radius: 2px; }}
        QSplitter#faceSplitter::handle:hover {{ background: {accent}; }}
        QScrollBar {{ background: transparent; border: none; margin: 0; }}
        QScrollBar:vertical {{ width: 14px; }}
        QScrollBar:horizontal {{ height: 14px; }}
        QScrollBar::handle {{ background: {muted}; border-radius: 4px; }}
        QScrollBar::handle:vertical {{ margin: 2px 3px; min-height: 26px; }}
        QScrollBar::handle:horizontal {{ margin: 3px 2px; min-width: 26px; }}
        QScrollBar::handle:hover {{ background: {link}; }}
        QScrollBar::handle:pressed {{ background: {accent}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; background: transparent; }}
        QScrollBar::add-page, QScrollBar::sub-page, QAbstractScrollArea::corner {{
            background: transparent;
        }}
        QProgressBar {{ border: none; background: {border}; border-radius: 3px; }}
        QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
    """)
