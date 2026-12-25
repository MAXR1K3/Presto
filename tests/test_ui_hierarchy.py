"""界面层级：麦克风页「状态与检测」在调节项上面、调节项分三组、MOTIV 开着才提醒；
场景页「匹配程序」紧跟名称、麦克风和 Windows 指针收成一行；控件第一项和来源徽章的叫法不重复。演示模式，不碰硬件。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class HierarchyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-hierarchy-tests/data')
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.ui.apply_font('Microsoft YaHei UI')
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        from PySide6.QtCore import Qt
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.ctl.scan_devices()
        QTest.qWait(800)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(300)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def badges(self, row):
        return [b.text for b in row.findChildren(self.ui.Badge) if b.isVisible()]

    def y(self, widget):
        """控件在窗口里的纵坐标（比较上下顺序）。"""
        return widget.mapTo(self.w, widget.rect().topLeft()).y()

    def show_scene(self, row):
        sp = self.w.scenes
        sp.show_all()  # 逐项的设置卡在「全部设置」里
        self.w.switchTo(sp)
        sp.list.setCurrentRow(row)
        self.QTest.qWait(200)
        return sp

    # ---- 麦克风页 ----
    def test_mic_page_tools_above_settings(self):
        self.w.switchTo(self.w.devices)
        self.w.devices.open_detail("mic")
        self.QTest.qWait(300)
        mc = self.w.devices.mic_card
        order = [mc.c_proc, mc.route, mc.chain, mc.test, mc.micc.c_gain,
                 mc.micc.combos["mic_denoiser"][0], mc.micc.c_where]
        ys = [self.y(x) for x in order]
        self.assertEqual(ys, sorted(ys), "状态与检测在最上面，下面依次是基础 / 声音处理 / 音色与混响")
        heads = [h.text() for h in mc.findChildren(self.ui.StrongBodyLabel) if h.isVisible()]
        for title in ("状态与检测", "基础", "声音处理", "音色与混响"):
            self.assertTrue(any(t.startswith(title) for t in heads), (title, heads))

    def test_motiv_bar_only_when_running(self):
        mc = self.w.devices.mic_card
        self.w.switchTo(self.w.devices)
        self.w.devices.open_detail("mic")
        self.QTest.qWait(200)
        self.assertFalse(mc.motiv.isVisible(), "演示模式 / 没运行：不提醒")
        demo = mc.ctl.demo
        try:
            mc.ctl.demo = False
            with patch.object(self.ui, "process_paths", lambda: {"motiv mix.exe": "C:/x/MOTIV Mix.exe"}):
                mc.check_motiv()
                self.QTest.qWait(300)  # 后台线程查完再回到界面
            self.assertTrue(mc.motiv.isVisible(), "MOTIV Mix 在运行：顶部提醒")
            with patch.object(self.ui, "process_paths", lambda: {"explorer.exe": ""}):
                mc.check_motiv()
                self.QTest.qWait(300)
            self.assertFalse(mc.motiv.isVisible())
        finally:
            mc.ctl.demo = demo

    def test_mic_page_unset_rows_have_no_duplicate_badge(self):
        mc = self.w.devices.mic_card
        self.w.switchTo(self.w.devices)
        self.w.devices.open_detail("mic")
        self.QTest.qWait(200)
        self.assertEqual(mc.micc.combos["mic_popper"][0].currentText(), "不修改")
        self.assertNotIn("不修改", self.badges(mc.micc.combos["mic_popper"][2]), "控件已经写着「不修改」")

    # ---- 场景页 ----
    def test_match_comes_right_after_name(self):
        sp = self.show_scene(1)
        self.assertLess(self.y(sp.c_name), self.y(sp.match))
        self.assertLess(self.y(sp.match), self.y(sp.c_rate), "匹配程序在所有设备设置前面")
        self.assertFalse(sp.default_tip.isVisible())

    def test_default_scene_tip_on_top(self):
        sp = self.show_scene(0)
        self.assertTrue(sp.default_tip.isVisible())
        self.assertFalse(sp.match.isVisible())
        self.assertLess(self.y(sp.default_tip), self.y(sp.c_rate))

    def test_mic_and_pointer_collapsed_with_summary(self):
        sp = self.show_scene(1)
        sp.mic_x.set_expanded(False)
        sp.ptr_x.set_expanded(False)
        self.QTest.qWait(100)
        self.assertFalse(sp.mic_body.isVisible())
        self.assertFalse(sp.c_speed.isVisible())
        self.assertTrue(self.badges(sp.mic_x.badges), "收起时用徽章做摘要")
        self.assertIn("不修改", self.badges(sp.ptr_x.badges))
        sp.raw["scene"][0]["mic_denoiser"] = False
        sp.raw["scene"][0]["mouse_speed"] = 12
        try:
            sp.load(1)
            self.QTest.qWait(100)
            mic = self.badges(sp.mic_x.badges)
            self.assertIn("单独改了 1 项", mic)
            self.assertIn("降噪关", mic)
            self.assertIn("速度 12", self.badges(sp.ptr_x.badges))
        finally:
            sp.raw["scene"][0].pop("mic_denoiser")
            sp.raw["scene"][0].pop("mouse_speed")
            sp.load(1)
        sp.mic_x.set_expanded(True)
        self.QTest.qWait(100)
        self.assertTrue(sp.mic_body.isVisible())
        self.assertTrue(sp.micc.c_gain.isVisible())
        sp.mic_x.set_expanded(False)

    def test_click_toggles_expand_card(self):
        from PySide6.QtCore import Qt
        sp = self.show_scene(1)
        sp.ptr_x.set_expanded(False)
        sp.editor_scroll.ensureWidgetVisible(sp.ptr_x)
        self.QTest.qWait(100)
        self.QTest.mouseClick(sp.ptr_x, Qt.LeftButton, pos=sp.ptr_x.rect().center())
        self.QTest.qWait(100)
        self.assertTrue(sp.ptr_x.expanded and sp.c_speed.isVisible(), "点整张卡展开")
        self.QTest.mouseClick(sp.ptr_x, Qt.LeftButton, pos=sp.ptr_x.rect().center())
        self.QTest.qWait(100)
        self.assertFalse(sp.ptr_x.expanded)

    def test_inherit_wording(self):
        sp = self.show_scene(0)
        self.assertEqual(sp.prof["keyboard_profile"].box.itemText(0), "不修改")
        self.assertEqual(sp.prec.itemText(0), "不修改")
        self.assertEqual(sp.prof["keyboard_profile"].box.currentIndex(), 0)
        self.assertNotIn("不修改", self.badges(sp.prof["keyboard_profile"].badges), "默认场景没设置：控件已经写着「不修改」，徽章不重复")
        sp = self.show_scene(2)
        self.assertEqual(sp.prof["keyboard_profile"].box.itemText(0), "跟随默认", "其他场景：没设置就用默认场景的值")
        self.assertEqual(sp.noise.itemText(0), "跟随默认")
        self.assertEqual(sp.micc.combos["mic_denoiser"][0].itemText(0), "跟随全局")
        self.assertIn("不修改", self.badges(sp.prof["keyboard_profile"].badges), "默认也没设置：实际效果是不修改")
        self.assertNotIn("本场景", self.badges(sp.b_rate), "本场景设置的不再标「本场景」（12-02 用户要求）")
        sp.raw["default"]["keyboard_profile"] = 2
        try:
            sp.load(2)
            self.assertIn("默认 · 配置 2", " ".join(self.badges(sp.prof["keyboard_profile"].badges)))
        finally:
            sp.raw["default"].pop("keyboard_profile")
            sp.load(2)


if __name__ == "__main__":
    unittest.main()
