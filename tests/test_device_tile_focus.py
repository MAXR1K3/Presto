"""设备页瓦片：点了别的设备后只有一个瓦片亮框（焦点不会跳到新页面的第一个瓦片）；键盘焦点框和「选中」分开画。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TileFocusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-tile-focus-tests/data')
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.Qt, cls.QTest = Qt, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.present()
        cls.w.activateWindow()
        for read in (cls.w.ctl.scan_devices, cls.w.ctl.read_mouse, cls.w.ctl.read_headset, lambda: cls.w.ctl.read_kb("keyboard")):
            read()
        QTest.qWait(1500)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def lit(self):
        page = self.w.devices.stack.currentWidget()
        # 旧版本只要有焦点就画黄框（没有 _kbd_focus）
        return [k for k, t in page.selector.tiles.items() if t.selected or (t.hasFocus() and getattr(t, "_kbd_focus", True))]

    def test_clicking_other_device_lights_one_tile(self):
        from PySide6.QtCore import QPoint
        w = self.w
        w.switchTo(w.devices)
        self.QTest.qWait(300)
        for key in ("keyboard", "headset", "mic"):
            page = w.devices.stack.currentWidget()
            tile = page.selector.tiles.get(key)
            if tile is None:
                continue
            self.QTest.mouseClick(tile, self.Qt.LeftButton, pos=QPoint(30, 30))
            self.QTest.qWait(300)
            new = w.devices.stack.currentWidget()
            self.assertEqual(self.lit(), [key])
            focused = [k for k, t in new.selector.tiles.items() if t.hasFocus()]
            self.assertIn(focused, ([], [key]), "焦点要么不在瓦片上，要么就在选中的那个上")

    def test_focus_ring_only_for_keyboard(self):
        tile = next(iter(self.w.devices.stack.currentWidget().selector.tiles.values()))
        tile.setFocus(self.Qt.MouseFocusReason)
        self.assertFalse(tile._kbd_focus)
        tile.clearFocus()  # 已有焦点时再 setFocus 不会再收到 focusIn
        tile.setFocus(self.Qt.TabFocusReason)
        if tile.hasFocus():  # 离屏平台上窗口可能没激活，拿不到焦点时跳过
            self.assertTrue(tile._kbd_focus)


if __name__ == "__main__":
    unittest.main()
