# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Summary cards and charts for the home library."""
from datetime import date, timedelta

from PySide6.QtCore import QEvent, QLocale, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QScrollArea, QToolTip, QFrame, QGridLayout, QSizePolicy, QVBoxLayout, QWidget

from crustel.core.i18n_manager import get_language, t
from crustel.ui.qt_support import IconButton, button, label, row


def card(*, quiet=False):
    panel = QFrame()
    panel.setObjectName("summaryCard")
    panel.setProperty("quiet", quiet)
    box = QVBoxLayout(panel)
    box.setContentsMargins(18, 14, 18, 14)
    box.setSpacing(8)
    return panel, box


class Organizer(QWidget):
    """Home controls share the classifier's job and saved analysis choices."""

    def __init__(self, library, action):
        super().__init__()
        from PySide6.QtWidgets import QCheckBox, QProgressBar
        from crustel.ui.face_pages import face_workspace
        from crustel.ui.home import Page

        self.library = library
        self.active = True
        pane = library.pane
        body = face_workspace(self, QVBoxLayout(self))
        body.setSpacing(14)
        panel, box = card()
        self.pending = label(section=True)
        box.addWidget(row(self.pending, None, library.link(t("viewer.bc_folders"), Page("folders"))))
        self.choices = []
        for source, key, destination in ((pane.category_check, "analysis.categories", "categories"),
                                         (pane.face_check, "faces.run", "people")):
            choice = QCheckBox(t(key))
            choice.toggled.connect(lambda checked, control=source: self.choose(control, checked))
            self.choices.append((choice, source))
            box.addWidget(row(choice, None, library.link(t("home." + destination), Page(destination))))
        self.progress = QProgressBar()
        self.progress.setFixedHeight(7)
        self.progress.setTextVisible(False)
        box.addWidget(self.progress)
        self.status = label(muted=True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.run = button(t("classifier.run"), self.start, True)
        self.stop = button(t("classifier.stop"), pane.stop_btn.click)
        box.addWidget(row(self.status, None, self.stop, self.run))
        body.addWidget(panel)
        panel, box = card()
        box.addWidget(label(t("faces.merge"), section=True))
        self.missing = {}
        self.revision = None
        for section in ("unnamed_people", "unnamed_avatars"):
            self.missing[section] = library.link("", Page("people", section=section))
        naming, names = card()
        names.addWidget(label(t("faces.unnamed"), section=True))
        names.addWidget(row(*self.missing.values(), None))
        body.addWidget(naming)
        self.suggest = button(t("faces.suggest"), lambda: self.candidates(False))
        self.review = button(t("faces.review"), lambda: self.candidates(True))
        self.undo = button(t("faces.undo_merge"), pane.undo_merge)
        box.addWidget(row(self.suggest, self.review, self.undo, None, library.link(t("home.people"), Page("people"))))
        body.addWidget(panel)
        body.addStretch()
        self.sync()
        if action in ("review", "suggest"):
            self.candidates(action == "review")

    def choose(self, control, checked):
        control.setChecked(checked)
        self.sync()

    def start(self):
        self.library.pane.start()
        self.sync()

    def candidates(self, review):
        if (self.review if review else self.suggest).isEnabled():
            self.library.pane.suggest_merges(review=review, workspace=self)
            self.sync()

    def finish_review(self):
        from crustel.ui.face_pages import FacePage
        self.active = False
        if self.face_pages.currentIndex() > 0:
            dialog = self.face_pages.currentWidget().findChild(FacePage)
            if dialog:
                dialog.reject()

    def sync(self):
        from PySide6.QtCore import QSignalBlocker
        pane = self.library.pane
        if self.revision != self.library.face_revision:
            self.revision = self.library.face_revision
            for section, link in self.missing.items():
                count = sum(1 for _ in self.library.unnamed_groups(section))
                link.setText(f"{t('home.' + section)}  ·  {count:,}")
                link.setEnabled(bool(count))
        idle = pane.run_btn.isEnabled()
        for choice, source in self.choices:
            with QSignalBlocker(choice):
                choice.setChecked(source.isChecked())
            choice.setEnabled(idle and source.isEnabled())
        self.pending.setText(t("home.pending", n=len(self.library.viewer._pending_images)))
        self.run.setVisible(idle)
        self.stop.setVisible(not idle)
        self.stop.setEnabled(pane.stop_btn.isEnabled())
        self.progress.setVisible(not idle)
        self.progress.setRange(pane.progress.minimum(), pane.progress.maximum())
        self.progress.setValue(pane.progress.value())
        self.status.setText("  ".join(filter(None, (pane.status.text(), pane.remaining.text()))))
        available = idle and bool(pane.face_groups) and not pane.face_pages.currentIndex()
        self.review.setEnabled(available and pane.review_btn.isEnabled())
        self.suggest.setEnabled(available and pane.suggest_btn.isEnabled())
        self.undo.setVisible(idle and pane.last_merge is not None)


class Guide(QFrame):
    def __init__(self, library, destinations):
        super().__init__()
        self.setObjectName("homeGuide")
        self.steps = []
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(22, 14, 22, 14)
        self.grid.setSpacing(12)
        self.progress = label()
        self.progress.setObjectName("summaryAccent")
        close = button("×", library.dismiss_guide)
        close.setToolTip(t("tutorial.close"))
        close.setAccessibleName(t("tutorial.close"))
        self.grid.addWidget(row(label(t("home.guide"), section=True), self.progress, None, close), 0, 0, 1, 3)
        for i, page in enumerate(destinations):
            tile, box = card()
            badge = label()
            badge.setAlignment(Qt.AlignCenter)
            badge.setFixedSize(28, 28)
            badge.setObjectName("stepBadge")
            action = button(library.caption(page) + "   →", lambda p=page: library.open(p))
            action.setObjectName("stepAction")
            action.setCursor(Qt.PointingHandCursor)
            description = label(t(f"home.step{i+1}"))
            description.setWordWrap(True)
            description.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            box.addWidget(row(badge, None))
            box.addWidget(description, 1)
            box.addWidget(action)
            self.steps.append((tile, badge, action))
        self.horizontal = None
        self.update_progress(library)
        self.arrange()

    def update_progress(self, library):
        viewer = library.viewer
        done = (bool(library.host.settings.image_roots), bool(viewer._tag_index),
                bool(viewer.collection and (viewer.collection.seen or viewer.collection.explored)))
        self.progress.setText(f"{sum(done)} / 3")
        for i, (_, badge, action) in enumerate(self.steps):
            badge.setText("✓" if done[i] else f"{i+1:02}")
            action.setProperty("primary", all(done[:i]) and not done[i])
            action.style().unpolish(action)
            action.style().polish(action)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        wide = self.width() >= 790
        if self.horizontal == wide:
            return
        self.horizontal = wide
        for i, (tile, _, _) in enumerate(self.steps):
            self.grid.removeWidget(tile)
            self.grid.addWidget(tile, 1 if wide else i+1, i if wide else 0, 1, 1 if wide else 3)
            self.grid.setColumnStretch(i, 1)


class AvatarChart(QWidget):
    colors = ("#7162eb", "#19b6aa", "#ed9760", "#588bea", "#db689b", "#9a79ce")

    def __init__(self, values):
        super().__init__()
        self.setObjectName("summaryChart")
        self.values = values
        self.setFixedSize(178, 178)
        self.setAccessibleName(t("home.avatar_count", n=len(self.values)))

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            ring = QRectF(self.rect()).adjusted(19, 19, -19, -19)
            total = sum(self.values) or 1
            angle = 0
            for i, value in enumerate(self.values):
                span = round(value * 5760 / total)
                gap = min(36, span // 5) if len(self.values) > 1 else 0
                p.setPen(QPen(QColor(self.colors[i % len(self.colors)]), 21, Qt.SolidLine, Qt.FlatCap))
                p.drawArc(ring, 1440 - angle, gap - span)
                angle += span
            p.setPen(self.palette().windowText().color())
            font = self.font()
            font.setPixelSize(25)
            font.setBold(True)
            p.setFont(font)
            p.drawText(self.rect(), Qt.AlignCenter, str(len(self.values)))


class AvatarLegend(QWidget):
    def __init__(self, names, counts):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(12, 0, 0, 0)
        self.grid.setHorizontalSpacing(28)
        self.grid.setVerticalSpacing(8)
        self.grid.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setMinimumWidth(1)
        self.entries = []
        self.columns = 0
        total = sum(counts) or 1
        for i, (name, count) in enumerate(zip(names, counts)):
            dot = label("●")
            dot.setStyleSheet(f"color: {AvatarChart.colors[i % len(AvatarChart.colors)]}")
            caption = label(name)
            caption.setWordWrap(True)
            entry = row(dot, caption, None, label(f"{count:,}   ·   {count/total:.1%}"))
            entry.setMaximumWidth(360)
            self.entries.append(entry)
        self.arrange(1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange(max(1, min(len(self.entries), self.contentsRect().width() // 320)))

    def arrange(self, columns):
        if columns == self.columns:
            return
        self.columns = columns
        for i, entry in enumerate(self.entries):
            self.grid.removeWidget(entry)
            self.grid.addWidget(entry, *divmod(i, columns))


class PhotoCalendar(QWidget):
    def __init__(self, days):
        super().__init__()
        self.setObjectName("summaryChart")
        self.days = days
        self.setMinimumWidth(610)
        self.setFixedHeight(188)
        self.locale = QLocale(get_language())

    def set_year(self, year):
        first = date(year, 1, 1)
        self.start = first - timedelta(days=first.weekday())
        self.cells = {}
        for i in range((date(year, 12, 31) - first).days + 1):
            day = first + timedelta(days=i)
            self.cells[divmod((day - self.start).days, 7)] = day
        self.columns = max(self.cells)[0] + 1
        self.peak = max(self.days.get(day, 0) for day in self.cells.values())
        self.update()

    def geometry_grid(self):
        step = min(20, (self.width() - 48) // self.columns)
        return (self.width() - step * self.columns + 40) // 2, step

    def day_at(self, pos):
        left, step = self.geometry_grid()
        return self.cells.get(((pos.x() - left) // step, (pos.y() - 22) // step))

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            day = self.day_at(event.pos())
            if day:
                count = t("viewer.folder_count", count=self.days.get(day, 0))
                QToolTip.showText(event.globalPos(), f"{day}  ·  {count}", self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def paintEvent(self, event):
        left, step = self.geometry_grid()
        dark = self.palette().window().color().lightness() < 128
        colors = (("#292f3b", "#104736", "#157653", "#26aa69", "#54e58b") if dark else
                  ("#e9edf2", "#a1ebad", "#54cb79", "#249953", "#116537"))
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            font = self.font()
            font.setPixelSize(11)
            p.setFont(font)
            right = left + self.columns * step
            bottom = 26 + 7 * step
            p.setPen(self.palette().windowText().color())
            more = t("home.more_photos")
            end = right - p.fontMetrics().horizontalAdvance(more) - 8
            p.drawText(QRectF(end, bottom, right-end, 20), Qt.AlignRight | Qt.AlignVCenter, more)
            p.drawText(QRectF(end-185, bottom, 100, 20), Qt.AlignRight | Qt.AlignVCenter, t("home.fewer_photos"))
            p.setPen(Qt.NoPen)
            for i, color in enumerate(colors):
                p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(end-78+i*16, bottom+4, 12, 12), 2, 2)
            for (week, weekday), day in self.cells.items():
                x, y = left + week * step, 22 + weekday * step
                p.setPen(self.palette().windowText().color())
                if day.day == 1:
                    month = self.locale.standaloneMonthName(day.month, QLocale.ShortFormat)
                    p.drawText(QRectF(x, 0, 4 * step, 20), Qt.AlignLeft | Qt.AlignVCenter, month)
                if week == 1 and weekday in (0, 2, 4):
                    name = self.locale.standaloneDayName(weekday + 1, QLocale.ShortFormat)
                    p.drawText(QRectF(left-44, y, 38, step), Qt.AlignRight | Qt.AlignVCenter, name)
                count = self.days.get(day, 0)
                level = 0 if not count else max(1, round(4 * (count / self.peak) ** .5))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(colors[level]))
                p.drawRoundedRect(QRectF(x+1, y+1, step-2, step-2), 2, 2)


def calendar_card(days, *, quiet=False):
    panel, box = card(quiet=quiet)
    chart = PhotoCalendar(days)
    years = sorted({day.year for day in days})
    index = len(years) - 1
    period = label()
    older = IconButton("back", lambda: move(-1))
    newer = IconButton("forward", lambda: move(1))
    box.addWidget(row(label(t("home.daily_count"), section=True), None, period, older, newer))
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setObjectName("calendarScroll")
    scroll.setWidgetResizable(True)
    scroll.setWidget(chart)
    scroll.setFixedHeight(chart.height() + scroll.horizontalScrollBar().sizeHint().height())
    box.addWidget(scroll)

    def move(direction):
        nonlocal index
        index += direction
        year = years[index]
        chart.set_year(year)
        total = sum(days.get(day, 0) for day in chart.cells.values())
        period.setText(f"{year}   ·   " + t("viewer.folder_count", count=total))
        chart.setAccessibleName(period.text())
        older.setEnabled(index > 0)
        newer.setEnabled(index < len(years) - 1)

    move(0)
    return panel
