# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Qt palette and shared controls, following the OS color scheme."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette


def apply_theme(app):
    dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    if dark:
        bg, card, fg, muted, border, accent, hover = (
            "#151920", "#202632", "#edf2fb", "#a7b4c9", "#384354", "#375ec5", "#303c51")
    else:
        bg, card, fg, muted, border, accent, hover = (
            "#f0f3f8", "#ffffff", "#182439", "#53647b", "#ccd5e2", "#245ac8", "#e5edfb")
    link = "#91bcff" if dark else accent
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
        QLabel[heading="true"] {{ font-weight: 600; font-size: 17px; }}
        QSplitter::handle {{ background: {bg}; }}
        QProgressBar {{ border: none; background: {border}; border-radius: 3px; }}
        QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
    """)
