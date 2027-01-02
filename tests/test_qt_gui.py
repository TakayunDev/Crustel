# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Exercise the real Qt widgets without a display, network or user profile."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image, PngImagePlugin

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QEventLoop, QPoint, QTimer, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from crustel.core.config_manager import LauncherSettings, TAG_MODELS
from crustel.ui.launcher import SettingsDialog, SingleWindowLauncher
from crustel.ui.face_pages import FacePage
from crustel.ui.qt_support import YesNoDialog
from crustel.core.i18n_manager import get_language, set_language, t
from crustel.ui.theme_manager import apply_theme
from crustel.ui.tutorial import STEPS
from crustel.ui.ui_panes import thumbnail_caption


def respond_to_page(page_type, response):
    def present(page, finished=None):
        result = response(page) if callable(response) else response
        if finished:
            finished(result)
        page.deleteLater()

    return patch.object(page_type, "present", present)


class QtGuiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app)

    def setUp(self):
        self.addCleanup(set_language, get_language())
        self.namer = self.enterContext(patch("crustel.analysis.category_names.get_generator")).return_value
        self.namer.batch_size = 16
        self.namer.batch.side_effect = lambda requests: [""] * len(requests)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = [self.root / f"{i}.png" for i in range(3)]
        info = PngImagePlugin.PngInfo()
        info.add_text("Description", "wrld_01234567-89ab-cdef-0123-456789abcdef")
        for path in self.files:
            Image.new("RGB", (240, 120), "#236494").save(path, pnginfo=info)
        self.settings = LauncherSettings(folder.name, folder.name, "test.npz")
        np.savez_compressed(self.settings.db_path(), files=list(map(str, self.files)),
                            tag_names=["sky", "moon"], top_labels=["nature"]*3,
                            sub_labels=["sky"]*3, X=np.array([[.95, .9], [.6, .2], [.1, .8]]))
        self.layout_file = self.root / "window_layout.ini"
        self.win = SingleWindowLauncher(self.settings, first_run=False, layout_file=self.layout_file)
        self.addCleanup(self.close_window)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.resize(1200, 800)
        self.win.show()
        self.viewer = self.win.viewer
        self.wait_for(lambda: len(self.viewer.image_files) == 3 and self.viewer._visible_tags)

    def test_home_slideshow_controls_and_display_modes(self):
        from crustel.ui.home_slideshow import SlideshowSettings, read_settings
        from crustel.ui.home import Page
        self.win.set_home(True)
        home = self.win.library
        player = home.quick.slideshow
        self.assertEqual(player.state["count"], 3)
        old = player.state["photo"]["url"]
        player.step(1)
        self.assertNotEqual(player.state["photo"]["url"], old)
        player.favorite()
        self.assertTrue(player.state["photo"]["favorite"])
        player.set_mode("favorites")
        self.assertEqual(player.state["count"], 1)
        self.assertEqual(read_settings(home.host.preferences)["mode"], "favorites")
        player.set_mode("random")
        dialog = SlideshowSettings(player)
        self.assertIn("interval", dialog.controls)
        dialog.controls["source"].setCurrentIndex(dialog.controls["source"].findData("manual"))
        dialog.controls["manual_title"].setText("Example track")
        player.settings = dialog.values()
        dialog.deleteLater()
        player.start_media()
        current = player.state["photo"]["url"]
        self.assertEqual(player.mediaInfo["title"], "Example track")
        self.assertEqual(player.state["photo"]["url"], current)
        self.app.processEvents()
        window_geometry = self.win.geometry()
        player.toggle_window()
        self.app.processEvents()
        self.assertEqual(player.fullscreen.objectName(), "windowSlideshow")
        self.assertEqual(player.fullscreen.geometry(), home.rect())
        self.assertEqual(self.win.geometry(), window_geometry)
        self.assertTrue(player.fullscreen.quick.rootObject().property("windowMode"))
        player.toggle_window()
        self.assertIsNone(player.fullscreen)
        player.toggle_fullscreen()
        self.app.processEvents()
        self.assertTrue(player.fullscreen.isFullScreen())
        player.toggle_fullscreen()
        self.assertIsNone(player.fullscreen)
        player.save()
        home.navigate(Page("photos"))
        home.navigate(Page("home"))
        self.assertEqual(home.quick.slideshow.settings["mode"], "random")
        self.assertEqual(home.quick.slideshow.mediaInfo["title"], "Example track")

    def test_home_slideshow_song_title_selection(self):
        self.win.set_home(True)
        home = self.win.library
        player = home.quick.slideshow
        with patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("Moonlight", True)):
            player.song_prompt()
        self.assertEqual(player.settings["mode"], "song")
        self.assertEqual(player.settings["song_title"], "Moonlight")
        self.assertGreater(player.state["count"], 0)
        self.assertEqual(player.state["photo"]["label"], "Moonlight")
        items = player.items[:]
        player.set_media({"title": "Different tune"})
        self.assertEqual(player.items, items)
        self.assertEqual(player.settings["song_title"], "Moonlight")

    def test_home_slideshow_window_drag_preserves_photo_click(self):
        self.win.set_home(True)
        home = self.win.library
        player = home.quick.slideshow
        player.toggle_window()
        self.app.processEvents()
        view = player.fullscreen
        point = view.quick.rect().center()
        with patch.object(view, "begin_move", wraps=view.begin_move) as begin:
            QTest.mousePress(view.quick, Qt.LeftButton, Qt.NoModifier, point)
            QTest.mouseMove(view.quick, point + QPoint(40, 20))
            QTest.mouseMove(view.quick, point + QPoint(65, 35))
            QTest.mouseRelease(view.quick, Qt.LeftButton, Qt.NoModifier, point + QPoint(65, 35))
            self.app.processEvents()
            begin.assert_called_once()
        self.assertIs(player.fullscreen, view)
        self.assertEqual(home.active.page.kind, "home")
        owner = view.window()
        origin = owner.pos()
        with (patch.object(owner.windowHandle(), "startSystemMove", return_value=False),
              patch("crustel.ui.home_slideshow.QCursor") as cursor,
              patch.object(owner, "move") as move):
            cursor.pos.side_effect = [QPoint(100, 100), QPoint(135, 120)]
            view.begin_move()
            view.update_move()
            view.end_move()
            move.assert_called_once_with(origin + QPoint(35, 20))
            self.assertIsNone(view.move_origin)
        QTest.mouseClick(view.quick, Qt.LeftButton, Qt.NoModifier, view.quick.rect().center())
        self.wait_for(lambda: home.active.page.kind == "photo")

    def test_home_slideshow_follows_external_track_title(self):
        self.win.set_home(True)
        player = self.win.library.quick.slideshow
        # Supply the same normalized metadata as Windows, without accessing the real session.
        player.settings["source"] = "manual"
        player.set_mode("media_song")
        player.set_media({"title": "Moonlight", "artist": "Example"})
        self.assertEqual(player.state["photo"]["label"], "Moonlight")
        self.assertGreater(player.state["count"], 0)
        player.set_media({"title": "No matching title at all"})
        self.assertEqual(player.state["photo"]["label"], "No matching title at all")
        self.assertTrue(player.song_estimates["media_song"])
        self.assertGreater(player.state["count"], 0)
        player.set_media({})
        self.assertGreater(player.state["count"], 0)
        self.assertNotEqual(player.state["photo"]["label"], "No matching title at all")
        self.assertEqual(player.settings["mode"], "media_song")

    def test_home_window_respects_monitor_work_area(self):
        from PySide6.QtCore import QRect
        from crustel.ui.library_chrome import fit_window
        bounds = QRect(-1920, 40, 1920, 1040)
        self.assertEqual(fit_window(QRect(-1920, 0, 1920, 1080), bounds), bounds)
        self.assertEqual(fit_window(QRect(-1400, 500, 1200, 800), bounds),
                         QRect(-1400, 280, 1200, 800))
        self.win.set_home(True)
        self.app.processEvents()
        rect = self.win.geometry()
        with (patch.object(self.win, "isMaximized", return_value=True),
              patch.object(self.win.screen(), "availableGeometry", return_value=rect.adjusted(0, 0, 0, -48))):
            self.win.library.frame.fit_to_screen()
            self.assertEqual(self.win.contentsMargins().bottom(), 48)
        self.win.library.frame.fit_to_screen()
        self.assertEqual(self.win.contentsMargins().bottom(), 0)

    def test_home_maximized_layout_round_trip(self):
        win = self.win
        win.showMaximized()
        self.wait_for(win.isMaximized)
        for _ in range(2):
            QTest.mouseClick(win.home_button, Qt.LeftButton)
            self.wait_for(lambda: win.library.isVisible() and win.isMaximized())
            self.assertFalse(win.pro_header.isVisible())
            self.assertFalse(win.menuBar().isVisible())
            win.library.more_button.click()
            menu = self.app.activePopupWidget()
            QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(menu.actions()[0]).center())
            self.wait_for(lambda: win.pro_header.isVisible() and win.isMaximized())
            self.assertTrue(win.menuBar().isVisible())
            self.assertTrue(win.horizontal.isVisible())
            self.assertFalse(win.library.isVisible())
        win.showNormal()
        self.wait_for(lambda: not win.isMaximized())

    def test_home_more_menu_preserves_professional_menus(self):
        from shiboken6 import isValid
        win = self.win
        win.set_home(True)
        menus = (win.file_menu, win.theme_menu, win.help_menu)
        for _ in range(3):
            win.library.more_button.click()
            popup = QApplication.activePopupWidget()
            for menu in menus:
                self.assertIn(menu.menuAction(), popup.actions())
            QTest.mouseClick(popup, Qt.LeftButton, pos=popup.actionGeometry(popup.actions()[0]).center())
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertFalse(isValid(popup))
            self.assertFalse(win.home_enabled)
            for menu in menus:
                self.assertTrue(isValid(menu))
                self.assertIn(menu.menuAction(), win.menuBar().actions())
            win.refresh_language()
            win.home_button.click()
            self.assertTrue(win.home_enabled)
            self.assertTrue(win.layout_action.isChecked())

    def test_home_layout_action_recreated(self):
        from shiboken6 import delete
        win = self.win
        win.set_home(True)
        win.set_home(False)
        delete(win.layout_action)
        win.home_button.click()
        self.assertTrue(win.home_enabled)
        self.assertTrue(win.layout_action.isChecked())
        self.assertIn(win.layout_action, win.file_menu.actions())
        win.layout_action.trigger()
        self.assertFalse(win.home_enabled)

    def test_home_similarity(self):
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("similar"))
        hits = [("[95%]", self.files[2]), ("[80%]", self.files[1])]
        with patch("crustel.ui.analysis_panes.run_similar_search_process", return_value=(hits, 0, "")) as run:
            home.findChild(QLineEdit, "similarQuery").dropped.emit(self.files[0])
            self.wait_for(lambda: home.grid is not None and home.active.page.picker.result is not None)
            self.assertEqual([path for _, path in home.grid.images.items], self.files[:0:-1])
            home.grid.clicked.emit(home.grid.images.index(0))
            self.assertEqual(home.active.page.kind, "photo")
            home.back.click()
            self.assertEqual(home.active.page.kind, "similar")
            self.assertEqual(run.call_count, 1)

    def test_first_launch_layout_choice_persists(self):
        from PySide6.QtWidgets import QPushButton
        path = self.root / "choice.ini"

        def launch(force=False):
            self.close_window()
            self.win = SingleWindowLauncher(self.settings, first_run=True, layout_file=path, choose_layout=force)
            self.win.setAttribute(Qt.WA_DontShowOnScreen)
            self.win.show()
            self.app.processEvents()

        with patch("crustel.ui.launcher.Tutorial.show_first_run") as tutorial:
            launch()
            self.assertTrue(self.win.layout_picker.isVisible())
            launch()
            self.assertTrue(self.win.layout_picker.isVisible())
            tutorial.assert_not_called()
            from crustel.ui.runtime_setup import ChoiceCard
            picker = self.win.layout_picker
            self.assertTrue(picker.findChild(ChoiceCard, "choose_home").isChecked())
            picker.findChild(ChoiceCard, "choose_pro").click()
            self.assertFalse(picker.findChild(ChoiceCard, "choose_home").isChecked())
            picker.findChild(QPushButton, "use_layout").click()
            self.app.processEvents()
            tutorial.assert_called_once()
            self.assertTrue(self.win.horizontal.isVisible())
            self.assertTrue(self.win.menuBar().isVisible())
            launch()
            self.assertIsNone(self.win.layout_picker)
            self.assertFalse(self.win.home_enabled)
            self.win.set_home(True)
            launch()
            self.assertIsNone(self.win.layout_picker)
            self.assertTrue(self.win.home_enabled)
            launch(force=True)
            self.assertTrue(self.win.layout_picker.isVisible())
            launch()
            self.assertTrue(self.win.home_enabled)
            self.win.layout_store.remove("interface/home")
            launch()
            self.assertTrue(self.win.layout_picker.isVisible())

    def test_home_first_launch_without_folders(self):
        from dataclasses import replace
        self.close_window()
        self.win = SingleWindowLauncher(replace(self.settings, img_dir=""), first_run=True,
                                        layout_file=self.root / "first.ini")
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.show()
        self.app.processEvents()
        from PySide6.QtWidgets import QPushButton
        self.assertTrue(self.win.layout_picker.isVisible())
        from PySide6.QtWidgets import QLabel
        previews = [w for w in self.win.layout_picker.findChildren(QLabel) if not w.pixmap().isNull()]
        self.assertEqual(len(previews), 2)
        for theme in ("dark", "light", "dark"):
            self.win.apply_current_theme(override=theme)
            self.app.processEvents()
            for preview in previews:
                color = preview.pixmap().toImage().pixelColor(2, 2)
                self.assertEqual(color.lightness() < 128, theme == "dark")
        self.win.layout_picker.findChild(QPushButton, "use_layout").click()
        self.app.processEvents()
        self.assertTrue(self.win.layout_store.value("interface/home", type=bool))
        self.assertTrue(self.win.library.guide.isVisible())
        self.assertFalse(self.win.tutorial.isVisible())
        self.win.library.folder_button.click()
        self.assertEqual(self.win.library.active.page.kind, "folders")

    def select_home_setting(self, key):
        self.win.library.settings_button.click()
        menu = self.app.activePopupWidget()
        action = next(a for a in menu.actions() if a.text() == t(key))
        menu.close()
        action.trigger()

    def test_home_custom_sections_and_reset(self):
        from PySide6.QtWidgets import QCheckBox, QPushButton
        from crustel.ui.home import HOME_SECTIONS, Page
        self.win.set_home(True)
        home = self.win.library
        home.dismiss_guide()
        self.select_home_setting("home.customize")

        def click(text):
            next(b for b in home.editor.findChildren(QPushButton) if b.text() == text).click()
            if text in (t("common.save"), t("common.cancel")):
                stack = find(home.quick.rootObject(), "homeStack")
                visible = [item for item in stack.childItems() if item.isVisible() and item.height() > 0]
                self.assertTrue(any(item.x() == 0 and item.y() == 0 for item in visible))
                for item in visible:
                    self.assertEqual(item.scale(), 1)

        from PySide6.QtCore import QPointF
        from PySide6.QtQuick import QQuickItem

        def find(item: QQuickItem, name):
            if item.objectName() == name:
                return item
            for child in item.childItems():
                match = find(child, name)
                if match is not None:
                    return match

        def center(name):
            item = find(home.quick.rootObject(), name)
            return item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()

        self.win.setMinimumSize(1760, 820)
        self.wait_for(lambda: home.quick.rootObject().property("twoColumns"))
        home.editor.findChild(QCheckBox).click()
        start, end = center("homeCard_recent"), center("homeCard_today")
        self.assertGreater(end.x(), start.x())
        preview = find(home.quick.rootObject(), "homePreview_recent")
        card = find(home.quick.rootObject(), "homeCard_recent")
        offset = preview.position() - card.position()
        QTest.mousePress(home.quick, Qt.LeftButton, pos=start)
        QTest.mouseMove(home.quick, end, 40)
        self.assertEqual(preview.position() - card.position(), offset)
        self.assertGreater(preview.z(), card.z())
        self.wait_for(lambda: find(home.quick.rootObject(), "homeCard_today").x() == 0)
        self.assertLess((center("homeCard_recent") - end).manhattanLength(), 6)
        QTest.mouseRelease(home.quick, Qt.LeftButton, pos=end)
        self.assertEqual(preview.x() - card.x(), offset.x())
        self.assertEqual(center("homePreview_recent").y(), center("homeCard_recent").y())
        self.assertLess(preview.z(), card.z())
        QTest.mouseClick(home.quick, Qt.LeftButton, pos=center("homeCheck_recent"))
        home.editor.findChild(QCheckBox, "autoColumns").click()
        self.assertFalse(home.quick.rootObject().property("twoColumns"))
        self.win.setMinimumSize(2160, 820)
        root = home.quick.rootObject()
        stack = find(root, "homeStack")
        self.wait_for(lambda: stack.width() == 1550)
        self.assertAlmostEqual(stack.x() + stack.width() / 2, root.width() / 2, delta=0.5)
        click(t("common.save"))
        self.assertFalse(home.rail.isVisible())
        self.assertEqual(next(iter(home.home_layout())), "today")
        self.assertFalse(home.home_layout()["recent"])
        home = self.restart_window().library
        self.assertFalse(home.quick.rootObject().property("autoColumns"))
        self.assertFalse(home.rail.isVisible())
        self.assertEqual(next(iter(home.home_layout())), "today")
        self.assertFalse(home.home_layout()["recent"])
        home.navigate(Page("photos"))
        home.customize_home()
        self.win.resize(860, 680)
        self.wait_for(lambda: not home.quick.rootObject().property("twoColumns"))
        start, end = center("homeCard_today"), center("homeCard_recent")
        self.assertEqual(start.x(), end.x())
        self.assertGreater(end.y(), start.y())
        QTest.mousePress(home.quick, Qt.LeftButton, pos=start)
        QTest.mouseMove(home.quick, end, 40)
        self.wait_for(lambda: find(home.quick.rootObject(), "homeCard_recent").y() == 0)
        QTest.mouseRelease(home.quick, Qt.LeftButton, pos=end)
        self.assertEqual(center("homeCard_today").y(), end.y())
        click(t("menu.reset_layout"))
        click(t("common.cancel"))
        self.assertFalse(home.rail.isVisible())
        home.customize_home()
        click(t("menu.reset_layout"))
        click(t("common.save"))
        self.assertTrue(home.rail.isVisible())
        self.assertTrue(home.quick.rootObject().property("autoColumns"))
        self.assertEqual(list(home.home_layout()), list(HOME_SECTIONS))
        self.assertTrue(all(home.home_layout().values()))

    def test_home_rounded_popup_and_context_menus(self):
        from crustel.ui.popup_menu import popup_menu, submenu
        from crustel.ui.quick_access import OPTIONS

        def check_corners(menu):
            self.app.processEvents()
            image = menu.grab().toImage()
            bounds = image.rect()
            self.assertEqual(image.pixelColor(bounds.center()).alpha(), 255)
            for corner in (bounds.topLeft(), bounds.topRight(), bounds.bottomLeft(), bounds.bottomRight()):
                self.assertEqual(image.pixelColor(corner).alpha(), 0)
            y = bounds.center().y()
            scale = image.devicePixelRatio()
            self.assertTrue(0 < image.pixelColor(round(6*scale), y).alpha() < 255)
            self.assertTrue(menu.windowFlags() & Qt.NoDropShadowWindowHint)
            self.assertTrue(menu.testAttribute(Qt.WA_TranslucentBackground))
            menu.close()

        self.win.set_home(True)
        home = self.win.library
        home.rail.persist(list(OPTIONS))
        self.win.resize(760, 710)
        self.app.processEvents()
        home.rail.overflow.click()
        check_corners(self.app.activePopupWidget())
        home.tab_menu(home.tabs.tabRect(0).center())
        check_corners(self.app.activePopupWidget())
        menu = popup_menu(self.viewer)
        child = submenu(menu, "Open")
        child.addAction("Photo")
        child.popup(self.win.pos())
        check_corners(child)
        menu.popup(self.win.pos())
        check_corners(menu)
        self.win.set_home(False)
        self.assertFalse(popup_menu(self.viewer).testAttribute(Qt.WA_TranslucentBackground))
        self.assertTrue(self.win.file_menu.mask().isEmpty())

    def test_home_compact_settings_and_overflow(self):
        from crustel.ui.quick_access import OPTIONS
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        home.rail.persist(list(OPTIONS))
        self.win.resize(760, 710)

        def dimensions():
            self.app.processEvents()
            self.assertTrue(home.rail.overflow.isVisible())
            home.rail.overflow.click()
            menu = self.app.activePopupWidget()
            self.assertTrue(menu.actions())
            height = menu.actionGeometry(menu.actions()[0]).height()
            menu.close()
            return (home.search.height(), home.rail.height(), height, home.quick.rootObject().property("pageHeight"))

        def change(save):
            home.open_settings()
            form = home.body.parentWidget().findChild(SettingsDialog)
            form.compact_home.click()
            if save:
                form.accept()
            else:
                form.reject()
            self.assertEqual(home.active.page.kind, "home")

        normal = dimensions()
        change(False)
        self.assertFalse(home.compact)
        self.assertEqual(home.search.height(), normal[0])
        change(True)
        self.assertTrue(home.compact)
        compact = dimensions()
        self.assertTrue(all(a < b for a, b in zip(compact, normal)), (compact, normal))
        home = self.restart_window().library
        self.assertTrue(home.quick.rootObject().property("dense"))
        self.assertEqual(home.search.height(), compact[0])
        change(True)
        self.assertFalse(home.compact)
        self.assertEqual(home.search.height(), normal[0])

    def test_home_access_visibility_and_shortcut(self):
        from crustel.ui.home import Page
        self.win.set_home(True)
        home = self.win.library
        self.app.setActiveWindow(self.win)
        self.app.processEvents()
        home.search.setFocus()
        QTest.keyClick(home.search, Qt.Key_B, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertTrue(home.rail.isHidden())
        home = self.restart_window().library
        self.assertTrue(home.rail.isHidden())
        self.app.setActiveWindow(self.win)
        self.app.processEvents()
        QTest.keyClick(home.search, Qt.Key_B, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertTrue(home.rail.isVisible())
        QTest.mouseClick(home.rail.buttons["photos"], Qt.LeftButton)
        self.assertTrue(home.rail.buttons["photos"].isChecked())
        home.navigate(Page("photo", self.files, photo=self.files[0]))
        self.assertTrue(home.rail.isHidden())
        home.back.click()
        self.assertTrue(home.rail.isVisible())

    def test_home_access_pins_order_and_overflow(self):
        from PySide6.QtWidgets import QMenu
        from crustel.ui.home import Page
        home = self.setup_home_people()
        rail = home.rail
        home.navigate(Page("folders"))
        folder = home.grid_target(0)
        for page in (folder, Page("person", 1)):
            menu = QMenu(rail)
            rail.pin_action(menu, page)
            menu.actions()[0].trigger()
        rail.edit.click()
        self.assertTrue(rail.editor.isVisible())
        rail.items.item(1).setCheckState(Qt.Unchecked)
        rail.items.insertItem(0, rail.items.takeItem(len(rail.order) - 1))
        rail.save.click()
        self.assertEqual(rail.order[0], "person:1")
        self.assertNotIn("favorites", rail.buttons)
        self.win.resize(700, 700)
        self.app.processEvents()
        self.assertTrue(rail.overflow.isVisible())
        rail.buttons["person:1"].click()
        self.assertEqual(home.active.page.kind, "person")
        self.assertEqual(home.active.page.arg, 1)
        rail.open(rail.pin_key(folder))
        self.assertEqual(home.active.page.folder, folder.folder)
        self.assertTrue(home.active.page.arg)
        rail = self.restart_window().library.rail
        self.assertEqual(rail.order[0], "person:1")
        self.assertIn(rail.pin_key(folder), rail.buttons)
        rail.remove("person:1")
        self.assertNotIn("person:1", rail.buttons)

    def test_home_access_direct_drag_and_portrait(self):
        from PySide6.QtCore import QMimeData, QPointF
        from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
        from PySide6.QtWidgets import QMenu
        from crustel.ui.home import Page
        from crustel.ui.quick_access import RAIL_DRAG

        home = self.setup_home_people()
        rail = home.rail
        menu = QMenu(rail)
        rail.pin_action(menu, Page("person", 1))
        menu.actions()[0].trigger()
        rail.persist(["photos", "favorites", "person:1"])
        self.wait_for(lambda: "person:1" in rail.person_icons)
        self.assertEqual(rail.buttons["person:1"].icon().cacheKey(), rail.person_icons["person:1"][1].cacheKey())
        self.app.processEvents()
        pos = QPoint(rail.buttons["photos"].geometry().left(), rail.height() // 2)
        mime = QMimeData()
        mime.setData(RAIL_DRAG, b"person:1")
        enter = QDragEnterEvent(pos, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(rail, enter)
        self.assertTrue(enter.isAccepted())
        move = QDragMoveEvent(pos, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(rail, move)
        self.assertTrue(move.isAccepted())
        self.assertIsNotNone(rail.drop_x)
        drop = QDropEvent(QPointF(pos), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(rail, drop)
        self.assertTrue(drop.isAccepted())
        self.wait_for(lambda: rail.order[0] == "person:1")
        self.assertEqual(rail.order, ["person:1", "photos", "favorites"])
        rail.buttons["person:1"].click()
        self.assertEqual(home.active.page.arg, 1)
        self.assertEqual(self.restart_window().library.rail.order[0], "person:1")

    def test_home_people_sort(self):
        from datetime import date
        from PySide6.QtWidgets import QComboBox
        from crustel.ui.home import Page
        home = self.setup_home_people()
        paths = home.pane.face_groups[3][1]
        home.pane.face_groups[3] = ("Aaron", paths)
        for i, path in enumerate(self.files):
            self.viewer.collection.info[path] = date(2026, 12, i + 1), "", ""
        home.navigate(Page("people"))
        self.assertEqual(home.grid_target(0).arg, 1)
        for index, expected in [(2, 3), (3, 3), (4, 1), (5, 3), (6, 1)]:
            control = home.findChild(QComboBox, "peopleSort")
            control.setCurrentIndex(index)
            control.activated.emit(index)
            self.assertEqual(home.grid_target(0).arg, expected)
        home.navigate(Page("photos"))
        home.navigate(Page("people"))
        self.assertEqual(home.findChild(QComboBox, "peopleSort").currentIndex(), 6)

    def test_home_guide_shortcuts_and_folder_filter(self):
        from PySide6.QtWidgets import QLineEdit
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        self.assertTrue(home.guide.isVisible())
        home.dismiss_guide()
        self.assertTrue(self.win.preferences.value("guide/seen", type=bool))
        home.rail.buttons["folders"].click()
        self.assertEqual(home.active.page.kind, "folders")
        self.assertTrue(home.rail.isVisible())
        search = home.body.parentWidget().findChild(QLineEdit)
        search.setText("missing-directory-name")
        self.assertTrue(home.grid.isRowHidden(0))
        search.clear()
        self.assertFalse(home.grid.isRowHidden(0))
        self.select_home_setting("home.guide")
        self.assertTrue(home.guide.isVisible())

    def test_home_restart_restores_closed_photo_rotation(self):
        from crustel.ui.home import Page
        self.win.set_home(True)
        home = self.win.library
        home.new_tab(Page("photo", self.files, photo=self.files[0]))
        self.wait_for(self.viewer.rotate_right.isEnabled)
        self.viewer.rotate_right.click()
        home.close_tab(1)
        home = self.restart_window().library
        self.wait_for(lambda: self.viewer.collection.ready)
        home.reopen()
        self.assertEqual(home.active.page.photo, self.files[0])
        self.wait_for(self.viewer.rotate_right.isEnabled)
        self.assertEqual(self.viewer.photo.scene().items()[0].rotation(), 90)

    def test_home_closed_destinations_persist_and_expire(self):
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        for kind in ("photos", "people", "photos", "home"):
            home.new_tab(Page(kind))
            home.close_tab(1)
        self.assertEqual([tab.page.kind for tab in home.closed], ["people", "photos"])
        home.closed[:] = home.load_closed()
        self.assertEqual([tab.page.kind for tab in home.closed], ["people", "photos"])
        home.reopen(home.closed[0])
        self.assertEqual(home.active.page.kind, "people")
        self.assertEqual([tab.page.kind for tab in home.load_closed()], ["photos"])
        home.new_tab(Page("photo", self.files, photo=self.files[0]), background=True)
        home.close_tab(2)
        home.closed[:] = home.load_closed()
        self.assertEqual(home.closed[-1].page.photo, self.files[0])
        with patch.object(Path, "is_file", return_value=False):
            home.reopen()
        self.assertEqual(home.tabs.count(), 2)
        self.assertEqual([tab.page.kind for tab in home.load_closed()], ["photos"])

    def test_home_layout_and_tabs(self):
        from crustel.ui.home import Page
        win = self.win
        self.wait_for(lambda: self.viewer.collection.ready and bool(win.classifier.groups))
        win.home_button.click()
        home = win.library
        self.assertTrue(home.isVisible())
        self.assertFalse(win.horizontal.isVisible())
        self.assertEqual(home.tabs.count(), 1)
        home.navigate(Page("photos"))
        self.assertEqual(home.tabs.count(), 1)
        self.assertEqual(len(home.gallery_view.files), 3)
        home.search.setText("1.png")
        home.submit(True)
        self.assertEqual(home.tabs.count(), 2)
        self.assertEqual(len(home.gallery_view.files), 1)
        QTest.qWait(160)
        QTest.mouseClick(home.gallery_view, Qt.LeftButton, pos=QPoint(60, 80))
        self.wait_for(lambda: self.viewer.mode == "single")
        self.assertEqual(self.viewer.mode, "single")
        self.assertEqual(self.viewer.image_files, [self.files[1]])
        self.assertTrue(home.search.isVisible())
        with patch.object(win.picker, "search") as search:
            self.viewer.find()
            search.assert_called_once_with(self.files[1])
            self.assertFalse(win.horizontal.isVisible())
            self.assertEqual(home.active.page.kind, "similar")
            home.back.click()
        home.back.click()
        self.assertEqual(home.search.text(), "1.png")
        home.close_tab(1)
        home.reopen()
        self.assertEqual(home.search.text(), "1.png")
        for kind in ("people", "categories", "similar", "organize", "favorites", "worlds", "folders"):
            home.navigate(Page(kind))
            self.app.processEvents()
            self.assertTrue(home.search.isVisible())
        home.navigate(Page("photos"))
        home.filters.click()
        self.assertTrue(home.filter_bar.isVisible())
        home.criteria[1].setCurrentIndex(1)
        home.submit()
        self.assertEqual(len(home.gallery_view.files), 3)
        win.set_home(False)
        self.assertTrue(win.horizontal.isVisible())
        self.assertTrue(win.classifier.isVisible())
        self.assertTrue(win.picker.isVisible())
        self.assertEqual(self.viewer.mode, "grid")
        self.assertFalse(win.layout_store.value("interface/home", type=bool))

    def test_home_start_page_date_range_and_shared_thumbnails(self):
        from datetime import date
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        for i, path in enumerate(self.files):
            self.viewer.collection.info[path] = date(2026, 12, i + 1), "", ""
        self.win.set_home(True)
        home = self.win.library
        home.host.preferences.setValue("home/start_page", "photos")
        home.home_button.click()
        self.assertEqual(home.active.page.kind, "photos")
        gallery = home.gallery_view
        self.wait_for(lambda: len(gallery.thumbnails.items) == 3)
        cache = gallery.thumbnails
        with patch("crustel.ui.quick_library.decode") as decode:
            home.navigate(Page("photo", gallery.files, photo=gallery.files[0]))
            home.travel(False)
            QTest.qWait(180)
            self.assertIs(home.gallery_view.thumbnails, cache)
            home.navigate(Page("results", query="png"))
            QTest.qWait(180)
            self.assertIs(home.gallery_view.thumbnails, cache)
            decode.assert_not_called()
        home.filters.click()
        from PySide6.QtCore import QDate
        period = home.date_range
        period.click()
        self.assertTrue(period.popup.isVisible())
        period.calendar.clicked.emit(QDate(2026, 12, 1))
        self.assertTrue(period.popup.isVisible())
        period.calendar.clicked.emit(QDate(2026, 12, 2))
        period.done.click()
        home.submit()
        self.assertEqual(set(home.gallery_view.files), set(self.files[:2]))
        home.navigate(Page("results", filters=(None, None, None, "2026-12-02", None)))
        self.assertEqual(home.gallery_view.files, [self.files[1]])

    def test_home_capture_date_calendar_filters(self):
        from datetime import date
        from PySide6.QtCore import QDate
        from crustel.ui.home import Page

        self.wait_for(lambda: self.viewer.collection.ready)
        for i, path in enumerate(self.files):
            self.viewer.collection.info[path] = date(2026, 12, i + 1), "", ""
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("photos"))
        home.filters.click()
        period = home.date_range
        period.click()
        self.assertTrue(period.popup.isVisible())
        self.assertEqual(period.calendar.days, {date(2026, 12, i) for i in (1, 2, 3)})
        self.assertEqual(period.calendar.selectedDate(), QDate(2026, 12, 3))
        # Both boundaries are selected in the same popup, including empty dates.
        period.calendar.clicked.emit(QDate(2026, 11, 30))
        self.assertTrue(period.popup.isVisible())
        self.assertEqual(period.start, "2026-11-30")
        self.assertEqual(period.editing, "end")
        period.calendar.clicked.emit(QDate(2026, 12, 2))
        self.assertEqual(period.calendar.start, "2026-11-30")
        self.assertEqual(period.calendar.end, "2026-12-02")
        period.done.click()
        self.assertFalse(period.popup.isVisible())
        home.submit()
        self.assertEqual(set(home.gallery_view.files), set(self.files[:2]))
        home.filters.click()
        period.click()
        self.assertEqual(period.calendar.selectedDate(), QDate(2026, 11, 30))
        period.clear_start.click()
        self.assertIsNone(period.start)
        self.assertEqual(period.end, "2026-12-02")
        period.done.click()
        home.submit()
        self.assertEqual(set(home.gallery_view.files), set(self.files[:2]))
        home.filters.click()
        home.clear_filters()
        self.assertFalse(home.active.page.filters)
        self.assertEqual(set(home.gallery_view.files), set(self.files))

    def test_home_avatar_details_search_and_friend_tab(self):
        import json
        from crustel.ui.home import Page
        home = self.setup_home_people()
        home.host.preferences.setValue("avatars/details", json.dumps({
            "sky": {"original": "Original", "features": "furry maid"}}))
        self.assertIn("Original", home.avatar_search_text(1))
        avatar_photo = home.pane.face_groups[1][1][0]
        self.viewer._tag_index[avatar_photo.absolute()] = {"furry": .98, "maid": .97}
        home.navigate(Page("person", 3, section="merge_person"))
        search = home.findChild(QLineEdit, "mergeSearch")
        search.setText("furry maid")
        self.assertEqual(home.grid.images.rowCount(), 1)
        search.setText("ケモノ メイド")
        self.assertEqual(home.grid.images.rowCount(), 1)
        search.setText("furry missing")
        self.assertEqual(home.grid.images.rowCount(), 0)
        home.pane.face_groups[3][1].append(self.files[0])
        home.navigate(Page("person", 1, section="together"))
        home.strip.rootObject().action.emit("group3", 1)
        self.wait_for(lambda: home.tabs.count() == 2)
        self.assertEqual(home.active.page.arg, 3)
        self.assertEqual(home.active.page.section, "photos")
        home.travel(False)  # The new tab has its own history.
        home.tabs.setCurrentIndex(0)
        root = home.strip.rootObject()
        root.action.emit("group3", 0)
        self.wait_for(lambda: home.active.page.friends == (3,))
        self.assertTrue(root.property("selectedNames"))

    def test_home_coalesces_background_updates(self):
        from crustel.ui.home import Library, Page
        self.wait_for(lambda: self.viewer.collection.ready)
        with patch.object(Library, "home", autospec=True, side_effect=Library.home) as build:
            self.win.set_home(True)
            home = self.win.library
            home.timer.stop()
            home.home_button.setFocus()
            home.tick()
            home.tick()
            self.assertEqual(build.call_count, 1)
            home.pane.categories_changed.emit()
            home.tick()
            home.tick()
            self.assertEqual(build.call_count, 1)
            for _ in range(3):
                home.pane.faces_changed.emit()
                home.tick()
            self.assertEqual(build.call_count, 1)
            home.search.setFocus()
            self.assertIs(home.focusWidget(), home.search)
            home.search.setText("draft")
            home.search.setCursorPosition(2)
            home.tick()
            self.assertEqual(build.call_count, 1)
            self.assertEqual(home.search.cursorPosition(), 2)
            home.home_button.setFocus()
            home.tick()
            self.assertEqual(build.call_count, 2)
            self.assertEqual(home.search.text(), "draft")
            home.pane.faces_changed.emit()
            home.navigate(Page("people"))
            home.travel(False)
            home.tick()
            home.tick()
            self.assertEqual(build.call_count, 3)

    def test_home_scroll_after_startup_updates(self):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent
        self.wait_for(lambda: self.viewer.collection.ready)
        files = self.viewer.all_image_files
        self.viewer.all_image_files = []
        self.win.resize(1000, 600)
        self.win.set_home(True)
        home = self.win.library
        home.timer.stop()
        home.home_button.setFocus()
        scene = home.quick
        bar = home.scroll.verticalScrollBar()
        for batch in (files[:1], files[:2], files):
            self.viewer.all_image_files = batch
            home.library_loaded()
            home.tick()
            home.tick()
            QTest.qWait(100)
            self.assertIs(home.quick, scene)
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(scene.height(), scene.rootObject().property("pageHeight"))
        for _ in range(40):
            point = scene.mapFrom(home.scroll.viewport(), QPoint(120, 100))
            wheel = QWheelEvent(QPointF(point), QPointF(scene.mapToGlobal(point)), QPoint(), QPoint(0, -120),
                                Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
            self.app.sendEvent(scene, wheel)
            if bar.value() == bar.maximum():
                break
        self.assertEqual(bar.value(), bar.maximum())
        bottom = scene.mapTo(home.scroll.viewport(), QPoint(0, scene.height()))
        self.assertLessEqual(bottom.y(), home.scroll.viewport().height())

    def setup_home_people(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        pane = self.win.classifier
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename_groups(self.settings, [1, 2], "Raf")
        fg.rename_avatar(self.settings, 1, "Sky")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 3)
        self.win.set_home(True)
        return self.win.library

    def test_home_merge_person(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QPushButton
        home = self.setup_home_people()
        home.navigate(Page("person", 3, section="merge_person"))
        home.grid.grab()
        self.wait_for(lambda: bool(home.grid.images.icons))
        search = home.findChild(QLineEdit, "mergeSearch")
        confirm = home.findChild(QPushButton, "mergePerson")
        self.assertFalse(confirm.isEnabled())
        search.setText("unknown")
        self.assertEqual(home.grid.images.rowCount(), 0)
        search.setText("Sky")
        self.assertEqual(home.grid.images.rowCount(), 1)
        home.grid.setCurrentIndex(home.grid.images.index(0))
        self.assertTrue(confirm.isEnabled())
        confirm.click()
        self.assertEqual(home.active.page.section, "photos")
        self.assertEqual(len(home.gallery_view.files), 3)
        saved = fg.albums(self.settings)
        self.assertEqual([saved[i][0] for i in (1, 2, 3)], ["Raf"] * 3)
        self.assertEqual(saved.avatar_names[1], "Sky")

    def test_home_merge_ranks_similar_unnamed_before_named(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        home = self.setup_home_people()
        fg.rename_groups(self.settings, [2], "Other")
        home.pane.load_faces()
        self.wait_for(lambda: home.pane.face_groups.get(2, ("",))[0] == "Other")
        vectors = {1: np.array([1., 0.]), 2: np.array([0., 1.]), 3: np.array([.9, .1])}
        with patch.object(fg, "group_vectors", return_value=vectors):
            home.navigate(Page("person", 1, section="merge_person"))
            self.wait_for(lambda: home.pane.face_groups.vectors is vectors)
        self.assertIn("Other", home.grid.images.items[1][0])
        search = home.findChild(QLineEdit, "mergeSearch")
        search.setText("Other")
        self.assertEqual(home.grid.images.rowCount(), 1)
        search.clear()
        self.assertIn("Other", home.grid.images.items[1][0])

    def test_home_merge_pull(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QPushButton, QComboBox
        home = self.setup_home_people()
        fg.rename_groups(self.settings, [2], "Other")
        home.pane.load_faces()
        self.wait_for(lambda: home.pane.face_groups.get(2, ("",))[0] == "Other")
        home.navigate(Page("person", 1, section="merge_person"))
        home.grid.selectAll()
        direction = home.findChild(QComboBox, "mergeDirection")
        direction.setCurrentIndex(1)
        home.findChild(QPushButton, "mergePerson").click()
        self.assertEqual(home.active.page.arg, 1)
        self.assertEqual({name for name, _ in fg.albums(self.settings).values()}, {"Raf"})

    def test_home_merge_ctrl_click(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QPushButton
        home = self.setup_home_people()
        fg.rename_groups(self.settings, [2], "Other")
        home.pane.load_faces()
        self.wait_for(lambda: home.pane.face_groups.get(2, ("",))[0] == "Other")
        home.navigate(Page("person", 3, section="merge_person"))
        grid = home.grid
        grid.grab()
        first, second = [grid.visualRect(grid.images.index(i)).center() for i in (1, 0)]
        target = grid.images.items[1][0].split("  ·")[0]
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=first)
        for count in (2, 1, 2):
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, Qt.ControlModifier, second)
            self.assertEqual(len(grid.selectedIndexes()), count)
        home.findChild(QPushButton, "mergePerson").click()
        self.assertEqual({name for name, _ in fg.albums(self.settings).values()}, {target})
        self.assertEqual(len(home.gallery_view.files), 3)

    def test_home_merge_two_unnamed_people(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QCheckBox, QPushButton
        home = self.setup_home_people()
        fg.rename_groups(self.settings, [2], "")
        home.pane.load_faces()
        self.wait_for(lambda: 2 in home.pane.face_groups and not home.pane.face_groups[2][0])
        home.navigate(Page("person", 3, section="merge_person"))
        home.findChild(QCheckBox, "mergeUnnamed").click()
        self.assertEqual(home.grid.images.rowCount(), 1)
        home.grid.setCurrentIndex(home.grid.images.index(0))
        confirm = home.findChild(QPushButton, "mergePerson")
        self.assertTrue(confirm.isEnabled())
        self.assertLess(confirm.mapTo(home, QPoint()).x(), home.width() // 2)
        confirm.click()
        saved = fg.albums(self.settings)
        self.assertNotIn(3, saved)
        self.assertEqual(saved[2][0], "")
        self.assertEqual(len(saved[2][1]), 2)
        self.assertEqual(saved[1][0], "Raf")
        self.assertEqual(len(home.gallery_view.files), 2)

    def test_home_merge_into_unnamed_person(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QPushButton
        home = self.setup_home_people()
        home.navigate(Page("person", 1, section="merge_person"))
        confirm = home.findChild(QPushButton, "mergePerson")
        name = home.findChild(QLineEdit, "mergeName")
        home.grid.setCurrentIndex(home.grid.images.index(0))
        self.assertTrue(name.isVisible())
        self.assertEqual(name.text(), "Raf")
        self.assertTrue(confirm.isEnabled())
        name.clear()
        self.assertFalse(confirm.isEnabled())
        name.setText("New")
        self.assertTrue(confirm.isEnabled())
        home.findChild(QLineEdit, "mergeSearch").setText("3")
        self.assertFalse(confirm.isEnabled())
        home.grid.setCurrentIndex(home.grid.images.index(0))
        name.setText("New")
        confirm.click()
        self.assertEqual(home.active.page.arg, 3)
        self.assertEqual(len(home.gallery_view.files), 3)
        self.assertEqual({name for name, _ in fg.albums(self.settings).values()}, {"New"})

    def test_home_photo_face_opens_person_and_returns(self):
        from crustel.ui.home import Page
        home = self.setup_home_people()
        photo = self.viewer.photo
        path = home.pane.face_groups[1][1][0]
        home.navigate(Page("photo", self.files, photo=path))
        self.wait_for(lambda: not photo.status and bool(photo.face_labels))
        box, _, group = next(iter(photo.face_rects()))
        tabs = home.tabs.count()
        QTest.mouseClick(photo.viewport(), Qt.LeftButton, pos=box.center())
        self.assertEqual(home.active.page.kind, "person")
        self.assertIn(group, home.members(home.active.page.arg))
        self.assertEqual(len(home.gallery_view.files), 2)
        self.assertEqual(home.tabs.count(), tabs)
        home.back.click()
        self.assertEqual(home.active.page.photo, path)
        self.assertEqual(self.viewer.image_files[self.viewer.current_idx], path)
        home.detach(home.tabs.currentIndex())
        window = self.win.extra_windows[0]
        from crustel.ui.image_grid import Photo
        detached = window.findChild(Photo)
        self.wait_for(lambda: not detached.status and bool(detached.face_labels))
        QTest.mouseClick(detached.viewport(), Qt.LeftButton, pos=next(iter(detached.face_rects()))[0].center())
        self.assertEqual(window.active.page.kind, "person")
        window.close()
        self.win.set_home(False)
        with patch.object(home.pane, "open_face") as original:
            photo.faceClicked.emit(group)
            original.assert_called_once_with(group)

    def test_home_shared_portrait_reuses_crop(self):
        from crustel.analysis.face_groups import Face
        from crustel.ui.face_covers import FaceCover
        from crustel.ui.quick_library import load_thumbnail
        photo = self.files[0]
        stat = photo.stat()
        cache = self.root / "avatar_features.sqlite3"
        cache.touch()
        face = Face(1, 1, (5, 5, 80, 80), .92, 1)
        crop = FaceCover(cache, "test", ((photo, face, (stat.st_mtime_ns, stat.st_size)),))
        image = load_thumbnail([crop, photo], 160)
        self.assertIsNotNone(image)
        with patch.object(FaceCover, "read_crop", side_effect=AssertionError):
            self.assertEqual(load_thumbnail([crop, photo], 160).convertToFormat(image.format()), image)

    def test_home_shared_portraits_load_visible_first(self):
        from crustel.ui.home import Page
        from crustel.ui.quick_library import Artwork
        home = self.setup_home_people()
        for g in range(4, 104):
            home.pane.face_groups[g] = (f"Friend {g}", [self.files[0]])
        with patch.object(home, "shared_portrait", return_value=self.files[0]) as portrait:
            home.navigate(Page("person", 1, section="together"))
            root = home.strip.rootObject()
            def ready(item, key):
                if isinstance(item, Artwork) and item.property("artKey") == key:
                    return item.property("ready")
                return any(ready(child, key) for child in item.childItems())
            self.wait_for(lambda: ready(root, "group4"))
            self.assertLess(portrait.call_count, 50)
            strip = root.childItems()[0]
            from PySide6.QtQuick import QQuickItem
            track = root.findChild(QQuickItem, "faceScrollBar")
            self.assertTrue(track.isVisible())
            x = home.strip.width() - 4
            QTest.mousePress(home.strip, Qt.LeftButton, pos=QPoint(x, 16))
            end = QPoint(x, home.strip.height() - 1)
            self.app.sendEvent(home.strip, QMouseEvent(QEvent.MouseMove, end, home.strip.mapToGlobal(end),
                                                      Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
            QTest.mouseRelease(home.strip, Qt.LeftButton, pos=end)
            self.wait_for(lambda: ready(root, "group103"))
            self.assertGreater(strip.property("contentY"), 0)
            self.assertLess(portrait.call_count, 100)

    def test_home_shared_portrait_uses_shared_photo(self):
        from crustel.ui.home import Page
        from crustel.ui.quick_library import Artwork
        home = self.setup_home_people()
        home.pane.face_groups[3][1].append(self.files[0])
        with patch.object(home, "portrait", side_effect=lambda g: self.root / "missing.jpg" if g == 3 else self.files[0]):
            home.navigate(Page("person", 1, section="together"))
            def loaded(item):
                if isinstance(item, Artwork) and item.property("artKey") == "group3":
                    return item.property("ready")
                return any(loaded(child) for child in item.childItems())
            self.wait_for(lambda: loaded(home.strip.rootObject()))

    def test_home_translated_tag_results(self):
        from crustel.ui.home import Page
        set_language("ja")
        self.win.set_home(True)
        home = self.win.library
        self.viewer.set_tag_index({self.files[0]: {"sky": .9}, self.files[1]: {"custom_stars": .8}})
        self.viewer.receive_tag_translations(home.pane.naming_version, {"custom_stars": "星の海"})
        home.update_suggestions()
        self.assertIn("空 (sky)", home.completion.model().stringList())
        self.assertEqual(home.matching(Page("results", query="そら"), self.files), self.files[:1])
        self.assertEqual(home.matching(Page("results", query="星の海"), self.files), self.files[1:2])
        home.complete("空 (sky)")
        self.assertEqual(home.active.page.query, "sky")
        self.assertEqual(home.tabs.tabText(0), "空 (sky)")

    def test_home_avatar_legend_reflows(self):
        from crustel.ui.home_cards import AvatarLegend
        legend = AvatarLegend(list("ABCDEFG"), list(range(1, 8)))
        legend.show()
        for width, columns in ((1100, 3), (420, 1), (720, 2)):
            legend.resize(width, 400)
            self.app.processEvents()
            self.assertEqual(legend.columns, columns)
            for i, entry in enumerate(legend.entries):
                self.assertIs(legend.grid.itemAtPosition(*divmod(i, columns)).widget(), entry)
                self.assertLessEqual(entry.width(), 360)
        legend.close()

    def test_home_chart_theme(self):
        from crustel.ui.home_cards import AvatarChart, PhotoCalendar, calendar_card
        from crustel.ui.library_chrome import library_style
        from crustel.ui.popup_menu import colors
        from datetime import date
        panel = calendar_card({date(2026, 1, 1): 1})
        panel.setObjectName("library")
        charts = [panel.findChild(PhotoCalendar), AvatarChart([1])]
        panel.layout().addWidget(charts[1])
        for dark in (True, False):
            panel.setStyleSheet(library_style(dark))
            panel.ensurePolished()
            for chart in charts:
                self.assertEqual(chart.palette().windowText().color().name(), colors(dark)[3])
                self.assertEqual(chart.palette().window().color().name(), colors(dark)[1])
        panel.deleteLater()

    def test_home_quiet_profile_colors(self):
        from crustel.ui.home import Page
        from crustel.ui.library_chrome import quiet_library_colors
        from crustel.ui.popup_menu import colors
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QFrame, QWidget
        home = self.setup_home_people()
        # Give the third person a shared photo so the together strip has a real candidate.
        home.pane.face_groups[3][1].append(self.files[0])
        self.addCleanup(self.win.apply_current_theme)
        for theme in ("arctic", "cosmic"):
            self.win.apply_current_theme(override=theme)
            palette = self.app.palette()
            dark = palette.window().color().lightness() < 128
            _, surface, border, fg, _, _ = colors(dark)
            quiet, _, _ = quiet_library_colors(surface, border, palette.highlight().color().name())
            self.assertLess(QColor(quiet).saturation(), QColor(surface).saturation())
            for section in ("photos", "together"):
                home.navigate(Page("person", 1, section=section))
                root = home.strip.rootObject()
                self.assertEqual(root.property("primary"), palette.highlight().color())
                self.assertEqual(root.property("selectedInk"), palette.highlightedText().color())
                self.assertAlmostEqual(root.property("selectedTint").alphaF(), .15, places=2)
            home.navigate(Page("person", 1, section="stats"))
            panels = home.body.parentWidget().findChildren(QFrame, "summaryCard")
            self.assertTrue(panels)
            for panel in panels:
                self.assertTrue(panel.property("quiet"))
                for chart in panel.findChildren(QWidget, "summaryChart"):
                    chart.grab()
                    self.assertEqual(chart.palette().window().color().name(), quiet)
                    self.assertEqual(chart.palette().windowText().color().name(), fg)
            home.navigate(Page("person", 1, section="merge_person"))
            self.assertEqual(home.grid.objectName(), "personMergeGrid")
            image = home.grid.viewport().grab().toImage()
            self.assertEqual(image.pixelColor(max(0, image.width()-4), max(0, image.height()-4)).name(), quiet)

    def test_home_photo_calendar(self):
        from datetime import date
        from PySide6.QtCore import QPoint
        from crustel.ui.home_cards import PhotoCalendar, calendar_card
        from crustel.ui.qt_support import IconButton
        days = {date(2012, 1, 1): 2, date(2012, 2, 29): 3, date(2012, 12, 31): 9,
                date(2025, 3, 1): 1}
        panel = calendar_card(days)
        chart = panel.findChild(PhotoCalendar)
        older, newer = panel.findChildren(IconButton)
        self.assertFalse(newer.isEnabled())
        older.click()
        self.assertEqual(chart.columns, 54)
        left, step = chart.geometry_grid()
        for (week, weekday), day in chart.cells.items():
            self.assertEqual(chart.day_at(QPoint(left + week * step + 3, 25 + weekday * step)), day)
        self.assertEqual(chart.cells[9, 2], date(2012, 2, 29))
        self.assertEqual(chart.cells[53, 0], date(2012, 12, 31))
        self.assertFalse(chart.grab().isNull())
        newer.click()
        self.assertEqual(len(chart.cells), 365)
        panel.deleteLater()

    def test_home_person_profile(self):
        from crustel.ui.home import Page
        home = self.setup_home_people()
        home.navigate(Page("people"))
        portrait = home.grid.images.index(0)
        self.assertTrue(portrait.isValid())
        self.assertIsNone(portrait.data(Qt.ToolTipRole))
        QTest.mouseClick(home.grid.viewport(), Qt.BackButton, pos=home.grid.visualRect(portrait).center())
        self.assertEqual(home.active.page.kind, "home")
        home.forward.click()
        self.assertEqual(home.active.page.kind, "people")
        home.navigate(Page("person", 1))
        self.assertEqual(home.members(1), [2, 1])
        self.assertEqual(len(home.gallery_view.files), 2)
        header, strip = home.quick, home.strip
        strip.rootObject().action.emit("group2", 0)
        self.wait_for(lambda: home.active.page.selected == (2,))
        self.assertEqual(len(home.gallery_view.files), 1)
        strip.rootObject().action.emit("group1", 0)
        self.wait_for(lambda: len(home.gallery_view.files) == 2)
        home.travel(False)
        self.assertEqual(len(home.gallery_view.files), 1)
        self.assertIs(home.strip, strip)
        self.assertIs(home.quick, header)
        for section in ("stats", "together", "cover", "avatars"):
            home.navigate(Page("person", 1, section=section))
            self.app.processEvents()
            self.assertIs(home.quick, header)
        self.assertTrue(header.rootObject().property("compact"))
        self.assertLess(home.grid.base_grid.height(), 198)
        header.rootObject().action.emit("manage", 0)
        self.wait_for(lambda: home.avatar_editor is not None)
        self.assertIs(home.quick, header)
        self.assertFalse(self.win.horizontal.isVisible())
        selector = home.avatar_editor.selector
        selector.activated.emit(selector.findData(2))
        self.assertEqual(home.avatar_editor.group, 2)
        home.avatar_editor.photos.click()
        self.wait_for(lambda: home.avatar_editor is None)
        self.assertIs(home.quick, header)
        self.assertEqual(len(home.gallery_view.files), 2)
        self.win.set_home(False)

    def test_home_quick_chrome_settings_and_profile_navigation(self):
        from crustel.ui.launcher import SettingsDialog
        from crustel.ui.quick_library import Artwork
        win = self.win
        self.wait_for(lambda: self.viewer.collection.ready)
        win.set_home(True)
        home = win.library
        self.assertTrue(win.windowFlags() & Qt.FramelessWindowHint)
        self.assertFalse(win.menuBar().isVisible())
        def loaded(item):
            if isinstance(item, Artwork):
                return item.image is not None
            return any(loaded(child) for child in item.childItems())
        self.wait_for(lambda: loaded(home.quick.rootObject()))
        scene = home.quick
        QTest.mouseClick(scene, Qt.LeftButton, pos=QPoint(100, 105))
        self.assertEqual(home.active.page.kind, "home")
        self.assertIs(scene.window(), self.win)
        self.wait_for(lambda: home.active.page.kind == "photo")
        self.assertEqual(home.tabs.count(), 1)
        home.back.click()
        self.assertEqual(home.active.page.kind, "home")
        home.forward.click()
        self.assertEqual(home.active.page.kind, "photo")
        self.select_home_setting("settings.title")
        self.assertEqual(home.active.page.kind, "settings")
        form = home.findChild(SettingsDialog)
        self.assertFalse(form.isWindow())
        self.assertTrue(form.isVisible())
        form.reject()
        self.assertEqual(home.active.page.kind, "photo")
        home.more_button.click()
        menu = self.app.activePopupWidget()
        self.assertEqual(menu.actions()[0].text(), t("home.pro"))
        menu.close()
        menu.actions()[0].trigger()
        self.assertTrue(win.menuBar().isVisible())
        self.assertFalse(win.windowFlags() & Qt.FramelessWindowHint)

    def test_home_cache_usage(self):
        from crustel.ui.launcher import SettingsDialog
        self.win.set_home(True)
        home = self.win.library
        home.open_settings()
        form = home.findChild(SettingsDialog)
        folder = self.root / "usage"
        folder.mkdir()
        form.cache.setText(str(folder))
        file = folder / "face_thumbnails.sqlite3"
        file.write_bytes(bytes(1024))
        form.usage_btn.click()
        self.wait_for(form.usage_refresh.isEnabled)
        self.assertTrue(form.usage_tree.isVisible())
        self.assertFalse(form.cache.isVisible())
        self.assertEqual(form.usage_tree.topLevelItemCount(), 1)
        self.assertEqual(form.usage_tree.topLevelItem(0).child(0).text(0), file.name)
        file.write_bytes(bytes(2048))
        form.usage_refresh.click()
        self.wait_for(form.usage_refresh.isEnabled)
        self.assertEqual(form.usage_tree.topLevelItem(0).toolTip(1), "2,048 B")
        form.hide_usage()
        self.assertTrue(form.cache.isVisible())
        self.assertEqual(form.cache.text(), str(folder))

    def test_home_world_atlas(self):
        from PySide6.QtWidgets import QLineEdit
        from crustel.ui.home import Page
        from crustel.collection.memory_collection import Card
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        cards = [Card(key, key, [path], world=key) for key, path in zip(("Forest", "Ocean"), self.files)]
        with patch.object(self.viewer, "shelf_cards", return_value=cards):
            home.navigate(Page("worlds"))
            self.assertFalse(self.win.horizontal.isVisible())
            search = home.body.parentWidget().findChild(QLineEdit)
            search.setText("ocean")
            index = next(i for i, card in enumerate(cards) if card.world == "Ocean")
            self.assertTrue(home.grid.isRowHidden(1-index))
            self.assertFalse(home.grid.isRowHidden(index))
            home.grid.clicked.emit(home.grid.images.index(index))
            self.assertEqual(home.gallery_view.files, [self.files[1]])

    def test_home_organizer_missing_names(self):
        from PySide6.QtWidgets import QLineEdit
        from crustel.ui.home import Page
        home = self.setup_home_people()
        home.navigate(Page("organize"))
        self.assertEqual(list(home.unnamed_groups("unnamed_people")), [3])
        home.organizer.missing["unnamed_people"].click()
        self.assertEqual(home.grid.images.rowCount(), 1)
        field = home.body.parentWidget().findChild(QLineEdit, "missingName")
        field.setText("River")
        field.returnPressed.emit()
        self.assertEqual(home.pane.face_groups[3][0], "River")
        self.assertFalse(list(home.unnamed_groups("unnamed_people")))
        home.back.click()
        self.assertFalse(home.organizer.missing["unnamed_people"].isEnabled())
        home.organizer.missing["unnamed_avatars"].click()
        self.assertEqual(home.grid.images.rowCount(), 2)
        group = home.grid_target(1).arg
        home.grid.clicked.emit(home.grid.images.index(1))
        field = home.body.parentWidget().findChild(QLineEdit, "missingName")
        field.setText("Mint")
        field.returnPressed.emit()
        self.assertEqual(home.pane.avatar_name(group), "Mint")
        self.assertEqual(home.pane.avatar_name(1), "Sky")
        self.assertEqual(home.grid.images.rowCount(), 1)

    def test_home_organizer(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        home = self.setup_home_people()
        home.navigate(Page("organize"))
        self.assertFalse(self.win.horizontal.isVisible())
        organizer = home.organizer
        organizer.choices[1][0].click()
        self.assertEqual(organizer.choices[1][0].isChecked(), home.pane.face_check.isChecked())
        with patch.object(home.pane, "start") as start:
            organizer.run.click()
            start.assert_called_once_with()
        with patch.object(fg, "suggest_merges", return_value=[fg.MergeCandidate(3, 1, .81, False)]):
            organizer.review.click()
            self.wait_for(lambda: organizer.face_pages.currentIndex() == 1)
            self.assertEqual(home.pane.face_pages.currentIndex(), 0)
            from crustel.ui.analysis_panes import FaceReviewDialog
            dialog = organizer.findChild(FaceReviewDialog)
            for width, height in ((1600, 960), (900, 680)):
                self.win.resize(width, height)
                self.app.processEvents()
                left, right = dialog.stack, dialog.grids[2]
                self.assertEqual(left.size(), right.size())
                self.assertEqual(left.y(), right.y())
                self.assertEqual(right.x() - left.geometry().right() - 1, 12)
                self.assertEqual(dialog.grids[0].gridSize(), right.gridSize())
            home.back.click()
            self.assertEqual(organizer.face_pages.currentIndex(), 0)

    def test_home_collection_card_clicks(self):
        from PySide6.QtCore import QPointF

        def children(item):
            for child in item.childItems():
                yield child
                yield from children(child)

        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        home.dismiss_guide()
        for key in ("favorites", "memories", "folders", "awards", "room"):
            with self.subTest(key=key):
                scene = home.quick
                QTest.qWait(80)
                card = next(item for item in children(scene.rootObject())
                            if item.objectName() == "collection_" + key)
                point = card.mapToScene(QPointF(card.width() / 2, card.height() / 2)).toPoint()
                home.scroll.ensureVisible(point.x(), point.y())
                QTest.mouseClick(scene, Qt.LeftButton, pos=point)
                self.wait_for(lambda: home.active.page.kind == key)
                self.assertEqual(home.tabs.count(), 1)
                home.back.click()

    def test_home_collection_links_and_room(self):
        from crustel.ui.home import Page
        from crustel.ui.trophy_room import TrophyRoom
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        self.viewer._toggle_favorite_key("photo:" + str(self.files[0]))
        for kind in ("folders", "memories", "awards", "favorites"):
            home.navigate(Page(kind))
            self.assertFalse(self.win.horizontal.isVisible())
            self.assertTrue(home.grid.isVisible())
            home.grid.grab()
            self.assertTrue(home.grid.images.cards)
            home.grid.clicked.emit(home.grid.images.index(0))
            if kind == "favorites":
                self.assertEqual(home.active.page.photo, self.files[0])
                self.assertIn(self.files[0], self.viewer.collection.explored)
            else:
                self.assertEqual(home.active.page.kind, "subset")
            home.back.click()
            self.assertEqual(home.active.page.kind, kind)
        home.navigate(Page("room"))
        room = home.findChild(TrophyRoom)
        self.assertFalse(room.isWindow())
        self.assertTrue(room.isVisible())
        room.paths = self.files[:2]
        room.open_pair()
        self.assertEqual(set(home.gallery_view.files), set(self.files[:2]))
        self.assertFalse(self.win.horizontal.isVisible())

    def test_home_photo_controls_and_professional_restore(self):
        from crustel.ui.home import Page
        v = self.viewer
        self.wait_for(lambda: v.collection.ready)
        v.photo_order = "-filename"
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("photos"))
        home.navigate(Page("photo", self.files, photo=self.files[0]))
        self.assertTrue(v.photo_header.isVisible())
        self.assertFalse(v.combo.isVisible())
        self.assertFalse(v.details.isVisible())
        v.photo_info.click()
        self.assertTrue(v.details.isVisible())
        v.next_image.click()
        self.assertEqual(home.active.page.photo, self.files[1])
        self.assertEqual(home.tabs.tabText(home.tabs.currentIndex()), self.files[1].name)
        self.assertTrue(v.photo_similar.isVisible())
        self.assertFalse(v.find_btn.isVisible())
        with patch.object(self.win.picker, "search") as search:
            v.photo_similar.click()
            search.assert_called_once_with(self.files[1])
            self.assertEqual(home.active.page.kind, "similar")
            home.back.click()
        v.photo_like.click()
        self.assertIn("photo:" + str(self.files[1]), v.collection.favorites)
        v.photo_close.click()
        self.assertEqual(home.active.page.kind, "photos")
        home.forward.click()
        self.assertEqual(v.image_files[v.current_idx], self.files[1])
        v.go("grid", self.files[:2], folder=("Album",))
        self.assertEqual(home.active.page.kind, "subset")
        self.assertEqual(len(home.gallery_view.files), 2)
        home.back.click()
        self.win.set_home(False)
        self.assertFalse(v.photo_header.isVisible())
        self.assertTrue(v.combo.isVisible())
        self.assertTrue(v.log.toggle.isVisible())

    def test_home_mouse_back_from_viewer(self):
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("photos"))
        QTest.qWait(180)
        QTest.mouseClick(home.gallery_view, Qt.LeftButton, pos=QPoint(60, 80))
        self.wait_for(lambda: home.active.page.kind == "photo")
        QTest.mouseClick(self.viewer.photo.viewport(), Qt.BackButton)
        self.assertEqual(home.active.page.kind, "photos")
        self.assertTrue(home.gallery_view.isVisible())
        QTest.mouseClick(home.gallery_view, Qt.ForwardButton)
        self.assertEqual(home.active.page.kind, "photo")
        QTest.mouseClick(self.viewer.tags.viewport(), Qt.BackButton)
        self.assertEqual(home.active.page.kind, "photos")

    def test_home_restore_background_tabs_and_window(self):
        from crustel.ui.home import Page
        self.win.layout_action.trigger()
        home = self.win.library
        self.assertTrue(self.win.layout_store.value("interface/home", type=bool))
        home.new_tab(Page("photos"))
        grid = home.gallery_view
        QTest.qWait(160)
        QTest.mouseClick(grid, Qt.MiddleButton, pos=QPoint(60, 80))
        self.wait_for(lambda: home.tabs.count() == 3)
        self.assertEqual(home.tabs.count(), 3)
        self.assertIs(home.gallery_view, grid)
        home.tabs.setCurrentIndex(2)
        self.assertEqual(self.viewer.mode, "single")
        home.detach(2)
        self.assertEqual(home.tabs.count(), 2)
        window = self.win.extra_windows[0]
        self.assertTrue(window.isVisible())
        self.assertEqual(window.active.page.kind, "photo")
        from crustel.ui.image_grid import Photo
        QTest.mouseClick(window.findChild(Photo).viewport(), Qt.BackButton)
        self.assertEqual(window.active.page.kind, "home")
        window.close()
        self.wait_for(lambda: not self.win.extra_windows)
        home.search.setText("0.png")
        home.submit()
        home.search.setText("1.png")
        home.submit()
        home.travel(False)
        self.assertEqual(home.gallery_view.files[0], self.files[0])
        home.travel(True)
        self.assertEqual(home.gallery_view.files[0], self.files[1])
        self.win.layout_action.trigger()
        self.assertFalse(self.win.home_enabled)

    def test_home_photo_links_stay_in_gallery(self):
        from datetime import date, timedelta
        from PySide6.QtCore import QPointF
        from crustel.ui.home import title

        def children(item):
            for child in item.childItems():
                yield child
                yield from children(child)

        self.wait_for(lambda: self.viewer.collection.ready)
        today = date.today()
        previous = today.replace(day=1) - timedelta(days=1)
        files = [self.root / f"shot{i}.png" for i in range(60)]
        self.viewer.all_image_files = files
        for i, path in enumerate(files):
            self.viewer.collection.info[path] = (today if i < 50 else previous, "", "")
        self.win.set_home(True)
        home = self.win.library
        for key, count in (("photos", 60), ("month", 50)):
            QTest.qWait(100)
            scene = home.quick
            link = next(item for item in children(scene.rootObject())
                        if item.property("caption") == title(key))
            point = link.mapToScene(QPointF(link.width()/2, link.height()/2)).toPoint()
            home.scroll.ensureVisible(point.x(), point.y())
            position = scene.mapToGlobal(point)
            QTest.mouseClick(scene, Qt.LeftButton, pos=point)
            self.wait_for(lambda: home.active.page.kind == key)
            gallery = home.gallery_view
            self.assertCountEqual(gallery.files, files[:count])
            QTest.qWait(120)
            QTest.mouseClick(gallery, Qt.LeftButton, pos=gallery.mapFromGlobal(position))
            self.app.processEvents()
            self.assertEqual(home.active.page.kind, key)
            self.assertEqual(home.tabs.tabText(0), title(key))
            home.back.click()

    def test_home_gallery_sorts_within_day_by_capture_time(self):
        from crustel.collection.memory_collection import scan_library
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        files = [self.root / f"VRChat_2026-12-03_{clock}_3840x2160.png"
                 for clock in ("18-30-00.110", "08-00-00.900", "18-30-00.920")]
        for path in files:
            Image.new("RGB", (60, 90)).save(path)
        sort_data = {}
        info = scan_library(files, self.root, lambda: False, lambda _: None, sort_data=sort_data)
        self.assertGreater(sort_data[files[2]][0], sort_data[files[0]][0])
        self.viewer.all_image_files = files
        self.viewer.collection.info = info
        self.viewer.sort_data = sort_data
        self.win.set_home(True)
        home = self.win.library
        home.quick.rootObject().action.emit("recent0", 0)
        self.wait_for(lambda: home.active.page.kind == "photo")
        newest = [files[2], files[0], files[1]]
        self.assertEqual(home.active.page.photo, newest[0])
        self.assertEqual(home.active.page.arg, newest)
        home.navigate(Page("photos"))
        self.assertEqual(home.gallery_view.files, newest)
        home.navigate(Page("photos", order=1))
        self.assertEqual(home.gallery_view.files, newest[::-1])
        home.navigate(Page("photos", order=2))
        self.assertEqual(home.gallery_view.files, sorted(files))

    def test_home_gallery_dates_favorite_and_dark_theme(self):
        from datetime import date
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        info = self.viewer.collection.info
        for i, path in enumerate(self.files):
            info[path] = date(2026, 12, 1 + i), "", ""
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("photos"))
        QTest.qWait(180)
        gallery = home.gallery_view
        self.assertEqual(gallery.files, self.files[::-1])
        self.assertEqual([row["day"] for row in gallery.rows(5)],
                         ["2026-12-03", "2026-12-02", "2026-12-01"])
        x = int(gallery.rootObject().property("cell")) - 24
        QTest.mouseClick(gallery, Qt.LeftButton, pos=QPoint(x, 65))
        self.assertIn("photo:" + str(self.files[2]), self.viewer.collection.favorites)
        self.addCleanup(self.win.apply_current_theme)
        self.win.apply_current_theme(override="dark")
        self.assertTrue(gallery.rootObject().property("dark"))
        self.assertTrue(home.search.palette().text().color().lightness() > 128)
        home.navigate(Page("photos", order=1))
        self.assertEqual(home.gallery_view.files, self.files)

    def test_home_large_gallery_scrollbar(self):
        from datetime import date
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtQuick import QQuickItem
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        for index, path in enumerate(self.files):
            self.viewer.collection.info[path] = date(2026, 12, index+1), "", ""
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("subset", self.files * 7000))
        gallery = home.gallery_view
        QTest.qWait(180)
        root = gallery.rootObject()
        thumb = root.findChild(QQuickItem, "galleryScrollThumb")
        self.assertGreaterEqual(thumb.height(), 48)
        x = gallery.width() - 2
        QTest.mousePress(gallery, Qt.LeftButton, pos=QPoint(x, 24))
        end = QPoint(x, gallery.height() - 1)
        self.app.sendEvent(gallery, QMouseEvent(QEvent.MouseMove, end, gallery.mapToGlobal(end),
                                               Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        QTest.mouseRelease(gallery, Qt.LeftButton, pos=end)
        QTest.qWait(100)
        self.assertAlmostEqual(thumb.y() + thumb.height(), gallery.height(), delta=2)
        self.wait_for(lambda: root.property("scrollDate") == "2026-12-01")
        QTest.mouseClick(gallery, Qt.LeftButton, pos=QPoint(x, 1))
        self.assertAlmostEqual(root.property("scroll"), 0, delta=1)
        self.wait_for(lambda: root.property("scrollDate") == "2026-12-03")
        self.wait_for(lambda: not root.property("skipping"))
        for _ in range(4):
            wheel = QWheelEvent(QPoint(50, 60), gallery.mapToGlobal(QPoint(50, 60)), QPoint(),
                                QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            self.app.sendEvent(gallery, wheel)
        self.wait_for(lambda: root.property("scroll") > 350)

    def test_home_gallery_restores_first_visible_photo(self):
        from crustel.ui.home import Page
        self.wait_for(lambda: self.viewer.collection.ready)
        self.win.set_home(True)
        home = self.win.library
        home.navigate(Page("subset", self.files * 300))
        QTest.qWait(180)
        root = home.gallery_view.rootObject()
        root.restore(240.35)
        QTest.qWait(100)
        anchor = root.anchor()
        self.assertGreater(anchor, 200)
        home.new_tab(Page("people"))
        home.close_tab(home.tabs.currentIndex())
        QTest.qWait(180)
        self.assertAlmostEqual(home.gallery_view.rootObject().anchor(), anchor, delta=0.02)


    def test_viewer_sort_preserves_selection_and_search_ranking(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.grid.select(2)
        view.set_order("-filename")
        self.assertIn("↓ " + t("viewer.sort_filename"), view.sort_btn.text())
        self.assertEqual(view.image_files, self.files[::-1])
        self.assertEqual(view.current_idx, 0)
        self.assertEqual(view.all_image_files, self.files)
        view.sort_data = {p: (i, 3-i, i) for i, p in enumerate(self.files)}
        for field in ("taken", "-modified", "size"):
            view.set_order(field)
            self.assertEqual(view.image_files, self.files)
            self.assertEqual(view.current_idx, 2)
        view.show_search_results([("80%", self.files[1]), ("70%", self.files[0])])
        self.assertEqual(view.image_files, self.files[1::-1])
        self.assertEqual(view.sort_btn.text(), t("viewer.bc_search"))
        view.navigate_back()
        self.assertEqual(view.current_idx, 2)
        view.set_order("-filename")
        view = self.restart_window().viewer
        self.wait_for(lambda: view.collection.ready)
        self.assertEqual(view.image_files, self.files[::-1])

    def test_viewer_scroll_date_tracks_first_visible_picture(self):
        from datetime import date
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        for i, path in enumerate(self.files):
            view.collection.info[path] = (date(2025, 6, i+1), "", "")
        view.go("grid", [p for p in self.files for _ in range(300)])
        grid = view.grid
        self.wait_for_grid_layout(grid)
        bar = grid.verticalScrollBar()
        bar.setSliderDown(True)
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertTrue(view.scroll_date.isVisible())
        self.assertEqual(view.scroll_date.text(), "2025年6月3日")
        bar.setValue(0)
        self.assertEqual(view.scroll_date.text(), "2025年6月1日")
        bar.setSliderDown(False)
        self.assertTrue(view.date_hide.isActive())

    def test_calendar_range_and_today(self):
        from PySide6.QtCore import QDate

        view = self.viewer
        self.wait_for(view.date_btn.isEnabled)
        today = QDate.currentDate()
        first, last = today.addDays(-50), today.addDays(-1)
        for day, path in zip((first, last, today), self.files):
            view.collection.info[path] = (day.toPython(), "", "")
        view.date_btn.click()
        view.range_btn.click()
        view.calendar.clicked.emit(last)
        self.assertTrue(view.date_popup.isVisible())
        view.calendar.clicked.emit(first)
        self.assertFalse(view.date_popup.isVisible())
        self.assertEqual(view.image_files, self.files[:2])
        self.assertIn(first.toPython().isoformat(), view.crumb.text())
        view.date_btn.click()
        view.calendar.clicked.emit(first)
        view.today_btn.click()
        self.assertEqual(view.image_files, self.files[2:])
        self.assertFalse(view.date_popup.isVisible())
        view.collection.info[self.files[2]] = (last.toPython(), "", "")
        view.date_btn.click()
        view.today_btn.click()
        self.assertTrue(view.date_popup.isVisible())
        self.assertEqual(view.date_status.text(), t("viewer.no_images"))
        view.all_dates.click()
        self.assertEqual(view.image_files, self.files)

    def test_floating_calendar_filters_one_day(self):
        from datetime import date
        from PySide6.QtCore import QDate

        view = self.viewer
        self.wait_for(view.date_btn.isEnabled)
        for day, path in zip((1, 3, 3), self.files):
            view.collection.info[path] = (date(2025, 1, day), "", "")
        before = view.grid.geometry()
        view.date_btn.click()
        self.assertTrue(view.date_popup.isVisible())
        self.assertEqual(view.date_popup.windowType(), Qt.Popup)
        self.assertEqual(view.grid.geometry(), before)
        self.assertEqual(view.calendar.days, {date(2025, 1, 1), date(2025, 1, 3)})
        view.calendar.clicked.emit(QDate(2025, 1, 2))
        self.assertTrue(view.date_popup.isVisible())
        view.calendar.clicked.emit(QDate(2025, 1, 3))
        self.assertFalse(view.date_popup.isVisible())
        self.assertEqual(view.image_files, self.files[1:])
        view.open_at(1)
        view.navigate_back()
        self.assertEqual(view.crumb.text(), "2025-01-03")
        view.date_btn.click()
        view.all_dates.click()
        self.assertEqual(view.image_files, self.files)
        self.assertFalse(view.date_popup.isVisible())

    def test_collection_relative_paths_and_legacy_save(self):
        import json
        from crustel.collection.memory_collection import Collection
        from crustel.collection.transfer import unpack_state

        cache = self.root / "legacy"
        cache.mkdir()
        roots = [self.root, self.root / "album"]
        photos = [str(p / "旅行" / "a.png") for p in roots]
        file = cache / "collection-state.json"
        file.write_text(json.dumps({"viewed": photos, "favorites": ["daily", "award:start"],
                                    "hunt": {"pairs": [{"source": photos[0], "photo": photos[1]}]}}))
        old = Collection(cache, roots)
        self.assertEqual(old.seen, set(photos))
        self.assertTrue(old.save())
        data = json.loads(file.read_text(encoding="utf8"))
        self.assertEqual(set(data["viewed"]), {"@0/旅行/a.png", "@1/旅行/a.png"})
        self.assertEqual(Collection(cache, roots).seen, set(photos))
        new = [self.root / "new", self.root / "other"]
        moved = unpack_state(data, new)
        self.assertEqual(moved["hunt"]["pairs"][0]["photo"], str(new[1] / "旅行" / "a.png"))
        self.assertEqual(set(moved["favorites"]), {"daily", "award:start"})
        for bad in ("@2/a.png", "@0/../outside.png", "@0/C:/bad", "@1//share", photos[0]):
            with self.assertRaises(ValueError):
                unpack_state({"viewed": [bad]}, new)

    def test_collection_transfer_and_recovery(self):
        from crustel.collection.discoveries import discover
        from crustel.collection.memory_collection import Collection
        from crustel.collection.transfer import export_collection, read_collection

        self.wait_for(lambda: self.viewer.collection.ready)
        current = self.viewer.collection
        current.favorites.add("photo:" + str(self.files[2]))
        self.assertTrue(current.save())
        source = self.root / "旧PC"
        photo = source / self.files[0].name
        old = Collection(source)
        previous = source.parent / "previous"
        old.seen.add(str(previous / "extra.png"))
        old.favorites.update([str(source), "photo:" + str(photo)])
        old.seen.add(str(photo))
        old.state["covers"] = {str(source): str(photo)}
        discover(old, None, photo, None, {})
        transfer = self.root / "transfer.json"
        export_collection(transfer, old, [source])
        self.assertNotIn(self.root.name, transfer.read_text(encoding="utf8"))
        self.assertEqual(set(read_collection(transfer)[1]["viewed"]), {"@0/0.png", "@1/extra.png"})
        destination = self.root / "moved"
        with patch("crustel.ui.launcher.QFileDialog.getExistingDirectory", return_value=str(destination)), \
                patch("crustel.ui.launcher.QFileDialog.getOpenFileName", return_value=(str(transfer), "")), \
                patch("crustel.ui.launcher.YesNoDialog.exec", side_effect=[QMessageBox.No, QMessageBox.Yes]), \
                patch.object(QMessageBox, "information"), patch.object(QMessageBox, "warning") as warning:
            self.win.actions_by_key["transfer.import"].trigger()
            self.assertIs(self.viewer.collection, current)
            self.assertFalse(list(self.root.glob("Crustel-backup-*.json")))
            self.win.import_records()
            warning.assert_not_called()
        restored = self.viewer.collection
        self.assertEqual(restored.explored, {self.files[0]})
        self.assertEqual(restored.seen, {str(self.files[0]), str(destination / "extra.png")})
        self.assertEqual(restored.favorites, {str(self.root), "photo:" + str(self.files[0])})
        self.assertEqual(restored.state["covers"][str(self.root)], str(self.files[0]))
        self.assertEqual(restored.state["hunt"]["unlocked"]["first"]["photo"], str(self.files[0]))
        self.assertEqual(restored.state["hunt"]["xp"], old.state["hunt"]["xp"])
        backup, = self.root.glob("Crustel-backup-*.json")
        self.assertEqual(read_collection(backup)[1]["favorites"], ["photo:@0/2.png"])
        with patch("crustel.ui.launcher.QFileDialog.getOpenFileName", return_value=(str(backup), "")), \
                patch("crustel.ui.launcher.YesNoDialog.exec", return_value=QMessageBox.Yes), \
                patch.object(QMessageBox, "information"), patch.object(QMessageBox, "warning") as warning:
            self.win.import_records()
            warning.assert_not_called()
        self.assertEqual(self.viewer.collection.favorites, current.favorites)

    def test_collection_transfer_rejects_invalid_records(self):
        import json
        self.wait_for(lambda: self.viewer.collection.ready)
        transfer = self.root / "transfer.json"
        library = self.viewer.collection
        before = library.file.read_bytes()
        with patch("crustel.ui.launcher.QFileDialog.getSaveFileName", return_value=(str(transfer), "")), \
                patch.object(QMessageBox, "information"):
            self.win.actions_by_key["transfer.export"].trigger()
        data = json.loads(transfer.read_text(encoding="utf8"))
        data["state"]["hunt"] = {"xp": "broken"}
        transfer.write_text(json.dumps(data), encoding="utf8")
        with patch("crustel.ui.launcher.QFileDialog.getOpenFileName", return_value=(str(transfer), "")), \
                patch.object(QMessageBox, "warning") as warning:
            self.win.import_records()
            warning.assert_called_once()
        self.assertEqual(library.file.read_bytes(), before)

    def test_yes_no_shortcuts_in_all_languages(self):
        from crustel.core.i18n_manager import SUPPORTED_LANGS

        for lang in SUPPORTED_LANGS:
            set_language(lang)
            for key, answer in ((Qt.Key_Y, QMessageBox.Yes), (Qt.Key_N, QMessageBox.No)):
                with self.subTest(lang=lang, key=key):
                    dialog = YesNoDialog(self.win, t("viewer.trash"), "test")
                    dialog.setIcon(QMessageBox.Warning)
                    dialog.open()
                    self.assertEqual(dialog.button(QMessageBox.Yes).text(), f"{t('common.yes')} (Y)")
                    self.assertEqual(dialog.button(QMessageBox.No).text(), f"{t('common.no')} (N)")
                    QTest.keyPress(dialog.defaultButton(), Qt.Key_Alt)
                    self.assertIn("(&Y)", dialog.button(QMessageBox.Yes).text())
                    self.assertIn("(&N)", dialog.button(QMessageBox.No).text())
                    QTest.keyRelease(dialog.defaultButton(), Qt.Key_Alt)
                    self.assertNotIn("&", dialog.button(QMessageBox.Yes).text())
                    self.assertNotIn("&", dialog.button(QMessageBox.No).text())
                    QTest.keyClick(dialog.defaultButton(), key, Qt.AltModifier)
                    self.assertEqual(dialog.result(), answer)
                    self.assertFalse(dialog.isVisible())
                    dialog.deleteLater()

    def test_delete_requires_confirmation_and_ignores_non_image_controls(self):
        view = self.viewer
        view.grid.select(1)
        prompts = []
        with (patch.object(YesNoDialog, "exec", lambda dialog: prompts.append(dialog) or QMessageBox.No),
              patch("crustel.ui.ui_panes.QFile") as file):
            QTest.keyClick(view.grid, Qt.Key_Delete)
            self.assertEqual(len(prompts), 1)
            prompt = prompts[0]
            self.assertIn(str(self.files[1]), prompt.text())
            self.assertEqual(prompt.defaultButton(), prompt.button(QMessageBox.No))
            self.assertEqual(prompt.icon(), QMessageBox.Warning)
            QTest.keyClick(view.tag_input, Qt.Key_Delete)
            view.show_folders()
            QTest.keyClick(view.grid, Qt.Key_Delete)
            self.assertEqual(len(prompts), 1)
            file.assert_not_called()
        self.assertTrue(self.files[1].is_file())

    def test_reload_prunes_deleted_rows_without_running_analysis(self):
        visual = self.root / "visual_features.npz"
        np.savez(visual, files=list(map(str, self.files)), V=np.eye(3))
        self.files[1].unlink()
        previous = self.win.cleanup_job
        self.win.reload()
        self.wait_for(lambda: self.win.cleanup_job is not previous and self.win.cleanup_job.done())
        self.win.cleanup_job.result()
        for db, key in [(self.settings.db_path(), "X"), (visual, "V")]:
            with np.load(db) as data:
                self.assertEqual(data["files"].tolist(), [str(self.files[0]), str(self.files[2])])
                self.assertEqual(len(data[key]), 2)

    def test_delete_single_photo_and_navigate_back(self):
        view = self.viewer
        path = self.files[1]
        view.open_at(1)
        self.wait_for(lambda: view.photo_job.done() and view.metadata_job.done() and view.collection.ready)
        with (patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes),
              patch("crustel.ui.ui_panes.QFile") as file):
            file.return_value.moveToTrash.side_effect = lambda: path.rename(self.root / "trash.tmp")
            QTest.keyClick(view.photo, Qt.Key_Delete)
            file.assert_called_once_with(str(path))
        self.assertEqual(view.mode, "single")
        self.assertEqual(view.image_files[view.current_idx], self.files[2])
        view.navigate_back()
        self.assertEqual(view.image_files, [self.files[0], self.files[2]])
        self.assertNotIn(path, view.all_image_files)
        self.wait_for(lambda: self.files[2] in self.win.classifier.locations)
        self.assertNotIn(path, self.win.classifier.locations)
        self.wait_for(lambda: self.win.cleanup_job.done())
        self.win.cleanup_job.result()
        with np.load(self.settings.db_path()) as data:
            self.assertNotIn(str(path), data["files"].tolist())

    def test_image_menu_copy_and_default_app(self):
        from PySide6.QtWidgets import QMenu

        def select(menu, pos):
            entries = {a.text(): a for a in menu.actions()}
            entries[t("viewer.copy_image")].trigger()
            opening = entries[t("common.open")].menu()
            actions = {a.text(): a for a in opening.actions()}
            self.assertIn(t("common.open_location"), actions)
            actions[t("viewer.open_default")].trigger()
            self.assertIn(t("viewer.related"), entries)

        self.wait_for(lambda: self.viewer.collection.ready)
        picker = self.win.picker
        picker.items = [("[95%]", self.files[2])]
        class TestMenu(QMenu):
            exec = select

        with (patch("crustel.ui.qt_support.QMenu", TestMenu),
              patch("crustel.ui.qt_support.QGuiApplication") as app,
              patch("crustel.ui.qt_support.QDesktopServices.openUrl", return_value=True) as launch):
            copied = app.clipboard.return_value.setImage
            for pane, index in ((self.viewer, 2), (picker, 0)):
                pane.context(index, None)
                self.wait_for(lambda: copied.called)
                image = copied.call_args.args[0]
                self.assertEqual((image.width(), image.height()), (240, 120))
                self.assertEqual(Path(launch.call_args.args[0].toLocalFile()), self.files[2])
                copied.reset_mock()
                launch.reset_mock()

    def test_context_trash_uses_clicked_image_and_handles_failure(self):
        from PySide6.QtWidgets import QMenu

        class TestMenu(QMenu):
            def exec(self, pos):
                self.actions()[-1].trigger()

        view = self.viewer
        view.grid.select(0)
        with (patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes),
              patch("crustel.ui.ui_panes.QFile") as file,
              patch.object(QMessageBox, "warning") as warning,
              patch("crustel.ui.qt_support.QMenu", TestMenu)):
            file.return_value.moveToTrash.return_value = False
            view.context(2, None)
            file.assert_called_once_with(str(self.files[2]))
            warning.assert_called_once()
        self.assertEqual(view.image_files, self.files)
        self.assertTrue(self.files[2].is_file())

    def test_delete_from_similarity_results(self):
        from crustel.ui.similarity_cards import Search

        picker = self.win.picker
        entry = Search(self.files[0], 65, 20, "precise",
                       [("[95%]", self.files[1]), ("[91%]", self.files[2])], ())
        picker.history.append(entry)
        picker.history_strip.addItem("test")
        picker.present(entry)
        with (patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes),
              patch("crustel.ui.ui_panes.QFile") as file):
            QTest.keyClick(picker.grid, Qt.Key_Delete)
            file.assert_called_once_with(str(self.files[1]))
        self.assertEqual(picker.items, [("[91%]", self.files[2])])
        self.assertNotIn(self.files[1], self.viewer.image_files)

    def test_category_download_permission_and_retry(self):
        from crustel.analysis import category_names
        pane = self.win.classifier
        self.wait_for(lambda: len(pane.locations) == 3)
        set_language("ja")
        root, model = pane.translation_key()
        with patch("crustel.ui.analysis_panes.YesNoDialog.ask", return_value=QMessageBox.No) as ask, \
                patch.object(category_names, "model_folder") as download, \
                patch.object(category_names, "get_generator", side_effect=category_names.DownloadRequired(model)):
            pane.schedule_naming()
            self.wait_for(lambda: not pane.download_translation.isHidden())
            self.assertIn(model, ask.call_args.args[2])
            self.assertIn(str(root / "models"), ask.call_args.args[2])
            pane.request_translation_download(root, model)
            ask.assert_called_once()
            download.assert_not_called()
            ask.return_value = QMessageBox.Yes
            pane.download_translation.click()
            self.wait_for(lambda: download.called and not pane.active_downloads)
            download.assert_called_once_with(root, model, download=True)
            self.assertTrue(pane.download_translation.isHidden())
            self.assertEqual(ask.call_count, 2)

    def test_generated_category_titles_and_search(self):
        pane = self.win.classifier
        self.wait_for(lambda: len(pane.locations) == 3)
        set_language("ja")
        pane.refresh_language()
        self.namer.batch.side_effect = lambda requests: [
            ("夜空" if broad else "月の光") if "alpha" in tags or "moon" in tags else ("海辺" if broad else "波打ち際")
            for tags, broad in requests]
        np.savez(self.settings.db_path(), files=list(map(str, self.files)),
                 top_labels=["alpha", "alpha", "beta"], sub_labels=["sub1", "sub1", "sub2"])
        pane.refresh_categories()
        self.wait_for(lambda: "alpha" in pane.groups)
        pane.set_category_tags({p.absolute(): {"moon" if i < 2 else "sea": .9}
                                for i, p in enumerate(self.files)})
        self.wait_for(lambda: len(pane.generated_titles) == 4)
        self.assertIn("夜空", pane.categories.images.index(0).data())
        pane.category_search.click()
        pane.category_query.setText("月の")
        self.assertEqual(pane.keys, ["alpha"])
        pane.choose(pane.categories.images.index(0))
        self.assertEqual(pane.keys, ["sub1"])
        pane.choose(pane.categories.images.index(0))
        self.assertEqual(pane.category_filter, ("alpha", "sub1"))
        self.assertIn("月の光", pane.filters.item(1).text())
        self.assertIn("夜空", pane.location.text())
        self.assertEqual(self.viewer.crumb.text(), "夜空 / 月の光")
        self.assertIn(self.viewer.crumb.text(), self.viewer.category_label.text())
        pane.category_query.setText("SUB2")
        self.assertFalse(pane.keys)
        pane.go_up()
        self.assertEqual(pane.keys, ["beta"])
        pane.category_search.click()
        self.assertEqual(pane.keys, ["alpha", "beta"])
        self.assertEqual(pane.category_label("sub1"), "sub1")
        set_language("en")
        pane.refresh_language()
        self.viewer.refresh_language()
        self.assertEqual(self.viewer.crumb.text(), "alpha / sub1")
        self.assertEqual(pane.category_filter, ("alpha", "sub1"))

    def test_category_modes_reuse_viewer_tags(self):
        pane = self.win.classifier
        self.wait_for(lambda: len(pane.locations) == 3)
        saved = pane.locations
        first, second, third = self.files
        self.viewer.set_tag_index({
            first: {"solo": .9, "portrait": .8, "kimono": .9, "beach": .9},
            second: {"1girl": .9, "1boy": .8, "beach": .8},
            third: {"no_humans": .9, "forest": .9},
        })
        with patch("crustel.ui.analysis_panes.run_classify_process") as run:
            pane.category_mode.setCurrentIndex(pane.category_mode.findData("people"))
            self.wait_for(lambda: len(pane.locations) == 3)
            self.assertEqual(pane.locations[second][0], t("category.pair"))
            pane.category_mode.setCurrentIndex(pane.category_mode.findData("place"))
            self.wait_for(lambda: len(pane.locations) == 3)
            self.assertEqual(pane.keys[0], t("category.water"))
            pane.choose(pane.categories.images.index(0))
            self.assertCountEqual(self.viewer.image_files, [first, second])
            pane.category_mode.setCurrentIndex(pane.category_mode.findData("outfit"))
            self.wait_for(lambda: len(pane.locations) == 3)
            self.assertEqual(pane.locations[first][0], t("category.japanese"))
            pane.open_category(first)
            self.assertEqual(self.viewer.image_files, [first])
            pane.category_mode.setCurrentIndex(0)
            self.assertIs(pane.locations, saved)
            run.assert_not_called()

    def test_multiple_image_folders(self):
        from crustel.core.config_manager import load_settings, save_settings

        dialog = SettingsDialog(self.win, self.settings)
        config = self.root / "folders.json"
        for name in ("A", "B"):
            folder = self.root / name
            folder.mkdir()
            Image.new("RGB", (12, 12)).save(folder / "same.png")
        self.assertTrue(dialog.remove_btn.isEnabled())
        with patch("crustel.ui.launcher.QFileDialog.getExistingDirectory",
                   return_value=str(self.root / "A")):
            dialog.change_folder()
        with patch("crustel.ui.launcher.QFileDialog.getExistingDirectory",
                   return_value=str(self.root / "B")):
            dialog.add_folder()
            dialog.add_folder()
        save_settings(dialog.values(), config)
        roots = load_settings(config).image_roots
        self.assertEqual(roots, (self.root / "A", self.root / "B"))
        self.viewer.reload(roots, self.root)
        self.wait_for(lambda: self.viewer.collection.ready and len(self.viewer.groups) == 2)
        self.assertEqual(self.viewer.all_image_files, [p / "same.png" for p in roots])
        self.viewer.set_order("-folder")
        self.assertEqual(self.viewer.current_idx, 1)
        self.viewer.open_at(0)
        self.assertEqual(self.viewer.image_files, [roots[1] / "same.png"])
        dialog.folders.setCurrentRow(0)
        dialog.remove_btn.click()
        self.assertEqual(dialog.values().image_roots, roots[1:])
        self.assertTrue(dialog.remove_btn.isEnabled())
        dialog.remove_btn.click()
        self.assertFalse(dialog.remove_btn.isEnabled())
        self.assertFalse(dialog.change_btn.isEnabled())
        save_settings(dialog.values(), config)
        self.assertEqual(load_settings(config).image_roots, ())
        with patch("crustel.ui.launcher.QFileDialog.getExistingDirectory", return_value=str(roots[0])):
            dialog.add_folder()
        self.assertEqual(dialog.values().image_roots, roots[:1])

    def test_unconfigured_library(self):
        from dataclasses import replace
        self.win.settings = replace(self.settings, img_dir="")
        with patch("crustel.ui.ui_panes.scan_images_and_groups") as scan, \
                patch("crustel.ui.launcher.prune_library") as prune, \
                patch("crustel.ui.analysis_panes.run_classify_process") as classify:
            self.win.reload()
            self.win.classifier.start()
            self.win.picker.start()
            self.win.clean_library()
            self.assertEqual(self.viewer.all_image_files, [])
            self.assertFalse(self.win.classifier.groups)
            self.assertFalse(self.viewer._tag_index)
            guide = self.win.tutorial
            guide.show()
            self.assertFalse(guide.sample_button.isEnabled())
            guide.confirm.click()
            self.assertEqual(guide.index, 1)
            guide.go(STEPS.index("analysis"))
            self.assertFalse(guide.run.isEnabled())
            guide.close()
            scan.assert_not_called()
            prune.assert_not_called()
            classify.assert_not_called()
        self.win.settings = self.settings
        self.win.reload()
        self.wait_for(lambda: len(self.viewer.all_image_files) == 3)

    def test_root_folder_translates_without_rescanning(self):
        from crustel.core.i18n_manager import SUPPORTED_LANGS

        sub = self.root / "(Root)"
        sub.mkdir()
        Image.new("RGB", (12, 12)).save(sub / "other.png")
        view = self.viewer
        view.reload(str(self.root), self.root)
        self.wait_for(lambda: view.collection.ready and len(view.cards) == 2)
        for lang in SUPPORTED_LANGS:
            set_language(lang)
            view.refresh_language()
            title = t("common.root_folder")
            idx = view.combo.findData(".")
            self.assertGreater(idx, 0)
            self.assertEqual(view.combo.itemText(idx), f"{title} (3)")
            self.assertEqual(view.cards[idx-1].title, title)
            self.assertEqual(view.groups["(Root)"], [sub / "other.png"])
        view._on_folder_filter_changed(idx)
        set_language("en")
        view.refresh_language()
        self.assertEqual(view.crumb.text(), "(Root)")
        self.assertEqual(view.image_files, self.files)
        self.assertEqual(view.combo.currentData(), ".")

    def test_viewer_presets_and_live_custom_limits(self):
        from crustel.core.config_manager import load_settings, save_settings
        from crustel.core.viewer_limits import ViewerLimits, resolve_limits
        from crustel.ui.launcher import ViewerPerformanceDialog

        with patch("os.process_cpu_count", return_value=24), \
                patch("crustel.core.viewer_limits.available_mib", return_value=12288):
            self.assertEqual(resolve_limits("standard", None), ViewerLimits(16, 8, 3, 512, 2048))
            self.assertEqual(resolve_limits("fast", None).thumbnails, 24)
            self.assertEqual(resolve_limits("eco", None).thumbnails, 4)
        with patch("crustel.core.viewer_limits.available_mib", return_value=500):
            self.assertEqual(resolve_limits("standard", None).radius, 0)
        config = self.root / "viewer.json"
        dialog = SettingsDialog(self.win, self.settings)
        self.assertEqual(dialog.viewer_profile.currentData(), "standard")
        details = ViewerPerformanceDialog(dialog, "standard", ViewerLimits())
        self.assertTrue(all(box.isReadOnly() for box in details.fields.values()))
        dialog.viewer_profile.setCurrentIndex(dialog.viewer_profile.findData("custom"))
        expected = ViewerLimits(3, 2, 0, 64, 128)

        def customize(details):
            for key, field in details.fields.items():
                self.assertFalse(field.isReadOnly())
                field.setValue(getattr(expected, key))
            return details.DialogCode.Accepted

        with patch.object(ViewerPerformanceDialog, "exec", customize):
            dialog.viewer_details()
        with (patch("crustel.ui.launcher.SettingsDialog", return_value=dialog),
              patch.object(dialog, "exec", return_value=dialog.DialogCode.Accepted),
              patch("crustel.ui.launcher.save_settings", side_effect=lambda s: save_settings(s, config)),
              patch.object(self.win, "reload") as reload):
            self.win.edit_settings()
            reload.assert_not_called()
        self.assertEqual(load_settings(config).viewer_custom, expected)
        self.assertEqual(load_settings(config).viewer_profile, "custom")
        self.assertEqual(self.win.tasks.limits, expected)
        self.assertEqual(self.win.tasks.thumbnail_workers, 3)
        self.viewer.open_at(1)
        self.wait_for(lambda: self.viewer.photo.status is None)
        self.viewer.prefetch_photos()
        self.assertFalse(self.viewer.photo_requests)

    def test_prefetch_three_in_each_direction(self):
        from crustel.core.viewer_limits import ViewerLimits

        self.win.tasks.configure(ViewerLimits())
        paths = [self.root / f"near{i}.png" for i in range(9)]
        for path in paths:
            path.write_bytes(self.files[0].read_bytes())
        self.viewer.go("single", paths, 4)
        self.wait_for(lambda: len(self.viewer.photo_requests) == 7)
        self.assertEqual({key[0] for key in self.viewer.photo_requests}, set(paths[1:8]))
        self.viewer.move_image(1)
        self.wait_for(lambda: len(self.viewer.photo_requests) == 7)
        self.assertEqual({key[0] for key in self.viewer.photo_requests}, set(paths[2:9]))

    def test_resource_limits_saved_without_restarting_analysis(self):
        from crustel.core.config_manager import load_settings, save_settings
        from crustel.core.app_logic import _build_child_env

        config = self.root / "limits.json"
        dialog = SettingsDialog(self.win, self.settings, self.win)
        self.assertEqual(dialog.cpu_limit.value(), 50)
        self.assertEqual(dialog.gpu_limit.value(), 50)
        for slider in (dialog.cpu_limit, dialog.gpu_limit):
            self.assertEqual(slider.orientation(), Qt.Horizontal)
            self.assertEqual(slider.maximum(), 100)
        self.assertEqual(dialog.cpu_limit.minimum(), 1)
        self.assertEqual(dialog.gpu_limit.minimum(), 0)
        with patch("os.process_cpu_count", return_value=24):
            dialog.cpu_limit.setValue(25)
            self.assertEqual(dialog.cpu_count.text(), "6 / 24")
        dialog.gpu_limit.setValue(75)
        self.assertEqual(dialog.cpu_percent.text(), "25%")
        self.assertEqual(dialog.gpu_percent.text(), "75%")
        with (patch("crustel.ui.launcher.SettingsDialog", return_value=dialog),
              patch.object(dialog, "exec", return_value=SettingsDialog.DialogCode.Accepted),
              patch("crustel.ui.launcher.save_settings", side_effect=lambda s: save_settings(s, config)),
              patch.object(self.win, "reload") as reload):
            self.win.edit_settings()
            reload.assert_not_called()
        saved = load_settings(config)
        self.assertEqual((saved.cpu_percent, saved.gpu_limit), (25, 75))
        for pane in (self.win.classifier, self.win.picker):
            with patch("os.process_cpu_count", return_value=8):
                env = _build_child_env(pane.settings)
            self.assertEqual(env["CRUSTEL_CPU_LIMIT"], "2")
            self.assertEqual(env["OMP_NUM_THREADS"], "2")
            self.assertEqual(env["CRUSTEL_GPU_LIMIT"], "75")
        saved.gpu_limit = 0
        self.assertEqual(_build_child_env(saved)["CUDA_VISIBLE_DEVICES"], "-1")

    def test_auto_analysis_during_session(self):
        self.wait_for(lambda: self.viewer.collection.ready)
        folder = self.root / "incoming"
        folder.mkdir()
        path = folder / "new.png"
        Image.new("RGB", (30, 30)).save(path)
        with patch.object(self.win.classifier, "start") as start:
            self.win.poll_images()
            self.assertFalse(self.win.polling_images)
            self.settings.auto_analyze = True
            self.win.classifier.run_btn.setEnabled(False)
            self.win.poll_images()
            self.assertFalse(self.win.polling_images)
            self.win.classifier.run_btn.setEnabled(True)
            self.win.image_timer.start(50)
            self.wait_for(lambda: start.called)
            self.assertIn(path, self.viewer.all_image_files)
            self.assertIn(path, self.viewer.collection.info)
            self.wait_for(lambda: not self.win.image_stamps)
            start.assert_called_once_with()

    def test_new_images_prompt_and_auto_analysis(self):
        from crustel.core.config_manager import load_settings, save_settings
        config = self.root / "settings.json"
        self.assertIsNone(self.win.analysis_prompt)
        Image.new("RGB", (30, 30)).save(self.root / "new.png")
        with patch.object(self.win.classifier, "start") as start, patch(
            "crustel.ui.launcher.save_settings", side_effect=lambda s: save_settings(s, config)
        ):
            self.win.reload()
            self.wait_for(lambda: self.win.analysis_prompt is not None)
            prompt = self.win.analysis_prompt
            self.assertIn("1", prompt.text())
            self.assertEqual(prompt.button(QMessageBox.Yes).text(), "はい (Y)")
            self.assertEqual(prompt.button(QMessageBox.No).text(), "いいえ (N)")
            self.assertEqual(prompt.defaultButton(), prompt.button(QMessageBox.No))
            prompt.button(QMessageBox.No).click()
            start.assert_not_called()
            self.assertFalse(config.exists())
            for automatic in (False, True):
                self.win.reload()
                self.wait_for(lambda: self.win.analysis_prompt is not None)
                prompt = self.win.analysis_prompt
                prompt.checkBox().setChecked(automatic)
                prompt.button(QMessageBox.Yes).click()
                start.assert_called_once_with()
                start.reset_mock()
                self.assertEqual(self.settings.auto_analyze, automatic)
            self.assertTrue(load_settings(config).auto_analyze)
            self.win.reload()
            self.wait_for(lambda: start.called)
            self.assertIsNone(self.win.analysis_prompt)
            dialog = SettingsDialog(self.win, self.settings, self.win)
            dialog.auto_analyze.setChecked(False)
            self.assertFalse(dialog.values().auto_analyze)
            dialog.deleteLater()

    def test_window_outline_and_resize_margin(self):
        from crustel.ui.theme_manager import window_border_color
        win = self.win
        win.set_home(True)
        frame = win.library.frame
        for theme, active, inactive in (("bond", "#414551", "#383b45"),
                                        ("light", "#c9ccd6", "#d5d7df")):
            win.apply_current_theme(override=theme)
            for focused, expected in ((True, active), (False, inactive)):
                self.assertEqual(window_border_color(theme, focused).name(), expected)
                with (
                    patch.object(win, "isActiveWindow", return_value=focused),
                    patch.object(win, "_native_border", False, create=True),
                    patch.object(frame, "corner_radius", return_value=8),
                ):
                    image = win.grab().toImage()
                    self.assertEqual(image.pixelColor(0, 50).name(), expected)
                    self.assertNotEqual(image.pixelColor(1, 50).name(), expected)
                    radius = 8 * image.devicePixelRatio()
                    diagonal = int(radius * 0.293)
                    self.assertNotEqual(image.pixelColor(0, 0).name(), expected)
                    self.assertNotEqual(image.pixelColor(diagonal, diagonal), image.pixelColor(0, 0))
                    win._native_border = True
                    native = win.grab().toImage()
                    self.assertNotEqual(native.pixelColor(0, 50).name(), expected)
        self.assertTrue(frame.mask().contains(QPoint(7, 50)))
        self.assertFalse(frame.mask().contains(QPoint(8, 50)))
        win.showMaximized()
        self.wait_for(frame.isHidden)
        win.showNormal()
        self.wait_for(frame.isVisible)
        win.set_home(False)
        self.assertTrue(frame.isHidden())

    def test_frame_theme_on_show_and_preview(self):
        self.win.hide()
        with patch("crustel.ui.launcher.apply_window_frame") as frame:
            self.win.apply_current_theme(override="pink")
            frame.assert_not_called()
            self.win.show()
            frame.assert_called_once_with(self.win, "pink")
            frame.reset_mock()
            self.win.apply_current_theme(override="dark")
            frame.assert_called_once_with(self.win, "dark")
        self.win.apply_current_theme()

    def test_zoom_preserves_visible_row_instead_of_offscreen_selection(self):
        from PySide6.QtCore import QPoint
        view = self.viewer
        grid = view.grid
        grid.setBatchSize(30)
        view.go("grid", self.files * 300)
        bar = grid.verticalScrollBar()
        self.wait_for(lambda: bar.maximum() > 7000)
        bar.setValue(5357)
        index = grid.indexAt(QPoint(grid.gridSize().width() // 2, 0))
        self.assertTrue(index.isValid())
        top = grid.visualRect(index).top()
        view.zoom_controls.more.click()
        QTest.qWait(120)
        self.assertEqual(grid.visualRect(index).top(), top)
        anchor = grid.indexAt(grid.viewport().rect().center())
        top = grid.visualRect(anchor).top()
        grid.zoom_by(-1, anchor)
        QTest.qWait(120)
        self.assertEqual(grid.visualRect(anchor).top(), top)
        bar.triggerAction(bar.SliderAction.SliderToMinimum)
        bar.setMaximum(bar.maximum() + 1)
        QTest.qWait(30)
        self.assertEqual(bar.value(), 0)

    def wait_for_grid_layout(self, grid):
        # A batched layout can temporarily clamp the restored scroll offset.
        last = grid.images.index(grid.images.rowCount() - 1)
        self.wait_for(lambda: grid.visualRect(last).isValid() and not grid.scroll_timer.isActive())

    def test_delete_in_single_view_keeps_grid_position_on_return(self):
        view = self.viewer
        grid = view.grid
        paths = [self.root / f"scroll-{i}.png" for i in range(500)]
        view.go("grid", paths)
        bar = grid.verticalScrollBar()
        self.wait_for_grid_layout(grid)
        bar.setValue(4201)
        row = grid.indexAt(grid.viewport().rect().center()).row()
        self.assertGreaterEqual(row, 0)
        grid.select(row)
        view.open_at(row)
        view.remove_image(paths[row])
        view.navigate_back()
        self.wait_for_grid_layout(grid)
        self.assertEqual(bar.value(), 4201)
        self.assertEqual(view.image_files[view.current_idx], paths[row + 1])

    def test_removal_preserves_scroll_in_viewer_and_picker(self):
        from crustel.ui.similarity_cards import Search
        paths = [self.root / f"scroll-{i}.png" for i in range(600)]
        view, picker = self.viewer, self.win.picker
        view.go("grid", paths)
        entry = Search(self.files[0], 65, 600, "precise", [("[90%]", p) for p in paths], ())
        picker.history.append(entry)
        picker.history_strip.addItem("test")
        picker.present(entry)
        for grid in (view.grid, picker.grid):
            self.wait_for_grid_layout(grid)
            grid.verticalScrollBar().setValue(4201)
        view.remove_image(paths[201])
        picker.remove_image(paths[201])
        for grid in (view.grid, picker.grid):
            self.wait_for_grid_layout(grid)
            self.assertEqual(grid.verticalScrollBar().value(), 4201)

    def test_thumbnail_zoom_buttons_and_percentage(self):
        for pane in (self.viewer, self.win.picker):
            controls = pane.zoom_controls
            grid = pane.grid
            self.assertEqual(controls.percent.text(), "100%")
            self.assertTrue(controls.isVisible())
            QTest.mouseClick(controls.more, Qt.LeftButton)
            self.assertGreater(int(controls.percent.text()[:-1]), 100)
            QTest.mouseClick(controls.less, Qt.LeftButton)
            self.assertEqual(controls.percent.text(), "100%")
            QTest.keyClick(grid, Qt.Key_Minus, Qt.ControlModifier)
            self.assertLess(int(controls.percent.text()[:-1]), 100)
            grid.zoom_by(-20)
            self.assertFalse(controls.less.isEnabled())
            grid.zoom_by(20)
            self.assertFalse(controls.more.isEnabled())
            grid.restore_zoom(0)
            self.assertEqual(controls.percent.text(), "100%")
        self.viewer.open_at(0)
        self.assertFalse(self.viewer.zoom_controls.isVisible())

    def test_thumbnail_zoom_keys_and_wheel(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QWheelEvent

        grid = self.viewer.grid
        grid.select(1)
        original = grid.gridSize()
        icon = grid.iconSize()
        QTest.keyClick(grid, Qt.Key_Plus, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertGreater(grid.iconSize().width(), icon.width())
        self.assertGreater(grid.gridSize().height(), original.height())
        self.app.processEvents()
        cell = grid.gridSize().width()
        columns, remainder = divmod(grid.viewport().width(), cell)
        self.assertLessEqual(remainder, columns)
        self.assertEqual(grid.visualRect(grid.currentIndex()).width(), cell)
        self.assertEqual(cell - grid.iconSize().width(), original.width() - icon.width())
        self.viewer.render()
        self.assertGreater(grid.gridSize().width(), original.width())
        QTest.keyClick(grid, Qt.Key_Minus, Qt.ControlModifier)
        self.assertEqual(grid.gridSize(), original)

        def wheel(delta, modifiers):
            pos = grid.viewport().rect().center()
            event = QWheelEvent(pos, grid.viewport().mapToGlobal(pos), QPoint(), QPoint(0, delta),
                                Qt.NoButton, modifiers, Qt.NoScrollPhase, False)
            self.app.sendEvent(grid.viewport(), event)

        wheel(120, Qt.NoModifier)
        self.assertEqual(grid.gridSize(), original)
        wheel(60, Qt.ControlModifier)
        wheel(60, Qt.ControlModifier)
        self.assertGreater(grid.gridSize().width(), original.width())
        wheel(-120, Qt.ControlModifier)
        self.assertEqual(grid.gridSize(), original)
        self.assertEqual(grid.currentIndex().row(), 1)
        self.viewer.show_folders()
        for grid in (self.viewer.grid, self.win.picker.grid):
            original = grid.gridSize()
            wheel(120, Qt.ControlModifier)
            self.assertGreater(grid.gridSize().width(), original.width())
            wheel(2400, Qt.ControlModifier)
            largest = grid.gridSize()
            wheel(120, Qt.ControlModifier)
            self.assertEqual(grid.gridSize(), largest)
            wheel(-2400, Qt.ControlModifier)
            smallest = grid.gridSize()
            self.assertLess(smallest.width(), original.width())
            wheel(-120, Qt.ControlModifier)
            self.assertEqual(grid.gridSize(), smallest)

    def test_zoom_keeps_last_column_at_exact_width(self):
        grid = self.viewer.grid
        self.viewer.go("grid", self.files * 20)
        grid.setFixedSize(500, 260)
        self.app.processEvents()
        grid.zoom_by(1)
        for width in (500, 501, 450, 750):
            grid.setFixedWidth(width)
            self.app.processEvents()
            columns = grid.viewport().width() // grid.gridSize().width()
            first = grid.visualRect(grid.images.index(0))
            last = grid.visualRect(grid.images.index(columns - 1))
            self.assertEqual(last.top(), first.top())
            self.assertLessEqual(grid.viewport().width() - last.right() - 1, columns)

    def test_space_click_and_backspace_navigation(self):
        view = self.viewer
        view.grid.select(1)
        with patch.object(view, "explore") as explore:
            QTest.keyClick(view.grid, Qt.Key_Space)
            explore.assert_called_once_with(view.grid, view.grid.currentIndex(), view.image_files[1])
        QTest.keyClick(view.grid, Qt.Key_Space)
        self.assertEqual(view.mode, "single")
        self.assertEqual(view.current_idx, 1)
        QTest.keyClick(view.photo, Qt.Key_Backspace)
        self.assertEqual(view.mode, "grid")
        view.show_folders()
        QTest.keyClick(view.tag_input, Qt.Key_Space)
        self.assertEqual(view.tag_input.text(), " ")
        QTest.keyClick(view.tag_input, Qt.Key_Backspace)
        self.assertEqual(view.tag_input.text(), "")
        self.assertEqual(view.mode, "folders")
        QTest.keyClick(view.grid, Qt.Key_Backspace)
        self.assertEqual(view.mode, "grid")

    def test_double_space_opens_search_result_and_closes_photo(self):
        picker = self.win.picker
        picker.items = [("[95%]", self.files[1]), ("[85%]", self.files[2])]
        picker.grid.images.replace(picker.items)
        picker.grid.select(0)
        QTest.keyClick(picker.grid, Qt.Key_Space)
        picker.grid.select(1)
        QTest.keyClick(picker.grid, Qt.Key_Space)
        self.assertEqual(self.viewer.mode, "grid")
        QTest.keyClick(picker.grid, Qt.Key_Space)
        self.assertEqual(self.viewer.mode, "single")
        self.assertEqual(self.viewer.current_idx, 1)
        QTest.keyClick(self.viewer.photo, Qt.Key_Space)
        QTest.keyClick(self.viewer.photo, Qt.Key_Space)
        self.assertEqual(self.viewer.mode, "grid")

    def test_theme_menu_and_persistence(self):
        from crustel.core.config_manager import THEMES, load_settings, save_settings
        from crustel.ui.theme_manager import PALETTES

        path = self.root / "settings.json"
        actions = self.win.theme_groups["theme"].actions()
        self.assertEqual(tuple(a.data() for a in actions), THEMES)
        self.assertTrue(actions[0].isChecked())
        with patch("crustel.ui.launcher.save_settings", lambda settings: save_settings(settings, path)):
            for action in actions[1:] + actions[:1]:
                action.trigger()
                self.app.processEvents()
                theme = action.data()
                self.assertTrue(action.isChecked())
                self.assertEqual(load_settings(path).theme, theme)
                self.assertEqual(SettingsDialog(self.win, self.settings).values().theme, theme)
                if theme != "system":
                    self.assertEqual(self.win.palette().window().color().name(), PALETTES[theme][0])
            self.win.theme_groups["light_theme"].actions()[1].trigger()
            self.win.theme_groups["dark_theme"].actions()[-1].trigger()
            saved = load_settings(path)
            self.assertEqual((saved.light_theme, saved.dark_theme), ("pink", "cosmic"))
            self.assertEqual(SettingsDialog(self.win, saved).values(), saved)
            for mode, key in [(Qt.ColorScheme.Dark, "cosmic"), (Qt.ColorScheme.Light, "pink")]:
                self.win.apply_current_theme(mode)
                self.assertEqual(self.app.palette().window().color().name(), PALETTES[key][0])
            actions[2].trigger()
            self.win.apply_current_theme(Qt.ColorScheme.Dark)
            self.assertEqual(self.app.palette().window().color().name(), PALETTES["arctic"][0])
            self.assertEqual(load_settings(path).dark_theme, "cosmic")
        path.write_text('{"theme":"unknown"}')
        self.assertEqual(load_settings(path).theme, "system")

    def test_similarity_preview_tracks_theme(self):
        from crustel.ui.theme_manager import PALETTES

        self.addCleanup(self.win.apply_current_theme)
        matches = self.win.picker.matches
        for theme in ("pink", "dark"):
            self.win.apply_current_theme(override=theme)
            image = matches.preview.grab().toImage()
            self.assertEqual(image.pixelColor(10, 10).name(), PALETTES[theme][1])
            self.assertEqual(matches.caption.palette().windowText().color().name(), PALETTES[theme][2])

    def test_arctic_colors_after_pink_preview(self):
        self.addCleanup(self.win.apply_current_theme)
        self.win.apply_current_theme(override="pink")
        self.win.apply_current_theme(override="arctic")
        self.app.processEvents()
        self.assertEqual(self.win.palette().window().color().name(), "#e3f4ff")
        for button, expected in ((self.viewer.folders_btn, "#c3e6ff"),
                                 (self.viewer.back_btn, "#e3f4ff")):
            image = button.grab().toImage()
            self.assertEqual(image.pixelColor(5, image.height() // 2).name(), expected)

    def test_pink_navigation_button_colors(self):
        self.win.apply_current_theme(override="pink")
        self.addCleanup(self.win.apply_current_theme)
        for button in (self.viewer.back_btn, self.viewer.next_btn, self.viewer.prev_image):
            for enabled, expected in ((False, "#f1f1f3"), (True, "#eee9e6")):
                button.setEnabled(enabled)
                image = button.grab().toImage()
                self.assertEqual(image.pixelColor(5, image.height() // 2).name(), expected)

    def test_light_combo_hover_contrast(self):
        from crustel.ui.qt_support import ThemedComboBox

        apply_theme(self.app, "light")
        self.addCleanup(self.win.apply_current_theme)
        combo = ThemedComboBox()
        self.addCleanup(combo.close)
        combo.addItems(["First", "Second"])
        combo.resize(160, 32)
        combo.show()
        combo.showPopup()
        self.addCleanup(combo.hidePopup)
        view = combo.view()
        item = view.visualRect(view.model().index(1, 0))
        QTest.mouseMove(view.viewport(), item.center())
        self.wait_for(lambda: view.currentIndex().row() == 1)
        # Ignore rounded corners so the light pixels must come from the text.
        image = view.viewport().grab(item.adjusted(5, 2, -5, -2)).toImage()
        levels = [image.pixelColor(x, y).lightness()
                  for y in range(image.height()) for x in range(image.width())]
        self.assertGreater(sum(level > 190 for level in levels), 10)
        self.assertGreater(sum(level < 150 for level in levels), len(levels) // 2)

    def test_theme_hover_preview(self):
        from crustel.ui.theme_manager import PALETTES

        original = self.app.palette().window().color()
        with patch("crustel.ui.launcher.save_settings") as save:
            for field, key in (("theme", "pink"), ("dark_theme", "dark"), ("light_theme", "light")):
                group = self.win.theme_groups[field]
                menu = group.parent()
                menu.popup(self.win.mapToGlobal(self.win.rect().topLeft()))
                action = group.actions()[1 if field == "theme" else 0]
                QTest.mouseMove(menu, menu.actionGeometry(action).center())
                QTest.qWait(180)
                self.assertEqual(self.app.palette().window().color().name(), PALETTES[key][0])
                self.assertEqual(getattr(self.settings, field), "system")
                QTest.keyClick(menu, Qt.Key_Escape)
                self.assertEqual(self.app.palette().window().color(), original)
            save.assert_not_called()
            menu = self.win.theme_menu
            menu.popup(self.win.mapToGlobal(self.win.rect().topLeft()))
            pos = menu.actionGeometry(menu.actions()[2]).center()
            QTest.mouseMove(menu, pos)
            QTest.qWait(180)
            QTest.mouseClick(menu, Qt.LeftButton, pos=pos)
            self.assertEqual(self.settings.theme, "arctic")
            self.assertEqual(self.app.palette().window().color().name(), PALETTES["arctic"][0])
            save.assert_called_once()

    def close_window(self):
        with patch("crustel.ui.launcher.stop_child_processes"):
            self.win.close()
        self.win.tasks.pool.shutdown(wait=True)
        self.win.tasks.photos.shutdown(wait=True)
        self.win.tasks.thumbnails.shutdown(wait=True)
        self.win.deleteLater()
        self.app.processEvents()

    def wait_for(self, condition):
        end = monotonic() + 8
        while not condition():
            if monotonic() > end:
                self.fail("Timed out waiting for Qt background work")
            loop = QEventLoop()
            QTimer.singleShot(15, loop.quit)
            loop.exec()

    def test_face_history_shortcuts_and_side_buttons(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_groups = {1: ("Mina", self.files[:1]), 2: ("Mina", self.files[1:2]),
                            3: ("Kai", self.files[2:]), 4: ("", self.files[:1])}
        pane.display_faces()
        grid = pane.face_strip
        self.app.setActiveWindow(self.win)
        grid.setFocus()
        items = grid.images.items
        grid.select(pane.face_keys.index(3))
        grid.select(pane.face_keys.index(1))
        QTest.keyClick(grid, Qt.Key_Left, Qt.AltModifier)
        self.assertIs(grid.images.items, items)
        self.assertEqual(pane.chosen_faces(), [3])
        self.assertEqual(self.viewer.image_files, self.files[2:])
        QTest.keyClick(grid, Qt.Key_Right, Qt.AltModifier)
        self.assertEqual(pane.chosen_faces(), [1])
        self.assertCountEqual(self.viewer.image_files, self.files[:2])
        pane.enter_avatars(pane.face_keys.index(1))
        grid.select(pane.face_keys.index(2))
        QTest.mouseClick(grid.viewport(), Qt.BackButton)
        self.assertEqual(pane.avatar_parent, 1)
        self.assertCountEqual(pane.chosen_faces(), [1, 2])
        QTest.mouseClick(grid.viewport(), Qt.BackButton)
        self.assertIsNone(pane.avatar_parent)
        QTest.mouseClick(grid.viewport(), Qt.ForwardButton)
        QTest.keyClick(grid, Qt.Key_Right, Qt.AltModifier)
        self.assertEqual(pane.chosen_faces(), [2])
        self.assertEqual(self.viewer.image_files, self.files[1:2])
        QTest.keyClick(grid, Qt.Key_Left, Qt.AltModifier)
        grid.select(0)
        self.assertFalse(pane.face_future)
        pane.display_faces()
        self.assertFalse(pane.face_history)

    def test_mouse_side_buttons_navigate_one_history_entry_per_click(self):
        view = self.viewer
        view._open_tag(0)
        view.open_at(1)
        self.assertEqual(view.mode, "single")
        QTest.mouseClick(view.photo.viewport(), Qt.BackButton)
        self.assertEqual((view.mode, view._result_tags), ("grid", ("sky",)))
        QTest.mouseClick(view.grid.viewport(), Qt.BackButton)
        self.assertEqual(view.image_files, self.files)
        QTest.mouseClick(view.grid.viewport(), Qt.ForwardButton)
        self.assertEqual(view._result_tags, ("sky",))
        QTest.mouseClick(view.tags.viewport(), Qt.ForwardButton)
        self.assertEqual((view.mode, view.current_idx), ("single", 1))

    def test_return_from_single_reveals_last_photo_in_large_grid(self):
        view = self.viewer
        grid = view.grid
        files = self.files * 300
        view.go("grid", files)
        for back in (view.back_btn.click, view.switch_mode, view.photo.closeRequested.emit):
            view.open_at(750)
            view.move_image(1)
            back()
            self.assertEqual((view.mode, view.current_idx), ("grid", 751))
            index = grid.images.index(751)
            self.wait_for(lambda: grid.viewport().rect().contains(grid.visualRect(index)))
            QTest.qWait(50)
            self.assertTrue(grid.viewport().rect().contains(grid.visualRect(index)))
            grid.select(0)

    def test_return_to_photo_survives_a_second_layout_until_manual_scroll(self):
        view = self.viewer
        grid = view.grid
        grid.setBatchSize(25)
        view.go("grid", self.files * 300)
        view.open_at(750)
        view.move_image(1)
        view.navigate_back()
        index = grid.images.index(751)

        def visible():
            return grid.viewport().rect().contains(grid.visualRect(index))

        self.wait_for(visible)
        bar = grid.verticalScrollBar()
        maximum = bar.maximum()
        # Reproduce Qt temporarily exposing only the first batch's scroll range.
        bar.setMaximum(100)
        self.assertFalse(visible())
        bar.setMaximum(maximum)
        self.wait_for(visible)
        bar.triggerAction(bar.SliderAction.SliderToMinimum)
        bar.setMaximum(maximum + 1)
        QTest.qWait(50)
        self.assertEqual(bar.value(), 0)

    def test_thumbnail_queue_publishes_ready_cells_before_slow_first_image(self):
        from crustel.ui.image_grid import decode

        model = self.viewer.grid.images
        self.wait_for(lambda: len(model.icons) == 3)
        first, release = Event(), Event()
        notifications = []
        model.dataChanged.connect(lambda a, b, roles: notifications.append((a.row(), b.row())))

        def read(path, size):
            if path == self.files[0]:
                first.set()
                release.wait(10)
            return decode(path, size)

        for _ in range(4):
            self.win.tasks.pool.submit(release.wait, 10)
        try:
            with patch("crustel.ui.image_grid.decode", read):
                model.icons.clear()
                model.replace([(p.name, p) for p in self.files])
                self.viewer.grid.grab()
                self.wait_for(lambda: first.is_set() and bool(notifications))
                self.assertIn(self.files[0], model.pending)
                self.assertTrue(any(p in model.icons for p in self.files[1:]))
                self.assertTrue(all(start > 0 for start, end in notifications))
        finally:
            release.set()
        self.wait_for(lambda: self.files[0] in model.icons)
        self.assertEqual(notifications[-1], (0, 0))

    def test_bundled_gui_activates_translation_runtime_before_window(self):
        from crustel.ui import launcher

        with (patch.object(sys, "frozen", True, create=True),
              patch.object(sys, "argv", ["Crustel.exe"]),
              patch.object(launcher, "MANIFEST"),
              patch.object(launcher, "QApplication"),
              patch.object(launcher, "Runtimes") as runtimes,
              patch.object(launcher, "SingleWindowLauncher") as window):
            manager = runtimes.return_value
            manager.selected.return_value = "cpu"

            def create_window():
                manager.activate.assert_called_once_with("cpu")
                return window.return_value

            window.side_effect = create_window
            launcher.main()
            window.assert_called_once()

    def test_windowed_progress_reaches_log_and_releases_display_lock(self):
        from threading import RLock
        from tqdm import tqdm
        from crustel.ui.launcher import WindowedStderr

        log = self.win.classifier.log
        stream = WindowedStderr()
        stream.forward_to(log)

        def load():
            with tqdm(total=2, desc="Loading model", mininterval=0) as progress:
                progress.update()
                progress.update()

        lock = RLock()
        with patch.object(sys, "stderr", stream), patch.object(tqdm, "_lock", lock, create=True):
            self.win.tasks.pool.submit(load).result(timeout=5)
            self.assertTrue(lock.acquire(timeout=1))
            lock.release()
            self.assertTrue(stream.lines)
        self.wait_for(lambda: "Loading model: 100%" in log.toPlainText())
        self.assertEqual(log.toPlainText().count("Loading model:"), 1)

    def test_fast_scroll_defers_intermediate_rows_and_fills_final_viewport(self):
        from crustel.ui.image_grid import ImageGrid, decode

        # A late resize of the main window can restart batched layout and
        # clamp the scrollbar while the test is waiting for the last row.
        grid = ImageGrid(self.win.tasks, size=96)
        grid.setFixedSize(800, 600)
        self.addCleanup(grid.close)
        grid.show()
        model = grid.images
        paths = [self.root / f"jump-{i}.png" for i in range(500)]
        image = decode(self.files[0], 128)
        with patch("crustel.ui.image_grid.decode", return_value=image) as reader:
            model.replace([(p.name, p) for p in paths])
            self.wait_for_grid_layout(grid)
            self.wait_for(lambda: paths[0] in model.icons and not model.pending)
            reader.reset_mock()
            bar = grid.verticalScrollBar()
            bar.setValue(bar.maximum() // 2)
            grid.grab()
            self.assertTrue(model.scroll_idle.isActive())
            self.assertFalse(model.pending)
            # The final viewport must load even if no paint is delivered
            # (unexposed/offscreen viewport); finish_scroll cannot rely on it.
            # Batched layout may also be unsettled when finish_scroll probes
            # the viewport (Windows runner): the first probe round finds no
            # row at all, which must not leave placeholders forever.
            from PySide6.QtCore import QModelIndex
            real_index_at = grid.indexAt
            probes = {"count": 0}
            def unsettled(point):
                probes["count"] += 1
                return QModelIndex() if probes["count"] <= 9 else real_index_at(point)
            grid.setUpdatesEnabled(False)
            try:
                with patch.object(grid, "indexAt", side_effect=unsettled):
                    grid.scrollToBottom()
                    self.assertEqual(bar.value(), bar.maximum())
                    viewport = grid.viewport().rect()
                    visible = {path for row, path in enumerate(paths)
                               if viewport.intersects(grid.visualRect(model.index(row)))}
                    self.assertIn(paths[-1], visible)
                    self.assertIn(paths[490], visible)
                    self.wait_for(lambda: visible.issubset(model.icons))
            finally:
                grid.setUpdatesEnabled(True)
            self.assertFalse(model.scroll_idle.isActive())
            decoded = {call.args[0] for call in reader.call_args_list}.intersection(paths)
            self.assertTrue(visible <= decoded <= set(paths[401:]))
            self.assertFalse(model.icons[paths[-1]].isNull())

    def test_scroll_skips_queued_thumbnails_and_reloads_on_return(self):
        grid = self.viewer.grid
        model = grid.images
        self.wait_for(lambda: len(model.icons) == 3)
        paths = [self.root / f"scroll-{i}.png" for i in range(100)]
        png = self.files[0].read_bytes()
        for path in paths:
            path.write_bytes(png)
        release = Event()
        # Keep the thumbnail workers busy while the first viewport queues its images.
        for _ in range(self.win.tasks.thumbnail_workers):
            self.win.tasks.thumbnails.submit(release.wait, 10)
        try:
            model.replace([(p.name, p) for p in paths])
            self.wait_for(lambda: paths[0] in model.pending)
            first = model.pending[paths[0]][1]
            grid.scrollToBottom()
            self.wait_for(lambda: paths[-1] in model.pending)
            self.assertTrue(first.cancelled())
            self.assertNotIn(paths[0], model.pending)
            self.assertLess(len(model.pending), len(paths))
        finally:
            release.set()
        self.wait_for(lambda: paths[-1] in model.icons)
        self.assertFalse(model.icons[paths[-1]].isNull())
        self.assertNotIn(paths[0], model.icons)
        grid.scrollToTop()
        self.wait_for(lambda: paths[0] in model.icons)
        self.assertFalse(model.icons[paths[0]].isNull())

    def test_photo_queue_prefetch_and_changed_file(self):
        from crustel.ui.image_grid import decode

        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        release = Event()
        for _ in range(4):
            self.win.tasks.pool.submit(release.wait, 10)
        try:
            with patch("crustel.ui.ui_panes.decode", wraps=decode) as reader:
                view.open_at(1)
                self.wait_for(lambda: len(view.photo_requests) == 3 and
                              all(job.done() for _, job in view.photo_requests.values()))
                view.move_image(1)
                self.assertIsNone(view.photo.status)
                view.move_image(-1)
                self.assertIsNone(view.photo.status)
                self.assertEqual(reader.call_count, 3)
                Image.new("RGB", (111, 75)).save(self.files[2])
                view.move_image(1)
                self.wait_for(lambda: view.photo.status is None)
                self.assertEqual(view.photo.sceneRect().width(), 111)
                self.assertEqual(reader.call_count, 4)
                view.switch_mode()
                self.assertFalse(view.photo_requests)
        finally:
            release.set()

    def test_slow_photo_never_replaces_newer_selection(self):
        from crustel.ui.image_grid import decode

        view = self.viewer
        Image.new("RGB", (105, 60)).save(self.files[1])
        started, release = Event(), Event()

        def slow(path, **kwargs):
            if path == self.files[0]:
                started.set()
                release.wait(10)
            return decode(path, **kwargs)

        with patch("crustel.ui.ui_panes.decode", slow):
            view.open_at(0)
            first = view.photo_job
            try:
                self.wait_for(started.is_set)
                view.move_image(1)
                self.wait_for(lambda: view.photo.status is None)
            finally:
                release.set()
            self.wait_for(first.done)
            self.app.processEvents()
            self.assertEqual(view.photo.sceneRect().width(), 105)

    def test_prefetch_limit_does_not_limit_requested_photo(self):
        view = self.viewer
        from dataclasses import replace
        view.tasks.configure(replace(view.tasks.limits, radius=1, memory=1))
        Image.new("RGB", (512, 512)).save(self.files[0])
        Image.new("RGB", (512, 512)).save(self.files[1])
        view.open_at(0)
        self.wait_for(lambda: view.photo.status is None)
        view.prefetch_photos()
        self.wait_for(lambda: not view.photo_requests)
        view.move_image(1)
        self.wait_for(lambda: view.photo.status is None)
        self.assertEqual(view.photo.sceneRect().width(), 512)

    def test_photo_rotation_controls_and_shortcuts(self):
        view = self.viewer
        original = self.files[0].read_bytes()
        self.assertFalse(view.rotation_controls.isVisible())
        view.open_at(0)
        self.assertFalse(view.rotate_right.isEnabled())
        self.wait_for(view.rotate_right.isEnabled)
        photo = view.photo
        item = photo.scene().items()[0]
        view.rotate_right.click()
        self.assertEqual(item.rotation(), 90)
        self.assertEqual((photo.sceneRect().width(), photo.sceneRect().height()), (120, 240))
        view.rotate_left.click()
        self.assertEqual(item.rotation(), 0)
        photo.setFocus()
        QTest.keyClick(photo, Qt.Key_R, Qt.ShiftModifier)
        self.assertEqual(item.rotation(), 270)
        QTest.keyClick(photo, Qt.Key_R)
        self.assertEqual(item.rotation(), 0)
        photo.zoom = 2
        view.rotate_right.click()
        self.assertEqual(photo.zoom, 2)
        view.move_image(1)
        self.wait_for(view.rotate_right.isEnabled)
        self.assertEqual(photo.scene().items()[0].rotation(), 0)
        view.move_image(-1)
        self.wait_for(view.rotate_right.isEnabled)
        self.assertEqual(photo.scene().items()[0].rotation(), 90)
        self.assertEqual(self.files[0].read_bytes(), original)

    def test_single_image_loading_failure_and_recovery(self):
        view = self.viewer
        self.files[0].write_bytes(b"invalid image")
        view.open_at(0)
        self.assertEqual(view.photo.status, "loading")
        view.photo.grab()
        self.wait_for(lambda: view.photo.status == "failed")
        view.move_image(1)
        self.assertEqual(view.photo.status, "loading")
        self.wait_for(lambda: view.photo.status is None)
        self.assertTrue(view.photo.scene().items())

    def test_native_corners_only_when_detached(self):
        with patch("crustel.ui.analysis_panes.apply_window_corners", return_value=True) as corners:
            for pane in self.win.panels:
                pane.window_btn.click()
                corners.assert_called_with(pane)
                self.assertTrue(pane.native_corners)
                pane.grab()
                pane.window_btn.click()
                self.assertFalse(pane.native_corners)

    def test_detached_caption_uses_system_colors(self):
        pane = self.win.picker
        pane.window_btn.click()
        self.app.processEvents()
        with patch("crustel.ui.theme_manager.sys.platform", "test"):
            for scheme, color in ((Qt.ColorScheme.Dark, "#202020"), (Qt.ColorScheme.Light, "#ffffff")):
                pane.refresh_caption(scheme)
                self.assertEqual(pane.grab().toImage().pixelColor(5, 5).name(), color)
        pane.window_btn.click()

    def restart_window(self):
        self.close_window()
        self.win = SingleWindowLauncher(self.settings, first_run=False, layout_file=self.layout_file)
        self.viewer = self.win.viewer
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.show()
        self.app.processEvents()
        return self.win

    def test_window_layout_survives_restart_and_redocking(self):
        win = self.win
        win.resize(1000, 730)
        win.sidebar.setSizes([380, 260])
        win.horizontal.setSizes([500, 480])
        self.app.processEvents()
        panel_state = win.sidebar.saveState()
        column_state = win.horizontal.saveState()
        for pane in reversed(win.panels):
            win.toggle_panel(pane)
        win.picker.setGeometry(35, 45, 535, 510)
        win.classifier.showMaximized()
        self.app.processEvents()
        picker_rect = win.picker.geometry()
        win = self.restart_window()
        self.assertTrue(win.sidebar.isHidden())
        self.assertTrue(all(p.isWindow() and p.isVisible() for p in win.panels))
        self.assertEqual(win.picker.geometry(), picker_rect)
        self.assertTrue(win.classifier.isMaximized())
        for pane in win.panels:
            win.toggle_panel(pane)
        self.assertEqual(win.horizontal.saveState(), column_state)
        self.assertEqual(win.sidebar.saveState(), panel_state)

    def test_thumbnail_zoom_survives_restart_and_resets(self):
        self.win.viewer.grid.zoom_by(-2)
        self.win.toggle_panel(self.win.picker)
        self.win.picker.grid.zoom_by(1)
        win = self.restart_window()
        self.wait_for(lambda: len(win.viewer.image_files) == 3)
        self.assertEqual(win.viewer.grid.zoom_level, -2)
        self.assertEqual(win.picker.grid.zoom_level, 1)
        self.assertTrue(win.picker.isWindow())
        win.actions_by_key["menu.reset_layout"].trigger()
        for grid in (win.viewer.grid, win.picker.grid):
            self.assertEqual(grid.zoom_level, 0)
        win = self.restart_window()
        self.assertEqual(win.viewer.grid.zoom_level, 0)
        self.assertEqual(win.picker.grid.zoom_level, 0)

    def test_reset_layout_after_restart(self):
        self.win.toggle_panel(self.win.classifier)
        self.win.showMaximized()
        win = self.restart_window()
        self.assertTrue(win.isMaximized())
        self.assertTrue(win.classifier.isWindow())
        self.assertFalse(win.picker.isWindow())
        win.picker.query.setText("example.png")
        settings = win.settings.to_dict()
        win.actions_by_key["menu.reset_layout"].trigger()
        self.app.processEvents()
        self.assertFalse(win.isMaximized())
        self.assertFalse(win.layout_store.allKeys())
        self.assertEqual(win.picker.query.text(), "example.png")
        self.assertEqual(win.settings.to_dict(), settings)
        self.assertTrue(all(not p.isWindow() for p in win.panels))
        win = self.restart_window()
        self.assertTrue(all(not p.isWindow() for p in win.panels))
        self.assertFalse(win.isMaximized())

    def test_detach_and_restore_panels(self):
        win = self.win
        win.picker.query.setText("example.png")
        original_width = win.viewer.width()
        for first, second in (win.panels, win.panels[::-1]):
            first.window_btn.click()
            self.app.processEvents()
            self.assertTrue(first.isWindow())
            bounds = win.screen().availableGeometry()
            expected_x = min(win.frameGeometry().right() + 13, bounds.right() + 1 - first.width())
            self.assertEqual(first.x(), max(bounds.left(), expected_x))
            self.assertTrue(first.windowFlags() & Qt.FramelessWindowHint)
            self.assertTrue(first.min_btn.isVisible())
            self.assertEqual(first.close_btn.geometry().right(), first.width() - 2)
            self.assertEqual(first.min_btn.x() + first.min_btn.width(), first.max_btn.x())
            self.assertEqual(first.max_btn.x() + first.max_btn.width(), first.close_btn.x())
            self.assertEqual(first.resize_edges(first.rect().topLeft()), Qt.TopEdge | Qt.LeftEdge)
            first.max_btn.click()
            self.assertTrue(first.isMaximized())
            first.max_btn.click()
            self.assertFalse(first.isMaximized())
            self.assertTrue(first.isVisible())
            self.assertIs(win.sidebar.widget(0), second)
            second.window_btn.click()
            self.app.processEvents()
            self.assertTrue(second.isWindow())
            self.assertNotEqual(first.pos(), second.pos())
            self.assertTrue(win.sidebar.isHidden())
            self.assertGreater(win.viewer.width(), original_width)
            first.close_btn.click()
            self.app.processEvents()
            self.assertFalse(first.isWindow())
            self.assertTrue(first.close_btn.isHidden())
            self.assertTrue(first.isVisible())
            second.window_btn.click()
            self.app.processEvents()
            self.assertEqual([win.sidebar.widget(i) for i in range(2)], list(win.panels))
            self.assertTrue(all(p.isVisible() and not p.isWindow() for p in win.panels))
            self.assertEqual(win.picker.query.text(), "example.png")
            self.assertAlmostEqual(original_width, win.viewer.width(), delta=2)

    def test_detached_panels_share_viewer_and_close_with_main_window(self):
        win = self.win
        for pane in win.panels:
            pane.window_btn.click()
        self.wait_for(lambda: win.classifier.categories.images.rowCount())
        win.classifier.choose(win.classifier.categories.images.index(0))
        self.assertEqual(win.viewer.folder, ("nature",))
        items = [("[95%]", self.files[1])]
        with patch("crustel.ui.analysis_panes.run_similar_search_process", return_value=(items, 0, "")):
            win.viewer.find_btn.click()
            self.wait_for(lambda: win.picker.items)
        win.picker.open(0, True)
        self.assertEqual(win.viewer.image_files, self.files[1:2])
        with patch("crustel.ui.launcher.stop_child_processes"):
            win.close()
        self.assertFalse(any(p.isVisible() for p in win.panels))

    def test_image_details_show_category_after_loading(self):
        view = self.viewer
        pane = self.win.classifier
        self.wait_for(lambda: self.files[1] in pane.locations)
        view.grid.select(1)
        self.assertTrue(view.category_label.isVisible())
        self.assertIn("nature / sky", view.category_label.text())
        view.open_at(1)
        self.assertTrue(view.category_label.isVisible())
        pane.refresh_categories()
        self.assertTrue(view.category_label.isHidden())
        self.wait_for(view.category_label.isVisible)
        self.assertIn("nature / sky", view.category_label.text())
        label = view.category_label
        QTest.mouseClick(label, Qt.LeftButton, pos=QPoint(5, label.height() // 2))
        self.assertEqual(view.folder, ("nature", "sky"))
        self.assertEqual((view.mode, view.current_idx), ("grid", 1))

    def test_same_world_from_grid_photo_and_search(self):
        view = self.viewer
        other = PngImagePlugin.PngInfo()
        other.add_text("Description", "wrld_aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        Image.new("RGB", (80, 80)).save(self.files[2], pnginfo=other)
        unknown = self.root / "no-world.png"
        Image.new("RGB", (80, 80)).save(unknown)
        self.win.reload()
        self.wait_for(lambda: view.collection.ready)
        key = t("viewer.ctx_same_world")
        self.assertNotIn(key, dict(view.image_navigation_actions(unknown)))
        self.win.picker.items = [("[95%]", self.files[1])]
        for mode, source, module in (("grid", view, "ui_panes"), ("single", view, "ui_panes"),
                                     ("grid", self.win.picker, "analysis_panes")):
            view.go(mode, self.files[1:])
            with patch(f"crustel.ui.{module}.image_menu") as menu:
                source.context(0, None)
                dict(menu.call_args.args[-1])[key]()
            self.assertEqual(view.mode, "grid")
            self.assertEqual(view.image_files, self.files[:2])
            self.assertEqual(view.current_idx, 1)
            view.navigate_back()
            self.assertEqual(view.mode, mode)
            self.assertEqual(view.image_files, self.files[1:])

    def test_compact_analysis_controls(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        self.assertTrue(pane.progress.isHidden())
        self.assertTrue(pane.filter_row.isHidden())
        self.assertTrue(pane.log.isHidden())
        self.assertIs(pane.rebuild_btn.parentWidget(), pane.run_menu)
        self.assertIs(pane.face_check.parentWidget(), pane.analysis_options)
        self.assertIs(pane.category_mode.parentWidget(), pane.category_options)
        self.assertIs(pane.face_count.parentWidget(), pane.face_options)
        pane.location.click()
        self.assertTrue(pane.categories.isHidden())
        pane.location.click()
        self.assertFalse(pane.categories.isHidden())
        pane.face_groups = {1: ("Mina", self.files[:1]), 2: ("", self.files[1:])}
        pane.display_faces()
        self.assertTrue(pane.face_query.isHidden())
        pane.face_search.click()
        self.assertFalse(pane.face_query.isHidden())
        pane.face_query.setText("min")
        self.assertEqual(pane.face_keys, [1])
        pane.face_search.click()
        self.assertTrue(pane.face_query.isHidden())
        self.assertEqual(set(pane.face_keys), {1, 2})
        pane.face_strip.select(0)
        self.assertFalse(pane.filter_row.isHidden())
        pane.clear_btn.click()
        self.assertTrue(pane.filter_row.isHidden())

    def test_face_splitter_remembers_grid_height(self):
        groups = {i: ("", [self.files[i % 3]]) for i in range(30)}
        with patch("crustel.analysis.face_groups.albums", return_value=groups):
            pane = self.win.classifier
            pane.load_faces()
            self.wait_for(lambda: len(pane.face_keys) == 30)
            self.app.processEvents()
            low, high = pane.face_splitter.getRange(1)
            self.assertGreater(high, low)
            pane.setFixedHeight(720)
            self.app.processEvents()
            self.assertTrue(pane.similar_faces.isVisible())
            self.assertIs(pane.similar_faces.parentWidget(), pane.faces.parentWidget())
            pane.face_splitter.moveSplitter(214, 1)
            self.assertEqual(pane.face_strip.height(), 214)
            pane.expand_faces.click()
            self.assertFalse(pane.face_splitter.handle(1).isEnabled())
            pane.expand_faces.click()
            self.app.processEvents()
            self.assertEqual(pane.face_strip.height(), 214)
            pane = self.restart_window().classifier
            pane.setFixedHeight(720)
            self.wait_for(lambda: len(pane.face_keys) == 30)
            self.app.processEvents()
            self.assertEqual(pane.face_strip.height(), 214)

    def test_face_scroll_stays_put_on_selection_and_rename(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        # Isolate list geometry from the launcher's asynchronous splitter sizing.
        pane.setFixedHeight(550)
        grid = pane.face_strip
        groups = {i: ("", [self.files[i % 3]]) for i in range(600)}
        with patch("crustel.analysis.face_groups.albums", return_value=groups):
            pane.load_faces()
            self.wait_for(lambda: len(pane.face_keys) == 600)
        self.wait_for_grid_layout(grid)
        self.assertTrue(grid.isWrapping())
        pane.expand_faces.click()
        self.app.processEvents()
        bar = grid.horizontalScrollBar()
        bar.setValue(bar.maximum() // 2 + 7)
        self.app.processEvents()
        position = bar.value(), bar.maximum(), grid.viewport().height()
        self.assertGreater(position[0], 0)
        index = grid.indexAt(grid.viewport().rect().center())
        self.assertTrue(index.isValid())
        grid.selectionModel().select(index, grid.selectionModel().SelectionFlag.Select)
        self.app.processEvents()
        self.assertEqual((bar.value(), bar.maximum(), grid.viewport().height()), position)
        bar.setValue(position[0] + 400)
        offset = bar.value()
        group = pane.face_keys[index.row()]
        with patch("crustel.analysis.face_groups.rename"):
            grid.images.setData(index, "Long name " * 7)
        self.app.processEvents()
        self.assertEqual(bar.value(), offset)
        self.assertEqual(bar.maximum(), position[1])
        self.assertEqual(index.data(), pane.face_caption(group))
        self.assertEqual(pane.face_groups[group][0], ("Long name " * 7).strip())

        self.assertIs(pane.expand_faces.parentWidget(), pane.face_options)
        self.assertEqual(pane.expand_faces.accessibleName(), t("faces.grid"))
        pane.expand_faces.click()
        self.app.processEvents()
        self.assertTrue(grid.isWrapping())
        self.assertGreater(grid.verticalScrollBar().maximum(), 0)
        grid.verticalScrollBar().setValue(grid.verticalScrollBar().maximum() // 2)
        first = grid.indexAt(grid.viewport().rect().topLeft()).row()
        self.assertGreater(first, 0)
        pane.expand_faces.click()
        self.app.processEvents()
        self.assertFalse(grid.isWrapping())
        self.assertEqual(grid.indexAt(grid.viewport().rect().topLeft()).row(), first)
        for size in (96, 112):
            grid.expand(False, size)
            self.app.processEvents()
            self.assertEqual(grid.indexAt(grid.viewport().rect().topLeft()).row(), first)

    def test_rename_preserves_face_scroll_after_filter_and_sort(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_load_job = None
        pane.face_groups = {i: ("", self.files) for i in range(120)}
        pane.display_faces()
        grid = pane.face_strip
        pane.face_filter.setCurrentIndex(pane.face_filter.findData("unnamed"))
        for wrapped in (True, False):
            if grid.isWrapping() != wrapped:
                pane.expand_faces.click()
            self.app.processEvents()
            bar = grid.verticalScrollBar() if wrapped else grid.horizontalScrollBar()
            offset = bar.maximum() // 2 + 3
            bar.setValue(offset)
            index = grid.indexAt(grid.viewport().rect().center())
            self.assertTrue(index.isValid())
            group = pane.face_keys[index.row()]
            with patch("crustel.analysis.face_groups.rename"):
                grid.images.setData(index, "Mina")
            if wrapped:
                self.wait_for(lambda: group not in pane.face_keys)
            else:
                self.wait_for(lambda: pane.face_keys == pane.visible_face_keys())
            self.app.processEvents()
            self.assertEqual(bar.value(), offset)
            pane.face_filter.setCurrentIndex(0)
            pane.face_order.setCurrentIndex(pane.face_order.findData("name"))

    def test_clear_face_search_reveals_selected_group(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {i: (f"Person {i:03}", [self.files[i % 3]]) for i in range(200)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        for wrapped in (True, False):
            if grid.isWrapping() != wrapped:
                pane.expand_faces.click()
            for close in (False, True):
                if not pane.face_search.isChecked():
                    pane.face_search.click()
                pane.face_query.setText("Person 147")
                self.app.processEvents()
                grid.select(0)
                self.app.processEvents()
                if close:
                    pane.face_search.click()
                else:
                    pane.face_query.clear()
                self.app.processEvents()
                self.app.processEvents()
                self.assertEqual(pane.chosen_faces(), [147])
                index = grid.images.index(pane.face_keys.index(147))
                self.assertTrue(grid.viewport().rect().contains(grid.visualRect(index)))

    def test_face_grid_distributes_unused_width(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.faces.setChecked(True)
        grid = pane.face_strip
        for count, width in ((30, 435), (30, 500), (3, 391)):
            grid.setFixedWidth(width)
            pane.face_groups = {i: (str(i), [self.files[0]]) for i in range(1, count + 1)}
            pane.display_faces()
            self.app.processEvents()
            self.app.processEvents()
            available = grid.viewport().width()
            columns = available // (grid.iconSize().width() + 12)
            first = grid.itemDelegate().icon_rect(grid.images.index(0))
            last = grid.itemDelegate().icon_rect(grid.images.index(columns - 1))
            self.assertEqual(first.top(), last.top())
            self.assertLessEqual(abs(available - last.right() - 1 - first.left()), columns + 1)

    def test_face_scrollbar_drag_prioritizes_position_over_decoding(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {i: (str(i), [self.files[i % 3]]) for i in range(1, 201)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        model = grid.images
        for wrapped in (True, False):
            grid.expand(wrapped)
            self.app.processEvents()
            self.wait_for(lambda: not model.pending)
            bar = grid.verticalScrollBar() if wrapped else grid.horizontalScrollBar()
            model.icons.clear()
            with patch.object(model, "submit_thumbnail", wraps=model.submit_thumbnail) as submit:
                bar.setSliderDown(True)
                try:
                    for step in range(1, 11):
                        target = bar.maximum() * step // 10
                        bar.setSliderPosition(target)
                        grid.viewport().repaint()
                        self.app.processEvents()
                        self.assertEqual(bar.value(), target)
                        self.assertFalse(model.scroll_retry.isActive())
                    submit.assert_not_called()
                finally:
                    bar.setSliderDown(False)
                self.wait_for(lambda: model.items[-1][1] in model.icons)
                self.assertTrue(submit.called)

    def test_fast_face_scroll_skips_intermediate_covers_and_fills_destination(self):
        from crustel.analysis.face_groups import Face
        from crustel.ui.face_covers import FaceCover
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {i: ("", self.files[:1]) for i in range(300)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        model = grid.images
        covers = [FaceCover(self.root / "missing.sqlite3", "test",
                            ((self.files[0], Face(i, i, (0, 0, 40, 40), .9, i), None),)) for i in range(300)]
        model.replace([("One\n1", cover) for cover in covers])
        self.wait_for_grid_layout(grid)
        self.wait_for(lambda: not model.pending)
        for wrapped in (True, False):
            grid.expand(wrapped)
            self.app.processEvents()
            bar = grid.verticalScrollBar() if wrapped else grid.horizontalScrollBar()
            bar.setValue(0)
            self.wait_for(lambda: not model.scroll_retry.isActive() and not model.pending)
            model.icons.clear()
            with patch.object(model, "submit_thumbnail", wraps=model.submit_thumbnail) as submit:
                for step in range(1, 6):
                    bar.setValue(bar.maximum() * step // 5)
                    grid.viewport().repaint()
                self.assertTrue(model.fast_scroll)
                self.assertTrue(grid.scroll_frame.isActive())
                self.assertFalse(grid.itemDelegate().preview_enabled)
                submit.assert_not_called()
                last = grid.visualRect(model.index(299))
                self.assertTrue(grid.viewport().rect().intersects(last))
                self.wait_for(lambda: covers[-1] in model.icons)
                self.assertFalse(model.fast_scroll)
                self.assertFalse(model.icons[covers[-1]].isNull())

    def test_face_scroll_loads_without_waiting_for_idle(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {i: (str(i), [self.files[i % 3]]) for i in range(1, 101)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        self.wait_for_grid_layout(grid)
        model = grid.images
        for wrapped in (True, False):
            grid.expand(wrapped)
            self.app.processEvents()
            bar = grid.verticalScrollBar() if wrapped else grid.horizontalScrollBar()
            self.assertGreater(bar.maximum(), 500)
            model.cancel_pending()
            model.icons.clear()
            grid.viewport().setUpdatesEnabled(False)
            try:
                for offset in range(100, 501, 100):
                    bar.setValue(offset)
                    index = grid.indexAt(grid.viewport().rect().center())
                    self.assertTrue(index.isValid())
                    model.request(index)
                    self.assertIn(model.items[index.row()][1], model.pending)
                self.assertFalse(model.scroll_idle.isActive())
                self.wait_for(lambda: model.items[index.row()][1] in model.icons)
            finally:
                grid.viewport().setUpdatesEnabled(True)

    def test_slow_face_scroll_defers_comparison_and_reuses_first_crop(self):
        from crustel.analysis.face_groups import Face
        from crustel.ui.face_covers import FaceCover
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {1: ("One", self.files)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        model = grid.images
        cover = FaceCover(self.root / "missing.sqlite3", "test", tuple(
            (path, Face(i, i, (0, 0, 40, 40), .9, 1), None) for i, path in enumerate(self.files)))
        model.replace([("One\n3", cover)])
        with patch.object(FaceCover, "read_crop", wraps=FaceCover.read_crop) as read:
            model.scrolling(grid, 5)
            model.scroll_retry.stop()
            model.request(model.index(0))
            self.wait_for(lambda: cover in model.deferred)
            self.assertEqual(read.call_count, 1)
            model.finish_scroll()
            self.wait_for(lambda: cover in model.icons)
            self.assertEqual(read.call_count, 3)
            self.assertFalse(model.deferred)

    def test_face_preview_before_remaining_candidates(self):
        from crustel.analysis.face_groups import Face
        from crustel.ui.face_covers import FaceCover

        Image.new("RGB", (80, 80), "red").save(self.root / "second.png")
        candidates = ((self.files[0], Face(1, 1, (0, 0, 40, 40), .1, 1), None),
                      (self.root / "second.png", Face(2, 2, (0, 0, 60, 60), .99, 1), None))
        cover = FaceCover(self.root / "missing.sqlite3", "test", candidates)
        model = self.win.classifier.face_strip.images
        model.replace([("One\n2", cover)])
        index = model.index(0)
        expected = cover.thumbnail(model.size)
        read = FaceCover.read_crop
        release = Event()
        calls = []

        def delayed(path, face):
            calls.append(face.id)
            if face.id == 2:
                release.wait(5)
            return read(path, face)

        with patch.object(FaceCover, "read_crop", staticmethod(delayed)):
            model.request(index)
            try:
                self.wait_for(lambda: cover in model.previews)
                self.assertNotIn(cover, model.icons)
                icon = index.data(Qt.DecorationRole)
                self.assertEqual(icon.pixmap(32).toImage().pixelColor(8, 8).name(), "#236494")
            finally:
                release.set()
            self.wait_for(lambda: cover in model.icons)
        self.assertFalse(model.previews)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(index.data(Qt.DecorationRole).pixmap(model.size).toImage().pixelColor(8, 8),
                         expected.pixelColor(8, 8))

    def test_face_thumbnail_disk_cache_and_cleanup(self):
        from crustel.analysis.face_groups import Face
        from crustel.core.cache_cleanup import clear_cache
        from crustel.ui.face_covers import FaceCover
        cache = self.root / "avatar_features.sqlite3"
        cache.touch()
        candidates = tuple((p, Face(i, i, (0, 0, 40, 40), .9, 1),
                            (p.stat().st_mtime_ns, p.stat().st_size)) for i, p in enumerate(self.files))
        model = self.win.classifier.face_strip.images
        for count in (1, 3):
            cover = FaceCover(cache, "test", candidates[:count])
            model.replace([("One\n1", cover)])
            model.request(model.index(0))
            self.wait_for(lambda: cover in model.icons)
            expected = model.icons.pop(cover).pixmap(96).toImage()
            self.assertFalse(expected.isNull())
            with patch.object(FaceCover, "read_crop", side_effect=AssertionError("redecoded")) as read:
                model.request(model.index(0))
                self.wait_for(lambda: cover in model.icons)
                read.assert_not_called()
            self.assertEqual(model.icons[cover].pixmap(96).toImage(), expected)
        self.assertIsNone(FaceCover(cache, "changed", candidates).cached(model.size))
        Image.new("RGB", (42, 42), "red").save(self.files[0])
        self.assertIsNone(cover.cached(model.size))
        self.assertTrue(clear_cache(self.settings, kind="faces"))
        self.assertFalse((self.root / "face_thumbnails.sqlite3").exists())

    def test_face_prefetch_waits_for_scrollbar_release(self):
        from crustel.analysis.face_groups import Face
        from crustel.ui.face_covers import FaceCover
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {i: ("", self.files[:1]) for i in range(60)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        model = grid.images
        covers = [FaceCover(self.root / "missing.sqlite3", "test",
                            ((self.files[0], Face(i, i, (0, 0, 40, 40), .9, i), None),)) for i in range(60)]
        model.replace([("One\n1", cover) for cover in covers])
        self.wait_for_grid_layout(grid)
        grid.verticalScrollBar().setSliderDown(True)
        model.load_neighbors()
        self.assertFalse(model.neighbors)
        grid.verticalScrollBar().setSliderDown(False)
        self.wait_for(lambda: model.neighbors and all(covers[i] in model.icons for i in model.neighbors))
        self.assertLessEqual(len(model.neighbors), 4)
        self.assertTrue(all(not grid.viewport().rect().intersects(grid.visualRect(model.index(i)))
                            for i in model.neighbors))

    def test_face_shift_click_range(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {i: (str(i), [self.files[i % 3]]) for i in range(1, 13)}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        self.wait_for_grid_layout(grid)

        def click(row, modifiers=Qt.NoModifier):
            index = grid.images.index(row)
            grid.scrollTo(index)
            self.app.processEvents()
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, modifiers, grid.visualRect(index).center())

        click(1)
        click(6, Qt.ShiftModifier)
        self.assertCountEqual(pane.chosen_faces(), pane.face_keys[1:7])
        click(3, Qt.ShiftModifier)
        self.assertCountEqual(pane.chosen_faces(), pane.face_keys[1:4])
        click(6)
        click(2, Qt.ShiftModifier)
        self.assertCountEqual(pane.chosen_faces(), pane.face_keys[2:7])
        click(1)
        click(5, Qt.ControlModifier)
        click(5, Qt.ControlModifier)
        self.assertEqual(pane.chosen_faces(), [pane.face_keys[1]])
        click(2, Qt.ShiftModifier)
        self.assertCountEqual(pane.chosen_faces(), pane.face_keys[1:3])
        pane.populate_strip(pane.face_keys)
        pane.set_organizing(True)
        click(3, Qt.ShiftModifier)
        self.assertEqual(grid.checked, {0, 1, 2, 3})
        click(1, Qt.ShiftModifier)
        self.assertEqual(grid.checked, {0, 1})
        click(3, Qt.ShiftModifier)
        click(8)
        click(6, Qt.ShiftModifier)
        self.assertEqual(grid.checked, {0, 1, 2, 3, 6, 7, 8})

    def test_shift_range_after_repeated_similarity_merges(self):
        from crustel.analysis import face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        albums = fg.Albums()
        albums.update({i: ("YAYA", [self.files[i % 3]]) for i in range(1, 10)})
        albums.vectors = {i: np.array([1., i / 10]) for i in albums}
        pane.face_groups = albums
        pane.faces.setChecked(True)
        pane.display_faces(avatar_parent=7)
        grid = pane.face_strip
        grid.select(pane.face_keys.index(7))
        pane.similar_faces.click()
        with patch.object(fg, "merge"):
            for row in (3, 1, 2):
                self.wait_for_grid_layout(grid)
                keys = pane.face_keys[:]
                self.assertEqual(pane.chosen_faces(), [keys[0]])
                pos = grid.visualRect(grid.images.index(row)).center()
                QTest.mousePress(grid.viewport(), Qt.LeftButton, Qt.ShiftModifier, pos)
                QTest.mouseMove(grid.viewport(), pos + QPoint(2, 0))
                QTest.mouseRelease(grid.viewport(), Qt.LeftButton, Qt.ShiftModifier, pos)
                self.app.processEvents()
                self.assertCountEqual(pane.chosen_faces(), keys[:row+1])
                pane.commit_merge(pane.chosen_faces(), keys[row])
                self.assertEqual(pane.chosen_faces(), [keys[row]])

    def test_unnamed_face_pencil(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = {1: ("One", self.files[:2]), 2: ("", self.files[2:])}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        self.app.processEvents()
        delegate = grid.itemDelegate()
        self.assertTrue(delegate.pencil_rect(grid.images.index(0)).isEmpty())
        index = grid.images.index(1)
        pencil = delegate.pencil_rect(index)
        self.assertFalse(pencil.isEmpty())
        QTest.mouseMove(grid.viewport(), pencil.center())
        grid.viewport().repaint()
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=pencil.center())
        editor = grid.viewport().findChild(QLineEdit)
        self.assertIsNotNone(editor)
        self.assertEqual(editor.text(), "")
        QTest.keyClick(editor, Qt.Key_Escape)
        grid.images.editable = False
        self.assertTrue(delegate.pencil_rect(index).isEmpty())

    def test_face_strip_hover_rename(self):
        from crustel.analysis import face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = fg.Albums()
        pane.face_groups.update({1: ("One", self.files[:2]), 2: ("Two", self.files[2:])})
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        grid.select(0)
        self.app.setActiveWindow(self.win)
        self.app.processEvents()
        pos = grid.visualRect(grid.images.index(1)).center()
        self.app.sendEvent(grid.viewport(), QMouseEvent(
            QEvent.MouseMove, pos, grid.viewport().mapToGlobal(pos), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        with patch.object(pane, "add_to_group") as add:
            QTest.keyClick(self.win, Qt.Key_F3)
            add.assert_called_once_with(2)
        QTest.keyClick(self.win, Qt.Key_F2)
        editor = grid.viewport().findChild(QLineEdit)
        self.assertIsNotNone(editor)
        self.assertEqual(editor.text(), "Two")
        QTest.keyClick(editor, Qt.Key_Escape)

    def test_f2_rename_keeps_similarity_anchor_and_selection(self):
        from crustel.analysis import face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_load_job = None
        pane.face_groups = fg.Albums()
        pane.face_groups.update({1: ("One", self.files[:2]), 2: ("Two", self.files[2:])})
        pane.face_groups.vectors = {1: np.array([1., 0.]), 2: np.array([0., 1.])}
        pane.faces.setChecked(True)
        pane.display_faces()
        grid = pane.face_strip
        grid.select(0)
        pane.similar_faces.click()
        self.app.setActiveWindow(self.win)
        self.app.processEvents()
        with patch.object(fg, "rename") as rename:
            for key in (Qt.Key_Escape, Qt.Key_Return):
                pos = grid.visualRect(grid.images.index(1)).center()
                self.app.sendEvent(grid.viewport(), QMouseEvent(
                    QEvent.MouseMove, pos, grid.viewport().mapToGlobal(pos),
                    Qt.NoButton, Qt.NoButton, Qt.NoModifier))
                QTest.keyClick(self.win, Qt.Key_F2)
                # Allow the queued similarity sort to run if editing triggered one.
                self.app.processEvents()
                self.assertEqual(pane.face_anchor, 1)
                self.assertEqual(pane.chosen_faces(), [1])
                editor = next(e for e in grid.viewport().findChildren(QLineEdit) if e.isVisible())
                self.assertEqual(editor.text(), "Two")
                editor.setText("Mina")
                QTest.keyClick(editor, key)
                self.app.processEvents()
                if key == Qt.Key_Escape:
                    rename.assert_not_called()
            rename.assert_called_once_with(self.settings, 2, "Mina")
        self.assertEqual(pane.face_title(2), "Mina")
        self.assertEqual(pane.face_keys, [1, 2])

    def test_face_menu_rename_and_keyboard_assignment(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import FaceTargetDialog
        from crustel.ui.ui_panes import FaceNameEdit
        pane = self.win.classifier
        view = self.viewer
        self.wait_for(lambda: self.files[0] in pane.locations)
        a = av.Detection((10, 10, 80, 80), .9, np.array([1, 0, 0]))
        b = av.Detection((150, 10, 220, 80), .9, np.array([0, 1, 0]))
        c = av.Detection((10, 10, 80, 80), .9, np.array([0, 0, 1]))
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: [[a, b], [a], [c]])):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        for group in (2, 3):
            fg.rename(self.settings, group, "ミナ")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 3)
        view.open_at(0)
        photo = view.photo
        self.wait_for(lambda: len(photo.face_labels) == 2)
        photo.turn(90)
        point = photo.viewport().mapToGlobal(next(photo.face_rects())[0].center())
        actions = view.face_actions(self.files[0], point)
        self.assertEqual([title for title, _ in actions], [t("faces.rename"), t("faces.add") + "\tF3", t("faces.delete_one")])
        def rename(menu, pos):
            self.assertEqual(menu.actions()[0].text(), t("faces.rename"))
            self.assertEqual(menu.actions()[1].text(), t("faces.add") + "\tF3")
            menu.actions()[0].trigger()

        from PySide6.QtWidgets import QMenu

        class TestMenu(QMenu):
            exec = rename

        with patch("crustel.ui.qt_support.QMenu", TestMenu):
            view.context(0, point)
        editor = photo.viewport().findChild(FaceNameEdit)
        editor.setText("カナ")
        QTest.keyClick(editor, Qt.Key_Return)
        self.assertEqual(fg.albums(self.settings)[1][0], "カナ")
        self.assertIn("カナ", photo.face_labels[0][1])
        self.app.processEvents()
        self.app.setActiveWindow(self.win)
        pos = list(photo.face_rects())[1][0].center()
        self.app.sendEvent(photo.viewport(), QMouseEvent(
            QEvent.MouseMove, pos, photo.viewport().mapToGlobal(pos), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        with patch.object(pane, "add_to_group") as add:
            QTest.keyClick(view, Qt.Key_F3)
            add.assert_called_once_with(2, self.files[0], pane.face_groups.faces[self.files[0]][1])
        QTest.keyClick(view, Qt.Key_F2)
        hovered = next(e for e in photo.viewport().findChildren(FaceNameEdit) if e.isVisible())
        self.assertEqual(hovered.text(), "ミナ")
        hovered.setText("キャンセル")
        QTest.keyClick(hovered, Qt.Key_Escape)
        self.assertEqual(pane.face_groups[2][0], "ミナ")
        with patch("crustel.ui.analysis_panes.YesNoDialog.ask", return_value=QMessageBox.No):
            actions[2][1]()
        self.assertEqual(len(photo.face_labels), 2)
        before = list(pane.face_groups.faces[self.files[0]])

        def choose(dialog):
            dialog.query.setText("なし")
            QTest.keyClick(dialog.query, Qt.Key_Return)
            self.assertIsNone(dialog.target())
            self.assertFalse(dialog.confirm.isEnabled())
            dialog.query.setText("ミナ")
            self.assertEqual(dialog.target(), 2)
            QTest.keyClick(dialog.query, Qt.Key_Down)
            self.assertEqual(dialog.target(), 3)
            dialog.query.setText("#2")
            QTest.keyClick(dialog.query, Qt.Key_Return)
            return dialog.result()

        with respond_to_page(FaceTargetDialog, choose):
            actions[1][1]()
        saved = fg.albums(self.settings)
        self.assertEqual(saved.faces[self.files[0]], [before[0]._replace(group=2), before[1]])
        self.assertEqual(saved[1], ("カナ", self.files[1:2]))
        self.assertEqual(saved[2], ("ミナ", self.files[:1]))
        self.assertEqual(pane.face_groups, saved)
        self.assertEqual([label[2] for label in photo.face_labels], [2, 2])
        self.assertEqual(view.mode, "single")
        with self.assertRaises(ValueError):
            fg.move_face(self.settings, before[0], 3)
        point = photo.viewport().mapToGlobal(next(photo.face_rects())[0].center())
        with patch("crustel.ui.analysis_panes.YesNoDialog.ask", return_value=QMessageBox.Yes):
            view.face_actions(self.files[0], point)[2][1]()
        self.assertEqual(fg.albums(self.settings).faces[self.files[0]], [before[1]])
        self.assertEqual(len(photo.face_labels), 1)
        with respond_to_page(FaceTargetDialog, choose), \
                patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes):
            pane.face_strip.addRequested.emit(pane.face_keys.index(1))
        self.assertNotIn(1, fg.albums(self.settings))
        self.assertCountEqual(pane.face_groups[2][1], self.files[:2])
        with patch("crustel.ui.analysis_panes.YesNoDialog.ask", return_value=QMessageBox.Yes):
            pane.face_strip.deleteGroupRequested.emit(pane.face_keys.index(2))
            self.assertNotIn(2, pane.face_groups)
            self.assertNotIn(2, fg.albums(self.settings))
            with patch.object(QMessageBox, "information"):
                self.win.actions_by_key["cache.faces"].trigger()
        self.assertFalse(pane.face_groups)
        self.assertFalse(fg.database(self.root).exists())
        self.assertTrue(Path(self.settings.db_path()).exists())

    def test_multiple_faces_count_filter_and_overlay(self):
        from crustel.analysis import avatar_features, face_groups
        from PySide6.QtCore import QItemSelectionModel

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        a = avatar_features.Detection((10, 10, 80, 80), .92, np.array([1, 0]))
        b = avatar_features.Detection((150, 20, 220, 90), .84, np.array([0, 1]))
        with patch.object(avatar_features, "make_encoder", return_value=(4, lambda *_: [[a, b], [a], []])):
            face_groups.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 2)
        grid = pane.face_strip
        grid.select(0)
        grid.selectionModel().select(grid.images.index(1), QItemSelectionModel.Select)
        self.assertEqual(self.viewer.image_files, self.files[:1])
        self.assertEqual(len(pane.chosen_faces()), 2)
        self.viewer.open_at(0)
        self.wait_for(lambda: len(getattr(self.viewer.photo, "face_labels", [])) == 2)
        photo = self.viewer.photo
        pos = next(photo.face_rects())[0].center()
        normal = photo.viewport().grab().toImage()
        self.app.sendEvent(photo.viewport(), QMouseEvent(
            QEvent.MouseMove, pos, photo.viewport().mapToGlobal(pos), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        self.assertNotEqual(normal, photo.viewport().grab().toImage())
        self.app.sendEvent(photo, QEvent(QEvent.Leave))
        self.assertEqual(normal, photo.viewport().grab().toImage())
        self.viewer.photo.turn(90)
        self.viewer.photo.grab()
        grid.clearSelection()
        pane.face_count.setValue(0)
        self.assertEqual(self.viewer.image_files, self.files[2:])
        pane.face_count.setValue(2)
        self.assertEqual(self.viewer.image_files, self.files[:1])
        self.viewer.open_at(0)
        pane.faces.click()
        photo = self.viewer.photo
        self.wait_for(lambda: len(photo.face_labels) == 2)
        photo.turn(90)
        photo.scale(1.25, 1.25)
        pos = next(photo.face_rects())[0].center()
        self.viewer.face_toggle.click()
        self.assertFalse(photo.face_labels)
        QTest.mouseClick(photo.viewport(), Qt.LeftButton, pos=pos)
        self.assertEqual(self.viewer.mode, "single")
        self.viewer.face_toggle.click()
        QTest.mousePress(photo.viewport(), Qt.LeftButton, pos=pos)
        QTest.mouseMove(photo.viewport(), pos + QPoint(25, 0))
        QTest.mouseRelease(photo.viewport(), Qt.LeftButton, pos=pos)
        self.assertEqual(self.viewer.mode, "single")
        pos = next(photo.face_rects())[0].center()
        QTest.mouseClick(photo.viewport(), Qt.LeftButton, pos=pos)
        self.assertEqual(self.viewer.mode, "grid")
        self.assertEqual(self.viewer.image_files, self.files[:2])
        self.assertEqual(pane.chosen_faces(), [1])
        self.assertEqual(pane.face_count.value(), -1)
        self.viewer.navigate_back()
        self.assertEqual(self.viewer.mode, "single")

    def test_small_face_warning_and_visibility(self):
        from crustel.analysis.face_groups import Albums
        from crustel.ui.analysis_panes import MergeFacesDialog

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_groups = Albums()
        pane.face_groups.update({1: ("A", self.files), 2: ("B", self.files[:2]), 3: ("C", self.files[:1])})
        pane.display_faces()
        self.assertEqual(pane.face_minimum.value(), 3)
        dialog = MergeFacesDialog(pane, [1, 2])
        self.assertEqual(dialog.caution.text(), t("faces.sparse_warning", threshold=3, count=1))
        self.assertNotIn("⚠", dialog.targets.item(0).text())
        self.assertIn("⚠", dialog.targets.item(1).text())
        pane.face_minimum.setValue(2)
        self.assertFalse(hasattr(MergeFacesDialog(pane, [1, 2]), "caution"))
        pane.face_strip.select(2)
        pane.hide_sparse.click()
        self.assertEqual(pane.face_keys, [1, 2])
        self.assertFalse(pane.chosen_faces())
        self.assertEqual(self.viewer.image_files, self.viewer.all_image_files)
        pane.face_minimum.setValue(4)
        self.assertFalse(pane.face_keys)
        self.assertTrue(pane.face_options_btn.isVisible())
        self.assertTrue(pane.empty_faces.isVisible())
        pane.open_face(3)
        self.assertEqual(self.viewer.image_files, self.files[:1])
        pane.hide_sparse.click()
        self.assertEqual(pane.face_keys, [1, 2, 3])

    def test_edit_avatar_label_independently_of_person(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename_groups(self.settings, [1, 2], "Raf")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 3)
        pane.split_avatar(pane.face_keys.index(1))
        editor = self.viewer.avatar_editor
        self.wait_for(editor.isVisible)

        def strip_field():
            self.assertIsNone(self.app.activeModalWidget())
            return next(f for f in pane.face_strip.findChildren(QLineEdit) if f.isVisible())

        QTest.mouseClick(editor.title, Qt.LeftButton)
        self.assertTrue(editor.name_field.isVisible())
        QTest.keyClicks(editor.name_field, "Cancel")
        QTest.keyClick(editor.name_field, Qt.Key_Escape)
        self.assertTrue(editor.title.isVisible())
        self.assertFalse(fg.albums(self.settings).avatar_names)
        QTest.keyClick(editor.grid, Qt.Key_F2)
        field = editor.name_field
        QTest.keyClicks(field, "Sky")
        QTest.keyClick(field, Qt.Key_Return)
        self.assertTrue(editor.grid.isVisible())
        self.assertIn("Raf / Sky", editor.title.text())
        self.assertIn("Sky", pane.face_caption(1))
        self.assertEqual(pane.face_groups[1][0], "Raf")
        self.assertEqual(fg.albums(self.settings).avatar_names, {1: "Sky"})
        pane.select_avatar(2)
        self.assertNotIn("Sky", editor.title.text())
        self.assertIn("Sky", editor.targets.images.items[0][0])
        self.viewer.close_avatar_editor()
        pane.leave_avatars()
        pane.face_query.setText("sky")
        self.wait_for(lambda: pane.face_keys == [1])
        self.assertEqual(pane.face_caption(1), "Raf\n2")
        pane.enter_avatars(0)
        self.assertEqual(pane.face_keys, [2, 1])
        pane.select_avatar(1)
        QTest.keyClick(pane.face_strip, Qt.Key_F2)
        field = strip_field()
        self.assertEqual(field.selectedText(), "Sky")
        QTest.keyClicks(field, "Cancel")
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertEqual(fg.albums(self.settings).avatar_names, {1: "Sky"})
        grid = pane.face_strip
        index = grid.images.index(pane.face_keys.index(1))
        rect = grid.itemDelegate().caption_rect(grid.visualRect(index), grid.fontMetrics())
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=rect.center())
        field = strip_field()
        field.clear()
        QTest.keyClick(field, Qt.Key_Return)
        self.app.processEvents()
        self.assertFalse(fg.albums(self.settings).avatar_names)
        self.assertEqual(pane.face_groups[1][0], "Raf")
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        grid = pane.face_strip
        self.app.setActiveWindow(self.win)
        self.app.processEvents()
        pos = grid.visualRect(grid.images.index(pane.face_keys.index(2))).center()
        self.app.sendEvent(grid.viewport(), QMouseEvent(
            QEvent.MouseMove, pos, grid.viewport().mapToGlobal(pos), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        QTest.keyClick(self.win, Qt.Key_F2)
        field = strip_field()
        QTest.keyClicks(field, "Snow")
        QTest.keyClick(field, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(fg.albums(self.settings).avatar_names, {2: "Snow"})
        self.assertEqual(pane.chosen_faces(), [1])


    def test_avatar_name_link_preserves_groups_and_filters_by_person(self):
        from crustel.ui.analysis_panes import FaceTargetDialog
        from PySide6.QtCore import QItemSelectionModel

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_groups = {1: ("Mina", self.files[:2]), 2: ("", self.files[1:]), 3: ("Kai", self.files[2:])}
        pane.display_faces()
        pane.face_strip.select(pane.face_keys.index(2))

        def choose(dialog):
            dialog.query.setText("Mina")
            dialog.avatar_btn.click()
            return dialog.result()

        with respond_to_page(FaceTargetDialog, choose), patch("crustel.analysis.face_groups.rename") as rename:
            pane.add_to_group(2)
            rename.assert_called_once_with(self.settings, 2, "Mina")
        self.assertEqual(len(pane.face_groups), 3)
        self.assertEqual(pane.face_groups[2][1], self.files[1:])
        self.assertEqual(pane.face_keys, [1, 3])
        self.assertEqual(pane.face_strip.avatar_counts, {0: 2})
        self.assertEqual(pane.face_caption(1), "Mina\n3")
        self.assertCountEqual(self.viewer.image_files, self.files)
        grid = pane.face_strip
        self.app.processEvents()
        grid.doItemsLayout()
        index = grid.images.index(0)
        badge = grid.itemDelegate().avatar_rect(index)
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=badge.center())
        popup = self.app.activePopupWidget()
        self.assertIsNotNone(popup)
        from crustel.ui.image_grid import ImageGrid
        variants = popup.findChild(ImageGrid)
        self.app.processEvents()
        variants.doItemsLayout()
        pos = variants.visualRect(variants.images.index(1)).center()
        QTest.mouseClick(variants.viewport(), Qt.LeftButton, pos=pos)
        self.assertEqual(self.viewer.image_files, self.files[1:])
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=badge.center())
        popup = self.app.activePopupWidget()
        variants = popup.findChild(ImageGrid)
        variants.doItemsLayout()
        QTest.mouseClick(variants.viewport(), Qt.LeftButton, Qt.ControlModifier,
                         variants.visualRect(variants.images.index(0)).center())
        self.assertCountEqual(self.viewer.image_files, self.files)
        popup.close()
        QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=grid.visualRect(index).center())
        self.assertCountEqual(self.viewer.image_files, self.files)
        QTest.mouseDClick(grid.viewport(), Qt.LeftButton, pos=grid.visualRect(index).center())
        self.app.processEvents()
        self.assertEqual(pane.face_keys, [1, 2])
        self.assertTrue(pane.avatar_back.isVisible())
        grid.select(1)
        self.assertEqual(self.viewer.image_files, self.files[1:])
        QTest.keyClick(grid, Qt.Key_Backspace)
        self.assertEqual(pane.face_keys, [1, 3])
        self.assertEqual(pane.chosen_faces(), [1])
        pane.face_strip.selectionModel().select(pane.face_strip.images.index(pane.face_keys.index(3)),
                                                QItemSelectionModel.Select)
        self.assertEqual(self.viewer.image_files, self.files[2:])

    def test_face_sort_menu_and_directions(self):
        from crustel.analysis.face_groups import Albums
        from PySide6.QtWidgets import QMenu
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = albums = Albums()
        albums.update({10: ("Zoe", self.files[:1]), 2: ("Anna", self.files[:2]), 3: ("", self.files)})
        albums.stamps = {p: (i * 10**9, 1) for i, p in enumerate(self.files)}
        albums.added = {p: i for i, p in enumerate(self.files)}
        pane.display_faces()
        pane.face_strip.select(pane.face_keys.index(2))
        pane.face_sort_btn.click()
        menu = next(m for m in pane.findChildren(QMenu) if m.isVisible())
        actions = [a for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(len(actions), 10)
        menu.hide()
        actions[-1].trigger()
        self.assertEqual(pane.face_keys, [10, 3, 2])
        for key, expected in (("id", [2, 3, 10]), ("name", [2, 10, 3]), ("name_desc", [10, 2, 3]),
                              ("fewest", [10, 2, 3]), ("photos", [3, 2, 10]),
                              ("taken_asc", [10, 2, 3]), ("taken", [3, 2, 10]),
                              ("added_asc", [10, 2, 3]), ("added", [3, 2, 10])):
            pane.face_order.setCurrentIndex(pane.face_order.findData(key))
            self.assertEqual(pane.face_keys, expected, key)
            self.assertIn(pane.face_order.currentText(), pane.face_sort_btn.text())
            self.assertEqual(pane.chosen_faces(), [2])

    def test_face_grid_filter_pin_and_organize(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import MergeFacesDialog
        from crustel.ui.image_grid import decode
        from PySide6.QtWidgets import QDialog

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((0, 0, 30, 24), .9, np.array(v))] for v in ([1, 0], [1, 0], [0, 1])]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename(self.settings, 1, "Mina")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_keys) == 2)
        grid = pane.face_strip
        grid.expand(True, 112)
        self.assertEqual(grid.iconSize().width(), 112)
        pane.face_query.setText("MIN")
        self.assertEqual(pane.face_keys, [1])
        pane.face_query.setText("#2")
        self.assertEqual(pane.face_keys, [2])
        pane.face_query.clear()
        pane.face_filter.setCurrentIndex(2)
        self.assertEqual(pane.face_keys, [2])
        pane.face_filter.setCurrentIndex(0)
        pane.face_order.setCurrentIndex(3)
        self.assertEqual(pane.face_keys, [2, 1])
        pane.face_order.setCurrentIndex(0)
        pane.pick_cover(0)
        page = pane.face_pages.currentWidget().findChild(FacePage)
        self.assertTrue(page.isVisible())
        self.assertFalse(page.isWindow())
        self.assertIsNone(self.app.activeModalWidget())
        page.accept()
        self.assertTrue(grid.isVisible())
        cover = grid.images.items[0][1]
        self.assertEqual(len(cover.candidates), 1)
        self.assertEqual(fg.albums(self.settings).pins[1], cover.candidates[0][1].id)
        self.assertEqual(decode(cover, 96).width(), 96)
        pane.pick_cover(0)
        pane.face_pages.currentWidget().findChild(FacePage).done(2)
        self.assertFalse(fg.albums(self.settings).pins)
        self.assertEqual(len(grid.images.items[0][1].candidates), 2)
        grid.select(1)
        pane.organize.click()
        self.wait_for(lambda: grid.organizing)
        self.assertEqual(pane.face_anchor, 2)
        grid.toggle_candidate(grid.images.index(1))
        self.assertEqual(pane.chosen_faces(), [2])
        self.assertTrue(pane.combine_checked.isEnabled())
        prompts = []
        with respond_to_page(MergeFacesDialog, QDialog.Accepted), \
                patch.object(YesNoDialog, "exec", lambda dialog: prompts.append(dialog.text()) or QMessageBox.No):
            pane.combine_checked.click()
        self.assertIn("Mina", prompts[0])
        self.assertIn(pane.face_title(2), prompts[0])
        self.assertEqual(fg.albums(self.settings)[1][0], "Mina")
        self.assertTrue(grid.organizing)
        with respond_to_page(MergeFacesDialog, QDialog.Accepted), \
                patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes):
            pane.combine_checked.click()
        self.assertEqual(pane.face_keys, [2])
        self.assertFalse(grid.organizing)

    def test_similar_face_order_keeps_selection_and_ranks_again_after_merge(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import MergeFacesDialog
        from PySide6.QtCore import QItemSelectionModel

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        def face(x, vector):
            return av.Detection((x, 5, x+40, 45), .9, np.array(vector))
        a = face(0, [1, 0])
        b = face(50, [0, 1])
        c = face(100, [.8, .6])
        rows = [[a, b], [a], [c]]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_keys) == 3)
        grid = pane.face_strip
        self.assertEqual(pane.face_keys, [1, 2, 3])
        grid.select(1)
        with patch.object(av, "make_encoder", side_effect=AssertionError("unexpected inference")), \
                patch.object(fg, "group_vectors", wraps=fg.group_vectors) as read:
            pane.similar_faces.click()
            self.wait_for(lambda: pane.face_anchor == 2)
            self.assertEqual(grid.reference, 0)
            self.assertEqual(pane.face_keys, [2, 3, 1])
            self.assertEqual(pane.chosen_faces(), [2])
            pane.face_groups.decisions[(3, 2)] = "different"
            pane.hide_different.setChecked(True)
            self.assertEqual(pane.face_keys, [2, 1])
            pane.hide_different.setChecked(False)
            self.assertEqual(pane.face_keys, [2, 3, 1])
            self.assertIn("60%", grid.images.index(1).data())
            self.assertEqual(self.viewer.image_files, self.files[:1])
            # Let Qt process the press before releasing over the same cell.
            pos = grid.visualRect(grid.images.index(2)).center()
            QTest.mousePress(grid.viewport(), Qt.LeftButton, pos=pos)
            self.app.processEvents()
            during_press = list(pane.face_keys)
            QTest.mouseMove(grid.viewport(), pos + QPoint(1, 0))
            QTest.mouseRelease(grid.viewport(), Qt.LeftButton, pos=pos)
            self.app.processEvents()
            self.assertEqual(pane.chosen_faces(), [1])
            self.assertEqual(during_press, [2, 3, 1])
            self.wait_for(lambda: pane.face_anchor == 1)
            self.assertEqual(pane.face_keys, [1, 3, 2])
            grid.selectionModel().select(grid.images.index(1), QItemSelectionModel.Select)
            self.app.processEvents()
            self.assertEqual(pane.face_keys, [1, 3, 2])
            self.assertCountEqual(pane.chosen_faces(), [1, 3])
            with respond_to_page(MergeFacesDialog, MergeFacesDialog.Accepted):
                pane.merge_btn.click()
            self.assertEqual(pane.face_keys, [1, 2])
            self.assertEqual(pane.face_anchor, 1)
            self.assertAlmostEqual(pane.face_scores[2], .6 / np.hypot(2.8, .6), places=3)
            self.assertEqual(pane.chosen_faces(), [1])
            self.assertCountEqual(self.viewer.image_files, self.files)
            pane.similar_faces.click()
            self.assertFalse(pane.face_scores)
            self.assertEqual(grid.reference, -1)
            self.assertEqual(pane.chosen_faces(), [1])
            read.assert_called_once()

    def test_bulk_face_candidate_checks_keep_position_and_confirm_review(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.analysis_panes import SuggestedMergesDialog
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = fg.Albums()
        pane.face_groups[1] = ("Anna", self.files[:1])
        candidates = []
        for group in range(2, 102):
            pane.face_groups[group] = ("", self.files[1:2])
            candidates.append(fg.MergeCandidate(group, 1, .9, group < 22))
        dialog = SuggestedMergesDialog(pane, candidates)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        listing = dialog.listing
        listing.sortItems(1, Qt.DescendingOrder)
        listing.setCurrentItem(dialog.rows[50])
        self.app.processEvents()
        bar = listing.verticalScrollBar()
        offset = bar.value()
        self.assertGreater(offset, 0)
        dialog.clear_all.click()
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.select_auto.click()
        self.assertEqual(dialog.selected(), candidates[:20])
        dialog.select_all.click()
        self.app.processEvents()
        self.assertEqual(dialog.selected(), candidates)
        self.assertIn(t("faces.review_count", count=80), dialog.selection_count.text())
        self.assertEqual(bar.value(), offset)
        self.assertIs(listing.currentItem(), dialog.rows[50])
        self.assertEqual(listing.topLevelItem(0).candidate.source, 101)
        with patch.object(YesNoDialog, "ask", return_value=QMessageBox.No) as ask:
            dialog.confirm.click()
            self.assertTrue(dialog.isVisible())
            self.assertEqual(ask.call_args.args[2], t("faces.confirm_review", count=100, review=80))
            dialog.select_auto.click()
            dialog.confirm.click()
            ask.assert_called_once()
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_home_merge_column_filters(self):
        from PySide6.QtCore import QPoint
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from crustel.ui.analysis_panes import SuggestedMergesDialog
        home = self.setup_home_people()
        candidates = [fg.MergeCandidate(2, 1, .96, True), fg.MergeCandidate(3, 1, .81, False)]
        with patch.object(fg, "suggest_merges", return_value=candidates):
            home.navigate(Page("organize", "suggest"))
            self.wait_for(lambda: home.organizer.face_pages.currentIndex() == 1)
        dialog = home.organizer.findChild(SuggestedMergesDialog)
        listing = dialog.listing
        header = listing.header()
        self.assertEqual(listing.topLevelItem(0).candidate, candidates[0])
        QTest.mouseClick(header.viewport(), Qt.LeftButton, pos=QPoint(
            header.sectionViewportPosition(3) + 10, header.height() // 2))
        self.app.processEvents()
        self.assertEqual(listing.topLevelItem(0).candidate, candidates[1])
        dialog.kind_filter.setCurrentIndex(2)
        dialog.select_all.click()
        self.assertEqual(dialog.selected(), candidates[1:])
        dialog.source_filter.setText("3")
        dialog.target_filter.setText("sky")
        self.assertEqual(dialog.selected(), candidates[1:])
        dialog.score_filter.setValue(90)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertFalse(dialog.pair.images.items)
        dialog.reset_filters.click()
        self.assertEqual(dialog.selected(), candidates)
        dialog.score_filter.setValue(90)
        dialog.clear_all.click()
        dialog.reset_filters.click()
        self.assertEqual(dialog.selected(), candidates[1:])
        home.back.click()

    def test_sort_face_merge_candidates_by_destination(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.analysis_panes import SuggestedMergesDialog
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_generation += 1
        pane.face_groups = fg.Albums()
        for group, name in [(1, "Zoe"), (2, "Anna"), (10, ""), (3, "")]:
            pane.face_groups[group] = (name, self.files[:1])
        candidates = [fg.MergeCandidate(10, 1, .91, True), fg.MergeCandidate(3, 2, .82, False)]
        dialog = SuggestedMergesDialog(pane, candidates)
        for column in (1, 2):
            dialog.listing.sortItems(column, Qt.AscendingOrder)
            self.assertEqual(dialog.listing.topLevelItem(0).candidate, candidates[1])
            dialog.listing.sortItems(column, Qt.DescendingOrder)
            self.assertEqual(dialog.listing.topLevelItem(0).candidate, candidates[0])
            self.assertEqual(dialog.selected(), candidates[:1])
        for column in range(4):
            dialog.listing.setCurrentItem(dialog.rows[1], column)
            QTest.keyClick(dialog.listing, Qt.Key_Space)
            self.assertEqual(dialog.selected(), candidates)
            QTest.keyClick(dialog.listing, Qt.Key_Space)
            self.assertEqual(dialog.selected(), candidates[:1])
        dialog.deleteLater()

    def test_split_merged_avatar_by_similarity(self):
        from crustel.analysis import avatar_features as av, face_groups as fg

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, np.array(v))] for v in ([.95, .312], [0., 1.], [.4, .9165])]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.merge(self.settings, [1, 2], 1)
        fg.rename(self.settings, 1, "Mina")
        pane.load_faces()
        self.wait_for(lambda: pane.face_keys == [1])
        self.assertTrue(self.viewer.view_modes.isHidden())
        pane.face_strip.select(0)
        self.assertFalse(self.viewer.view_modes.isHidden())
        self.viewer.avatar_mode.click()
        dialog = self.viewer.avatar_editor
        self.assertFalse(dialog.prompt.isHidden())
        self.assertTrue(dialog.similarity_bar.isHidden())
        dialog.suggest.click()
        self.wait_for(lambda: dialog.job is None)
        self.assertEqual(len(dialog.batches), 2)
        self.assertEqual(dialog.candidates.images.rowCount(), 2)
        self.assertEqual(dialog.coverage.text(), t("faces.feature_count", count=3, total=3))
        self.assertFalse(dialog.grid.dragEnabled())
        dialog.candidates.select(0)
        self.assertEqual(dialog.selected(), dialog.batches[0])
        self.assertIn(t("faces.person_total", before=1, after=2), dialog.summary.text())
        with patch.object(fg, "_cached_faces", side_effect=AssertionError("unexpected disk read")):
            previous = dialog.candidates.images.items
            photos = dialog.grid.images.items
            summary = dialog.summary.text()
            dialog.detail.setValue(87)
            self.assertFalse(dialog.preview_bar.isHidden())
            self.assertFalse(dialog.candidates.isHidden())
            self.assertFalse(dialog.commit.isEnabled())
            self.assertEqual(dialog.summary.text(), summary)
            self.wait_for(lambda: not dialog.recalculate.isActive() and dialog.job is None)
            self.assertIs(dialog.candidates.images.items, previous)
            self.assertIs(dialog.grid.images.items, photos)
            self.assertTrue(dialog.commit.isEnabled())
            with patch.object(fg, "assign", return_value=[0, 0, 0]):
                dialog.detail.setValue(60)
                self.wait_for(lambda: len(dialog.batches) == 1)
            self.assertFalse(dialog.preview_bar.isHidden())
            self.assertFalse(dialog.commit.isEnabled())
            dialog.detail.setValue(95)
            dialog.detail.setValue(98)
            self.wait_for(lambda: len(dialog.batches) == 3)
        self.assertEqual(dialog.commit.text(), t("faces.confirm_split", count=3))
        self.assertEqual(len(fg.albums(self.settings)), 1)
        dialog.manual.click()
        self.assertTrue(dialog.candidates.isHidden())
        self.assertFalse(dialog.prompt.isHidden())
        self.assertTrue(self.viewer.normal_view.isHidden())
        dialog.grid.selectAll()
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.clear.click()
        self.assertFalse(dialog.threshold.isEnabled())
        self.app.processEvents()
        pos = dialog.grid.visualRect(dialog.grid.images.index(1)).center()
        QTest.mouseClick(dialog.grid.viewport(), Qt.LeftButton, pos=pos)
        self.wait_for(lambda: dialog.anchor is not None)
        ids = {pane.face_groups.faces[p][0].id for p in self.files[1:]}
        self.assertEqual(dialog.selected(), ids)
        self.assertTrue(dialog.threshold.isEnabled())
        self.assertFalse(dialog.similarity_bar.isHidden())
        with patch.object(fg, "avatar_scores", side_effect=AssertionError("unexpected recalculation")):
            dialog.threshold.setValue(95)
            self.assertEqual(dialog.percent.text(), "95%")
            self.assertEqual(dialog.selected(), {pane.face_groups.faces[self.files[1]][0].id})
            dialog.threshold.setValue(86)
            self.assertEqual(dialog.selected(), ids)
            dialog.threshold.setValue(30)
            self.assertFalse(dialog.confirm.isEnabled())
            dialog.threshold.setValue(86)
            self.assertTrue(dialog.confirm.isEnabled())
        dialog.clear.click()
        self.assertFalse(dialog.selected())
        self.assertFalse(dialog.threshold.isEnabled())
        dialog.grid.select(1)
        dialog.select_similar()
        self.wait_for(lambda: dialog.job is None)
        dialog.confirm.click()
        self.wait_for(lambda: len(pane.face_groups) == 2)
        self.assertIs(self.viewer.avatar_editor, dialog)
        self.assertEqual(dialog.group, 1)
        self.assertEqual(dialog.groups, [1, 2])
        self.assertEqual(pane.face_keys, [2])
        dialog.photos.click()
        self.assertIsNone(self.viewer.avatar_editor)
        self.assertFalse(self.viewer.normal_view.isHidden())
        pane.rename_face(0, "Ren")
        self.assertEqual([v[0] for v in fg.albums(self.settings).values()], ["Ren", "Ren"])
        pane.rename_face(0, "Mina")
        pane.enter_avatars(0)
        self.assertEqual(pane.face_groups[1], ("Mina", self.files[:1]))
        self.assertEqual(pane.face_groups[2], ("Mina", self.files[1:]))
        for group in (1, 2):
            self.assertIn(f"#{group}", pane.face_caption(group))
        pane.rename_group(2, "Kai")
        self.assertNotIn("#1", pane.face_caption(1))

    def test_review_unsorted_avatars_and_undo_multiple_targets(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.avatar_editor import AvatarReview

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        a = av.Detection((5, 5, 55, 55), .92, np.array([1., 0.]))
        b = av.Detection((90, 5, 140, 55), .92, np.array([0., 1.]))
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: [[a], [b], [a, b]])):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename_groups(self.settings, [1, 2], "Raf")
        albums = fg.albums(self.settings)
        first, second = albums.faces[self.files[2]]
        source = fg.split_avatar(self.settings, albums, 1, [first.id])
        fg.move_face(self.settings, second, source)
        fg.rename_avatar(self.settings, source, "未分類")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 3)
        pane.split_avatar(0)
        editor = self.viewer.avatar_editor
        self.assertFalse(editor.reassign.isHidden())
        received = []

        def review(dialog):
            received.append(dialog.selected())
            dialog.check("none")
            received.append(dialog.confirm.isEnabled())
            dialog.check("auto")
            return dialog.DialogCode.Accepted

        with respond_to_page(AvatarReview, review):
            editor.reassign.click()
            self.wait_for(lambda: editor.job is None and editor.pending is None)
        self.assertEqual(received, [{1: {first.id}, 2: {second.id}}, False])
        self.assertEqual([f.group for f in pane.face_groups.faces[self.files[2]]], [1, 2])
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual([f.group for f in pane.face_groups.faces[self.files[2]]], [source, source])
        self.assertEqual(editor.group, source)
        editor.redo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual([f.group for f in pane.face_groups.faces[self.files[2]]], [1, 2])
        self.assertFalse(editor.redo.isEnabled())

    def test_avatar_drag_ranks_destinations_by_selected_faces(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        detections = [[av.Detection((5, 5, 55, 55), .92, np.array(v))]
                      for v in ([1., 0.], [0., 1.], [.8, .6])]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: detections)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename_groups(self.settings, [1, 2, 3], "Taka")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 3)
        pane.split_avatar(0)
        pane.select_avatar(1)
        editor = self.viewer.avatar_editor
        self.wait_for(lambda: editor.rank_job is None)
        editor.grid.selectAll()
        editor.show_targets()
        self.assertEqual(editor.destinations, [3, 2])
        self.assertIn("#3", editor.targets.images.items[0][0])
        editor.hide_targets()
        pane.save_avatar_name(pane.face_groups, 3, "Blue")
        pane.save_avatar_name(pane.face_groups, 2, "Taka")
        self.wait_for(lambda: editor.rank_job is None)
        editor.show_targets()
        self.assertEqual(editor.destinations, [2, 3])
        editor.hide_targets()
        pane.face_order.setCurrentIndex(pane.face_order.findData("id_desc"))
        self.wait_for(lambda: pane.face_keys == [2, 1, 3])
        self.assertEqual(pane.chosen_faces(), [1])

    def test_choose_unsorted_faces_for_specific_avatar(self):
        self.check_avatar_candidates("未分類")

    def test_avatar_candidates_from_one_unnamed_group(self):
        self.check_avatar_candidates("")

    def check_avatar_candidates(self, source_alias):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.avatar_editor import AvatarTargetReview
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        a = av.Detection((5, 5, 55, 55), .92, np.array([1., 0.]))
        b = av.Detection((90, 5, 140, 55), .92, np.array([0., 1.]))
        c = av.Detection((160, 5, 210, 55), .92, np.array([.8, .6]))
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: [[a], [b], [a, b, c]])):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename_groups(self.settings, [1, 2, 3], "Taka")
        fg.rename_avatar(self.settings, 1, "Egypt 1")
        if source_alias:
            fg.rename_avatar(self.settings, 3, source_alias)
        else:
            fg.rename_avatar(self.settings, 2, "Egypt 2")
        first, second, third = fg.albums(self.settings).faces[self.files[2]]
        for face in (first, second):
            fg.move_face(self.settings, face, 3)
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 3)
        pane.split_avatar(0)
        pane.select_avatar(1)
        editor = self.viewer.avatar_editor
        self.assertFalse(editor.for_avatar.isHidden())
        states = []

        def choose(dialog):
            dialog.show()
            self.app.processEvents()
            states.append(([c.face_id for c in dialog.visible], dialog.confirm.isEnabled()))
            grid = dialog.preview
            grid.doItemsLayout()
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=grid.visualRect(grid.images.index(0)).center())
            dialog.include_review.click()
            states.append(([c.face_id for c in dialog.visible], dialog.selected()))
            dialog.clear_selection()
            dialog.select_auto()
            states.append(dialog.selected())
            return dialog.DialogCode.Accepted

        with respond_to_page(AvatarTargetReview, choose):
            editor.for_avatar.click()
            self.wait_for(lambda: editor.job is None and editor.pending is None)
        self.assertEqual(states, [([first.id], False), ([first.id, third.id], {1: {first.id}}), {1: {first.id}}])
        self.assertEqual(editor.group, 1)
        self.assertEqual([f.group for f in pane.face_groups.faces[self.files[2]]], [1, 3, 3])
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual([f.group for f in pane.face_groups.faces[self.files[2]]], [3, 3, 3])
        self.assertTrue(editor.for_avatar.isHidden())

    def test_home_gallery_avatar_editor(self):
        from crustel.ui.home import Page
        from crustel.core.i18n_manager import t
        home = self.setup_home_people()
        home.navigate(Page("photos"))
        QTest.qWait(180)
        gallery = home.gallery_view
        group = home.pane.face_groups.faces[gallery.files[0]][0].group
        QTest.mouseClick(gallery, Qt.RightButton, pos=QPoint(60, 80))
        self.wait_for(lambda: self.app.activePopupWidget() is not None)
        menu = self.app.activePopupWidget()
        action = next(a for a in menu.actions() if a.text() == t("faces.select_similar"))
        menu.close()
        action.trigger()
        self.assertEqual(home.avatar_editor.group, group)
        self.assertFalse(self.win.horizontal.isVisible())
        home.back.click()
        self.assertIsNone(home.avatar_editor)
        self.assertEqual(home.active.page.kind, "photos")

    def test_home_avatar_merge_and_auto_classify(self):
        from crustel.ui.home import Page
        from crustel.ui.avatar_editor import AvatarMergePage
        home = self.setup_home_people()
        home.navigate(Page("person", 1, section="merge_avatars"))
        editor = home.avatar_editor
        self.assertFalse(self.win.horizontal.isVisible())
        self.assertEqual(editor.face_pages.currentIndex(), 0)
        self.assertTrue(editor.merge.isChecked())
        self.assertFalse(editor.photos.isVisible())
        self.assertTrue(editor.manual.isVisible())
        self.assertTrue(editor.suggest.isVisible())
        self.win.resize(1900, 1000)
        page = editor.merge_page
        self.assertIsInstance(page, AvatarMergePage)
        self.app.processEvents()
        grid = page.grid
        self.assertEqual(grid.images.rowCount(), 1)
        self.assertEqual(page.target, 1)
        self.assertIn("Sky", page.destination.text())
        self.assertIn("#1", page.destination.text())
        self.wait_for(lambda: not page.target_photo.pixmap().isNull())
        self.assertFalse(page.confirm.isEnabled())
        self.assertGreater(page.maximumWidth(), 1000)
        self.assertEqual(page.width(), editor.content_stack.width())
        self.assertLess(editor.mode_bar.mapTo(editor, QPoint()).y(), page.mapTo(editor, QPoint()).y())
        self.assertIs(editor.face_pages.widget(0).layout().itemAt(0).widget(), editor.mode_bar)
        # The action stays immediately above the source candidates, rather
        # than drifting to the bottom-right corner of a large workspace.
        confirm = page.confirm.mapTo(page, QPoint(0, 0))
        candidate = grid.mapTo(page, QPoint(0, 0))
        self.assertLess(confirm.y(), candidate.y())
        self.assertLess(candidate.y() - confirm.y(), 140)
        self.assertLess(confirm.x() - candidate.x(), 180)
        grid.selectAll()
        self.assertEqual(page.selected_groups(), [2])
        self.assertTrue(page.confirm.isEnabled())
        self.assertIn("→ 2", page.summary.text())
        # Selecting a previous source as the target removes it from the source grid.
        page.target_selector.setCurrentIndex(page.target_selector.findData(2))
        self.assertEqual(page.target, 2)
        self.assertEqual(page.others, (1,))
        self.assertIn("#2", page.destination.text())
        self.assertFalse(page.confirm.isEnabled())
        self.wait_for(lambda: not page.target_photo.pixmap().isNull())
        grid.selectAll()
        self.assertEqual(page.selected_groups(), [1])
        # The mode menu stays accessible and cancels unconfirmed changes.
        editor.manual.click()
        self.assertIsNone(editor.merge_page)
        self.assertTrue(editor.manual.isChecked())
        self.assertEqual(editor.groups, [1, 2])
        editor.merge.click()
        page = editor.merge_page
        self.assertEqual(editor.face_pages.currentIndex(), 0)
        self.assertEqual(page.target, 1)
        page.grid.selectAll()
        page.confirm.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [1])
        self.assertEqual(len(editor.choices), 2)
        self.assertEqual(editor.pane.avatar_name(1), "Sky")
        self.assertIn(3, editor.albums)
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [1, 2])
        editor.redo.click()
        self.wait_for(lambda: editor.pending is None)
        home.tick()
        home.tick()
        self.assertIs(home.avatar_editor, editor)
        home.navigate(Page("person", 1, section="auto"))
        editor = home.avatar_editor
        self.wait_for(lambda: editor.job is None)
        self.assertEqual(len(editor.batches), 2)

    def test_home_avatar_merge_reselected_destination(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        home = self.setup_home_people()
        fg.rename_avatar(self.settings, 2, "Snow")
        self.win.classifier.load_faces()
        self.wait_for(lambda: self.win.classifier.avatar_name(2) == "Snow")
        home.navigate(Page("person", 1, section="merge_avatars"))
        editor = home.avatar_editor
        page = editor.merge_page
        page.target_selector.setCurrentIndex(page.target_selector.findData(2))
        self.assertIn("Snow", page.destination.text())
        page.grid.selectAll()
        page.confirm.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [2])
        self.assertEqual(editor.group, 2)
        self.assertEqual(editor.pane.avatar_name(2), "Snow")
        self.assertEqual(len(editor.choices), 2)
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [1, 2])
        self.assertEqual(editor.pane.avatar_name(1), "Sky")
        self.assertEqual(editor.pane.avatar_name(2), "Snow")
        editor.redo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.group, 2)
        self.assertEqual(editor.groups, [2])
        editor.suggest.click()
        self.wait_for(lambda: editor.job is None)
        self.assertTrue(editor.suggest.isChecked())
        self.assertEqual(editor.face_pages.currentIndex(), 0)

    def test_home_detach_selected_avatars(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QMessageBox, QPushButton
        home = self.setup_home_people()
        fg.rename_avatar(self.settings, 2, "Snow")
        fg.rename_avatar(self.settings, 3, "Sun")
        fg.rename_groups(self.settings, [3], "Raf")
        home.pane.load_faces()
        self.wait_for(lambda: len(home.members(1)) == 3 and home.pane.avatar_name(2) == "Snow")
        original = fg.albums(self.settings)
        home.navigate(Page("person", 1, section="avatars"))
        grid = home.grid
        ids = home.members(1)
        grid.doItemsLayout()
        for g, modifiers in ((1, Qt.NoModifier), (2, Qt.ControlModifier)):
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, modifiers,
                             grid.visualRect(grid.images.index(ids.index(g))).center())
        self.assertEqual(set(home.active.page.selected), {1, 2})
        detach = home.body.parentWidget().findChild(QPushButton, "detachSelectedAvatars")
        self.assertTrue(detach.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            detach.click()
        self.assertEqual(fg.albums(self.settings)[1][0], "Raf")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            detach.click()
        saved = fg.albums(self.settings)
        self.assertEqual([saved[g][0] for g in (1, 2, 3)], ["", "", "Raf"])
        self.assertEqual(saved.avatar_names, original.avatar_names)
        self.assertEqual(saved.faces, original.faces)
        self.assertEqual(saved.pins, original.pins)
        self.assertEqual(home.active.page.arg, 3)
        self.assertEqual(home.active.page.section, "avatars")
        self.assertEqual(home.members(3), [3])
        self.assertEqual(home.grid.images.rowCount(), 1)
        detach = home.body.parentWidget().findChild(QPushButton, "detachSelectedAvatars")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            detach.click()
        saved = fg.albums(self.settings)
        self.assertEqual([saved[g][0] for g in (1, 2, 3)], ["", "", ""])
        self.assertEqual(saved.avatar_names, original.avatar_names)
        self.assertEqual(saved.faces, original.faces)
        self.assertEqual(home.active.page.kind, "people")
        self.assertEqual(home.active.page.section, "unnamed_people")
        self.assertEqual(home.grid.images.rowCount(), 3)

    def test_home_avatar_selection_and_batch_details(self):
        import json
        from crustel.analysis import face_groups as fg
        from crustel.core.i18n_manager import t
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QPushButton
        home = self.setup_home_people()
        fg.rename_avatar(self.settings, 2, "Snow")
        self.win.classifier.load_faces()
        self.wait_for(lambda: home.pane.avatar_name(2) == "Snow")
        home.host.preferences.setValue("avatars/details", json.dumps({
            "sky": {"original": "Original Sky", "features": "blue"},
            "snow": {"original": "Original Snow", "features": "white"},
        }))
        home.navigate(Page("person", 1, section="avatars"))
        grid, panel = home.grid, home.avatar_details_panel
        grid.doItemsLayout()
        ids = home.members(1)
        self.assertIsNone(home.findChild(QPushButton, "selectedAvatarDetails"))
        self.assertGreater(panel.mapTo(home, QPoint()).x(), grid.mapTo(home, QPoint()).x())
        manual = home.findChild(QPushButton, "selectedAvatarManual")
        merge = home.findChild(QPushButton, "selectedAvatarMerge")
        self.assertEqual(manual.text(), t("faces.select_similar"))

        def click(g, modifiers=Qt.NoModifier):
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, modifiers,
                             grid.visualRect(grid.images.index(ids.index(g))).center())

        click(2)
        self.assertEqual(panel.groups, (2,))
        original, original_apply = panel.fields["original"]
        features, features_apply = panel.fields["features"]
        self.assertEqual(original.text(), "Original Snow")
        original.setText("Updated Snow")
        panel.save.click()
        self.assertEqual(home.avatar_details(2)["original"], "Updated Snow")
        self.assertEqual(home.avatar_details(1)["original"], "Original Sky")
        click(1, Qt.ControlModifier)
        self.assertEqual(set(panel.groups), {1, 2})
        self.assertFalse(manual.isEnabled())
        self.assertTrue(merge.isEnabled())
        self.assertEqual(original.text(), "")
        self.assertFalse(panel.save.isEnabled())
        features.setText("furry maid")
        self.assertTrue(features_apply.isChecked())
        self.assertFalse(original_apply.isChecked())
        panel.save.click()
        self.assertEqual(home.avatar_details(1), {"original": "Original Sky", "features": "furry maid"})
        self.assertEqual(home.avatar_details(2), {"original": "Updated Snow", "features": "furry maid"})
        self.assertIs(home.grid, grid)
        merge.click()
        editor = home.avatar_editor
        page = editor.merge_page
        self.assertEqual({page.target, *page.selected_groups()}, {1, 2})
        previous = page.target
        candidate = page.selected_groups()[0]
        page.target_selector.setCurrentIndex(page.target_selector.findData(candidate))
        self.assertEqual(page.selected_groups(), [previous])
        page.confirm.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [candidate])

    def test_home_avatar_bulk_merge_undo_redo(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        from PySide6.QtWidgets import QPushButton
        home = self.setup_home_people()
        fg.rename_groups(self.settings, [3], "Raf")
        fg.save_avatar_group_details(self.settings, {2: {"original": "Original", "features": "maid"}})
        home.pane.load_faces()
        self.wait_for(lambda: len(home.members(1)) == 3)
        home.navigate(Page("person", 1, section="avatars"))
        home.grid.selectAll()
        home.body.parentWidget().findChild(QPushButton, "selectedAvatarMerge").click()
        editor = home.avatar_editor
        page = editor.merge_page
        self.assertEqual({page.target, *page.selected_groups()}, {1, 2, 3})
        page.target_selector.setCurrentIndex(page.target_selector.findData(3))
        self.assertEqual(set(page.selected_groups()), {1, 2})
        page.confirm.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [3])
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(set(editor.groups), {1, 2, 3})
        self.assertEqual(editor.albums.avatar_details[2]["features"], "maid")
        editor.redo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [3])

    def test_home_profile_name_edit_icons(self):
        from crustel.ui.home import Page
        from PySide6.QtQuick import QQuickItem
        home = self.setup_home_people()
        home.navigate(Page("person", 1, section="photos"))
        header = home.quick.rootObject()
        name = header.findChild(QQuickItem, "profileNameLabel")
        self.assertEqual(name.property("text"), "Raf")
        header.editName()
        self.assertTrue(header.findChild(QQuickItem, "profileName").isVisible())
        header.findChild(QQuickItem, "profileName").setVisible(False)
        root = home.strip.rootObject()

        def find(item, name):
            if item.objectName() == name:
                return item
            return next((found for child in item.childItems() if (found := find(child, name))), None)

        self.wait_for(lambda: find(root, "faceChip_group1") is not None)
        named = find(root, "faceChip_group1")
        unnamed = find(root, "faceChip_group2")
        self.assertFalse(named.property("showEditIcon"))
        self.assertTrue(unnamed.property("showEditIcon"))
        edit = find(named, "faceNameEdit")
        edit.selected.emit("group1", 0)
        self.assertTrue(find(named, "faceNameInput").isVisible())
        home.navigate(Page("person", 3, section="photos"))
        self.assertTrue(home.quick.rootObject().findChild(QQuickItem, "profileNameLabel").property("text").endswith("✎"))

    def test_home_avatar_rename_keeps_original_details(self):
        import json
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        home = self.setup_home_people()
        metadata = {"sky": {"original": "Original Avatar", "features": "furry maid"}}
        home.host.preferences.setValue("avatars/details", json.dumps(metadata))
        home.navigate(Page("person", 1, section="photos"))

        def find(item, name):
            if item.objectName() == name:
                return item
            return next((found for child in item.childItems() if (found := find(child, name))), None)

        root = home.strip.rootObject()
        self.wait_for(lambda: find(root, "faceChip_group1") is not None)
        chip = find(root, "faceChip_group1")
        self.assertEqual(find(chip, "faceNameLabel").property("text"), "Sky")
        root.renamed.emit(1, "Sky Winter")
        self.wait_for(lambda: home.pane.avatar_name(1) == "Sky Winter")
        self.assertEqual(home.avatar_details(1), metadata["sky"])
        self.assertEqual(fg.albums(self.settings).avatar_details[1], metadata["sky"])
        self.assertEqual(home.avatar_details_map()["sky"], metadata["sky"])
        self.assertIn("Original Avatar", home.avatar_search_text(1))
        root = home.strip.rootObject()
        self.wait_for(lambda: find(root, "faceChip_group1") is not None)
        self.assertEqual(find(find(root, "faceChip_group1"), "faceNameLabel").property("text"), "Sky Winter")
        home.navigate(Page("person", 1, section="avatars", selected=(1,)))
        self.assertEqual(home.avatar_details_panel.fields["original"][0].text(), "Original Avatar")

    def test_home_original_avatar_suggestions(self):
        import json
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        home = self.setup_home_people()
        home.host.preferences.setValue("avatars/details", json.dumps({
            "sky": {"original": "Original Sky"},
            "other": {"original": " original sky "},
            "empty": {"original": " "},
        }))
        fg.save_avatar_group_details(self.settings, {2: {"original": "Local Snow", "features": ""}})
        self.win.classifier.load_faces()
        self.wait_for(lambda: 2 in getattr(home.pane.face_groups, "avatar_details", {}))
        home.navigate(Page("person", 1, section="avatars", selected=(2,)))
        panel = home.avatar_details_panel
        original, _ = panel.fields["original"]
        completer = original.completer()
        self.assertEqual(completer.model().stringList(), ["Local Snow", "Original Sky"])
        completer.setCompletionPrefix("sKy")
        self.assertEqual(completer.completionCount(), 1)
        self.assertEqual(completer.currentCompletion(), "Original Sky")
        panel.original_drop.trigger()
        self.assertEqual(completer.completionCount(), 2)
        self.assertEqual(original.text(), "Local Snow")
        completer.popup().hide()
        original.setText("New Avatar")
        panel.save.click()
        self.assertEqual(completer.model().stringList(), ["New Avatar", "Original Sky"])

    def test_home_avatar_details_unnamed(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.home import Page
        home = self.setup_home_people()
        home.navigate(Page("person", 1, section="avatars", selected=(2,)))
        panel = home.avatar_details_panel
        self.assertEqual(panel.groups, (2,))
        self.assertEqual(panel.name.text(), "")
        original, _ = panel.fields["original"]
        features, _ = panel.fields["features"]
        original.setText("Original")
        features.setText("furry maid")
        panel.save.click()
        self.assertEqual(fg.albums(self.settings).avatar_details[2], {"original": "Original", "features": "furry maid"})
        self.assertIn("furry maid", home.avatar_search_text(2))
        panel.name.setText("Snow")
        panel.save.click()
        self.assertEqual(home.pane.avatar_name(2), "Snow")
        self.assertEqual(home.avatar_details(2), {"original": "Original", "features": "furry maid"})
        self.assertEqual(fg.albums(self.settings).avatar_details[2], home.avatar_details(2))
        home.navigate(Page("person", 1, section="photos"))
        home.navigate(Page("person", 1, section="avatars", selected=(2,)))
        self.assertEqual(home.avatar_details_panel.fields["original"][0].text(), "Original")

    def test_home_avatar_unclassify_and_details(self):
        from crustel.analysis import avatar_matching
        from crustel.ui.home import Page
        from PySide6.QtCore import QTimer
        home = self.setup_home_people()
        home.navigate(Page("person", 1, section="merge_avatars"))
        editor = home.avatar_editor
        editor.merge_page.grid.selectAll()
        editor.merge_page.confirm.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [1])
        self.assertTrue(editor.undo.isEnabled())
        self.assertFalse(editor.unclassify.isEnabled())
        editor.grid.select(0)
        chosen = editor.selected()
        self.assertEqual(len(chosen), 1)
        self.assertTrue(editor.unclassify.isEnabled())
        editor.unclassify.click()
        self.wait_for(lambda: editor.pending is None)
        unclassified = editor.unsorted
        self.assertIsNotNone(unclassified)
        self.assertTrue(avatar_matching.unsorted(editor.pane.avatar_name(unclassified)))
        self.assertEqual(editor.albums[unclassified][0], "Raf")
        self.assertEqual(editor.pane.avatar_name(1), "Sky")
        self.assertEqual(len(editor.choices), 1)
        self.assertEqual({f.id for path in editor.albums[unclassified][1]
                          for f in editor.albums.faces[path] if f.group == unclassified}, chosen)
        editor.grid.selectAll()
        editor.unclassify.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.group, unclassified)
        self.assertEqual(editor.groups, [unclassified])
        self.assertFalse(editor.unclassify.isEnabled())
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.group, 1)
        self.assertEqual(editor.unsorted, unclassified)
        editor.undo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [1])
        self.assertEqual(len(editor.choices), 2)
        editor.redo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.unsorted, unclassified)
        editor.redo.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.group, unclassified)
        self.assertEqual(len(editor.choices), 2)

    def test_avatar_editor_proposals_moves_and_history(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.merge(self.settings, [1, 2, 3], 1)
        fg.rename(self.settings, 1, "Raf")
        pane.load_faces()
        self.wait_for(lambda: pane.face_keys == [1])
        pane.face_strip.splitRequested.emit(0)
        editor = self.viewer.avatar_editor
        editor.suggest.click()
        self.wait_for(lambda: editor.job is None)
        self.assertEqual(len(editor.batches), 3)
        self.assertEqual(len(fg.albums(self.settings)), 1)
        ids = editor.selected()
        self.assertEqual(ids, editor.batches[1])
        editor.full.click()
        self.assertEqual(editor.selected(), ids)
        editor.commit.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.groups, [1, 2, 3])
        pane.enter_avatars(0)
        strip = pane.face_strip
        strip.doItemsLayout()
        index = strip.images.index(pane.face_keys.index(3))
        editor.grid.selectAll()
        QTest.mouseClick(strip.viewport(), Qt.LeftButton, pos=strip.visualRect(index).center())
        self.assertEqual(pane.chosen_faces(), [3])
        self.assertEqual(editor.group, 3)
        self.assertEqual([path for path, _ in editor.choices], pane.face_groups[3][1])
        self.assertFalse(editor.selected())
        self.assertIn("#3", editor.title.text())
        pane.select_avatar(1)
        self.assertEqual(pane.chosen_faces(), [1])
        self.assertEqual(editor.group, 1)
        editor.grid.selectAll()
        from PySide6.QtCore import QEvent, QPoint, QPointF
        from unittest.mock import Mock

        editor.show_targets()
        drop = Mock()
        drop.type.return_value = QEvent.Drop
        drop.source.return_value = editor.grid
        pos = editor.targets.visualRect(editor.targets.images.index(0)).center()
        drop.position.return_value = QPointF(pos)
        self.assertTrue(editor.eventFilter(editor.targets.viewport(), drop))
        drop.acceptProposedAction.assert_called_once()
        editor.hide_targets()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(editor.group, 2)
        self.assertEqual(len(editor.choices), 2)
        editor.suggest.click()
        self.wait_for(lambda: editor.job is None)
        self.assertIn(t("faces.person_total", before=2, after=3), editor.summary.text())
        editor.manual.click()
        self.assertTrue(editor.grid.dragEnabled())
        editor.grid.select(0)
        QTest.keyClick(editor.grid, Qt.Key_Space)
        self.assertFalse(editor.selected())
        QTest.keyClick(editor.grid, Qt.Key_Space)
        self.assertEqual(len(editor.selected()), 1)
        self.app.processEvents()
        grid = editor.grid
        grid.doItemsLayout()
        origin = grid.visualRect(grid.images.index(0)).center()
        end = origin + QPoint(QApplication.startDragDistance() + 12, 0)
        self.assertTrue(editor.targets.isHidden())

        def inspect_targets(action):
            self.assertFalse(editor.targets.isHidden())
            self.assertEqual(editor.destinations, [3])
            self.assertTrue(editor.targets.visualRect(editor.targets.images.index(0)).isValid())

        with patch("crustel.ui.avatar_editor.QDrag") as drag:
            drag.return_value.exec.side_effect = inspect_targets
            QTest.mousePress(grid.viewport(), Qt.LeftButton, pos=origin)
            QTest.mouseMove(grid.viewport(), end)
            QTest.mouseRelease(grid.viewport(), Qt.LeftButton, pos=end)
            drag.return_value.exec.assert_called_once_with(Qt.MoveAction)
        self.assertTrue(editor.targets.isHidden())
        editor.show_targets()
        drop = Mock()
        drop.type.return_value = QEvent.DragMove
        drop.source.return_value = editor.grid
        drop.position.return_value = QPointF(editor.targets.visualRect(editor.targets.images.index(0)).center())
        self.assertTrue(editor.eventFilter(editor.targets.viewport(), drop))
        drop.acceptProposedAction.assert_called_once()
        strip.doItemsLayout()
        drop.type.return_value = QEvent.Drop
        drop.position.return_value = QPointF(strip.visualRect(strip.images.index(pane.face_keys.index(3))).center())
        self.assertTrue(editor.eventFilter(strip.viewport(), drop))
        self.assertEqual(drop.acceptProposedAction.call_count, 2)
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(len(pane.face_groups[3][1]), 2)
        final_faces = fg.albums(self.settings).faces
        for cycle in range(2):
            for expected in (2, 3, 1):
                QTest.keyClick(editor.grid, Qt.Key_Z, Qt.ControlModifier)
                self.assertIsNotNone(editor.pending, pane.log.toPlainText())
                self.wait_for(lambda: editor.pending is None and len(pane.face_groups) == expected)
            self.assertEqual(len(editor.choices), 3)
            self.assertFalse(editor.history)
            self.assertEqual(fg.albums(self.settings)[1], ("Raf", self.files))
            self.assertTrue(editor.redo.isEnabled())
            if cycle == 0:
                for expected in (3, 2, 2):
                    QTest.keyClick(editor.grid, Qt.Key_Y, Qt.ControlModifier)
                    self.assertIsNotNone(editor.pending, pane.log.toPlainText())
                    self.wait_for(lambda: editor.pending is None and len(pane.face_groups) == expected)
                self.assertFalse(editor.redo.isEnabled())
                self.assertEqual(fg.albums(self.settings).faces, final_faces)
        editor.suggest.click()
        self.wait_for(lambda: editor.job is None)
        editor.select_ids(editor.batches[1] | editor.batches[2])
        self.assertFalse(editor.commit.isEnabled())
        editor.adjust.click()
        self.assertTrue(editor.commit.isEnabled())
        self.assertEqual(list(map(len, editor.batches)), [1, 2])
        self.assertEqual(editor.commit.text(), t("faces.confirm_split", count=2))
        self.assertIn(t("faces.person_total", before=1, after=2), editor.summary.text())
        editor.commit.click()
        self.wait_for(lambda: editor.pending is None)
        self.assertEqual(len(pane.face_groups), 2)
        self.assertFalse(editor.future)
        self.assertFalse(editor.redo.isEnabled())

    def test_face_review_keeps_reference_until_person_changes(self):
        from crustel.analysis import face_groups as fg
        from crustel.ui.analysis_panes import FaceReviewDialog

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        albums = fg.Albums()
        for group in range(1, 6):
            albums[group] = (str(group) if group <= 2 else "", [self.files[group % 3]])
        candidates = [fg.MergeCandidate(s, t, .9, True) for s, t in [(4, 2), (3, 1), (5, 1)]]
        with patch.object(pane, "face_groups", albums), patch.object(pane, "chosen_faces", return_value=[1]), \
                patch.object(fg, "set_decision"):
            empty = FaceReviewDialog(pane, [], lambda: True)
            self.assertTrue(empty.review_page.isHidden())
            self.assertTrue(empty.undo.isHidden())
            self.assertFalse(empty.summary.isHidden())
            empty.deleteLater()
            dialog = FaceReviewDialog(pane, candidates, lambda: True)
            dialog.show()
            self.wait_for(dialog.isActiveWindow)
            self.assertEqual([c.source for c in dialog.queue], [3, 5, 4])
            original = dialog.grids[2].images.items
            QTest.keyClick(dialog, Qt.Key_Down)
            self.assertIs(dialog.grids[2].images.items, original)
            self.assertIn("2 / 2", dialog.reference_title.text())
            QTest.keyClick(dialog, Qt.Key_Down)
            self.assertEqual(dialog.reference, 2)
            self.assertTrue(dialog.next_person.isVisible())
            QTest.keyClick(dialog, Qt.Key_Down)
            self.assertEqual(dialog.position, 2)
            QTest.keyClick(dialog, Qt.Key_Return)
            self.assertTrue(dialog.actions[0].isEnabled())
            QTest.keyClick(dialog, Qt.Key_Z, Qt.ControlModifier)
            self.assertEqual(dialog.reference, 1)
            dialog.close()
            dialog.deleteLater()

    def test_face_review_keys_resume_and_undo(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import FaceReviewDialog

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename(self.settings, 1, "A")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_keys) == 3)
        candidates = [fg.MergeCandidate(2, 1, .96, True), fg.MergeCandidate(3, 1, .81, False)]
        dialog = FaceReviewDialog(pane, candidates, lambda: True)
        dialog.present()
        self.assertFalse(dialog.isWindow())
        self.app.setActiveWindow(dialog.window())
        self.wait_for(dialog.window().isActiveWindow)
        QTest.keyClick(dialog, Qt.Key_F1)
        self.assertTrue(dialog.manual.popup.isVisible())
        QTest.keyClick(dialog.manual.close_button, Qt.Key_Escape)
        self.assertFalse(dialog.manual.popup.isVisible())
        self.app.processEvents()
        self.app.setActiveWindow(dialog.window())
        grid = dialog.grids[0]
        self.assertTrue(dialog.wide.isChecked())
        from PySide6.QtWidgets import QListWidget, QPushButton
        from crustel.ui.image_grid import Photo, decode

        wide = decode(grid.images.items[0][1])
        self.assertGreater(wide.width(), decode(grid.review_source[1][0]).width())

        QTest.keyClick(dialog, Qt.Key_1)
        preview = pane.face_pages.currentWidget().findChild(FacePage)
        self.assertFalse(dialog.isVisible())
        self.assertFalse(preview.isWindow())
        photo = preview.findChild(Photo)
        self.wait_for(lambda: photo.status is None)
        self.assertEqual(photo.face_labels[0][0], (5, 5, 80, 80))
        self.assertEqual(photo.face_labels[0][2], 2)
        preview.accept()
        self.assertTrue(dialog.isVisible())
        with patch.object(dialog, "open_photo") as opened:
            QTest.keyClick(dialog, Qt.Key_5)
            opened.assert_called_once_with(dialog.grids[2], dialog.grids[2].images.index(0))
            QTest.keyClick(dialog, Qt.Key_8)
            self.assertEqual(opened.call_count, 1)

        dialog.wide.click()
        self.assertEqual(grid.images.items[0][1], grid.review_source[1][0])
        dialog.wide.click()
        QTest.keyClick(dialog, Qt.Key_Left)
        self.assertEqual(fg.albums(self.settings).decisions, {(2, 1): "different"})
        QTest.keyClick(dialog, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(fg.albums(self.settings).decisions, {})
        QTest.keyClick(dialog, Qt.Key_Down)
        QTest.keyClick(dialog, Qt.Key_Right)
        self.assertEqual(set(fg.albums(self.settings)), {1, 2})
        QTest.keyClick(dialog, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(set(fg.albums(self.settings)), {1, 2, 3})
        QTest.keyClick(dialog, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(fg.albums(self.settings).decisions, {})
        self.assertFalse(dialog.undo.isEnabled())
        for _ in range(2):
            QTest.keyClick(dialog, Qt.Key_Right)
        self.assertEqual(set(fg.albums(self.settings)), {1})
        self.assertIn("(2)", dialog.undo.text())
        self.assertTrue(dialog.summary.isVisible())
        self.assertFalse(dialog.wide.isVisible())
        self.assertFalse(dialog.actions[0].isVisible())
        self.assertEqual(dialog.totals_labels["merge"].text(), "2")
        self.assertFalse(dialog.comparison.isVisible())
        for expected in ({1, 3}, {1, 2, 3}):
            QTest.keyClick(dialog, Qt.Key_Z, Qt.ControlModifier)
            self.assertEqual(set(fg.albums(self.settings)), expected)
        self.assertEqual(dialog.position, 0)
        self.assertFalse(dialog.summary.isVisible())
        self.assertTrue(dialog.comparison.isVisible())
        self.assertFalse(dialog.undo.isEnabled())
        QTest.keyClick(dialog, Qt.Key_Down)
        dialog.close()
        dialog.deleteLater()

        def resume(dialog):
            self.assertEqual(dialog.queue[0].source, 3)
            dialog.decide("merge")
            return dialog.DialogCode.Accepted
        with patch.object(fg, "suggest_merges", return_value=candidates), respond_to_page(FaceReviewDialog, resume):
            pane.review_btn.click()
            self.wait_for(lambda: len(pane.face_keys) == 2)
        self.assertEqual(set(pane.face_keys), {1, 2})
        self.assertEqual(pane.face_groups.decisions, {(2, 1): "hold"})

        fg.set_decision(self.settings, pane.face_groups, (2, 1), "different")
        fg.set_decision(self.settings, pane.face_groups, (1, 2), "different")

        def clear_pairs(dialog):
            listing = dialog.findChild(QListWidget)
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            buttons[t("faces.select_all")].click()
            self.assertEqual(len(listing.selectedItems()), 2)
            buttons[t("faces.restore_selected")].click()
            self.assertEqual(listing.count(), 0)

        with respond_to_page(FacePage, clear_pairs):
            pane.manage_different()
        self.assertEqual(fg.albums(self.settings).decisions, {})

    def test_suggested_face_merges_preview_selection_and_cancel(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import SuggestedMergesDialog
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename(self.settings, 1, "A")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_keys) == 3)
        candidates = [fg.MergeCandidate(2, 1, .96, True), fg.MergeCandidate(3, 1, .81, False)]
        dialog = SuggestedMergesDialog(pane, candidates)
        self.assertEqual(dialog.selected(), candidates[:1])
        dialog.rows[0].setCheckState(0, Qt.Unchecked)
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.listing.sortItems(1, Qt.DescendingOrder)
        review = dialog.listing.topLevelItem(0)
        self.assertEqual(review.candidate.source, 3)
        dialog.listing.setCurrentItem(review)
        review.setCheckState(0, Qt.Checked)
        self.assertTrue(dialog.confirm.isEnabled())
        dialog.listing.sortItems(1, Qt.AscendingOrder)
        self.assertEqual(dialog.selected(), candidates[1:])
        self.assertEqual(dialog.pair.images.items[0][0], pane.face_title(3))
        dialog.deleteLater()

        def approve_review(dialog):
            dialog.rows[0].setCheckState(0, Qt.Unchecked)
            dialog.rows[1].setCheckState(0, Qt.Checked)
            return dialog.DialogCode.Accepted

        with patch.object(fg, "suggest_merges", return_value=candidates):
            with respond_to_page(SuggestedMergesDialog, SuggestedMergesDialog.Rejected):
                pane.suggest_btn.click()
                self.wait_for(pane.suggest_btn.isEnabled)
            self.assertEqual(set(fg.albums(self.settings)), {1, 2, 3})
            with respond_to_page(SuggestedMergesDialog, approve_review):
                pane.suggest_btn.click()
                self.wait_for(lambda: len(pane.face_keys) == 2)
        self.assertEqual(set(fg.albums(self.settings)), {1, 2})
        pane.undo_merge_btn.click()
        self.wait_for(lambda: len(pane.face_keys) == 3)

    def test_undo_latest_face_merge_restores_names_pins_and_members(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        for i, name in enumerate(("A", "B", "C"), 1):
            fg.rename(self.settings, i, name)
        face = fg.albums(self.settings).faces[self.files[2]][0]
        fg.pin_face(self.settings, face.group, face.id)
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_keys) == 3)
        self.assertTrue(pane.undo_merge_btn.isHidden())
        with patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes):
            pane.commit_merge([1, 2], 1)
            before = fg.albums(self.settings)
            pane.commit_merge([1, 3], 1)
        self.assertEqual(len(pane.face_groups), 1)
        self.assertTrue(pane.undo_merge_btn.isVisible())
        pane.undo_merge_btn.click()
        self.wait_for(lambda: len(pane.face_keys) == 2)
        self.assertEqual(pane.face_groups, before)
        self.assertEqual(pane.face_groups.faces, before.faces)
        self.assertEqual(pane.face_groups.pins, {face.group: face.id})
        self.assertEqual(pane.chosen_faces(), [1])
        self.assertEqual(fg.albums(self.settings), before)
        self.assertTrue(pane.undo_merge_btn.isHidden())
        self.assertIsNone(pane.last_merge)

    def test_merge_keeps_avatar_management_until_back(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import YesNoDialog

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        rows = [[av.Detection((5, 5, 80, 80), .92, v)] for v in np.eye(3)]
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: rows)):
            fg.classify(self.files, self.root, self.settings.tag_model, self.settings.image_roots)
        fg.rename_groups(self.settings, [1, 2, 3], "Raf")
        pane.load_faces()
        self.wait_for(lambda: pane.face_keys == [1] and len(pane.face_groups) == 3)
        pane.enter_avatars(0)
        with patch.object(YesNoDialog, "exec", side_effect=AssertionError("same name")):
            for target in (2, 3):
                pane.commit_merge([target - 1, target], target)
                self.assertEqual(pane.avatar_parent, target)
                self.assertFalse(pane.avatar_back.isHidden())
                self.assertCountEqual(pane.face_keys, range(target, 4))
                self.assertEqual(pane.chosen_faces(), [target])
                self.assertCountEqual(self.viewer.image_files, self.files[:target])
        QTest.keyClick(pane.face_strip, Qt.Key_Backspace)
        self.assertIsNone(pane.avatar_parent)

    def test_merge_face_groups_keeps_target_and_individual_faces(self):
        from crustel.analysis import avatar_features as av, face_groups as fg
        from crustel.ui.analysis_panes import MergeFacesDialog
        from PySide6.QtCore import QItemSelectionModel
        from PySide6.QtWidgets import QMenu

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        a = av.Detection((5, 5, 80, 80), .92, np.array([1, 0]))
        b = av.Detection((120, 10, 210, 100), .88, np.array([0, 1]))
        model = self.settings.tag_model
        roots = self.settings.image_roots
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: [[a,b], [a], [b]])):
            fg.classify(self.files, self.root, model, roots)
        fg.rename(self.settings, 1, "A")
        fg.rename(self.settings, 2, "B")
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_keys) == 2)
        before = pane.face_groups.faces
        original = {p: [f.id for f in faces] for p, faces in before.items()}
        grid = pane.face_strip
        grid.select(0)
        self.assertTrue(pane.merge_btn.isHidden())
        grid.selectionModel().select(grid.images.index(1), QItemSelectionModel.Select)
        pane.face_count.setValue(2)
        self.assertFalse(pane.merge_btn.isHidden())
        pane.merge_btn.click()
        page = pane.face_pages.currentWidget().findChild(MergeFacesDialog)
        self.assertTrue(page.isVisible())
        QTest.keyClick(page, Qt.Key_Escape)
        self.assertTrue(grid.isVisible())
        self.assertEqual(len(fg.albums(self.settings)), 2)

        def choose_target(dialog):
            self.assertEqual(dialog.targets.count(), 2)
            dialog.targets.setCurrentRow(1)
            return dialog.DialogCode.Accepted

        def decline(dialog):
            self.assertEqual(dialog.text(), t("faces.merge_named", target="B", names="A"))
            self.assertEqual(dialog.defaultButton(), dialog.button(QMessageBox.No))
            return QMessageBox.No

        with patch.object(YesNoDialog, "exec", decline):
            pane.commit_merge([1, 2], 2)
        self.assertEqual(len(fg.albums(self.settings)), 2)
        self.assertIsNone(pane.last_merge)
        with respond_to_page(MergeFacesDialog, choose_target), \
                patch.object(YesNoDialog, "exec", return_value=QMessageBox.Yes):
            grid.context_menu(1, grid.mapToGlobal(grid.rect().center()))
            menu = grid.findChild(QMenu)
            self.assertEqual(menu.actions()[-1].text(), t("faces.merge"))
            menu.hide()
            menu.actions()[-1].trigger()
        self.assertEqual(pane.chosen_faces(), [2])
        self.assertEqual(self.viewer.image_files, self.files[:1])
        self.assertEqual(pane.face_count.value(), 2)
        self.assertFalse(pane.merge_btn.isVisible())
        pane.face_count.setValue(-1)
        self.assertCountEqual(self.viewer.image_files, self.files)
        self.assertEqual(len(self.viewer.image_files), 3)
        self.assertEqual(len(pane.face_labels(self.files[0])), 2)
        self.assertEqual(len(pane.face_groups.covers[2]), 4)
        with patch.object(av, "make_encoder", return_value=(4, lambda *_: [[a,b], [a], [b]])):
            fg.classify(self.files, self.root, model, roots, rebuild=True)
        albums = fg.albums(self.settings)
        self.assertEqual(albums, {2: ("B", self.files)})
        self.assertEqual(original, {p: [f.id for f in faces] for p, faces in albums.faces.items()})

    def test_face_and_category_conditions_can_be_removed(self):
        from crustel.analysis.face_groups import Albums
        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        pane.face_groups = Albums()
        pane.face_groups[1] = ("Mina", self.files[:2])
        pane.display_faces()
        pane.groups = {"nature": {"night": self.files[1:], "sky": self.files[:1]}}
        pane.show_level(())
        pane.face_strip.select(0)
        pane.faces.click()
        pane.choose(pane.categories.images.index(0))
        pane.choose(pane.categories.images.index(0))
        self.assertEqual(self.viewer.image_files, self.files[1:2])
        self.assertEqual(self.viewer.folder, ("nature", "night", "Mina"))
        pane.remove_filter(pane.filters.model().index(0, 0))
        self.assertEqual(self.viewer.image_files, self.files[1:])
        pane.remove_filter(pane.filters.model().index(1, 0))
        self.assertCountEqual(self.viewer.image_files, self.files)
        pane.clear_btn.click()
        self.assertFalse(pane.conditions)
        self.assertEqual(self.viewer.image_files, self.viewer.all_image_files)

    def test_analysis_preferences_survive_restart(self):
        pane = self.win.classifier
        pane.face_order.setCurrentIndex(pane.face_order.findData("name_desc"))
        self.assertTrue(pane.expand_faces.isChecked())
        self.assertTrue(pane.face_strip.isWrapping())
        pane.expand_faces.click()
        pane.category_check.click()
        self.assertTrue(pane.face_check.isChecked())
        pane.faces.click()
        self.viewer.face_toggle.setChecked(False)
        pane.face_minimum.setValue(7)
        pane.hide_sparse.setChecked(True)
        pane = self.restart_window().classifier
        self.assertEqual(pane.face_order.currentData(), "name_desc")
        self.assertFalse(pane.expand_faces.isChecked())
        self.assertFalse(pane.face_strip.isWrapping())
        self.assertEqual(pane.face_minimum.value(), 7)
        self.assertTrue(pane.hide_sparse.isChecked())
        self.assertFalse(self.viewer.face_toggle.isChecked())
        self.assertFalse(pane.faces.isChecked())
        self.assertTrue(pane.face_check.isChecked())
        self.assertFalse(pane.category_check.isChecked())

    def test_combined_analysis_and_rebuild(self):
        pane = self.win.classifier
        pane.face_check.setChecked(True)
        order = []
        def categories(*args, **kwargs):
            order.append(("categories", kwargs.get("no_cache", False)))
            return 0, "", ""
        def faces(settings, report, cancel, *, rebuild):
            order.append(("faces", rebuild))
            return True
        with patch("crustel.ui.analysis_panes.run_classify_process", side_effect=categories), \
                patch("crustel.ui.analysis_panes.run_face_groups", side_effect=faces), \
                patch.object(YesNoDialog, "ask", return_value=QMessageBox.Yes):
            pane.run_btn.click()
            self.wait_for(pane.run_btn.isEnabled)
            pane.rebuild_btn.click()
            self.wait_for(pane.run_btn.isEnabled)
        self.assertEqual(order, [("categories", False), ("faces", False), ("categories", True), ("faces", True)])
        self.assertEqual(pane.result_key, "common.done")

    def test_face_group_worker_and_rename(self):
        from crustel.analysis import avatar_features, face_groups

        pane = self.win.classifier
        self.wait_for(lambda: self.files[0] in pane.locations)
        model = self.settings.tag_model
        with patch.object(avatar_features, "make_encoder") as factory:
            factory.return_value = (4, lambda images, pool: [
                    [] if v is None else [avatar_features.Detection((0, 0, 12, 12), .9, v)] for v in vectors])
            vectors = [np.array(v) for v in ([1, 0], [1, 0], [0, 1])]
            avatar_features.load_avatars(self.files, self.root, model)
        pane.category_check.setChecked(False)
        pane.run_btn.click()
        self.wait_for(lambda: len(pane.face_groups) == 2)
        pane.face_strip.select(0)
        self.assertEqual(self.viewer.image_files, self.files[:2])
        grid = pane.face_strip
        QTest.keyClick(grid, Qt.Key_F2)
        editor = grid.viewport().findChild(QLineEdit)
        self.assertIsNotNone(editor)
        self.assertEqual(editor.text(), "")
        editor.setText("  ミナ  ")
        grid.images.dataChanged.emit(grid.currentIndex(), grid.currentIndex(), [Qt.DecorationRole])
        self.assertEqual(editor.text(), "  ミナ  ")
        QTest.keyClick(editor, Qt.Key_Return)
        self.wait_for(lambda: self.viewer.folder[-1] == "ミナ")
        self.assertEqual(self.viewer.folder[-1], "ミナ")
        pane.faces.click()
        self.assertFalse(pane.faces.isChecked())
        self.assertEqual(pane.keys, ["nature"])
        face_groups.classify(self.files[::-1], self.root, model, self.settings.image_roots)
        pane.faces.click()
        pane.load_faces()
        self.wait_for(lambda: len(pane.face_groups) == 2)
        self.assertEqual(pane.face_title(pane.face_keys[0]), "ミナ")
        pane.face_strip.select(0)
        from PySide6.QtWidgets import QMenu
        grid._menu(grid.visualRect(grid.images.index(0)).center())
        menu = grid.findChild(QMenu)
        self.assertIn(t("faces.person_name"), menu.actions()[0].text())
        self.assertIn(t("faces.avatar_name"), [action.text() for action in menu.actions()])
        menu.hide()
        menu.actions()[0].trigger()
        editor = next(e for e in grid.viewport().findChildren(QLineEdit) if not e.isHidden())
        self.assertEqual(editor.text(), "ミナ")
        editor.setText("discard")
        QTest.keyClick(editor, Qt.Key_Escape)
        self.app.processEvents()
        self.assertEqual(pane.face_title(pane.face_keys[0]), "ミナ")
        # A face reload finishing while the name editor is open must not
        # discard the edit or restore the old name afterwards.
        pane.load_faces()
        QTest.keyClick(grid, Qt.Key_F2)
        editor = next(e for e in grid.viewport().findChildren(QLineEdit) if not e.isHidden())
        self.assertEqual(editor.text(), "ミナ")
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key_Backspace)
        QTest.keyClick(editor, Qt.Key_Return)
        self.wait_for(lambda: grid.images.names[0] == "")
        self.wait_for(lambda: pane.face_load_job is None and not pane.face_reload_pending)
        self.app.processEvents()
        self.assertEqual(grid.images.names[0], "")
        self.assertFalse(face_groups.albums(self.settings)[pane.face_keys[0]][0])

    def test_open_image_category_from_viewer_and_search(self):
        pane = self.win.classifier
        self.wait_for(lambda: self.files[1] in pane.locations)
        self.assertEqual(pane.category_actions(Path("unknown.png")), [])
        self.win.picker.items = [("[95%]", self.files[1])]
        for source, number, module in [(self.viewer, 1, "crustel.ui.ui_panes"),
                                       (self.win.picker, 0, "crustel.ui.analysis_panes")]:
            with patch(module + ".image_menu") as menu:
                source.context(number, None)
                actions = dict(menu.call_args.args[-1])
                actions[t("viewer.ctx_open_category")]()
            self.assertEqual(pane.level, ("nature",))
            self.assertEqual(pane.categories.currentIndex().row(), 0)
            self.assertEqual(self.viewer.folder, ("nature", "sky"))
            self.assertEqual((self.viewer.mode, self.viewer.current_idx), ("grid", 1))
            pane.up.click()

    def test_category_preview_only_over_icon(self):
        grid = self.win.classifier.categories
        delegate = grid.itemDelegate()
        viewport = grid.viewport()
        self.wait_for(lambda: grid.images.rowCount())
        grid.grab()
        self.wait_for(lambda: self.files[0] in grid.images.icons)

        def move(pos):
            self.app.sendEvent(viewport, QMouseEvent(
                QEvent.MouseMove, pos, viewport.mapToGlobal(pos), Qt.NoButton,
                Qt.NoButton, Qt.NoModifier))

        start = self.viewer.snapshot()
        index = grid.images.index(0)
        move(delegate.icon_rect(index).center())
        self.wait_for(delegate.popup.isVisible)
        seen = {delegate.current_path}
        for _ in range(2):
            self.assertTrue(delegate.timer.isActive())
            delegate.timer.start(1)
            self.wait_for(lambda: delegate.current_path not in seen)
            seen.add(delegate.current_path)
        self.assertEqual(seen, set(self.files))
        self.assertEqual(start, self.viewer.snapshot())
        move(grid.visualRect(index).center())
        self.assertFalse(delegate.popup.isVisible())
        self.assertFalse(delegate.timer.isActive())
        for _ in range(2):
            self.win.classifier.choose(grid.images.index(0))
        move(delegate.icon_rect(grid.images.index(0)).center())
        self.wait_for(delegate.popup.isVisible)
        self.assertEqual(self.win.classifier.level, ("nature",))

    def test_viewer_capture_names(self):
        photo = Path("VRChat_2026-04-13_00-35-17.719_3840x2160.png")
        self.assertEqual(thumbnail_caption(photo, "[95%] "), "[95%] 2026/04/13\n00:35:17.719")
        self.assertEqual(thumbnail_caption(Path("VRChat_2026-04-13_00-35-17.png")),
                         "2026/04/13\n00:35:17")
        self.assertEqual(thumbnail_caption(Path("summer_trip.jpg")), "summer_trip.jpg")
        self.assertEqual(self.viewer.status.toolTip(), str(self.files[0]))
        self.assertIn(self.files[0].name, self.viewer.status.text())

    def test_separate_cache_menus(self):
        self.wait_for(lambda: self.viewer.collection.ready and not self.win.cache_busy("results"))
        db = Path(self.settings.db_path())
        model = self.root / "models" / ("models--" + self.settings.tag_model.replace("/", "--")) / "snapshots" / ("b" * 40) / "model.safetensors"
        model.parent.mkdir(parents=True)
        model.write_bytes(b"weights")
        with patch("crustel.ui.launcher.YesNoDialog.ask", return_value=QMessageBox.No) as ask, \
                patch.object(QMessageBox, "information"), patch.object(self.win.classifier, "start") as start:
            self.win.actions_by_key["cache.models"].trigger()
            self.assertTrue(model.exists())
            self.assertIn(str(self.root / "models"), ask.call_args.args[2])
            ask.return_value = QMessageBox.Yes
            self.win.actions_by_key["cache.models"].trigger()
            self.assertFalse(model.exists())
            self.assertTrue(db.exists())
            self.assertTrue(self.viewer._tag_index)
            model.touch()
            self.viewer.semantic_stop = Event()
            self.win.actions_by_key["cache.results"].trigger()
            self.assertTrue(db.exists())
            self.viewer.semantic_stop = None
            self.settings.auto_analyze = True
            self.win.actions_by_key["cache.results"].trigger()
            self.assertTrue(model.exists())
            self.assertFalse(db.exists())
            self.assertFalse(self.viewer._tag_index)
            self.assertFalse(self.win.classifier.locations)
            start.assert_not_called()

    def test_translation_cache_menu(self):
        import sqlite3
        from contextlib import closing
        from crustel.analysis import category_names
        self.wait_for(lambda: self.viewer.collection.ready
                      and not self.win.cache_busy("translation_all"))
        titles = self.root / category_names.DATABASE
        with closing(sqlite3.connect(titles)) as db:
            with db:
                db.execute("CREATE TABLE titles (category TEXT PRIMARY KEY,"
                           " version TEXT, profile TEXT, title TEXT)")
                db.executemany("INSERT INTO titles VALUES (?,?,?,?)", [
                    ('["nature"]', "ja-2:rev", "{}", "自然"),
                    ('["tag", "model", "sky"]', "tag-1:rev", "{}", "空"),
                ])
        self.win.classifier.generated_titles = {("nature",): "自然"}
        self.viewer.tag_names.translations["sky"] = "空"
        self.assertEqual(self.win.translation_menu.title(), t("cache.translations"))
        with patch("crustel.ui.launcher.YesNoDialog.ask", return_value=QMessageBox.No) as ask, \
                patch.object(QMessageBox, "information"), \
                patch.object(self.win.classifier, "schedule_naming") as schedule:
            self.win.actions_by_key["cache.translation_categories"].trigger()
            self.assertIn(str(titles), ask.call_args.args[2])
            self.assertTrue(titles.exists())
            schedule.assert_not_called()
            ask.return_value = QMessageBox.Yes
            self.win.actions_by_key["cache.translation_categories"].trigger()
            self.assertEqual(self.win.classifier.generated_titles, {})
            self.assertEqual(self.viewer.tag_names.translations, {"sky": "空"})
            schedule.assert_called_once()
            with closing(sqlite3.connect(titles)) as db:
                self.assertEqual([v for v, in db.execute("SELECT version FROM titles")],
                                 ["tag-1:rev"])
            self.win.actions_by_key["cache.translation_tags"].trigger()
            self.assertEqual(self.viewer.tag_names.translations, {})
            self.assertTrue(Path(self.settings.db_path()).exists())
            with closing(sqlite3.connect(titles)) as db:
                with db:
                    db.execute("INSERT INTO titles VALUES ('[\"nature\"]', 'ja-2:rev', '{}', '自然')")
            self.win.actions_by_key["cache.translation_all"].trigger()
            self.assertFalse(titles.exists())
            self.assertTrue(Path(self.settings.db_path()).exists())

    def test_model_choices_round_trip(self):
        from crustel.core.config_manager import load_settings, save_settings
        from crustel.core.app_logic import _build_child_env
        dialog = SettingsDialog(self.win, self.settings)
        self.assertEqual(dialog.values().face_encoder, self.settings.tag_model)
        dialog.detector.setCurrentIndex(1)
        dialog.face_model.setCurrentIndex(2)
        dialog.semantic_model.setCurrentIndex(1)
        self.assertEqual(dialog.translation_model.currentIndex(), 0)
        dialog.translation_model.setCurrentIndex(1)
        selected = dialog.values()
        self.assertEqual(selected.tag_model, self.settings.tag_model)
        self.assertEqual(selected.face_encoder, TAG_MODELS[1])
        self.assertIn("1.4_n", selected.face_detector)
        self.assertTrue(selected.semantic_model.endswith("384"))
        self.assertEqual(selected.translation_model, "Qwen/Qwen3-0.6B")
        path = self.root / "model-settings.json"
        save_settings(selected, path)
        self.assertEqual(load_settings(path), selected)
        env = _build_child_env(selected)
        self.assertEqual(env["CRUSTEL_FACE_MODEL"], selected.face_encoder)
        self.assertEqual(env["CRUSTEL_FACE_DETECTOR"], selected.face_detector)

    def test_face_sentence_search(self):
        from crustel.analysis.face_groups import Albums
        view, pane = self.viewer, self.win.classifier
        self.wait_for(lambda: pane.face_load_job is None)
        pane.face_groups = Albums()
        pane.face_groups.update({1: ("ミナ", self.files[:2]), 2: ("ユイ", self.files[1:])})
        pane.hide_sparse.setChecked(True)
        pane.display_faces()
        view.semantic_mode.click()

        def submit(query):
            view.tag_input.setText(query)
            QTest.keyClick(view.tag_input, Qt.Key_Return)
            self.wait_for(lambda: view.semantic_stop is None)

        with patch("crustel.analysis.semantic.search", return_value=[("[1]", self.files[1])]) as search:
            submit("ミナ")
            self.assertEqual(view.image_files, self.files[:2])
            submit("ミナとユイ")
            self.assertEqual(view.image_files, self.files[1:2])
            submit("#99")
            self.assertTrue(view.tag_feedback.isVisible())
            search.assert_not_called()
            submit("ミナが海にいる")
            search.assert_called_once()
            self.assertEqual(search.call_args.args[:2], ("海にいる", self.files[:2]))
            self.assertEqual(view.crumb.text(), "ミナ")
            self.assertEqual(view.image_files, self.files[1:2])

    def test_sentence_search(self):
        view = self.viewer
        view.semantic_mode.click()
        self.assertIsNone(view.tag_input.completer())
        query = "夕暮れの街で手を振っている二人"
        view.tag_input.setText(query)
        with patch("crustel.analysis.semantic.search", return_value=[("[1]", self.files[2])]) as search:
            QTest.keyClick(view.tag_input, Qt.Key_Return)
            self.wait_for(lambda: view.semantic_stop is None)
            self.assertEqual(search.call_args.args[0], query)
            self.assertEqual(search.call_args.kwargs["model"], self.settings.semantic_model)
            self.assertEqual(view.image_files, self.files[2:])
        view.semantic_mode.click()
        self.assertIs(view.tag_input.completer(), view.tag_candidates)
        self.assertIn(t("worker.elapsed"), view.log.toPlainText())
        self.assertTrue(view.log_btn.isVisible())
        self.assertTrue(view.semantic_status.isHidden())

    def test_tag_translation_and_original_ids(self):
        set_language("ja")
        view = self.viewer
        view.refresh_language()
        self.namer.translate_tags.side_effect = lambda names: ["星の海"] * len(names)
        view.set_tag_index({self.files[0].absolute(): {"custom_stars": .9, "sky": .8}})
        view.translate_tags.click()
        self.assertIn("空 (sky)", view.tags.toPlainText())
        self.wait_for(lambda: "星の海 (custom_stars)" in view.tags.toPlainText())
        view.search_tag("星の海")
        self.assertEqual(view._result_tags, ("custom_stars",))
        self.assertEqual(view.image_files, self.files[:1])
        view.translate_tags.click()
        self.assertNotIn("星の海", view.tags.toPlainText())
        self.assertIn("custom_stars", view.tags.toPlainText())

    def test_japanese_tag_search_and_live_completion(self):
        view = self.viewer
        view.tag_input.setText("月")
        QTest.keyClick(view.tag_input, Qt.Key_Return)
        self.assertEqual(view._result_tags, ("moon",))
        self.assertEqual(view.image_files, self.files[::2])
        view.add_tags({self.files[2]: {"night_sky": .97, "blue_hair": .86, "cat_ears": .81}})
        view.tag_input.clear_all()
        view.tag_input.setText("空")
        view.tag_button.click()
        self.assertEqual(view._result_tags, ("sky",))
        self.assertEqual(view.image_files, self.files[:2])
        for query, expected in (("ねこみみ", "cat_ears"), ("ネコミミ", "cat_ears"),
                                ("青髪", "blue_hair"), ("夜空", "night_sky")):
            with self.subTest(query=query):
                view.search_tag(query)
                self.assertEqual(view._result_tags, (expected,))
                self.assertEqual(view.image_files, self.files[2:])
        view.tag_candidates.setCompletionPrefix("空")
        model = view.tag_candidates.completionModel()
        self.assertEqual(model.rowCount(), 2)
        label = next(model.index(i, 0).data() for i in range(2) if "夜空" in model.index(i, 0).data())
        view.tag_input.clear_all()
        view.tag_candidates.activated[str].emit(label)
        self.assertEqual(view._result_tags, ("night_sky",))
        view.set_tag_index({self.files[0]: {"custom_tag": .9}})
        view.search_tag("custom_tag")
        self.assertEqual(view._result_tags, ("custom_tag",))
        view.search_tag("青髪")
        self.assertTrue(view.tag_feedback.isVisible())

    def test_tag_completion_clears_text_after_refocus(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QFocusEvent

        view = self.viewer
        view.search_tag("sky")

        for event in (QEvent.FocusOut, QEvent.FocusIn):
            self.app.sendEvent(view.tag_input, QFocusEvent(event))
        view.tag_candidates.activated[str].emit("moon")
        self.app.processEvents()
        self.assertEqual(view.tag_input.tags, ("sky", "moon"))
        self.assertEqual(view.tag_input.text(), "")
        view.tag_candidates.activated[str].emit("sky")
        view.tag_input.selectAll()
        QTest.keyClicks(view.tag_input, "next")
        self.app.processEvents()
        self.assertEqual(view.tag_input.text(), "next")

    def test_tag_exclusion(self):
        view = self.viewer
        view.search_tag("sky")
        moon = next(i for i, (name, _) in enumerate(view._visible_tags) if name == "moon")
        view._open_tag(moon, exclude=True)
        self.assertEqual(view.tag_input.tags, ("sky", "-moon"))
        self.assertEqual(view.image_files, self.files[1:2])
        view.search_tag("-moon")
        self.assertEqual(view.image_files, self.files[1:2])
        self.assertFalse(view._search_result_badges[self.files[1]].strip())
        view.tag_input.clear_all()
        view.tag_input.setFocus()
        QTest.keyClicks(view.tag_input, "sky -moo")
        popup = view.tag_candidates.popup()
        QTest.keyClick(popup, Qt.Key_Down)
        QTest.keyClick(popup, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(view.tag_input.text(), "")
        self.assertEqual(view._result_tags, ("sky", "-moon"))
        self.assertEqual(view.image_files, self.files[1:2])

    def test_tag_chips_edit_history_and_empty_results(self):
        from PySide6.QtWidgets import QPushButton

        view = self.viewer
        field = view.tag_input
        for tag in ("sky", "moon"):
            field.setText(tag)
            QTest.keyClick(field, Qt.Key_Return)
            self.assertEqual(field.text(), "")
        self.assertEqual(field.tags, ("sky", "moon"))
        self.assertEqual(view.image_files, self.files[:1])
        field.strip.widget().findChildren(QPushButton)[2].click()
        self.assertEqual(field.tags, ("sky", "-moon"))
        self.assertEqual(view.image_files, self.files[1:2])
        field.strip.widget().findChildren(QPushButton)[1].click()
        self.assertEqual(field.tags, ("-moon",))
        view.navigate_back()
        self.assertEqual(field.tags, ("sky", "-moon"))
        view.navigate_forward()
        self.assertEqual(field.tags, ("-moon",))
        field.setText("-sky")
        view.tag_button.click()
        self.assertEqual(view.image_files, [])
        self.assertEqual(field.tags, ("-moon", "-sky"))
        self.assertTrue(view.tag_feedback.isVisible())
        QTest.keyClick(field, Qt.Key_Backspace)
        self.assertEqual(field.tags, ("-moon",))
        self.assertEqual(view.image_files, self.files[1:2])
        view.navigate_back()
        self.assertEqual(field.tags, ("-moon", "-sky"))
        view.semantic_mode.click()
        self.assertFalse(field.strip.isVisible())
        view.semantic_mode.click()
        self.assertEqual(field.tags, ("-moon", "-sky"))
        field.clear_tags.click()
        self.assertEqual(field.tags, ())
        self.assertEqual(view.image_files, self.files)

    def test_tag_keyword_search(self):
        view = self.viewer
        view.tag_input.setText("OO")
        QTest.keyClick(view.tag_input, Qt.Key_Return)
        self.assertEqual(view._result_tags, ("moon",))
        self.assertEqual(view.image_files, self.files[::2])
        view.tag_input.setText("missing")
        view.tag_button.click()
        self.assertTrue(view.tag_feedback.text())
        view.tag_input.clear_all()
        view.tag_input.setText("sky")
        view.tag_button.click()
        self.assertEqual(view.image_files, self.files[:2])

    def test_toggle_tags_preserves_grid_and_tag_scroll(self):
        view = self.viewer
        paths = [self.root / f"scroll-{i}.png" for i in range(500)]
        view._tag_index[paths[0]] = {f"long_tag_{i}": .8 for i in range(100)}
        view.go("grid", paths)
        self.wait_for_grid_layout(view.grid)
        view.tag_more.click()
        self.app.processEvents()
        self.wait_for_grid_layout(view.grid)
        grid = view.grid.verticalScrollBar()
        tags = view.tags.verticalScrollBar()
        grid.setValue(4201)
        tags.setValue(65)
        self.assertEqual(tags.value(), 65)
        for expanded in (False, True):
            view.tag_more.click()
            self.app.processEvents()
            self.wait_for_grid_layout(view.grid)
            self.assertEqual(grid.value(), 4201)
            self.assertEqual(tags.value(), 65 if expanded else 0)
        view.tag_more.click()
        self.app.processEvents()
        self.wait_for_grid_layout(view.grid)
        view._tag_index[paths[1]] = view._tag_index[paths[0]]
        view.grid.select(1)
        view.tag_more.click()
        self.app.processEvents()
        self.assertEqual(tags.value(), 0)

    def test_tags_expand_only_when_needed(self):
        view = self.viewer
        self.wait_for(lambda: view._visible_tags)
        path = view.image_files[view.current_idx].absolute()
        view._tag_index[path] = {f"long_tag_{i}": .8 for i in range(16)}
        view.refresh_tags()
        self.app.processEvents()
        self.assertTrue(view.tag_more.isVisible())
        line = view.tags.height()
        self.assertLess(line, 40)
        view.tag_more.click()
        self.app.processEvents()
        self.assertGreater(view.tags.height(), line)
        self.assertIn("long_tag_15", view.tags.toPlainText())
        self.assertEqual(view.tag_more.text(), "▴  " + t("viewer.collapse_tags"))
        view.tag_more.click()
        self.assertEqual(view.tags.height(), line)
        self.assertEqual(view.tag_more.text(), "▾  " + t("viewer.expand_tags"))
        view._tag_index[path] = {"sky": .9}
        view.refresh_tags()
        self.app.processEvents()
        self.assertTrue(view.tag_more.isHidden())

    def test_compact_viewer_toolbar_and_metadata_popup(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.setFixedWidth(480)
        self.app.processEvents()
        controls = [view.back_btn, view.next_btn, view.combo, view.semantic_mode, view.tag_input,
                    view.tag_button, view.date_btn, view.toggle]
        for left, right in zip(controls, controls[1:]):
            self.assertLess(left.geometry().right(), right.geometry().left())
            self.assertEqual(left.geometry().center().y(), right.geometry().center().y())
        self.assertGreater(view.tag_input.width(), 80)
        self.assertEqual(view.tag_button.accessibleName(), t("viewer.tag_search"))
        self.assertEqual(view.toggle.symbol, "view")
        before = view.grid.geometry()
        view.meta_btn.click()
        self.wait_for(lambda: view.callbacks)
        self.assertTrue(view.metadata_popup.isVisible())
        self.assertEqual(view.metadata_popup.windowType(), Qt.Popup)
        self.assertEqual(view.grid.geometry(), before)
        view.metadata_popup.hide()
        view.toggle.click()
        self.assertEqual(view.toggle.symbol, "grid")
        self.assertEqual(view.mode, "single")
        view.toggle.click()
        self.assertEqual(view.mode, "grid")

    def test_viewer_tags_history_metadata_and_single_image(self):
        view = self.viewer
        self.wait_for(lambda: len(view.grid.images.icons) == 3)
        self.assertTrue(all(not icon.isNull() for icon in view.grid.images.icons.values()))
        view._open_tag(0)
        self.assertEqual(view.image_files, self.files[:2])
        view._open_tag(1, combine=True)
        self.assertEqual(view.image_files, self.files[:1])
        self.assertEqual(view.tags.toPlainText().count("✓"), 2)
        self.assertEqual(view.tag_label.text(), t("viewer.tags"))
        self.assertTrue(view.tag_help.isVisible())
        self.assertEqual(view.tag_help.body.text(), t("viewer.tag_and"))
        self.assertEqual(view.crumb_count.text(), "1")
        self.assertEqual(view.category_label.x(), view.tags.x())
        view.navigate_back()
        self.assertEqual(view._result_tags, ("sky",))
        view.navigate_forward()
        self.assertEqual(view._result_tags, ("sky", "moon"))
        view.meta_btn.click()
        self.wait_for(lambda: view.callbacks)
        self.assertIn("wrld_", view.metadata.toPlainText())
        view.switch_mode()
        self.wait_for(lambda: view.photo.scene().items())
        self.assertEqual(view.mode, "single")
        view.switch_mode()
        self.assertEqual(view.mode, "grid")

    def test_required_screenshot_folder_step(self):
        guide = self.win.tutorial
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        self.settings.img_dir = str(self.root / "missing")
        guide.show()
        self.assertIn('href="folders"', guide.body.text())
        self.assertFalse(guide.confirm.isEnabled())
        self.assertFalse(guide.next.isVisible())
        guide.settings_saved()
        self.assertEqual(guide.index, 0)
        self.settings.img_dir = str(self.root)
        guide.settings_saved()
        self.assertEqual(guide.index, 0)
        self.assertTrue(guide.confirm.isEnabled())
        guide.confirm.click()
        self.assertEqual(guide.index, 1)
        self.assertTrue(guide.next.isVisible())
        guide.previous.click()
        self.assertIn(str(self.root), guide.folder_status.text())
        guide.confirm.click()
        self.assertEqual(guide.index, 1)
        guide.close()

    def test_log_controls_toggle_at_both_edges(self):
        for pane in (self.viewer, self.win.classifier, self.win.picker):
            toggle = pane.log_btn
            self.assertEqual(toggle.objectName(), "logDisclosure")
            self.assertEqual(toggle.text(), "▶ " + t("common.log"))
            self.assertEqual(toggle.accessibleName(), t("tutorial.analysis.show_log"))
            point = toggle.rect().center()
            point.setX(4)
            QTest.mouseClick(toggle, Qt.LeftButton, pos=point)
            self.assertTrue(pane.log.isVisible())
            self.assertEqual(toggle.width(), pane.log.width())
            self.assertLess(toggle.geometry().bottom(), pane.log.geometry().top())
            self.assertEqual(toggle.text(), "▼ " + t("common.log"))
            self.assertEqual(toggle.accessibleName(), t("tutorial.analysis.hide_log"))
            point.setX(toggle.width() - 5)
            QTest.mouseClick(toggle, Qt.LeftButton, pos=point)
            self.assertFalse(pane.log.isVisible())

    def test_context_help_keyboard_and_detached_panel(self):
        pane = self.win.classifier
        self.app.setActiveWindow(self.win)
        for control, help_button in ((self.viewer.tag_input, self.viewer.tag_help),
                                     (self.viewer.grid, self.viewer.manual),
                                     (self.win.picker.settings_btn, self.win.picker.manual),
                                     (pane.analysis_settings, pane.manual)):
            control.setFocus()
            QTest.keyClick(control, Qt.Key_F1)
            self.assertTrue(help_button.popup.isVisible(), help_button.topic)
            QTest.keyClick(help_button.close_button, Qt.Key_Escape)
            self.assertFalse(help_button.popup.isVisible())
        pane.window_btn.click()
        self.app.setActiveWindow(pane)
        pane.analysis_settings.setFocus()
        QTest.keyClick(pane.analysis_settings, Qt.Key_F1)
        self.assertTrue(pane.manual.popup.isVisible())
        pane.manual.close_button.click()
        pane.window_btn.click()

    def test_online_manual_language_and_pane_links(self):
        actions = self.win.actions_by_key
        self.assertEqual(actions["menu.quick_help"].shortcut().toString(), "F1")
        self.assertEqual(actions["menu.tutorial"].shortcut().toString(), "Shift+F1")
        base = "https://takayundev.github.io/Crustel/"
        with patch("crustel.ui.qt_support.QDesktopServices.openUrl", return_value=True) as opened:
            for lang, prefix in (("ja", ""), ("en", "en/"), ("fr", "en/")):
                set_language(lang)
                self.viewer.tag_help.click()
                self.viewer.tag_help.link.click()
                self.assertEqual(opened.call_args.args[0].fragment(), "タグを組み合わせる" if lang == "ja" else "combine-tags")
                actions["menu.manual"].trigger()
                self.assertEqual(opened.call_args.args[0].toString(), base + prefix)
                for pane, topic in ((self.viewer, "viewer"), (self.win.picker, "similar"),
                                    (self.win.classifier, "analysis")):
                    calls = opened.call_count
                    pane.manual.click()
                    self.assertTrue(pane.manual.popup.isVisible())
                    self.assertEqual(opened.call_count, calls)
                    pane.manual.link.click()
                    self.assertFalse(pane.manual.popup.isVisible())
                    self.assertEqual(opened.call_args.args[0].toString(), base + prefix + topic + "/")

    def test_tutorial_inline_folder_controls(self):
        guide = self.win.tutorial
        guide.show()
        self.assertTrue(guide.folder_panel.isVisible())
        self.assertFalse(guide.preview.isVisible())
        self.assertIs(guide.coach.target, guide.confirm)
        self.assertTrue(guide.coach.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertFalse(guide.coach.isVisible())
        guide.coach.advance()
        self.assertEqual(guide.coach.stage, 1)
        guide.coach.advance()
        self.assertEqual(guide.coach.stage, 2)
        guide.hint_button.click()
        self.assertTrue(guide.coach.isVisible())
        self.assertEqual(guide.coach.stage, 3)
        self.assertEqual(guide.coach.geometry(), guide.rect())
        guide.remove_btn.click()
        self.assertIs(guide.coach.target, guide.save_btn)
        self.assertIsNot(guide.coach.target, guide.confirm)
        self.assertFalse(guide.confirm.isEnabled())
        guide.cancel_btn.click()
        self.assertEqual(guide.folders.count(), 1)
        with patch("crustel.ui.launcher.save_settings") as save:
            guide.remove_btn.click()
            guide.save_btn.click()
            self.assertFalse(self.win.settings.image_roots)
            self.app.processEvents()
            self.assertTrue(guide.empty_folder.isVisible())
            self.assertIs(guide.coach.target, guide.add_btn)
            self.assertIsNot(guide.coach.target, guide.save_btn)
            self.assertFalse(guide.change_btn.isVisible())
            self.assertFalse(guide.remove_btn.isVisible())
            self.assertEqual(guide.empty_folder.y(), guide.add_btn.y())
            self.assertEqual(guide.empty_folder.height(), guide.add_btn.height())
            self.assertTrue(guide.add_btn.property("primary"))
            self.assertTrue(guide.save_btn.property("primary"))
            with patch("crustel.ui.folder_controls.QFileDialog.getExistingDirectory", return_value=str(self.root)):
                guide.empty_folder.click()
            self.assertIs(guide.coach.target, guide.save_btn)
            self.assertIsNot(guide.coach.target, guide.add_btn)
            guide.save_btn.click()
            self.assertEqual(save.call_count, 2)
            self.assertEqual(self.win.settings.image_roots, (self.root,))
        self.wait_for(guide.sample_button.isEnabled)
        guide.confirm.click()
        self.assertEqual(STEPS[guide.index], "samples")
        self.assertIs(guide.coach.target, guide.sample_button)
        self.assertIsNot(guide.coach.target, guide.confirm)
        self.assertTrue(guide.preview.isVisible())
        self.assertFalse(guide.folder_panel.isVisible())
        self.assertIn(t("tutorial.samples"), guide.body.text())
        guide.next.click()
        self.assertTrue(guide.skip_note.isVisible())
        self.assertLess(guide.previous.x(), guide.next.x())
        guide.skip_note.linkActivated.emit("samples")
        self.assertEqual(STEPS[guide.index], "samples")
        self.assertFalse(guide.skip_note.isVisible())
        guide.close()

    def test_tutorial_uses_library_samples_only_while_open(self):
        guide = self.win.tutorial
        guide.show()
        self.wait_for(lambda: len(guide.preview.samples) == len(self.files))
        self.assertCountEqual([photo.path for photo in guide.preview.samples], self.files)
        for index in range(len(STEPS)):
            guide.go(index)
            self.assertFalse(guide.preview.grab().isNull())
        guide.close()
        self.assertFalse(guide.preview.samples)
        self.viewer.images_loaded.emit()
        self.assertIsNone(guide.sample_job)

    def test_tutorial_progress_uses_space_before_progress_bar(self):
        set_language("ja")
        guide = self.win.tutorial
        guide.show()
        self.wait_for(lambda: bool(guide.preview.samples))
        guide.go(STEPS.index("samples"))
        guide.sample_pending = ["faces"]
        guide.sample_cancel = Event()
        guide.sample_count = 4
        guide.refresh_sample_header()
        self.app.processEvents()
        status = guide.sample_status
        self.assertIn("4枚を解析中", status.text())
        self.assertGreaterEqual(status.width(), status.fontMetrics().horizontalAdvance(status.text()))
        self.assertLess(status.geometry().right(), guide.sample_progress.x())
        guide.close()

    def test_tutorial_analyzes_only_missing_samples(self):
        from crustel.analysis.face_groups import Albums
        guide = self.win.tutorial
        self.win.actions_by_key["menu.tutorial"].trigger()
        self.wait_for(lambda: guide.preview.samples and self.win.classifier.face_load_job is None)
        first, second, third = self.files
        self.viewer._tag_index.pop(first)
        albums = Albums()
        albums.faces[second] = []  # Previously analyzed, zero detections
        self.win.classifier.face_groups = albums
        with patch("crustel.ui.tutorial.run_tutorial_samples",
                   side_effect=lambda settings, kind, paths, cancel:
                   {p: {"sky": .9} if kind == "tags" else [[10, 10, 50, 50]] for p in paths}) as run:
            self.assertEqual(guide.index, 0)
            self.assertFalse(guide.sample_button.isVisible())
            self.assertFalse(guide.sample_pending)
            run.assert_not_called()
            guide.confirm.click()
            self.assertEqual(guide.index, 1)
            self.assertTrue(guide.sample_button.isVisible())
            self.assertTrue(guide.privacy.isVisible())
            self.assertLess(guide.sample_actions.geometry().bottom(), guide.preview.y())
            self.assertGreater(guide.privacy.y(), guide.preview.geometry().bottom())
            self.assertEqual(guide.sample_status.text(), t("tutorial.samples.count", count=3))
            guide.sample_button.click()
            self.assertTrue(guide.sample_progress.isVisible())
            guide.go(STEPS.index("tags"))
            self.wait_for(lambda: not guide.sample_pending)
            self.assertFalse(guide.sample_button.isVisible())
            self.assertFalse(guide.skip_note.isVisible())
            self.assertIn(first, guide.preview.results["tags"])
            self.assertFalse(guide.coach.isVisible())
            guide.go(STEPS.index("samples"))
            self.assertIsNone(guide.coach.target)
            self.assertFalse(guide.sample_button.isVisible())
            self.assertFalse(guide.sample_progress.isVisible())
            self.assertIn(t("tutorial.samples.summary", tags=2, faces=2), guide.sample_status.text())
            self.assertIn("%", guide.body.text())
            self.assertEqual(run.call_args_list[0].args[1:3], ("tags", [first]))
            self.assertNotIn(first, self.viewer._tag_index)
            guide.go(STEPS.index("faces"))
            self.wait_for(lambda: first in guide.preview.results["faces"])
            self.assertCountEqual(run.call_args.args[2], [first, third])
            self.assertFalse(guide.preview.grab().isNull())
            self.assertEqual(albums.faces, {second: []})
            guide.go(STEPS.index("tags"))
            self.assertFalse(guide.sample_button.isEnabled())
            self.assertIsNone(guide.sample_cancel)
            self.assertEqual(run.call_count, 2)
        guide.close()
        self.assertEqual(guide.preview.results, {"tags": {}, "faces": {}})

    def test_tutorial_photo_examples(self):
        from crustel.analysis.face_groups import Albums, Face
        set_language("ja")
        guide = self.win.tutorial
        guide.show()
        self.wait_for(lambda: guide.preview.samples and self.win.classifier.face_load_job is None)
        photo = guide.preview.samples[0].path
        albums = Albums()
        albums[5] = ("ミナ", self.files)
        albums.faces[photo] = [Face(1, 1, (10, 10, 45, 50), .9, 5)]
        self.win.classifier.face_groups = albums
        self.viewer._tag_index = {photo: {"sky": .92, "cloud": .85}}
        guide.confirm.click()
        self.assertIn(t("tutorial.samples"), guide.body.text())
        with patch("crustel.ui.tutorial.run_tutorial_samples",
                   side_effect=lambda settings, kind, paths, cancel: {p: {} for p in paths}):
            guide.sample_button.click()
            self.wait_for(lambda: guide.samples_done)
        self.assertIsNone(guide.coach.target)
        self.assertIn("sky 92%（空）", guide.body.text())
        guide.go(STEPS.index("semantic"))
        self.assertIn("ミナ 空と雲", guide.preview.example)
        self.assertIn(guide.preview.example, guide.body.text())
        guide.go(STEPS.index("face_click"))
        guide.preview.grab()
        rect, group = guide.preview.face_target
        self.assertEqual(group, 5)
        QTest.mouseClick(guide.preview, Qt.LeftButton, pos=rect.center().toPoint())
        self.assertEqual(guide.preview.selected_face, 5)
        self.viewer._tag_index.clear()
        guide.go(STEPS.index("semantic"))
        self.assertFalse(guide.preview.example)
        self.assertEqual(guide.body.text(), t("tutorial.samples.empty"))
        guide.close()

    def test_hands_on_tutorial(self):
        from datetime import date
        guide = self.win.tutorial
        guide.show()
        self.wait_for(guide.sample_button.isEnabled)
        practice = guide.preview.practice
        a, b, c = guide.preview.samples
        self.viewer._tag_index = {a.path: {"sky": .9}, b.path: {"moon": .8}, c.path: {"sky": .6}}
        a.info = (date(2025, 1, 1), "one", "Beach")
        b.info = (date(2025, 2, 2), "two", "Lake")
        c.info = (date(2025, 1, 1), "one", "Beach")
        guide.go(STEPS.index("tags"))
        practice.tag_buttons["sky"].click()
        self.assertEqual(practice.order, [0, 2])
        practice.tag_buttons["moon"].click()
        self.assertFalse(practice.order)
        guide.go(STEPS.index("dates"))
        practice.cards[0].click()
        self.assertEqual(practice.order, [0, 2])
        guide.go(STEPS.index("metadata"))
        practice.rotate(90)
        self.assertEqual(practice.cards[0].image.width(), a.image.height())
        guide.go(STEPS.index("world"))
        practice.cards[0].click()
        self.assertEqual(practice.order, [0, 2])
        guide.go(STEPS.index("similar"))
        practice.cards[2].click()
        self.assertEqual(practice.order[0], 2)
        guide.preview.results["faces"][a.path] = [(20, 10, 60, 50)]
        guide.go(STEPS.index("faces"))
        practice.name.setText("ミナ")
        QTest.keyClick(practice.name, Qt.Key_Return)
        guide.go(STEPS.index("semantic"))
        practice.query.setText("ミナ")
        practice.submit.click()
        self.assertEqual(practice.order, [0])
        with patch("crustel.ui.tutorial_practice.rank_scene", return_value=[2, 0, 1]):
            practice.query.setText("海")
            practice.submit.click()
            self.wait_for(lambda: practice.stop is None)
            self.assertEqual(practice.order, [2, 0, 1])
        guide.go(STEPS.index("cache"))
        with patch("crustel.ui.tutorial_practice.cache_summary", return_value=(3, 1048576)):
            practice.controls.itemAt(0).widget().click()
            self.wait_for(lambda: practice.stop is None)
            self.assertIn("1.0 MiB", practice.status.text())
        guide.close()
        self.assertFalse(guide.preview.names)
        self.assertIn("tags", guide.completed)
        self.assertEqual(guide.store.value("tutorial/page"), "cache")
        guide.show()
        guide.contents.click()
        menu = self.app.activePopupWidget()
        self.assertIn(t("tutorial.resume"), menu.actions()[0].text())
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual(STEPS[guide.index], "cache")
        self.assertFalse(guide.coach.delay.isActive())
        guide.close()

    def test_tutorial_log_tracks_classification_across_steps(self):
        guide = self.win.tutorial
        pane = self.win.classifier
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        self.assertFalse(guide.log_toggle.isVisible())
        guide.go(STEPS.index("analysis"))
        pane.on_line("準備中", 1)
        guide.log_toggle.click()
        self.assertTrue(guide.log.isVisible())
        self.assertTrue(guide.log.isReadOnly())
        self.assertFalse(guide.preview.isVisible())
        self.assertRegex(guide.log.toPlainText(), r"^\d{2}:\d{2}:\d{2}   準備中$")
        for n in range(60):
            pane.on_line(f"画像 {n}", 2)
        self.app.processEvents()
        bar = guide.log.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        guide.previous.click()
        self.assertTrue(guide.preview.isVisible())
        self.assertFalse(guide.log.isVisible())
        pane.failed("分類エラー")
        guide.next.click()
        self.assertIn("分類エラー", guide.log.toPlainText())
        guide.log_toggle.click()
        self.assertTrue(guide.options.isVisible())
        self.assertIn(t("preset.avatar"), guide.face_check.accessibleDescription())
        self.assertIn(t("picker.title"), guide.face_check.accessibleDescription())
        self.assertFalse(guide.log.isVisible())
        self.assertTrue(pane.log.isVisible())
        pane.log.clear()
        self.assertEqual(guide.log.toPlainText(), "")
        guide.close()

    def test_tutorial_blocks_main_window_but_owns_settings_dialog(self):
        guide = self.win.tutorial
        guide.show()
        self.assertIs(self.app.activeModalWidget(), guide)
        opened = []

        def close_settings():
            dialog = self.app.activeModalWidget()
            opened.append(dialog)
            dialog.reject()

        QTimer.singleShot(0, close_settings)
        guide.body.linkActivated.emit("folders")
        self.assertIsInstance(opened[0], SettingsDialog)
        self.assertIs(opened[0].parent(), guide)
        self.assertIs(self.app.activeModalWidget(), guide)
        guide.close()
        self.assertIsNone(self.app.activeModalWidget())

    def test_tutorial_analysis_defaults_and_skip(self):
        guide = self.win.tutorial
        pane = self.win.classifier
        guide.show()
        guide.go(STEPS.index("analysis"))
        self.assertTrue(guide.options.isVisible())
        self.assertTrue(guide.category_check.isChecked())
        self.assertTrue(guide.face_check.isChecked())
        self.wait_for(lambda: bool(guide.preview.samples))
        photo = guide.preview.samples[0]
        guide.preview.results["faces"][photo.path] = [[10, 10, 50, 50]]
        guide.refresh_examples()
        self.app.processEvents()
        left, right = guide.category_check, guide.face_check
        self.assertEqual(left.y(), right.y())
        self.assertEqual(left.height(), right.height())
        self.assertLessEqual(abs(left.width() - right.width()), 1)
        self.assertEqual(left.title.y(), right.title.y())
        self.assertEqual(left.strip.y(), right.strip.y())
        self.assertEqual(left.description.y(), right.description.y())
        for check in (guide.category_check, guide.face_check):
            self.assertFalse(check.photos[0].pixmap().isNull())
        QTest.mouseClick(guide.face_check, Qt.LeftButton, pos=guide.face_check.description.geometry().center())
        self.assertFalse(pane.face_check.isChecked())
        pane.face_check.click()
        self.assertTrue(guide.face_check.isChecked())
        guide.face_check.click()
        guide.next.click()
        pane = self.restart_window().classifier
        self.assertTrue(pane.category_check.isChecked())
        self.assertFalse(pane.face_check.isChecked())

    def test_optional_tutorial_classification(self):
        guide = self.win.tutorial
        pane = self.win.classifier
        pane.face_check.setChecked(False)
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        guide.go(STEPS.index("analysis"))
        self.assertTrue(guide.run.isVisible())
        with patch("crustel.ui.analysis_panes.run_classify_process", return_value=(0, "", "")) as run:
            self.assertEqual(STEPS[-1], "analysis")
            self.assertFalse(guide.sample_button.isVisible())
            guide.previous.click()
            run.assert_not_called()
            guide.next.click()
            guide.run.click()
            self.assertFalse(guide.run.isEnabled())
            self.assertFalse(pane.run_btn.isEnabled())
            guide.run.click()
            guide.refresh_language()
            self.assertFalse(guide.previous.isEnabled())
            self.assertFalse(guide.next.isEnabled())
            self.assertTrue(guide.navigation_locked())
            QTest.keyClick(guide, Qt.Key_Escape)
            self.assertFalse(guide.close())
            self.assertTrue(guide.isVisible())
            guide.previous.click()
            guide.next.click()
            guide.go(2)
            self.assertEqual(guide.index, STEPS.index("analysis"))
            self.assertTrue(guide.log.isVisible())
            guide.log_toggle.click()
            self.assertFalse(guide.log.isVisible())
            guide.log_toggle.click()
            self.assertTrue(guide.log.isVisible())
            self.wait_for(pane.run_btn.isEnabled)
            run.assert_called_once()
            self.assertFalse(run.call_args.args[2])
            self.assertTrue(guide.analysis_status.isVisible())
            self.assertTrue(guide.run.isEnabled())
            self.assertTrue(guide.previous.isEnabled())
            self.assertFalse(guide.navigation_locked())
            guide.next.click()
            self.assertFalse(guide.isVisible())
        guide.close()

    def test_cancel_classification_from_tutorial_and_restart(self):
        guide = self.win.tutorial
        pane = self.win.classifier
        pane.face_check.setChecked(False)
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        guide.go(STEPS.index("analysis"))
        db = Path(self.settings.db_path())
        previous = db.read_bytes()
        worker = [sys.executable, "-u", "-c", "import time; print('ready'); time.sleep(30)"]
        with patch("crustel.core.app_logic._get_worker_command", return_value=worker):
            guide.run.click()
            self.wait_for(lambda: "ready" in pane.log.toPlainText())
            self.assertTrue(guide.stop.isVisible())
            guide.stop.click()
            self.assertFalse(guide.stop.isEnabled())
            self.assertTrue(guide.navigation_locked())
            self.wait_for(guide.next.isEnabled)
        self.assertEqual(db.read_bytes(), previous)
        self.assertEqual(pane.result_key, "classifier.stopped")
        self.assertTrue(guide.next.isEnabled())
        self.assertFalse(guide.stop.isVisible())
        with patch("crustel.ui.analysis_panes.run_classify_process", return_value=(0, "", "")):
            guide.run.click()
            self.assertFalse(pane.cancel_event.is_set())
            self.wait_for(guide.run.isEnabled)
            self.assertEqual(pane.result_key, "common.done")
        guide.close()

    def test_rebuild_requires_confirmation_and_skips_cache_once(self):
        pane = self.win.classifier
        with patch("crustel.ui.analysis_panes.run_classify_process", return_value=None) as run, \
                patch.object(YesNoDialog, "ask", side_effect=[QMessageBox.No, QMessageBox.Yes]):
            pane.rebuild_btn.click()
            run.assert_not_called()
            pane.rebuild_btn.click()
            self.assertFalse(pane.rebuild_btn.isEnabled())
            self.wait_for(pane.rebuild_btn.isEnabled)
            self.assertTrue(run.call_args.kwargs["no_cache"])
            pane.run_btn.click()
            self.wait_for(pane.run_btn.isEnabled)
            self.assertEqual(run.call_count, 2)
            self.assertFalse(run.call_args.kwargs.get("no_cache", False))

    def test_progress_log_remaining_time(self):
        from crustel.core.app_logic import remaining_seconds_from_line

        self.assertIsNone(remaining_seconds_from_line("1. [98%] test.png"))
        self.assertEqual(remaining_seconds_from_line("  0%|  | 0/20 [00:00<?, ?枚/s]"), 0)
        self.assertEqual(remaining_seconds_from_line(
            "Features: [==>] 50.0% (500/1,000) | Elapsed 00:47 | Remaining 00:47"), 47)
        pane = self.win.classifier
        pane.run_btn.setEnabled(False)
        pane.state_changed.emit()
        pane.on_line("タグ抽出: 5%|  | 1/20 [03:20<1:03:22, 200.1s/枚]", 3)
        pane.on_line("タグ抽出: 10%|█ | 2/20 [06:40<1:00:02, 200.1s/枚]", 3)
        self.assertEqual(pane.log.toPlainText().count("タグ抽出"), 1)
        self.assertIn("2/20", pane.log.toPlainText())
        expected = t("worker.remaining") + " 1:00:02"
        self.assertEqual(pane.remaining.text(), expected)
        self.assertEqual(self.viewer.analysis_remaining.text(), expected)
        pane.eta_deadline -= 3
        pane.refresh_remaining()
        self.assertTrue(pane.remaining.text().endswith("59:59"))
        pane.cancel()
        self.assertTrue(pane.remaining.isHidden())
        self.assertTrue(self.viewer.analysis_remaining.isHidden())
        self.assertFalse(pane.eta_timer.isActive())
        pane.run_btn.setEnabled(True)
        pane.state_changed.emit()

    def test_rebuild_progress_ignores_saved_tags(self):
        pane, view = self.win.classifier, self.viewer
        view.show_shelf("folders")
        self.assertEqual(view.cards[0].value, 3)

        def analyze(*args, cancel_event, **kwargs):
            cancel_event.wait(5)

        with patch("crustel.ui.analysis_panes.run_classify_process", side_effect=analyze):
            pane.start(no_cache=True)
            try:
                self.assertIn(t("memory.analyzed", n=0, total=3), view.analysis_count.text())
                self.assertEqual(view.cards[0].value, 0)
                self.assertEqual(len(view._tag_index), 3)
                batch = {self.files[0]: {"cloud": .9}}
                pane.merge_batch(pane.live, batch)
                pane.merge_batch(pane.live, batch)
                self.wait_for(lambda: view.cards[0].value == 1)
                self.assertIn(t("memory.analyzed", n=1, total=3), view.analysis_count.text())
            finally:
                pane.cancel()
                self.wait_for(pane.run_btn.isEnabled)
            self.assertTrue(view.analysis_count.isHidden())
            self.assertEqual(view.cards[0].value, 3)
            self.wait_for(lambda: "cloud" not in view.tag_names.stringList())

    def test_initial_search_resumes_only_if_still_pending(self):
        from crustel.core.live_tags import READY, publish
        pane, picker = self.win.classifier, self.win.picker
        self.wait_for(lambda: self.files[0] in pane.locations)
        for manual in (True, False):
            self.settings.db_name = f"first-{manual}.npz"
            release = Event()
            files = self.files[:2]
            rows = np.array([[.9], [.75]], dtype=np.float16)

            def analyze(root, db, dry, report, model, *, cancel_event, settings, live):
                publish(live.folder, 0, files, rows, ["cloud"])
                report(READY + "0", 1)
                if not release.wait(8):
                    raise TimeoutError()
                np.savez(db, files=list(map(str, files)), X=rows, tag_names=["cloud"],
                         top_labels=["nature"]*2, sub_labels=["sky"]*2)
                return 0, "", ""

            with self.subTest(manual=manual), patch("crustel.ui.analysis_panes.YesNoDialog.ask",
                    return_value=QMessageBox.Yes), patch("crustel.ui.analysis_panes.run_classify_process",
                    side_effect=analyze) as classify, patch("crustel.ui.analysis_panes.run_similar_search_process",
                    return_value=([("[95%]", files[1])], 0, "")) as search:
                try:
                    picker.search(files[0])
                    self.wait_for(lambda: pane.live and pane.live.index)
                    if manual:
                        picker.search(files[0])
                        self.wait_for(picker.run_btn.isEnabled)
                        search.assert_called_once()
                finally:
                    release.set()
                self.wait_for(lambda: pane.run_btn.isEnabled() and picker.run_btn.isEnabled())
                classify.assert_called_once()
                search.assert_called_once()

    def test_search_during_first_analysis(self):
        from crustel.core.live_tags import READY, publish

        self.settings.db_name = "first.npz"
        self.viewer.set_tag_index({})
        self.viewer.show_shelf("folders")
        self.assertEqual(self.viewer.cards[0].value, 0)
        pane, picker = self.win.classifier, self.win.picker
        guide = self.win.tutorial
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        guide.go(STEPS.index("analysis"))

        def analyze(root, db, dry, report, model, *, cancel_event, settings, live):
            publish(live.folder, 0, self.files[:2], np.array([[.9], [.75]], dtype=np.float16), ["cloud"])
            report(READY + "0", 1)
            if not cancel_event.wait(10):
                raise TimeoutError("Cancellation was not requested")

        with patch("crustel.ui.analysis_panes.run_classify_process", side_effect=analyze):
            guide.run.click()
            try:
                self.assertTrue(guide.background.isVisible())
                guide.background.click()
                self.assertTrue(guide.isVisible())
                self.assertIn(t("tutorial.similar.title"), guide.heading.text())
                self.assertTrue(guide.next.isEnabled())
                self.assertFalse(guide.background.isVisible())
                self.wait_for(lambda: "cloud" in self.viewer.tag_names.stringList())
                self.wait_for(lambda: self.viewer.cards[0].value == 2)
                count = t("memory.analyzed", n=2, total=3)
                self.assertFalse(self.viewer.analysis_count.isHidden())
                self.assertEqual(self.viewer.analysis_count.text(), count)
                self.assertIn(count, self.viewer.status.text())
                self.viewer.search_tag("cloud")
                self.assertEqual(self.viewer.image_files, self.files[:2])
                self.assertFalse(pane.run_btn.isEnabled())
                with patch("crustel.ui.analysis_panes.run_similar_search_process",
                           return_value=([("[95%]", self.files[1])], 0, "")) as search:
                    picker.search(self.files[2])
                    search.assert_not_called()
                    picker.search(self.files[0])
                    self.wait_for(lambda: bool(picker.items))
                    self.assertIs(search.call_args.kwargs["live"], pane.live)
                    self.assertFalse(Path(self.settings.db_path()).exists())
            finally:
                pane.cancel()
                self.wait_for(pane.run_btn.isEnabled)
            self.assertIsNone(pane.live)
            self.assertTrue(self.viewer.analysis_count.isHidden())
            self.assertFalse(self.viewer._tag_index)

    def test_main_cancel_does_not_resume_similarity_search(self):
        pane = self.win.classifier
        def wait_for_stop(*args, cancel_event, settings, live):
            if not cancel_event.wait(3):
                raise TimeoutError("Cancellation was not requested")
        with patch("crustel.ui.analysis_panes.run_classify_process", side_effect=wait_for_stop):
            pane.start(resume=lambda: self.fail("Unexpected automatic search"))
            self.assertTrue(pane.stop_btn.isVisible())
            pane.stop_btn.click()
            self.wait_for(pane.run_btn.isEnabled)
            self.assertEqual(pane.result_key, "classifier.stopped")
            self.assertFalse(pane.stop_btn.isVisible())

    def test_tutorial_unlocks_after_classification_failure(self):
        guide = self.win.tutorial
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        guide.go(STEPS.index("analysis"))
        with patch("crustel.ui.analysis_panes.run_classify_process", side_effect=OSError("failed")):
            guide.run.click()
            self.assertFalse(guide.next.isEnabled())
            self.wait_for(guide.next.isEnabled)
            self.assertFalse(guide.navigation_locked())
            self.assertTrue(guide.run.isEnabled())
            guide.previous.click()
            self.assertEqual(guide.index, len(STEPS) - 2)
        guide.close()

    def test_model_redownload_uses_selected_model_and_cache(self):
        set_language("ja")
        dialog = SettingsDialog(self.win, self.settings)
        self.assertEqual(dialog.download_btn.text(), "再ダウンロード")
        dialog.model.setCurrentIndex(1)
        target = dialog.values().cache_path() / "models"
        with patch.object(YesNoDialog, "ask", side_effect=[QMessageBox.No, QMessageBox.Yes]) as question, \
                patch.object(QMessageBox, "information") as info, \
                patch("huggingface_hub.hf_hub_download") as download:
            dialog.download_btn.click()
            prompt = question.call_args.args[2]
            for text in (dialog.model.currentText(), str(target), "大容量の通信", "混在", "全件再解析"):
                self.assertIn(text, prompt)
            download.assert_not_called()
            dialog.download_btn.click()
            self.assertFalse(dialog.isEnabled())
            self.assertEqual(dialog.download_btn.text(), "ダウンロード中…")
            self.wait_for(dialog.isEnabled)
            info.assert_called_once()
            self.assertIn("全件再解析", info.call_args.args[2])
            self.assertIn("今回ダウンロードしたモデルを使って", info.call_args.args[2])
            self.assertEqual(download.call_count, 3)
            for filename in ("config.json", "selected_tags.csv", "model.safetensors"):
                download.assert_any_call(repo_id=dialog.model.currentText(), filename=filename,
                                         cache_dir=target, force_download=True)

    def test_model_redownload_failure_allows_retry(self):
        dialog = SettingsDialog(self.win, self.settings)
        with patch.object(YesNoDialog, "ask", return_value=QMessageBox.Yes), \
                patch.object(QMessageBox, "warning") as warning, \
                patch("huggingface_hub.hf_hub_download", side_effect=OSError("offline")):
            dialog.download_btn.click()
            self.wait_for(dialog.download_btn.isEnabled)
            self.assertEqual(warning.call_args.args[-1], "offline")

    def test_settings_languages_tutorial_and_classification(self):
        dialog = SettingsDialog(self.win, self.settings)
        dialog.model.setCurrentIndex(len(TAG_MODELS)-1)
        self.assertEqual(dialog.values().tag_model, TAG_MODELS[-1])
        self.win.tutorial.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.tutorial.show()
        for index in range(len(STEPS)):
            self.win.tutorial.go(index)
            self.assertFalse(self.win.tutorial.grab().isNull())
        self.win.tutorial.close()
        with patch("crustel.ui.launcher.save_settings"):
            self.win.change_language(self.win.lang.findData("en"))
        self.assertEqual(self.win.actions_by_key["common.settings"].text(), "Settings")
        pane = self.win.classifier
        self.wait_for(lambda: pane.categories.images.rowCount())
        self.assertTrue(pane.categories.itemDelegate().preview_enabled)
        pane.choose(pane.categories.images.index(0))
        self.assertEqual(pane.level, ("nature",))
        self.assertTrue(pane.categories.itemDelegate().preview_enabled)
        pane.choose(pane.categories.images.index(0))
        self.assertTrue(pane.categories.itemDelegate().preview_enabled)
        self.assertEqual(pane.level, ("nature",))
        self.assertEqual(pane.categories.images.rowCount(), 1)
        self.assertEqual(pane.keys, ["sky"])
        self.assertIn("nature / sky", self.viewer.crumb.text())
        self.assertEqual(self.viewer.image_files, self.files)
        self.assertEqual(self.viewer.mode, "grid")
        pane.up.click()
        self.assertEqual(pane.level, ())
        self.assertFalse(pane.up.isEnabled())
        pane.face_check.setChecked(False)
        with patch("crustel.ui.analysis_panes.run_classify_process", return_value=(0, "", "")) as run:
            pane.run_btn.click()
            self.wait_for(pane.run_btn.isEnabled)
            self.assertEqual(run.call_args.args[-1], self.settings.tag_model)
            self.assertFalse(run.call_args.args[2])

    def test_progress_moves_without_changing_reported_value(self):
        for pane in self.win.panels:
            with patch.object(pane.tasks, "run") as task:
                pane.run(lambda: None, lambda result: None, "Working")
            bar = pane.progress
            for value in (0, 45):
                bar.setValue(value)
                bar.sweep.setCurrentTime(400)
                first = bar.grab().toImage()
                bar.sweep.setCurrentTime(800)
                self.assertNotEqual(first, bar.grab().toImage())
                self.assertEqual(bar.value(), value)
            _, finish, fail = task.call_args.args
            if pane is self.win.classifier:
                finish(None)
                self.assertEqual(bar.value(), 100)
            else:
                fail("Failed")
                self.assertEqual(bar.value(), 0)
            self.assertEqual(bar.sweep.state(), bar.sweep.State.Stopped)

    def test_mode_help_tracks_selection_and_limit(self):
        from crustel.ui.similarity_cards import MODES
        picker = self.win.picker
        for index, mode in enumerate(MODES):
            picker.mode_box.setCurrentIndex(index)
            tip = picker.mode_box.toolTip()
            self.assertEqual(tip, picker.mode_box.itemData(index, Qt.ToolTipRole))
            self.assertIn(t("match.flow." + mode), tip)
            self.assertIn("↓", tip)
        picker.mode_box.setCurrentIndex(MODES.index("random"))
        picker.limit.setValue(100)
        self.assertIn(t("match.flow.pool", n=300), picker.mode_box.toolTip())
        self.assertIn(t("match.flow.results", n=100), picker.mode_box.toolTip())

    def test_one_click_search_preset_and_history_strip(self):
        picker = self.win.picker

        def click_lens(grid):
            rect = grid.visualRect(grid.images.index(0))
            pos = grid.search_rect(rect).center()
            viewport = grid.viewport()
            self.app.sendEvent(viewport, QMouseEvent(
                QEvent.MouseMove, pos, viewport.mapToGlobal(pos), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
            QTest.mouseClick(viewport, Qt.LeftButton, pos=pos)
            self.wait_for(lambda: picker.matches.reference is not None)

        results = [([("[90%]", p)], 0, "") for p in self.files[1:] + self.files[:1]]
        with patch("crustel.ui.analysis_panes.run_similar_search_process", side_effect=results) as run:
            click_lens(self.viewer.grid)
            self.assertEqual(picker.current.source, self.files[0])
            click_lens(picker.grid)
            self.assertEqual(picker.current.trail, tuple(self.files[:2]))
            self.assertFalse(self.viewer.collection.favorites)
            self.assertFalse(self.viewer.collection.explored)
            self.assertTrue(picker.history_strip.isVisible())
            picker.preset_box.setCurrentIndex(1)
            picker.preset_box.activated.emit(1)
            self.wait_for(lambda: len(picker.history) == 3)
            self.assertEqual(run.call_args.kwargs["preset"], "color")
            self.assertEqual(picker.current.weight, 10)
            strip = picker.history_strip
            rect = strip.visualRect(strip.model().index(0, 0))
            QTest.mouseClick(strip.viewport(), Qt.LeftButton, pos=rect.center())
            self.assertIs(picker.current, picker.history[0])
            self.assertEqual(picker.weight.value(), 65)
            picker.forward_btn.click()
            picker.forward_btn.click()
            self.assertEqual(picker.preset_box.currentIndex(), 1)
            self.assertEqual(run.call_count, 3)

    def test_similarity_chain_preview_and_favorites(self):
        picker = self.win.picker
        self.wait_for(lambda: self.viewer.collection.ready)
        one = [("1. [総合 0.9920 | タグ 0.9870 | 見た目 1.0000] image", self.files[1])]
        two = [("[87%]", self.files[2])]
        with patch("crustel.ui.analysis_panes.run_similar_search_process", side_effect=[(one, 0, ""), (two, 0, "")]) as run:
            picker.search(self.files[0])
            self.wait_for(lambda: picker.matches.reference is not None)
            self.assertIn("99.20%", picker.history_strip.currentItem().text())
            viewport = picker.grid.viewport()
            rect = picker.grid.visualRect(picker.grid.images.index(0))
            pos = rect.center()
            self.app.sendEvent(viewport, QMouseEvent(
                QEvent.MouseMove, pos, viewport.mapToGlobal(pos), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
            self.wait_for(picker.matches.preview.isVisible)
            self.assertIn("99.20%", picker.matches.caption.text())
            self.assertNotIn("PERFECT", picker.matches.caption.text())
            self.assertNotIn("hunt", self.viewer.collection.state)
            self.app.sendEvent(viewport, QEvent(QEvent.Leave))
            self.assertFalse(picker.matches.preview.isVisible())
            QTest.mouseClick(viewport, Qt.LeftButton, pos=picker.matches.heart(rect).center())
            favorites = self.viewer.collection.state["hunt"]
            self.assertEqual(len(favorites["pairs"]), 1)
            self.assertEqual(favorites.get("xp", 0), 0)
            self.assertFalse(favorites.get("unlocked"))
            self.assertFalse(self.viewer.collection.explored)
            QTest.mouseClick(viewport, Qt.LeftButton, pos=rect.center())
            self.assertEqual(self.viewer.collection.explored, {self.files[1]})
            self.assertEqual(len(self.viewer.collection.state["hunt"]["pairs"]), 1)
            self.viewer.show_shelf("favorites")
            self.assertEqual(self.viewer.cards[0].paths, self.files[1:2])
            QTest.mouseClick(viewport, Qt.LeftButton, pos=picker.grid.search_rect(rect).center())
            self.wait_for(lambda: len(picker.history) == 2)
            self.assertEqual(picker.chain_count.text(), t("match.chain", n=1))
            self.assertTrue(picker.chain_count.isVisible())
            self.assertEqual(picker.current.trail, tuple(self.files[:2]))
            picker.back_btn.click()
            self.assertEqual(picker.items, one)
            self.assertEqual(run.call_count, 2)
            book = self.viewer.collection.state["hunt"]
            self.assertIn("first", book["unlocked"])
            self.assertIn("day", book["unlocked"])
            self.assertEqual(len(book["pairs"]), 1)
            self.assertGreater(book["xp"], 0)
            picker.heart_result(0)
            picker.heart_result(0)
            self.assertEqual(self.viewer.collection.state["hunt"], book)
            from crustel.ui.trophy_room import TrophyRoom
            room = TrophyRoom(picker)
            self.assertEqual(room.paths, self.files[:2])
            room.trophy_list.setCurrentRow(0)
            room.open_pair()
            self.assertEqual(self.viewer.image_files, self.files[:2])
            self.win.reload()
            self.wait_for(lambda: self.viewer.collection.ready)
            self.assertEqual(self.viewer.collection.state["hunt"], book)

    def test_discovery_rewards_are_per_photo_and_missions_reset_daily(self):
        from datetime import date, timedelta
        from crustel.collection.discoveries import discover, level, missions
        from crustel.ui.similarity_cards import Search
        self.wait_for(lambda: self.viewer.collection.ready)
        library = self.viewer.collection
        a, b, c = self.files
        today = date(2026, 12, 20)
        library.info = {a: (today, "A", ""), b: (date(2025, 5, 1), "B", ""), c: (today, "C", "")}
        library.worlds = {"A": [a], "B": [b], "C": [c]}
        tags = {a: {"sky": .8}, b: {"sky": .8, "starry_sky": .9}, c: {}}
        entry = Search(a, 65, 20, "precise", [], tuple(range(6)))
        new, xp = discover(library, entry, b, 55, tags, today)
        self.assertEqual(set(new), {"first", "year", "world", "unseen", "surprise",
                                    "chain", "season", "forgotten"})
        self.assertEqual(xp, 5 + 10 + 20 + 10 + 5 + 30*8 + 30*3)
        self.assertEqual(level(library.state["hunt"]), 4)
        self.assertEqual(missions(library, tags, today)["stars"], 1)
        self.assertEqual(missions(library, tags, today+timedelta(days=1))["pick"], 0)
        entry.source = c
        self.assertEqual(discover(library, entry, b, 95, tags, today), ([], 0))
        self.assertEqual(library.state["hunt"]["xp"], xp)
        self.assertFalse(library.state["hunt"].get("pairs"))

    def test_level_up_toast_does_not_shift_grid(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.collection.state["hunt"] = {"xp": 99}
        before = view.grid.geometry()
        view.explore_thumbnail(view.grid.images.index(0))
        self.app.processEvents()
        toast = view.level_toast
        self.assertTrue(toast.isVisible())
        self.assertIn("Lv.1", toast.text())
        self.assertIs(self.win.room_btn.parentWidget(), self.win.reload_btn.parentWidget())
        self.assertLess(self.win.room_btn.x(), self.win.reload_btn.x())
        from crustel.collection.discoveries import level
        current = level(view.collection.state["hunt"])
        self.assertTrue(self.win.room_btn.text().startswith(f"Lv.{current} "))
        with patch("crustel.ui.launcher.TrophyRoom") as room:
            self.win.room_btn.click()
            room.assert_called_once_with(self.win)
            room.return_value.exec.assert_called_once()
        self.assertTrue(toast.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(self.win.rect().contains(toast.geometry()))
        self.assertEqual(view.grid.geometry(), before)
        self.assertEqual(toast.life.interval(), 3000)
        self.assertTrue(toast.countdown.isActive())
        toast.life.start(400)
        self.wait_for(lambda: toast.life.remainingTime() <= 200)
        image = toast.grab().toImage()
        y = round((toast.height() - 8) * image.devicePixelRatio())
        self.assertEqual(image.pixelColor(image.width() // 4, y), toast.palette().highlight().color())
        self.assertEqual(image.pixelColor(image.width() * 3 // 4, y), toast.palette().mid().color())
        self.wait_for(toast.isHidden)
        self.assertFalse(toast.countdown.isActive())

    def test_exploration_clicks_are_shared_and_persistent(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.grid.select(1)
        self.assertFalse(view.collection.explored)
        rect = view.grid.visualRect(view.grid.images.index(1))
        QTest.mouseClick(view.grid.viewport(), Qt.LeftButton, pos=rect.center())
        self.assertEqual(view.collection.explored, {self.files[1]})
        xp = view.collection.state["hunt"]["xp"]
        self.assertGreater(xp, 0)
        self.assertFalse(view.collection.favorites)
        picker = self.win.picker
        with patch("crustel.ui.analysis_panes.run_similar_search_process", return_value=([("[95%]", self.files[1])], 0, "")):
            picker.search(self.files[0])
            self.wait_for(lambda: picker.items)
        target = picker.grid.visualRect(picker.grid.images.index(0))
        QTest.mouseClick(picker.grid.viewport(), Qt.LeftButton, pos=target.center())
        self.assertEqual(view.collection.state["hunt"]["xp"], xp)
        from crustel.ui.trophy_room import TrophyRoom
        room = TrophyRoom(picker)
        self.assertEqual(room.paths, [self.files[1]])
        room.close()
        self.win.reload()
        self.wait_for(lambda: view.collection.ready)
        self.assertEqual(view.collection.explored, {self.files[1]})
        self.assertEqual(view.collection.state["hunt"]["xp"], xp)

    def test_combo_bonus_and_duplicate_click(self):
        from crustel.collection.discoveries import combo, discover
        self.wait_for(lambda: self.viewer.collection.ready)
        library = self.viewer.collection
        for i in range(1, 52):
            photo = self.root / f"click-{i}.png"
            _, xp = discover(library, None, photo, None, {})
            if i > 1:
                self.assertEqual(xp, 15 + {5:10, 10:20, 25:50, 50:100}.get(i, 0))
            self.assertEqual(discover(library, None, photo, None, {}), ([], 0))
        self.assertEqual(combo(library.state["hunt"]), 1)

    def test_similarity_filters_and_scores(self):
        from crustel.ui.similarity_cards import filter_results, score
        from datetime import date
        self.wait_for(lambda: self.viewer.collection.ready)
        library = self.viewer.collection
        a, b, c = self.files
        library.info = {a: (date(2025, 1, 1), "one", ""), b: (date(2025, 1, 2), "two", ""),
                        c: (date(2026, 1, 1), "one", "")}
        library.seen.add(str(b))
        library.favorites.add("photo:"+str(a))
        tags = {a: {"blue_hair": .8}, c: {"blue_hair": .9}}
        items = [("[95%]", b), ("[85%]", c)]
        for mode, expected in (("other", b), ("time", c), ("look", c), ("hidden", c), ("precise", b), ("liked", c)):
            self.assertEqual(filter_results(items, a, mode, 1, library, tags)[0][1], expected)
        self.assertEqual(score("[95%]"), 95)
        self.assertEqual(score("1. [総合 0.6034 | タグ 0.5000] file"), 60.34)

    def test_folder_cards_fill_rows_on_resize_and_zoom(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        grid = view.grid
        for count in (6, 48):
            view.groups = {f"folder{i}": [self.files[i % 3]] for i in range(count)}
            view.show_folders()
            for width, level in ((380, 0), (670, -1), (590, 0), (720, 1)):
                grid.setFixedSize(width, 380)
                grid.zoom_by(level - grid.zoom_level)
                self.wait_for(lambda: grid.verticalScrollBar().isVisible() ==
                              (grid.verticalScrollBarPolicy() == Qt.ScrollBarAsNeeded))
                available = grid.viewport().width()
                columns = available // grid.gridSize().width()
                last = grid.visualRect(grid.images.index(columns - 1))
                self.assertEqual(last.top(), grid.visualRect(grid.images.index(0)).top())
                self.assertLessEqual(available - last.right() - 1, columns)

    def test_folder_open_fills_image_rows(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        grid = view.grid
        grid.setFixedSize(600, 260)
        view.all_image_files = self.files * 20
        view.groups[next(iter(view.groups))] = view.all_image_files
        for level in (0, -1, 1):
            grid.zoom_by(level - grid.zoom_level)
            view.show_folders()
            self.app.processEvents()
            grid.doubleClicked.emit(grid.images.index(0))
            self.app.processEvents()
            self.assertEqual(view.mode, "grid")
            width = grid.viewport().width()
            columns = width // grid.gridSize().width()
            last = grid.visualRect(grid.images.index(columns - 1))
            self.assertEqual(last.top(), grid.visualRect(grid.images.index(0)).top())
            self.assertLessEqual(width - last.right() - 1, columns)

    def test_similarity_results_fill_rows_at_every_zoom(self):
        picker = self.win.picker
        grid = picker.grid
        grid.setFixedSize(310, 340)
        for level in (0, -1, 1):
            grid.zoom_by(level - grid.zoom_level)
            for count in (23, 4, 6):
                picker.items = [("[95%]", self.files[i % 3]) for i in range(count)]
                grid.images.replace(picker.items)
                # Batched layout updates the scrollbar on the next event loop pass.
                self.wait_for(lambda: grid.verticalScrollBar().isVisible() ==
                              (count == 23 or (level == 1 and count == 6)))
                columns = grid.viewport().width() // grid.gridSize().width()
                last = grid.visualRect(grid.images.index(columns - 1))
                heart = picker.matches.heart(last)
                lens = grid.search_rect(last)
                self.assertEqual(heart.center().x(), lens.center().x())
                self.assertGreater(lens.top(), heart.bottom())
                self.assertTrue(last.contains(lens))
                self.assertEqual(last.top(), grid.visualRect(grid.images.index(0)).top())
                gap = grid.viewport().width() - last.right() - 1
                self.assertLessEqual(gap, columns)
                self.assertGreaterEqual(gap, 0)

    def test_folder_grid_reclaims_hidden_scrollbar_width(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        grid = view.grid
        grid.setFixedSize(486, 340)
        folder = next(iter(view.groups))
        for count in (60, 8, 60):
            view.groups[folder] = (self.files * 20)[:count]
            view.show_folders()
            self.app.processEvents()
            grid.doubleClicked.emit(grid.images.index(0))
            self.app.processEvents()
            self.assertEqual(grid.verticalScrollBar().isVisible(), count == 60)
            first = grid.visualRect(grid.images.index(0))
            fourth = grid.visualRect(grid.images.index(3))
            self.assertEqual(first.top(), fourth.top())
            self.assertLessEqual(grid.viewport().width() - fourth.right() - 1, 4)

    def test_folder_cover_does_not_change_file_order(self):
        self.wait_for(lambda: self.viewer.collection.ready)
        view = self.viewer
        view.toggle_cover(self.files[2])
        view.show_folders()
        self.assertEqual(view.cards[0].paths[0], self.files[2])
        view.open_at(0)
        self.assertEqual(view.image_files, self.files)
        view.toggle_cover(self.files[2])
        view.show_folders()
        self.assertEqual(view.cards[0].paths[0], self.files[0])

    def test_picker_stack_history_keeps_selection(self):
        picker = self.win.picker
        strip = picker.history_strip
        with patch("crustel.ui.analysis_panes.run_similar_search_process",
                   return_value=([("[90%]", self.files[2])], 0, "")) as run:
            for i in range(12):
                picker.search(self.files[i % 2])
                self.wait_for(picker.run_btn.isEnabled)
            original = picker.current
            picker.stack_btn.click()
            self.wait_for(lambda: strip.visualItemRect(strip.item(11)).top() >
                          strip.visualItemRect(strip.item(0)).top())
            self.assertTrue(strip.isWrapping())
            self.assertEqual(strip.currentRow(), 11)
            picker.stack_btn.click()
            self.assertFalse(strip.isWrapping())
            self.assertIs(picker.current, original)
            self.assertEqual(run.call_count, 12)

    def test_picker_floating_settings_and_return_after_cancel(self):
        picker = self.win.picker
        self.assertTrue(picker.history_row.isHidden())
        self.assertFalse(picker.weight.isVisible())
        before = picker.grid.geometry()
        picker.settings_btn.click()
        self.assertEqual(picker.settings_popup.windowType(), Qt.Popup)
        self.assertTrue(picker.weight.isVisible())
        self.assertEqual(picker.grid.geometry(), before)
        picker.weight.setValue(32)
        picker.limit.setValue(8)
        picker.settings_popup.hide()
        items = [("[95%]", self.files[1])]
        with patch("crustel.ui.analysis_panes.run_similar_search_process",
                   side_effect=[(items, 0, ""), None]) as run:
            picker.query.setText(str(self.files[0]))
            picker.run_btn.click()
            self.wait_for(lambda: picker.items)
            self.assertEqual(run.call_args.args[2:4], ("0.32", "8"))
            picker.settings_btn.click()
            picker.search(self.files[1])
            self.assertFalse(picker.settings_popup.isVisible())
            self.wait_for(picker.run_btn.isEnabled)
            self.assertTrue(picker.history_row.isVisible())
            picker.back_btn.click()
            self.assertEqual(picker.items, items)
            self.assertEqual(run.call_count, 2)

    def test_picker_cancel_and_restart(self):
        picker = self.win.picker

        def wait_for_stop(*args, cancel_event, **kwargs):
            self.assertTrue(cancel_event.wait(5))
            return None

        with patch("crustel.ui.analysis_panes.run_similar_search_process", side_effect=wait_for_stop):
            picker.search(self.files[0])
            self.assertFalse(picker.stop_btn.isHidden())
            picker.stop_btn.click()
            self.assertFalse(picker.stop_btn.isEnabled())
            self.wait_for(lambda: picker.run_btn.isEnabled())
        self.assertTrue(picker.stop_btn.isHidden())
        self.assertEqual(picker.status.text(), t("picker.stopped"))
        self.assertEqual(picker.progress.value(), 0)
        self.assertFalse(picker.history)
        items = [("[95%]", self.files[1])]
        with patch("crustel.ui.analysis_panes.run_similar_search_process", return_value=(items, 0, "")):
            picker.search(self.files[0])
            self.wait_for(lambda: picker.items)
        self.assertEqual(picker.items, items)

    def test_picker_copy_and_open(self):
        picker = self.win.picker
        self.assertEqual(picker.weight_value.text(), "65%")
        picker.weight.setValue(37)
        self.assertEqual(picker.weight_value.text(), "37%")
        items = [("[95%]", self.files[1])]
        with patch("crustel.ui.analysis_panes.run_similar_search_process", return_value=(items, 0, "")) as search:
            self.viewer.find_btn.click()
            self.wait_for(lambda: picker.items)
            self.assertEqual(search.call_args.args[2], "0.37")
        picker.open(0, True)
        self.assertEqual(self.viewer.image_files, self.files[1:2])
        self.assertEqual(self.viewer.mode, "single")
        picker.copy_btn.click()
        self.wait_for(lambda: (Path(self.settings.pick_out_path()) / "1.png").is_file())

    def test_viewer_photo_favorite(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.go("grid", self.files, 0)
        view.favorite_btn.click()
        self.assertTrue(view.favorite_btn.isChecked())
        view.open_at(1)
        self.assertFalse(view.favorite_btn.isChecked())
        view.move_image(-1)
        self.assertTrue(view.favorite_btn.isChecked())
        with patch.object(view.collection, "save", return_value=False):
            view.favorite_btn.click()
        self.assertTrue(view.favorite_btn.isChecked())
        self.win.reload()
        self.wait_for(lambda: view.collection.ready)
        view.show_shelf("favorites")
        self.assertEqual(view.image_files, self.files[:1])
        view.go("single", self.files, 0)
        view.favorite_btn.click()
        view.show_shelf("favorites")
        self.assertFalse(view.cards)

    def test_viewer_sidebar(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        for mode, btn in view.navigation.items():
            self.assertTrue(btn.toolTip())
            self.assertEqual(btn.accessibleName(), btn.toolTip())
            self.assertEqual(btn.text(), "")
            btn.click()
            self.assertEqual(view.mode, mode)
            self.assertEqual([b for b in view.navigation.values() if b.isChecked()], [btn])
        view.navigate_back()
        self.assertTrue(view.shelves["awards"].isChecked())
        self.assertFalse(view.shelves["favorites"].isChecked())

    def test_world_name_filter(self):
        view = self.viewer
        library = view.collection
        self.wait_for(lambda: library.ready)
        first, second, third = self.files
        world = next(iter(library.worlds))
        library.worlds = {world: [first, second], "other": [third]}
        library.info[first] = (library.info[first][0], world, "Moon Garden")
        library.info[third] = (library.info[third][0], "other", "星空 Café")
        view.show_shelf("worlds")
        self.assertFalse(view.world_input.isHidden())
        view.world_input.setText("  空 caF  ")
        self.assertEqual(view.image_files, [third])
        self.assertEqual(view.crumb_count.text(), "1")
        view.open_at(0)
        self.assertTrue(view.world_input.isHidden())
        view.navigate_back()
        self.assertEqual(view.image_files, [third])
        view.world_input.setText("no matches")
        self.assertFalse(view.cards)
        self.assertEqual(view.status.text(), t("common.no_result"))
        view.world_input.clear()
        self.assertEqual(len(view.cards), 2)

    def test_world_cards_favorites_and_history(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.shelves["worlds"].click()
        self.assertEqual(len(view.cards), 1)
        self.assertEqual(view.cards[0].paths, self.files)
        view.grid.grab()
        rect = view.grid.visualRect(view.grid.images.index(0))
        QTest.mouseClick(view.grid.viewport(), Qt.LeftButton, pos=view.card_delegate.star(rect).center())
        self.assertTrue(view.cards[0].favorite)
        view.shelves["favorites"].click()
        self.assertEqual(view.cards[0].world, "wrld_01234567-89ab-cdef-0123-456789abcdef")
        with patch("crustel.ui.ui_panes.open_world") as visit:
            view.world_btn.click()
            visit.assert_called_once_with(None, view.cards[0].world)
        view.open_at(0)
        self.assertEqual(view.image_files, self.files)
        view.navigate_back()
        self.assertEqual(view.mode, "favorites")
        self.win.reload()
        self.wait_for(lambda: view.collection.ready)
        view.show_shelf("favorites")
        self.assertEqual(len(view.cards), 1)
        view.toggle_favorite(0)
        self.assertFalse(view.cards)

    def test_memory_cards_and_progress(self):
        view = self.viewer
        self.wait_for(lambda: view.collection.ready)
        view.show_shelf("memories")
        self.assertEqual(set(view.cards[0].paths), set(self.files))
        view.show_shelf("awards")
        self.assertTrue(view.cards[0].complete)
        self.assertTrue(view.cards[0].show_progress)
        self.assertEqual(view.cards[1].value, 3)
        self.assertEqual(view.cards[2].value, 1)
        view.open_at(0)
        self.assertEqual(view.image_files, self.files)
        view.show_folders()
        self.assertEqual(view.cards[0].value, 3)
        self.assertEqual(view.cards[0].goal, 3)
        self.assertFalse(view.cards[0].show_progress)
        view.set_tag_index({self.files[0]: {"sky": .9}})
        self.assertTrue(view.cards[0].show_progress)
        view.set_tag_index({})
        self.assertTrue(view.cards[0].show_progress)

    def test_folder_ranks_and_theme_counts(self):
        from crustel.collection.memory_collection import Card, Collection
        for count, worlds, expected in (
            (99, 0, "Common"), (100, 0, "Rare"), (500, 0, "Epic"),
            (1000, 0, "Legendary"), (2000, 49, "Legendary"), (2000, 50, "Mythic"),
        ):
            card = Card("test", "test", self.files[:1]*count, world_count=worlds, folder=True)
            self.assertEqual(card.rank, expected)
            self.assertIn(expected, card.folder_tip())
        index = {path: {"night": .8, "night_sky": .9} for path in self.files}
        card = Collection(self.root).folders({"album": self.files}, index)[0]
        self.assertTrue(card.theme)
        self.assertIn("3 / 3", card.evidence)
        self.assertFalse(card.show_progress)

    def test_folder_stack_samples_start_middle_and_end(self):
        grid = self.viewer.grid
        paths = [self.root / f"sample-{i}.png" for i in range(5)]
        for path in paths:
            Image.new("RGB", (60, 90)).save(path)
        self.viewer.groups = {"album": paths}
        self.viewer.show_folders()
        covers = grid.images.covers(0)
        self.assertEqual(covers, (paths[0], paths[2], paths[4]))
        grid.grab()
        self.wait_for(lambda: all(path in grid.images.icons for path in covers))
        self.assertFalse(set(paths[1::2]).intersection(grid.images.icons))
        viewport = grid.viewport()
        pos = grid.visualRect(grid.images.index(0)).center()
        self.app.sendEvent(viewport, QMouseEvent(
            QEvent.MouseMove, pos, viewport.mapToGlobal(pos), Qt.NoButton,
            Qt.NoButton, Qt.NoModifier))
        delegate = self.viewer.card_delegate
        self.assertTrue(delegate.timer.isActive())
        delegate.advance()
        self.assertTrue(delegate.fade.isActive())
        # Indexing can finish before the queued preview is delivered.
        self.viewer.refresh_collection()
        self.assertEqual(delegate.slide, 1)
        grid.grab()
        self.wait_for(lambda: paths[1] in grid.images.icons)
        self.app.sendEvent(viewport, QEvent(QEvent.Leave))
        self.assertFalse(delegate.timer.isActive())
        self.assertFalse(delegate.fade.isActive())
        self.assertEqual(delegate.slide, 0)

    def test_folder_navigation_and_damaged_db(self):
        sub = self.root / "extra"
        sub.mkdir()
        Image.new("RGB", (20, 20)).save(sub / "more.png")
        Path(self.settings.db_path()).write_bytes(b"PK\x03\x04truncated")
        self.win.reload()
        self.wait_for(lambda: self.viewer.mode == "folders")
        self.wait_for(lambda: self.win.classifier.status.text())
        model = self.viewer.grid.images
        row = self.viewer.combo.findData("extra") - 1
        self.assertEqual(model.covers(row), [sub / "more.png"])
        self.assertEqual(model.index(row).data(Qt.ToolTipRole).splitlines()[0], str(sub))
        self.viewer.open_at(row)
        self.assertIsNone(model.folders)
        self.assertEqual(self.viewer.image_files, [sub / "more.png"])
        self.viewer.navigate_back()
        self.assertEqual(self.viewer.mode, "folders")
        self.assertEqual(model.covers(row), [sub / "more.png"])
