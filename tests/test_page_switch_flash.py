"""点左侧菜单换页不闪（2026-12-16 用户）：遮罩从第一帧就是内容区的底色；停稳后淡出，画面和真页面一直一样。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class PageSwitchFlashTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.Qt, cls.QTest = Qt, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setProperty("reduceMotion", False)
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求"))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.resize(1240, 900)
        QTest.qWait(2500)

    @classmethod
    def tearDownClass(cls):
        cls.ui.setTheme(cls.ui.Theme.LIGHT)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def shot(self, vp):
        from PySide6.QtCore import QPoint, QRect
        return self.w.grab(QRect(vp.mapTo(self.w, QPoint(0, 0)), vp.size())).toImage()

    def diff(self, a, b):
        from PySide6.QtGui import QImage
        out = []
        for im in (a, b):
            small = im.scaled(40, 30, self.Qt.IgnoreAspectRatio, self.Qt.SmoothTransformation)
            small = small.convertToFormat(QImage.Format_RGBA8888)  # 先留住引用再读：临时图片读到一半会被释放
            out.append(bytes(small.constBits()))
        return sum(abs(x - y) for x, y in zip(*out)) / len(out[0])

    def check(self, page):
        w = self.w
        w.switchTo(page)
        ov = w._reveal_overlay
        first = ov.bg.name()
        for _ in range(200):
            if ov.items:
                break
            self.QTest.qWait(5)
        self.assertTrue(ov.items)
        self.assertEqual(first, ov.bg.name(), "第一帧的底色就要对")
        ov.ticker.stop()
        ov.now = ov.total  # 停稳、还没开始淡出
        ov.setAttribute(self.Qt.WA_OpaquePaintEvent, False)
        settled = self.shot(ov.viewport)
        ov.now = ov.total + ov.fade / 2  # 淡出到一半
        half = self.shot(ov.viewport)
        ov.finish()
        real = self.shot(ov.viewport)
        self.assertLess(self.diff(half, real), self.diff(settled, real) + 0.3, "淡出时不能离真页面更远")

    def test_every_menu_page(self):
        w = self.w
        for theme in (self.ui.Theme.DARK, self.ui.Theme.LIGHT):
            self.ui.setTheme(theme)
            self.w.switchTo(w.settings)  # 场景页现在是第一页：先离开，切回去才有换页
            self.QTest.qWait(400)
            for page in (w.scenes, w.devices, w.battery, w.home):
                with self.subTest(theme=theme, page=page.objectName()):
                    self.check(page)
                self.QTest.qWait(100)


if __name__ == "__main__":
    unittest.main()
