"""场景列表手势（SceneList）：拖动排序、左滑露出「复制 / 删除」、Delete 删除。
（文件名是碎纸机时期留下的；2026-12-16 碎纸机去掉，手势改成自己设计的。）鼠标事件走真的 QTest，不直接改内部状态。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class SceneListTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QEvent, cls.QPointF, cls.Qt, cls.QMouseEvent, cls.QTest = QEvent, QPointF, Qt, QMouseEvent, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.switchTo(cls.w.scenes)
        cls.w.resize(1400, 1000)  # 离屏屏幕只有 800×600：放大，别落到窄布局（窄布局不提供手势）
        QTest.qWait(300)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        self.app.setProperty("reduceMotion", False)
        self.sp, self.ls = self.w.scenes, self.w.scenes.list
        self.assertFalse(self.sp._compact_editor, "测试要在宽布局下跑")
        self.fill(4)

    def tearDown(self):
        self.ls.reset_gesture()

    def fill(self, n):
        self.ls.reset_gesture()
        self.w.raw["scene"] = [{"name": f"场景{i}", "processes": [f"p{i}.exe"]} for i in range(1, n + 1)]
        self.sp.refresh(1)
        self.QTest.qWait(30)

    def names(self):
        return [s["name"] for s in self.w.raw["scene"]]

    def center(self, row):
        return self.QPointF(self.ls.visualItemRect(self.ls.item(row)).center())

    def mouse(self, kind, pos):
        Qt, T = self.Qt, self.QEvent
        t = {"press": T.MouseButtonPress, "move": T.MouseMove, "release": T.MouseButtonRelease}[kind]
        vp = self.ls.viewport()
        e = self.QMouseEvent(t, pos, self.QPointF(vp.mapToGlobal(pos.toPoint())), Qt.NoButton if kind == "move" else Qt.LeftButton,
                             Qt.NoButton if kind == "release" else Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(vp, e)

    def drag(self, row, dx, dy, release=True, steps=8):
        a = self.center(row)
        self.mouse("press", a)
        for k in range(1, steps + 1):
            self.mouse("move", self.QPointF(a.x() + dx * k / steps, a.y() + dy * k / steps))
        if release:
            self.mouse("release", self.QPointF(a.x() + dx, a.y() + dy))

    def click(self, pos):
        self.mouse("press", pos)
        self.mouse("release", pos)

    def settle(self, done=None, tries=100):
        done = done or (lambda: not self.ls.busy())
        for _ in range(tries):
            if done():
                return
            self.QTest.qWait(10)
        self.fail("动画一直没结束")

    def open_row(self, row):
        self.drag(row, -120, 0)
        self.settle(lambda: self.ls.is_open() and not self.ls._slide.running())

    # ---- 排序 ----
    def test_fixed_rows_are_not_movable(self):
        self.assertFalse(self.sp._row_movable(0))
        self.assertFalse(self.sp._row_movable(self.sp.auto_row()))
        self.drag(0, 0, 150)
        self.assertEqual(self.ls.mode, "")
        self.assertEqual(self.names(), ["场景1", "场景2", "场景3", "场景4"])

    def test_drag_down_reorders(self):
        dy = self.center(3).y() - self.center(1).y()
        self.drag(1, 0, dy, release=False)
        self.assertEqual(self.ls.mode, "drag")
        self.assertEqual(self.ls._slot, 3)
        self.QTest.qWait(250)
        self.assertLess(self.ls._shift[2].value, 0, "越过的行往上让开")
        self.assertFalse(self.ls.viewport().grab().isNull())
        self.mouse("release", self.QPointF(self.center(1).x(), self.center(3).y()))
        self.settle()
        self.assertEqual(self.names(), ["场景2", "场景3", "场景1", "场景4"])
        self.assertEqual(self.sp.sel, 3, "选中的还是被拖的那个场景")

    def test_drag_up_reorders(self):
        self.drag(4, 0, self.center(2).y() - self.center(4).y())
        self.settle()
        self.assertEqual(self.names(), ["场景1", "场景4", "场景2", "场景3"])

    def test_drag_stays_between_fixed_rows(self):
        self.drag(2, 0, -900)
        self.settle()
        self.assertEqual(self.names(), ["场景2", "场景1", "场景3", "场景4"], "不会跑到「默认」上面")
        self.drag(1, 0, 900)
        self.settle()
        self.assertEqual(self.names(), ["场景1", "场景3", "场景4", "场景2"], "不会跑到「游戏（自动识别）」下面")

    def test_small_move_is_just_a_click(self):
        self.drag(2, 3, 3)
        self.assertFalse(self.ls.busy())
        self.assertEqual(self.sp.sel, 2)
        self.drag(2, 0, 20)  # 拖了一点又放下：回原位
        self.settle()
        self.assertEqual(self.names(), ["场景1", "场景2", "场景3", "场景4"])

    def test_escape_cancels_drag(self):
        self.drag(1, 0, self.center(3).y() - self.center(1).y(), release=False)
        self.QTest.keyClick(self.ls, self.Qt.Key_Escape)
        self.settle()
        self.assertEqual(self.names(), ["场景1", "场景2", "场景3", "场景4"])
        self.mouse("release", self.center(3))
        self.assertFalse(self.ls.busy())

    def test_drag_near_edge_scrolls(self):
        self.fill(30)
        bar = self.ls.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.ls.scrollToTop()
        a = self.center(1)
        self.mouse("press", a)
        self.mouse("move", self.QPointF(a.x(), a.y() + 20))
        self.mouse("move", self.QPointF(a.x(), self.ls.viewport().height() - 4))
        before = self.ls._slot
        self.settle(lambda: bar.value() == bar.maximum(), 600)
        self.assertGreater(self.ls._slot, before, "滚动时位置跟着往下走")
        self.mouse("release", self.QPointF(a.x(), self.ls.viewport().height() - 4))
        self.settle()
        self.assertNotEqual(self.names()[0], "场景1")
        self.assertEqual(sorted(self.names()), sorted(f"场景{i}" for i in range(1, 31)), "一个没多一个没少")

    # ---- 左滑 ----
    def test_short_swipe_closes(self):
        self.drag(1, -20, 0)
        self.settle()
        self.assertEqual(len(self.names()), 4)

    def test_swipe_never_deletes_by_itself(self):
        self.drag(2, -235, 0)
        self.settle(lambda: self.ls.is_open() and not self.ls._slide.running())
        self.assertEqual(self.ls._slide.value, self.ls.panel_width(), "滑到底也只是打开")
        self.assertEqual(len(self.names()), 4)

    def test_swipe_then_copy(self):
        self.open_row(1)
        self.assertFalse(self.ls.viewport().grab().isNull())
        self.click(self.ls.button_rects()["copy"].center())
        self.assertEqual(self.names(), ["场景1", "场景1 副本", "场景2", "场景3", "场景4"])
        self.assertEqual(self.w.raw["scene"][1]["processes"], ["p1.exe"])
        self.assertFalse(self.ls.busy())

    def test_swipe_then_delete_can_undo(self):
        self.open_row(4)
        self.click(self.ls.button_rects()["delete"].center())
        self.assertEqual(self.ls.mode, "fold")
        self.settle()
        self.assertEqual(self.names(), ["场景1", "场景2", "场景3"])

    def test_release_outside_button_does_nothing(self):
        self.open_row(3)
        self.mouse("press", self.ls.button_rects()["delete"].center())
        self.mouse("release", self.center(1))
        self.assertTrue(self.ls.is_open())
        self.assertEqual(len(self.names()), 4)

    def test_tap_elsewhere_or_push_back_closes(self):
        self.open_row(2)
        self.click(self.center(4))
        self.settle()
        self.assertEqual(self.sp.sel, 2, "这一下只是关上，不换选中")
        self.open_row(2)
        a = self.QPointF(20, self.center(2).y())
        self.mouse("press", a)
        for dx in (10, 40, 90):
            self.mouse("move", self.QPointF(a.x() + dx, a.y()))
        self.mouse("release", self.QPointF(a.x() + 90, a.y()))
        self.settle()
        self.open_row(2)
        self.click(a)
        self.settle()
        self.assertEqual(len(self.names()), 4)

    # ---- 删除 ----
    def test_delete_key(self):
        self.ls.setCurrentRow(3)
        self.QTest.keyClick(self.ls, self.Qt.Key_Delete)
        self.assertTrue(self.ls.busy())
        self.QTest.keyClick(self.ls, self.Qt.Key_Delete)  # 正在收起时再按：不多删
        self.settle()
        self.assertEqual(self.names(), ["场景1", "场景2", "场景4"])
        self.ls.setCurrentRow(0)
        self.QTest.keyClick(self.ls, self.Qt.Key_Delete)
        self.assertEqual(len(self.names()), 3, "「默认」删不掉")

    def test_rebuild_in_the_middle_is_safe(self):
        """拖到一半 / 正在收起时列表被重建（别处改了设置）：手势作废，不会删错、排错。"""
        self.drag(1, 0, 150, release=False)
        self.sp.refresh(1)
        self.assertFalse(self.ls.busy())
        self.mouse("release", self.center(2))
        self.ls.remove_row(2)
        self.sp.refresh(1)
        self.QTest.qWait(300)
        self.assertEqual(self.names(), ["场景1", "场景2", "场景3", "场景4"])

    def test_reduced_motion_is_immediate(self):
        self.app.setProperty("reduceMotion", True)
        self.ls.setCurrentRow(1)
        self.QTest.keyClick(self.ls, self.Qt.Key_Delete)
        self.assertEqual(self.names(), ["场景2", "场景3", "场景4"])
        self.drag(1, 0, self.center(2).y() - self.center(1).y())
        self.assertEqual(self.names(), ["场景3", "场景2", "场景4"])
        self.assertFalse(self.ls.busy())

    def test_compact_layout_has_no_gestures(self):
        self.ls.set_gestures(False)
        self.addCleanup(self.ls.set_gestures, True)
        self.drag(2, -120, 0)
        self.assertFalse(self.ls.busy())


if __name__ == "__main__":
    unittest.main()
