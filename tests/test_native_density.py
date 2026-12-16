"""空间分配回归：真实 Qt 输入，隔离演示配置，不接触安装版和硬件。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qa_native_design import load_ui


class NativeDensityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-density-tests'
        cls.ui = load_ui(scratch / 'data')
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.Qt, cls.QPoint, cls.QTest = Qt, QPoint, QTest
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
        cls.window.show()
        cls.window._read_devices()
        QTest.qWait(1500)
        cls.window.info_timer.stop()
        readers = [patch.object(cls.window.ctl, 'read_mouse'), patch.object(cls.window.ctl, 'read_headset')]
        for item in readers:
            item.start()
        cls.patches.extend(readers)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(600)
        cls.window.dirty = False
        cls.window.quit_app(external=True)
        cls.app.processEvents()
        for item in reversed(cls.patches):
            item.stop()

    def setUp(self):
        self.window.resize(1240, 820)
        self.window.devices.show_list()
        self.QTest.qWait(120)
        self.before = json.dumps(self.window.raw, sort_keys=True)

    def tearDown(self):
        self.assertEqual(json.dumps(self.window.raw, sort_keys=True), self.before)
        self.assertFalse(self.window.ctl.running)

    def bounds(self, widget, ancestor):
        position = widget.mapTo(ancestor, self.QPoint())
        return position.x(), position.y(), widget.width(), widget.height()

    def test_navigation_does_not_take_more_than_224_dips(self):
        self.assertLessEqual(self.window.navigationInterface.width(), 224)

    def test_home_shows_device_grid_above_history_and_today(self):
        """产品展台（2026-12-01 用户选定）：设备展台卡片一排；下面左「最近切换」、右「今天的使用」并排。"""
        home = self.window.home
        self.window.switchTo(home)
        self.QTest.qWait(120)
        devices = self.bounds(home.tiles, home.view)
        history = self.bounds(home.history, home.view)
        today = self.bounds(home.today, home.view)
        self.assertGreater(history[1], devices[1] + devices[3] - 1)
        self.assertEqual(history[1], today[1], "两块顶部对齐")
        self.assertGreater(today[0], history[0] + history[2] - 1, "今天的使用在右边")
        self.assertLessEqual(abs(today[0] + today[2] - (devices[0] + devices[2])), 4, "右边和设备区对齐")
        self.assertGreater(history[2], today[2], "最近切换更宽")
        n = len(home.tiles.specs)
        rows = -(-n // 6)
        self.assertEqual(home.tiles.cols, -(-n // rows), "最多 6 列，几行平均分")

    def test_devices_show_a_detail_without_an_extra_click(self):
        page = self.window.devices
        self.window.switchTo(page)
        self.QTest.qWait(100)
        self.assertIsNot(page.stack.currentWidget(), page.list_page)
        self.assertTrue(page.active_mouse().isVisible())

    def test_device_selector_remains_available_in_details(self):
        page = self.window.devices
        self.window.switchTo(page)
        page.open_detail('headset')
        self.QTest.qWait(100)
        selector = page.stack.currentWidget().selector
        self.assertTrue(selector.isVisible())
        target = next(key for key in selector.tiles if key.startswith('mouse:'))
        self.QTest.mouseClick(selector.tiles[target], self.Qt.LeftButton)
        self.QTest.qWait(80)
        self.assertIs(page.stack.currentWidget(), page.details[target])
        self.assertTrue(page.stack.currentWidget().selector.tiles[target].selected)

    def test_wide_settings_place_appearance_beside_notifications(self):
        page = self.window.settings
        self.window.switchTo(page)
        self.QTest.qWait(150)
        groups = {g.titleLabel.text(): g for g in page.findChildren(self.ui.JoinedSettingCardGroup)}
        left, right = self.bounds(groups['切换提示'], page.view), self.bounds(groups['外观'], page.view)
        self.assertGreater(right[0], left[0] + left[2])
        self.assertLessEqual(abs(left[1] - right[1]), 4)
        for group in groups.values():
            for card in group._joined_cards:
                label = card.contentLabel
                if label.isVisible() and label.text():
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    self.assertGreaterEqual(label.x(), 0)
                    self.assertLessEqual(label.x() + label.width(), card.width())

    def test_narrow_settings_return_to_one_column(self):
        self.window.resize(900, 680)
        page = self.window.settings
        self.window.switchTo(page)
        self.QTest.qWait(150)
        groups = {g.titleLabel.text(): g for g in page.findChildren(self.ui.JoinedSettingCardGroup)}
        first, later = self.bounds(groups['切换提示'], page.view), self.bounds(groups['外观'], page.view)
        self.assertEqual(first[0], later[0])
        self.assertGreater(later[1], first[1] + first[3])
        self.assertEqual(page.horizontalScrollBar().maximum(), 0)

    def test_compact_scene_picker_does_not_reserve_an_empty_row(self):
        self.window.resize(860, 720)  # 窄到放不下左右两栏
        page = self.window.scenes
        self.window.switchTo(page)
        self.QTest.qWait(120)
        self.assertTrue(page._compact_editor)
        # 不留空行：最后一项所在的那一行就是列表的最后一行（场景多了换成两行是有内容的）
        last = page.list.visualItemRect(page.list.item(page.list.count() - 1))
        self.assertLess(page.list.height() - last.bottom(), 60)
        self.assertLessEqual(page.list.height(), 2 * 60 + 24)

    def test_sonar_card_shows_current_per_channel(self):
        """Sonar 现在用的配置（2026-12-08 从耳机详情挪过来）：场景页 Sonar 卡每个通道下拉框左边「现在 X」。"""
        card = self.ui.SonarCard(True)
        try:
            card.resize(700, 300)
            card.show()
            for _ in range(60):
                self.QTest.qWait(50)
                if card.boxes:
                    break
            self.assertIn("game", card.now_labels)
            card.set_current({"game": "FPS 脚步声", "media": "音乐 · 低音"})
            self.assertEqual(card.now_labels["game"].text(), "现在 FPS 脚步声")
            self.assertEqual(card.now_labels["chatRender"].text(), "")
            card.load(force=True)  # 重新读配置：重建的行接着显示
            for _ in range(60):
                self.QTest.qWait(50)
                if card.now_labels.get("media") and card.now_labels["media"].text():
                    break
            self.assertEqual(card.now_labels["media"].text(), "现在 音乐 · 低音")
            card.set_current(None)  # GG 没运行
            self.assertEqual(card.now_labels["game"].text(), "")
        finally:
            card.close()
            card.deleteLater()

    def test_history_retains_long_labels_and_all_eight_records(self):
        history = self.ui.HistoryList()
        history.resize(360, 480)
        exe = 'an-extremely-long-foreground-program-name.exe'
        try:
            for i in range(10):
                history.add(f'13:{i:02}:00', '很长的场景名称用于验证截断', exe, '8000 → 125 Hz', 125, False)
            history.show()
            self.QTest.qWait(80)
            self.assertEqual(len(history.rows), 8)
            self.assertLessEqual(history.minimumSizeHint().width(), 360)
            self.assertIn(exe, history.rows[0].toolTip())
        finally:
            history.close()
            history.deleteLater()


if __name__ == '__main__':
    unittest.main(verbosity=2)
