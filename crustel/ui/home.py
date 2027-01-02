# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Tabbed photo library. Only the active page owns thumbnail widgets."""
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QDate, QEvent, QItemSelectionModel, QPointF, QRectF, QSize, QTimer, Signal, QSignalBlocker
from PySide6.QtGui import (QColor, QKeySequence, QPainter, QPainterPath,
                           QPen, QShortcut)
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QCompleter, QFrame, QGridLayout, QStyledItemDelegate, QStyle, QLineEdit,
    QFileDialog, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter, QSpinBox, QTabBar, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from crustel.ui.popup_menu import popup_menu, style_menu, submenu
from crustel.core.i18n_manager import get_language, t
from crustel.analysis.face_query import name_key
from crustel.ui.image_grid import FaceList, ImageGrid, decode
from crustel.ui.library_chrome import SnapWindow
from crustel.ui.quick_access import QuickAccess, SHORTCUT, collection_icon
from crustel.ui.qt_support import IconButton, ThemedComboBox, button, label, row


def title(key):
    return t("home." + key)


HOME_SECTIONS = ("recent", "today", "recent_people", "explore", "links", "organize", "restore")
HOME_LINKS = ("favorites", "memories", "folders", "awards")
START_PAGES = ("home", "photos", "people", "categories", "folders", "favorites", "worlds", "memories", "awards", "month", "similar", "organize", "room")
COLLECTION_PAGES = (*HOME_LINKS, "worlds")


@dataclass
class SimilarSearch:
    text: str
    preset: int
    mode: int
    limit: int
    result: object = None
    status: str = ""


@dataclass
class Page:
    kind: str = "home"
    arg: object = None
    query: str = ""
    filters: tuple = ()
    section: str = "photos"
    selected: tuple = ()
    friends: tuple = ()
    order: int = 0
    scroll: int = 0
    grid_scroll: float = 0
    zoom: int = 0
    photo: object = None
    viewer: object = None
    picker: SimilarSearch | None = None
    draft: str | None = None
    folder: str = ""


@dataclass
class Tab:
    page: Page = field(default_factory=Page)
    past: list = field(default_factory=list)
    future: list = field(default_factory=list)


class SearchBox(QLineEdit):
    dropped = Signal(object)
    submitted = Signal(bool)

    def contextMenuEvent(self, event):
        menu = popup_menu(self, self.createStandardContextMenu())
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(event.globalPos())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.submitted.emit(bool(event.modifiers() & Qt.AltModifier))
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            path = event.mimeData().urls()[0].toLocalFile()
            if path:
                self.dropped.emit(Path(path))
                event.acceptProposedAction()
        else:
            super().dropEvent(event)


class PortraitList(FaceList):
    def request(self, index):
        text, source = self.items[index.row()]
        if callable(source):
            self.items[index.row()] = text, source()
        super().request(index)

    def ensure_resolution(self, size):
        # Share the face strip's cached 160px crops at every grid width.
        super().ensure_resolution(min(size, 160))

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.ToolTipRole:
            return None
        return super().data(index, role)


class PortraitGrid(ImageGrid):
    model_class = PortraitList
    organizing = False

    def __init__(self, tasks):
        super().__init__(tasks, size=160)
        self.images.editable = False

    def row_height(self):
        return self.gridSize().height()


class GalleryDelegate(QStyledItemDelegate):
    def __init__(self, grid, portraits):
        super().__init__(grid)
        self.portraits = portraits

    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        model = index.model()
        model.request(index)
        text, path = model.items[index.row()]
        icon = model.icons.get(path)
        if self.portraits and icon is None:
            icon = model.previews.get(path)
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        selected_avatar = (self.parent().objectName() in ("avatarSelectionGrid", "personMergeGrid")
                           and bool(option.state & QStyle.State_Selected))
        if selected_avatar:
            tint = QColor(option.palette.highlight().color())
            tint.setAlpha(38)
            painter.setPen(Qt.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(option.rect.adjusted(3, 3, -3, -3), 10, 10)
        rect = option.rect.adjusted(6, 6, -6, -30)
        if self.portraits:
            side = min(rect.width(), rect.height()) - 8
            center = rect.center()
            rect.setSize(QSize(side, side))
            rect.moveCenter(center)
        shape = QPainterPath()
        if self.portraits:
            shape.addEllipse(rect)
        else:
            shape.addRoundedRect(rect, 12, 12)
        painter.fillPath(shape, option.palette.alternateBase())
        if icon and not icon.isNull():
            painter.setClipPath(shape)
            pixmap = icon.pixmap(model.size, model.size)
            source = pixmap.rect()
            crop = rect.size().scaled(source.size(), Qt.KeepAspectRatio)
            source.setSize(crop)
            source.moveCenter(pixmap.rect().center())
            painter.drawPixmap(rect, pixmap, source)
            painter.setClipping(False)
        if option.state & (QStyle.State_MouseOver | QStyle.State_Selected):
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(option.palette.highlight().color() if selected_avatar else QColor("#38aca5"), 3))
            painter.drawPath(shape)
        if selected_avatar:
            center = QPointF(rect.right() - 5, rect.top() + 5)
            painter.setPen(QPen(option.palette.base().color(), 1.5))
            painter.setBrush(option.palette.highlight().color())
            painter.drawEllipse(QRectF(center.x() - 10, center.y() - 10, 20, 20))
            painter.setPen(QPen(option.palette.highlightedText().color(), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            tick = QPainterPath(center + QPointF(-4, 0))
            tick.lineTo(center + QPointF(-1, 3))
            tick.lineTo(center + QPointF(5, -3))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(tick)
        painter.setPen(option.palette.text().color())
        caption = option.rect.adjusted(5, option.rect.height() - 28, -5, -2)
        painter.drawText(caption, Qt.AlignCenter, option.fontMetrics.elidedText(text, Qt.ElideRight, caption.width()))
        painter.restore()



class Tabs(QTabBar):
    detach = Signal(int)

    def mouseReleaseEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        if event.button() == Qt.MiddleButton and index > 0:
            self.tabCloseRequested.emit(index)
            return
        outside = not self.rect().adjusted(-30, -45, 30, 45).contains(event.position().toPoint())
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and outside and self.currentIndex() > 0:
            self.detach.emit(self.currentIndex())


class Library(SnapWindow, QWidget):
    def __init__(self, host, detached=False):
        super().__init__()
        self.host = host
        self.compact = host.preferences.value("home/compact", False, type=bool)
        self.roots = tuple(host.settings.image_roots)
        self.detached = detached
        self.viewer, self.pane = host.viewer, host.classifier
        if not detached:
            self.viewer.libraryPersonRequested.connect(self.open_photo_person)
        if not detached:
            self.closed = self.load_closed()
        else:
            self.closed = host.library.closed
        self.active = None
        self.pending_search = None
        host.picker.state_changed.connect(self.search_state_changed)
        self.organizer = None
        self.avatar_editor = None
        self.avatar_details_panel = None
        self.gallery_view = None
        self.grid = None
        self.work = False
        self.setObjectName("library")
        from crustel.ui.library_chrome import ResizeFrame, TitleStrip
        if detached:
            self.setWindowIcon(host.windowIcon())
            self.setWindowFlag(Qt.FramelessWindowHint)
        self.frame = ResizeFrame(self if detached else host)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.tabs = Tabs()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setMovable(True)
        self.tabs.setSelectionBehaviorOnRemove(QTabBar.SelectPreviousTab)
        self.tabs.setTabsClosable(False)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.currentChanged.connect(self.activate)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.tabMoved.connect(self.keep_home)
        self.tabs.detach.connect(self.detach)
        self.tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tabs.customContextMenuRequested.connect(self.tab_menu)
        self.title_strip = TitleStrip(self if detached else host, self.tabs, self.new_tab)
        box.addWidget(self.title_strip)
        self.search = SearchBox()
        self.search.setObjectName("globalSearch")
        self.search.setFixedHeight(44)
        self.search.setMinimumWidth(150)
        self.search.setAccessibleName(title("search"))
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(title("search"))
        self.search.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.search.submitted.connect(self.submit)
        self.search.dropped.connect(self.similar)
        self.completion = QCompleter(self)
        self.completion.setCaseSensitivity(Qt.CaseInsensitive)
        self.completion.setFilterMode(Qt.MatchContains)
        self.search.setCompleter(self.completion)
        self.completion.activated[str].connect(self.complete)
        self.back = IconButton("back", lambda: self.travel(False))
        self.forward = IconButton("forward", lambda: self.travel(True))
        self.back.setToolTip("Alt+←")
        self.forward.setToolTip("Alt+→")
        self.filters = IconButton("filter", self.toggle_filters)
        self.filters.setCheckable(True)
        self.home_button = IconButton("home", lambda: self.navigate(self.start_page()))
        self.folder_button = IconButton("folder", lambda: self.open(Page("folders")))
        self.similar_button = IconButton("view", lambda: self.open(Page("similar")))
        self.settings_button = IconButton("settings", self.settings_menu)
        self.more_button = IconButton("more", self.more_menu)
        self.toolbar = row(self.back, self.forward, self.home_button, self.folder_button, self.search,
                           self.similar_button, self.filters, self.settings_button, self.more_button)
        box.addWidget(self.toolbar)
        self.rail = QuickAccess(self)
        box.addWidget(self.rail)
        box.addWidget(self.rail.editor)
        QShortcut(QKeySequence(SHORTCUT), self, activated=self.toggle_access)
        from crustel.ui.library_calendar import DateRangeFilter
        self.date_range = DateRangeFilter()
        self.criteria = [ThemedComboBox(), ThemedComboBox(), ThemedComboBox(),
                         self.date_range, ThemedComboBox()]
        for control in self.criteria:
            control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.clear_button = button(title("clear"), self.clear_filters)
        self.apply_button = button(title("apply"), lambda: self.submit(False), True)
        self.filter_bar = row(*self.criteria, self.clear_button, self.apply_button)
        box.addWidget(self.filter_bar)
        self.filter_bar.hide()
        self.chip_bar = QWidget()
        box.addWidget(self.chip_bar)
        self.chip_layout = QGridLayout(self.chip_bar)
        self.chip_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        self.page_layout = QVBoxLayout(container)
        self.page_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll.setWidget(container)
        self.guide_open = not host.preferences.value("guide/seen", False, type=bool)
        self.scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        box.addWidget(self.scroll, 1)
        self.status = label(muted=True)
        self.status.hide()
        box.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        self.face_revision = self.category_revision = 0
        self.suggestion_state = None
        self.pane.categories_changed.connect(self.categories_updated)
        self.pane.faces_changed.connect(self.faces_updated)
        self.suggestions = {}
        self.tag_queries = {}
        self.tag_revision = 0
        self.viewer.tag_names.dataChanged.connect(self.tags_updated)
        self.viewer.tag_names.modelReset.connect(self.tags_updated)
        for key, action in (("Ctrl+T", self.new_tab), ("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex())),
                            ("Ctrl+Shift+T", self.reopen), ("Ctrl+Tab", lambda: self.cycle(1)),
                            ("Ctrl+Shift+Tab", lambda: self.cycle(-1)), ("Ctrl+F", self.focus_search),
                            ("Alt+Left", lambda: self.travel(False)), ("Alt+Right", lambda: self.travel(True))):
            QShortcut(QKeySequence(key), self, activated=action)
        self.apply_density()
        self.new_tab(self.start_page())
        self.refresh_language()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        scene = getattr(self, "quick", None)
        if scene is not None and isValid(scene) and self.active.page.kind == "home":
            scene.rootObject().setProperty("viewportHeight", self.height())

    def showEvent(self, event):
        super().showEvent(event)
        if self.detached:
            from crustel.ui.theme_manager import apply_window_frame
            apply_window_frame(self, self.frame_theme())

    def apply_density(self):
        self.compact = small = self.host.preferences.value("home/compact", False, type=bool)
        self.layout().setSpacing(2 if small else 6)
        self.title_strip.setFixedHeight(34 if small else 42)
        self.search.setFixedHeight(34 if small else 44)
        self.toolbar.layout().setContentsMargins(22, 0 if small else 2, 22, 2 if small else 6)
        self.rail.setFixedHeight(32 if small else 40)
        for control in (self.rail.edit, self.rail.add, self.rail.overflow):
            control.setFixedHeight(30 if small else 34)
        self.refresh_palette()
        if self.active and not self.work:
            self.body.setSpacing(6 if small else 12)
            if self.active.page.kind == "home":
                self.guide.layout().setContentsMargins(22, 7 if small else 14, 22, 7 if small else 14)

    def refresh_palette(self):
        from crustel.ui.library_chrome import library_style
        from crustel.ui.quick_library import QuickSection
        self.frame.update()
        if self.detached and self.isVisible():
            from crustel.ui.theme_manager import apply_window_frame
            apply_window_frame(self, self.frame_theme())
        self.setStyleSheet(library_style(QApplication.palette().window().color().lightness() < 128, self.compact))
        if hasattr(self, "rail"):
            self.rail.refresh()
        if hasattr(self, "date_range"):
            self.date_range.refresh()
        for section in self.findChildren(QuickSection):
            section.refresh_palette()
            if section.rootObject().property("dense") is not None:
                section.rootObject().setProperty("dense", self.compact)

    def windows(self):
        return [w for w in [self.host.library, *self.host.extra_windows] if w and isValid(w)]

    def toggle_access(self):
        self.set_access_visible(not self.host.preferences.value("home/rail", True, type=bool))

    def set_access_visible(self, visible):
        self.host.preferences.setValue("home/rail", visible)
        for window in self.windows():
            window.rail.sync()
            if window.active.page.kind == "home" and window.editor is not None:
                window.access_check.setChecked(visible)

    def more_menu(self):
        host = self.host
        menu = popup_menu(self)
        if not self.detached:
            menu.addAction(title("pro"), lambda: host.set_home(False))
            menu.addSeparator()
        # Share only the actions. PySide ties menus passed to addMenu to
        # this temporary popup's lifetime, even with a permanent menu bar.
        shared = host.menuBar().findChildren(QMenu)
        for child in shared:
            style_menu(child, self)
        if not host.home_enabled:
            def restore_menus():
                for child in shared:
                    if isValid(child):
                        style_menu(child, None)
            menu.aboutToHide.connect(restore_menus)
        menu.addAction(host.file_menu.menuAction())
        menu.addAction(host.theme_menu.menuAction())
        start = submenu(menu, title("start_page"))
        selected = self.start_page().kind
        for kind in START_PAGES:
            item = start.addAction(self.caption(Page(kind)))
            item.setCheckable(True)
            item.setChecked(kind == selected)
            item.triggered.connect(lambda checked=False, k=kind: self.host.preferences.setValue("home/start_page", k))
        language = submenu(menu, host.lang.currentText())
        for i in range(host.lang.count()):
            item = language.addAction(host.lang.itemText(i))
            item.setCheckable(True)
            item.setChecked(i == host.lang.currentIndex())
            item.triggered.connect(lambda checked=False, index=i: host.lang.setCurrentIndex(index))
            item.triggered.connect(lambda checked=False, index=i: host.change_language(index))
        access = menu.addAction(title("shortcuts") + "\t" + SHORTCUT)
        access.setCheckable(True)
        access.setChecked(host.preferences.value("home/rail", True, type=bool))
        access.triggered.connect(self.set_access_visible)
        menu.addSeparator()
        menu.addAction(host.help_menu.menuAction())
        if self.closed:
            menu.addAction(title("restore"), self.reopen)
        self.rail.popup(self.more_button, menu)

    def start_page(self):
        kind = self.host.preferences.value("home/start_page", "home")
        return Page(kind if kind in START_PAGES else "home")

    def home_layout(self):
        store = self.host.preferences
        order = store.value("home/order", [], type=list)
        hidden = store.value("home/hidden", [], type=list)
        keys = dict.fromkeys(key for key in order if key in HOME_SECTIONS)
        keys.update(dict.fromkeys(HOME_SECTIONS))
        return {key: key not in hidden for key in keys}

    def customize_home(self):
        if self.active.page.kind != "home":
            self.navigate(Page())
        self.scroll.verticalScrollBar().setValue(0)
        if self.editor is not None:
            return
        panel = self.editor = QFrame()
        panel.setObjectName("homeGuide")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 8, 16, 8)
        rail = self.access_check = QCheckBox(title("shortcuts"))
        store = self.host.preferences
        rail.setChecked(store.value("home/rail", True, type=bool))
        root = self.quick.rootObject()
        auto = QCheckBox(title("auto_columns"))
        auto.setObjectName("autoColumns")
        auto.setChecked(root.property("autoColumns"))
        auto.toggled.connect(lambda checked: root.setProperty("autoColumns", checked))
        values = self.home_layout()
        root.setProperty("draft", list(values))
        root.setProperty("hiddenKeys", [key for key, show in values.items() if not show])
        root.setProperty("editing", True)
        self.guide.hide()

        def reset():
            rail.setChecked(True)
            auto.setChecked(True)
            root.setProperty("draft", list(HOME_SECTIONS))
            root.setProperty("hiddenKeys", [])

        def finish(apply):
            self.editor = None
            panel.hide()
            panel.deleteLater()
            root.setProperty("editing", False)
            if apply:
                from PySide6.QtQml import QJSValue
                for key, prop in (("order", "draft"), ("hidden", "hiddenKeys")):
                    value = root.property(prop)
                    store.setValue("home/" + key, value.toVariant() if isinstance(value, QJSValue) else value)
                self.set_access_visible(rail.isChecked())
                store.setValue("home/autoColumns", auto.isChecked())
                for window in [self.host.library, *self.host.extra_windows]:
                    if window and window.active.page.kind == "home":
                        window.home(refresh=True)
            root.setProperty("autoColumns", store.value("home/autoColumns", True, type=bool))
            self.guide.setVisible(self.guide_open)

        layout.addWidget(row(rail, auto, None))
        layout.addWidget(row(button(t("menu.reset_layout"), reset), None,
                             button(t("common.cancel"), lambda: finish(False)),
                             button(t("common.save"), lambda: finish(True), True)))
        hint = label(title("arrange"), muted=True)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.body.insertWidget(0, panel)

    def show_guide(self):
        self.guide_open = True
        if self.active.page.kind != "home":
            self.navigate(Page())
        self.guide.setVisible(True)
        self.scroll.verticalScrollBar().setValue(0)

    def settings_menu(self):
        menu = popup_menu(self)
        menu.addAction(t("settings.title"), self.open_settings)
        menu.addSeparator()
        menu.addAction(title("customize"), self.customize_home)
        menu.addAction(title("guide"), self.show_guide)
        self.rail.popup(self.settings_button, menu)

    def dismiss_guide(self):
        self.guide_open = False
        self.guide.hide()
        self.host.preferences.setValue("guide/seen", True)

    def build_guide(self):
        from crustel.ui.home_cards import Guide
        self.guide = Guide(self, [Page(key) for key in ("settings", "organize", "folders")])
        self.body.addWidget(self.guide)
        self.guide.setVisible(self.guide_open)

    def open_settings(self):
        if self.active.page.kind != "settings":
            self.open(Page("settings"))

    def settings_page(self, page):
        from crustel.ui.launcher import SettingsDialog
        self.heading(t("settings.title"))
        form = SettingsDialog(self, self.host.settings, self.host)
        form.setWindowFlags(Qt.Widget)
        form.layout().setVerticalSpacing(7 if self.compact else 14)
        form.layout().setHorizontalSpacing(28)
        self.body.addWidget(form)

        def finish(result):
            if result:
                self.host.apply_settings(form.values())
            if self.active.page is page:
                if self.active.past:
                    self.travel(False)
                else:
                    self.close_tab(self.tabs.currentIndex())

        form.finished.connect(finish)

    def refresh_language(self):
        self.title_strip.refresh()
        self.rail.refresh()
        self.folder_button.describe("viewer.bc_folders")
        for control, key in ((self.home_button, "home.home"), (self.similar_button, "home.similar"),
                             (self.filters, "home.filter"), (self.settings_button, "common.settings"),
                             (self.more_button, "menu.file")):
            control.describe(key)
        self.clear_button.setText(title("clear"))
        self.apply_button.setText(title("apply"))
        self.search.setPlaceholderText(title("search"))
        self.search.setAccessibleName(title("search"))
        for i in range(self.tabs.count()):
            self.tabs.setTabText(i, self.caption(self.tabs.tabData(i).page))
        self.suggestion_state = None

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def cycle(self, step):
        self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())

    def keep_home(self, old, new):
        if old == 0 or new == 0:
            with QSignalBlocker(self.tabs):
                self.tabs.moveTab(new, old)

    def new_tab(self, page=None, background=False, tab=None):
        tab = tab or Tab(page or self.start_page())
        with QSignalBlocker(self.tabs):
            i = self.tabs.addTab(self.caption(tab.page))
            self.tabs.setTabData(i, tab)
            if i:
                close = button("×", lambda: self.close_tab(self.tabs.tabAt(close.pos() + close.rect().center())))
                close.setObjectName("tabClose")
                close.setFixedSize(21, 21)
                close.setToolTip(t("tutorial.close"))
                self.tabs.setTabButton(i, QTabBar.RightSide, close)
        if not background:
            self.tabs.setCurrentIndex(i)
            if self.active is not tab:
                self.activate(i)

    @staticmethod
    def destination(page):
        # Keep navigation and UI objects in memory only. Rebuild dynamic lists on reopen.
        arg = page.arg
        if page.kind == "photo":
            arg = str(page.photo)
        elif page.kind == "subset":
            arg = [] if page.folder else list(map(str, page.arg))
        elif page.kind == "similar":
            arg = page.picker.text if page.picker else str(arg or "")
        return dict(kind=page.kind, arg=arg, query=page.query, filters=list(page.filters),
                    section=page.section, selected=list(page.selected), friends=list(page.friends),
                    folder=page.folder)

    def load_closed(self):
        try:
            data = json.loads(self.host.preferences.value("tabs/closed", "{}"))
            if data.get("roots") != list(map(str, self.roots)):
                return []
            tabs = []
            for entry in data["pages"][-10:]:
                page = Page(**entry)
                page.filters = tuple(page.filters)
                page.selected = tuple(page.selected)
                page.friends = tuple(page.friends)
                if page.filters and len(page.filters) not in (5, 6):
                    continue
                if page.kind == "photo":
                    page.photo = Path(page.arg)
                    page.arg = []
                elif page.kind == "subset":
                    page.arg = list(map(Path, page.arg))
                elif page.kind == "similar":
                    # Restoring a tab should never start a search automatically.
                    picker = self.host.picker
                    page.picker = SimilarSearch(page.arg, picker.preset_box.currentIndex(),
                                                picker.mode_box.currentIndex(), picker.limit.value())
                tabs.append(Tab(page))
            return tabs
        except (KeyError, TypeError, ValueError, AttributeError):
            return []

    def save_closed(self):
        data = dict(roots=list(map(str, self.roots)), pages=[self.destination(t.page) for t in self.closed])
        self.host.preferences.setValue("tabs/closed", json.dumps(data, ensure_ascii=False, default=str))
        for window in [self.host.library, *self.host.extra_windows]:
            if window and window.active and window.active.page.kind == "home":
                window.home(refresh=True)

    def close_tab(self, i, *, record=True):
        if i <= 0:
            return
        if self.active is self.tabs.tabData(i):
            self.remember()
        tab = self.tabs.tabData(i)
        if record and tab.page.kind != "home":
            key = self.destination(tab.page)
            self.closed[:] = [t for t in self.closed if self.destination(t.page) != key][-9:] + [tab]
            self.save_closed()
        self.tabs.removeTab(i)

    def restore_target(self, page):
        if page.kind in ("person", "manage"):
            if not self.members(page.arg):
                return False
            page.selected = tuple(g for g in page.selected if g in self.pane.face_groups)
            page.friends = tuple(g for g in page.friends if g in self.pane.face_groups)
        if page.filters:
            person, category, folder, day, world, end = (*page.filters, None)[:6]
            if ((person is not None and not self.members(person))
                    or (category is not None and category not in self.pane.groups)
                    or (folder is not None and folder not in self.viewer.groups)
                    or (world and world not in self.viewer.collection.worlds)
                    or any(value and (not isinstance(value, str) or not QDate.fromString(value, Qt.ISODate).isValid())
                           for value in (day, end))):
                return False
        if page.kind in ("photo", "subset"):
            if page.folder:
                page.arg = next((paths for paths in self.viewer.groups.values()
                                 if paths and paths[0].parent == Path(page.folder)), [])
                return bool(page.arg and Path(page.folder).is_dir())
            allowed = set(self.viewer.all_image_files)
            page.arg = [p for p in page.arg if p in allowed]
            if page.kind == "photo":
                if page.photo not in allowed or not page.photo.is_file():
                    return False
                if page.photo not in page.arg:
                    page.arg = sorted(allowed, key=self.photo_order_key, reverse=True)
            return bool(page.arg)
        return True

    def reopen(self, tab=None):
        if not self.closed:
            return
        tab = tab or self.closed[-1]
        if not any(item is tab for item in self.closed):
            return
        valid = self.restore_target(tab.page)
        if not valid:
            from PySide6.QtWidgets import QToolTip
            QToolTip.showText(self.home_button.mapToGlobal(self.home_button.rect().bottomLeft()),
                              title("unavailable"), self)
            if not self.viewer.collection.ready or self.pane.face_load_job is not None:
                return
        self.closed[:] = [item for item in self.closed if item is not tab]
        self.save_closed()
        if valid:
            self.new_tab(tab=tab)

    def tab_menu(self, pos):
        i = self.tabs.tabAt(pos)
        if i < 0:
            return
        menu = popup_menu(self)
        menu.addAction(title("new"), lambda: self.new_tab(replace(self.tabs.tabData(i).page)))
        menu.addAction(title("window"), lambda: self.detach(i))
        if self.closed:
            menu.addAction(title("restore"), self.reopen)
        menu.popup(self.tabs.mapToGlobal(pos))
        menu.aboutToHide.connect(menu.deleteLater)

    def detach(self, i):
        if i < 0:
            return
        self.remember()
        self.host.open_library_window(replace(self.tabs.tabData(i).page))
        if i:
            self.close_tab(i, record=False)

    def activate(self, i):
        if i < 0:
            return
        tab = self.tabs.tabData(i)
        if tab is self.active:
            return
        self.remember()
        self.active = tab
        self.render()

    def remember(self):
        if not self.active:
            return
        page = self.active.page
        page.draft = self.search.text()
        page.scroll = self.scroll.verticalScrollBar().value()
        if self.gallery_view:
            root = self.gallery_view.rootObject()
            page.grid_scroll = root.anchor()
            page.zoom = root.property("zoom")
        if self.grid:
            page.grid_scroll = self.grid.verticalScrollBar().value()
            page.zoom = self.grid.zoom_level
        if self.work:
            page.viewer = self.host.viewer_state()

    def travel(self, forward):
        if self.avatar_details_panel is not None and not self.avatar_details_panel.flush():
            return
        tab = self.active
        source, dest = (tab.future, tab.past) if forward else (tab.past, tab.future)
        if source:
            self.remember()
            dest.append(tab.page)
            tab.page = source.pop()
            self.render(previous=dest[-1])

    def open(self, page):
        mods = QApplication.keyboardModifiers()
        if mods & Qt.ShiftModifier:
            self.host.open_library_window(page)
        elif mods & Qt.ControlModifier:
            self.new_tab(page)
        else:
            self.navigate(page)

    def navigate(self, page):
        if self.avatar_details_panel is not None and not self.avatar_details_panel.flush():
            return
        self.remember()
        if page.kind == "results":
            self.active.page.draft = None
        self.active.past = (self.active.past + [self.active.page])[-40:]
        self.active.future.clear()
        self.active.page = page
        self.render(previous=self.active.past[-1])

    def caption(self, page):
        if page.kind == "people" and page.section in ("unnamed_people", "unnamed_avatars"):
            return title(page.section)
        if page.kind == "folders":
            return t("viewer.bc_folders")
        if page.kind == "room":
            return t("hunt.room")
        if page.kind == "settings":
            return t("settings.title")
        if page.kind == "person":
            return self.pane.face_title(page.arg) if page.arg in self.pane.face_groups else title("people")
        if page.kind == "subset" and page.section != "photos":
            return page.section
        if page.kind == "results":
            return self.tag_caption(page.query) if page.query else title("photos")
        if page.kind == "photo":
            return page.photo.name
        if page.kind in ("favorites", "worlds", "memories", "awards"):
            return t("memory." + page.kind)
        return title(page.kind)


    def tags_updated(self, *_):
        self.suggestion_state = None
        self.tag_revision += 1

    def categories_updated(self):
        self.category_revision += 1

    def faces_updated(self):
        self.face_revision += 1
        if self.rail.pins:
            self.rail.refresh()

    def page_state(self):
        page, v = self.active.page, self.viewer
        state = [self.host.settings.lang]
        if page.kind in COLLECTION_PAGES or page.kind == "room":
            state.extend((v.scan_id, len(v.all_image_files), bool(v.collection and v.collection.ready)))
            if page.kind == "favorites" and v.collection:
                state.append(frozenset(v.collection.favorites))
        if page.kind in ("home", "people", "person", "results"):
            state.append(self.face_revision)
        if page.kind in ("categories", "results") or page.filters:
            state.append(self.category_revision)
        if page.kind in ("home", "photos", "month", "people", "person", "results", "subset"):
            state.extend((v.scan_id, len(v.all_image_files), bool(v.collection and v.collection.ready)))
        if page.kind == "month":
            state.append(date.today().replace(day=1))
        if page.query:
            state.extend((len(v._tag_index), self.tag_revision))
        return tuple(state)

    def pages(self):
        for tab in [*(self.tabs.tabData(i) for i in range(self.tabs.count())), *self.closed]:
            yield from tab.past
            yield tab.page
            yield from tab.future

    def prune_closed(self, allowed):
        def keep(page):
            if page.kind == "photo":
                return page.photo in allowed
            if page.kind == "subset" and not page.folder:
                return any(p in allowed for p in page.arg)
            return True
        remaining = [tab for tab in self.closed if keep(tab.page)]
        if len(remaining) != len(self.closed):
            self.closed[:] = remaining
            self.save_closed()

    def library_loaded(self):
        self.suggestion_state = None
        roots = tuple(self.host.settings.image_roots)
        changed_roots = roots != self.roots
        if changed_roots:
            self.roots = roots
            self.rail.reload()
            with QSignalBlocker(self.tabs):
                while self.tabs.count() > 1:
                    self.tabs.removeTab(1)
                self.active = Tab(self.start_page())
                self.tabs.setTabData(0, self.active)
            self.closed.clear()
            self.host.preferences.remove("tabs/closed")
        else:
            allowed = set(self.viewer.all_image_files)
            self.prune_closed(allowed)
            for page in self.pages():
                page.viewer = None
                if page.picker and page.picker.result:
                    entry = page.picker.result
                    entry.items = [(raw, path) for raw, path in entry.items if path in allowed]
                if page.kind in ("photo", "subset"):
                    page.arg = [path for path in page.arg if path in allowed]
                    if page.photo and page.photo not in allowed:
                        page.kind, page.photo = "photos", None
        if self.isVisible() and (changed_roots or self.work or self.active.page.kind == "similar"):
            self.render()

    def forget_photo(self, path):
        self.prune_closed(set(self.viewer.all_image_files) - {path})
        for page in self.pages():
            page.viewer = None
            if page.picker and page.picker.result:
                entry = page.picker.result
                entry.items = [(raw, p) for raw, p in entry.items if p != path]
            if page.kind in ("photo", "subset") and path in page.arg:
                page.arg = [p for p in page.arg if p != path]
                if path == page.photo:
                    page.kind, page.photo = "photos", None
        if self.isVisible():
            self.render()

    def tick(self):
        if not self.isVisible():
            return
        v, c = self.viewer, self.pane
        if self.organizer is not None:
            self.organizer.sync()
        self.status.setVisible(not c.run_btn.isEnabled() and self.organizer is None)
        self.status.setText(("  ·  ".join((c.status.text(), c.remaining.text())) if not c.run_btn.isEnabled()
                             else t("viewer.folder_count", count=len(v.all_image_files))))
        suggestions = (self.face_revision, self.category_revision, len(v._tag_index), self.host.settings.lang)
        if self.suggestion_state != suggestions and not self.completion.popup().isVisible():
            self.suggestion_state = suggestions
            self.update_suggestions()
        if self.active.page.kind == "similar" and self.pending_search is self.active.page.picker and self.pending_search:
            self.similar_status.setText(self.host.picker.status.text())
        if self.work or self.avatar_editor is not None or self.active.page.kind == "settings":
            return
        if self.active.page.kind == "home":
            self.quick.rootObject().setProperty("pendingLabel", self.pending_label())
        # Wait for two matching samples so a burst of scan results costs one refresh.
        state = self.page_state()
        if state == self.rendered_state or state != self.pending_state:
            self.pending_state = state
            return
        focus = QApplication.focusObject()
        if (self.filters.isChecked() or isinstance(self.focusWidget(), QLineEdit)
                or (focus and focus.inherits("QQuickTextInput"))
                or QApplication.mouseButtons() or QApplication.activePopupWidget()):
            return
        if self.active.page.kind == "home":
            self.rendered_state = state
            self.home(refresh=True)
            return
        self.remember()
        self.render()

    def open_photo_person(self, group):
        if self.active.page.kind == "photo" and group in self.pane.face_groups:
            person = self.pane.person_for.get(group, group)
            self.navigate(Page("person", person))

    def people(self):
        groups = defaultdict(list)
        for g, (name, paths) in self.pane.face_groups.items():
            if paths:
                groups[name_key(name) or g].append(g)
        return list(groups.values())

    def members(self, group):
        albums = self.pane.face_groups
        if group not in albums:
            return []
        key = name_key(albums[group][0])
        if not key:
            return [group]
        return sorted((g for g in albums if name_key(albums[g][0]) == key),
                      key=self.pane.has_custom_avatar_name)

    def paths(self, ids):
        return list(dict.fromkeys(p for g in ids for p in self.pane.face_groups.get(g, ("", ()))[1]))

    def portrait(self, group):
        from crustel.ui.face_covers import representative
        return representative(self.host.settings, self.pane.face_groups, group)

    def update_suggestions(self):
        c = self.pane
        self.suggestions = {c.face_title(ids[0]): Page("person", ids[0]) for ids in self.people()}
        for g in c.face_groups:
            if c.avatar_name(g):
                self.suggestions[c.avatar_title(g)] = Page("person", g, selected=(g,))
        for top, subs in c.groups.items():
            for sub in subs:
                text = c.category_path((top, sub))
                self.suggestions[text] = Page("results", query=text)
        from PySide6.QtCore import QStringListModel
        if not isinstance(self.completion.model(), QStringListModel):
            self.completion.setModel(QStringListModel(self.completion))
        tags = self.viewer.tag_names
        self.tag_queries = {self.tag_caption(tag): tag for tag in tags.stringList()}
        self.completion.model().setStringList(list(self.suggestions) + list(self.tag_queries))

    def tag_caption(self, name):
        terms = self.viewer.tag_names.terms(name) if get_language() == "ja" else ()
        return f"{terms[0]} ({name})" if terms else name

    def complete(self, text):
        text = self.tag_queries.get(text, text)
        self.search.setText(text)
        if self.filters.isChecked():
            self.search.setText(text)
            self.submit()
        else:
            self.open(replace(self.suggestions.get(text, Page("results")), query=text))

    def toggle_filters(self):
        if not self.filters.isChecked():
            self.date_range.popup.hide()
            self.filter_bar.hide()
            return
        lib = self.viewer.collection
        days = {v[0] for v in lib.info.values() if v[0]} if lib else set()
        choices = [
            (title("people"), [(self.pane.face_title(ids[0]), ids[0]) for ids in self.people()]),
            (t("viewer.category"), [(self.pane.category_label(k), k) for k in self.pane.groups]),
            (title("folders"), [(str(k), k) for k in self.viewer.groups]),
            ("", ()),
            (title("world"), [(lib.world_name(k), k) for k in lib.worlds] if lib else []),
        ]
        for i, (control, (name, items)) in enumerate(zip(self.criteria, choices)):
            filters = self.active.page.filters
            value = filters[i] if i < len(filters) else (filters[3] if i == 5 and len(filters) == 5 else None)
            if control is self.date_range:
                control.calendar.days = days
                end = filters[5] if len(filters) == 6 else value
                control.set_range(value, end)
                continue
            control.clear()
            control.addItem(name)
            for text, entry in items:
                control.addItem(text, entry)
            control.setCurrentIndex(max(0, control.findData(value)))
        self.filter_bar.show()

    def clear_filters(self):
        for control in self.criteria:
            if control is self.date_range:
                control.set_range(None, None)
            else:
                control.setCurrentIndex(0)
        if self.active.page.filters:
            self.navigate(replace(self.active.page, filters=(), grid_scroll=0))

    def filter_chips(self, page):
        while self.chip_layout.count():
            self.chip_layout.takeAt(0).widget().deleteLater()

        def remove(i):
            values = list(page.filters)
            values[i] = None
            self.navigate(replace(page, filters=tuple(values) if any(values) else (), grid_scroll=0))

        for i, value in enumerate(page.filters):
            if value is not None:
                if i in (3, 5):
                    caption = (title("date_from" if i == 3 else "date_to") + ": " + value
                               if len(page.filters) == 6 else value)
                else:
                    caption = self.criteria[i].currentText()
                chip = button(caption + "   ×", partial(remove, i))
                chip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                self.chip_layout.addWidget(chip, 0, i)
        self.chip_bar.setVisible(bool(page.filters))

    def submit(self, new=False):
        text = self.search.text().strip()
        text = self.tag_queries.get(text, text)
        filters = ((*[c.currentData() for c in self.criteria[:3]],
                    self.date_range.start, self.criteria[4].currentData(), self.date_range.end)
                   if self.filters.isChecked() else ())
        if len(filters) == 6 and filters[3] and filters[5] and filters[3] > filters[5]:
            filters = (*filters[:3], filters[5], filters[4], filters[3])
        if not any(filters):
            filters = ()
        page = Page("results", query=text, filters=filters)
        if filters and self.active.page.kind == "person":
            page = replace(self.active.page, filters=filters, draft=text, query=text, section="photos", grid_scroll=0)
        if not filters and text in self.suggestions:
            page = replace(self.suggestions[text], query=text)
        if new:
            self.new_tab(page)
        else:
            self.navigate(page)

    def similar(self, path):
        self.open(Page("similar", path))

    def search_state_changed(self):
        picker = self.host.picker
        idle = picker.run_btn.isEnabled()
        page = self.active.page if self.active else None
        if idle and self.pending_search:
            state, self.pending_search = self.pending_search, None
            state.result = picker.current
            state.status = picker.status.text()
            if page and page.picker is state and self.host.home_enabled:
                self.render()
                return
        if page and page.kind == "similar" and page.picker:
            self.similar_run.setEnabled(idle)
            self.similar_stop.setVisible(not idle and self.pending_search is page.picker)

    def similar_page(self, page):
        from crustel.ui.analysis_panes import PRESETS
        from crustel.ui.similarity_cards import score
        picker = self.host.picker
        auto = page.picker is None and page.arg is not None
        if page.picker is None:
            page.picker = SimilarSearch(str(page.arg or ""), picker.preset_box.currentIndex(),
                                        picker.mode_box.currentIndex(), picker.limit.value())
        state = page.picker
        self.heading(title("similar"))
        query = SearchBox()
        query.setObjectName("similarQuery")
        query.setPlaceholderText(t("picker.enter_query_msg"))
        query.setText(state.text)
        query.textChanged.connect(lambda text: setattr(state, "text", text))
        query.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        preset, mode = ThemedComboBox(), ThemedComboBox()
        for control, source, field in ((preset, picker.preset_box, "preset"), (mode, picker.mode_box, "mode")):
            control.addItems([source.itemText(i) for i in range(source.count())])
            control.setCurrentIndex(getattr(state, field))
            control.currentIndexChanged.connect(lambda value, key=field: setattr(state, key, value))
        limit = QSpinBox()
        limit.setRange(picker.limit.minimum(), picker.limit.maximum())
        limit.setValue(state.limit)
        limit.valueChanged.connect(lambda value: setattr(state, "limit", value))
        status = self.similar_status = label(state.status or t("home.similar_hint"), muted=True)
        status.setWordWrap(True)
        status.setTextFormat(Qt.PlainText)

        def run():
            if not picker.run_btn.isEnabled() or self.active.page is not page:
                return
            text = state.text.strip().strip('"')
            if not text:
                query.setFocus()
                status.setText(t("picker.enter_query_msg"))
                return
            picker.preset_box.setCurrentIndex(state.preset)
            picker.weight.setValue(tuple(PRESETS.values())[state.preset])
            picker.mode_box.setCurrentIndex(state.mode)
            picker.limit.setValue(state.limit)
            page.grid_scroll = 0
            page.arg = text
            self.pending_search = state
            picker.search(Path(text))
            if picker.run_btn.isEnabled():
                self.pending_search = None
            status.setText(picker.status.text())

        def choose(path):
            if path:
                query.setText(str(path))
                run()

        def browse():
            path, _ = QFileDialog.getOpenFileName(self, t("picker.choose_dialog_title"),
                self.host.settings.img_dir, t("picker.file_type_images") + " (*.png *.jpg *.jpeg *.webp)")
            choose(path)

        query.submitted.connect(lambda _: run())
        query.dropped.connect(choose)
        self.similar_run = button(t("picker.run"), run, True)
        self.similar_stop = button(t("classifier.stop"), picker.stop_btn.click)
        self.body.addWidget(row(query, button(t("common.browse"), browse), self.similar_run, self.similar_stop))
        self.body.addWidget(row(preset, mode, label(t("picker.top_label")), limit, None))
        self.body.addWidget(status)
        self.similar_run.setEnabled(picker.run_btn.isEnabled())
        self.similar_stop.setVisible(self.pending_search is state)
        if state.result and state.result.items:
            files = [path for _, path in state.result.items]
            self.make_grid(page, [(f"{score(raw):.2f}%  {path.name}", path) for raw, path in state.result.items],
                           lambda i: Page("photo", files, photo=files[i]))
        if auto:
            run()

    def matching(self, page, files):
        c, v = self.pane, self.viewer
        lib = v.collection
        if page.kind == "month":
            start = date.today().replace(day=1)
            files = [p for p in files if p in lib.info and lib.info[p][0].replace(day=1) == start]
        if page.filters:
            person, category, folder, day, world, end = (*page.filters, None)[:6]
            if person is not None:
                allowed = set(self.paths(self.members(person)))
                files = [p for p in files if p in allowed]
            if category is not None:
                allowed = {p for paths in c.groups.get(category, {}).values() for p in paths}
                files = [p for p in files if p in allowed]
            if folder is not None:
                allowed = set(v.groups.get(folder, []))
                files = [p for p in files if p in allowed]
            if day or end or world:
                legacy_day = len(page.filters) == 5
                files = [p for p in files if lib and p in lib.info
                         and (not (day or end) or lib.info[p][0] is not None)
                         and (not day or (str(lib.info[p][0]) == day if legacy_day else str(lib.info[p][0]) >= day))
                         and (not end or str(lib.info[p][0]) <= end)
                         and (not world or lib.info[p][1] == world)]
        words = page.query.casefold().split()
        if not words:
            return files
        labels = defaultdict(list)
        details = self.avatar_details_map()
        for g, (_, paths) in c.face_groups.items():
            text = self.avatar_search_text(g, details).casefold()
            if any(w in text for w in words):
                for p in paths:
                    labels[p].append(text)
        categories = {(top, sub): c.category_path((top, sub)) for top, subs in c.groups.items() for sub in subs}

        tag_labels = {}
        if get_language() == "ja":
            tag_labels = {tag: " ".join((tag, *v.tag_names.terms(tag))) for tag in v.tag_names.stringList()}

        def matches(p):
            tags = v._tag_index.get(p.absolute(), {})
            values = [str(p), categories.get(c.locations.get(p, ())[:2], ""),
                      *labels.get(p, ()), *(tag_labels.get(tag, tag) for tag in tags)]
            if lib and p in lib.info:
                values.extend(map(str, lib.info[p]))
            text = " ".join(values).casefold()
            return all(w in text for w in words)

        return [p for p in files if matches(p)]

    def link(self, caption, page):
        control = QPushButton(caption)
        def resolve():
            return replace(page() if callable(page) else page)

        control.clicked.connect(lambda: self.open(resolve()))
        control.setContextMenuPolicy(Qt.CustomContextMenu)

        def options(pos):
            menu = popup_menu(control)
            menu.addAction(title("new"), lambda: self.new_tab(resolve()))
            menu.addAction(title("window"), lambda: self.host.open_library_window(resolve()))
            menu.popup(control.mapToGlobal(pos))
            menu.aboutToHide.connect(menu.deleteLater)

        control.customContextMenuRequested.connect(options)
        return control

    def heading(self, text, *controls):
        self.body.addWidget(row(label(text, section=True), None, *controls))

    def render(self, *, previous=None):
        if self.avatar_details_panel is not None:
            panel = self.avatar_details_panel
            if isValid(panel) and not panel.flush() and getattr(panel, "page", None) is self.active.page:
                return
            self.avatar_details_panel = None
        if self.organizer is not None:
            self.organizer.finish_review()
            self.organizer = None
        if self.avatar_editor is not None:
            self.avatar_editor.dispose()
            self.avatar_editor = None
        page = self.active.page
        reuse = (previous is not None and previous.kind == page.kind == "person" and previous.arg == page.arg
                 and self.rendered_state == self.page_state() and page.arg in self.pane.face_groups)
        self.rendered_state = self.pending_state = self.page_state()
        self.tabs.setTabText(self.tabs.currentIndex(), self.caption(page))
        self.back.setEnabled(bool(self.active.past))
        self.forward.setEnabled(bool(self.active.future))
        self.search.setText(page.draft if page.draft is not None else page.query)
        self.filters.setChecked(bool(page.filters))
        self.toggle_filters()
        self.filter_chips(page)
        if page.filters:
            self.filters.setChecked(False)
            self.filter_bar.hide()
        if self.grid and isValid(self.grid):
            self.grid.images.replace([])
        self.gallery_view = None
        self.grid = None
        if reuse:
            keep_strip = previous.section == page.section and page.section in ("photos", "together")
            while self.body.count() > (2 if keep_strip else 1):
                item = self.body.takeAt(self.body.count() - 1)
                widget = item.widget()
                if widget:
                    widget.hide()
                    widget.deleteLater()
            self.quick.rootObject().setProperty("section", page.section)
            if not keep_strip:
                self.quick.rootObject().setProperty("compact", False)
            self.profile_body(page, keep_strip)
            if not self.grid and not self.gallery_view and not self.avatar_editor:
                self.body.addStretch(1)
            return
        self.work = page.kind in ("photo", "manage", "sentence")
        if self.detached and self.work:
            self.work = False
            if page.kind != "photo":
                self.host.open_work_page(replace(page))
                self.active.page = Page()
                self.render()
                return
        self.scroll.setVisible(not self.work)
        self.rail.sync()
        if not self.detached:
            self.host.show_workspace(page if self.work else None)
        # Keep the retiring Quick scene attached to its window until deletion.
        if self.page_layout.count():
            old = self.page_layout.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if self.work:
            return
        content = QWidget(self.scroll.widget())
        content.setObjectName("libraryPage")
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(36, 10, 36, 24)
        self.body.setSpacing(6 if self.compact else 12)
        if page.kind == "home":
            self.home()
        elif page.kind in COLLECTION_PAGES:
            self.collection_page(page)
        elif page.kind == "organize":
            self.organize_page(page)
        elif page.kind == "room":
            from crustel.ui.trophy_room import TrophyRoom
            self.heading(self.caption(page))
            room = TrophyRoom(self, open_photos=lambda paths: self.navigate(
                Page("subset", paths, section=t("hunt.pairs"))))
            self.body.addWidget(room, 1)
        elif page.kind == "similar":
            self.similar_page(page)
        elif page.kind == "settings":
            self.settings_page(page)
        elif page.kind == "people":
            self.people_page()
        elif page.kind == "person":
            if self.members(page.arg):
                self.profile(page)
            else:
                self.body.addWidget(label(t("viewer.no_images")))
        elif page.kind == "categories":
            self.categories()
        elif page.kind == "photo":
            from crustel.ui.image_grid import Photo
            number = page.arg.index(page.photo)
            previous = button("‹", lambda: move(-1))
            following = button("›", lambda: move(1))
            previous.setEnabled(number > 0)
            following.setEnabled(number + 1 < len(page.arg))
            filename = label(page.photo.name)
            filename.setTextFormat(Qt.PlainText)
            filename.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.body.addWidget(row(filename, button(title("similar"), lambda: self.similar(page.photo), True),
                                    button("×", lambda: self.travel(False))))
            photo = Photo()
            photo.preferences = self.host.preferences
            photo.faceClicked.connect(self.open_photo_person)
            photo.viewport().installEventFilter(self)
            photo.setMinimumHeight(300)
            photo.show_status()
            photo.backRequested.connect(lambda: self.travel(False))
            photo.closeRequested.connect(lambda: self.travel(False))
            self.body.addWidget(photo, 1)

            def loaded(image):
                if isValid(photo):
                    if image is None:
                        photo.show_status(failed=True)
                    else:
                        photo.show_image(image, self.viewer.visible_faces(page.photo), path=page.photo)

            def move(step):
                page.photo = page.arg[number + step]
                page.viewer = None
                self.render()

            left = IconButton("rotate_left", lambda: photo.turn(-90))
            right = IconButton("rotate_right", lambda: photo.turn(90))
            left.describe("viewer.rotate_left")
            right.describe("viewer.rotate_right")
            self.host.tasks.run(partial(decode, page.photo), loaded, lambda error: loaded(None))
            self.body.addWidget(row(label(f"{number + 1:,} / {len(page.arg):,}"), None, left, right, previous, following))
        else:
            files = self.matching(page, page.arg if page.kind == "subset" else self.viewer.all_image_files)
            self.heading(self.caption(page), *([self.link(title("sentence"), Page("sentence", query=page.query))]
                                               if page.query else []))
            self.gallery(page, files)
        if not self.grid and not self.gallery_view and not self.avatar_editor and page.kind not in ("room", "photo", "organize"):
            self.body.addStretch(1)
        self.page_layout.addWidget(content)
        content.show()
        QTimer.singleShot(0, self, lambda: self.scroll.verticalScrollBar().setValue(page.scroll)
                          if self.active.page is page else None)

    def quick_action(self, actions, key, mode):
        target = actions.get(key)
        if callable(target):
            target()
            return
        if not target:
            return
        if mode == 4:
            from PySide6.QtGui import QCursor
            menu = popup_menu(self)
            menu.addAction(title("new"), lambda: self.new_tab(replace(target)))
            menu.addAction(title("window"), lambda: self.host.open_library_window(replace(target)))
            menu.popup(QCursor.pos())
            menu.aboutToHide.connect(menu.deleteLater)
        elif mode == 3:
            self.host.open_library_window(replace(target))
        elif mode in (1, 2):
            self.new_tab(replace(target), mode == 2)
        else:
            opening_click = (self.quick.last_click if self.active.page.kind == "home"
                             and target.kind in ("photos", "month") else None)
            if target.kind == "photo":
                self.viewer.explore(None, None, target.photo)
            self.navigate(replace(target))
            if opening_click and self.gallery_view:
                self.gallery_view.opening_click = opening_click

    def pending_label(self):
        return title("auto") + "   ·   " + t("home.pending", n=len(self.viewer._pending_images))

    def photo_order_key(self, path):
        viewer = self.viewer
        info = viewer.collection.info if viewer.collection else {}
        day = info[path][0] if path in info else date.min
        taken = viewer.sort_data.get(path, (0,))[0]
        return day, taken, path.name.casefold(), path

    def home(self, refresh=False):
        from crustel.ui.quick_library import QuickSection
        v, c = self.viewer, self.pane
        lib = v.collection
        info = lib.info if lib else {}
        recent = sorted(v.all_image_files, key=self.photo_order_key, reverse=True)
        today = date.today()
        anniversary = [p for p in recent if p in info and info[p][0].year == today.year - 1
                       and (info[p][0].month, info[p][0].day) == (today.month, today.day)]
        images = {}
        routes = {"photos": Page("photos"), "month": Page("month"),
                  "room": Page("room"), "review": Page("organize", "review"),
                  "setup": self.open_settings, "organize": Page("organize")}

        def item(key, text):
            return {"id": key, "label": text}

        rank = {p: i for i, p in enumerate(recent)}
        groups = self.people()
        groups.sort(key=lambda ids: min((rank.get(p, len(rank)) for p in self.paths(ids)), default=len(rank)))
        people = []
        for ids in groups[:14]:
            g = ids[0]
            key = f"person{g}"
            people.append(item(key, c.face_title(g)))
            images[key] = self.portrait(g)
            routes[key] = Page("person", g)
        tiles = []
        for i, (key, tint) in enumerate(zip(("people", "categories", "worlds", "similar"),
                                            ("#635bac", "#237989", "#415ba1", "#9b517d"))):
            routes[key] = Page(key)
            hint = t("memory.world_count", n=len(lib.worlds)) if key == "worlds" else title(key + "_hint")
            tiles.append(dict(item(key, self.caption(routes[key])), detail=hint, tint=tint))
            if recent:
                images[key] = recent[(len(recent) * i) // 4]
        if people:
            images["people"] = images[people[0]["id"]]
        if lib.worlds:
            images["worlds"] = next((paths[0] for paths in lib.worlds.values() if paths), images.get("worlds"))
        links = []
        for key in HOME_LINKS:
            routes[key] = Page(key)
            links.append(item(key, self.caption(routes[key])))
        links.append(item("room", t("hunt.room")))
        from crustel.collection.discoveries import TROPHIES
        unlocked = len(lib.state.get("unlocked", [])) + len(lib.state.get("hunt", {}).get("unlocked", {}))
        details = {
            "favorites": t("home.item_count", n=len(lib.favorites)),
            "memories": t("memory.anniversary") if anniversary else t("memory.daily"),
            "folders": t("home.folder_total", n=len(v.groups)),
            "awards": f"{unlocked} / {9 + len(TROPHIES)}",
            "room": t("viewer.folder_count", count=len(lib.explored)),
        }
        for link in links:
            key = link["id"]
            link.update(detail=details[key], icon=collection_icon(key))
        photos = []
        for i, photo in enumerate(recent[:6]):
            key = f"recent{i}"
            photos.append(item(key, photo.name))
            images[key] = photo
            routes[key] = Page("photo", recent, photo=photo)
        closed = []
        for i, tab in enumerate(reversed(self.closed)):
            key = f"restore{i}"
            closed.append(item(key, self.caption(tab.page)))
            routes[key] = partial(self.reopen, tab)
        sections = [key for key, enabled in self.home_layout().items() if enabled]
        data = dict(sections=sections, sectionNames={key: title(key) for key in HOME_SECTIONS},
                    people=people, peopleTitle=title("recent_people"), peopleLink=title("people"),
                    explore=title("explore"), all=title("photos"), actions=tiles, links=links, recent=photos,
                    recentTitle=title("recent"), month=title("month"), organize=title("organize"),
                    tools=[item("organize", self.pending_label()),
                           item("people", t("faces.manage_avatars")), item("review", t("faces.review"))],
                    closedTitle=title("restore"), closed=closed)
        callback = partial(self.quick_action, routes)
        auto_columns = self.host.preferences.value("home/autoColumns", True, type=bool)
        if refresh:
            self.guide.update_progress(self)
            if self.editor is None:
                self.quick.rootObject().setProperty("autoColumns", auto_columns)
            self.quick.slideshow.rebuild(recent)
            self.quick.update_home(data, images, callback, self.host.tasks)
            return
        self.body.setContentsMargins(0, 0, 0, 0)
        self.editor = None
        self.build_guide()
        from crustel.ui.home_slideshow import Slideshow
        slideshow = Slideshow(self, recent)
        self.quick = QuickSection(self, "Home.qml", data, images, callback, slideshow=slideshow)
        self.quick.rootObject().setProperty("autoColumns", auto_columns)
        self.quick.rootObject().setProperty("viewportHeight", self.height())
        self.body.addWidget(self.quick)

    def organize_page(self, page):
        from crustel.ui.home_cards import Organizer
        self.heading(title("organize"), self.link(t("settings.title"), Page("settings")))
        self.organizer = Organizer(self, page.arg)
        self.body.addWidget(self.organizer, 1)

    def collection_page(self, page):
        v = self.viewer
        cards = v.shelf_cards(page.kind)
        controls = []
        searchable = page.kind in ("folders", "worlds")
        if searchable:
            worlds = page.kind == "worlds"
            order = ThemedComboBox()
            order.addItems([title("newest"), title("oldest"), title("world") if worlds else t("viewer.sort_folder"),
                            t("viewer.sort_count")])
            order.setCurrentIndex(page.order)
            order.activated.connect(lambda i: self.navigate(replace(page, order=i, grid_scroll=0)))
            search = QLineEdit()
            search.setClearButtonEnabled(True)
            search.setPlaceholderText(t("viewer.world_search") if worlds else title("folder_search"))
            search.setMaximumWidth(360)
            controls.extend([search, order])
            if page.order < 2:
                cards.sort(key=lambda card: max(map(self.photo_order_key, card.paths)), reverse=not page.order)
            elif page.order == 2:
                cards.sort(key=lambda card: card.title.casefold())
            else:
                cards.sort(key=lambda card: -len(card.paths))
        self.heading(f"{self.caption(page)}  ·  {len(cards):,}", *controls)
        if not cards:
            self.body.addWidget(label(t("memory.star_hint" if page.kind == "favorites" else "memory.empty"), muted=True))
            return
        photos = [card.paths[0] for card in cards if card.key.startswith("photo:")]

        def target(i):
            card = cards[i]
            if card.key.startswith("photo:"):
                return Page("photo", photos, photo=card.paths[0])
            return Page("subset", card.paths, section=card.title, folder=card.key if card.folder else "")

        self.make_grid(page, [(card.title, card.paths[0] if card.paths else None) for card in cards],
                       target, cards=cards)
        if searchable:
            grid = self.grid

            def filter_cards(text):
                term = text.strip().casefold()
                for i, card in enumerate(cards):
                    grid.setRowHidden(i, term not in (card.title + " " + card.key).casefold())
                grid.scrollToTop()
            search.textChanged.connect(filter_cards)

    def make_grid(self, page, items, target, *, cards=None, select=None, multiple=False):
        if not items:
            self.body.addWidget(label(t("viewer.no_images"), muted=True))
            return
        portraits = page.kind == "people" or page.section == "avatars"
        grid = self.grid = PortraitGrid(self.host.tasks) if portraits else ImageGrid(self.host.tasks, size=146)
        if multiple:
            grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        if cards:
            from crustel.ui.collection_cards import CardDelegate
            delegate = CardDelegate(grid, show_folder_path=page.kind == "folders")
            grid.setItemDelegate(delegate)
            grid.set_thumbnail_layout(QSize(256, 224), cards=True)

            def favorite(i):
                card = cards[i]
                if self.viewer._toggle_favorite_key(card.key):
                    card.favorite = card.key in self.viewer.collection.favorites
                    grid.viewport().update()

            delegate.favorite.connect(favorite)
        else:
            grid.setItemDelegate(GalleryDelegate(grid, portraits))
            if page.section == "avatars":
                grid.set_thumbnail_layout(QSize(108, 132) if self.compact else QSize(128, 152))
            else:
                grid.set_thumbnail_layout(QSize(174, 198 if portraits else 151))
        grid.setMinimumHeight(grid.gridSize().height() if page.section == "avatars" else 310)
        grid.setStyleSheet("QListView {background:transparent; border:0;}")
        grid.images.replace(items, cards=cards)
        grid.restore_zoom(page.zoom)
        grid.keep_scroll(page.grid_scroll)
        def activate(index):
            if select is not None:
                select(index.row())
                return
            entry = target(index.row())
            if entry.kind == "photo":
                if page.kind == "similar":
                    from crustel.ui.similarity_cards import score
                    result = page.picker.result
                    self.viewer.explore(grid, index, entry.photo, result, score(result.items[index.row()][0]))
                else:
                    self.viewer.explore(grid, index, entry.photo)
            self.open(entry)

        (grid.doubleClicked if multiple else grid.clicked).connect(activate)
        grid.entered.connect(lambda index: grid.setCursor(Qt.PointingHandCursor))
        QShortcut(QKeySequence("Return"), grid, context=Qt.WidgetShortcut,
                  activated=lambda: activate(grid.currentIndex()) if grid.currentIndex().isValid() else None)
        grid.setContextMenuPolicy(Qt.CustomContextMenu)

        def menu_at(pos):
            index = grid.indexAt(pos)
            if not index.isValid():
                return
            entry = target(index.row())
            menu = popup_menu(grid)
            self.rail.pin_action(menu, entry)
            if cards and cards[index.row()].world:
                from image_actions.vrchat import open_world
                menu.addAction(t("common.open_world"), partial(open_world, None, cards[index.row()].world))
            if page.kind == "similar":
                menu.addAction(t("picker.ctx_find_similar"), lambda: self.similar(entry.photo))
            menu.addAction(title("new"), lambda: self.new_tab(entry))
            menu.addAction(title("window"), lambda: self.host.open_library_window(entry))
            menu.popup(grid.viewport().mapToGlobal(pos))
            menu.aboutToHide.connect(menu.deleteLater)

        grid.customContextMenuRequested.connect(menu_at)
        grid.viewport().installEventFilter(self)
        self.grid_target = target
        self.body.addWidget(grid, 1)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if event.button() in (Qt.BackButton, Qt.ForwardButton):
                event.accept()
                self.travel(event.button() == Qt.ForwardButton)
                return True
            if (event.button() != Qt.MiddleButton or event.type() != QEvent.MouseButtonPress
                    or not self.grid or not isValid(self.grid) or watched is not self.grid.viewport()):
                return super().eventFilter(watched, event)
            index = self.grid.indexAt(event.position().toPoint())
            if index.isValid() and self.grid_target:
                self.new_tab(self.grid_target(index.row()), True)
            return True
        return super().eventFilter(watched, event)

    def unnamed_groups(self, section):
        c = self.pane
        for group, (name, paths) in c.face_groups.items():
            if paths and not (c.avatar_name(group) if section == "unnamed_avatars" else name).strip():
                yield group

    def naming_page(self, page):
        c = self.pane
        albums = c.face_groups
        avatar = page.section == "unnamed_avatars"
        groups = sorted(self.unnamed_groups(page.section), key=lambda g: -len(albums[g][1]))
        self.heading(f"{self.caption(page)}  ·  {len(groups):,}", self.link(title("organize"), Page("organize")))
        if not groups:
            self.body.addWidget(label(t("common.done"), muted=True))
            return
        field = QLineEdit()
        field.setObjectName("missingName")
        field.setPlaceholderText(t("faces.avatar_name" if avatar else "faces.person_name"))
        field.setMaximumWidth(400)
        current = label()
        notice = label(muted=True)
        selected = None

        def choose(i):
            nonlocal selected
            if selected != groups[i]:
                field.clear()
            selected = groups[i]
            page.selected = (selected,)
            notice.clear()
            current.setText(f"{c.avatar_title(selected)}  #{selected}")
            field.setFocus()

        def save():
            value = field.text().strip()
            if not value or selected is None:
                return
            if albums is not c.face_groups or selected not in albums:
                self.render()
                return
            if not c.run_btn.isEnabled() or c.face_load_job is not None:
                notice.setText(t("cache.busy"))
                return
            previous = c.avatar_name(selected) if avatar else albums[selected][0]
            if previous.strip():
                self.render()
                return
            if avatar:
                self.rename_avatar_preserving_details(albums, selected, value)
            else:
                c.rename_group(selected, value)
            if (c.avatar_name(selected) if avatar else albums[selected][0]) == value:
                page.grid_scroll = self.grid.verticalScrollBar().value()
                index = groups.index(selected)
                page.selected = (groups[index + 1] if index + 1 < len(groups) else groups[max(0, index-1)],)
                self.render()

        submit = button(t("common.save"), save, True)
        submit.setEnabled(False)
        field.textChanged.connect(lambda text: submit.setEnabled(bool(text.strip())))
        field.returnPressed.connect(save)
        self.body.addWidget(row(current, field, submit, notice, None))
        items = [(f"{c.avatar_title(g)}  ·  {len(albums[g][1]):,}", partial(self.portrait, g)) for g in groups]
        self.make_grid(page, items, lambda i: Page("person", groups[i]), select=choose)
        index = groups.index(page.selected[0]) if page.selected and page.selected[0] in groups else 0
        self.grid.setCurrentIndex(self.grid.images.index(index))
        choose(index)

    def people_page(self):
        if self.active.page.section in ("unnamed_people", "unnamed_avatars"):
            self.naming_page(self.active.page)
            return
        groups = self.people()
        c = self.pane
        page = self.active.page
        order = self.host.preferences.value("home/people_order", 0, type=int)
        order = order if 0 <= order <= 6 else 0
        sort = ThemedComboBox()
        sort.setObjectName("peopleSort")
        sort.setAccessibleName(t("faces.sort"))
        sort.addItems([title("people_order_default"), title("people_order_most"), t("faces.fewest"),
                       title("people_order_name_asc"), title("people_order_name_desc"),
                       t("faces.taken"), t("faces.taken_asc")])
        sort.setCurrentIndex(order)

        def change_order(index):
            self.host.preferences.setValue("home/people_order", index)
            page.grid_scroll = 0
            self.render()

        sort.activated.connect(change_order)
        info = self.viewer.collection.info if self.viewer.collection else {}
        entries = []
        for ids in groups:
            paths = self.paths(ids)
            latest = (max((info[p][0] for p in paths if p in info and info[p][0]), default=None)
                      if order in (5, 6) else None)
            entries.append((ids[0], len(paths), latest))
        if order == 0:
            entries.sort(key=lambda entry: (not c.face_groups[entry[0]][0], -entry[1], entry[0]))
        elif order in (1, 2):
            entries.sort(key=lambda entry: (entry[1] if order == 2 else -entry[1], entry[0]))
        elif order in (3, 4):
            entries.sort(key=lambda entry: name_key(c.face_title(entry[0])), reverse=order == 4)
            entries.sort(key=lambda entry: not c.face_groups[entry[0]][0])
        else:
            entries.sort(key=lambda entry: (entry[2] is None,
                                            (entry[2] or date.min).toordinal() * (-1 if order == 5 else 1),
                                            entry[0]))
        self.heading(title("people"), sort, self.link(t("faces.merge"), Page("organize", "suggest")),
                     self.link(t("faces.review"), Page("organize", "review")))
        self.make_grid(self.active.page, [(f"{c.face_title(g)}  ·  {count:,}", partial(self.portrait, g))
                                         for g, count, _ in entries], lambda i: Page("person", entries[i][0]))

    def categories(self):
        c = self.pane
        self.heading(title("categories"), self.link(title("auto"), Page("organize")))
        entries = [(c.category_path((top, sub)), paths) for top, subs in c.groups.items()
                   for sub, paths in subs.items() if paths]
        self.make_grid(self.active.page, [(f"{text}  ·  {len(paths):,}", paths[0]) for text, paths in entries],
                       lambda i: Page("subset", entries[i][1], section=entries[i][0]))

    def gallery(self, page, files):
        files = list(files)
        if page.order == 2:
            files.sort(key=lambda p: p.name.casefold())
        else:
            files.sort(key=self.photo_order_key, reverse=not page.order)
        order = ThemedComboBox()
        order.addItems([title("newest"), title("oldest"), t("viewer.sort_filename")])
        order.setCurrentIndex(page.order)
        order.activated.connect(lambda i: self.navigate(replace(page, order=i, grid_scroll=0)))
        self.heading(t("viewer.folder_count", count=len(files)), order)
        if not files:
            self.body.addWidget(label(t("viewer.no_images"), muted=True))
            return
        from crustel.ui.quick_library import QuickGallery

        def activate(key, mode):
            path = files[int(key)]
            if mode == 5:
                self.similar(path)
                return
            if page.section == "cover" and mode == 0:
                self.save_cover(page, path)
                return
            target = Page("photo", files, photo=path)
            if mode == 4:
                from PySide6.QtGui import QCursor
                menu = popup_menu(self)
                menu.addAction(title("new"), lambda: self.new_tab(target))
                menu.addAction(title("window"), lambda: self.host.open_library_window(target))
                menu.addAction(title("similar"), lambda: self.similar(path))
                menu.addAction(t("memory.favorites"), lambda: self.viewer._toggle_favorite_key("photo:" + str(path)))
                albums = self.pane.face_groups
                groups = list(dict.fromkeys(face.group for face in getattr(albums, "faces", {}).get(path, ())
                                            if face.group in albums))
                if groups:
                    choices = submenu(menu, t("faces.select_similar")) if len(groups) > 1 else menu
                    members = self.members(page.arg) if page.kind == "person" else ()
                    for group in groups:
                        caption = (f"{self.pane.avatar_title(group)}  #{group}" if len(groups) > 1
                                   else t("faces.select_similar"))
                        person = page.arg if group in members else group
                        entry = Page("person", person, section="edit", selected=(group,))
                        choices.addAction(caption, partial(self.navigate, entry))
                if page.kind == "person":
                    menu.addAction(title("cover"), lambda: self.save_cover(page, path))
                menu.aboutToHide.connect(menu.deleteLater)
                menu.popup(QCursor.pos())
            else:
                self.quick_action({key: target}, key, mode)

        self.gallery_view = QuickGallery(self, page, files, activate)
        if page.kind == "person":
            header = self.quick.rootObject()
            self.gallery_view.rootObject().compact.connect(lambda value: header.setProperty("compact", value)
                                                           if isValid(header) else None)
        self.body.addWidget(self.gallery_view, 1)

    def cover_key(self, group):
        return f"profiles/{self.host.settings.db_path()}/{group}"

    def save_cover(self, page, photo):
        page.section = "photos"
        self.host.layout_store.setValue(self.cover_key(page.arg), str(photo))
        self.render()

    def profile(self, page):
        c, lib = self.pane, self.viewer.collection
        ids = self.members(page.arg)
        files = self.paths(ids)
        days = Counter(lib.info[p][0] for p in files if p in lib.info)
        cover = Path(self.host.layout_store.value(self.cover_key(page.arg), ""))
        if cover not in files:
            cover = next((p for p in files if "photo:" + str(p) in lib.favorites), files[0])
        span = f"{min(days)}   —   {max(days)}" if days else ""
        from crustel.ui.quick_library import QuickSection
        from PySide6.QtGui import QCursor
        sections = ("photos", "avatars", "together", "stats", "merge_person")
        images = {"cover": cover, "portrait": self.portrait(page.arg)}
        def section_page(key):
            return replace(self.active.page, section=key, grid_scroll=0)

        routes = {}
        routes.update(photo=Page("photo", files, photo=cover),
                      portrait=Page("manage", page.arg, section="cover"))
        data = dict(title=c.face_title(page.arg), name=c.face_groups[page.arg][0],
                    details="    ·    ".join(filter(None, (t("viewer.folder_count", count=len(files)),
                                                          t("home.avatar_count", n=len(ids)), span))),
                    change=title("cover"), icon=t("faces.cover"), manage=t("faces.select_similar"),
                    section=page.section, sections=[dict(id=k, label=title(k)) for k in sections])

        def options():
            menu = popup_menu(self)
            menu.addAction(title("merge_person"), lambda: self.navigate(section_page("merge_person")))
            menu.addAction(t("faces.person_name"), header.rootObject().editName)
            menu.addAction(t("faces.cover"), lambda: self.navigate(routes["portrait"]))
            menu.addAction(title("cover"), lambda: self.navigate(section_page("cover")))
            menu.addAction(t("faces.merge"), lambda: self.open(Page("manage", page.arg, section="merge")))
            menu.addAction(t("faces.similar"), lambda: self.open(Page("manage", page.arg, section="similar")))
            menu.addAction(t("faces.review"), lambda: self.open(Page("organize", "review")))
            menu.addAction(title("new"), lambda: self.new_tab(replace(self.active.page)))
            menu.addAction(t("faces.delete_group") + f"  #{page.arg}", lambda: c.delete_face(page.arg))
            menu.popup(QCursor.pos())
            menu.aboutToHide.connect(menu.deleteLater)

        routes["more"] = options
        def activate(key, mode):
            if key == "manage":
                if self.avatar_editor and not mode:
                    self.avatar_editor.manual.click()
                else:
                    chosen = tuple(g for g in self.active.page.selected if g in ids)
                    self.quick_action({key: replace(section_page("edit"), selected=chosen[:1])}, key, mode)
            elif key in sections or key == "cover":
                self.quick_action({key: section_page(key)}, key, mode)
            else:
                self.quick_action(routes, key, mode)

        header = self.quick = QuickSection(self, "Profile.qml", data, images, activate)
        header.rootObject().renamed.connect(partial(self.rename_person, page, ids))
        self.body.addWidget(header)
        self.profile_body(page)

    def profile_body(self, page, keep_strip=False):
        c = self.pane
        ids = self.members(page.arg)
        files = self.paths(ids)
        if page.section in ("edit", "auto", "merge_avatars"):
            from crustel.ui.avatar_editor import AvatarEditor
            selected_groups = tuple(g for g in page.selected if g in ids)
            group = selected_groups[0] if selected_groups else page.arg
            action, page.section = page.section, "edit"
            header = self.quick.rootObject()
            header.setProperty("compact", True)
            header.setProperty("section", "avatars")
            editor = self.avatar_editor = AvatarEditor(c, group, embedded=True,
                                                      rename_avatar=self.rename_avatar_preserving_details)
            self.body.addWidget(editor, 1)

            def selected(current):
                page.selected = (current,)
                if page.arg not in c.face_groups:
                    page.arg = current

            def leave():
                if self.avatar_editor is editor and self.active.page is page:
                    self.navigate(replace(page, section="photos", selected=(), grid_scroll=0))

            editor.groupChanged.connect(selected)
            editor.finished.connect(leave, Qt.QueuedConnection)
            if action == "auto":
                editor.suggest.click()
            elif action == "merge_avatars":
                editor.merge_avatars(preselected=selected_groups if len(selected_groups) > 1 else ())
            return
        if page.section == "merge_person":
            self.merge_person_page(page, ids)
            return
        if page.section == "stats":
            lib = self.viewer.collection
            days = Counter(lib.info[p][0] for p in files if p in lib.info)
            self.stats(files, days, ids)
            return
        if page.section == "cover":
            self.heading(title("cover"))
            self.gallery(page, files)
            return
        if page.section == "together":
            allowed = set(files)
            others = []
            portraits = {}
            albums = c.face_groups
            for group in self.people():
                if page.arg not in group:
                    shared = {p for g in group for p in albums[g][1] if p in allowed}
                    if shared:
                        others.append((group[0], shared))
                        if not keep_strip:
                            portraits[group[0]] = partial(self.shared_portrait, albums, group, shared)
            others.sort(key=lambda pair: -len(pair[1]))
            if not keep_strip:
                self.chips(page, [(g, c.face_title(g), len(paths)) for g, paths in others], True, portraits)
            for g, paths in others:
                if g in page.friends:
                    allowed.intersection_update(paths)
            if not page.friends:
                allowed = set().union(*(shared for _, shared in others))
            files = [p for p in files if p in allowed]
        elif page.section == "avatars":
            from crustel.ui.avatar_details import AvatarDetailsPanel

            def edit(g, section="edit"):
                selected = page.selected if section == "merge_avatars" and len(page.selected) > 1 else (g,)
                return replace(page, section=section, selected=selected, grid_scroll=0)

            def current():
                return page.selected[0] if page.selected else page.arg

            manual = self.link(t("faces.select_similar"), lambda: edit(current()))
            manual.setObjectName("selectedAvatarManual")
            auto = self.link(t("faces.auto_split"), lambda: edit(current(), "auto"))
            auto.setObjectName("selectedAvatarAuto")
            merge = self.link(t("faces.merge_avatars"), lambda: edit(current(), "merge_avatars"))
            merge.setObjectName("selectedAvatarMerge")
            detach = button(title("detach_avatar"), lambda: self.detach_avatars(page, page.selected, ids))
            detach.setObjectName("detachSelectedAvatars")
            detach.setToolTip(title("detach_avatar_hint"))
            selected_count = label(muted=True)
            self.quick.rootObject().setProperty("compact", True)
            self.body.addWidget(row(label(t("home.avatar_count", n=len(ids)), muted=True),
                                    selected_count, manual, auto, merge, detach, None))
            hint = label(title("avatar_select_hint"), muted=True)
            hint.setWordWrap(True)
            self.body.addWidget(hint)
            initial = tuple(g for g in page.selected if g in ids) or (page.arg,)
            self.make_grid(page, [(f"{c.avatar_name(g) or c.face_title(g)}  ·  {len(c.face_groups[g][1])}",
                                   self.portrait(g)) for g in ids], lambda i: edit(ids[i]), multiple=True)
            grid = self.grid
            grid.setObjectName("avatarSelectionGrid")

            def update_captions():
                if not isValid(grid) or self.grid is not grid or grid.images.rowCount() != len(ids):
                    return
                for i, group in enumerate(ids):
                    if group not in c.face_groups:
                        continue
                    caption = f"{c.avatar_name(group) or c.face_title(group)}  ·  {len(c.face_groups[group][1])}"
                    _, source = grid.images.items[i]
                    grid.images.items[i] = caption, source
                    index = grid.images.index(i)
                    grid.images.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.ToolTipRole])

            panel = self.avatar_details_panel = AvatarDetailsPanel(self, update_captions)
            panel.page = page
            splitter = QSplitter(Qt.Horizontal)
            splitter.setObjectName("avatarDetailsSplit")
            splitter.setChildrenCollapsible(False)
            self.body.removeWidget(grid)
            splitter.addWidget(grid)
            splitter.addWidget(panel)
            splitter.setStretchFactor(0, 3)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([800, 320])
            self.body.addWidget(splitter, 1)

            def selection_changed():
                if self.grid is not grid or self.active.page is not page or grid.images.rowCount() != len(ids):
                    return
                chosen = tuple(ids[index.row()] for index in sorted(grid.selectedIndexes(),
                                                                    key=lambda index: index.row()))
                if not panel.set_groups(chosen):
                    with QSignalBlocker(grid.selectionModel()):
                        grid.clearSelection()
                        for g in panel.groups:
                            if g in ids:
                                grid.selectionModel().select(grid.images.index(ids.index(g)), QItemSelectionModel.Select)
                    return
                page.selected = chosen
                count = len(page.selected)
                selected_count.setText(t("faces.selected_count", count=count))
                single = count == 1
                manual.setEnabled(single)
                auto.setEnabled(single and len(c.face_groups[current()][1]) > 1)
                merge.setEnabled(count > 0 and len(ids) > 1)
                detach.setEnabled(count > 0 and bool(name_key(c.face_groups[page.arg][0]))
                                  and c.run_btn.isEnabled() and c.face_load_job is None)

            model = grid.selectionModel()
            for g in initial:
                if g in ids:
                    index = grid.images.index(ids.index(g))
                    model.select(index, QItemSelectionModel.Select)
            if initial[0] in ids:
                model.setCurrentIndex(grid.images.index(ids.index(initial[0])), QItemSelectionModel.NoUpdate)
            model.selectionChanged.connect(selection_changed)
            selection_changed()
            grid.keep_scroll(page.grid_scroll)
            return
        else:
            if not keep_strip:
                self.chips(page, [(g, c.avatar_name(g) or c.face_title(g), len(c.face_groups[g][1])) for g in ids])
            if page.selected:
                files = self.paths(set(page.selected).intersection(ids))
        self.strip.rootObject().setProperty("selection", list(page.friends if page.section == "together" else page.selected))
        self.gallery(page, self.matching(page, files) if page.filters else files)

    def detach_avatars(self, page, selected, ids):
        """Remove the person association, keeping each avatar and its detections intact."""
        from crustel.analysis import face_groups
        if self.avatar_details_panel is not None and not self.avatar_details_panel.flush():
            return
        c = self.pane
        albums = c.face_groups
        selected = tuple(dict.fromkeys(selected))
        person = name_key(albums.get(page.arg, ("", ()))[0])
        revision = self.face_revision

        def valid():
            return (self.active.page is page and albums is c.face_groups and revision == self.face_revision
                    and c.run_btn.isEnabled() and c.face_load_job is None
                    and bool(person) and bool(selected) and set(selected) <= set(ids)
                    and ids == self.members(page.arg)
                    and all(g in albums and name_key(albums[g][0]) == person for g in selected))

        if not valid():
            return
        if QMessageBox.question(self, title("detach_avatar"),
                                t("home.detach_avatar_confirm", count=len(selected)),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not valid():
            return
        try:
            face_groups.rename_groups(c.settings, selected, "")
        except Exception as error:
            c.face_error(error)
            return
        remaining = [g for g in ids if g not in selected]
        for g in selected:
            albums[g] = "", albums[g][1]
        # A person page is addressed by one of its avatar IDs. Keep the old
        # person's page open if any members remain, even if its original ID left.
        if remaining:
            page.arg = page.arg if page.arg in remaining else remaining[0]
            page.selected = (page.arg,)
            page.grid_scroll = 0
        else:
            self.active.page = Page("people", section="unnamed_people", selected=selected[:1])
        if c.avatar_parent in selected:
            c.avatar_parent = remaining[0] if remaining else None
        c.last_merge = None
        c.refresh_edited_faces(remaining[:1] or list(selected))
        self.render()

    def merge_person_page(self, page, ids):
        from crustel.analysis import face_groups

        c = self.pane
        albums = c.face_groups
        candidates = [group for group in self.people() if page.arg not in group]
        if not candidates:
            self.body.addWidget(label(title("no_merge_target")))
            return
        counts = {group[0]: len(self.paths(group)) for group in candidates}
        candidates.sort(key=lambda group: (not albums[group[0]][0], -counts[group[0]]))
        cards = {g: (f"{c.face_title(g)}  ·  {count:,}", partial(self.portrait, g)) for g, count in counts.items()}
        search = QLineEdit()
        search.setObjectName("mergeSearch")
        search.setPlaceholderText(title("merge_search"))
        search.setClearButtonEnabled(True)
        search.setToolTip(title("merge_tag_hint"))
        unnamed = QCheckBox(t("faces.unnamed"))
        unnamed.setObjectName("mergeUnnamed")
        direction = ThemedComboBox()
        direction.setObjectName("mergeDirection")
        direction.addItems([title("merge_push"), title("merge_pull")])
        self.body.addWidget(row(direction, search, unnamed))
        grid = self.grid = PortraitGrid(self.host.tasks)
        grid.setObjectName("personMergeGrid")
        grid.setItemDelegate(GalleryDelegate(grid, True))
        grid.set_thumbnail_layout(QSize(146, 170))
        grid.setMinimumHeight(200)
        grid.setSelectionMode(grid.SelectionMode.ExtendedSelection)
        grid.viewport().installEventFilter(self)
        self.grid_target = None
        summary = label(title("merge_hint"))
        summary.setTextFormat(Qt.PlainText)
        summary.setWordWrap(True)
        name = QLineEdit()
        name.setObjectName("mergeName")
        name.setPlaceholderText(t("faces.person_name"))
        name.hide()
        confirm = button(title("merge_person"), lambda: apply_merge(), primary=True)
        confirm.setObjectName("mergePerson")
        confirm.setMinimumSize(144, 44)
        confirm.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        confirm.setEnabled(False)
        name.setMaximumWidth(240)
        self.body.addWidget(row(confirm, name, summary))
        self.body.addWidget(grid, 1)
        visible = []
        selected = []
        source_name = albums[page.arg][0].strip()
        names = {name_key(n) for n, _ in albums.values() if n}

        searchable = {}
        details = self.avatar_details_map()

        def search_text(group):
            if group not in searchable:
                # Image tags are suggestions, not verified attributes of the face.
                # Include translations and manually linked avatar details.
                tags = {tag for path in albums[group][1]
                        for tag in self.viewer._tag_index.get(path.absolute(), {})}
                terms = set(tags)
                for tag in tags:
                    terms.update(self.viewer.tag_names.terms(tag))
                searchable[group] = name_key(" ".join((self.avatar_search_text(group, details), str(group),
                                                       " ".join(terms))))
            return searchable[group]

        def filter_people(text):
            if albums is not c.face_groups or revision != self.face_revision:
                self.render()
                return
            selected.clear()
            confirm.setEnabled(False)
            name.hide()
            summary.setText(title("merge_hint"))
            key = name_key(text)
            visible[:] = [group for group in candidates
                          if not (unnamed.isChecked() and albums[group[0]][0])
                          and (not key or any(all(word in search_text(g) for word in key.split())
                                              for g in group))]
            grid.images.replace([cards[group[0]] for group in visible])
            grid.scrollToTop()

        def destination():
            return page.arg if direction.currentIndex() == 1 else selected[0][0]

        def validate():
            if not selected:
                return
            key = name_key(name.text())
            target = destination()
            selected_name = albums[selected[0][0]][0].strip()
            anonymous = not source_name and not name.text().strip() and not selected_name
            available = key not in names or key in (name_key(source_name), name_key(selected_name))
            valid = anonymous or (bool(key) and available)
            confirm.setEnabled(valid)
            count = t("faces.selected_count", count=len(selected))
            result = name.text().strip() or c.face_title(target)
            if not albums[target][0] and name.text().strip():
                result = f"{c.face_title(target)} ({result})"
            summary.setText(f"{c.face_title(page.arg)} + {count}  →  {result}\n"
                            + (title("merge_unnamed") if anonymous else title("merge_hint" if valid else "merge_name")))

        def choose():
            if albums is not c.face_groups or self.grid is not grid:
                return
            rows = {index.row() for index in grid.selectedIndexes()}
            chosen = {visible[i][0]: visible[i] for i in sorted(rows)}
            previous = selected[0] if selected else None
            selected[:] = [chosen.pop(group[0]) for group in selected if group[0] in chosen]
            selected.extend(chosen.values())
            selected.sort(key=lambda group: not albums[group[0]][0].strip())
            if not selected:
                confirm.setEnabled(False)
                name.hide()
                summary.setText(title("merge_hint"))
                return
            target_name = albums[destination()][0].strip()
            if target_name or not previous or name.isHidden() or previous != selected[0]:
                name.setText(target_name or source_name or albums[selected[0][0]][0].strip())
            name.setVisible(not target_name)
            validate()

        def apply_merge():
            if not selected or self.active.page is not page:
                return
            target = destination()
            if (albums is not c.face_groups or c.face_load_job is not None or not c.run_btn.isEnabled()
                    or ids != self.members(page.arg)
                    or any(set(group) != set(self.members(group[0])) for group in selected)
                    or self.face_revision != revision):
                self.render()
                return
            value = name.text().strip()
            groups = ids + [g for group in selected for g in group]
            try:
                if value:
                    face_groups.rename_groups(c.settings, groups, value)
                    for group in groups:
                        albums[group] = value, albums[group][1]
                else:
                    c.last_merge = face_groups.merge(c.settings, groups, target)
                    albums.combine(groups, target)
            except Exception as error:
                summary.setText(str(error))
                return
            c.refresh_edited_faces([target])
            self.active.page = Page("person", target)
            self.render()

        revision = self.face_revision
        search.textChanged.connect(filter_people)
        unnamed.toggled.connect(lambda: filter_people(search.text()))
        name.textChanged.connect(validate)
        direction.currentIndexChanged.connect(choose)
        grid.selectionModel().selectionChanged.connect(choose)
        filter_people("")

        def rank(vectors):
            scores = {}
            for ref in ids:
                for group, score in face_groups.similarity_scores(vectors, ref).items():
                    scores[group] = max(scores.get(group, -2), score)
            return vectors, [max((scores.get(g, -2) for g in group), default=-2) for group in candidates]

        def ranked(result):
            if (not isValid(grid) or self.grid is not grid or albums is not c.face_groups
                    or revision != self.face_revision):
                return
            vectors, scores = result
            if vectors and albums.vectors is None:
                albums.vectors = vectors
                albums.representatives.clear()
            ordered = [group for _, group in sorted(zip(scores, candidates), key=lambda pair: -pair[0])]
            if ordered != candidates:
                candidates[:] = ordered
                # Don't move the chosen target or discard a name being edited.
                if not selected:
                    filter_people(search.text())

        if len(candidates) > 1:
            vectors = albums.vectors
            settings = c.settings
            self.host.tasks.run(
                lambda: rank(vectors if vectors is not None else face_groups.group_vectors(settings, albums)),
                ranked, lambda error: None)

    def rename_person(self, page, ids, value):
        c = self.pane
        if not c.run_btn.isEnabled() or ids != self.members(page.arg):
            return
        if len(ids) == 1:
            c.rename_group(ids[0], value)
        else:
            from crustel.analysis import face_groups
            try:
                face_groups.rename_groups(c.settings, ids, value.strip())
            except Exception as error:
                c.face_error(error)
                return
            c.load_faces()
        self.render()

    def shared_portrait(self, albums, group, shared):
        from heapq import nlargest
        from crustel.ui.face_covers import FaceCover

        # The first avatar may never appear alongside this person.
        samples = nlargest(4, shared)
        faces = [(path, face, getattr(albums, "stamps", {}).get(path)) for path in samples
                 for face in getattr(albums, "faces", {}).get(path, ())
                 if face.group in group]
        if not faces:
            return [self.portrait(group[0]), *samples] if group[0] in self.pane.face_groups else samples
        from crustel.analysis.avatar_features import cache_version
        settings = self.host.settings
        cache = settings.cache_path() / "avatar_features.sqlite3"
        version = cache_version(settings.face_encoder, settings.face_detector)
        crops = [FaceCover(cache, version, (item,)) for item in faces]
        cover = albums.representatives.get(faces[0][1].group)
        return [*crops, *([cover] if cover else []), *samples]

    def chips(self, page, entries, friends=False, portraits=None):
        from crustel.ui.quick_library import QuickSection
        albums = self.pane.face_groups
        items = [dict(id="all", label=t("common.all"), count="",
                      editable=False, all=True)]
        images = {}
        groups = {}
        for group, text, count in entries:
            key = f"group{group}"
            images[key] = portraits[group] if portraits else self.portrait(group)
            items.append(dict(id=key, group=group, editable=not friends, label=text,
                              all=False, alias=self.pane.avatar_name(group),
                              count=t("viewer.folder_count", count=count)))
            groups[key] = group

        def toggle(key, mode):
            current = self.active.page
            if friends and key in groups and mode:
                self.quick_action({key: Page("person", groups[key])}, key, mode)
                return
            if not friends and key in groups and mode == 4:
                from PySide6.QtGui import QCursor
                menu = popup_menu(self)
                menu.addAction(title("avatar_details"), lambda: self.navigate(
                    replace(current, section="avatars", selected=(groups[key],), grid_scroll=0)))
                menu.aboutToHide.connect(menu.deleteLater)
                menu.popup(QCursor.pos())
                return
            values = list(current.friends if friends else current.selected)
            group = groups.get(key)
            if key == "all":
                values.clear()
            elif group in values:
                values.remove(group)
            else:
                values.append(group)
            target = replace(current, **{"friends" if friends else "selected": tuple(values)}, grid_scroll=0)
            self.quick_action({key: target}, key, mode)

        bar = self.strip = QuickSection(self, "Faces.qml", {"entries": items, "friends": friends}, images, toggle)
        if not friends:
            bar.rootObject().renamed.connect(partial(self.rename_avatar, albums))
        self.body.addWidget(bar)

    def avatar_details_map(self):
        try:
            data = json.loads(self.host.preferences.value("avatars/details", "{}"))
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            return {}

    def avatar_details(self, group, data=None):
        local = getattr(self.pane.face_groups, "avatar_details", {}).get(group)
        if local is not None:
            return dict(local)
        alias = name_key(self.pane.avatar_name(group))
        data = self.avatar_details_map() if data is None else data
        details = data.get(alias, {}) if alias else {}
        return details if isinstance(details, dict) else {}

    def avatar_search_text(self, group, data=None):
        details = self.avatar_details(group, data)
        return " ".join((self.pane.avatar_title(group), details.get("original", ""), details.get("features", "")))

    def save_avatar_details(self, groups, updates, *, new_name=None):
        from crustel.analysis import avatar_matching, face_groups
        c = self.pane
        albums = c.face_groups
        if (not groups or any(g not in albums for g in groups)
                or not c.run_btn.isEnabled() or c.face_load_job is not None):
            return False
        if new_name is not None and len(groups) == 1:
            self.rename_avatar_preserving_details(albums, groups[0], new_name)
            if c.avatar_name(groups[0]) != new_name:
                return False
        data = self.avatar_details_map()
        local = {}
        shared = set()
        for group in groups:
            alias = name_key(c.avatar_name(group))
            if not updates:
                continue
            if not alias or avatar_matching.unsorted(alias) or group in albums.avatar_details:
                entry = dict(self.avatar_details(group, data))
                entry.update(updates)
                local[group] = {key: entry.get(key, "") for key in ("original", "features")}
            else:
                shared.add(alias)
        if local:
            try:
                face_groups.save_avatar_group_details(c.settings, local)
            except Exception as error:
                c.face_error(error)
                return False
            albums.avatar_details.update(local)
        for alias in shared:
            previous = data.get(alias, {})
            entry = dict(previous) if isinstance(previous, dict) else {}
            entry.update(updates)
            if any(entry.values()):
                data[alias] = entry
            else:
                data.pop(alias, None)
        if shared:
            self.host.preferences.setValue("avatars/details", json.dumps(data, ensure_ascii=False))
        return True

    def rename_avatar_preserving_details(self, albums, group, text):
        text = text.strip()
        if group not in albums or albums is not self.pane.face_groups:
            return
        old_alias = name_key(self.pane.avatar_name(group))
        details = None
        if old_alias != name_key(text) and group not in albums.avatar_details:
            previous = self.avatar_details(group)
            if any(previous.get(key, "") for key in ("original", "features")):
                details = {key: previous.get(key, "") for key in ("original", "features")}
        self.pane.save_avatar_name(albums, group, text, preserve_details=details)

    def rename_avatar(self, albums, group, text):
        self.rename_avatar_preserving_details(albums, group, text)
        self.render()

    def stats(self, files, days, ids):
        lib = self.viewer.collection
        worlds = Counter(lib.info[p][1] for p in files if p in lib.info and lib.info[p][1])
        from crustel.ui.home_cards import AvatarChart, AvatarLegend, calendar_card, card
        summary, box = card(quiet=True)
        box.addWidget(row(label(t("viewer.folder_count", count=len(files)), section=True), None,
                          label(t("memory.days", n=len(days))), label(t("home.avatar_count", n=len(ids)))))
        if worlds:
            world, visits = worlds.most_common(1)[0]
            name = label(lib.world_name(world))
            name.setWordWrap(True)
            box.addWidget(row(label(title("world"), muted=True), name, None,
                              label(t("viewer.folder_count", count=visits))))
        self.body.addWidget(summary)
        if days:
            self.body.addWidget(calendar_card(days, quiet=True))

        panel, layout = card(quiet=True)
        layout.addWidget(label(title("avatar_breakdown"), section=True))
        counts = [len(self.pane.face_groups[g][1]) for g in ids]
        chart = AvatarChart(counts)
        names = [self.pane.avatar_name(g) or self.pane.face_title(g) for g in ids]
        legend = AvatarLegend(names, counts)
        layout.addWidget(row(chart, legend))
        self.body.addWidget(panel)
