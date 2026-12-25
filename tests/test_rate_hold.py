"""晚点降轮询率（少写鼠标存储区）、休眠鼠标不补成上一个场景的轮询率。纯逻辑，不访问硬件。"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scene_switcher as core  # noqa: E402


def make(drop_delay=30.0):
    cfg = core.parse_config({
        "default": {"polling_rate": 250}, "polling": {"backend": "pulsar_x2cl", "supported_rates": [250, 500, 1000, 2000]},
        "scene": [{"name": "游戏", "processes": ["g.exe"], "polling_rate": 2000},
                  {"name": "游戏2", "processes": ["h.exe"], "polling_rate": 2000},
                  {"name": "办公", "processes": ["w.exe"], "polling_rate": 500}]})
    ap = core.Applier(cfg, dry_run=True)
    ap.dry_run, ap.drop_delay = False, drop_delay
    ap.current["polling_rate"] = 250
    ap.written, ap.asleep = [], False

    def set_polling(rate):
        if ap.asleep:
            ap.polling_pending = rate
            raise core.Skipped("休眠")
        ap.written.append(rate)
        ap.polling_pending = None
    ap._set_polling = set_polling
    return cfg, ap


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class HoldTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        p = patch.object(core.time, "monotonic", self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.cfg, self.ap = make()
        self.game, self.game2, self.work = self.cfg.scenes

    def test_raise_is_immediate_and_bounce_writes_nothing(self):
        self.ap.apply(self.game)
        self.assertEqual(self.ap.written, [2000], "升档马上写")
        self.assertEqual(self.ap.apply(self.cfg.default), [], "降档先不写，也不当成改动")
        self.assertEqual((self.ap.polling_hold[0], self.ap.hold_note), (250, "held"))
        self.clock.t += 10
        self.assertIsNone(self.ap.flush_hold())
        self.ap.apply(self.game)
        self.assertEqual(self.ap.hold_note, "kept")
        self.clock.t += 60
        self.assertIsNone(self.ap.flush_hold(), "切回来就取消")
        self.assertEqual(self.ap.written, [2000])

    def test_drops_when_time_is_up(self):
        self.ap.apply(self.game)
        self.ap.apply(self.cfg.default)
        self.clock.t += 31
        self.assertEqual(self.ap.flush_hold(), {"old": 2000, "new": 250})
        self.assertEqual((self.ap.written, self.ap.current["polling_rate"]), ([2000, 250], 250))
        self.assertIsNone(self.ap.flush_hold(), "只降一次")

    def test_another_lower_scene_uses_its_own_rate(self):
        self.ap.apply(self.game)
        self.ap.apply(self.cfg.default)
        self.clock.t += 5
        self.ap.apply(self.work)
        self.clock.t += 31
        self.assertEqual(self.ap.flush_hold(), {"old": 2000, "new": 500})

    def test_zero_delay_unknown_rate_and_low_battery_do_not_wait(self):
        for prep in ("off", "unknown", "cap"):
            with self.subTest(prep):
                cfg, ap = make(0 if prep == "off" else 30)
                ap.apply(cfg.scenes[0])
                if prep == "unknown":
                    ap.current.pop("polling_rate")
                if prep == "cap":
                    ap.polling_cap = 500
                ap.apply(cfg.default)
                self.assertEqual(ap.written, [2000, 250])

    def test_failed_drop_is_left_to_retry(self):
        self.ap.apply(self.game)
        self.ap.apply(self.cfg.default)
        self.clock.t += 31

        def fail(_rate):
            raise OSError("写入失败")
        good, self.ap._set_polling = self.ap._set_polling, fail
        self.assertIsNone(self.ap.flush_hold())
        self.assertEqual(self.ap.unapplied, {"polling_rate": 250})
        self.ap._set_polling = good
        self.ap.apply(self.cfg.default, retry=True)
        self.assertEqual(self.ap.written, [2000, 250])

    def test_pause_cancels_hold(self):
        self.ap.apply(self.game)
        self.ap.apply(self.cfg.default)
        self.ap.original = {}
        self.ap.restore()
        self.assertIsNone(self.ap.polling_hold)


class SleepingMouseTest(unittest.TestCase):
    def test_woken_mouse_does_not_get_previous_scene_rate(self):
        cfg, ap = make(0)
        ap.asleep = True
        ap.apply(cfg.scenes[0])
        self.assertEqual(ap.polling_pending, 2000)
        ap.apply(cfg.default)
        ap.asleep = False
        self.assertFalse(ap.retry_pending_polling())
        self.assertEqual(ap.written, [], "回到桌面，鼠标本来就是 250，不能补成 2000")

    def test_waiting_for_a_sleeping_mouse_does_not_flood_the_log(self):
        """每 20 秒试一次；装上 1.2 当天在真机日志里看到每次都写两行。"""
        cfg = core.parse_config({"default": {}, "polling": {"backend": "pulsar_x2cl", "supported_rates": [250]}})
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run, ap.polling_pending = False, 250
        mice = Mock(**{"set_polling.return_value": (0, 1), "effective.return_value": 250})
        mice.name = "Pulsar"
        with patch.object(core.caps, "MICE", [mice]), patch.object(ap, "_set_generic_polling"), \
                self.assertNoLogs("scene", "INFO"):
            for _ in range(3):
                self.assertFalse(ap.retry_pending_polling())
        self.assertEqual(mice.set_polling.call_count, 3)

    def test_owed_rate_survives_switching_between_equal_scenes(self):
        cfg, ap = make(0)
        ap.apply(cfg.scenes[0])
        ap.polling_pending = 2000          # 另一只在睡，还欠着
        ap.apply(cfg.scenes[1])
        self.assertTrue(ap.retry_pending_polling())
        self.assertEqual(ap.written, [2000, 2000])


class MonitorTest(unittest.TestCase):
    def test_monitor_reports_the_late_drop(self):
        cfg, ap = make(0.15)
        cfg.poll_interval, cfg.stable_ticks = 0.02, 1
        fg, got, done = {"exe": "g.exe"}, [], threading.Event()

        def on_rate(old, new):
            got.append((old, new))
            done.set()
        mon = core.Monitor(cfg, ap, foreground_fn=lambda: (fg["exe"], "", 1), hwnd_fn=lambda: 0,
                           game_fn=lambda *_: None, on_rate=on_rate)
        mon.start()
        end = time.time() + 5
        while 2000 not in ap.written and time.time() < end:
            time.sleep(0.02)
        fg["exe"] = "x.exe"
        self.assertTrue(done.wait(5))
        mon.stop()
        mon.join(3)
        self.assertEqual(got, [(2000, 250)])


class UiTest(unittest.TestCase):
    """没写设备也算一次切换：提示卡、概览、最近切换都要说清楚「稍后再降」。"""

    @classmethod
    def setUpClass(cls):
        import tempfile

        from qa_native_design import load_ui
        cls.patches = [patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求"))]
        for p in cls.patches:
            p.start()
        cls.ui = load_ui(Path(tempfile.mkdtemp(prefix="presto-hold-")) / "data")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.w = cls.ui.MainWindow(demo=True)

    @classmethod
    def tearDownClass(cls):
        cls.w.ctl.applier = None
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in cls.patches:
            p.stop()

    def test_held_kept_and_dropped(self):
        w, home = self.w, self.w.home
        w.ctl.stop()
        cfg, ap = make()
        w.ctl.applier, w.ctl.current_rate = ap, 2000
        ap.current["polling_rate"] = 2000
        with patch.dict(w.ui, {"toast": True}), patch.object(w.toast, "popup") as popup:
            ap.polling_hold, ap.hold_note = (250, time.monotonic() + 30), "held"
            w.ctl.switched.emit(cfg.default, "a.exe", [])
            title, big, rows = popup.call_args.args[:3]
            self.assertEqual((title, big, rows[0]), ("已切换到「默认」", "2000 Hz", ("轮询率", "30 秒后降到 250 Hz")))
            self.assertEqual(home.history.rows[0]._rate_txt, "稍后 250 Hz")
            self.assertEqual(home.status.rate.text(), "2000 Hz", "概览写现在真正的轮询率")

            ap.polling_hold, ap.hold_note, ap.current["polling_rate"] = None, "", 250
            w.ctl.rate_dropped.emit(2000, 250)
            self.assertEqual((home.history.rows[0]._rate_txt, home.status.rate.text(), w.ctl.current_rate),
                             ("250 Hz", "250 Hz", 250))
            popup.reset_mock()

            ap.current["polling_rate"], ap.hold_note = 2000, "kept"
            w.ctl.switched.emit(cfg.scenes[0], "g.exe", [])
            self.assertEqual(popup.call_args.args[1], "2000 Hz")
            self.assertEqual(home.history.rows[0]._rate_txt, "2000 Hz")

    def test_setting_reaches_applier(self):
        self.assertEqual(self.w.ctl.drop_delay(), 30)
        _cfg, self.w.ctl.applier = make()
        page = self.w.settings
        page.drop_delay.setCurrentIndex(0)
        self.assertEqual(self.w.ctl.applier.drop_delay, 0)
        page.drop_delay.setCurrentIndex(2)


if __name__ == "__main__":
    unittest.main()
