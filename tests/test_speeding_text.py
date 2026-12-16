"""提示卡大字「速度模糊换数」（参照 React Bits Pro 的 Speeding Text）：1000 → 4000 Hz 从旧值数到新值，越快越糊，停下变清楚。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class SpeedingTextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-speeding-tests/data')
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.made = []

    @classmethod
    def tearDownClass(cls):
        for t in cls.made:
            t.close()

    def setUp(self):
        self.app.setProperty("reduceMotion", None)

    def toast(self, size="标准"):
        t = self.ui.Toast(size)
        self.made.append(t)
        return t

    def test_counts_from_old_to_new_and_ends_sharp(self):
        t = self.toast()
        t.popup("已切换到「FPS」", "1000 → 4000 Hz", "cs2.exe", True, 3, "右下角")
        self.assertEqual(t.rate.text(), "4000 Hz", "停下只留结果")
        self.assertIsNotNone(t.rate._spd)
        self.assertEqual(t.rate.speed_state()[0], 1000, "开始前先显示旧值")
        seen = []
        for _ in range(40):
            self.QTest.qWait(30)
            if t.rate._spd is None:
                break
            seen.append(t.rate.speed_state())
        self.assertIsNone(t.rate._spd, "数完就停")
        values = [v for v, _s in seen]
        self.assertEqual(values, sorted(values), "一路往上数")
        self.assertTrue(any(1000 < v < 4000 for v in values), "中途经过中间的数")
        moving = [s for v, s in seen if v > 1000]
        self.assertGreater(moving[0], moving[-1], "先快后慢：开始时最糊")

    def test_counts_down_and_widens_for_more_digits(self):
        t = self.toast("迷你")
        t.popup("已切换", "8000 → 125 Hz", "", True, 3, "右下角")
        self.assertEqual(t.rate.text(), "125 Hz")
        fm = t.rate.fontMetrics()
        self.assertGreaterEqual(t.rate.minimumWidth(), fm.horizontalAdvance("8000 Hz"), "数到中途 4 位数也放得下")
        t.rate.stop_speed()

    def test_reduce_motion_and_plain_values(self):
        self.app.setProperty("reduceMotion", True)
        t = self.toast()
        t.popup("已切换", "1000 → 4000 Hz", "", True, 3, "右下角")
        self.assertIsNone(t.rate._spd, "系统关了动画：直接显示结果")
        self.assertEqual(t.rate.text(), "4000 Hz")
        self.app.setProperty("reduceMotion", None)
        t.popup("鼠标电量低", "12%", "", False, 3, "右下角")
        self.assertIsNone(t.rate._spd, "没有「→」的大字不数")
        self.assertEqual(t.rate.text(), "12%")

    def test_paints_every_phase(self):
        """每个阶段都能画（拖影、前倾、光晕、不透明材质）。"""
        for material in ("液态玻璃", "不透明"):
            t = self.ui.Toast("大", material)
            self.made.append(t)
            t.popup("已切换", "500 → 8000 Hz", "", True, 3, "右下角")
            for _ in range(8):
                t.rate.grab()
                self.QTest.qWait(60)


if __name__ == "__main__":
    unittest.main()
