"""进游戏时自动检查麦克风：判断是不是游戏、什么时候提醒；后台检查流程（假录音设备，不碰真麦克风）。"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mic_test as mt  # noqa: E402
from test_mic_chain import speech  # noqa: E402


class IsGameTest(unittest.TestCase):
    def test_sonar_match_wins(self):
        self.assertTrue(mt.is_game("whatever.exe", "", sonar_matched=True))

    def test_engine_names_and_aliases(self):
        self.assertTrue(mt.is_game("VALORANT-Win64-Shipping.exe"))
        self.assertTrue(mt.is_game("PioneerGame.exe"), "ARC Raiders 的开发代号")
        self.assertTrue(mt.is_game("tslgame.exe"))

    def test_library_paths(self):
        self.assertTrue(mt.is_game("cs2.exe", r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"))
        self.assertTrue(mt.is_game("x.exe", r"C:\Program Files\Epic Games\Fortnite\x.exe"))

    def test_launchers_and_apps_are_not_games(self):
        self.assertFalse(mt.is_game("steam.exe", r"C:\Program Files (x86)\Steam\steam.exe"))
        self.assertFalse(mt.is_game("EpicGamesLauncher.exe",
                                    r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe"))
        self.assertFalse(mt.is_game("RiotClientServices.exe", r"C:\Riot Games\Riot Client\RiotClientServices.exe"))
        self.assertFalse(mt.is_game("chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
        self.assertFalse(mt.is_game("code.exe", ""))


class AlertTest(unittest.TestCase):
    def test_healthy_is_silent(self):
        self.assertIsNone(mt.auto_alert(mt.chain_verdict(*speech(-15, gap=1), gain=24.0)))

    def test_no_speech_is_silent(self):
        self.assertIsNone(mt.auto_alert(mt.chain_verdict([-60.0] * 100, [-60.0] * 100)))

    def test_sonar_loss_names_cause(self):
        proc = {"clearcast": {"enabled": True, "value": 0.9}}
        title, big, small = mt.auto_alert(mt.chain_verdict(*speech(-20, gap=20), gain=24.0, sonar=proc))
        self.assertIn("变小", title)
        self.assertEqual(big, "−20 dB")
        self.assertIn("ClearCast 开 90%", small)

    def test_quiet_suggests_gain(self):
        title, big, small = mt.auto_alert(mt.chain_verdict(*speech(-30), gain=14.5))
        self.assertIn("偏小", title)
        self.assertIn("建议增益 29.5 dB", small)

    def test_clip(self):
        title, _, _ = mt.auto_alert(mt.chain_verdict(*speech(-1), gain=30.0))
        self.assertIn("爆音", title)

    def test_same_device_ignores_gap(self):
        raw, _ = speech(-15)
        self.assertIsNone(mt.auto_alert(mt.chain_verdict(raw, [], same_device=True, gain=24.0), same_device=True))

    def test_speech_windows(self):
        raw, _ = speech(-15, n_windows=12)
        self.assertEqual(mt.speech_windows(raw), 8)  # 每 3 个窗口里 2 个在说话
        self.assertEqual(mt.speech_windows([-60.0] * 100), 0)


class _FakeTester:
    """假的两路录音：一开始就带着「游戏拿到的小了 20 dB」的说话数据。"""
    instances: list = []

    def __init__(self, *a, **k):
        self.raw, self.out = speech(-20, n_windows=24, gap=20)
        self.same, self.error = False, ""
        self.raw_name, self.out_name = "Shure MV7+", "SteelSeries Sonar - Microphone"
        self.started = self.stopped = False
        _FakeTester.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class AutoCheckFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-mic-autocheck-tests/data')
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        QTest.qWait(500)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(200)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        _FakeTester.instances.clear()
        self.w.mic_check.cancel()
        self.w.mic_check.checked.clear()
        self.popups = []
        self.stack = [patch.object(type(self.w.mic_check), "_enabled", lambda s: True),
                      patch.object(mt, "AUTO_DELAY", 0),
                      patch.object(mt, "ChainTester", _FakeTester),
                      patch.object(self.ui, "process_paths", lambda: {}),
                      patch.object(self.w.toast, "popup", lambda *a, **k: self.popups.append(a))]
        for p in self.stack:
            p.start()
        self.scene = self.ui.core.Scene("瓦罗兰特", {"valorant-win64-shipping.exe"})
        self.w.ctl.current_scene = self.scene

    def tearDown(self):
        self.w.mic_check.cancel()
        for p in reversed(self.stack):
            p.stop()

    def wait_for(self, cond, secs=6.0):
        end = time.monotonic() + secs
        while time.monotonic() < end and not cond():
            self.QTest.qWait(50)
        return cond()

    def test_game_problem_alerts_and_shows_on_card(self):
        self.w.mic_check.on_switch(self.scene, "valorant-win64-shipping.exe")
        self.assertTrue(self.wait_for(lambda: self.popups), "游戏拿到的小了 20 dB → 弹提示")
        title, big = self.popups[0][:2]
        self.assertIn("变小", title)
        self.assertEqual(big, "−20 dB")
        self.assertFalse(self.popups[0][3], "提醒用警示样式")
        t = _FakeTester.instances[0]
        self.assertTrue(t.started and t.stopped, "下完结论马上放开麦克风")
        row = self.w.devices.mic_card.chain.badges
        shown = [b.text for b in row.badges[:row._n]]
        self.assertTrue(shown[0].startswith("自动检查"), shown)
        self.assertIn("游戏拿到的小了 20 dB", shown)

    def test_cooldown_same_game(self):
        self.w.mic_check.on_switch(self.scene, "valorant-win64-shipping.exe")
        self.assertTrue(self.wait_for(lambda: self.popups))
        self.w.mic_check.on_switch(self.scene, "valorant-win64-shipping.exe")
        self.QTest.qWait(400)
        self.assertEqual(len(_FakeTester.instances), 1, "2 小时内同一个游戏不再查")

    def test_non_game_and_default_skipped(self):
        office = self.ui.core.Scene("办公", {"winword.exe"})
        self.w.ctl.current_scene = office
        self.w.mic_check.on_switch(office, "winword.exe")
        self.w.mic_check.on_switch(self.w.ctl.applier.cfg.default if self.w.ctl.applier else
                                   self.ui.core.Scene("默认"), "explorer.exe")
        self.QTest.qWait(500)
        self.assertEqual(_FakeTester.instances, [], "不是游戏 / 默认场景：不开麦克风")

    def test_leaving_scene_cancels(self):
        with patch.object(mt, "AUTO_DELAY", 0.4):
            self.w.mic_check.on_switch(self.scene, "valorant-win64-shipping.exe")
            self.assertTrue(self.wait_for(lambda: self.w.mic_check._wait.isActive(), 3))
            self.w.ctl.current_scene = None  # 等待期间切走了
            self.QTest.qWait(800)
        self.assertEqual(_FakeTester.instances, [], "离开游戏场景就不查了")

    def test_manual_test_takes_over(self):
        quiet = _FakeTester()
        quiet.raw, quiet.out = [-60.0] * 40, [-60.0] * 40  # 还没说话：一直在听
        _FakeTester.instances.clear()
        with patch.object(mt, "ChainTester", lambda *a, **k: quiet):
            self.w.mic_check.on_switch(self.scene, "valorant-win64-shipping.exe")
            self.assertTrue(self.wait_for(lambda: self.w.mic_check.tester is not None, 3))
            self.w.devices.mic_card.chain.manual_started.emit()
        self.assertIsNone(self.w.mic_check.tester)
        self.assertTrue(quiet.stopped, "手动检测开始：自动检查让出麦克风")
        self.assertEqual(self.popups, [])

    def test_switch_off_cancels(self):
        quiet = _FakeTester()
        quiet.raw, quiet.out = [-60.0] * 40, [-60.0] * 40
        with patch.object(mt, "ChainTester", lambda *a, **k: quiet):
            self.w.mic_check.on_switch(self.scene, "valorant-win64-shipping.exe")
            self.assertTrue(self.wait_for(lambda: self.w.mic_check.tester is not None, 3))
            self.w.settings.sw_mic_check.setChecked(False)
        try:
            self.assertTrue(quiet.stopped, "设置里关掉：马上放开麦克风")
            self.assertFalse(self.w.ui["mic_autocheck"])
        finally:
            self.w.settings.sw_mic_check.setChecked(True)


if __name__ == "__main__":
    unittest.main()
