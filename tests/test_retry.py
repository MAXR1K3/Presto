"""没设上的项自动补：失败 / 跳过的项记下来，设备开机（hotplug）或每隔一会儿补一次；最近切换里「失败」改成「已补上」。"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scene_switcher as core  # noqa: E402

RAW = {"polling": {"backend": "none", "supported_rates": [1000, 8000]},
       "default": {"polling_rate": 1000},
       "scene": [{"name": "FPS", "processes": ["cs2.exe"], "polling_rate": 8000, "noise_mode": "anc",
                  "keyboard_profile": 2}]}


class FlakySet:
    """耳机没开机（Skipped）、键盘写入出错（OSError）；ok() 之后都能设上。"""

    def __init__(self):
        self.down = True
        self.calls = []

    def __call__(self, key, value):
        self.calls.append(key)
        if self.down and key == "noise_mode":
            raise core.Skipped("耳机未连接")
        if self.down and key == "keyboard_profile":
            raise OSError("写入超时")


class ApplierTest(unittest.TestCase):
    def setUp(self):
        self.cfg = core.parse_config(RAW)
        self.ap = core.Applier(self.cfg, dry_run=True)
        self.set = FlakySet()
        p = patch.object(self.ap, "_set", self.set)
        p.start()
        self.addCleanup(p.stop)

    def test_records_failed_and_skipped(self):
        self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        self.assertEqual(self.ap.unapplied, {"noise_mode": "anc", "keyboard_profile": 2})

    def test_retry_writes_only_missing(self):
        self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        self.set.down, self.set.calls = False, []
        res = self.ap.apply(self.cfg.scenes[0], "cs2.exe", retry=True)
        self.assertEqual(sorted(self.set.calls), ["keyboard_profile", "noise_mode"], "已经设好的轮询率不再写")
        self.assertTrue(all(r["ok"] for r in res))
        self.assertEqual(self.ap.unapplied, {})

    def test_mouse_is_written_first(self):
        self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        self.assertEqual(self.set.calls[0], "polling_rate", "键盘切配置要等 0.15 秒读回，别让轮询率跟着等")

    def test_unplugged_device_is_not_logged_on_every_switch(self):
        """Rakka 一直没插，13 天日志里同样的「跳过」写了 1900 多次。"""
        self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        with self.assertLogs("scene", "INFO") as cm:
            core.log.info("x")
            for _ in range(3):
                self.ap.apply(self.cfg.default)
                self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        self.assertFalse([x for x in cm.output if "noise_mode" in x])
        self.set.down = False
        with self.assertLogs("scene", "INFO") as cm:
            self.ap.apply(self.cfg.default)
            self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        self.assertTrue([x for x in cm.output if "noise_mode" in x], "设上了要写进日志")

    def test_retry_log_quiet(self):
        """补应用每 20 秒一次：同样的「跳过」只记一次，补上了才写日志。"""
        self.ap.apply(self.cfg.scenes[0], "cs2.exe")
        with self.assertLogs("scene", "INFO") as cm:
            core.log.info("x")
            self.ap.apply(self.cfg.scenes[0], "cs2.exe", retry=True)
            self.ap.apply(self.cfg.scenes[0], "cs2.exe", retry=True)
        self.assertEqual(cm.output[1:], [], "跳过原因没变、过程只写调试级")
        self.set.down = False
        with self.assertLogs("scene", "INFO") as cm:
            self.ap.apply(self.cfg.scenes[0], "cs2.exe", retry=True)
        self.assertTrue(any("补应用【FPS】noise_mode" in line for line in cm.output))


class MonitorRetryTest(unittest.TestCase):
    def make(self):
        cfg = core.parse_config(RAW)
        ap = core.Applier(cfg, dry_run=True)
        flaky = FlakySet()
        p = patch.object(ap, "_set", flaky)
        p.start()
        self.addCleanup(p.stop)
        got = []
        mon = core.Monitor(cfg, ap, on_retry=lambda sc, res: got.append((sc.name, res)),
                           foreground_fn=lambda: ("cs2.exe", "Counter-Strike 2", 1234))
        return cfg, ap, flaky, mon, got

    def test_hotplug_retries_now(self):
        cfg, ap, flaky, mon, got = self.make()
        mon._switch(cfg.scenes[0], "cs2.exe", "")
        self.assertTrue(mon._fix_until > time.monotonic())
        mon._handle_hotplug("cs2.exe", "")
        self.assertEqual(got, [], "还是没开机：不回调")
        flaky.down = False
        mon._handle_hotplug("cs2.exe", "")
        self.assertEqual(len(got), 1)
        self.assertEqual({r["key"] for r in got[0][1] if r["ok"]}, {"noise_mode", "keyboard_profile"})

    def test_periodic_retry_in_thread(self):
        cfg, ap, flaky, mon, got = self.make()
        cfg.poll_interval = 0.02
        mon.RETRY_EVERY = 0.05
        mon.start()
        self.addCleanup(mon.stop)
        end = time.monotonic() + 3
        while time.monotonic() < end and mon.active is not cfg.scenes[0]:
            time.sleep(0.02)
        self.assertIs(mon.active, cfg.scenes[0])
        flaky.down = False
        while time.monotonic() < end and not got:
            time.sleep(0.02)
        self.assertTrue(got, "切换后几分钟内会定时补")
        self.assertEqual(ap.unapplied, {})

    def test_gives_up_after_window(self):
        cfg, ap, flaky, mon, got = self.make()
        mon._switch(cfg.scenes[0], "cs2.exe", "")
        mon._fix_until = time.monotonic() - 1  # 过了 5 分钟
        flaky.calls.clear()
        cfg.poll_interval = 0.02
        mon.RETRY_EVERY = 0.01
        mon.active = cfg.scenes[0]
        with patch.object(mon, "_switch"):  # 只看补应用：不让线程开头的切换干扰
            mon.start()
            time.sleep(0.3)
            mon.stop()
            mon.join(1)
        self.assertEqual(flaky.calls, [], "过了时间窗口就不再定时补（等设备插上再补）")


class HistoryAmendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-retry-tests/data')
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
        QTest.qWait(400)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def test_failed_becomes_fixed(self):
        w = self.w
        popups = []
        scene = core.parse_config(RAW).scenes[0]
        first = [{"key": "polling_rate", "old": 1000, "new": 8000, "ok": True, "error": None},
                 {"key": "keyboard_profile", "old": 1, "new": 2, "ok": False, "error": "写入超时"}]
        with patch.object(w.toast, "popup", lambda *a, **k: popups.append(a)):
            w.home.on_switch(scene, "cs2.exe", first)
            row = w.home.history.rows[0]
            self.assertTrue(any(i[1] == "bad" for i in row.items))
            fix = [{"key": "keyboard_profile", "old": 1, "new": 2, "ok": True, "error": None},
                   {"key": "noise_mode", "old": "transparency", "new": "anc", "ok": True, "error": None}]
            w.ctl.retried.emit(scene, fix)
            self.QTest.qWait(50)
        texts = [i[0] for i in row.items]
        self.assertFalse(any(i[1] == "bad" for i in row.items), texts)
        self.assertTrue(any(t.startswith("已补上 · 八宝") for t in texts), texts)
        self.assertTrue(any(t.startswith("已补上 · 耳机") or "降噪" in t for t in texts if t.startswith("已补上")), texts)
        self.assertIs(w.home.history.rows[0], row, "改原来那一行，不新增一行")
        if w.ui["toast"]:
            self.assertEqual(popups[-1][:2], ("已补上「FPS」的 2 项设置", ""))

    def test_partial_fix_keeps_failure(self):
        w = self.w
        scene = core.parse_config(RAW).scenes[0]
        first = [{"key": "keyboard_profile", "old": 1, "new": 2, "ok": False, "error": "写入超时"},
                 {"key": "rakka_profile", "old": 1, "new": 3, "ok": False, "error": "写入超时"}]
        with patch.object(w.toast, "popup"):
            w.home.on_switch(scene, "cs2.exe", first)
            row = w.home.history.rows[0]
            w.ctl.retried.emit(scene, [{"key": "keyboard_profile", "old": 1, "new": 2, "ok": True, "error": None},
                                       {"key": "rakka_profile", "old": 1, "new": 3, "ok": False, "error": "写入超时"}])
            self.QTest.qWait(50)
        self.assertIn(("1 项失败", "bad"), [i[:2] for i in row.items])


if __name__ == "__main__":
    unittest.main()
