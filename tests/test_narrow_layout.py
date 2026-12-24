"""窗口最窄（最小宽度）和默认宽度时，每一页、每台设备的详情都放得下：内容不比可见区域宽（以前手柄页在默认 1240 宽也被裁掉右边）。
另外检查几处窄布局：概览状态卡把「切换方式」挪到左栏、详情展台收窄产品区、续航页卡片 2 列、手柄编辑区上下排。真实 Qt，演示配置，不碰硬件。"""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qa_native_design import load_ui


class NarrowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-narrow-tests'
        cls.ui = load_ui(scratch / 'data')
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QSystemTrayIcon
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() == 'offscreen':
            # 离屏平台没有中文字体，字宽偏大很多（续航页在 1240 宽也算出 1384），量出来的宽度不可信
            raise unittest.SkipTest('要真实字体量宽度：离屏平台跳过（windows 平台 + WA_DontShowOnScreen 不弹窗）')
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setProperty('reduceMotion', True)
        cls.ui.apply_font('Microsoft YaHei UI')
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'),
                       patch.object(cls.ui.AppIcons, 'scan'),
                       patch.object(QSystemTrayIcon, 'show'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for item in cls.patches:
            item.start()
        cls.window = cls.ui.MainWindow(demo=True)
        cls.window.setAttribute(Qt.WA_DontShowOnScreen, True)
        cls.window.resize(1240, 900)
        cls.window.show()
        cls.window.ctl.read_mouse()
        cls.window.ctl.read_headset()
        QTest.qWait(1500)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(1000)
        cls.window.dirty = False
        cls.window.quit_app(external=True)
        cls.app.processEvents()
        for item in reversed(cls.patches):
            item.stop()

    def pages(self):
        w = self.window
        yield '概览', (lambda: w.switchTo(w.home)), w.home
        yield '续航', (lambda: w.switchTo(w.battery)), w.battery
        yield '设置', (lambda: w.switchTo(w.settings)), w.settings
        for key, page in w.devices.details.items():
            yield key, (lambda k=key: (w.switchTo(w.devices), w.devices.open_detail(k))), page

    def check_fits(self, width):
        w = self.window
        w.resize(width, 900)
        self.QTest.qWait(300)
        for name, go, page in self.pages():
            with self.subTest(width=width, page=name):
                go()
                self.QTest.qWait(250)
                need = page.view.minimumSizeHint().width()
                self.assertLessEqual(need, page.viewport().width(), f"{name} 内容比可见区域宽，右边会被裁掉")

    def test_every_page_fits_at_minimum_width(self):
        self.check_fits(self.window.minimumWidth())

    def test_every_page_fits_at_default_width(self):
        self.check_fits(1240)

    def test_narrow_variants_kick_in(self):
        w = self.window
        w.resize(w.minimumWidth(), 900)
        w.switchTo(w.home)
        self.QTest.qWait(300)
        self.assertLessEqual(w.home.status._cols * w.home.status.MIN_COL, w.home.status.width(), "状态行：放不下就换行")
        w.switchTo(w.battery)
        self.QTest.qWait(300)
        self.assertEqual(w.battery._cols, 2)
        w.switchTo(w.devices)
        w.devices.open_detail('gamepad')
        self.QTest.qWait(300)
        card = w.devices.gamepad_card
        rail = w.devices.stack.currentWidget().selector
        self.assertTrue(rail.tiles['gamepad'].name.isVisible(), "选中的设备写着名字")
        self.assertFalse(rail.tiles['headset'].name.isVisible(), "没选中的只留产品图")
        self.assertLessEqual(max(x.geometry().right() for x in rail.tiles.values()), rail.width())
        self.assertTrue(card.findChild(self.ui.HeroPanel)._narrow)
        test_panel = card.findChild(self.ui.PadTestPanel)
        self.assertTrue(test_panel.body_row.vertical(), "手柄测试：线框图和摇杆上下排")
        w.resize(1240, 900)
        w.switchTo(w.home)
        self.QTest.qWait(300)
        self.assertGreaterEqual(w.home.status._cols, 3)

    def test_fit_caption_elides_and_keeps_full_text(self):
        from PySide6.QtCore import Qt
        lbl = self.ui.fit_caption(None, '更新于 15:08（演示数据）')
        lbl.setAttribute(Qt.WA_DontShowOnScreen, True)
        lbl.show()
        lbl.resize(40, 20)
        self.QTest.qWait(50)
        self.assertEqual(lbl.text(), '更新于 15:08（演示数据）')
        self.assertTrue(lbl.toolTip())
        self.assertLess(lbl.minimumSizeHint().width(), lbl.sizeHint().width())
        lbl.resize(lbl.sizeHint().width() + 4, 20)
        self.QTest.qWait(50)
        self.assertEqual(lbl.toolTip(), '')
        lbl.deleteLater()

    def test_tiles_split_evenly(self):
        grid = self.window.home.tiles
        n = len(grid.specs)
        self.assertGreater(n, 6, '演示数据 7 台设备')
        self.window.resize(1240, 900)
        self.window.switchTo(self.window.home)
        self.QTest.qWait(300)
        self.assertEqual(grid.cols, 7, '7 台排一行')


if __name__ == '__main__':
    unittest.main()
