"""Presto 字标（2026-12-02 用户选的 C「斜切速度」）和提示卡标题字体。不弹窗，不碰硬件。

- 字标每个字母描边后必须一样高、一样宽（以前 P / R / T 的竖笔线头没伸到底，矮一截，用户一眼看出来）
- 字标填充不能有洞（描边轮廓自相重叠，奇偶填充会在笔画里留下一排小洞）
- 提示卡顶行是字标控件，标题是常规体（半透明窗口上 14 像素粗体会糊）
- 侧栏头部第一行固定是字标，状态写在第二行"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class WordmarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-wordmark-tests/data')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.ui.apply_font('Microsoft YaHei UI')

    def test_every_letter_same_box(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPainterPathStroker
        st = QPainterPathStroker()
        st.setWidth(2)
        st.setCapStyle(Qt.FlatCap)
        st.setJoinStyle(Qt.MiterJoin)
        st.setMiterLimit(4)
        for d in self.ui._WM_GLYPHS:
            r = st.createStroke(self.ui._wm_parse(d)).boundingRect()
            with self.subTest(glyph=d):
                self.assertAlmostEqual(r.top(), 0, places=3)
                self.assertAlmostEqual(r.bottom(), 10, places=3)
                self.assertAlmostEqual(r.left(), 0, places=3)
                self.assertAlmostEqual(r.right(), 7, places=3)

    def test_letters_have_no_holes(self):
        """字母笔画中间的点都应该在填充里（奇偶填充时拐角重叠处会变成洞）。"""
        import math
        from PySide6.QtCore import QPointF
        letters = self.ui._wordmark_shapes()[0]
        t = math.tan(math.radians(12))
        # 整体左移量 = 倾斜后速度线最左点（每道线左下角）
        left = min(7.4 - length - t * (y + 0.8) for y, length in self.ui._WM_SPEED)
        # P 的竖笔中线：倾斜前 x = 10.5 + 1；E 的中横：倾斜前 y = 5
        e_x = 10.5 + 2 * (7 + 2.4)
        for name, (x, y) in {"P 竖笔上": (11.5, 2.0), "P 竖笔中": (11.5, 5.0), "P 竖笔下": (11.5, 8.5),
                             "E 中横": (e_x + 3.0, 5.0), "O 右竖": (10.5 + 5 * (7 + 2.4) + 6, 5.0)}.items():
            with self.subTest(where=name):
                self.assertTrue(letters.contains(QPointF(x - t * y - left, y)), name)

    def test_wordmark_width_positive_and_scales(self):
        w1, w2 = self.ui.wordmark_width(9, 1.0), self.ui.wordmark_width(13, 1.0)
        self.assertGreater(w1, 30)
        self.assertGreater(w2, w1)

    def test_toast_head_is_wordmark_and_title_regular(self):
        from PySide6.QtGui import QFont
        for size in ('迷你', '标准', '大'):
            t = self.ui.Toast(size, '不透明', 1.0)
            with self.subTest(size=size):
                self.assertIsInstance(t.app, self.ui.Wordmark)
                self.assertEqual(t.title.font().weight(), QFont.Normal)
                self.assertEqual(t.title.font().pixelSize(), self.ui.tk.F_BODY + (1 if size == '大' else 0))
            t.deleteLater()

    def test_device_toast_head_is_wordmark(self):
        t = self.ui.DeviceToast('大', '不透明', 1.0)
        self.assertIsInstance(t.app, self.ui.Wordmark)
        t.deleteLater()


if __name__ == '__main__':
    unittest.main()
