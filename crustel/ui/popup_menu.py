# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Popup appearance shared by the library and its embedded tools."""
from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRegion
from PySide6.QtWidgets import QApplication, QMenu


def colors(dark):
    palette = QApplication.palette()
    bg = palette.window().color()
    surface = palette.base().color()
    accent = palette.link().color()
    highlight = palette.highlight().color()
    weight = 0.18 if dark else 0.10
    hover = QColor.fromRgbF(surface.redF() * (1-weight) + highlight.redF()*weight,
                            surface.greenF() * (1-weight) + highlight.greenF()*weight,
                            surface.blueF() * (1-weight) + highlight.blueF()*weight)
    return tuple(color.name() for color in (bg, surface, palette.mid().color(),
                                            palette.windowText().color(), hover, accent))


SHADOW = 10


def menu_style(dark, compact, selector="QMenu", translucent=False):
    _, surface, line, fg, hover, accent = colors(dark)
    if translucent:
        surface = line = "transparent"
    return f"""
    {selector} {{background:{surface}; color:{fg}; border:1px solid {line}; border-radius:7px;
        padding:{6 + (SHADOW if translucent else 0)}px;}}
    {selector}::item {{padding:{5 if compact else 9}px 24px {5 if compact else 9}px 12px;
        margin:1px 0; border-radius:5px;}}
    {selector}::item:checked {{color:{accent}; font-weight:600;}}
    {selector}::item:selected {{background:{hover}; color:{accent};}}
    {selector}::item:disabled {{color:#888fa5;}}
    {selector}::separator {{height:1px; margin:5px 8px; background:{line};}}
    """


class RoundedCorners(QObject):
    def eventFilter(self, menu, event):
        if menu.testAttribute(Qt.WA_TranslucentBackground):
            if event.type() == QEvent.Paint:
                self.paint_panel(menu)
        elif event.type() in (QEvent.Show, QEvent.Resize):
            path = QPainterPath()
            path.addRoundedRect(QRectF(menu.rect()), 7, 7)
            menu.setMask(QRegion(path.toFillPolygon().toPolygon()))
        return False

    @staticmethod
    def paint_panel(menu):
        dark = QApplication.palette().window().color().lightness() < 128
        _, surface, line, *_ = colors(dark)
        rect = QRectF(menu.rect()).adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)
        with QPainter(menu) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            for spread in range(8, 0, -1):
                painter.setBrush(QColor(6, 10, 26, (9 - spread) * (3 if dark else 1)))
                shadow = rect.adjusted(-spread, -spread, spread, spread).translated(0, 2)
                painter.drawRoundedRect(shadow, 7 + spread, 7 + spread)
            painter.setPen(QColor(line))
            painter.setBrush(QColor(surface))
            painter.drawRoundedRect(rect, 7, 7)


def style_menu(menu, library):
    # The file, theme and help menus are also used by the professional menu bar.
    corners = getattr(menu, "_corners", None)
    if library is None:
        if corners:
            menu.removeEventFilter(corners)
            corners.deleteLater()
            menu._corners = None
            menu.clearMask()
            menu.setStyleSheet("")
        return menu
    if not corners:
        menu._corners = RoundedCorners(menu)
        menu.installEventFilter(menu._corners)
    dark = QApplication.palette().window().color().lightness() < 128
    menu.setStyleSheet(menu_style(dark, library.compact, translucent=menu.testAttribute(Qt.WA_TranslucentBackground)))
    return menu


def submenu(parent, title):
    menu = parent.addMenu(title)
    if getattr(parent, "_corners", None):
        round_popup(menu)
    return menu


def round_popup(menu):
    menu.setWindowFlag(Qt.FramelessWindowHint)
    menu.setWindowFlag(Qt.NoDropShadowWindowHint)
    menu.setAttribute(Qt.WA_TranslucentBackground)
    menu._corners = RoundedCorners(menu)
    menu.installEventFilter(menu._corners)


def popup_menu(parent, menu=None):
    if menu is None:
        menu = QMenu(parent)
    window = parent.window()
    library = window if window.objectName() == "library" else None
    if getattr(window, "home_enabled", False):
        library = window.library
    if library is not None:
        round_popup(menu)
        style_menu(menu, library)
    return menu
