"""麦克风测试：音量计算、结论、设备挑选、录音分块拼接；界面在演示模式下走一遍（不碰真麦克风）。"""
from __future__ import annotations

import math
import os
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mic_test as mt  # noqa: E402


def tone(db: float, n: int = 2400) -> bytes:
    amp = int(32767 * 10 ** (db / 20))
    return struct.pack(f"<{n}h", *(int(amp * math.sin(i / 7)) for i in range(n)))


class LevelTest(unittest.TestCase):
    def test_peak_db(self):
        self.assertEqual(mt.peak_db(bytes(4800)), mt.SILENT_DB)
        self.assertEqual(mt.peak_db(b""), mt.SILENT_DB)
        self.assertAlmostEqual(mt.peak_db(struct.pack("<2h", 32767, -32768)), 0.0, places=3)
        self.assertAlmostEqual(mt.peak_db(tone(-12)), -12, delta=0.3)
        self.assertAlmostEqual(mt.peak_db(tone(-30) + b"\x01"), -30, delta=0.3)  # 奇数字节不出错

    def test_judge(self):
        cases = {-60: "没有声音", -50: "没在说话？", -30: "偏小", -12: "合适", -4: "偏大", -1: "爆音"}
        for db, text in cases.items():
            self.assertEqual(mt.judge(db)[0], text, db)
        self.assertEqual(mt.judge(-12)[1], "ok")
        self.assertEqual(mt.judge(0)[1], "bad")

    def test_level_fraction(self):
        self.assertEqual(mt.level_fraction(-80), 0.0)
        self.assertEqual(mt.level_fraction(0), 1.0)
        self.assertAlmostEqual(mt.level_fraction(-30), 0.5)

    def test_pick_device_prefers_real_mic(self):
        names = ["SteelSeries Sonar - Microphone ", "麦克风 (Arctis Nova Pro Wireless)",
                 "MOTIV Mix Virtual Output (Shure", "麦克风 (2- Shure MV7+)"]  # 用户电脑上的真实列表
        self.assertEqual(mt.pick_device(names), 3, "不能挑到 MOTIV 的虚拟设备")
        self.assertIsNone(mt.pick_device(names[:3]))


class RecorderTest(unittest.TestCase):
    def test_record_spans_chunks_exactly(self):
        levels, got = [], []
        t = mt.MicTester.__new__(mt.MicTester)
        t.on_level, t.on_recorded = levels.append, got.append
        import threading
        t._rec_lock, t._rec_left, t._rec = threading.Lock(), 0, bytearray()
        t.record(0.12)  # 0.12 秒 = 11520 字节，跨 3 块 4800 字节
        for _ in range(4):
            t._feed(tone(-12))
        self.assertEqual(len(got), 1, "录够了只回调一次")
        self.assertEqual(len(got[0]), int(0.12 * mt.RATE) * 2)
        self.assertEqual(len(levels), 4, "每块都报音量")

    @unittest.skipUnless(mt.IS_WINDOWS, "仅 Windows")
    def test_struct_sizes(self):
        import ctypes
        self.assertEqual(ctypes.sizeof(mt.WAVEFORMATEX), 18)
        self.assertEqual(ctypes.sizeof(mt.WAVEHDR), 48 if ctypes.sizeof(ctypes.c_void_p) == 8 else 32)
        self.assertEqual(ctypes.sizeof(mt.WAVEINCAPSW), 80)


class RouteAdviceTest(unittest.TestCase):
    """声音通道建议：用户电脑上的真实设备名。"""
    SONAR_MIC, MV7, ARCTIS = "SteelSeries Sonar - Microphone ", "麦克风 (2- Shure MV7+)", "麦克风 (Arctis Nova Pro Wireless)"
    OUT = "SteelSeries Sonar - Gaming (Ste"
    ROUTE = {"mode": "classic", "mic": "麦克风 (2- Shure MV7+)", "outputs": {"game": "耳机 (Arctis Nova Pro Wireless)",
                                                                       "chat": "耳机 (Arctis Nova Pro Wireless)"}}

    def advise(self, inp, route, comm=None, out=None, err=""):
        d = {"input": inp, "input_comm": comm if comm is not None else inp, "output": out or self.OUT,
             "output_comm": "SteelSeries Sonar - Chat (Steel"}
        return mt.advise_route(d, route, err)

    def first(self, a):
        return a["badges"][0][:2]

    def test_sonar_with_mv7_is_good(self):
        a = self.advise(self.SONAR_MIC, self.ROUTE)
        self.assertEqual(self.first(a), ("录音：Sonar → Shure MV7+", "ok"))
        self.assertEqual(a["playback"], "Sonar 游戏 → Arctis Nova Pro Wireless")
        self.assertIn(("通话播放：Sonar 聊天 → Arctis Nova Pro Wireless", "neutral"), [b[:2] for b in a["badges"]])

    def test_sonar_with_wrong_mic(self):
        route = dict(self.ROUTE, mic=self.ARCTIS)
        text, kind = self.first(self.advise(self.SONAR_MIC, route))
        self.assertEqual(kind, "warn")
        self.assertIn("Arctis", text)

    def test_sonar_not_running(self):
        b = self.advise(self.SONAR_MIC, None, err="连不上")["badges"][0]
        self.assertEqual(b[:2], ("录音：Sonar 没运行", "bad"))
        self.assertIn("连不上", b[2])

    def test_direct_mv7_motiv_and_headset(self):
        self.assertEqual(self.first(self.advise(self.MV7, None, out="耳机 (Arctis Nova Pro Wireless)")),
                         ("录音：Shure MV7+", "ok"))
        self.assertEqual(self.first(self.advise("MOTIV Mix Virtual Output (Shure", None))[1], "warn")
        self.assertEqual(self.first(self.advise(self.ARCTIS, None)), ("录音：Arctis Nova Pro Wireless", "warn"))

    def test_comm_device_shown_only_when_different(self):
        same = self.advise(self.MV7, None)
        self.assertFalse(any(b[0].startswith("通话录音") for b in same["badges"]))
        diff = self.advise(self.MV7, None, comm=self.ARCTIS)
        self.assertIn(("通话录音：Arctis Nova Pro Wireless", "warn"), [b[:2] for b in diff["badges"]])

    def test_short_device(self):
        for raw, want in ((self.MV7, "Shure MV7+"), (self.OUT, "Sonar 游戏"), (self.SONAR_MIC, "Sonar 麦克风"),
                          ("耳机 (Arctis Nova Pro Wireless)", "Arctis Nova Pro Wireless"),
                          ("P245MS PRO (NVIDIA High Definit", "P245MS PRO")):
            self.assertEqual(mt.short_device(raw), want)

    def test_sonar_routing_parse(self):
        import sonar
        from unittest.mock import patch
        data = {"audioDevices": [{"id": "a", "friendlyName": "耳机 (Arctis Nova Pro Wireless)"},
                                 {"id": "m", "friendlyName": "麦克风 (2- Shure MV7+)"}],
                "mode": "classic",
                "classicRedirections": [{"id": "game", "deviceId": "a"}, {"id": "mic", "deviceId": "m"},
                                        {"id": "chat", "deviceId": "zz"}]}
        with patch.object(sonar, "_call", lambda path, method="GET": data[path]):
            r = sonar.routing()
        self.assertEqual(r, {"mode": "classic", "mic": "麦克风 (2- Shure MV7+)",
                             "outputs": {"game": "耳机 (Arctis Nova Pro Wireless)", "chat": ""}})


class MicTestCardTest(unittest.TestCase):
    """演示模式：监听 → 有音量和结论；录音 → 回放 → 结论。不碰真麦克风。"""

    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-mictest-tests/data')
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.ui.apply_font('Microsoft YaHei UI')

    def card(self):
        c = self.ui.MicTestCard(demo=True)
        c.RECORD_SECONDS = 1
        c.resize(900, 80)
        c.show()
        return c

    def test_live_then_stop(self):
        c = self.card()
        c.toggle_live()
        self.QTest.qWait(700)
        self.assertEqual(c.state, "live")
        self.assertIsNotNone(c.meter.db)
        self.assertFalse(c.rec_btn.isEnabled(), "监听时不能同时录")
        texts = [b.text for b in c.badges.findChildren(self.ui.Badge) if b.isVisible()]
        self.assertTrue(any(t in ("合适", "偏小", "偏大", "爆音", "正在监听") for t in texts), texts)
        c.toggle_live()
        self.assertEqual(c.state, "idle")
        self.assertIsNone(c.meter.db)
        c.close()

    def test_record_playback_verdict(self):
        c = self.card()
        c.toggle_record()
        self.assertEqual(c.state, "recording")
        self.QTest.qWait(1500)
        self.assertEqual(c.state, "playing")
        self.QTest.qWait(1300)
        self.assertEqual(c.state, "idle")
        texts = [b.text for b in c.badges.findChildren(self.ui.Badge) if b.isVisible()]
        self.assertTrue(any(t.startswith("录音：") for t in texts), texts)
        c.close()

    def test_route_card_demo_and_playback_hint(self):
        card = self.ui.MicCard.__new__(self.ui.MicCard)  # 只测声音通道卡 + 测试卡的联动
        route = self.ui.RouteCard(demo=True)
        test = self.ui.MicTestCard(demo=True)
        route.playback_changed.connect(test.set_playback)
        route.resize(1000, 80)
        route.show()
        self.addCleanup(route.close)
        self.addCleanup(test.close)

        def shown():
            return [b.text for b in route.badges.findChildren(self.ui.Badge) if b.isVisible()]
        for _ in range(60):  # 声音通道在后台线程里读：等它读完，不固定等多久
            if "正在读取…" not in shown():
                break
            self.QTest.qWait(50)
        texts = shown()
        self.assertIn("录音：Sonar → Shure MV7+", texts)
        self.assertIn("回放从：Sonar 游戏 → Arctis Nova Pro Wireless", test.card.toolTip())
        del card

    def test_mic_tips_cover_every_setting(self):
        for k in ("gain", "monitor", "denoiser", "compressor", "limiter", "high_pass", "popper", "tone"):
            self.assertIn(k, self.ui.MIC_TIPS)
            self.assertRegex(self.ui.MIC_TIPS[k], "推荐|最好|建议|只显示", f"{k} 要说明怎么设")
        badges = self.ui.mic_processing_badges({"denoiser": 1, "compressor": 2, "limiter": 1, "high_pass": 1,
                                                "popper": 1, "tone": 30})
        self.assertTrue(all(len(b[2]) > 40 for b in badges), "徽章的悬停说明是完整说明")

    def test_hide_stops(self):
        c = self.card()
        c.toggle_live()
        self.QTest.qWait(150)
        c.hide()
        self.assertEqual(c.state, "idle", "离开页面就停止录音")
        c.close()


if __name__ == "__main__":
    unittest.main()
