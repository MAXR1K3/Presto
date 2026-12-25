"""界面细节：滑块跟开关走（关着变灰、滚轮不误改）、数值块中文用界面字体、概览状态卡不被拉高、
最近切换的「改了什么」是小标签、键盘「正在使用」是徽章、耳机第三块数值、Sonar 卡对齐、麦克风页只有一个主色按钮。演示模式，不碰硬件。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class PolishTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-polish-tests/data')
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

    def show_mic(self):
        self.w.switchTo(self.w.devices)
        self.w.devices.open_detail("mic")
        self.QTest.qWait(300)
        return self.w.devices.mic_card

    def test_slider_follows_switch(self):
        m = self.show_mic().micc
        _, sl, lbl, sw, *_ = m.sliders["mic_playback"]
        self.assertFalse(sw.isChecked())
        self.assertFalse(sl.isEnabled(), "开关关着：滑块变灰、不能拖")
        with patch.object(self.w.ctl, "apply_mic_now", lambda vals: None):
            sw.setChecked(True)
            self.assertTrue(sl.isEnabled())
            sw.setChecked(False)
            self.QTest.qWait(900)  # 自动保存
        self.assertFalse(sl.isEnabled())
        self.assertNotIn("mic_playback", self.w.raw["default"])

    def test_wheel_does_not_change_unfocused_slider(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        m = self.show_mic().micc
        sl = m.mix
        sl.setEnabled(True)
        before = sl.value()
        ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
                         Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(sl, ev)
        self.assertEqual(sl.value(), before, "滚动页面经过滑块时不改值")
        m.load(self.w.raw["default"], self.w.raw["default"])

    def test_only_one_primary_button_on_mic_page(self):
        mc = self.show_mic()
        prim = [b.text() for b in mc.findChildren(self.ui.PrimaryPushButton) if b.isVisible()]
        self.assertEqual(len(prim), 1, prim)

    def test_fact_tile_uses_ui_font_for_chinese(self):
        from PySide6.QtGui import QGuiApplication
        # 2026-12-02 起数字用 Bahnschrift（仪表读数），中文按字形退回界面字体（同一个字体列表里）
        t = self.ui.FactTile("连接")
        t.setText("有线")
        fams = t.value.font().families()
        self.assertIn(QGuiApplication.font().family(), fams)
        self.assertLess(fams.index(self.ui.tk.NUM_FAMILY) if self.ui.tk.NUM_FAMILY in fams else -1,
                        fams.index(QGuiApplication.font().family()))
        t.setText("8000 Hz")
        self.assertEqual(t.value.font().families(), fams)
        t.deleteLater()

    def test_status_card_not_stretched(self):
        self.w.switchTo(self.w.home)
        self.QTest.qWait(300)
        st = self.w.home.status
        self.assertLessEqual(st.height(), st.sizeHint().height() + 1, "高度只按内容，不跟着窗口拉高")

    def test_history_changes_are_tags(self):
        h = self.w.home.history
        h.add("12:00:00", "测试场景", "x.exe", "1000 Hz", 1000, False,
              ["八宝 · 配置 2", ("1 项失败", "bad", "耳机关机")])
        row = h.rows[0]
        self.assertIsInstance(row.target, self.ui.StrongBodyLabel, "场景名比程序名醒目")
        kinds = [(b.text, b.kind) for b in row.changes.badges[:2]]
        self.assertEqual(kinds, [("八宝 · 配置 2", "neutral"), ("1 项失败", "bad")])

    def test_keyboard_current_profile_is_badge(self):
        kc = self.w.devices.kb_cards["keyboard"]
        # 先打开键盘详情：徽章按实际宽度排，没显示过的页面宽度不定
        self.w.switchTo(self.w.devices)
        self.w.devices.open_detail("keyboard")
        self.QTest.qWait(100)
        kc.on_info({"current": 1, "names": ["打字", "瓦", "GO", "Game"], "time": "12:00"})
        self.QTest.qWait(50)
        texts = [b.text for b in kc.row_state[1].badges if not b.isHidden()]
        self.assertIn("正在使用", texts)
        self.assertFalse(kc.row_state[2].isVisibleTo(kc.rows[2]))

    def test_web_driver_buttons_open_official_sites(self):
        d = self.w.devices
        mouse = next(iter(d.mouse_cards.values()))
        cases = [(mouse, "bbb.pulsar.gg"), (d.kb_cards["keyboard"], "drives-hid.wuquestudio.cn"),
                 (d.kb_cards["rakka"], "kb.rakka.dev")]
        for card, host in cases:
            self.assertEqual(card.driver_btn.text(), "官方网页驱动")
            with patch.object(self.ui.QDesktopServices, "openUrl") as op:
                card.driver_btn.click()
            self.assertEqual(op.call_args[0][0].host(), host)

    def test_headset_third_tile_shows_noise_mode(self):
        hc = self.w.devices.headset_card
        hc.on_info({"connected": True, "battery": 75, "spare_battery": 100, "noise_mode": "anc", "time": "12:00"})
        self.assertEqual(hc.v_noise.text(), "主动降噪")

    def test_device_toast_preview_in_same_row(self):
        st = self.w.settings

        def card_of(widget):
            while widget is not None and not isinstance(widget, self.ui.SettingCard):
                widget = widget.parentWidget()
            return widget
        self.assertIsNotNone(card_of(st.sw_dev))
        self.assertIs(card_of(st.dev_preview), card_of(st.sw_dev), "预览按钮就在开关旁边")
        titles = [c.titleLabel.text() for c in st.findChildren(self.ui.SettingCard)]
        self.assertNotIn("预览设备连接提示", titles)

    def test_inline_badge_titles_never_truncated(self):
        st = self.w.settings
        self.w.switchTo(st)
        self.w.resize(1180, self.w.height())  # 最窄的双栏
        self.QTest.qWait(400)
        try:
            for c in st.findChildren(self.ui.SettingCard):
                if getattr(c, "_inline_badges", False) and c.isVisible():
                    need = c.titleLabel.fontMetrics().horizontalAdvance(c.titleLabel.text())
                    self.assertGreaterEqual(c.titleLabel.width(), need, c.titleLabel.text())
        finally:
            self.w.fit_to_content()

    def test_history_card_fills_reserved_space_without_forcing_scroll(self):
        h = self.w.home.history
        self.w.switchTo(self.w.home)
        self.w.fit_to_content()
        self.QTest.qWait(300)
        self.assertLess(h.sizeHint().height(), h.full_height() + 1)
        if not h.rows:
            self.assertLess(h.height(), h.full_height() // 3, "没有记录：收成一行（2026-12-08）")
        elif len(h.rows) < h.MAX:
            self.assertEqual(h.height(), h.full_height(), "有空间时伸展到记满 8 行的高度，底下不空一大片")
        self.assertEqual(self.w.home.verticalScrollBar().maximum(), 0)

    def test_mic_page_icons_not_repeated(self):
        mc = self.show_mic()
        cards = [c for c in mc.findChildren(self.ui.SettingCard) if c.isVisibleTo(mc)]
        icons = [c.iconLabel.getIcon() for c in cards]
        names = [getattr(i, "name", str(i)) for i in icons]
        dup = {n for n in names if names.count(n) > 1}
        self.assertFalse(dup, f"麦克风页图标重复：{dup}")

    def test_sonar_rows_align_with_card_titles(self):
        from PySide6.QtCore import QPoint
        sp = self.w.scenes
        self.w.switchTo(sp)
        sp.show_all()
        self.addCleanup(sp.show_brief)
        sp.list.setCurrentRow(1)
        self.QTest.qWait(600)  # 演示数据在后台线程里读
        item = sp.sonar_card.grid.itemAtPosition(0, 0)
        self.assertIsNotNone(item)
        x_row = item.widget().mapTo(sp, QPoint(0, 0)).x()
        x_title = sp.c_noise.titleLabel.mapTo(sp, QPoint(0, 0)).x()
        self.assertLessEqual(abs(x_row - x_title), 1, "通道名和上下卡片的标题对齐")


if __name__ == "__main__":
    unittest.main()
