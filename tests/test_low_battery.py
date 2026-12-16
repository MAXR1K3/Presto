"""低电量提醒：阈值可调、续航预测文字、低电量时给轮询率封顶（默认关，充电后取消）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mouse_runtime as mr  # noqa: E402
import scene_switcher as core  # noqa: E402

H = 3600
TABLE = [{"rate": 8000, "used": 5 * H, "per_hour": 12.0, "full": 100 / 12 * H},
         {"rate": 2000, "used": 5 * H, "per_hour": 4.0, "full": 25 * H},
         {"rate": 1000, "used": 5 * H, "per_hour": 3.0, "full": 100 / 3 * H}]


class HintTest(unittest.TestCase):
    def test_current_and_lower(self):
        self.assertEqual(mr.low_battery_hint(12, 8000, TABLE), "按 8K 还能用约 1 小时 · 降到 1K 约 4 小时")

    def test_prefers_timer_estimate(self):
        self.assertTrue(mr.low_battery_hint(12, 8000, TABLE, remaining=3 * H).startswith("按 8K 还能用约 3 小时"))

    def test_no_data(self):
        self.assertEqual(mr.low_battery_hint(12, 8000, []), "")
        self.assertEqual(mr.low_battery_hint(12, None, TABLE), "")

    def test_alt_zero_skips_comparison(self):
        self.assertEqual(mr.low_battery_hint(12, 1000, TABLE, alt=0), "按 1K 还能用约 4 小时")

    def test_pick_lower_rate(self):
        self.assertEqual(mr.pick_lower_rate(8000, TABLE), 1000)
        self.assertEqual(mr.pick_lower_rate(4000, TABLE[:2]), 2000)
        self.assertIsNone(mr.pick_lower_rate(1000, TABLE))


class ApplierCapTest(unittest.TestCase):
    def setUp(self):
        raw = {"polling": {"backend": "pulsar_x2cl", "supported_rates": [500, 1000, 2000, 4000, 8000]},
               "default": {"polling_rate": 1000}, "scene": [{"name": "FPS", "processes": ["cs2.exe"], "polling_rate": 8000}]}
        self.cfg = core.parse_config(raw)
        self.ap = core.Applier(self.cfg, dry_run=True)

    def rate_after(self, scene):
        self.ap.apply(scene, "cs2.exe")
        return self.ap.current.get("polling_rate")

    def test_cap_lowers_only_higher_rates(self):
        self.assertEqual(self.rate_after(self.cfg.scenes[0]), 8000)
        self.ap.polling_cap = 2000
        self.assertEqual(self.rate_after(self.cfg.scenes[0]), 2000)
        self.assertEqual(self.rate_after(self.cfg.default), 1000, "本来就比上限低的不动")
        self.ap.polling_cap = None
        self.assertEqual(self.rate_after(self.cfg.scenes[0]), 8000, "取消后回到场景的值")


def mouse(pct, charging=False, rate=8000):
    return {"key": "rx-1", "uid": "a1b2c3", "online": True, "wired": False, "polling_rate": rate,
            "battery": {"percent": pct, "charging": charging}}


class LowBatteryFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-low-battery-tests/data')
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
        w = self.w
        self.popups = []
        self.stack = [patch.object(w.toast, "popup", lambda *a, **k: self.popups.append(a)),
                      patch.object(w.ctl, "read_mouse", lambda: None),
                      patch.object(w.ctl.runtime, "rate_table", lambda key: TABLE)]
        for p in self.stack:
            p.start()
        w._low_notified_keys.clear()
        w._capped_keys = set()
        w.ctl.set_polling_cap(None)
        w.ui.update({"low_mouse": 15, "low_headset": 13, "low_cap": 0})

    def tearDown(self):
        self.w.ctl.set_polling_cap(None)
        for p in reversed(self.stack):
            p.stop()

    def feed(self, *devices):
        self.w._on_mouse_info({"devices": list(devices)})

    def test_threshold_and_hysteresis(self):
        self.w.ui["low_mouse"] = 20
        self.feed(mouse(25))
        self.assertEqual(self.popups, [])
        self.feed(mouse(19))
        self.assertEqual(len(self.popups), 1)
        title, big, detail = self.popups[0][:3]
        self.assertIn("电量低", title)
        self.assertEqual(big, "19%")
        self.assertIn("降到 1K", detail, "带续航预测")
        self.feed(mouse(18))
        self.feed(mouse(22))
        self.assertEqual(len(self.popups), 1, "没回升到提醒值 + 5 以上不重复提醒")
        self.feed(mouse(30, charging=True))
        self.feed(mouse(19))
        self.assertEqual(len(self.popups), 2, "充过电再掉下来会再提醒")

    def test_off(self):
        self.w.ui["low_mouse"] = 0
        self.feed(mouse(5))
        self.assertEqual(self.popups, [])

    def test_cap_default_off(self):
        self.feed(mouse(10))
        self.assertIsNone(self.w.ctl.polling_cap, "默认不降轮询率")

    def test_cap_on_and_released_by_charging(self):
        w = self.w
        if not w.ctl.running:
            w.ctl.start()
            self.addCleanup(w.ctl.stop)
        w.ui["low_cap"] = 1000
        self.feed(mouse(10))
        self.assertEqual(w.ctl.polling_cap, 1000)
        self.assertEqual(w.ctl.applier.polling_cap, 1000, "监控中马上交给 Applier 重新应用")
        self.feed({**mouse(10), "online": False, "battery": None})  # 休眠：读不到电量，封顶不动
        self.assertEqual(w.ctl.polling_cap, 1000)
        self.feed(mouse(17))  # 提醒值 ~ +5 之间：保持
        self.assertEqual(w.ctl.polling_cap, 1000)
        self.feed(mouse(17, charging=True))
        self.assertIsNone(w.ctl.polling_cap, "插线充电后取消封顶")

    def test_turning_cap_on_later_applies_now(self):
        w = self.w
        self.feed(mouse(10))
        self.assertIsNone(w.ctl.polling_cap)
        w.settings.low_cap.setCurrentIndex([v for _, v in self.ui.LOW_CAP_CHOICES].index(2000))
        self.assertEqual(w.ctl.polling_cap, 2000, "已经是低电量：开了马上生效")
        w.settings.low_cap.setCurrentIndex(0)
        self.assertIsNone(w.ctl.polling_cap)

    def test_headset_threshold(self):
        w = self.w
        w._hs_low_notified = False
        w.ui["low_headset"] = 25
        with patch.object(w.devices.headset_card, "runtime_info", lambda: {"remaining": 2 * H}):
            w._on_headset_info({"connected": True, "battery": 25, "charging": False, "spare_battery": 100})
        self.assertEqual(len(self.popups), 1)
        self.assertIn("还能用约 2 小时", self.popups[0][2])
        self.assertIn("备用电池 100%", self.popups[0][2])

    def test_gamepad_threshold(self):
        w = self.w
        w._pad_low_notified = False
        w.ui["low_pad"] = 20
        pad = {"name": "八爪鱼 4", "brand": "飞智", "fd": {"battery": 2}}
        w._pad_low(pad)
        self.assertEqual(self.popups, [])  # 40% 还没到
        w._pad_low(dict(pad, fd={"battery": 0}))  # 读不到电量（服务刚连上报 0）：不提醒
        self.assertEqual(self.popups, [])
        with patch.object(w.devices.gamepad_card, "runtime_info", lambda: {"remaining": 3 * H}):
            w._pad_low(dict(pad, fd={"battery": 1}))
            w._pad_low(dict(pad, fd={"battery": 1}))
        self.assertEqual(len(self.popups), 1, "同一次低电量只提醒一次")
        self.assertEqual(self.popups[0][:2], ("飞智 八爪鱼 4电量低", "20%"))
        self.assertIn("还能用约 3 小时", self.popups[0][2])
        w._pad_low(dict(pad, fd={"battery": 6}))  # 充电后再掉下来会再提醒
        w._pad_low(dict(pad, fd={"battery": 1}))
        self.assertEqual(len(self.popups), 2)
        w.ui["low_pad"] = 0
        w._pad_low_notified = False
        w._pad_low(dict(pad, fd={"battery": 1}))
        self.assertEqual(len(self.popups), 2, "选「不提醒」就不弹")


if __name__ == "__main__":
    unittest.main()
