"""提示卡的关闭方式：往屏幕边缘拖过关闭线 / 快速一甩关闭；没拖够回原位；点一下原地淡出；底边倒计时线。"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qa_native_design import load_ui  # noqa: E402


class SwipeToastTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp = tempfile.TemporaryDirectory()
        from pathlib import Path
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import QPointF, Qt, QAbstractAnimation
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.QPointF, cls.Qt, cls.QMouseEvent, cls.QTest = QPointF, Qt, QMouseEvent, QTest
        cls.Animation = QAbstractAnimation

    def setUp(self):
        self.app.setProperty("reduceMotion", False)
        self.toast = self.ui.Toast()
        self.toast.popup("测试", "1000 Hz", "仅演示", True, 10, "右下角")
        self.toast.finish_motion()

    def tearDown(self):
        self.toast.anim.stop()
        self.toast.timer.stop()
        self.toast.hide()
        self.toast.deleteLater()
        self.app.processEvents()

    def send(self, kind, gy, buttons=None):
        Qt = self.Qt
        t = self.toast
        local = self.QPointF(20, 20)
        glob = self.QPointF(t.x() + 20, gy)
        btn = Qt.LeftButton if kind != self.QMouseEvent.Type.MouseMove else Qt.NoButton
        held = Qt.LeftButton if kind != self.QMouseEvent.Type.MouseButtonRelease else Qt.NoButton
        e = self.QMouseEvent(kind, local, glob, btn, held, Qt.NoModifier)
        {self.QMouseEvent.Type.MouseButtonPress: t.mousePressEvent,
         self.QMouseEvent.Type.MouseMove: t.mouseMoveEvent,
         self.QMouseEvent.Type.MouseButtonRelease: t.mouseReleaseEvent}[kind](e)

    def drag(self, distance, steps=6, pause_ms=0):
        T = self.QMouseEvent.Type
        y0 = self.toast.y() + 20
        self.send(T.MouseButtonPress, y0)
        for i in range(1, steps + 1):
            self.send(T.MouseMove, y0 + distance * i / steps)
        if pause_ms:
            self.QTest.qWait(pause_ms)
        self.send(T.MouseButtonRelease, y0 + distance)

    def wait_hidden(self):
        for _ in range(60):
            self.QTest.qWait(20)
            if not self.toast.isVisible():
                return
        self.fail("提示卡没有关掉")

    def test_drag_far_enough_dismisses(self):
        self.drag(80, pause_ms=150)  # 慢慢拖过关闭线再停住松手：也算
        self.assertTrue(self.toast._hiding)
        self.wait_hidden()

    def test_short_drag_returns(self):
        rest = self.toast._rest
        self.drag(15, pause_ms=150)
        self.assertFalse(self.toast._hiding)
        for _ in range(60):
            self.QTest.qWait(20)
            if self.toast.anim.state() != self.Animation.Running:
                break
        self.assertEqual(self.toast.pos(), rest)
        self.assertEqual(self.toast.timer.state(), self.Animation.Running)  # 倒计时接着走

    def test_upward_drag_does_not_move(self):
        T = self.QMouseEvent.Type
        y0 = self.toast.y() + 20
        self.send(T.MouseButtonPress, y0)
        self.send(T.MouseMove, y0 - 200)
        self.assertEqual(self.toast.y(), self.toast._rest.y(), "反方向拖不动")
        self.send(T.MouseButtonRelease, y0 - 200)
        self.assertFalse(self.toast._hiding)

    def test_click_fades_out_in_place(self):
        T = self.QMouseEvent.Type
        pos = self.toast.pos()
        y0 = self.toast.y() + 20
        self.send(T.MouseButtonPress, y0)
        self.send(T.MouseButtonRelease, y0)
        self.assertTrue(self.toast._hiding)
        for _ in range(50):  # 等到开始变淡（整套一起跑时界面线程偶尔被占住，别卡固定时间）
            self.QTest.qWait(10)
            if self.toast.windowOpacity() < 1.0 or not self.toast.isVisible():
                break
        self.assertEqual(self.toast.pos(), pos)  # 不移动
        self.assertTrue(self.toast.windowOpacity() < 1.0 or not self.toast.isVisible())
        self.wait_hidden()

    def test_holding_pauses_fuse(self):
        T = self.QMouseEvent.Type
        self.send(T.MouseButtonPress, self.toast.y() + 20)
        self.assertEqual(self.toast.timer.state(), self.Animation.Paused)
        self.toast.dismiss()  # 按着的时候时间到 / 外部关闭：等松手
        self.assertFalse(self.toast._hiding)

    def test_fuse_burns_down(self):
        start = self.toast.fuse
        self.QTest.qWait(200)
        self.assertLess(self.toast.fuse, start)
        self.assertFalse(self.toast.grab().isNull())

    def test_quick_throw_dismisses(self):
        T = self.QMouseEvent.Type
        y0 = self.toast.y() + 20
        self.send(T.MouseButtonPress, y0)
        self.send(T.MouseMove, y0 + 6)
        self.QTest.qWait(10)
        self.send(T.MouseMove, y0 + 26)  # 没到关闭线，但很快
        self.send(T.MouseButtonRelease, y0 + 26)
        self.assertLess(26, self.toast._close_line())
        self.assertTrue(self.toast._hiding)

    def test_fades_while_dragging(self):
        T = self.QMouseEvent.Type
        y0 = self.toast.y() + 20
        self.send(T.MouseButtonPress, y0)
        self.send(T.MouseMove, y0 + 30)
        near = self.toast.windowOpacity()
        self.send(T.MouseMove, y0 + 60)
        self.assertLess(self.toast.windowOpacity(), near, "越往外拖越淡")
        self.assertLess(near, 1.0)

    def test_top_position_swipes_up(self):
        self.toast.popup("测试", "1000 Hz", "仅演示", True, 10, "右上角")
        self.toast.finish_motion()
        self.assertEqual(self.toast._edge, -1)
        self.drag(-80, pause_ms=150)
        self.assertTrue(self.toast._hiding)


if __name__ == "__main__":
    unittest.main()
