"""界面组件（ui_kit.py）自己的行为：信号什么时候发、键盘 / 滚轮、弹出层、主题切换，以及不再依赖 Fluent Widgets。"""
from __future__ import annotations

import gc
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class NoOldLibraryTest(unittest.TestCase):
    def test_not_imported_anywhere(self):
        for f in [*ROOT.glob("*.py"), *ROOT.glob("*.pyw"), *(ROOT / "tests").glob("*.py")]:
            src = f.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*(?:from|import)\s+qfluentwidgets", src, re.M), f.name)
        self.assertNotIn("Fluent-Widgets", (ROOT / "requirements.txt").read_text(encoding="utf-8"))

    def test_every_icon_exists(self):
        import ui_icons
        src = (ROOT / "mouse_switcher.pyw").read_text(encoding="utf-8")
        for name in set(re.findall(r"\bFIF\.([A-Z_]+)", src)):
            self.assertIn(name, ui_icons.ICONS)


class KitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        import ui_kit
        cls.app = QApplication.instance() or QApplication([])
        cls.k, cls.Qt, cls.QTest, cls.QWidget, cls.QVBoxLayout = ui_kit, Qt, QTest, QWidget, QVBoxLayout
        cls.QPoint, cls.QPointF, cls.QWheelEvent = QPoint, QPointF, QWheelEvent

    def setUp(self):
        self.app.setProperty("reduceMotion", True)
        self.k.setTheme(self.k.Theme.LIGHT)
        self.host = self.QWidget()
        self.host.resize(900, 700)
        self.host.show()
        self.addCleanup(self.host.deleteLater)

    def wheel(self, w, dy):
        pos = self.QPointF(w.rect().center())
        e = self.QWheelEvent(pos, w.mapToGlobal(pos), self.QPoint(), self.QPoint(0, dy), self.Qt.NoButton,
                             self.Qt.NoModifier, self.Qt.NoScrollPhase, False)
        self.app.sendEvent(w, e)
        return e

    # ---- 下拉框 ----
    def test_combo_signals(self):
        c, log = self.k.ComboBox(self.host), []
        c.currentIndexChanged.connect(log.append)
        self.assertEqual((c.currentIndex(), c.currentData()), (-1, None))
        c.addItem("甲", userData=1)
        self.assertEqual(log, [0], "第一项加进来自动选中")
        c.addItem("乙", userData=2)
        c.setCurrentIndex(1)
        c.setCurrentIndex(1)
        c.setCurrentIndex(9)
        self.assertEqual(log, [0, 1], "真的变了才发；越界不理")
        self.assertEqual((c.findData(2), c.findData(5), c.currentData()), (1, -1, 2))
        c.setItemText(1, "丙")
        self.assertEqual(c.text(), "丙")
        c.clear()
        self.assertEqual((c.count(), c.currentIndex(), c.text(), log), (0, -1, "", [0, 1]))

    def test_combo_popup_pick(self):
        c, log = self.k.ComboBox(self.host), []
        c.addItems(["甲", "乙", "丙"])
        c.show()
        c.activated.connect(log.append)
        c.click()
        pop = c._popup
        self.assertTrue(pop.isVisible())
        r = pop.list.visualItemRect(pop.list.item(2)).center()
        self.QTest.mouseClick(pop.list.viewport(), self.Qt.LeftButton, self.Qt.NoModifier, r)
        self.assertEqual((c.currentIndex(), log, c._popup), (2, [2], None))
        c.click()
        self.QTest.keyClick(c._popup.list, self.Qt.Key_Up)
        self.QTest.keyClick(c._popup.list, self.Qt.Key_Return)
        self.assertEqual(c.currentIndex(), 1, "键盘选")
        c.click()
        self.QTest.keyClick(c._popup.list, self.Qt.Key_Escape)
        self.assertEqual((c.currentIndex(), c._popup), (1, None), "Esc 不改")

    def test_combo_popup_box_deleted(self):
        """弹出列表开着时下拉框被删掉（页面重建）：不能崩。"""
        c = self.k.ComboBox(self.host)
        c.addItems(["甲", "乙"])
        c.show()
        c.click()
        c.deleteLater()
        self.QTest.qWait(50)
        gc.collect()

    # ---- 开关 / 分段 / 滑块 / 数字框 ----
    def test_switch(self):
        s, log = self.k.SwitchButton(self.host, "改", "不改"), []
        s.checkedChanged.connect(log.append)
        s.show()
        s.setChecked(True)
        s.setChecked(True)
        self.assertEqual((log, s.text()), ([True], "改"))
        self.QTest.mouseClick(s.indicator, self.Qt.LeftButton)
        self.assertEqual((log, s.text()), ([True, False], "不改"))
        s.setEnabled(False)
        self.QTest.mouseClick(s.indicator, self.Qt.LeftButton)
        self.assertEqual(log, [True, False], "禁用了点不动")

    def test_segmented(self):
        s, log = self.k.SegmentedWidget(self.host), []
        s.currentItemChanged.connect(log.append)
        for key in "abc":
            s.addItem(key, key * 3)
        s.show()
        self.assertIsNone(s.currentItem())
        s.setCurrentItem("a")
        s.setCurrentItem("a")
        s.setCurrentItem("没有")
        s.items["b"].click()
        self.assertEqual(log, ["a", "b"])
        self.QTest.keyClick(s.items["b"], self.Qt.Key_Right)
        self.assertEqual(s.currentRouteKey(), "c")

    def test_slider_click_jumps(self):
        s = self.k.Slider(self.Qt.Horizontal, self.host)
        s.setRange(0, 100)
        s.resize(222, 22)
        s.show()
        self.QTest.mouseClick(s, self.Qt.LeftButton, self.Qt.NoModifier, self.QPoint(111, 11))
        self.assertEqual(s.value(), 50)
        self.assertEqual(s.handle.x(), 100)
        self.QTest.mouseClick(s, self.Qt.LeftButton, self.Qt.NoModifier, self.QPoint(221, 11))
        self.assertEqual(s.value(), 100)

    def test_spin_wheel_needs_focus(self):
        s = self.k.SpinBox(self.host)
        s.setRange(0, 1000)
        s.setSingleStep(50)
        s.resize(150, 33)
        s.show()
        s.setValue(100)
        self.wheel(s, 120)
        self.assertEqual(s.value(), 100, "没点过它：滚页面时不误改")
        self.QTest.mouseClick(s.upButton, self.Qt.LeftButton)
        self.assertEqual(s.value(), 150)
        self.QTest.mouseClick(s.downButton, self.Qt.LeftButton)
        self.assertEqual(s.value(), 100)

    def test_spin_shows_whole_number(self):
        for cls in (self.k.SpinBox, self.k.CompactSpinBox):
            s = cls(self.host)
            s.setRange(0, 26000)
            s.setSuffix(" ms")
            s.setValue(26000)
            s.resize(s.sizeHint())
            s.show()
            need = s.fontMetrics().horizontalAdvance("26000 ms")
            self.assertGreaterEqual(s.lineEdit().contentsRect().width() - 4, need)

    # ---- 滚动 ----
    def area(self, parent, height=2000):
        a = self.k.ScrollArea(parent)
        w = self.QWidget()
        w.setFixedHeight(height)
        a.setWidget(w)
        a.setWidgetResizable(True)
        a.resize(300, 300)
        a.show()
        return a

    def test_scroll_wheel_and_program(self):
        a = self.area(self.host)
        bar = a.verticalScrollBar()
        self.assertTrue(a.vScrollBar.isVisible())
        self.wheel(a.viewport(), -120)
        self.assertEqual(bar.value(), a.NOTCH)
        self.app.setProperty("reduceMotion", False)
        self.wheel(a.viewport(), -120)
        self.wheel(a.viewport(), -120)
        self.QTest.qWait(40)
        bar.setValue(0)  # 滚到一半程序回到顶部：听程序的
        self.QTest.qWait(300)
        self.assertEqual(bar.value(), 0)
        self.wheel(a.viewport(), -120)
        self.wheel(a.viewport(), -120)
        self.QTest.qWait(400)
        self.assertEqual(bar.value(), 2 * a.NOTCH, "连着滚两格，都算数")

    def test_scroll_end_passes_to_outer(self):
        a = self.area(self.host)
        self.assertFalse(self.wheel(a.viewport(), 120).isAccepted(), "已经在顶上：交给外面那层")
        short = self.area(self.host, 50)
        self.assertFalse(short.vScrollBar.isVisible())
        self.assertFalse(self.wheel(short.viewport(), -120).isAccepted())

    # ---- 弹出层 ----
    def test_message_box(self):
        box = self.k.MessageBox("标题", "内容", self.host)
        got = []
        box.accepted.connect(lambda: got.append("yes"))
        box.rejected.connect(lambda: got.append("no"))
        box.show()
        self.assertEqual(box.size(), self.host.size())
        c = box.widget.geometry().center()
        self.assertLess(abs(c.x() - 450) + abs(c.y() - 350), 4, "居中")
        self.QTest.mouseClick(box.yesButton, self.Qt.LeftButton)
        box.show()
        self.QTest.keyClick(box, self.Qt.Key_Escape)
        self.assertEqual(got, ["yes", "no"])

    def test_dialog_enter_presses_yes(self):
        box = self.k.MessageBoxBase(self.host)
        edit = self.k.LineEdit(box)
        box.viewLayout.addWidget(edit)
        got = []
        box.accepted.connect(lambda: got.append(1))
        box.show()
        edit.setFocus()
        self.QTest.keyClick(edit, self.Qt.Key_Return)
        self.assertEqual(got, [1])

    def test_info_bars_stack_and_close(self):
        B = self.k.InfoBar
        a = B.success("甲", "内容", duration=60, parent=self.host)
        b = B.error("乙", "很长的内容" * 30, duration=-1, parent=self.host)
        self.assertGreaterEqual(b.y(), a.geometry().bottom())
        self.assertLessEqual(b.geometry().right(), self.host.width())
        self.assertLess(b.width(), 700, "长内容换行，不横跨整个窗口")
        extra = self.k.PushButton("重启", b)
        b.addWidget(extra)
        self.assertTrue(b.rect().contains(extra.geometry()))
        self.assertGreaterEqual(extra.width(), extra.sizeHint().width(), "按钮不被挤扁")
        self.QTest.qWait(200)
        self.assertEqual(b.y(), B.EDGE, "上面那条到时间消失，下面的补上去")
        b.closeButton.click()
        self.assertEqual(B._bars(self.host), [])

    def test_info_bar_parent_deleted(self):
        host = self.QWidget()
        host.show()
        self.k.InfoBar.info("甲", "乙", duration=80, parent=host)
        host.deleteLater()
        self.QTest.qWait(150)  # 定时器到点时窗口已经没了：不能崩

    def test_tooltip(self):
        b = self.k.PushButton("按钮", self.host)
        b.move(300, 300)
        b.show()
        b.setToolTip("说明 " * 60)
        f = self.k.ToolTipFilter(b, 0)
        b.installEventFilter(f)
        f._show()
        self.assertTrue(f._tip.isVisible())
        self.assertLess(f._tip.width(), 500, "长说明自动换行")
        f._hide()
        self.assertIsNone(f._tip)
        b.setToolTip("")
        f._show()
        self.assertIsNone(f._tip, "没有说明就不弹")

    # ---- 主窗口 ----
    def test_window_navigation(self):
        w = self.k.FluentWindow()
        self.addCleanup(w.deleteLater)
        pages = []
        for name in "甲乙丙":
            p = self.QWidget()
            p.setObjectName(name)
            w.addSubInterface(p, self.k.FluentIcon.HOME, name)
            pages.append(p)
        nav = w.navigationInterface
        nav.setExpandWidth(224)
        nav.setMinimumExpandWidth(1000)
        w.resize(1200, 700)
        w.show()
        self.assertEqual([nav.widget(n).isSelected for n in "甲乙丙"], [True, False, False], "启动时第一页就是选中的")
        self.assertIs(nav.currentWidget(), nav.widget("甲"))
        self.assertFalse(nav.returnButton.isEnabled())
        self.assertEqual((nav.displayMode, nav.width()), (self.k.NavigationDisplayMode.EXPAND, 224))
        self.QTest.mouseClick(nav.widget("乙"), self.Qt.LeftButton)
        w.switchTo(pages[2])
        self.assertTrue(nav.widget("丙").isSelected)
        self.QTest.mouseClick(nav.returnButton, self.Qt.LeftButton)
        self.assertIs(w.stackedWidget.currentWidget(), pages[1], "返回上一页")
        self.QTest.mouseClick(nav.returnButton, self.Qt.LeftButton)
        self.assertIs(w.stackedWidget.currentWidget(), pages[0])
        self.assertFalse(nav.returnButton.isEnabled())
        w.resize(800, 700)
        self.assertEqual((nav.displayMode, nav.width()), (self.k.NavigationDisplayMode.COMPACT, 48))

    # ---- 主题 / 图标 ----
    def test_theme_switch_updates_labels(self):
        lbl = self.k.BodyLabel("字", self.host)
        lbl.setTextColor("#112233", "#445566")
        role = lbl.foregroundRole()
        self.assertEqual(lbl.palette().color(role).name(), "#112233")
        seen = []
        self.k.qconfig.themeChangedFinished.connect(lambda: seen.append(lbl.palette().color(role).name()))
        self.k.setTheme(self.k.Theme.DARK)
        self.assertEqual(seen, ["#445566"], "信号发出时标签已经换好颜色")

    def test_deleted_widgets_do_not_break_theme(self):
        for _ in range(50):
            self.k.PushButton("x", self.host).deleteLater()
        self.QTest.qWait(20)
        self.k.setTheme(self.k.Theme.DARK)
        self.k.setTheme(self.k.Theme.LIGHT)

    def test_icons_paint_and_survive_copies(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QColor, QIcon
        kept = []
        for ic in self.k.FluentIcon:
            q = ic.icon(self.k.Theme.DARK, QColor("#FF0000"))
            kept.append(QIcon(q))
            del q
        gc.collect()
        for q in kept:
            for size in (16, 24, 40):
                im = q.pixmap(QSize(size, size)).toImage()
                inked = sum(im.pixelColor(x, y).alpha() > 60 for x in range(size) for y in range(size))
                self.assertGreater(inked, size // 2)
                self.assertFalse(q.pixmap(QSize(size, size), QIcon.Disabled).isNull())

    def test_flow_layout_wraps_and_skips_hidden(self):
        box = self.QWidget(self.host)
        f = self.k.FlowLayout(box, needAni=False)
        f.setContentsMargins(0, 0, 0, 0)
        f.setHorizontalSpacing(10)
        f.setVerticalSpacing(5)
        ws = []
        for _ in range(3):
            w = self.QWidget()
            w.setFixedSize(100, 20)
            f.addWidget(w)
            ws.append(w)
        box.resize(215, 100)
        box.show()
        self.assertEqual([(w.x(), w.y()) for w in ws], [(0, 0), (110, 0), (0, 25)])
        self.assertEqual((f.heightForWidth(215), f.heightForWidth(400), f.heightForWidth(100)), (45, 20, 70))
        ws[0].hide()
        self.assertEqual(f.heightForWidth(215), 20)


if __name__ == "__main__":
    unittest.main()
