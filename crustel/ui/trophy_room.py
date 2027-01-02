# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Browse the user's discoveries and the original pairs behind trophies."""
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from shiboken6 import isValid
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget,
                               QProgressBar, QVBoxLayout)

from crustel.collection.discoveries import HIDDEN, TROPHIES, combo, level, missions, title
from crustel.core.i18n_manager import t
from crustel.ui.image_grid import decode
from crustel.ui.qt_support import button, label, row


class TrophyRoom(QDialog):
    def __init__(self, pane, *, open_photos=None):
        super().__init__(pane)
        self.open_photos = open_photos
        if open_photos:
            self.setWindowFlags(Qt.Widget)
            self.setObjectName("libraryRoom")
        self.viewer = pane.viewer
        self.setWindowTitle(t("hunt.room"))
        self.resize(820, 520)
        self.book = self.viewer.collection.state.get("hunt", {})
        self.pairs = self.book.get("pairs", [])
        self.unlocked = self.book.get("unlocked", {})
        self.generation = 0
        self.jobs = []
        self.paths = []
        self.pair_list = QListWidget()
        self.trophy_list = QListWidget()
        xp = self.book.get("xp", 0)
        layout = QVBoxLayout(self)
        layout.addWidget(row(label(f"Lv.{level(self.book)}   {title(self.book)}", heading=True),
                             None, label(f"{xp:,} XP   ·   {len(self.unlocked)} / {len(TROPHIES)}")))
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        bar.setValue(xp % 100)
        layout.addWidget(bar)
        library = self.viewer.collection
        explored = library.explored.intersection(self.viewer.all_image_files)
        worlds = {library.info[p][1] for p in explored if p in library.info and library.info[p][1]}
        favorites = sum("photo:"+str(p) in library.favorites for p in self.viewer.all_image_files)
        layout.addWidget(row(label(t("hunt.map"), heading=True), None,
                             label(f"♥ {favorites:,}     {combo(self.book)} COMBO     {xp%100}/100 XP")))
        for name, count, total in (("photos", len(explored), len(self.viewer.all_image_files)),
                                   ("worlds", len(worlds), len(library.worlds))):
            progress = QProgressBar()
            progress.setTextVisible(False)
            progress.setFixedHeight(7)
            progress.setRange(0, max(1, total))
            progress.setValue(count)
            percent = count / max(1, total)
            ratio = f"{percent:.2%}" if 0 < percent < .01 else f"{percent:.1%}"
            layout.addWidget(row(label(t("hunt."+name)), progress,
                                 label(f"{count:,} / {total:,}   ·   {ratio}")))
        if explored:
            themes = {"night": {"night", "night_sky", "starry_sky"},
                      "sea": {"ocean", "beach"}, "friends": {"multiple_girls", "multiple_boys", "group"},
                      "festival": {"festival", "fireworks"}, "sakura": {"cherry_blossoms"}}
            counts = {key: sum(not tags.isdisjoint(self.viewer._tag_index.get(p, {}))
                               for p in explored) for key, tags in themes.items()}
            theme = max(counts, key=counts.get)
            if counts[theme]:
                layout.addWidget(label(f"{t('hunt.style')}   ·   {t('memory.'+theme)}   "
                                       f"{counts[theme]/len(explored):.0%}"))
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left, 2)
        left.addWidget(label(t("hunt.trophies"), heading=True))
        for key in TROPHIES:
            name = "???" if key in HIDDEN and key not in self.unlocked else t("hunt."+key)
            self.trophy_list.addItem(("★  " if key in self.unlocked else "◇  ")+name)
        left.addWidget(self.trophy_list)
        left.addWidget(label(t("hunt.pairs")+f"  ·  {len(self.pairs)}", heading=True))
        for pair in reversed(self.pairs):
            self.pair_list.addItem(f"{pair['date']}   ·   {pair['score']:.2f}%")
            self.pair_list.item(self.pair_list.count()-1).setToolTip(Path(pair["photo"]).name)
        left.addWidget(self.pair_list)
        right = QVBoxLayout()
        body.addLayout(right, 5)
        self.heading = label(heading=True)
        self.description = label(muted=True)
        self.description.setWordWrap(True)
        right.addWidget(self.heading)
        right.addWidget(self.description)
        self.photos = [QLabel(), QLabel()]
        color = "#e7b545" if level(self.book) >= 10 else "#9971fc" if level(self.book) >= 5 else "#456799"
        for photo in self.photos:
            photo.setFixedSize(258, 174)
            photo.setAlignment(Qt.AlignCenter)
            photo.setStyleSheet(f"background:#162136; border:2px solid {color}; border-radius:9px; color:white")
        self.separator = label("♥")
        right.addWidget(row(self.photos[0], self.separator, self.photos[1]))
        self.dates = [label(muted=True), label(muted=True)]
        for caption in self.dates:
            caption.setAlignment(Qt.AlignCenter)
            caption.setFixedWidth(258)
        right.addWidget(row(self.dates[0], None, self.dates[1]))
        self.detail = label()
        self.detail.setWordWrap(True)
        right.addWidget(self.detail)
        self.open_btn = button(t("picker.open_in_viewer"), self.open_pair, True)
        right.addWidget(self.open_btn)
        right.addStretch()
        right.addWidget(label(t("hunt.daily")+"   ·   +30 XP", heading=True))
        for key, value in missions(self.viewer.collection, self.viewer._tag_index, date.today()).items():
            goal = 3 if key == "three" else 1
            right.addWidget(label(("✓  " if value >= goal else "○  ")+t("hunt."+key)+f"    {value}/{goal}"))
        self.trophy_list.currentRowChanged.connect(self.show_trophy)
        self.pair_list.currentRowChanged.connect(self.show_pair)
        if self.pairs:
            self.pair_list.setCurrentRow(0)
        else:
            self.trophy_list.setCurrentRow(0)

    def show_trophy(self, number):
        if number < 0:
            return
        self.pair_list.setCurrentRow(-1)
        key = TROPHIES[number]
        self.heading.setText("???" if key in HIDDEN and key not in self.unlocked else t("hunt."+key))
        self.description.setText(t("hunt.rule_"+key))
        self.display(self.unlocked.get(key))

    def show_pair(self, number):
        if number < 0:
            return
        self.trophy_list.setCurrentRow(-1)
        index = len(self.pairs)-1-number
        self.heading.setText(t("hunt.pairs"))
        self.description.setText(t("hunt.hint"))
        self.display(self.pairs[index], favorite=True)

    def display(self, pair, favorite=False):
        self.generation += 1
        token = self.generation
        for job in self.jobs:
            job.cancel()
        self.jobs.clear()
        self.paths = []
        self.detail.setText(t("hunt.hint"))
        self.open_btn.setEnabled(False)
        for photo in self.photos:
            photo.setText("◇")
            photo.setToolTip("")
        for caption in self.dates:
            caption.clear()
        single = bool(pair and not pair["source"])
        self.photos[0].setVisible(not single)
        self.dates[0].setVisible(not single)
        self.separator.setVisible(not single)
        self.separator.setText("♥" if favorite else "→")
        if pair is None:
            return
        for caption, taken in zip(self.dates, pair.get("taken", [])):
            caption.setText(taken)
        fields = [pair["date"]]
        if not single:
            fields.extend([f"{pair['score']:.2f}%", t("match.common", n=len(pair["common"]))])
        if pair["days"] is not None:
            fields.append(t("match.days", n=pair["days"]))
        self.detail.setText("   ·   ".join(fields))
        for widget, key in zip(self.photos, ("source", "photo")):
            if not pair[key]:
                continue
            path = Path(pair[key])
            widget.setToolTip(str(path))
            if not path.is_file():
                widget.setText(t("viewer.image_failed"))
                continue
            self.paths.append(path)
            def loaded(image, target=widget):
                if isValid(target) and token == self.generation:
                    target.setPixmap(QPixmap.fromImage(image).scaled(254, 170, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            def failed(exc, target=widget):
                if isValid(target) and token == self.generation:
                    target.setText(t("viewer.image_failed"))
            self.jobs.append(self.viewer.tasks.run(lambda p=path: decode(p, 390), loaded, failed))
        self.open_btn.setEnabled(bool(self.paths))

    def open_pair(self):
        if self.open_photos:
            self.open_photos(list(self.paths))
            return
        self.viewer.go("grid", self.paths, folder=(t("hunt.pairs"),))
        self.accept()

    def done(self, result):
        if self.open_photos:
            return
        self.generation += 1
        for job in self.jobs:
            job.cancel()
        super().done(result)
