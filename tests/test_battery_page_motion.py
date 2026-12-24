"""续航页圆环每次打开都从 0 画起，而且等卡片飞入的遮罩揭开才开始（2026-12-16 用户：动效不一定能触发）；
长设备名不把页面撑宽；闪退时 crash.log 记下停在哪一行。"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class BatteryMotionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setProperty("reduceMotion", False)
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求"))]
        for p in cls.patches:
            p.start()
        w = cls.w = cls.ui.MainWindow(demo=True)
        w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        now = time.time()
        st = {"start": now - 9000, "start_pct": 80, "pct": 60, "low": 60, "seen": now - 60, "used": 7200, "drop": 20,
              "exact": True, "why": "charge"}
        w.ctl.runtime.state["uid-razer-g00000h00000001"] = dict(st)  # 没起名字的鼠标：名字是一长串编号
        w.ctl.runtime.state["uid-rog-b00000000001"] = dict(st)
        w.present()
        w.resize(1240, 900)
        for _ in range(60):  # 演示设备陆续读到（手柄最晚）：多一台设备卡片会重建，等到齐了再测
            QTest.qWait(100)
            if "gamepad" in w.ctl.pad_runtime.state and "headset" in w.ctl.headset_runtime.state:
                break
        QTest.qWait(300)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def wait_until(self, fn, ms=4000):
        for _ in range(ms // 10):
            if fn():
                return True
            self.QTest.qWait(10)
        return bool(fn())

    def open_page(self):
        self.w.switchTo(self.w.battery)
        self.addCleanup(self.w.switchTo, self.w.home)
        return self.w._reveal_overlay

    def rings(self):
        return [c.ring for c in self.w.battery.cards.values() if c.ring.pct]

    def check_one_open(self):
        shown = []
        ov = self.open_page()
        ov.revealed.connect(lambda: shown.append(max(r._arc.value for r in self.rings())))
        self.assertTrue(self.rings())
        self.QTest.qWait(150)
        self.assertEqual(shown, [], "还在飞入")
        self.assertTrue(all(r._arc.value == 0 for r in self.rings()), "盖着的时候停在 0")
        self.assertTrue(self.wait_until(lambda: shown))
        self.assertLess(shown[0], 5, "揭开时才从头开始")
        self.assertTrue(self.wait_until(lambda: all(0 < r._arc.value < r.pct for r in self.rings()), 600), "看得见在画")
        self.assertTrue(self.wait_until(lambda: all(r._arc.value == r.pct for r in self.rings())), "画到当前电量")

    def test_plays_every_time(self):
        for _ in range(3):
            self.check_one_open()
            self.w.switchTo(self.w.home)
            self.QTest.qWait(50)

    def test_interrupted_reveal_still_plays(self):
        ov = self.open_page()
        self.QTest.qWait(60)
        ov.finish()  # 飞入中途一滚动就提前结束
        self.assertTrue(self.wait_until(lambda: all(r._arc.value == r.pct for r in self.rings())))

    def test_without_cascade(self):
        with patch.dict(self.w.ui, {"mica": True}):  # 开着 Mica 时没有飞入
            self.w.switchTo(self.w.battery)
            self.addCleanup(self.w.switchTo, self.w.home)
            self.assertTrue(all(r._arc.running() for r in self.rings()))
            self.assertTrue(self.wait_until(lambda: all(r._arc.value == r.pct for r in self.rings())))

    def test_late_reading_plays(self):
        self.open_page()
        self.assertTrue(self.wait_until(lambda: all(r._arc.value == r.pct for r in self.rings())))
        ring = self.ui.RingArt("mouse", "mouse_none", 104, self.w.battery.view)
        self.addCleanup(ring.deleteLater)
        ring.set(None, ring.color)
        ring.show()
        self.QTest.qWait(30)
        ring.set(70, ring.color)
        self.assertTrue(ring._arc.running(), "打开后才读到电量：也从 0 画")
        self.assertTrue(self.wait_until(lambda: ring._arc.value == 70))

    def test_first_open_snapshot_not_squashed(self):
        page = self.w.battery
        for c in page.cards.values():  # 回到「还没打开过」：这次打开时卡片是现建的
            c.deleteLater()
        page.cards = {}
        self.app.processEvents()
        ov = self.open_page()
        self.assertTrue(self.wait_until(lambda: bool(ov.items)))
        snaps = [round(pm.height() / pm.devicePixelRatio()) for pm, _ in ov.items]
        self.QTest.qWait(1500)
        first_row = next(iter(page.cards.values()))
        self.assertIn(first_row.height(), snaps, "飞入的截图和排好版的卡片一样高")

    def test_long_names_do_not_widen_page(self):
        self.open_page()
        self.QTest.qWait(100)
        page = self.w.battery
        card = page.cards["uid-razer-g00000h00000001"]
        self.assertEqual(card.name.text(), "雷蛇 鼠标 0001", "没起名字的鼠标：品牌 + 编号后四位")
        small = self.ui.FitName(page.view)
        self.addCleanup(small.deleteLater)
        small.setText("鼠标 razer-g00000h00000001")
        self.assertLess(small.minimumSizeHint().width(), small.sizeHint().width() // 2)
        self.assertLessEqual(page.view.width(), page.viewport().width())


class CrashLogTest(unittest.TestCase):
    def test_hard_crash_leaves_trace(self):
        here = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as d:
            code = ("import sys, os; from pathlib import Path\n"
                    f"sys.path.insert(0, {json.dumps(str(here))})\n"
                    "from qa_native_design import load_ui\n"
                    f"ui = load_ui(Path({json.dumps(d)}))\n"
                    "ui.setup_crash_log()\n"
                    "def boom(): os.abort()\n"
                    "boom()\n")
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, timeout=120)
            self.assertNotEqual(r.returncode, 0)
            text = (Path(d) / "logs" / "crash.log").read_text(encoding="utf-8")
        self.assertIn("启动 =====", text)
        self.assertIn("in boom", text)


if __name__ == "__main__":
    unittest.main()
