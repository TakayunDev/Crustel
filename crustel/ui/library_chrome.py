# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Tab strip and resize handles for the library window."""
import sys

from PySide6.QtCore import QRectF, Qt, QEvent, QMargins, QRect, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget, QHBoxLayout, QSizePolicy

from crustel.core.i18n_manager import t
from crustel.ui.analysis_panes import CaptionButton
from crustel.ui.qt_support import button, label


class SnapWindow:
    """Keep the native sizing style required by Windows Snap with a custom title bar."""

    def frame_theme(self):
        return getattr(self, "_frame_theme", None) or self.host._frame_theme

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() in (QEvent.ActivationChange, QEvent.WindowStateChange)
                and self.isWindow() and self.isVisible() and not self.isMinimized()):
            from crustel.ui.theme_manager import apply_window_frame
            apply_window_frame(self, self.frame_theme())

    def enable_snap(self):
        if QGuiApplication.platformName() != "windows" or not self.windowFlags() & Qt.FramelessWindowHint:
            return
        from ctypes import windll, wintypes
        hwnd = wintypes.HWND(int(self.winId()))
        user = windll.user32
        GWL_STYLE, WS_THICKFRAME, WS_MAXIMIZEBOX = -16, 0x40000, 0x10000
        style = user.GetWindowLongW(hwnd, GWL_STYLE)
        resizable = style | WS_THICKFRAME | WS_MAXIMIZEBOX
        if style != resizable:
            user.SetWindowLongW(hwnd, GWL_STYLE, resizable)
            self.refresh_native_frame()

    def refresh_native_frame(self):
        from ctypes import windll, wintypes
        # SWP_FRAMECHANGED without moving, resizing, activating or changing Z order.
        windll.user32.SetWindowPos(wintypes.HWND(int(self.winId())), None, 0, 0, 0, 0, 0x37)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            from ctypes.wintypes import MSG
            msg = MSG.from_address(int(message))
            custom = self.windowFlags() & Qt.FramelessWindowHint
            if custom and msg.message == 0x0083 and msg.wParam:  # WM_NCCALCSIZE
                return True, 0
            if msg.message == 0x0084 and not custom and not self.isMaximized() and not self.isFullScreen():
                # Extend native resize handles a few pixels inside the client
                # area. Leave the system caption and its controls to Windows.
                from ctypes import windll, wintypes, byref, c_short
                point = wintypes.POINT(c_short(msg.lParam).value, c_short(msg.lParam >> 16).value)
                if windll.user32.ScreenToClient(wintypes.HWND(msg.hWnd), byref(point)):
                    scale = self.devicePixelRatioF()
                    x, y = point.x / scale, point.y / scale
                    if 0 <= x < self.width() and 0 <= y < self.height():
                        left, right = x < 4, x >= self.width() - 4
                        if y < 4:
                            return True, 13 if left else 14 if right else 12
                        if y >= self.height() - 4:
                            return True, 16 if left else 17 if right else 15
                        if left or right:
                            return True, 10 if left else 11
        return super().nativeEvent(event_type, message)


class TitleStrip(QWidget):
    def __init__(self, owner, tabs, add):
        super().__init__()
        self.owner = owner
        self.setFixedHeight(42)
        self.setObjectName("titleStrip")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 2, 0)
        layout.setSpacing(2)
        mark = label()
        mark.setPixmap(owner.windowIcon().pixmap(24, 24))
        layout.addWidget(mark)
        logo = label("Crustel")
        logo.setStyleSheet("font-size:17px; font-weight:700; padding:0 16px 0 6px;")
        layout.addWidget(logo)
        tabs.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        layout.addWidget(tabs)
        plus = button("＋", add)
        plus.setFixedSize(34, 34)
        plus.setToolTip("Ctrl+T")
        layout.addWidget(plus)
        layout.addSpacing(32)
        layout.addStretch()
        self.controls = []
        for key, action in (("minimize", owner.showMinimized), ("maximize", self.toggle), ("close", owner.close)):
            control = CaptionButton(self, key, action)
            self.controls.append(control)
            layout.addWidget(control)
            control.show()
        self.refresh()
        owner.installEventFilter(self)

    @property
    def caption_fg(self):
        return self.palette().color(QPalette.WindowText)

    def isMaximized(self):
        return self.owner.isMaximized()

    def refresh(self):
        for btn, key in zip(self.controls, ("common.minimize", "common.restore" if self.isMaximized()
                                           else "common.maximize", "tutorial.close")):
            btn.setToolTip(t(key))
            btn.setAccessibleName(t(key))
            btn.update()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.WindowStateChange:
            self.refresh()
        return False

    def toggle(self):
        if self.owner.isMaximized():
            self.owner.showNormal()
        else:
            self.owner.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.owner.enable_snap()
            self.owner.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle()


def fit_window(rect, bounds):
    rect = QRect(rect.topLeft(), rect.size().boundedTo(bounds.size()))
    rect.moveLeft(max(bounds.left(), min(rect.left(), bounds.right() - rect.width() + 1)))
    rect.moveTop(max(bounds.top(), min(rect.top(), bounds.bottom() - rect.height() + 1)))
    return rect


class ResizeFrame(QWidget):
    grip = 8

    def __init__(self, owner):
        super().__init__(owner)
        self.display = None
        self.fit_timer = QTimer(self)
        self.fit_timer.setSingleShot(True)
        self.fit_timer.timeout.connect(self.fit_to_screen)
        self.setMouseTracking(True)
        owner.installEventFilter(self)
        self.setGeometry(owner.rect())
        self.refresh()

    def refresh(self):
        from PySide6.QtGui import QRegion
        d = self.grip
        self.setMask(QRegion(self.rect()) - QRegion(self.rect().adjusted(d, d, -d, -d)))
        self.raise_()

    def corner_radius(self):
        if QGuiApplication.platformName() == "windows" and sys.getwindowsversion().build >= 22000:
            return 8
        return 0

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QPen
        from crustel.ui.theme_manager import window_border_color
        owner = self.parentWidget()
        if owner.isMaximized() or owner.isFullScreen() or getattr(owner, "_native_border", False):
            return
        color = window_border_color(owner.frame_theme(), owner.isActiveWindow())
        scale = self.devicePixelRatioF()
        w, h = round(self.width() * scale), round(self.height() * scale)
        radius = max(0, self.corner_radius() * scale - 0.5)
        with QPainter(self) as painter:
            painter.scale(1 / scale, 1 / scale)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(color, 1))
            painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), radius, radius)

    def schedule_fit(self, *_):
        self.fit_timer.start(0)

    def fit_to_screen(self):
        owner = self.parentWidget()
        screen = owner.screen()
        if not screen or not owner.isVisible() or owner.isMinimized():
            return
        owner.enable_snap()
        if screen != self.display:
            from shiboken6 import isValid
            if self.display and isValid(self.display):
                self.display.availableGeometryChanged.disconnect(self.schedule_fit)
            self.display = screen
            screen.availableGeometryChanged.connect(self.schedule_fit)
        bounds = screen.availableGeometry()
        rect = owner.geometry()
        margins = QMargins()
        if owner.windowFlags() & Qt.FramelessWindowHint and not owner.isFullScreen():
            if owner.isMaximized():
                # Resizing a maximized QWidget would discard its native restore state.
                visible = rect.intersected(bounds)
                if visible.isValid():
                    margins = QMargins(visible.left() - rect.left(), visible.top() - rect.top(),
                                       rect.right() - visible.right(), rect.bottom() - visible.bottom())
            elif not bounds.contains(rect):
                owner.setGeometry(fit_window(rect, bounds))
        if owner.contentsMargins() != margins:
            owner.setContentsMargins(margins)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.ActivationChange, QEvent.PaletteChange):
            self.update()
        if (event.type() in (QEvent.Show, QEvent.WindowStateChange, QEvent.ScreenChangeInternal)
                or (event.type() in (QEvent.Resize, QEvent.Move) and obj.isMaximized())):
            self.schedule_fit()
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.WindowStateChange):
            self.setGeometry(obj.rect())
            self.refresh()
            self.setVisible(not obj.isMaximized() and not obj.isFullScreen()
                            and bool(obj.windowFlags() & Qt.FramelessWindowHint))
        return False

    def edges(self, event):
        p = event.position()
        edge = Qt.Edge(0)
        if p.x() < self.grip:
            edge |= Qt.LeftEdge
        elif p.x() >= self.width() - self.grip:
            edge |= Qt.RightEdge
        if p.y() < self.grip:
            edge |= Qt.TopEdge
        elif p.y() >= self.height() - self.grip:
            edge |= Qt.BottomEdge
        return edge

    def mouseMoveEvent(self, event):
        edge = self.edges(event)
        if edge in (Qt.LeftEdge, Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif edge in (Qt.TopEdge, Qt.BottomEdge):
            self.setCursor(Qt.SizeVerCursor)
        elif edge in (Qt.TopEdge | Qt.LeftEdge, Qt.BottomEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        else:
            self.setCursor(Qt.SizeBDiagCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.window().windowHandle().startSystemResize(self.edges(event))


def photo_style(dark):
    from crustel.ui.popup_menu import colors
    bg, _, _, fg, hover, accent = colors(dark)
    primary = QApplication.palette().highlight().color().name()
    return f"""
    QGroupBox {{background:{bg}; border:0; margin:0; padding:0;}}
    QLabel, QCheckBox {{background:transparent; color:{fg};}}
    QGraphicsView {{border:0; background:{bg};}}
    QPushButton {{background:transparent; color:{fg}; border:0; padding:7px 12px; border-radius:10px;}}
    QPushButton:hover, QPushButton:checked {{background:{hover}; color:{accent};}}
    QPushButton:disabled {{color:#858da5;}}
    QPushButton#photoLike, QPushButton#photoClose {{font-size:21px; padding:2px 9px;}}
    QPushButton#photoLike {{color:#e55782;}}
    QPushButton#photoSimilar {{background:{primary}; color:white; font-weight:600; padding:8px 14px;}}
    QPushButton#photoSimilar:hover {{background:{primary}; color:white; border:1px solid {accent};}}
    QPushButton#photoSimilar:disabled {{background:{hover}; color:#858da5;}}
    QPushButton[photoArrow="true"] {{font-size:23px; min-width:32px; padding:2px; background:{hover};}}
    QPushButton[photoArrow="true"]:hover {{color:white; background:{primary};}}
    """


def quiet_library_colors(surface, border, primary):
    """Keep theme brightness but reduce saturation of larger content surfaces."""
    def neutralize(value, amount):
        color = QColor(value)
        luminance = .2126 * color.redF() + .7152 * color.greenF() + .0722 * color.blueF()
        return QColor.fromRgbF(*(channel * amount + luminance * (1 - amount)
                                 for channel in (color.redF(), color.greenF(), color.blueF())))

    card = neutralize(surface, .22)
    outline = neutralize(border, .35)
    accent = QColor(primary)
    hover = QColor.fromRgbF(*(a * .92 + b * .08 for a, b in
                             zip(card.getRgbF()[:3], accent.getRgbF()[:3])))
    return card.name(), outline.name(), hover.name()


def library_style(dark, compact=False):
    from crustel.ui.popup_menu import colors, menu_style
    bg, surface, line, fg, hover, accent = colors(dark)
    primary = QApplication.palette().highlight().color().name()
    muted = QApplication.palette().color(QPalette.PlaceholderText).name()
    quiet_surface, quiet_border, quiet_hover = quiet_library_colors(surface, line, primary)
    return f"""
    #library, #library QWidget#libraryPage, #library QScrollArea {{background:{bg};}}
    {menu_style(dark, compact, "#library QMenu")}
    #library QLabel {{background:transparent; color:{fg};}}
    #libraryRoom QListWidget {{background:{surface}; color:{fg}; border:1px solid {line}; border-radius:12px; padding:6px;}}
    #libraryRoom QListWidget::item {{padding:7px; border-radius:7px;}}
    #libraryRoom QListWidget::item:selected {{background:{hover}; color:{accent};}}
    #libraryRoom QProgressBar {{background:{hover}; border:0; border-radius:3px;}}
    #libraryRoom QProgressBar::chunk {{background:{primary}; border-radius:3px;}}
    #library QLabel[section="true"] {{font-size:20px; font-weight:600;}}
    #library QPushButton {{background:transparent; color:{fg}; border:0; padding:{4 if compact else 7}px 12px; border-radius:10px;}}
    #library #quickAccess QPushButton {{padding:{2 if compact else 5}px 9px; font-weight:500; border-radius:5px;
        border-bottom:2px solid transparent;}}
    #library #quickAccess QPushButton:hover {{background:{hover}; color:{accent};}}
    #library #quickAccess QPushButton:checked {{background:{hover}; color:{accent};
        border-bottom:2px solid {accent};}}
    #library #homeGuide {{background:{hover}; border-radius:14px;}}
    #library QTreeWidget#mergeCandidates {{background:{surface}; alternate-background-color:{bg};
        color:{fg}; border:1px solid {line}; border-radius:10px; padding:4px; outline:none;}}
    #library QTreeWidget#mergeCandidates::item {{padding:{3 if compact else 7}px 6px;}}
    #library QTreeWidget#mergeCandidates::item:hover {{background:{hover};}}
    #library QTreeWidget#mergeCandidates::item:selected {{background:{hover}; color:{accent};}}
    #library QTreeWidget#mergeCandidates QHeaderView::section {{background:{surface}; color:{fg};
        border:0; border-bottom:1px solid {line}; padding:8px 12px; font-weight:600;}}
    #library QTreeWidget#mergeCandidates QHeaderView::section:hover {{background:{hover}; color:{accent};}}
    #library QFrame#summaryCard {{background:{surface}; border:1px solid {line}; border-radius:14px;}}
    #library QFrame#avatarDetailsPanel {{background:{surface}; border:1px solid {line}; border-radius:12px;}}
    #library QSplitter#avatarDetailsSplit::handle {{background:transparent; width:6px;}}
    #library QWidget#summaryChart, #library QScrollArea#calendarScroll,
    #library QScrollArea#calendarScroll > QWidget {{background:{surface}; color:{fg};}}
    #library QWidget#summaryChart QToolTip {{background:{surface}; color:{fg}; border:1px solid {line}; padding:5px;}}
    #library QFrame#summaryCard[quiet="true"] {{
        background:{quiet_surface}; border:1px solid {quiet_border};
    }}
    #library QFrame#summaryCard[quiet="true"] QWidget#summaryChart,
    #library QFrame#summaryCard[quiet="true"] QScrollArea#calendarScroll,
    #library QFrame#summaryCard[quiet="true"] QScrollArea#calendarScroll > QWidget {{
        background:{quiet_surface}; color:{fg};
    }}
    #library QListView#personMergeGrid {{
        background:{quiet_surface}; alternate-background-color:{quiet_hover};
        border:1px solid {quiet_border}; border-radius:12px;
        selection-background-color:{quiet_hover}; selection-color:{fg};
    }}
    #library QListView#personMergeGrid::item:selected,
    #library QListView#personMergeGrid::item:hover {{background:transparent; color:{fg};}}

    #library QLabel#summaryAccent {{color:{accent}; font-weight:600; padding:0 8px;}}
    #library QLabel#stepBadge {{background:{hover}; color:{accent}; border-radius:14px; font-weight:700;}}
    #library QPushButton#stepAction {{background:{hover}; color:{accent}; font-weight:600;}}
    #library QPushButton#stepAction[primary="true"], #library QPushButton#stepAction:hover {{
        background:{primary}; color:white;}}
    #library QPushButton:hover {{background:{hover}; color:{accent};}}
    #library QPushButton:disabled {{color:#9096b0;}}
    #library QPushButton:checked, #library QPushButton[primary="true"] {{background:{primary}; color:white;}}
    #library #avatarModeBar QPushButton {{
        background:transparent; color:{muted}; font-size:14px; font-weight:600;
        border:0; border-bottom:3px solid transparent; border-radius:0;
        padding:{4 if compact else 7}px 6px;
    }}
    #library #avatarModeBar QPushButton:hover {{background:transparent; color:{accent};}}
    #library #avatarModeBar QPushButton:checked {{
        background:transparent; color:{accent}; border-bottom:3px solid {accent};
    }}
    #library #avatarModeBar QPushButton:disabled {{color:#9096b0;}}

    #library QPushButton#mergePerson {{font-size:15px; font-weight:700; padding:8px 20px;
        background:{quiet_hover}; color:{fg}; border:2px solid {accent}; border-radius:12px;}}
    #library QPushButton#mergePerson:disabled {{background:{quiet_surface}; color:{muted};
        border-color:{quiet_border};}}
    #library QPushButton#mergePerson:enabled:hover {{background:{quiet_surface}; color:{accent};}}
    #library QPushButton#mergePerson:enabled:pressed {{background:{quiet_hover};}}
    #library QPushButton#mergePerson:focus {{border-color:{primary};}}
    #library QPushButton#captionClose:hover {{background:#c42b1c;}}
    #library QTabBar::tab {{padding:{4 if compact else 8}px 16px; border:0; color:{fg}; margin:0 2px; border-radius:10px; background:transparent;}}
    #library QTabBar::tab:hover {{background:{hover};}}
    #library QTabBar::tab:selected {{background:{surface}; color:{accent}; font-weight:600;}}
    #library QPushButton#tabClose {{padding:0; font-size:17px;}}
    #library QComboBox, #library QLineEdit {{background:{surface}; color:{fg}; border:1px solid {line};
        border-radius:10px; padding:{4 if compact else 7}px 12px;}}
    #library QComboBox#mergeDirection, #library QLineEdit#mergeSearch, #library QLineEdit#mergeName {{
        background:{quiet_surface}; border-color:{quiet_border}; color:{fg};
    }}
    #library QComboBox {{padding-right:28px;}}
    #library QPushButton#dateFilter {{background:{surface}; color:{fg}; border:1px solid {line};
        border-radius:10px; padding:{4 if compact else 7}px 8px; text-align:left;}}
    #library QPushButton#dateFilter:hover, #library QPushButton#dateFilter:focus {{
        border-color:{accent}; color:{accent};}}
    #library #dateRangePopup {{background:{surface}; border:1px solid {line}; border-radius:12px;}}
    #library #libraryRangeCalendar QWidget {{background:{surface}; color:{fg};}}
    #library #libraryRangeCalendar QWidget#qt_calendar_navigationbar {{background:{hover}; border-radius:8px;}}
    #library #libraryRangeCalendar QToolButton {{background:transparent; color:{fg}; padding:6px; border:0; border-radius:7px;}}
    #library #libraryRangeCalendar QToolButton:hover {{background:{surface}; color:{accent};}}
    #library #libraryRangeCalendar QAbstractItemView {{background:{surface}; border:0; outline:none;}}
    #library QLineEdit#globalSearch {{border-radius:{17 if compact else 22}px; font-size:15px; padding:0 14px;}}
    #library QLineEdit#globalSearch:focus {{border:1px solid {accent};}}
    #library QScrollBar:vertical {{width:7px; background:transparent; margin:0;}}
    #library QScrollBar::handle:vertical {{background:transparent; border-radius:3px; min-height:32px;}}
    #library QScrollArea:hover QScrollBar::handle:vertical,
    #library QListView:hover QScrollBar::handle:vertical,
    #library QScrollBar::handle:vertical:hover {{background:#9197ae;}}
    #library QScrollBar::sub-line:vertical, #library QScrollBar::add-line:vertical {{height:0;}}
    #library QScrollBar::add-page:vertical, #library QScrollBar::sub-page:vertical {{background:none;}}
    """
