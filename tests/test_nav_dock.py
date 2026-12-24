"""底栏：现在用哪个场景 + 快捷控制（自动切换 / 固定场景 / 耳机降噪）+ 电量。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class NavDockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QPointF, cls.Qt, cls.QMouseEvent, cls.QTest = QPointF, Qt, QMouseEvent, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.resize(1300, 900)
        for _ in range(100):  # 等演示设备的读数到（后台线程，整套一起跑时可能慢）
            QTest.qWait(100)
            st = cls.w.dock_state()
            if st["rows"] and st["keys"]:
                break

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def click(self, key):
        dock = self.w.nav_dock
        dock.grab()  # 画一次才有点击区域
        rect = next(r for r, k in dock.hits if k == key)
        pos = rect.center()
        e = self.QMouseEvent(self.QMouseEvent.Type.MouseButtonRelease, pos, dock.mapToGlobal(pos.toPoint()).toPointF(),
                             self.Qt.LeftButton, self.Qt.NoButton, self.Qt.NoModifier)
        dock.mouseReleaseEvent(e)

    def test_dock_is_at_the_bottom_of_every_page(self):
        dock = self.w.nav_dock
        for page in (self.w.scenes, self.w.home, self.w.devices, self.w.battery, self.w.settings):
            self.w.switchTo(page)
            self.QTest.qWait(50)
            self.assertTrue(dock.isVisible())
            self.assertEqual(dock.geometry().bottom(), self.w.rect().bottom())
            self.assertLessEqual(self.w.stackedWidget.geometry().bottom(), dock.geometry().top())

    def test_state_lists_wireless_and_keyboards(self):
        st = self.w.dock_state()
        names = [r["name"] for r in st["rows"]]
        self.assertIn("耳机", names)
        for r in st["rows"]:
            self.assertTrue(0 <= r["pct"] <= 100)
            self.assertNotIn("约 约", r["extra"])
        self.assertTrue(st["keys"])

    def test_toggle_run(self):
        before = self.w.ctl.running
        self.click("run")
        self.assertEqual(self.w.ctl.running, not before)
        self.click("run")
        self.assertEqual(self.w.ctl.running, before)

    def test_noise_buttons_call_set_noise(self):
        self.w.refresh_dock()
        if not self.w.nav_dock.st["headset"]:
            self.skipTest("演示耳机没连上")
        with patch.object(self.w.ctl, "set_headset_mode") as m:
            self.click("noise:transparency")
        m.assert_called_once_with("transparency")
        self.assertEqual(self.w.noise_now(), "transparency")

    def test_pin_toggle(self):
        if not self.w.ctl.running:
            self.w.ctl.toggle()
        self.QTest.qWait(300)
        self.w.refresh_dock()
        if self.w.ctl.current_scene is None:
            self.skipTest("还没有当前场景")
        self.click("pin")
        self.assertTrue(self.w.ctl.pinned_name)
        self.click("pin")
        self.assertFalse(self.w.ctl.pinned_name)

    def test_battery_card_opens_battery_page(self):
        self.w.refresh_dock()
        self.click("battery")
        self.assertIs(self.w.stackedWidget.currentWidget(), self.w.battery)

    def test_low_battery_row(self):
        dock = self.w.nav_dock
        dock.set_state({"rows": [{"icon": "mouse", "name": "鼠标", "extra": "", "pct": 9, "low": True}], "keys": ""})
        self.assertFalse(dock.grab().isNull())
        self.w.refresh_dock()

    def test_narrow_keeps_buttons(self):
        self.w.resize(760, 640)
        self.addCleanup(self.w.resize, 1300, 900)
        self.QTest.qWait(100)
        dock = self.w.nav_dock
        dock.set_status("valorant-win64-shipping.exe 在前台，正在用「FPS 竞技」")
        dock.grab()
        keys = [k for _r, k in dock.hits]
        self.assertIn("run", keys, "窄窗口先收起降噪和电量，暂停按钮一直在")
        self.assertNotIn("battery", keys)
        rects = [r for r, _k in dock.hits]
        self.assertFalse(any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:]))

if __name__ == "__main__":
    unittest.main()
