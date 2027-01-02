# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""PySide6 viewer and image details."""
from dataclasses import dataclass
from datetime import date
from functools import partial
from html import escape
from pathlib import Path
import re
from threading import Event
from time import monotonic

from PySide6.QtCore import QDate, QEvent, QFile, QLocale, QPoint, QSize, QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QShortcut, QKeySequence, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QCalendarWidget, QCompleter, QFrame, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QScrollArea, QMessageBox, QSizePolicy, QStyle,
    QHBoxLayout, QPushButton, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget,
)

import image_actions
from image_actions.vrchat import open_world
from crustel.ui.popup_menu import popup_menu
from crustel.collection.memory_collection import Card, Collection, scan_library
from crustel.ui.collection_cards import CardDelegate, CollectionNotice, LevelToast
from crustel.collection.discoveries import combo, discover, level
from crustel.core.app_logic import scan_images_and_groups
from crustel.core.library_cache import local_stat
from crustel.core.i18n_manager import folder_title, get_language, t
from crustel.ui.image_grid import ImageGrid, Photo, decode
from crustel.core.image_metadata import read_image_metadata
from crustel.core.image_tags import matching_images
from crustel.core.tag_aliases import japanese_terms
from crustel.ui.qt_support import AnalysisLog, IconButton, ManualButton, show_popup, ThemedComboBox, ThumbnailZoom, YesNoDialog, button, image_menu, invoke, label, row


VRCHAT_CAPTURE = re.compile(
    r"VRChat_(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2}(?:\.\d{3})?)(?:_\d+x\d+)?",
    re.IGNORECASE,
)


def thumbnail_caption(path, badge=""):
    capture = VRCHAT_CAPTURE.fullmatch(path.stem)
    if capture:
        date, time = capture.groups()
        return f"{badge}{date.replace('-', '/')}\n{time.replace('-', ':')}"
    return f"{badge.strip()}\n{path.name}" if badge else path.name


SHELVES = ("memories", "worlds", "awards", "favorites")
CARD_MODES = ("folders", *SHELVES)


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date

    def __str__(self):
        return str(self.start) if self.start == self.end else f"{self.start} – {self.end}"


class PhotoCalendar(QCalendarWidget):
    """Mark days that have photos without formatting every date in the library."""
    def __init__(self, parent):
        super().__init__(parent)
        self.days = set()
        self.period = None
        self.anchor = None
        self.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.setDateEditEnabled(False)

    def paintCell(self, painter, rect, day):
        super().paintCell(painter, rect, day)
        value = day.toPython()
        if self.period and self.period.start <= value <= self.period.end:
            color = self.palette().highlight().color()
            color.setAlpha(65)
            painter.fillRect(rect, color)
        if value in self.days:
            painter.save()
            painter.setPen(Qt.NoPen)
            palette = self.palette()
            painter.setBrush(palette.highlightedText() if day == self.selectedDate() else palette.highlight())
            painter.drawEllipse(QPoint(rect.center().x(), rect.bottom() - 3), 2, 2)
            painter.restore()


class ShelfButton(QPushButton):
    """Draw the navigation symbols on a 24-unit grid."""

    def __init__(self, mode, callback):
        super().__init__()
        self.setFixedSize(34, 34)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda checked: callback())
        path = self.symbol = QPainterPath()
        if mode == "folders":
            path.moveTo(2, 5)
            for x, y in [(9, 5), (12, 8), (22, 8), (22, 20), (2, 20)]:
                path.lineTo(x, y)
            path.closeSubpath()
        elif mode == "memories":
            path.addRoundedRect(3, 5, 18, 16, 2, 2)
            path.moveTo(3, 10)
            path.lineTo(21, 10)
            for x in (8, 16):
                path.moveTo(x, 3)
                path.lineTo(x, 7)
        elif mode == "worlds":
            path.addEllipse(2, 2, 20, 20)
            path.addEllipse(8, 2, 8, 20)
            path.moveTo(2, 12)
            path.lineTo(22, 12)
        elif mode == "awards":
            path.moveTo(6, 4)
            path.lineTo(18, 4)
            path.cubicTo(18, 19, 6, 19, 6, 4)
            for x, edge in ((6, 1), (18, 23)):
                path.moveTo(x, 6)
                path.cubicTo(edge, 5, edge, 12, 12 + (x - 12) * .75, 12)
            path.moveTo(12, 15)
            path.lineTo(12, 21)
            path.moveTo(8, 21)
            path.lineTo(16, 21)
        elif mode == "favorites":
            path.moveTo(12, 21)
            path.cubicTo(-8, 8, 7, -1, 12, 7)
            path.cubicTo(17, -1, 32, 8, 12, 21)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(5, 5)
        palette = self.palette()
        color = palette.highlightedText() if self.isChecked() else palette.buttonText()
        painter.setPen(QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(self.symbol)


class TagNames(QStringListModel):
    """Keep the English tag in EditRole while matching bilingual display labels."""

    def __init__(self, parent):
        super().__init__(parent)
        self.translations = {}

    def terms(self, name):
        return japanese_terms(name) or ((self.translations[name],) if name in self.translations else ())

    def data(self, index, role=Qt.DisplayRole):
        original = super().data(index, role)
        if role == Qt.DisplayRole and original:
            terms = self.terms(original)
            if terms:
                return f"{original}  ·  {' / '.join(terms)}"
        return original


class TagCompleter(QCompleter):
    prefix = ""
    suffix = ""

    def splitPath(self, text):
        match = re.search(r"[^\s]*$", text)
        start = match.start() + int(match.group().startswith("-"))
        self.prefix = text[:start]
        self.suffix = ""
        return [text[start:]]

    def pathFromIndex(self, index):
        return self.prefix + index.data(Qt.EditRole) + self.suffix


class ChipStrip(QScrollArea):
    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        delta = event.angleDelta()
        bar.setValue(bar.value() - (delta.y() or delta.x()) // 2)
        event.accept()


class TagInput(QLineEdit):
    editedTags = Signal(tuple)

    def __init__(self):
        super().__init__()
        self.tags = ()
        self.strip = ChipStrip(self)
        self.strip.setFrameShape(QFrame.NoFrame)
        self.strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.strip.setStyleSheet("QScrollArea, QScrollArea > QWidget { background: transparent; }")
        self.clear_tags = QPushButton("×", self)
        self.clear_tags.setStyleSheet("padding:0; border:0; font-weight:bold")
        self.clear_tags.clicked.connect(self.clear_all)
        self.set_chips((), ())

    def clear_all(self):
        self.clear()
        self.editedTags.emit(())

    def set_chips(self, tags, labels):
        self.tags = tags
        self.setClearButtonEnabled(not tags)
        self.clear_tags.setVisible(bool(tags))
        self.clear_tags.setToolTip(t("faces.clear_all"))
        self.strip.setVisible(bool(tags))
        old = self.strip.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        if tags:
            content = QWidget()
            content.setAutoFillBackground(False)
            layout = QHBoxLayout(content)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(3)
            for i, (tag, caption) in enumerate(zip(tags, labels)):
                negative = tag.startswith("-")
                color = "#a33243" if negative else "#2459a6"
                chip = QFrame()
                chip.setStyleSheet(f"QFrame {{background:{color};border-radius:5px}}"
                                   "QPushButton {background:transparent;color:white;border:0;padding:0 4px}"
                                   "QPushButton:hover {background:rgba(255,255,255,45)}")
                buttons = QHBoxLayout(chip)
                buttons.setContentsMargins(0, 0, 0, 0)
                buttons.setSpacing(0)
                toggle = QPushButton(("− " if negative else "✓ ") + caption.replace("&", "&&"))
                toggle.setToolTip(tag.removeprefix("-"))
                toggle.clicked.connect(partial(self.flip, i))
                remove = QPushButton("×")
                remove.setToolTip(t("runtime.remove"))
                remove.clicked.connect(partial(self.remove, i))
                for control in (toggle, remove):
                    control.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
                    control.setCursor(Qt.PointingHandCursor)
                buttons.addWidget(toggle)
                buttons.addWidget(remove)
                layout.addWidget(chip)
            self.strip.setWidget(content)
            content.setAutoFillBackground(False)
            content.adjustSize()
        self.position_chips()
        if tags:
            bar = self.strip.horizontalScrollBar()
            bar.setValue(bar.maximum())

    def position_chips(self):
        width = min(self.strip.widget().width(), max(25, self.width() - 72)) if self.tags else 0
        if self.tags:
            self.strip.widget().setFixedHeight(max(1, self.height() - 6))
        self.strip.setGeometry(4, 3, width, self.height() - 6)
        self.clear_tags.setGeometry(self.width() - 21, 1, 20, self.height() - 2)
        self.setTextMargins(width, 0, 20 if self.tags else 0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.position_chips()

    def flip(self, i):
        tag = self.tags[i]
        replacement = tag[1:] if tag.startswith("-") else "-" + tag
        self.editedTags.emit(self.tags[:i] + (replacement,) + self.tags[i+1:])

    def remove(self, i):
        self.editedTags.emit(self.tags[:i] + self.tags[i+1:])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Backspace and not self.text() and self.tags:
            self.remove(len(self.tags) - 1)
            return
        super().keyPressEvent(event)


class FaceNameEdit(QLineEdit):
    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.key() == Qt.Key_Escape:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.deleteLater()


class ViewerPane(QGroupBox):
    outerHistoryRequested = Signal(bool)
    semantic_progress = Signal(object, object)
    semantic_scope = Signal(object, object, int, str)
    similar = Signal(object)
    explored = Signal()
    indexing = Signal(int, int)
    images_loaded = Signal()
    imageTrashed = Signal(object)
    photoFavoritesChanged = Signal()
    libraryPhotoChanged = Signal(object)
    libraryGalleryRequested = Signal(object, str)
    libraryPersonRequested = Signal(int)

    def __init__(self, tasks, classifier):
        super().__init__()
        self.tasks = tasks
        self.classifier = classifier
        self.all_image_files = []
        self.image_files = []
        self.groups = {}
        self._tag_index = {}
        self._visible_tags = []
        self._result_tags = ()
        self._search_result_badges = {}
        self.mode = "grid"
        self.folder = None
        self.current_idx = -1
        self.history = []
        self.forward = []
        self.scan_id = self.metadata_id = 0
        self.photo_job = self.metadata_job = None
        self.photo_requests = {}
        self.photo_key = None
        self.prefetch_timer = QTimer(self)
        self.prefetch_timer.setSingleShot(True)
        self.prefetch_timer.timeout.connect(self.prefetch_photos)
        self.callbacks = []
        self.back_btn = IconButton("back", self.navigate_back)
        self.next_btn = IconButton("forward", self.navigate_forward)
        self.folders_btn = ShelfButton("folders", self.show_folders)
        self.combo = ThemedComboBox()
        self.combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.combo.setMinimumWidth(80)
        self.combo.currentTextChanged.connect(self.combo.setToolTip)
        self.combo.activated.connect(self._on_folder_filter_changed)
        self.toggle = IconButton("view", self.switch_mode)
        self.sort_btn = button("", self.show_sort_menu)
        self.sort_btn.setCursor(Qt.PointingHandCursor)
        self.photo_order = self.folder_order = ""
        self.sort_data = {}
        self.semantic_stop = None
        self.semantic_mode = QCheckBox()
        self.semantic_mode.toggled.connect(self.search_mode_changed)
        self.semantic_progress.connect(self.update_semantic_progress)
        self.semantic_scope.connect(self.show_semantic_scope)
        self.semantic_status = button("", self.cancel_semantic)
        self.semantic_status.hide()
        self.log = AnalysisLog()
        self.log_btn = self.log.toggle
        self.semantic_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.tag_input = TagInput()
        self.tag_input.editedTags.connect(self.edit_tags)
        self.tag_input.setMinimumWidth(84)
        self.tag_input.setClearButtonEnabled(True)
        self.tag_names = TagNames(self)
        self.tag_candidates = TagCompleter(self.tag_names, self)
        self.tag_candidates.setCompletionRole(Qt.DisplayRole)
        self.tag_candidates.setCaseSensitivity(Qt.CaseInsensitive)
        self.tag_candidates.setFilterMode(Qt.MatchContains)
        self.tag_input.setCompleter(self.tag_candidates)
        self.tag_candidates.activated[str].connect(partial(self.search_tag, append=True))
        self.tag_input.returnPressed.connect(partial(self.search_tag, append=True))
        self.tag_button = IconButton("search", partial(self.search_tag, append=True))
        self.tag_button.setProperty("primary", True)
        self.date_btn = IconButton("calendar", self.choose_dates)
        self.date_popup = QFrame(self, Qt.Popup)
        self.date_popup.setFrameShape(QFrame.StyledPanel)
        self.calendar = PhotoCalendar(self.date_popup)
        self.calendar.clicked.connect(self.show_day)
        self.calendar.activated.connect(self.show_day)
        self.range_btn = button("", self.reset_range)
        self.range_btn.setCheckable(True)
        self.today_btn = button("", self.show_today)
        self.date_status = label()
        self.all_dates = button("", self.show_all_dates)
        calendar_layout = QVBoxLayout(self.date_popup)
        calendar_layout.setContentsMargins(5, 5, 5, 5)
        calendar_layout.addWidget(self.calendar)
        calendar_layout.addWidget(self.date_status)
        calendar_layout.addWidget(row(self.range_btn, self.today_btn, self.all_dates))
        self.date_btn.setEnabled(False)
        self.tag_feedback = label(muted=True)
        self.tag_feedback.hide()
        self.tag_input.textChanged.connect(self.tag_feedback.hide)
        self.crumb = label(heading=True)
        self.world_input = QLineEdit()
        self.world_input.setClearButtonEnabled(True)
        self.world_input.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.world_input.textChanged.connect(self.filter_worlds)
        self.crumb_count = label(muted=True)
        self.analysis_count = label(muted=True)
        self.analysis_count.hide()
        self.analysis_remaining = label(muted=True)
        self.analysis_remaining.hide()
        self.classifier.remaining_changed.connect(self.show_remaining)
        self._pending_images = set()
        self._rebuild_index = None
        self._changed_folders = set()
        self.analysis_timer = QTimer(self)
        self.analysis_timer.setSingleShot(True)
        self.analysis_timer.timeout.connect(self.refresh_analysis_cards)
        self.classifier.state_changed.connect(self.sync_analysis_count)
        self.crumb_count.setObjectName("crumbCount")
        self.crumb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.meta_btn = IconButton("info", self.show_metadata)
        self.favorite_btn = button("♡", self.toggle_photo_favorite)
        self.favorite_btn.setCheckable(True)
        self.favorite_btn.setFixedSize(24, 24)
        self.favorite_btn.setStyleSheet("padding: 0; border-radius: 12px;")
        self.photoFavoritesChanged.connect(self.refresh_photo_favorite)
        self.summary = label(muted=True)
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.metadata = QTextBrowser()
        self.metadata_popup = QFrame(self, Qt.Popup)
        self.metadata_popup.setFrameShape(QFrame.StyledPanel)
        meta_layout = QVBoxLayout(self.metadata_popup)
        meta_layout.setContentsMargins(6, 6, 6, 6)
        meta_layout.addWidget(self.metadata)
        self.metadata.setOpenLinks(False)
        self.metadata.anchorClicked.connect(self._open_link)
        self.tags = QTextBrowser()
        self.tags.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tag_more = button("", self.toggle_tags)
        self.tag_more.setObjectName("tagMore")
        self.tag_more.setCursor(Qt.PointingHandCursor)
        self.tag_more.hide()
        self.tags_expanded = False
        self.tag_scroll = 0
        self.tag_width = 0
        self.tags.setOpenLinks(False)
        self.tags.anchorClicked.connect(lambda url: self._open_tag(
            int(url.path()), combine=bool(QApplication.keyboardModifiers() & Qt.ControlModifier),
            exclude=bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)))
        self.tag_label = label(muted=True)
        self.translate_tags = QPushButton()
        self.translate_tags.setCheckable(True)
        self.translate_tags.setStyleSheet("padding: 1px 5px;")
        self.translate_tags.toggled.connect(self.update_tag_translation)
        self.classifier.translated_tags.connect(self.receive_tag_translations)
        self.tag_help = ManualButton("tags")
        self.category_title = label(muted=True)
        self.category_label = label()
        self.category_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.category_label.setTextFormat(Qt.RichText)
        self.category_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.category_label.linkActivated.connect(self.open_current_category)
        self.classifier.categories_changed.connect(self.refresh_category)

        self.details = QWidget()
        self.details.setObjectName("imageDetails")
        self.details.setAttribute(Qt.WA_StyledBackground)
        block = QGridLayout(self.details)
        block.setContentsMargins(10, 7, 10, 7)
        block.setHorizontalSpacing(12)
        block.setVerticalSpacing(5)
        block.setColumnStretch(1, 1)
        block.addWidget(self.meta_btn, 0, 0)
        block.addWidget(self.summary, 0, 1)
        block.addWidget(self.favorite_btn, 0, 2, Qt.AlignRight | Qt.AlignVCenter)
        block.addWidget(self.category_title, 1, 0, Qt.AlignCenter)
        block.addWidget(self.category_label, 1, 1, 1, 2)
        block.addWidget(row(self.tag_label, self.translate_tags, self.tag_help), 2, 0, Qt.AlignHCenter | Qt.AlignTop)
        block.addWidget(self.tags, 2, 1)
        block.addWidget(self.tag_more, 2, 2, Qt.AlignTop)
        self.tags.setObjectName("imageTags")
        self.tags.document().setDocumentMargin(0)
        self.details.hide()
        self.stack = QStackedWidget()
        self.grid = ImageGrid(tasks, size=136, icon_height=77)
        self.scroll_date = QLabel(self.grid.viewport())
        self.scroll_date.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.scroll_date.setStyleSheet("background: rgba(20, 26, 36, 225); color: white;"
                                       "padding: 5px 9px; border-radius: 6px; font-weight: bold;")
        self.scroll_date.hide()
        self.date_hide = QTimer(self)
        self.date_hide.setSingleShot(True)
        self.date_hide.timeout.connect(self.scroll_date.hide)
        bar = self.grid.verticalScrollBar()
        bar.valueChanged.connect(self.show_scroll_date)
        bar.sliderPressed.connect(self.show_scroll_date)
        bar.sliderReleased.connect(lambda: self.date_hide.start(800))
        self.grid.quick_search = True
        self.grid.searchRequested.connect(self.similar.emit)
        self.returning_to_photo = False
        self.single_scroll = None
        self.reveal_timer = QTimer(self)
        self.reveal_timer.setSingleShot(True)
        self.reveal_timer.timeout.connect(self.reveal_current)
        self.grid.verticalScrollBar().rangeChanged.connect(self.grid_range_changed)
        self.grid.verticalScrollBar().actionTriggered.connect(self.cancel_reveal)
        self.grid.zoomStarted.connect(self.cancel_reveal)
        self.grid.selectionModel().currentChanged.connect(self.cancel_reveal)
        self.grid.images.modelAboutToBeReset.connect(self.cancel_reveal)
        self.thumbnail_height = 77 + 2 * self.grid.fontMetrics().height() + 10
        self.grid.setWordWrap(False)
        self.collection = None
        self.indexing.connect(self.show_index_progress)
        self.scan_count = 0
        self.cards = []
        self.card_delegate = CardDelegate(self.grid)
        self.card_delegate.favorite.connect(self.toggle_favorite)
        self.shelves = {key: ShelfButton(key, partial(self.show_shelf, key)) for key in SHELVES}
        self.navigation = {"folders": self.folders_btn, **self.shelves}
        self.world_btn = button("", self.visit_world)
        self.world_btn.hide()
        self.notice = CollectionNotice()
        self.level_toast = LevelToast()
        self.photo = Photo()
        self.rename_hover = QShortcut(QKeySequence("F2"), self.photo)
        self.rename_hover.setAutoRepeat(False)
        self.rename_hover.setEnabled(False)
        self.rename_hover.activated.connect(self.edit_hovered_face)
        self.add_hover = QShortcut(QKeySequence("F3"), self.photo)
        self.add_hover.setAutoRepeat(False)
        self.add_hover.setEnabled(False)
        self.add_hover.activated.connect(partial(self.edit_hovered_face, add=True))
        self.classifier.faces_changed.connect(self.refresh_face_labels)
        self.rotate_left = IconButton("rotate_left", lambda: self.photo.turn(-90))
        self.rotate_right = IconButton("rotate_right", lambda: self.photo.turn(90))
        self.face_toggle = QCheckBox()
        self.face_toggle.setChecked(True)
        self.face_toggle.setFocusPolicy(Qt.NoFocus)
        self.face_toggle.toggled.connect(self.refresh_face_labels)
        self.photo.faceClicked.connect(self.open_photo_face)
        self.rotation_controls = row(self.face_toggle, self.rotate_left, self.rotate_right)
        self.rotation_controls.setEnabled(False)
        self.photo.readyChanged.connect(self.rotation_controls.setEnabled)
        for btn in (self.rotate_left, self.rotate_right):
            btn.setFocusPolicy(Qt.NoFocus)
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.photo)
        # Scroll-area viewports can consume side buttons before the main window sees them.
        for area in (self.grid, self.photo, self.tags, self.metadata):
            area.viewport().installEventFilter(self)
        self.grid.chosen.connect(self.select)
        self.grid.clicked.connect(self.explore_thumbnail)
        self.grid.backRequested.connect(self.back_btn.click)
        self.grid.doubleClicked.connect(lambda index: self.open_at(index.row()))
        self.grid.menuRequested.connect(self.context)
        self.grid.deleteRequested.connect(self.trash_current)
        self.photo.deleteRequested.connect(self.trash_current)
        self.photo.closeRequested.connect(self.switch_mode)
        self.photo.backRequested.connect(self.back_btn.click)
        self.photo.menuRequested.connect(lambda pos: self.context(self.current_idx, pos))
        self.status = label(muted=True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.prev_image = button("‹", lambda: self.move_image(-1))
        self.next_image = button("›", lambda: self.move_image(1))
        for control in (self.prev_image, self.next_image):
            control.setProperty("photoArrow", True)
        self.find_btn = button("", self.find)
        outer = QVBoxLayout(self)
        self.library_photo = False
        self.photo_name = label()
        self.photo_name.setTextFormat(Qt.PlainText)
        self.photo_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.photo_like = button("♡", self.toggle_photo_favorite)
        self.photo_like.setObjectName("photoLike")
        self.photo_similar = button("", self.find, True)
        self.photo_similar.setObjectName("photoSimilar")
        self.photo_info = IconButton("info")
        self.photo_info.setCheckable(True)
        self.photo_close = button("×", self.switch_mode)
        self.photo_close.setObjectName("photoClose")
        self.photo_header = row(self.photo_name, self.photo_similar, self.photo_like, self.photo_info, self.photo_close)
        self.photo_header.hide()
        outer.addWidget(self.photo_header)
        self.normal_view = QWidget()
        outer.addWidget(self.normal_view)
        layout = QVBoxLayout(self.normal_view)
        layout.setContentsMargins(0, 0, 0, 0)
        self.avatar_editor = None
        classifier.edit_avatar.connect(self.edit_avatar)
        toolbar = row(self.back_btn, self.next_btn, self.combo, self.semantic_mode, self.tag_input,
                      self.tag_button, self.date_btn, self.toggle)
        toolbar.layout().setSpacing(3)
        toolbar.layout().setStretchFactor(self.combo, 2)
        toolbar.layout().setStretchFactor(self.tag_input, 3)
        layout.addWidget(toolbar)
        layout.addWidget(self.tag_feedback)
        body = QHBoxLayout()
        sidebar = QVBoxLayout()
        sidebar.setSpacing(5)
        for btn in self.navigation.values():
            sidebar.addWidget(btn)
        sidebar.addStretch()
        self.manual = ManualButton("viewer", self)
        body.addLayout(sidebar)
        content = QVBoxLayout()
        self.photo_mode = button("", lambda: self.switch_mode() if self.mode == "single" else None)
        self.photo_mode.setCheckable(True)
        self.photo_mode.setAutoExclusive(True)
        self.photo_mode.setChecked(True)
        self.avatar_mode = button("", self.open_selected_avatar)
        self.view_modes = row(self.photo_mode, self.avatar_mode)
        self.view_modes.layout().setSpacing(2)
        self.view_modes.hide()
        crumb_row = row(self.crumb, self.world_input, self.analysis_count,
                        self.analysis_remaining, self.crumb_count, self.view_modes, self.sort_btn)
        content.addWidget(crumb_row)
        content.addWidget(self.notice)
        self.info_row = row(self.details)
        self.photo_info.toggled.connect(self.info_row.setVisible)
        content.addWidget(self.info_row)
        content.addWidget(self.stack, 1)
        body.addLayout(content, 1)
        layout.addLayout(body, 1)
        self.zoom_controls = ThumbnailZoom(self.grid)
        layout.addWidget(self.semantic_status)
        layout.addWidget(row(self.status, self.world_btn, self.prev_image, self.next_image,
                             self.find_btn, self.zoom_controls, self.rotation_controls))
        logs = QWidget()
        log_layout = QVBoxLayout(logs)
        log_layout.setContentsMargins(0, 0, 0, 0)
        self.log.add_to(log_layout)
        layout.addWidget(logs)
        self.professional_controls = (toolbar, crumb_row, logs, self.manual, *self.navigation.values())
        for key, callback in [("Alt+Left", self.navigate_back), ("Alt+Right", self.navigate_forward),
                              ("Left", lambda: self.move_image(-1)), ("Right", lambda: self.move_image(1)),
                              ("Esc", self.switch_mode)]:
            shortcut = QShortcut(QKeySequence(key), self.photo if "+" not in key else self)
            if "+" not in key:
                shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.refresh_language()

    def open_photo_face(self, group):
        if self.library_photo:
            self.libraryPersonRequested.emit(group)
        else:
            self.classifier.open_face(group)

    def set_library_photo(self, enabled):
        if self.library_photo == enabled:
            return
        self.library_photo = enabled
        for widget in self.professional_controls:
            widget.setVisible(not enabled)
        self.photo_header.setVisible(enabled)
        self.find_btn.setVisible(not enabled)
        self.info_row.setVisible(not enabled or self.photo_info.isChecked())
        self.setTitle("" if enabled else t("viewer.title"))
        self.refresh_photo_style()

    def refresh_photo_style(self):
        from crustel.ui.library_chrome import photo_style
        self.setStyleSheet(photo_style(QApplication.palette().window().color().lightness() < 128)
                           if self.library_photo else "")

    def open_selected_avatar(self):
        pane = self.classifier
        selected = pane.chosen_faces()
        if len(selected) == 1:
            pane.split_avatar(pane.face_keys.index(selected[0]))

    def edit_avatar(self, group):
        from crustel.ui.avatar_editor import AvatarEditor
        if not getattr(self.classifier.face_groups, "covers", {}).get(group):
            QMessageBox.information(self, t("faces.edit"), t("faces.split_minimum"))
            return
        self.close_avatar_editor()
        self.avatar_editor = AvatarEditor(self.classifier, group)
        self.avatar_editor.finished.connect(self.close_avatar_editor)
        self.normal_view.hide()
        self.layout().addWidget(self.avatar_editor)
        self.avatar_editor.grid.setFocus()

    def close_avatar_editor(self):
        if self.avatar_editor is not None:
            self.avatar_editor.hide()
            self.avatar_editor.dispose()
            self.avatar_editor = None
            self.normal_view.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.manual.move(self.width() - self.manual.width() - 10, 6)

    def show_help(self):
        focus = QApplication.focusWidget()
        if focus in (self.tag_help, self.tags, self.tag_button, self.tag_input) and not self.semantic_mode.isChecked():
            self.tag_help.show_help()
        else:
            self.manual.show_help()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.MouseMove, QEvent.Leave, QEvent.Hide) and watched is self.photo.viewport():
            self.rename_hover.setEnabled(kind == QEvent.MouseMove and
                                         self.photo.face_at(event.position().toPoint()) is not None)
            self.add_hover.setEnabled(self.rename_hover.isEnabled())
        if kind == QEvent.Resize and watched is self.tags.viewport():
            self.layout_tags()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease):
            button = event.button()
            if button in (Qt.BackButton, Qt.ForwardButton):
                if kind != QEvent.MouseButtonRelease:
                    forward = button == Qt.ForwardButton
                    if not (self.forward if forward else self.history):
                        self.outerHistoryRequested.emit(forward)
                    elif button == Qt.BackButton:
                        self.navigate_back()
                    else:
                        self.navigate_forward()
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def refresh_language(self):
        self.photo_mode.setText(t("faces.photos"))
        self.avatar_mode.setText(t("faces.edit"))
        self.sync_analysis_count()
        self.zoom_controls.refresh_language()
        self.setTitle("" if self.library_photo else t("viewer.title"))
        self.photo_info.describe("viewer.metadata")
        self.photo_close.setToolTip(t("common.back"))
        self.photo_like.setToolTip(t("memory.favorites"))
        self.back_btn.describe("common.back")
        self.update_sort_label()
        self.next_btn.describe("common.forward")
        for key, btn in self.navigation.items():
            title = t("viewer.bc_folders" if key == "folders" else "memory."+key)
            btn.setToolTip(title)
            btn.setAccessibleName(title)
        self.world_btn.setText(t("common.open_world"))
        self.meta_btn.describe("viewer.metadata")
        self.face_toggle.setText(t("viewer.face_boxes"))
        self.face_toggle.setToolTip(t("viewer.face_hint"))
        self.rotate_left.describe("viewer.rotate_left")
        self.rotate_right.describe("viewer.rotate_right")
        self.favorite_btn.setToolTip(t("memory.favorites"))
        self.favorite_btn.setAccessibleName(t("memory.favorites"))
        self.log_btn.refresh_language()
        self.manual.refresh_language()
        self.semantic_mode.setText(t("viewer.semantic"))
        self.world_input.setPlaceholderText(t("viewer.world_search"))
        self.world_input.setAccessibleName(t("viewer.world_search"))
        self.search_mode_changed()
        self.date_btn.setAccessibleName(t("viewer.dates"))
        self.all_dates.setText(t("common.all"))
        self.range_btn.setText(t("viewer.date_range"))
        self.today_btn.setText(t("viewer.today"))
        self.calendar.setLocale(QLocale(get_language().replace("-", "_")))
        self.date_btn.setToolTip(t("viewer.date_hint"))
        self.tag_feedback.hide()
        self.category_title.setText(t("viewer.category"))
        self.tag_label.setText(t("viewer.tags"))
        self.translate_tags.setText(t("viewer.translate_tags"))
        self.translate_tags.setVisible(get_language() == "ja")
        if self.translate_tags.isChecked():
            self.update_tag_translation()
        self.tag_help.refresh_language()
        self.find_btn.setText(t("viewer.to_similar"))
        self.photo_similar.setText(t("home.similar"))
        self.photo_similar.setToolTip(t("home.similar"))
        self.refresh_folders()
        self.render()

    def show_scroll_date(self):
        bar = self.grid.verticalScrollBar()
        if self.mode not in ("grid", "folders") or not bar.isVisible() or not self.collection:
            return
        viewport = self.grid.viewport()
        cell = self.grid.gridSize()
        index = self.grid.indexAt(QPoint(max(1, cell.width() // 2), 1))
        if not index.isValid() or index.row() >= len(self.image_files):
            return
        path = self.image_files[index.row()]
        record = self.collection.info.get(path)
        if not record:
            self.scroll_date.hide()
            return
        day = record[0]
        text = self.calendar.locale().toString(QDate(day.year, day.month, day.day), t("viewer.scroll_date"))
        self.scroll_date.setText(text)
        self.scroll_date.adjustSize()
        height = self.scroll_date.height()
        y = QStyle.sliderPositionFromValue(bar.minimum(), bar.maximum(), bar.value(),
                                           max(0, viewport.height() - height))
        self.scroll_date.move(max(0, viewport.width() - self.scroll_date.width() - 6), y)
        self.scroll_date.raise_()
        self.scroll_date.show()
        self.date_hide.stop()
        if not bar.isSliderDown():
            self.date_hide.start(800)

    def update_sort_label(self):
        order = self.folder_order if self.mode == "folders" else self.photo_order
        self.sort_btn.setVisible(self.mode not in SHELVES)
        if self._search_result_badges:
            text = t("viewer.bc_search")
        elif order:
            text = ("↓ " if order.startswith("-") else "↑ ") + t("viewer.sort_" + order.lstrip("-")) + "  ▾"
        else:
            text = t("viewer.sort") + " · " + t("sort.initial") + "  ▾"
        self.sort_btn.setText(text)
        self.sort_btn.setToolTip(t("viewer.sort"))
        self.sort_btn.setAccessibleName(t("viewer.sort") + " " + text)

    def show_sort_menu(self):
        folders = self.mode == "folders"
        keys = ("folder", "count", "taken") if folders else ("filename", "taken", "modified", "size")
        current = self.folder_order if folders else self.photo_order
        menu = popup_menu(self)
        for key in keys:
            if menu.actions():
                menu.addSeparator()
            for prefix, arrow in (("", "↑"), ("-", "↓")):
                value = prefix + key
                action = menu.addAction(f"{arrow}  {t('viewer.sort_' + key)}")
                action.setCheckable(True)
                action.setChecked(current == value)
                action.triggered.connect(lambda checked=False, v=value: self.set_order(v))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.sort_btn.mapToGlobal(self.sort_btn.rect().bottomLeft()))

    def set_order(self, order):
        if self.mode == "folders":
            name = list(self.groups)[self.current_idx] if self.current_idx >= 0 else None
            self.folder_order = order
            self.order_groups()
            self.refresh_folders()
            if name is not None:
                self.current_idx = list(self.groups).index(name)
        else:
            self.photo_order = order
            self.order_photos()
            self.single_scroll = None
        self.render()

    def order_groups(self):
        if not self.folder_order:
            return
        field = self.folder_order.lstrip("-")

        def rank(item):
            name, paths = item
            if field == "count":
                return len(paths)
            if field == "taken":
                return max(self.sort_data.get(p, (0,))[0] for p in paths)
            return name.casefold()

        self.groups = dict(sorted(self.groups.items(), key=rank, reverse=self.folder_order.startswith("-")))

    def order_photos(self, *, keep=True):
        if self.library_photo:
            return  # Keep the originating gallery's order, including similarity ranking.
        if (not self.photo_order or not self.image_files or self.mode in CARD_MODES
                or self._search_result_badges):
            return
        current = self.image_files[self.current_idx] if keep and self.current_idx >= 0 else None
        field = self.photo_order.lstrip("-")
        column = {"taken": 0, "modified": 1, "size": 2}.get(field)

        def rank(path):
            if column is None:
                return path.name.casefold()
            return self.sort_data.get(path, (0, 0, 0))[column]

        self.image_files = sorted(self.image_files, key=rank, reverse=self.photo_order.startswith("-"))
        if current is not None:
            self.current_idx = self.image_files.index(current)

    def refresh_folders(self):
        self.combo.clear()
        self.combo.addItem(t("common.all"))
        for name, files in self.groups.items():
            self.combo.addItem(f"{folder_title(name)} ({len(files):,})", name)

    def reload(self, root, cache):
        self.close_avatar_editor()
        self.sort_data = {}
        self.cancel_semantic()
        self.date_popup.hide()
        self.date_btn.setEnabled(False)
        self.scan_id += 1
        scan_id = self.scan_id
        roots = root if isinstance(root, tuple) else (Path(root),)
        self.root = roots[0] if roots else None
        self.collection = Collection(cache, roots)
        self.grid.explored = self.collection.explored
        self.scan_count = 0
        self.cards = []
        self.notice.hide()
        self.history.clear()
        self.forward.clear()
        self.grid.images.icons.clear()
        self.groups = {}
        self.all_image_files = []
        self.sync_analysis_count()
        self.apply(("grid", None, [], -1, {}, ()))
        self.world_input.clear()
        self.combo.clear()
        self.log.clear()
        if not roots:
            self.collection.ready = True
            self.status.setText(t("settings.no_folder"))
            return
        self.status.setText(t("viewer.collecting"))
        self.log.appendPlainText(t("viewer.collecting"), "scan")

        def loaded(result):
            if scan_id != self.scan_id:
                return
            files, _, groups = result
            self.log.appendPlainText(t("viewer.count_suffix", count=len(files)), "scan")
            self.groups = dict(groups)
            self.order_groups()
            self.all_image_files = files
            folders = len(groups) > 1 or (groups and files[0].parent != self.root)
            self.mode = "folders" if folders else "grid"
            self.image_files = [paths[0] for paths in self.groups.values()] if folders else files
            self.current_idx = 0 if files else -1
            self.order_photos(keep=False)
            self.refresh_language()
            sort_data = {}

            def indexed(info):
                if scan_id != self.scan_id:
                    return
                self.sort_data = sort_data
                if files is not self.all_image_files:
                    info = {p: info[p] for p in self.all_image_files if p in info}
                self.log.appendPlainText(f"{t('common.done')}  ·  {t('viewer.count_suffix', count=len(info))}", "index")
                if not self.collection.populate(info, self.groups):
                    self.log.appendPlainText(t("memory.failed"))
                    self.notice.announce(t("memory.failed"))
                self.date_btn.setEnabled(bool(info))
                if self.folder_order:
                    self.order_groups()
                    self.refresh_folders()
                if self.photo_order and self.mode not in CARD_MODES and not self._search_result_badges:
                    self.order_photos(keep=self.current_idx > 0 or self.mode == "single")
                    self.render()
                self.refresh_collection()

            def failed(error):
                if scan_id == self.scan_id:
                    self.log.appendPlainText(str(error))
                    self.collection.ready = True
                    self.refresh_collection()
                    self.notice.announce(t("memory.failed"))

            if files:
                def stop():
                    return self.tasks.closed or self.scan_id != scan_id

                progress = partial(self.indexing.emit, scan_id)
                self.tasks.run(partial(scan_library, files, cache, stop, progress, self.tasks.limits.headers,
                                       sort_data=sort_data), indexed, failed)
            else:
                self.collection.ready = True
            missing = [str(path) for path in roots if not path.is_dir()]
            if missing:
                self.status.setText(t("common.folder_not_found", path=", ".join(missing)))
                self.log.appendPlainText(self.status.text())
            self.images_loaded.emit()

        self.tasks.run(partial(scan_images_and_groups, roots), loaded)

    def add_images(self, labels, info):
        current = self.image_files[self.current_idx] if self.current_idx >= 0 else None
        scroll = self.grid.verticalScrollBar().value()
        self.all_image_files = sorted([*self.all_image_files, *info])
        self.groups = {name: paths.copy() for name, paths in self.groups.items()}
        for path in info:
            self.groups.setdefault(labels[path], []).append(path)
        for name in {labels[path] for path in info}:
            self.groups[name].sort()
        self.order_groups()
        self.collection.worlds.clear()
        if not self.collection.populate(self.collection.info | info, self.groups):
            self.notice.announce(t("memory.failed"))
        self.date_btn.setEnabled(True)
        self.refresh_folders()
        if (self.mode in ("grid", "single") and not self._search_result_badges
                and (self.folder is None or self.folder in self.groups)):
            self.image_files = self.groups.get(self.folder, self.all_image_files)
            self.current_idx = self.image_files.index(current) if current in self.image_files else 0
            self.order_photos()
        self.render()
        self.grid.keep_scroll(scroll)

    def show_index_progress(self, scan_id, count):
        if scan_id != self.scan_id or self.collection.ready:
            return
        self.scan_count = count
        message = f"{t('viewer.collecting')}   {count:,} / {len(self.all_image_files):,}"
        self.log.appendPlainText(message, "index")
        if self.mode == "worlds":
            self.status.setText(message)

    def snapshot(self):
        return (self.mode, self.folder, self.image_files, self.current_idx,
                self._search_result_badges, self._result_tags)

    def apply(self, state, *, keep_photo=True):
        self.cancel_reveal()
        returning = self.mode == "single" and state[0] == "grid"
        if state[0] == "single" and self.mode != "single":
            self.single_scroll = None
            if self.mode == "grid" and state[2] is self.image_files:
                rect = self.grid.visualRect(self.grid.images.index(state[3]))
                if self.grid.viewport().rect().contains(rect) and rect.isValid():
                    self.single_scroll = (state[3], self.grid.verticalScrollBar().value())
        previous_files, previous_idx = self.image_files, self.current_idx
        (self.mode, self.folder, self.image_files, self.current_idx,
         self._search_result_badges, self._result_tags) = state
        if self._result_tags != self.tag_input.tags and not self.semantic_mode.isChecked():
            self.tag_input.clear()
            self.sync_chips()
        empty_search = bool(self._result_tags and not self.image_files)
        self.tag_feedback.setVisible(empty_search)
        if empty_search:
            self.tag_feedback.setText(t("common.no_result"))
        if self.image_files is not previous_files:
            self.order_photos(keep=keep_photo)
        same_grid = returning and self.image_files == previous_files
        if same_grid:
            self.current_idx = previous_idx
        self.render()
        if same_grid and self.single_scroll and self.single_scroll[0] == self.current_idx:
            self.grid.keep_scroll(self.single_scroll[1])
        elif returning and self.current_idx >= 0:
            self.returning_to_photo = True
            self.reveal_timer.start(16)

    def cancel_reveal(self):
        self.returning_to_photo = False
        self.reveal_timer.stop()

    def grid_range_changed(self):
        # A second batched layout can clamp the scroll position to its first
        # batch, even after the selected thumbnail was successfully revealed.
        if self.returning_to_photo:
            self.reveal_timer.start(16)

    def reveal_current(self):
        index = self.grid.currentIndex()
        if self.mode != "grid" or not index.isValid():
            return
        rect = self.grid.visualRect(index)
        if rect.isValid() and not self.grid.viewport().rect().contains(rect):
            self.grid.scrollTo(index, self.grid.ScrollHint.PositionAtCenter)
        # The model index can exist before its batch has a usable rectangle.
        if not self.grid.viewport().rect().intersects(self.grid.visualRect(index)):
            self.reveal_timer.start(16)

    def go(self, mode, files, number=0, folder=None, badges=None, tags=()):
        if self.library_photo and mode == "grid":
            caption = self.classifier.category_path(folder) if isinstance(folder, tuple) else str(folder or "")
            self.libraryGalleryRequested.emit(files, caption or " · ".join(tags))
            return
        if self.image_files or self.mode in SHELVES or self._result_tags:
            self.history.append(self.snapshot())
            self.history = self.history[-40:]
        self.forward.clear()
        self.apply((mode, folder, files, number if files else -1, badges or {}, tags),
                   keep_photo=mode == "single" or number != 0)

    def navigate_back(self):
        if self.history:
            self.forward.append(self.snapshot())
            self.apply(self.history.pop())

    def navigate_forward(self):
        if self.forward:
            self.history.append(self.snapshot())
            self.apply(self.forward.pop())

    def visible_faces(self, path):
        return self.classifier.face_labels(path) if self.face_toggle.isChecked() else []

    def refresh_face_labels(self):
        if self.mode == "single" and not self.photo.status and 0 <= self.current_idx < len(self.image_files):
            path = self.image_files[self.current_idx]
            self.photo.face_labels = self.visible_faces(path)
            self.photo.viewport().update()

    def show_category(self, level, paths, number):
        if self.avatar_editor is not None and not self.avatar_editor.pending:
            selected = self.classifier.chosen_faces()
            if not selected or not set(selected).issubset(self.avatar_editor.groups):
                self.close_avatar_editor()
        if level:
            self.go("grid", paths, max(0, number), folder=level)
        else:
            self.go("grid", self.all_image_files)

    def show_folders(self):
        if self.groups:
            self.go("folders", [paths[0] for paths in self.groups.values()])

    def _on_folder_filter_changed(self, index=0):
        name = self.combo.itemData(index)
        self.go("grid", self.groups.get(name, self.all_image_files), folder=name)

    def choose_dates(self):
        days = {record[0] for record in self.collection.info.values()}
        if not days:
            return
        self.calendar.days = days
        period = self.folder if isinstance(self.folder, DateRange) else None
        self.range_btn.setChecked(bool(period and period.start != period.end))
        self.reset_range()
        day = period.start if period else max(days)
        if self.mode not in CARD_MODES and self.current_idx >= 0:
            current = self.collection.info.get(self.image_files[self.current_idx])
            if current:
                day = current[0]
        self.calendar.setSelectedDate(QDate(day))
        self.calendar.showSelectedDate()
        show_popup(self.date_popup, self.date_btn)
        self.calendar.setFocus()

    def reset_range(self):
        self.calendar.anchor = None
        self.calendar.period = self.folder if isinstance(self.folder, DateRange) else None
        self.calendar.updateCells()
        self.date_status.setVisible(self.range_btn.isChecked())
        self.date_status.setText(t("viewer.date_start"))
        self.date_popup.adjustSize()

    def show_today(self):
        self.range_btn.setChecked(False)
        self.reset_range()
        today = QDate.currentDate()
        self.calendar.setSelectedDate(today)
        self.calendar.showSelectedDate()
        self.show_day(today)

    def show_day(self, selected):
        if not self.date_popup.isVisible():
            return
        day = selected.toPython()
        if self.range_btn.isChecked():
            if self.calendar.anchor is None:
                self.calendar.anchor = day
                self.calendar.period = None
                self.calendar.updateCells()
                self.date_status.setText(f"{day}  →  {t('viewer.date_end')}")
                self.date_popup.adjustSize()
                return
            period = DateRange(*sorted((self.calendar.anchor, day)))
        else:
            period = DateRange(day, day)
        info = self.collection.info
        paths = [p for p in self.all_image_files if p in info and period.start <= info[p][0] <= period.end]
        if paths:
            self.date_popup.hide()
            self.go("grid", paths, folder=period)
        else:
            self.reset_range()
            self.date_status.setText(t("viewer.no_images"))
            self.date_status.show()
            self.date_popup.adjustSize()

    def show_all_dates(self):
        self.date_popup.hide()
        self._on_folder_filter_changed(0)

    def refresh_collection(self):
        if self.mode in CARD_MODES:
            self.render()
        library = self.collection
        if library and library.ready and self._tag_index:
            unlocked = {card.key for card in library.awards(self.all_image_files, self._tag_index) if card.complete and not card.key.startswith("award:hunt:")}
            previous = set(library.state.get("unlocked", []))
            if unlocked - previous:
                library.state["unlocked"] = sorted(unlocked | previous)
                library.save()
                self.notice.announce("★  " + t("memory.unlocked", n=len(unlocked - previous)), celebrate=True)

    def show_shelf(self, mode):
        if self.mode != mode and self.all_image_files:
            self.go(mode, [])

    def shelf_cards(self, mode=None):
        mode = mode or self.mode
        library = self.collection
        if mode == "memories":
            cards = library.memories(self.all_image_files)
        elif mode == "worlds":
            cards = library.atlas()
        elif mode == "awards":
            cards = library.awards(self.all_image_files, self._tag_index)
        else:
            cards = self.folder_cards(self.groups)
            if mode == "favorites":
                cards += library.atlas() + library.memories(self.all_image_files)
                cards += library.awards(self.all_image_files, self._tag_index)
                cards = [card for card in cards if card.key in library.favorites]
                cards.extend(Card("photo:"+str(path), path.name, [path], t("picker.title"))
                             for path in self.all_image_files if "photo:"+str(path) in library.favorites)
        for card in cards:
            card.favorite = card.key in library.favorites
        return cards

    def refresh_photo_favorite(self):
        if self.mode in CARD_MODES or not 0 <= self.current_idx < len(self.image_files):
            return
        liked = "photo:" + str(self.image_files[self.current_idx]) in self.collection.favorites
        self.favorite_btn.setChecked(liked)
        self.favorite_btn.setText("♥" if liked else "♡")
        self.photo_like.setText(self.favorite_btn.text())

    def toggle_photo_favorite(self):
        if self.mode not in CARD_MODES and 0 <= self.current_idx < len(self.image_files):
            self._toggle_favorite_key("photo:" + str(self.image_files[self.current_idx]))

    def _toggle_favorite_key(self, key):
        library = self.collection
        library.favorites.symmetric_difference_update({key})
        if not library.save():
            library.favorites.symmetric_difference_update({key})
            library.state["favorites"] = sorted(library.favorites)
            self.refresh_photo_favorite()
            self.notice.announce(t("memory.failed"))
            return False
        if key.startswith("photo:"):
            self.photoFavoritesChanged.emit()
        return True

    def toggle_favorite(self, number):
        card = self.cards[number]
        if not self._toggle_favorite_key(card.key):
            return
        card.favorite = not card.favorite
        if self.mode == "favorites":
            self.render()
        else:
            self.grid.viewport().update()

    def visit_world(self):
        if self.mode in CARD_MODES and self.current_idx >= 0:
            card = self.cards[self.current_idx]
            if card.world:
                open_world(None, card.world)

    def filter_worlds(self):
        if self.mode == "worlds":
            self.current_idx = 0
            self.render(filter_only=True)

    def render(self, *, filter_only=False):
        folders = self.mode in CARD_MODES
        self.scroll_date.hide()
        self.update_sort_label()
        self.sort_btn.setEnabled(bool(self.image_files) and self.mode not in SHELVES
                                 and not self._search_result_badges)
        self.world_input.setVisible(self.mode == "worlds")
        if folders:
            if self.mode == "worlds":
                if not filter_only:
                    self._world_cards = self.shelf_cards()
                query = self.world_input.text().strip().casefold()
                self.cards = [card for card in self._world_cards if query in card.title.casefold()]
            else:
                self.cards = self.shelf_cards()
            self.image_files = [card.paths[0] if card.paths else None for card in self.cards]
            self.current_idx = min(max(0, self.current_idx), len(self.cards)-1)
        for key, btn in self.navigation.items():
            btn.setChecked(self.mode == key)
            btn.setEnabled(bool(self.all_image_files) and self.mode != key)
        single = self.mode == "single"
        self.back_btn.setEnabled(bool(self.history))
        self.next_btn.setEnabled(bool(self.forward))
        self.toggle.setEnabled(bool(self.image_files))
        self.toggle.symbol = "grid" if single or folders else "view"
        self.toggle.describe("viewer.to_grid_mode" if single or folders else "viewer.to_single_mode")
        self.toggle.update()
        period = self.folder if isinstance(self.folder, DateRange) else None
        folder = None if period else self.folder
        category = isinstance(folder, tuple)
        selected = self.classifier.chosen_faces() if category else []
        covers = getattr(self.classifier.face_groups, "covers", {})
        self.view_modes.setVisible(len(selected) == 1 and bool(covers.get(selected[0])))
        self.photo_mode.setChecked(not single)
        self.combo.setCurrentIndex(self.combo.findData(folder) if folder and not category else 0)
        title = self.classifier.category_path(folder) if category else folder_title(folder or t("viewer.bc_all"))
        if self._result_tags:
            title = " AND ".join(self._result_tags)
        elif self._search_result_badges and not category:
            title = t("viewer.bc_search")
        if period:
            title = str(period)
        if folders:
            title = t("viewer.bc_folders") if self.mode == "folders" else t("memory."+self.mode)
        count = f"{len(self.image_files):,}"
        if self.mode == "awards":
            count = f"{sum(c.complete for c in self.cards)} / {count}"
        self.crumb.setText(title)
        self.crumb_count.setText(count)
        self.crumb.setToolTip(title)
        self.stack.setCurrentWidget(self.photo if single else self.grid)
        self.zoom_controls.setVisible(not single)
        self.rotation_controls.setVisible(single)
        if single:
            self.photo.setFocus()
        else:
            if folders:
                items = [(card.title, path) for card, path in zip(self.cards, self.image_files)]
            else:
                items = [(thumbnail_caption(p, self._search_result_badges.get(p, "")), p)
                         for p in self.image_files]
            self.grid.setItemDelegate(self.card_delegate if folders else self.grid.thumbnails)
            grid_size = QSize(184, 178) if folders else QSize(150, self.thumbnail_height)
            self.grid.set_thumbnail_layout(grid_size, cards=folders, fit_width=self.mode not in SHELVES)
            model = self.grid.images
            # A metadata refresh must not cancel the current folder slideshow or
            # invalidate the item token held by in-flight thumbnail requests.
            if (self.mode == "folders" and model.cards and model.items == items
                    and all(old.folder and old.key == new.key and old.paths == new.paths
                            for old, new in zip(model.cards, self.cards))):
                model.cards = self.cards
                model.folders = [card.paths for card in self.cards]
                model.dataChanged.emit(model.index(0), model.index(len(items) - 1))
            else:
                model.replace(items, cards=self.cards if folders else None)
            self.grid.select(self.current_idx)
        if single or self.current_idx < 0:
            self.select(self.current_idx)

    def explore_thumbnail(self, index):
        if self.mode == "grid" and index.isValid():
            self.explore(self.grid, index, self.image_files[index.row()])

    def explore(self, grid, index, path, entry=None, value=None):
        library = self.collection
        if path in library.explored:
            return
        library.ensure_info(path, entry.source if entry else path)
        previous = library.state.get("hunt", {})
        new, xp = discover(library, entry, path, value, self._tag_index)
        if not xp:
            return
        if not library.save():
            library.explored.discard(path)
            library.state["hunt"] = previous
            self.notice.announce(t("memory.failed"))
            return
        book = library.state["hunt"]
        if grid is not None:
            grid.show_xp(index, xp, combo(book))
        self.grid.viewport().update()
        self.explored.emit()
        if self.mode == "awards":
            self.render()
        if new or level(book) > level(previous):
            text = "   ·   ".join(t("hunt."+key) for key in new[:2])
            if len(new) > 2:
                text += f"  +{len(new)-2}"
            if level(book) > level(previous):
                message = f"★  Lv.{level(previous)} → Lv.{level(book)}    +{xp} XP"
                self.level_toast.present((grid or self).window(), message + ("\n" + text if text else ""))
            else:
                self.notice.announce(f"★  Lv.{level(book)}    {text}    +{xp} XP", celebrate=True)

    def select(self, number):
        self.current_idx = number
        self.prev_image.setEnabled(number > 0)
        self.next_image.setEnabled(0 <= number < len(self.image_files) - 1)
        self.find_btn.setEnabled(number >= 0 and self.mode not in CARD_MODES)
        self.photo_similar.setEnabled(number >= 0 and self.mode == "single")
        card = self.cards[number] if self.mode in CARD_MODES and number >= 0 else None
        self.world_btn.setVisible(bool(card and card.world))
        if number < 0:
            if self._result_tags:
                text = t("common.no_result")
            elif self.mode == "worlds":
                if self._world_cards:
                    text = t("common.no_result")
                else:
                    text = t("memory.empty" if self.collection.ready else "viewer.collecting")
            elif self.mode == "favorites":
                text = t("memory.star_hint")
            else:
                text = t("settings.no_folder" if self.collection and not self.collection.roots else "viewer.no_images")
        elif self.mode == "folders":
            text = t("viewer.folder_status", idx=number+1, total=len(self.cards),
                     label=card.title, count=len(card.paths))
            text += "   ·   " + t("memory.analyzed", n=card.value, total=card.goal)
        elif card:
            text = f"{card.title}   ·   {card.subtitle}"
        else:
            text = t("viewer.image_status", idx=number + 1, total=len(self.image_files),
                     path=self.image_files[number].name)
        self.status.setText(text)
        if self.library_photo and self.mode == "single" and number >= 0:
            path = self.image_files[number]
            self.photo_name.setText(path.name)
            self.photo_name.setToolTip(str(path))
            self.status.setText(f"{number + 1:,}  /  {len(self.image_files):,}")
            self.libraryPhotoChanged.emit(path)
        if self.mode == "worlds" and not self.collection.ready:
            self.show_index_progress(self.scan_id, self.scan_count)
        self.status.setToolTip(str(self.image_files[number]) if number >= 0 and self.mode not in CARD_MODES else text)
        self.update_details()

    def move_image(self, step):
        number = self.current_idx + step
        if 0 <= number < len(self.image_files):
            if self.mode == "single":
                self.select(number)
            else:
                self.grid.select(number)

    def switch_mode(self):
        if self.library_photo and self.mode == "single":
            self.outerHistoryRequested.emit(False)
            return
        if self.mode in CARD_MODES:
            self._on_folder_filter_changed()
        elif self.current_idx >= 0:
            self.open_at(self.current_idx)

    def open_at(self, number):
        if self.mode == "folders":
            self._on_folder_filter_changed(number + 1)
        elif self.mode in SHELVES:
            card = self.cards[number]
            if card.paths:
                self.go("grid", card.paths, folder=(card.title,))
            else:
                self.notice.announce(t("viewer.no_images"))
        else:
            self.go("grid" if self.mode == "single" else "single", self.image_files,
                    number, self.folder, self._search_result_badges, self._result_tags)

    def show_search_results(self, items, selected_idx=0, *, result_tags=(), single=False, face_labels=()):
        if items:
            badges = {path: raw.partition("]")[0] + "] " if "]" in raw else raw + " "
                      for raw, path in items}
            self.go("single" if single else "grid", [p for _, p in items],
                    max(0, min(selected_idx, len(items)-1)), folder=face_labels or None, badges=badges, tags=result_tags)

    def find(self):
        if self.current_idx >= 0:
            self.similar.emit(self.image_files[self.current_idx])

    def toggle_cover(self, path):
        covers = self.collection.state.setdefault("covers", {})
        key = str(path.parent)
        before = covers.copy()
        if covers.get(key) == str(path):
            covers.pop(key)
        else:
            covers[key] = str(path)
        if not self.collection.save():
            self.collection.state["covers"] = before
            self.notice.announce(t("memory.failed"))
        else:
            self.notice.announce(t("common.done"))

    def image_navigation_actions(self, path):
        actions = self.classifier.category_actions(path)
        info = self.collection.info.get(path)
        world = info[1] if info else None
        if world and self.collection.worlds.get(world):
            actions.append((t("viewer.ctx_same_world"), lambda: self.show_same_world(path, world)))
        return actions

    def show_same_world(self, path, world):
        paths = self.collection.worlds.get(world)
        if paths and path in paths:
            self.go("grid", paths, paths.index(path), folder=(self.collection.world_name(world),))
            self.grid.setFocus()

    def edit_hovered_face(self, *, add=False):
        pointer = self.photo.face_pointer
        if pointer is None or self.current_idx < 0 or isinstance(QApplication.focusWidget(), FaceNameEdit):
            return
        hit = self.face_hit(self.image_files[self.current_idx], pointer)
        if hit:
            face, rect = hit
            if add:
                self.classifier.add_to_group(face.group, self.image_files[self.current_idx], face)
            else:
                self.edit_face_name(self.classifier.face_groups, face.group, rect)

    def face_hit(self, path, point):
        pane = self.classifier
        if not self.photo.face_labels or self.mode != "single" or not pane.run_btn.isEnabled():
            return None
        faces = getattr(pane.face_groups, "faces", {}).get(path, ())
        for face, (rect, _, group) in reversed(list(zip(faces, self.photo.face_rects()))):
            if face.group == group and rect.contains(point):
                return face, rect

    def edit_face_name(self, albums, group, rect):
        pane = self.classifier
        if albums is not pane.face_groups or group not in albums or not pane.run_btn.isEnabled():
            return
        viewport = self.photo.viewport()
        editor = FaceNameEdit(albums[group][0], viewport)
        editor.setAttribute(Qt.WA_DeleteOnClose)
        editor.setMaxLength(80)
        editor.setAccessibleName(t("faces.name"))
        editor.setPlaceholderText(t("faces.name"))
        editor.resize(min(220, viewport.width()), editor.sizeHint().height())
        editor.move(max(0, min(rect.left(), viewport.width() - editor.width())),
                    max(0, min(rect.top(), viewport.height() - editor.height())))
        editor.returnPressed.connect(lambda: pane.rename_group(group, editor.text(), keep_photo=True)
                                     if albums is pane.face_groups else None)
        editor.returnPressed.connect(editor.close)
        editor.show()
        editor.selectAll()
        editor.setFocus()

    def face_actions(self, path, pos):
        if pos is None:
            return ()
        hit = self.face_hit(path, self.photo.viewport().mapFromGlobal(pos))
        if not hit:
            return ()
        face, rect = hit
        pane = self.classifier
        return [(t("faces.rename"), partial(self.edit_face_name, pane.face_groups, face.group, rect)),
                (t("faces.add") + "\tF3", partial(pane.add_to_group, face.group, path, face)),
                (t("faces.delete_one"), partial(pane.delete_face, face.group, path, face))]

    def context(self, number, pos):
        if self.mode in CARD_MODES and not self.is_photo_card(number):
            menu = popup_menu(self)
            menu.addAction(t("viewer.ctx_open_folder"), lambda: self.open_at(number))
            menu.exec(pos)
            menu.deleteLater()
        elif number >= 0:
            path = self.image_files[number]
            fixed = self.collection.state.get("covers", {}).get(str(path.parent)) == str(path)
            extra = self.image_navigation_actions(path)
            cover = None
            if fixed or "photo:"+str(path) in self.collection.favorites:
                cover = (t("hunt.reset_cover" if fixed else "hunt.cover"), lambda: self.toggle_cover(path))
            image_menu(self, pos, path, self.similar.emit, extra, trash=self.trash_image,
                       open_viewer=(lambda: self.open_at(number)) if self.is_photo_card(number) else None,
                       file_action=cover, face_actions=self.face_actions(path, pos))

    def is_photo_card(self, number):
        return (self.mode == "favorites" and 0 <= number < len(self.cards)
                and self.cards[number].key.startswith("photo:"))

    def trash_current(self):
        number = self.current_idx if self.mode == "single" else self.grid.currentIndex().row()
        if self.mode in CARD_MODES and not self.is_photo_card(number):
            return
        if 0 <= number < len(self.image_files):
            self.trash_image(self.image_files[number], self)

    def trash_image(self, path, parent):
        title = t("viewer.trash")
        target = path.absolute()
        if path not in self.all_image_files or not path.is_file():
            QMessageBox.warning(parent, title, t("viewer.trash_failed", path=target))
            return
        dialog = YesNoDialog(parent, title, t("viewer.trash_prompt", path=target))
        dialog.setIcon(QMessageBox.Warning)
        dialog.setTextFormat(Qt.PlainText)
        confirmed = dialog.exec() == QMessageBox.Yes
        dialog.deleteLater()
        if not confirmed:
            return
        if path not in self.all_image_files or not target.is_file() or not QFile(str(target)).moveToTrash():
            QMessageBox.warning(parent, title, t("viewer.trash_failed", path=target))
            return
        self.remove_image(path)
        self.classifier.refresh_categories()
        self.imageTrashed.emit(path)

    def remove_image(self, path):
        scroll = self.grid.verticalScrollBar().value()
        # Replace lists instead of mutating the snapshot used by the background scan.
        self.all_image_files = [p for p in self.all_image_files if p != path]
        for name, paths in list(self.groups.items()):
            if path in paths:
                self.groups[name] = [p for p in paths if p != path]
                if not self.groups[name]:
                    del self.groups[name]
                break
        info = self.collection.info.pop(path, None)
        if info and info[1] in self.collection.worlds:
            worlds = self.collection.worlds
            worlds[info[1]] = [p for p in worlds[info[1]] if p != path]
            if not worlds[info[1]]:
                del worlds[info[1]]
        self._tag_index.pop(path.absolute(), None)
        self.sync_analysis_count()

        def without_image(state):
            mode, folder, paths, number, badges, tags = state
            if mode in CARD_MODES or path not in paths:
                return state
            number -= paths[:number].count(path)
            paths = [p for p in paths if p != path]
            if not paths:
                return None
            return mode, folder, paths, min(number, len(paths)-1), badges, tags

        self.history = list(filter(None, map(without_image, self.history)))
        self.forward = list(filter(None, map(without_image, self.forward)))
        state = without_image(self.snapshot())
        keep_position = state is not None and self.mode != "single"
        if state is None:
            state = self.history.pop() if self.history else ("grid", None, self.all_image_files,
                                                            0 if self.all_image_files else -1, {}, ())
        self.refresh_folders()
        self.apply(state)
        if keep_position:
            self.grid.keep_scroll(scroll)

    def folder_cards(self, groups):
        cards = self.collection.folders(groups, self._tag_index)
        if self._rebuild_index is not None:
            for card in cards:
                card.value = sum(path in self._rebuild_index for path in card.paths)
        return cards

    def sync_analysis_count(self):
        running = not self.classifier.run_btn.isEnabled()
        live = self.classifier.live
        rebuild = live.index if running and live and live.rebuild and live.settings is self.classifier.settings else None
        changed = rebuild is not self._rebuild_index
        self._rebuild_index = rebuild
        self.analysis_count.setVisible(running)
        self._pending_images.clear()
        if running:
            index = rebuild if rebuild is not None else self._tag_index
            self._pending_images.update(p for p in self.all_image_files if p not in index)
            self.show_analysis_count()
        if changed and self.mode in ("folders", "favorites") and self.groups:
            self._changed_folders.update(paths[0].parent for paths in self.groups.values())
            self.refresh_analysis_cards()

    def show_remaining(self, text):
        self.analysis_remaining.setText(text)
        self.analysis_remaining.setVisible(bool(text))

    def show_analysis_count(self):
        total = len(self.all_image_files)
        count = t("memory.analyzed", n=total - len(self._pending_images), total=total)
        if self._rebuild_index is not None:
            count = f"{t('classifier.rebuild')}  ·  {count}"
        self.analysis_count.setText(count)

    def refresh_analysis_cards(self):
        changed, self._changed_folders = self._changed_folders, set()
        if self.mode == "folders":
            # Keep the model, selection and scroll position intact between batches.
            for i, (name, paths) in enumerate(self.groups.items()):
                if paths[0].parent in changed:
                    self.cards[i] = self.folder_cards({name: paths})[0]
                    if i == self.current_idx:
                        self.select(i)
            self.grid.viewport().update()
        elif self.mode in ("awards", "favorites"):
            scroll = self.grid.verticalScrollBar().value()
            self.render()
            self.grid.keep_scroll(scroll)

    def add_tags(self, index):
        self._tag_index.update(index)
        self._pending_images.difference_update(index)
        self.show_analysis_count()
        if self.mode in ("folders", "awards", "favorites"):
            self._changed_folders.update(path.parent for path in index)
            if not self.analysis_timer.isActive():
                self.analysis_timer.start(350)
        names = set(self.tag_names.stringList())
        added = {name for scores in index.values() for name in scores} - names
        if added:
            self.tag_names.setStringList(sorted(names | added, key=str.casefold))
            if self.translate_tags.isChecked():
                self.queue_tag_translation()
        if self.mode not in CARD_MODES and self.current_idx >= 0:
            if self.image_files[self.current_idx].absolute() in index:
                self.refresh_tags()

    def clear_analysis_results(self):
        self.set_tag_index({})
        self.history.clear()
        self.forward.clear()
        if self._search_result_badges or (self.mode in ("single", "grid") and isinstance(self.folder, tuple)):
            self.apply(("grid", None, self.all_image_files, 0 if self.all_image_files else -1, {}, ()))
        else:
            self.back_btn.setEnabled(False)
            self.next_btn.setEnabled(False)

    def set_tag_index(self, index):
        self.analysis_timer.stop()
        self._changed_folders.clear()
        self._tag_index = index
        self.classifier.set_category_tags(index)
        self.sync_analysis_count()
        names = {name for scores in index.values() for name in scores}
        self.tag_names.setStringList(sorted(names, key=str.casefold))
        self.update_tag_translation()
        self.refresh_collection()
        self.tag_feedback.hide()
        self.refresh_tags()

    def search_mode_changed(self):
        semantic = self.semantic_mode.isChecked()
        if semantic != (self.tag_input.completer() is None):
            self.tag_input.clear()
        self.sync_chips()
        self.tag_input.setCompleter(None if semantic else self.tag_candidates)
        self.tag_input.setPlaceholderText(t("viewer.sentence" if semantic else "viewer.tag_keyword"))
        key = "viewer.semantic" if semantic else "viewer.tag_search"
        self.tag_button.describe(key)
        self.tag_input.setAccessibleName(t(key))
        self.tag_feedback.hide()

    def cancel_semantic(self):
        if self.semantic_stop:
            self.semantic_stop.set()
            self.semantic_status.setText(t("classifier.stopping"))

    def update_semantic_progress(self, stop, info):
        if stop is not self.semantic_stop or stop.is_set():
            return
        summary = f"{t(info.stage)}  {info.count:,} / {info.total:,}"
        if info.rate:
            left = round((info.total - info.count) / info.rate)
            minutes, seconds = divmod(left, 60)
            summary += f"  ·  {info.rate:.1f} {t('worker.unit')}/s"
            if left:
                summary += f"  ·  {t('worker.remaining')} {minutes:02d}:{seconds:02d}"
        details = f"{info.device}  ·  {summary}"
        if info.skipped:
            details += f"  ·  {t('worker.skip')} {info.skipped:,}"
        self.log.appendPlainText(details, info.stage)
        self.semantic_status.setToolTip(details)
        self.semantic_status.setText(f"{summary}  ·  {t('classifier.stop')}")

    def show_semantic_scope(self, stop, labels, count, model):
        if stop is not self.semantic_stop or stop.is_set():
            return
        if labels:
            self.log.appendPlainText(f"{t('faces.tab')}  ·  {' + '.join(labels)}  ·  {t('viewer.count_suffix', count=count)}")
        if model and count:
            self.semantic_status.setText(f"{model}  ·  {t('viewer.semantic_loading')}  ·  {t('classifier.stop')}")
            self.semantic_status.setToolTip(self.semantic_status.text())
            self.log.appendPlainText(f"{model}  ·  {count:,} {t('worker.unit')}")

    def search_sentence(self, query):
        from crustel.analysis.face_query import resolve
        from crustel.analysis.semantic import search

        if self.semantic_stop:
            return
        if not self.all_image_files or not self.collection:
            self.tag_feedback.setText(t("common.no_result"))
            self.tag_feedback.show()
            return
        stop = self.semantic_stop = Event()
        files = list(self.all_image_files)
        roots, directory = self.collection.roots, self.collection.file.parent
        self.tag_feedback.hide()
        model = self.classifier.settings.semantic_model
        loading = self.classifier.face_load_job
        albums = self.classifier.face_groups.copy()
        self.semantic_status.setText(f"{t('viewer.semantic')}  ·  {t('classifier.stop')}")
        started = monotonic()
        self.log.appendPlainText(f"{t('viewer.semantic')}  ·  {len(files):,} {t('worker.unit')}")
        self.semantic_status.setToolTip(self.semantic_status.text())
        self.semantic_status.show()
        for control in (self.tag_button, self.tag_input, self.semantic_mode):
            control.setEnabled(False)

        def work():
            groups = loading.result() if loading is not None else albums
            scene, labels, candidates = resolve(query, groups, files)
            if stop.is_set() or self.tasks.closed:
                return None
            self.semantic_scope.emit(stop, labels, len(candidates), model if scene else "")
            if not candidates or not scene:
                return labels, candidates, False
            ranked = search(scene, candidates, roots, directory, lambda: stop.is_set() or self.tasks.closed,
                            partial(self.semantic_progress.emit, stop), model=model)
            return labels, ranked, True

        def finish(items, error=None):
            result = "common.cancel" if stop.is_set() else "common.error" if error else "common.done"
            self.log.appendPlainText(f"{t(result)}  ·  {t('worker.elapsed')} {monotonic() - started:.1f} s")
            if error and not stop.is_set():
                self.log.appendPlainText(str(error))
                self.log_btn.setChecked(True)
            self.semantic_stop = None
            self.semantic_status.hide()
            for control in (self.tag_button, self.tag_input, self.semantic_mode):
                control.setEnabled(True)
            if stop.is_set():
                return
            if error:
                QMessageBox.warning(self, t("common.error"), str(error))
            elif items and items[1]:
                labels, matches, ranked = items
                if ranked:
                    self.show_search_results(matches, face_labels=labels)
                else:
                    self.go("grid", matches, folder=labels)
            else:
                self.tag_feedback.setText(t("common.no_result"))
                self.tag_feedback.show()

        self.tasks.run(work, finish, partial(finish, None))

    def sync_chips(self):
        tags = () if self.semantic_mode.isChecked() else self._result_tags
        labels = []
        for tag in tags:
            name = tag.removeprefix("-")
            terms = self.tag_names.terms(name) if get_language() == "ja" and self.translate_tags.isChecked() else ()
            labels.append(terms[0] if terms else name)
        self.tag_input.set_chips(tags, labels)

    def edit_tags(self, tags):
        if tags:
            self._search_tags(tags, combine=True)
        else:
            self._on_folder_filter_changed()
        self.tag_input.setFocus()

    def search_tag(self, keyword=None, *, append=False):
        query = (keyword or self.tag_input.text()).strip()
        if not query:
            return
        if self.semantic_mode.isChecked():
            self.search_sentence(query)
            return
        # A bilingual completion label may itself contain spaces.
        parts = [query] if "  ·  " in query else query.split()
        tags = list(self._result_tags) if append else []
        for i, part in enumerate(parts):
            name = part.removeprefix("-")
            if not name:
                return
            tag = self._resolve_tag(name, parts, i)
            if tag is None:
                return
            value = ("-" if part.startswith("-") else "") + tag
            if value not in tags:
                tags = [old for old in tags if old.removeprefix("-") != tag]
                tags.append(value)
        self.tag_input.clear()
        if append and keyword:
            # Qt reconnects its own completion handler on focus-in. It may
            # write the chosen label back after this slot has cleared it.
            def clear_completion():
                field = self.tag_input
                if field.completer() is self.tag_candidates and not field.isModified() and field.text() == keyword:
                    field.clear()

            QTimer.singleShot(0, self.tag_input, clear_completion)
        self._search_tags(tuple(tags), combine=bool(append and self._result_tags))

    def _resolve_tag(self, query, parts, position):
        # Return can trigger a search before Qt finishes activating the completion.
        context = self.tag_candidates.prefix, self.tag_candidates.suffix
        self.tag_candidates.setCompletionPrefix(query)
        self.tag_candidates.prefix, self.tag_candidates.suffix = context
        model = self.tag_candidates.completionModel()
        candidates = [model.index(i, 0) for i in range(model.rowCount())]
        exact = [item for item in candidates if query.casefold() in (
            item.data(Qt.EditRole).casefold(), item.data().casefold()
        ) or query in self.tag_names.terms(item.data(Qt.EditRole))]
        if len(exact or candidates) > 1:
            self.tag_candidates.prefix = "".join(part + " " for part in parts[:position])
            if parts[position].startswith("-"):
                self.tag_candidates.prefix += "-"
            self.tag_candidates.suffix = "".join(" " + part for part in parts[position + 1:])
            self.tag_candidates.complete()
            return
        if not candidates:
            self.tag_feedback.show()
            self.tag_feedback.setText(t("worker.pending" if self.classifier.live else "common.no_result"))
            return
        return (exact or candidates)[0].data(Qt.EditRole)

    def _open_tag(self, position: int, *, combine: bool = False, exclude: bool = False):
        if not self._tag_index or position >= len(self._visible_tags):
            return
        tag = self._visible_tags[position][0]
        combine = combine or exclude
        opposite = tag if exclude else "-" + tag
        if exclude:
            tag = "-" + tag
        active = self._result_tags if combine and self._search_result_badges else ()
        if tag in active:
            if len(active) == 1:
                if not self.semantic_mode.isChecked():
                    self.tag_input.clear()
                self._on_folder_filter_changed()
                return
            tags = tuple(name for name in active if name != tag)
        else:
            tags = tuple(name for name in active if name != opposite) + (tag,)
        self._search_tags(tags, combine)

    def _search_tags(self, tags, combine=False):
        matches = matching_images(self._tag_index, tags, self.all_image_files or self.image_files)
        self.tag_feedback.hide()
        if not matches:
            self.go("grid", [], tags=tags)
            return
        ranked = any(not tag.startswith("-") for tag in tags)
        if self.image_files and self.mode == "grid" and self._result_tags == tags:
            current = self.image_files[self.current_idx]
            self.image_files = [path for path, _ in matches]
            self.current_idx = self.image_files.index(current) if current in self.image_files else 0
            self._search_result_badges = {path: f"[{score:.0%}] " if ranked else "" for path, score in matches}
            self.render()
            return
        selected = 0
        if combine and self.image_files:
            current = self.image_files[self.current_idx]
            selected = next((i for i, (path, _) in enumerate(matches) if path == current), 0)
        self.show_search_results(
            [(f"[{score:.0%}]" if ranked else "", path) for path, score in matches], selected, result_tags=tags
        )

    def toggle_tags(self):
        if self.mode == "grid":
            # Resizing the grid briefly limits its scroll range to the first batch.
            self.cancel_reveal()
            self.grid.keep_scroll(self.grid.verticalScrollBar().value())
        if self.tags_expanded:
            self.tag_scroll = self.tags.verticalScrollBar().value()
        self.tags_expanded = not self.tags_expanded
        self.layout_tags()
        if self.tags_expanded:
            self.tags.verticalScrollBar().setValue(self.tag_scroll)

    def layout_tags(self):
        # Measure the full column, including space occupied by the toggle.
        margin = self.details.layout().contentsMargins().right()
        available = self.details.width() - margin - self.tags.x()
        overflow = self.tag_width > available
        self.tag_more.setVisible(overflow)
        expanded = overflow and self.tags_expanded
        action = t("viewer.collapse_tags" if expanded else "viewer.expand_tags")
        self.tag_more.setText(("▴  " if expanded else "▾  ") + action)
        self.tag_more.setAccessibleName(action)
        self.tags.setLineWrapMode(QTextBrowser.WidgetWidth if expanded else QTextBrowser.NoWrap)
        self.tags.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if expanded else Qt.ScrollBarAlwaysOff)
        line = self.tags.fontMetrics().lineSpacing() + 3
        height = int(self.tags.document().size().height()) + 2 if expanded else line
        self.tags.setFixedHeight(max(line, min(height, line * 6)))
        if not expanded:
            self.tags.horizontalScrollBar().setValue(0)
            self.tags.verticalScrollBar().setValue(0)

    def measure_tags(self):
        self.tag_scroll = 0
        self.tags_expanded = False
        self.tags.setLineWrapMode(QTextBrowser.NoWrap)
        self.tag_width = self.tags.document().idealWidth()
        self.layout_tags()

    def queue_tag_translation(self):
        tags = ()
        if self.translate_tags.isChecked() and get_language() == "ja":
            visible = {}
            if self.mode not in CARD_MODES and 0 <= self.current_idx < len(self.image_files):
                visible = self._tag_index.get(self.image_files[self.current_idx].absolute(), {})
            ordered = dict.fromkeys((*visible, *self.tag_names.stringList()))
            tags = tuple(name for name in ordered if not self.tag_names.terms(name))
        if tags != self.classifier.translation_tags:
            self.classifier.translation_tags = tags
            self.classifier.schedule_naming()

    def update_tag_translation(self):
        self.tag_names.translations.clear()
        self.queue_tag_translation()
        self.update_tag_labels()

    def receive_tag_translations(self, version, names):
        if version != self.classifier.naming_version or not self.translate_tags.isChecked():
            return
        self.tag_names.translations.update(names)
        self.update_tag_labels(names)

    def update_tag_labels(self, changes=None):
        self.sync_chips()
        model = self.tag_names
        if model.rowCount():
            model.dataChanged.emit(model.index(0), model.index(model.rowCount() - 1), [Qt.DisplayRole])
        if changes is not None and not any(tag in changes for tag, _ in self._visible_tags):
            return
        if 0 <= self.current_idx < len(self.image_files):
            self.refresh_tags(preserve=True)

    def refresh_tags(self, *, preserve=False):
        self._visible_tags = []
        if self.mode in CARD_MODES or self.current_idx < 0:
            return
        scores = self._tag_index.get(self.image_files[self.current_idx].absolute())
        if not scores:
            self.tags.setPlainText(t("viewer.tags_missing") if scores is None else "—")
            self.measure_tags()
            return
        self._visible_tags = list(scores.items())
        links = []
        for i, (name, score) in enumerate(self._visible_tags):
            terms = self.tag_names.terms(name) if self.translate_tags.isChecked() and get_language() == "ja" else ()
            caption = f"{terms[0]} ({name})" if terms else name
            text = f"{escape(caption)} {score:.0%}"
            if name in self._result_tags:
                text = f'<b style="background:#295ab9;color:white"> ✓ {text} </b>'
            links.append(f'<a href="{i}">{text}</a>')
        expanded = preserve and self.tags_expanded
        scroll = self.tags.verticalScrollBar().value() if expanded else 0
        self.tags.setHtml(" &nbsp; · &nbsp; ".join(links))
        self.measure_tags()
        if expanded:
            self.tags_expanded = True
            self.layout_tags()
            self.tags.verticalScrollBar().setValue(scroll)

    def open_current_category(self):
        if self.mode not in CARD_MODES and 0 <= self.current_idx < len(self.image_files):
            self.classifier.open_category(self.image_files[self.current_idx])

    def refresh_category(self):
        if isinstance(self.folder, tuple) and not self._result_tags:
            title = self.classifier.category_path(self.folder)
            self.crumb.setText(title)
            self.crumb.setToolTip(title)
        location = None
        if self.mode not in CARD_MODES and 0 <= self.current_idx < len(self.image_files):
            location = self.classifier.locations.get(self.image_files[self.current_idx])
        text = self.classifier.category_path(location[:2]) if location else ""
        self.category_title.setVisible(bool(text))
        self.category_label.setText(f'<a href="category">{escape(text)}</a>' if text else "")
        self.category_label.setToolTip(text)
        self.category_label.setVisible(bool(text))

    def show_metadata(self):
        self.metadata.setFixedSize(min(520, max(280, self.width() - 48)), 220)
        show_popup(self.metadata_popup, self.meta_btn, align_left=True)
        self.metadata.setFocus()
        self.load_metadata(self.image_files[self.current_idx], expanded=True)

    def reset_prefetch(self):
        self.prefetch_timer.stop()
        if self.mode == "single" and self.current_idx >= 0:
            self.retain_photos([self.image_files[self.current_idx]])
            self.prefetch_timer.start(70)
        else:
            self.retain_photos(())

    def retain_photos(self, paths):
        for key in list(self.photo_requests):
            if key[0] not in paths:
                _, job = self.photo_requests.pop(key)
                job.cancel()

    def prefetch_photos(self):
        if self.tasks.closed or self.mode != "single" or self.current_idx < 0:
            return
        if not self.tasks.limits.prefetch_pixels:
            return
        for distance in range(1, self.tasks.limits.radius + 1):
            for number in (self.current_idx + distance, self.current_idx - distance):
                if 0 <= number < len(self.image_files):
                    self.request_photo(self.image_files[number], preload=True)

    def request_photo(self, path, *, preload=False):
        stat = local_stat(path)
        if preload and stat is None:
            return
        key = (path, stat.st_mtime_ns, stat.st_size) if stat else (path, None, None)
        for previous in list(self.photo_requests):
            if previous[0] == path and previous != key:
                self.photo_requests.pop(previous)[1].cancel()
        if not preload:
            self.photo_key = key
        existing = self.photo_requests.get(key)
        if existing:
            _, job = existing
            if preload:
                return
            self.photo_job = job
            if not job.done():
                self.photo.show_status()
                return
            if not job.cancelled() and not job.exception() and job.result() is not None:
                self.show_decoded(path, job.result())
                return
            self.photo_requests.pop(key)

        ticket = object()

        def complete(image, error=None):
            entry = self.photo_requests.get(key)
            if entry is None or entry[0] is not ticket:
                return
            if image is None or image.width() * image.height() > self.tasks.limits.prefetch_pixels:
                self.photo_requests.pop(key)
            if key != self.photo_key or self.mode != "single":
                return
            if error is not None:
                self.photo.show_status(failed=True)
                self.summary.setText(t("viewer.load_error", name=path.name, err=error))
            elif image is None:
                self.request_photo(path)
            elif self.photo.status == "loading":
                self.show_decoded(path, image)

        if not preload:
            self.photo.show_status()
        work = partial(decode, path, max_pixels=self.tasks.limits.prefetch_pixels) if preload else partial(decode, path)
        job = self.tasks.run(work, complete, partial(complete, None), executor=self.tasks.photos)
        if job:
            self.photo_requests[key] = (ticket, job)
            if not preload:
                self.photo_job = job

    def show_decoded(self, path, image):
        self.photo.show_image(image, self.visible_faces(path), path=path)
        # Avoid starting speculative reads while the user holds an arrow key.
        self.prefetch_timer.start(70)

    def update_details(self):
        self.metadata_popup.hide()
        self.refresh_category()
        self.metadata_id += 1
        if self.metadata_job:
            self.metadata_job.cancel()
        self.prefetch_timer.stop()
        self.photo_key = None
        self.photo_job = None
        single = self.mode == "single" and self.current_idx >= 0
        radius = self.tasks.limits.radius if self.tasks.limits.prefetch_pixels else 0
        start = max(0, self.current_idx - radius)
        self.retain_photos(self.image_files[start:self.current_idx + radius + 1] if single else ())
        visible = self.mode not in CARD_MODES and self.current_idx >= 0
        self.details.setVisible(visible)
        if not visible:
            return
        self.refresh_photo_favorite()
        path = self.image_files[self.current_idx]
        if single:
            self.grid.images.cancel_pending()
            self.request_photo(path)
        if single and str(path) not in self.collection.seen:
            self.collection.seen.add(str(path))
            self.collection.save()
        self.refresh_tags()
        self.load_metadata(path, expanded=False)

    def load_metadata(self, path, *, expanded):
        if expanded:
            self.metadata_id += 1
            if self.metadata_job:
                self.metadata_job.cancel()
        token = self.metadata_id
        self.summary.clear()
        self.metadata.clear()
        self.callbacks.clear()

        def loaded(result):
            if token != self.metadata_id:
                return
            summary, modified, fields = result
            self.summary.setText(summary)
            self.summary.setToolTip(summary)
            lines = [f"<b>{escape(t('viewer.modified'))}</b> &nbsp; {escape(modified)}"]
            for key, value in fields:
                parts = []
                pos = 0
                for left, right, action, target in image_actions.links(value):
                    parts.append(escape(value[pos:left]))
                    parts.append(f'<a href="{len(self.callbacks)}">{escape(value[left:right])}</a>')
                    self.callbacks.append(partial(action.run, path, target))
                    pos = right
                parts.append(escape(value[pos:]))
                lines.append(f"<b>{escape(key)}</b> &nbsp; " + "".join(parts).replace("\n", "<br>"))
            self.metadata.setHtml("<br>".join(lines))

        def failed(exc):
            if token == self.metadata_id:
                self.summary.setText(t("viewer.load_error", name=path.name, err=exc))

        self.metadata_job = self.tasks.run(partial(read_image_metadata, path, expanded), loaded, failed)

    def _open_link(self, url):
        index = int(url.path())
        if 0 <= index < len(self.callbacks):
            invoke(self, self.callbacks[index])
