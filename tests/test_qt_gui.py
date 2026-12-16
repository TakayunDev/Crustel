"""Exercise the real Qt widgets without a display, network or user profile."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PIL import Image, PngImagePlugin

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from config_manager import LauncherSettings, TAG_MODELS
from crustel_launcher_gui import SettingsDialog, SingleWindowLauncher
from i18n_manager import get_language, set_language
from theme_manager import apply_theme
from tutorial import STEPS


class QtGuiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app)

    def setUp(self):
        self.addCleanup(set_language, get_language())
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
        self.win = SingleWindowLauncher(self.settings, first_run=False)
        self.addCleanup(self.close_window)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.resize(1200, 800)
        self.win.show()
        self.viewer = self.win.viewer
        self.wait_for(lambda: len(self.viewer.image_files) == 3 and self.viewer._visible_tags)

    def close_window(self):
        with patch("crustel_launcher_gui.stop_child_processes"):
            self.win.close()
        self.win.tasks.pool.shutdown(wait=True)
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

    def test_viewer_tags_history_metadata_and_single_image(self):
        view = self.viewer
        self.wait_for(lambda: len(view.grid.images.icons) == 3)
        self.assertTrue(all(not icon.isNull() for icon in view.grid.images.icons.values()))
        view._open_tag(0)
        self.assertEqual(view.image_files, self.files[:2])
        view._open_tag(1, combine=True)
        self.assertEqual(view.image_files, self.files[:1])
        self.assertEqual(view.tags.toPlainText().count("✓"), 2)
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
        self.assertTrue(guide.settings.isVisible())
        self.assertFalse(guide.confirm.isEnabled())
        self.assertFalse(guide.next.isVisible())
        guide.settings_saved()
        self.assertEqual(guide.index, 0)
        self.settings.img_dir = str(self.root)
        guide.settings_saved()
        self.assertEqual(guide.index, 1)
        self.assertTrue(guide.next.isVisible())
        guide.previous.click()
        self.assertIn(str(self.root), guide.folder_status.text())
        guide.confirm.click()
        self.assertEqual(guide.index, 1)
        guide.close()

    def test_tutorial_log_tracks_classification_across_steps(self):
        guide = self.win.tutorial
        pane = self.win.classifier
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        self.assertFalse(guide.log_toggle.isVisible())
        guide.confirm.click()
        pane.on_line("準備中", 1)
        guide.log_toggle.click()
        self.assertTrue(guide.log.isVisible())
        self.assertTrue(guide.log.isReadOnly())
        self.assertFalse(guide.preview.isVisible())
        self.assertEqual(guide.log.toPlainText(), "準備中")
        for n in range(60):
            pane.on_line(f"画像 {n}", 2)
        self.app.processEvents()
        bar = guide.log.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        guide.next.click()
        self.assertTrue(guide.preview.isVisible())
        self.assertFalse(guide.log.isVisible())
        pane.failed("分類エラー")
        guide.previous.click()
        self.assertIn("分類エラー", guide.log.toPlainText())
        guide.log_toggle.click()
        self.assertTrue(guide.preview.isVisible())
        self.assertTrue(pane.log.isVisible())
        pane.log.clear()
        self.assertEqual(guide.log.toPlainText(), "")
        guide.close()

    def test_optional_tutorial_classification(self):
        guide = self.win.tutorial
        pane = self.win.classifier
        guide.setAttribute(Qt.WA_DontShowOnScreen)
        guide.show()
        guide.confirm.click()
        self.assertTrue(guide.run.isVisible())
        pane.dry.setChecked(True)
        with patch("analysis_panes.run_classify_process", return_value=(0, "", "")) as run:
            guide.next.click()
            self.assertEqual(guide.index, 2)
            run.assert_not_called()
            guide.previous.click()
            guide.run.click()
            self.assertFalse(guide.run.isEnabled())
            self.assertFalse(pane.run_btn.isEnabled())
            guide.run.click()
            guide.next.click()
            self.assertEqual(guide.index, 2)
            self.wait_for(pane.run_btn.isEnabled)
            run.assert_called_once()
            self.assertFalse(run.call_args.args[2])
            self.assertTrue(pane.dry.isChecked())
            guide.previous.click()
            self.assertTrue(guide.analysis_status.isVisible())
            self.assertTrue(guide.run.isEnabled())
        guide.close()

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
        with patch("crustel_launcher_gui.save_settings"):
            self.win.change_language(self.win.lang.findData("en"))
        self.assertEqual(self.win.actions_by_key["common.settings"].text(), "Settings")
        pane = self.win.classifier
        self.wait_for(lambda: pane.tree.topLevelItemCount())
        pane.choose(pane.tree.topLevelItem(0).child(0), 0)
        self.assertEqual(self.viewer.image_files, self.files)
        with patch("analysis_panes.run_classify_process", return_value=(0, "", "")) as run:
            pane.run_btn.click()
            self.wait_for(pane.run_btn.isEnabled)
            self.assertEqual(run.call_args.args[-1], self.settings.tag_model)

    def test_picker_copy_and_open(self):
        picker = self.win.picker
        self.assertEqual(picker.weight_value.text(), "65%")
        picker.weight.setValue(37)
        self.assertEqual(picker.weight_value.text(), "37%")
        items = [("[95%]", self.files[1])]
        with patch("analysis_panes.run_similar_search_process", return_value=(items, 0, "")) as search:
            self.viewer.find_btn.click()
            self.wait_for(lambda: picker.items)
            self.assertEqual(search.call_args.args[2], "0.37")
        picker.open(0, True)
        self.assertEqual(self.viewer.image_files, self.files[1:2])
        self.assertEqual(self.viewer.mode, "single")
        picker.copy_btn.click()
        self.wait_for(lambda: (Path(self.settings.pick_out_path()) / "1.png").is_file())

    def test_folder_navigation_and_damaged_db(self):
        sub = self.root / "extra"
        sub.mkdir()
        Image.new("RGB", (20, 20)).save(sub / "more.png")
        Path(self.settings.db_path()).write_bytes(b"PK\x03\x04truncated")
        self.win.reload()
        self.wait_for(lambda: self.viewer.mode == "folders")
        self.wait_for(lambda: self.win.classifier.status.text())
        self.viewer.open_at(self.viewer.combo.findData("extra") - 1)
        self.assertEqual(self.viewer.image_files, [sub / "more.png"])
        self.viewer.navigate_back()
        self.assertEqual(self.viewer.mode, "folders")
