# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""One calendar for the library's optional capture-date boundaries."""
from PySide6.QtCore import QDate, QLocale, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QTextCharFormat
from PySide6.QtWidgets import QFrame, QPushButton, QVBoxLayout

from crustel.core.i18n_manager import get_language, t
from crustel.ui.qt_support import button, row, show_popup
from crustel.ui.ui_panes import PhotoCalendar


class RangeCalendar(PhotoCalendar):
    def __init__(self, parent):
        super().__init__(parent)
        self.start = self.end = None
        self.setMinimumSize(340, 290)
        self.setObjectName("libraryRangeCalendar")

    def paintCell(self, painter, rect, day):
        value = day.toString(Qt.ISODate)
        palette = self.palette()
        accent = palette.highlight().color()
        boundary = value in (self.start, self.end)
        inside = self.start and self.end and self.start <= value <= self.end
        area = QRectF(rect).adjusted(2, 2, -2, -2)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(rect, palette.base())
        painter.setPen(Qt.NoPen)
        if inside:
            tint = QColor(accent)
            tint.setAlpha(42)
            painter.setBrush(tint)
            painter.drawRoundedRect(QRectF(rect).adjusted(0, 2, 0, -2), 4, 4)
        if boundary:
            painter.setBrush(accent)
            painter.drawRoundedRect(area, 8, 8)
        elif day in (QDate.currentDate(), self.selectedDate()):
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(accent, 1.5))
            painter.drawRoundedRect(area, 8, 8)
        color = (palette.highlightedText().color() if boundary else
                 palette.text().color() if day.month() == self.monthShown() else
                 palette.placeholderText().color())
        painter.setPen(color)
        painter.drawText(rect.adjusted(0, 0, 0, -4), Qt.AlignCenter, str(day.day()))
        if day.toPython() in self.days:
            painter.setPen(Qt.NoPen)
            painter.setBrush(color if boundary else accent)
            painter.drawEllipse(rect.center().x()-2, rect.bottom()-7, 4, 4)
        painter.restore()


class DateRangeFilter(QPushButton):
    def __init__(self):
        super().__init__()
        self.start = self.end = None
        self.editing = "start"
        self.edit_one = False
        self.last_clicked = None
        self.setObjectName("dateFilter")
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.popup = QFrame(self, Qt.Popup)
        self.popup.setObjectName("dateRangePopup")
        self.calendar = RangeCalendar(self.popup)
        self.calendar.clicked.connect(self.clicked_date)
        self.calendar.activated.connect(self.activated_date)
        self.start_button = button("", lambda: self.edit_boundary("start"))
        self.end_button = button("", lambda: self.edit_boundary("end"))
        for control in (self.start_button, self.end_button):
            control.setCheckable(True)
        self.clear_start = button("×", lambda: self.clear_boundary("start"))
        self.clear_end = button("×", lambda: self.clear_boundary("end"))
        self.today = button("", lambda: self.select_date(QDate.currentDate()))
        self.clear_date = button("", self.clear_all)
        self.done = button("", self.popup.hide, True)
        layout = QVBoxLayout(self.popup)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(row(self.start_button, self.clear_start, self.end_button, self.clear_end))
        layout.addWidget(self.calendar)
        layout.addWidget(row(self.today, self.clear_date, None, self.done))
        self.clicked.connect(self.open_calendar)
        self.refresh()

    def set_range(self, start, end):
        self.start, self.end = start, end
        self.editing = "start"
        self.edit_one = False
        self.refresh()
        self.popup.hide()

    def clear_all(self):
        self.start = self.end = None
        self.editing = "start"
        self.edit_one = False
        self.refresh()

    def clear_boundary(self, boundary):
        setattr(self, boundary, None)
        self.editing = boundary
        self.edit_one = True
        self.refresh()

    def refresh(self):
        start_label, end_label = t("home.date_from"), t("home.date_to")
        self.calendar.setLocale(QLocale(get_language().replace("-", "_")))
        weekday_format = QTextCharFormat()
        weekday_format.setForeground(self.calendar.palette().windowText())
        for weekday in range(1, 8):
            self.calendar.setWeekdayTextFormat(Qt.DayOfWeek(weekday), weekday_format)
        self.start_button.setText(start_label + "\n" + (self.start or "—"))
        self.end_button.setText(end_label + "\n" + (self.end or "—"))
        self.start_button.setChecked(self.editing == "start")
        self.end_button.setChecked(self.editing == "end")
        self.clear_start.setToolTip(t("home.clear") + ": " + start_label)
        self.clear_end.setToolTip(t("home.clear") + ": " + end_label)
        self.clear_start.setEnabled(bool(self.start))
        self.clear_end.setEnabled(bool(self.end))
        self.today.setText(t("viewer.today"))
        self.clear_date.setText(t("home.clear"))
        self.done.setText(t("home.date_done"))
        caption = (f"{self.start or '…'} – {self.end or '…'}"
                   if self.start or self.end else t("viewer.date_range"))
        self.setText(caption + "  ▾")
        self.setToolTip(t("viewer.date_range") + ": " + caption)
        self.setAccessibleName(self.toolTip())
        self.calendar.start, self.calendar.end = self.start, self.end
        self.calendar.updateCells()

    def edit_boundary(self, boundary):
        self.editing = boundary
        self.edit_one = True
        value = getattr(self, boundary)
        if value:
            self.calendar.setSelectedDate(QDate.fromString(value, Qt.ISODate))
            self.calendar.showSelectedDate()
        self.refresh()

    def clicked_date(self, day):
        self.last_clicked = day
        self.select_date(day)
        QTimer.singleShot(0, self, lambda: setattr(self, "last_clicked", None))

    def activated_date(self, day):
        if self.last_clicked != day:
            self.select_date(day)

    def select_date(self, day):
        if not self.popup.isVisible() or not day.isValid():
            return
        value = day.toString(Qt.ISODate)
        self.calendar.setSelectedDate(day)
        if self.editing == "start":
            self.start = value
            if not self.edit_one:
                self.end = None
            self.editing = "end"
        else:
            self.end = value
            self.editing = "start"
        if self.start and self.end and self.end < self.start:
            self.start, self.end = self.end, self.start
        self.edit_one = False
        self.refresh()

    def open_calendar(self):
        self.editing = "start"
        self.edit_one = False
        self.refresh()
        value = self.start or self.end
        selected = QDate.fromString(value, Qt.ISODate) if value else QDate()
        if not selected.isValid():
            selected = QDate(max(self.calendar.days)) if self.calendar.days else QDate.currentDate()
        self.calendar.setSelectedDate(selected)
        self.calendar.showSelectedDate()
        show_popup(self.popup, self)
        self.calendar.setFocus()
