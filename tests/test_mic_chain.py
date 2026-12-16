"""通话链路检测：两路音量对比、差距判断、Sonar 处理提示、增益建议；界面（演示模式）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mic_test as mt  # noqa: E402


def speech(level: float, n_windows: int = 12, gap: float = 0.0):
    """造两路峰值：每个窗口 10 块，说话窗口和安静窗口交替。"""
    raw, out = [], []
    for i in range(n_windows):
        v = level if i % 3 else -60.0
        raw += [v] * mt.CHAIN_WINDOW
        out += [max(-60.0, v - gap)] * mt.CHAIN_WINDOW
    return raw, out


def texts(res):
    return [b[0] for b in res["badges"]]


class VerdictTest(unittest.TestCase):
    def test_no_speech(self):
        res = mt.chain_verdict([-60.0] * 100, [-60.0] * 100)
        self.assertEqual(texts(res), ["没听到说话"])
        self.assertIsNone(res["suggest_gain"])

    def test_healthy_chain(self):
        res = mt.chain_verdict(*speech(-15, gap=1), gain=24.0)
        self.assertIn("链路正常", texts(res))
        self.assertIsNone(res["suggest_gain"], "音量合适不建议改增益")

    def test_sonar_loss_flags_clearcast(self):
        """真机实测的情形：MV7+ 说话 -20 dB，Sonar 送出去小 20 dB，ClearCast 开 90%。"""
        proc = {"clearcast": {"enabled": True, "value": 0.9}, "noise_gate": {"enabled": False}}
        res = mt.chain_verdict(*speech(-20, gap=20), gain=24.0, sonar=proc)
        kinds = dict((b[0], b[1]) for b in res["badges"])
        self.assertEqual(kinds["游戏拿到的小了 20 dB"], "bad")
        self.assertEqual(kinds["ClearCast 开 90%"], "bad", "差距大时把 ClearCast 标成原因")
        self.assertAlmostEqual(res["gap"], 20, delta=0.5)

    def test_clearcast_neutral_when_chain_ok(self):
        proc = {"clearcast": {"enabled": True, "value": 0.5}}
        res = mt.chain_verdict(*speech(-15, gap=1), gain=24.0, sonar=proc)
        self.assertIn(("ClearCast 开 50%", "neutral"), [b[:2] for b in res["badges"]])

    def test_quiet_mic_suggests_gain(self):
        """改之前的真机情形：增益 14.5 dB，说话只有 -30 dB 左右 → 建议调高约 15 dB。"""
        res = mt.chain_verdict(*speech(-30), gain=14.5)
        self.assertEqual(res["suggest_gain"], 29.5)
        self.assertTrue(any(t.startswith("说话 -30 dB") for t in texts(res)))

    def test_suggestion_clamped_and_skipped_for_auto(self):
        self.assertEqual(mt.chain_verdict(*speech(-38), gain=30.0)["suggest_gain"], 36.0)
        self.assertIsNone(mt.chain_verdict(*speech(-30), gain=14.5, auto_level=True)["suggest_gain"],
                          "自动电平时手动增益不起作用，不建议")
        self.assertIsNone(mt.chain_verdict(*speech(-30), gain=None)["suggest_gain"])

    def test_clipping_suggests_lower(self):
        res = mt.chain_verdict(*speech(-1), gain=30.0)
        self.assertLess(res["suggest_gain"], 30.0)

    def test_same_device_skips_gap(self):
        raw, _ = speech(-15)
        res = mt.chain_verdict(raw, [], same_device=True, gain=24.0)
        self.assertIsNone(res["gap"])
        self.assertFalse([t for t in texts(res) if "游戏拿到" in t or "链路" in t])

    def test_game_input_index(self):
        names = ["SteelSeries Sonar - Microphone ", "麦克风 (Arctis Nova Pro Wireless)", "麦克风 (2- Shure MV7+)"]
        self.assertEqual(mt.game_input_index(names, {"input": names[2], "input_comm": "SteelSeries Sonar - Microphone"}), 0,
                         "优先通信设备，名字两边空格不影响")
        self.assertEqual(mt.game_input_index(names, {"input": names[2], "input_comm": ""}), 2)
        self.assertIsNone(mt.game_input_index(names, {}))


class SonarProcessingTest(unittest.TestCase):
    def test_reads_fresh_config_by_id(self):
        import sonar
        sel = [{"id": "a", "virtualAudioDevice": "chatCapture", "name": "Deep Voice",
                "data": {"noiseCancelingState": {"enabled": True, "value": 0.9}}}]
        allc = [{"id": "a", "virtualAudioDevice": "chatCapture", "name": "Deep Voice",
                 "data": {"noiseCancelingState": {"enabled": False, "value": 0.9}}}]
        with patch.object(sonar, "_call", side_effect=lambda path, method="GET": sel if path == "configs/selected" else allc):
            proc = sonar.mic_processing()
        self.assertFalse(proc["clearcast"]["enabled"], "/configs/selected 可能是旧数据，以 /configs 为准")
        self.assertEqual(proc["name"], "Deep Voice")


class ChainCardTest(unittest.TestCase):
    """演示模式：检测 → 两条音量条动 → 结论徽章 + 增益建议按钮 → 点了存成全局增益。"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-mic-chain-tests/data')
        from PySide6.QtCore import Qt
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

    def test_run_and_apply_suggestion(self):
        w = self.w
        w.devices.open_detail("mic")
        w.switchTo(w.devices)
        card = w.devices.mic_card.chain
        card.SECONDS = 4  # 测试环境里计时器偏慢：留够至少 3 个 0.5 秒窗口
        card.start()
        # 等到两路都有读数（最多 3 秒）：整套测试一起跑时，第一次画麦克风页会占住界面线程，0.6 秒的固定等待偶尔不够
        for _ in range(60):
            self.QTest.qWait(50)
            if card.meters["raw"].db is not None and card.meters["out"].db is not None:
                break
        self.assertIsNotNone(card.meters["raw"].db)
        self.assertIsNotNone(card.meters["out"].db)
        # 等检测自己结束：SECONDS 秒后由 0.25 秒一次的计时器收尾，多给 3 秒余量
        for _ in range((card.SECONDS + 3) * 10):
            if not card.running:
                break
            self.QTest.qWait(100)
        self.assertFalse(card.running)
        shown = [b.text for b in card.badges.findChildren(self.ui.Badge) if b.isVisible()]
        self.assertTrue(any(t.startswith("游戏拿到的小了") for t in shown), shown)
        self.assertTrue(any("ClearCast" in t for t in shown), shown)
        self.assertFalse(card.fix_btn.isHidden(), "说话偏小 → 显示增益建议按钮")
        v = card.suggested
        with patch.object(w.ctl, "apply_mic_now", lambda vals: None):
            card.fix_btn.click()
            self.QTest.qWait(900)
        self.assertEqual(w.raw["default"].get("mic_gain"), int(v) if v == int(v) else v)
        self.assertIs(w.raw["default"].get("mic_auto_level"), False)
        self.assertTrue(card.fix_btn.isHidden())

    def test_hide_stops(self):
        w = self.w
        w.devices.open_detail("mic")
        w.switchTo(w.devices)
        card = w.devices.mic_card.chain
        card.start()
        self.QTest.qWait(200)
        w.switchTo(w.scenes)
        self.QTest.qWait(200)
        self.assertFalse(card.running, "离开页面就停，不占着麦克风")


if __name__ == "__main__":
    unittest.main()
