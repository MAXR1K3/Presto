"""鼠标续航计时（mouse_runtime）：计时清零、跨重启、估算剩余时间、没数据时不显示。"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mouse_runtime as mr  # noqa: E402

K = "uid-a1b2c3"
H = 3600


class RuntimeLogic(unittest.TestCase):
    def test_no_data(self):
        rt = mr.MouseRuntime(None)
        self.assertIsNone(rt.info(K))
        rt.update(K, None, False, now=0)        # 休眠读不到电量：不记
        self.assertIsNone(rt.info(K))
        rt.update("", 80, False, now=0)
        self.assertEqual(rt.state, {})

    def test_charging_resets(self):
        rt = mr.MouseRuntime(None)
        rt.update(K, 90, False, now=0)
        rt.update(K, 80, False, now=5 * H)
        self.assertAlmostEqual(rt.info(K, now=5 * H)["elapsed"], 5 * H)
        rt.update(K, 85, True, now=6 * H)       # 插上充电线：清零
        self.assertEqual(rt.info(K, now=6 * H), {"charging": True})
        rt.update(K, 100, False, now=8 * H)     # 拔线：从这一刻开始，计时可信
        info = rt.info(K, now=9 * H)
        self.assertAlmostEqual(info["elapsed"], 1 * H)
        self.assertTrue(info["exact"])
        self.assertIsNone(info["remaining"])    # 才掉 0%：不估算

    def test_first_seen_not_exact(self):
        rt = mr.MouseRuntime(None)
        rt.update(K, 70, False, now=0)
        self.assertFalse(rt.info(K, now=10)["exact"])
        rt2 = mr.MouseRuntime(None)
        rt2.update(K, 99, False, now=0)
        self.assertTrue(rt2.info(K, now=10)["exact"])

    def test_jump_restarts(self):
        """没看到充电（比如关着 Presto 时充的），电量高了一截 → 重新计时。"""
        rt = mr.MouseRuntime(None)
        rt.update(K, 40, False, now=0)
        rt.update(K, 38, False, now=2 * H)      # 小波动不算
        self.assertAlmostEqual(rt.info(K, now=2 * H)["elapsed"], 2 * H)
        rt.update(K, 100, False, now=10 * H)
        info = rt.info(K, now=11 * H)
        self.assertAlmostEqual(info["elapsed"], 1 * H)
        self.assertTrue(info["exact"])

    def test_sleep_gap_keeps_timing(self):
        rt = mr.MouseRuntime(None)
        rt.update(K, 100, True, now=0)
        rt.update(K, 100, False, now=1 * H)
        # 休眠 5 小时读不到（不调用 update），醒来电量 80
        rt.update(K, 80, False, now=6 * H)
        info = rt.info(K, now=6 * H)
        self.assertAlmostEqual(info["elapsed"], 5 * H)
        self.assertAlmostEqual(info["remaining"], 80 / (20 / (5 * H)))   # 4%/h → 20 小时
        # 读不到当前电量时用上次记下的
        self.assertAlmostEqual(rt.info(K, None, now=6 * H)["remaining"], 20 * H)

    def test_switching_mice_pauses_the_idle_one(self):
        """换着用两只鼠标：没在用的那只放着的时间不算进使用时长（用户实测：换回粉色后显示已用近 3 天）。"""
        P = "uid-d4e5f6"
        rt = mr.MouseRuntime(None)
        rt.update(P, 100, False, now=0)
        rt.update(P, 98, False, now=2 * H)          # 粉色用了 2 小时
        for t in range(0, 70 * H, 20):             # 之后换成东京限定用了近 3 天，粉色关着读不到
            if t % 3600 == 0:
                rt.update(K, 90, False, now=2 * H + t)
        self.assertAlmostEqual(rt.info(P, now=72 * H)["elapsed"], 2 * H, msg="放着的时候计时停住")
        rt.update(P, 98, False, now=72 * H)          # 换回粉色
        self.assertAlmostEqual(rt.info(P, now=73 * H)["elapsed"], 3 * H, msg="接着之前的 2 小时算")
        self.assertTrue(rt.info(P, now=73 * H)["exact"])

    def test_sleep_without_other_mouse_still_counts(self):
        """只有一只鼠标时，休眠（读不到）的时间照算，跟以前一样。"""
        rt = mr.MouseRuntime(None)
        rt.update(K, 100, False, now=0)
        rt.update(K, 95, False, now=10 * H)
        self.assertAlmostEqual(rt.info(K, now=10 * H)["elapsed"], 10 * H)

    def test_each_mouse_separate(self):
        rt = mr.MouseRuntime(None)
        rt.update(K, 100, False, now=0)
        rt.update("uid-d4e5f6", 50, True, now=0)
        self.assertFalse(rt.info(K, now=H)["charging"])
        self.assertTrue(rt.info("uid-d4e5f6", now=H)["charging"])

    def test_estimate(self):
        self.assertIsNone(mr.estimate_remaining(100, 98, 2 * H))      # 掉得太少
        self.assertIsNone(mr.estimate_remaining(100, 80, 10 * 60))    # 时间太短
        self.assertIsNone(mr.estimate_remaining(None, 80, 2 * H))
        self.assertAlmostEqual(mr.estimate_remaining(100, 76, 3 * H), 76 / 8 * H)

    def test_format(self):
        self.assertEqual(mr.fmt_elapsed(12 * 60 + 5), "12 分钟")
        self.assertEqual(mr.fmt_elapsed(3 * H + 25 * 60), "3 小时 25 分")
        self.assertEqual(mr.fmt_elapsed(52 * H), "2 天 4 小时")
        self.assertEqual(mr.fmt_short_elapsed(3 * H + 25 * 60), "3小时25分")
        self.assertEqual(mr.fmt_remaining(0.5 * H), "不到 1 小时")
        self.assertEqual(mr.fmt_remaining(10.6 * H), "约 11 小时")
        self.assertEqual(mr.fmt_remaining(80 * H), "约 3 天")


class HeadsetRules(unittest.TestCase):
    """耳机：8 档电量（两档以上才算跳高 / 才估算）、只算开着的时间、换电池重新计时。"""

    def rt(self, path=None):
        return mr.BatteryRuntime(path, jump=mr.HEADSET_JUMP, min_drop=mr.HEADSET_MIN_DROP, active_only=True)

    def test_only_counts_time_when_on(self):
        rt = self.rt()
        rt.update("headset", 100, True, now=0)
        for t in range(0, 2 * H + 1, 20):          # 开着 2 小时，每 20 秒读一次
            rt.update("headset", 100, False, now=H + t)
        # 关机 10 小时（读不到电量，不调用 update），再开机
        rt.update("headset", 87, False, now=13 * H)
        info = rt.info("headset", now=13 * H)
        self.assertAlmostEqual(info["elapsed"], 2 * H)   # 关机的 10 小时不算
        self.assertEqual(info["why"], "charge")

    def test_one_level_bounce_is_not_a_swap(self):
        rt = self.rt()
        rt.update("headset", 100, False, now=0)
        for t in range(20, 3 * H, 20):
            rt.update("headset", 62, False, now=t)
        rt.update("headset", 75, False, now=3 * H)   # 回升一档（电压抖动）：不重新计时
        self.assertAlmostEqual(rt.info("headset", now=3 * H)["elapsed"], 3 * H, delta=1)

    def test_swap_battery_restarts(self):
        rt = self.rt()
        rt.update("headset", 100, False, now=0)
        rt.update("headset", 25, False, now=20)
        rt.update("headset", 100, False, now=40)     # 换上充满的备用电池
        info = rt.info("headset", now=40)
        self.assertEqual(info["why"], "jump")
        self.assertTrue(info["exact"])
        self.assertEqual(info["elapsed"], 0)

    def test_estimate_needs_two_levels(self):
        rt = self.rt()
        rt.update("headset", 100, False, now=0)
        t = 0
        for pct, hours in ((87, 1), (75, 3)):
            while t < hours * H:
                t += 20
                rt.update("headset", pct, False, now=t)
            info = rt.info("headset", now=t)
            if pct == 87:
                self.assertIsNone(info["remaining"])  # 只掉一档：不估算
            else:
                self.assertAlmostEqual(info["remaining"], 75 / (25 / (3 * H)), delta=60)  # 9 小时

    def test_used_time_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "headset_runtime.json"
            rt = self.rt(p)
            rt.update("headset", 100, False, now=0)
            for t in range(20, H + 1, 20):
                rt.update("headset", 100, False, now=t)
            rt._save()                                # 退出前最后一次存（平时每 5 分钟存一次）
            again = self.rt(p)
            self.assertAlmostEqual(again.info("headset")["elapsed"], H)


class HistoryRecords(unittest.TestCase):
    """续航记录：实际使用时间、看着时才算耗电、充电记录、每日使用、各轮询率耗电、以往平均、新旧文件格式。"""

    def run_awake(self, rt, key, t0, hours, pct_from, pct_to, rate=None, step=20):
        """连续读数（每 step 秒一次）hours 小时，电量从 pct_from 线性掉到 pct_to。返回结束时间。"""
        n = int(hours * H / step)
        for i in range(n + 1):
            pct = round(pct_from - (pct_from - pct_to) * i / n)
            rt.update(key, pct, False, now=t0 + i * step, rate=rate)
        return t0 + n * step

    def test_awake_excludes_sleep_and_unseen_drop(self):
        rt = mr.MouseRuntime(None)
        t = self.run_awake(rt, K, 0, 2, 100, 90)               # 醒着用 2 小时，掉 10%
        rt.update(K, 80, False, now=t + 8 * H)                  # 休眠 / Presto 没开 8 小时，期间掉的 10% 没看着
        info = rt.info(K, now=t + 8 * H)
        self.assertAlmostEqual(info["awake"], 2 * H, delta=30)
        self.assertAlmostEqual(info["elapsed"], 10 * H, delta=30)   # 「已连续使用」照旧含休眠
        self.assertEqual(rt.state[K]["drop"], 10)                   # 只算看着时掉的
        self.assertAlmostEqual(info["remaining"], 80 / (10 / (2 * H)), delta=120)  # 按实际使用：16 小时
        self.assertEqual(info["basis"], "now")

    def test_cycle_archived_on_charge_and_jump(self):
        rt = mr.MouseRuntime(None)
        rt.update(K, 100, True, now=0)
        t = self.run_awake(rt, K, H, 3, 100, 70, rate=8000)
        rt.update(K, 70, True, now=t + 60)                      # 插线充电：上一轮记一条
        self.assertEqual(len(rt.history[K]), 1)
        c = rt.history[K][0]
        self.assertEqual((c["start_pct"], c["end_pct"], c["drop"], c["rate"], c["end_why"]),
                         (100, 70, 30, 8000, "charge"))
        self.assertAlmostEqual(c["used"], 3 * H, delta=30)
        rt.update(K, 100, False, now=t + 2 * H)                 # 拔线
        t = self.run_awake(rt, K, t + 2 * H + 20, 1, 100, 85, rate=1000)
        rt.update(K, 100, False, now=t + 5 * H)                 # 在别处充过：跳高也记一条
        self.assertEqual(rt.history[K][-1]["end_why"], "jump")
        rt.update(K, 100, True, now=t + 6 * H)                  # 刚拔线就插回去（没怎么用）：不记
        self.assertEqual(len(rt.history[K]), 2)
        self.assertEqual(rt.cycles(K)[0]["end_why"], "jump")    # 新的在前

    def test_history_average_estimate_and_compare(self):
        rt = mr.MouseRuntime(None)
        rt.update(K, 100, True, now=0)
        t = self.run_awake(rt, K, 1, 10, 100, 80, step=60)      # 以往：每小时 2%
        rt.update(K, 80, True, now=t + 60)
        rt.update(K, 100, False, now=t + 120)
        info = rt.info(K, now=t + 120)
        self.assertEqual(info["basis"], "history")              # 这次还没掉电：按以往平均
        self.assertAlmostEqual(info["remaining"], 100 / (2 / H), delta=60)   # 50 小时
        self.assertAlmostEqual(info["full"], 50 * H, delta=60)
        t2 = self.run_awake(rt, K, t + 180, 2, 100, 94, step=60)  # 这次每小时 3%
        info = rt.info(K, now=t2)
        self.assertEqual(info["basis"], "now")
        self.assertAlmostEqual(info["compare"], 0.5, delta=0.05)  # 比平时快 50%

    def test_daily_and_rates(self):
        rt = mr.MouseRuntime(None)
        base = time.mktime((2026, 11, 26, 12, 0, 0, 0, 0, -1))
        t = self.run_awake(rt, K, base, 1, 100, 97, rate=8000)
        self.run_awake(rt, K, t + 20, 2, 97, 95, rate=1000)
        days = rt.day_usage(K, 2, now=base)
        self.assertEqual(days[0], 0.0)
        self.assertAlmostEqual(days[1], 3 * H, delta=60)
        rows = {r["rate"]: r for r in rt.rate_table(K)}
        self.assertAlmostEqual(rows[8000]["per_hour"], 3, delta=0.1)
        self.assertAlmostEqual(rows[1000]["per_hour"], 1, delta=0.1)
        self.assertEqual([r["rate"] for r in rt.rate_table(K)], [8000, 1000])   # 高的在前

    def test_file_v2_roundtrip_and_old_format(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mouse_runtime.json"
            p.write_text('{"uid-a1b2c3": {"start": 0, "start_pct": 45, "pct": 20, "seen": 100, "exact": false}}',
                         encoding="utf-8")
            rt = mr.MouseRuntime(p)                     # 旧格式：整份是 state
            self.assertEqual(rt.state[K]["start_pct"], 45)
            rt.update(K, 20, True, now=200)             # 充电：旧的一轮记进记录（掉了 25%）
            again = mr.MouseRuntime(p)
            self.assertEqual(again.history[K][0]["start_pct"], 45)
            self.assertTrue(again.state[K]["charging"])

    def test_charge_interval(self):
        rt = mr.MouseRuntime(None)
        rt.history[K] = [{"start": 0, "end": 3 * 86400, "used": 30 * H, "drop": 90},
                         {"start": 3 * 86400, "end": 7 * 86400, "used": 40 * H, "drop": 95}]
        self.assertAlmostEqual(rt.charge_interval(K), 3.5 * 86400)
        self.assertIsNone(mr.MouseRuntime(None).charge_interval(K))


class Persistence(unittest.TestCase):
    def test_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mouse_runtime.json"
            rt = mr.MouseRuntime(p)
            rt.update(K, 100, True, now=0)
            rt.update(K, 100, False, now=H)
            rt.update(K, 90, False, now=3 * H)
            again = mr.MouseRuntime(p)            # 重启程序
            info = again.info(K, now=4 * H)
            self.assertAlmostEqual(info["elapsed"], 3 * H)
            self.assertTrue(info["exact"])
            again.update(K, 88, False, now=4 * H)  # 接着算，不重新开始
            self.assertAlmostEqual(again.info(K, now=4 * H)["elapsed"], 3 * H)

    def test_only_writes_on_change(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mouse_runtime.json"
            rt = mr.MouseRuntime(p)
            rt.update(K, 90, False, now=0)
            p.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
            m = p.stat().st_mtime_ns
            rt.update(K, 90, False, now=20)       # 电量没变：不写文件
            self.assertEqual(p.stat().st_mtime_ns, m)

    def test_bad_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mouse_runtime.json"
            p.write_text("{坏的", encoding="utf-8")
            self.assertEqual(mr.MouseRuntime(p).state, {})


class RuntimeUi(unittest.TestCase):
    """鼠标详情 / 瓦片：演示数据显示连续使用和预计；充电中、没数据时不显示预计。"""

    @classmethod
    def setUpClass(cls):
        from unittest.mock import patch
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.m = load_ui(Path(cls.tmp.name))
        from PySide6.QtWidgets import QApplication
        from PySide6.QtTest import QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.m.AppIcons, "locate_installed"), patch.object(cls.m.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求"))]
        for p in cls.patches:
            p.start()
        cls.w = cls.m.MainWindow(demo=True)
        cls.w.presence_timer.stop()
        cls.w.show()
        for _ in range(100):  # 等演示读数到（留足余量）
            QTest.qWait(50)
            if len(cls.w.devices.mouse_cards) >= 2 and all(c.last for c in cls.w.devices.mouse_cards.values()):
                break

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()
        cls.tmp.cleanup()

    def test_demo_runtime(self):
        c = self.w.devices.mouse_cards["uid-a1b2c3"]
        self.assertTrue(c.v_runtime.isVisibleTo(c))
        self.assertEqual(c.v_runtime.text(), "1 天 9 小时")
        self.assertEqual(c.v_runtime.awake.text(), "9 小时 30 分")   # 不含休眠的实际使用时间
        texts = [b.text for b in c.runtime_badges.badges[:c.runtime_badges._n]]
        self.assertTrue(texts[0].startswith("预计还能用 约"))
        self.assertTrue(texts[1].startswith("比平时快"), texts)
        tile = next(s for s in self.w.devices.specs() if s["key"] == "mouse:uid-a1b2c3")
        self.assertTrue(tile["extra"].startswith("剩约"))

    def test_charging_no_estimate(self):
        c = self.w.devices.mouse_cards["uid-d4e5f6"]
        self.assertEqual(c.v_runtime.text(), "充电中")
        texts = [b.text for b in c.runtime_badges.badges[:c.runtime_badges._n]]
        self.assertFalse(any("预计" in t for t in texts))
        tile = next(s for s in self.w.devices.specs() if s["key"] == "mouse:uid-d4e5f6")
        self.assertEqual(tile["extra"], "")

    def test_no_record_hidden(self):
        c = self.w.devices.mouse_cards["uid-a1b2c3"]
        saved = self.w.ctl.runtime.state.pop("uid-a1b2c3")
        try:
            c._show_runtime()
            self.assertFalse(c.v_runtime.isVisibleTo(c))
        finally:
            self.w.ctl.runtime.state["uid-a1b2c3"] = saved
            c._show_runtime()

    def test_headset_detail(self):
        hc = self.w.devices.headset_card
        for _ in range(100):
            if hc.info:
                break
            from PySide6.QtTest import QTest
            QTest.qWait(50)
        self.assertTrue(hc.v_runtime.isVisibleTo(hc))
        self.assertEqual(hc.v_runtime.text(), "5 小时 10 分")
        texts = [b.text for b in hc.v_runtime.badges.badges[:hc.v_runtime.badges._n]]
        self.assertTrue(texts[0].startswith("预计还能用"), texts)
        self.assertTrue(texts[1].endswith("换电池算起"), texts)
        tile = next(s for s in self.w.devices.specs() if s["key"] == "headset")
        self.assertEqual(tile["extra"], "备用 100%")   # 瓦片不加续航，不挤掉备用电池

    def test_mouse_detail_history(self):
        c = self.w.devices.mouse_cards["uid-a1b2c3"]
        self.assertTrue(c.history.isVisibleTo(c))
        self.assertGreaterEqual(c.history.rates.grid.rowCount(), 4)    # 表头 + 8000 / 4000 / 1000
        self.assertIn("2.6 倍", c.history.rates.head_badges.badges[0].text)
        self.assertGreaterEqual(c.history.cycles.grid.rowCount(), 6)   # 表头 + 这一轮 + 4 条记录

    def test_battery_page(self):
        from PySide6.QtTest import QTest
        bp = self.w.battery
        self.w.switchTo(bp)
        QTest.qWait(300)
        self.assertEqual(list(bp.cards), ["uid-a1b2c3", "uid-d4e5f6", "headset"])
        names = [r["name"] for r in bp.heat.rows]
        self.assertEqual(len(set(names)), 3, "每日使用表里三台设备的名字要分得开")
        self.assertEqual(len(bp.heat.days), 14)
        self.assertAlmostEqual(bp.heat.rows[0]["secs"][-1], 3.5 * 3600, delta=120)    # 今天在最后一格（演示读数会再加几秒）
        bp.span.setCurrentItem("30")
        QTest.qWait(100)
        self.assertEqual(len(bp.heat.days), 30)
        bp.span.setCurrentItem("14")
        b = bp.cards["uid-a1b2c3"].badges
        self.assertTrue(any("比平时快" in x.text for x in b.badges[:b._n]))
        opened = []
        orig = self.w.open_device
        self.w.open_device = opened.append
        try:
            bp.cards["headset"].clicked.emit("headset")
            bp._open("uid-d4e5f6")
        finally:
            self.w.open_device = orig
        self.assertEqual(opened, ["headset", "mouse:uid-d4e5f6"])

    def test_track_aggregates_cable_and_dongle(self):
        rt = self.m.mouse_runtime.MouseRuntime(None)
        self.w.ctl.runtime, old = rt, self.w.ctl.runtime
        try:
            devs = [{"key": "a", "uid": "zz", "online": True, "battery": {"percent": 60, "charging": False}},
                    {"key": "b", "uid": "zz", "wired": True, "battery": {"percent": 61, "charging": True}},
                    {"key": "c", "online": False}]
            self.w.devices._track_runtime(devs, lambda d: f"uid-{d['uid']}" if d.get("uid") else d["key"])
            self.assertEqual(rt.info("uid-zz"), {"charging": True})
            self.assertNotIn("c", rt.state)
        finally:
            self.w.ctl.runtime = old


if __name__ == "__main__":
    unittest.main()
