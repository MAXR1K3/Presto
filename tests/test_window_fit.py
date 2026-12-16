"""打开窗口时自动排成最佳尺寸：概览一屏放得下（含记满的「最近切换」）、不超出屏幕、居中。真实 Qt，演示配置，不碰硬件。"""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qa_native_design import load_ui


class WindowFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-window-fit-tests'
        cls.ui = load_ui(scratch / 'data')
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QRect, cls.QTest = QRect, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setProperty('reduceMotion', True)
        cls.ui.apply_font('Microsoft YaHei UI')
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'),
                       patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for item in cls.patches:
            item.start()
        cls.window = cls.ui.MainWindow(demo=True)
        cls.window.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.window.ctl.read_mouse()
        cls.window.ctl.read_headset()
        QTest.qWait(1500)
        cls.window.info_timer.stop()
        for item in (patch.object(cls.window.ctl, 'read_mouse'), patch.object(cls.window.ctl, 'read_headset')):
            item.start()
            cls.patches.append(item)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(1500)  # 等后台扫描线程回来，免得窗口关了它才发信号
        cls.window.dirty = False
        cls.window.quit_app(external=True)
        cls.app.processEvents()
        for item in reversed(cls.patches):
            item.stop()

    def reopen(self, avail=None):
        w = self.window
        w.hide()
        w.resize(800, 600)  # 上次被拖成别的尺寸
        if avail is None:
            w.present()
        else:
            w.showNormal()
            w.fit_to_content(avail)
            w._auto_sized = False  # 模拟的屏幕：别让后面到的设备读数按真实屏幕再排一次
        self.QTest.qWait(250)

    def scroll_max(self):
        self.window.switchTo(self.window.home)
        self.QTest.qWait(150)
        return self.window.home.verticalScrollBar().maximum()

    def fill_history(self):
        h = self.window.home.history
        while len(h.rows) < h.MAX:
            h.add('10:00:00', 'FPS 竞技', 'cs2.exe', '1000 → 8000 Hz', 8000, False, '降噪 主动降噪')
        self.QTest.qWait(150)

    def test_1_reopen_restores_best_size_and_fits_full_history(self):
        # 等演示设备的读数都到（「另外连接着…」那行字晚到会让概览多 30 像素，窗口跟着长高，两次尺寸就不一样）
        for _ in range(40):
            self.QTest.qWait(100)
            if self.window.home.other_mice.text() and self.window.home.tiles.specs:
                break
        self.reopen()
        w = self.window
        avail = w.screen().availableGeometry()
        self.assertTrue(avail.contains(w.frameGeometry()) or w.height() <= avail.height(), '不能超出屏幕')
        self.assertEqual(self.scroll_max(), 0, '刚打开：概览不出滚动条')
        self.fill_history()
        self.assertEqual(self.scroll_max(), 0, '「最近切换」记满后也不出滚动条（预留了位置）')
        size = w.size()
        self.reopen()
        self.assertEqual(w.size(), size, '每次打开尺寸一致，不受上次拖动影响')
        from ui_kit import NavigationDisplayMode
        self.assertEqual(w.navigationInterface.displayMode, NavigationDisplayMode.EXPAND,
                         '上次拖窄过，重新打开时左侧导航也要展开')

    def test_2_small_screen_clamped_and_centered(self):
        avail = self.QRect(0, 0, 1366, 728)  # 1366×768 笔记本减任务栏
        self.reopen(avail)
        g = self.window.geometry()
        self.assertLessEqual(g.width(), avail.width())
        self.assertLessEqual(g.height(), avail.height())
        self.assertLessEqual(abs(g.center().x() - avail.center().x()), 2)
        self.assertLessEqual(abs(g.center().y() - avail.center().y()), 2)

    def test_3_tall_screen_not_stretched(self):
        avail = self.QRect(0, 0, 2560, 1400)
        self.reopen(avail)
        need = self.window.best_geometry(avail).height()
        self.assertLess(self.window.height(), avail.height() - 100, '内容不多时不撑满屏幕')
        self.assertEqual(self.window.height(), need)
        self.assertEqual(self.window.width(), self.ui.tk.WINDOW_W)


class LateContentTests(WindowFitTests):
    """打开后设备读数才到、概览多出内容时补一次尺寸；用户自己拖过就不动。"""

    def test_1_reopen_restores_best_size_and_fits_full_history(self):
        pass  # 父类已测

    test_2_small_screen_clamped_and_centered = test_3_tall_screen_not_stretched = test_1_reopen_restores_best_size_and_fits_full_history

    def grow(self, px):
        from PySide6.QtWidgets import QWidget
        filler = QWidget(self.window.home.view)
        filler.setFixedHeight(px)
        self.window.home.vbox.insertWidget(1, filler)
        self.window.devices.changed.emit()
        self.QTest.qWait(250)
        return filler

    def test_late_tiles_refit_once(self):
        self.reopen()
        h0 = self.window.height()
        avail = self.window.screen().availableGeometry()
        filler = self.grow(60)
        try:
            self.assertGreaterEqual(self.window.height(), min(h0 + 60, avail.height() - 2 * self.ui.tk.S6))
            self.assertEqual(self.scroll_max(), 0)
        finally:
            filler.deleteLater()

    def test_user_resize_respected(self):
        self.reopen()
        self.window.resize(self.window.width(), self.window.height() - 120)  # 用户拖矮
        self.QTest.qWait(150)
        h = self.window.height()
        filler = self.grow(60)
        try:
            self.assertEqual(self.window.height(), h, '用户拖过的尺寸不自动改')
        finally:
            filler.deleteLater()


if __name__ == '__main__':
    unittest.main()
