"""界面按这台电脑上的设备显示：没见过的八宝 / Rakka / Arctis 不占位置，轮询率只列鼠标能设到的档。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class DeviceSeenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        for _ in range(100):  # 等演示设备的读数到
            QTest.qWait(100)
            if cls.w.dock_state()["keys"]:
                break

    @classmethod
    def tearDownClass(cls):
        cls.w.demo = True
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        # 当成一台什么固定型号设备都没见过的电脑（演示读数照样来，但演示模式不记「见过」）
        self.w.demo = False
        self.w.ui["seen_devices"] = []
        self.w.ui["mouse_max_rate"] = 0
        for sc in [self.w.raw["default"]] + self.w.raw["scene"]:
            for k in ("noise_mode", "keyboard_profile", "rakka_profile"):
                sc.pop(k, None)
        self.w._devices_known_changed()

    def tearDown(self):
        self.w.demo = True

    def keys(self):
        return [s["key"] for s in self.w.devices.specs(include_other=True)]

    def test_unseen_devices_take_no_space(self):
        keys = self.keys()
        for k in ("headset", "keyboard", "rakka"):
            self.assertNotIn(k, keys)
        self.assertTrue(any(k.startswith("mouse:") for k in keys))
        sp = self.w.scenes
        self.assertTrue(sp.prof["keyboard_profile"].card.isHidden())
        self.assertTrue(sp.prof["rakka_profile"].card.isHidden())
        self.assertTrue(sp.h_kb.isHidden())
        self.assertTrue(sp.c_noise.isHidden())
        self.assertFalse(sp.sonar_card.isHidden())  # Sonar 是软件，不按设备藏
        self.assertFalse(self.w.dock_state()["has_noise"])
        self.w.refresh_tray_menu()
        self.assertFalse(self.w.noise_menu.menuAction().isVisible())

    def test_seen_device_appears_and_is_remembered(self):
        self.w.mark_seen("rakka")
        self.assertIn("rakka", self.keys())
        self.assertNotIn("keyboard", self.keys())
        self.assertFalse(self.w.scenes.prof["rakka_profile"].card.isHidden())
        self.assertFalse(self.w.scenes.h_kb.isHidden())
        self.assertTrue(self.w.scenes.prof["keyboard_profile"].card.isHidden())
        self.assertIn("rakka", self.w.ui["seen_devices"])

    def test_scene_setting_keeps_card_visible(self):
        self.w.raw["scene"][0]["noise_mode"] = "anc"
        self.w._devices_known_changed()
        self.assertIn("headset", self.keys())
        self.assertFalse(self.w.scenes.c_noise.isHidden())
        self.assertTrue(self.w.dock_state()["has_noise"])

    def test_demo_shows_everything(self):
        self.w.demo = True
        self.w._devices_known_changed()
        for k in ("headset", "keyboard", "rakka"):
            self.assertIn(k, self.keys())
        self.assertEqual(self.w.rate_choices(), self.ui.RATES)

    def visible_rates(self):
        return [int(k) for k, it in self.w.scenes.seg.items.items() if not it.isHidden()]

    def test_rates_capped_to_seen_mice(self):
        w = self.w
        w.note_mouse_rates([{"brand": "ROG", "online": False, "rates": self.ui.RATES}])  # 休眠：不算
        self.assertEqual(w.ui["mouse_max_rate"], 0)
        self.assertEqual(w.rate_choices(), self.ui.RATES)
        w.note_mouse_rates([{"brand": "ROG", "online": True, "max_rate": 1000, "rates": [125, 250, 500, 1000]}])
        self.assertEqual(w.ui["mouse_max_rate"], 1000)
        w.scenes.list.setCurrentRow(2)  # 「办公与创作」1000 Hz
        self.assertEqual(self.visible_rates(), [125, 250, 500, 1000])
        w.scenes.list.setCurrentRow(1)  # 「FPS 竞技」已经设了 8000：照常显示
        self.assertEqual(self.visible_rates(), [125, 250, 500, 1000, 8000])
        w.note_mouse_rates([{"brand": "Pulsar", "online": True}])
        self.assertEqual(self.visible_rates(), self.ui.RATES)


if __name__ == "__main__":
    unittest.main()
