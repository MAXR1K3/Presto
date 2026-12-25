"""概览小处（2026-12-08）：手动改动标「手动」、暂停时主色「开始监控」、没有记录时「最近切换」收起、
切换记录补键盘配置名；设置页导出诊断信息（diag_export）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import diag_export  # noqa: E402


class DiagExportTest(unittest.TestCase):
    def test_zip_contents_scrubbed(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "logs").mkdir()
            (d / "logs" / "presto.log").write_text("打开 C:\\Users\\Alice\\game.exe 电脑 ALICE-PC\n", encoding="utf-8")
            (d / "logs" / "presto.log.1").write_text("旧日志\n", encoding="utf-8")
            (d / "config.toml").write_text('[[scene]]\nname = "CS2"\n', encoding="utf-8")
            dest = d / "out" / diag_export.default_name()
            names = diag_export.build(dest, d, d / "config.toml", app="Presto", version="3.6",
                                      devices=diag_export.device_text(["鼠标 · 无线"], {"耳机": {"battery": 75}, "空": None}),
                                      words=["C:\\Users\\Alice", "ALICE-PC", "Alice"])
            self.assertEqual(names[0], "说明.txt")
            self.assertIn("logs/presto.log", names)
            self.assertNotIn("pending_restore.json", names, "没有就不放")
            with zipfile.ZipFile(dest) as z:
                log = z.read("logs/presto.log").decode("utf-8")
                self.assertNotIn("Alice", log)
                self.assertNotIn("ALICE-PC", log)
                self.assertIn("<本机>", log)
                self.assertIn('name = "CS2"', z.read("config.toml").decode("utf-8"))
                dev = z.read("设备.txt").decode("utf-8")
                self.assertIn("鼠标 · 无线", dev)
                self.assertIn('"battery": 75', dev)
                self.assertNotIn("[空]", dev, "没读数的不写")
            self.assertFalse(list(dest.parent.glob("*.part")), "写完换名，不留半个文件")

    def test_default_name(self):
        self.assertRegex(diag_export.default_name(0), r"^Presto-诊断-\d{8}-\d{4}\.zip$")


class OverviewUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-overview-tests/data')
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

    def wait(self, cond, ms=4000):
        for _ in range(ms // 50):
            if cond():
                return True
            self.QTest.qWait(50)
        return cond()

    def test_start_button_primary_when_paused(self):
        home, ctl = self.w.home, self.w.ctl
        if ctl.running:
            ctl.stop()
        self.assertTrue(home.start_btn.isVisibleTo(home))
        self.assertFalse(home.toggle_btn.isVisibleTo(home))
        self.assertIsInstance(home.start_btn, self.ui.PrimaryPushButton)
        ctl.start()
        self.assertFalse(home.start_btn.isVisibleTo(home))
        self.assertTrue(home.toggle_btn.isVisibleTo(home))
        self.assertEqual(home.toggle_btn.text(), "暂停监控")

    def test_dark_primary_softened(self):
        """深色主题：主按钮的底比开关 / 选中条的黄暗一档；字是墨黑。浅色主题就是品牌黄。"""
        from PySide6.QtGui import QColor
        kit, tk = self.ui.ui_kit, self.ui.tk
        was = kit.qconfig.mode
        self.addCleanup(self.ui.setTheme, was)

        def middle(btn):
            btn.setParent(self.w)
            btn.resize(80, 34)
            return btn.grab().toImage().pixelColor(8, 17)
        self.ui.setTheme(self.ui.Theme.LIGHT)
        b = self.ui.PrimaryPushButton("确定")
        self.assertEqual(middle(b).name(), QColor(tk.BRAND).name())
        self.ui.setTheme(self.ui.Theme.DARK)
        self.assertEqual(middle(b).name(), QColor(tk.BRAND_BUTTON_DARK).name())
        self.assertLess(QColor(tk.BRAND_BUTTON_DARK).lightness(), self.ui.themeColor().lightness() + 1)
        self.assertLess(QColor(tk.BRAND_BUTTON_DARK).value(), self.ui.themeColor().value())
        self.assertEqual(kit.qconfig.accent["ink"].name(), QColor(tk.INK).name())
        b.deleteLater()

    def test_empty_history_collapsed(self):
        h = self.ui.HistoryList()
        self.assertLess(h.maximumHeight(), h.full_height() // 3, "没有记录：只留一行")
        h.add("10:00:00", "CS2", "cs2.exe", "1000 Hz", 1000, False)
        self.assertEqual(h.maximumHeight(), h.full_height(), "有了第一条：伸展到记满 8 行")

    def test_manual_mark(self):
        ctl, home = self.w.ctl, self.w.home
        if not ctl.running:
            ctl.start()
        ctl.read_headset()
        self.assertTrue(self.wait(lambda: (self.w.devices.headset_card.info or {}).get("connected")))
        ctl.mark_manual("noise_mode", "transparent")
        self.assertEqual(ctl.applier.current["noise_mode"], "transparent", "下次切场景按实际比较")
        cell = dict((c[0], c) for c in home.now_items())["耳机降噪"]
        self.assertTrue(cell[1].endswith("· 手动"))
        self.assertTrue(cell[2])
        same = ctl.applier.scene
        ctl.applier.apply(same)
        ctl.switched.emit(same, "", [])
        self.assertEqual(ctl.manual, {"noise_mode": "transparent"}, "同一场景重新应用（插拔设备 / 保存配置）：手动值还在，标记也在")
        cfg = self.ui.core.parse_config(self.w.raw)
        other = next(x for x in [cfg.default, *cfg.scenes] if x.name != same.name)
        ctl.applier.apply(other)
        ctl.switched.emit(other, "", [])
        self.assertEqual(ctl.manual, {}, "切场景后按场景设置，不再标手动")
        self.assertFalse(dict((c[0], c) for c in home.now_items())["耳机降噪"][1].endswith("手动"))
        ctl.mark_manual("noise_mode", "anc")
        ctl.stop()
        self.assertEqual(ctl.manual, {}, "暂停时清掉")
        ctl.mark_manual("noise_mode", "anc")
        self.assertEqual(ctl.manual, {}, "暂停时手动改不算（没有场景会盖回去）")
        ctl.start()

    def test_history_relabel_profile_names(self):
        home = self.w.home
        card = self.w.devices.kb_cards["keyboard"]
        card.on_info({"error": "没插"})
        home._history_names = None
        sc = self.ui.core.parse_config(self.w.raw).default
        home.on_switch(sc, "cs2.exe", [{"key": "keyboard_profile", "ok": True, "old": 1, "new": 2},
                                       {"key": "noise_mode", "ok": True, "old": "anc", "new": "off"}])
        row = home.history.rows[0]
        self.assertTrue(any(t[0].endswith("配置 2") for t in row.items), row.items)
        card.on_info({"current": 1, "names": ["打字", "瓦", "GO", "Game"]})
        home._refresh_devices()
        self.assertTrue(any(t[0] == "八宝 · 配置 2 瓦" for t in row.items), row.items)
        self.assertEqual(len([t for t in row.items if t[0].startswith("耳机") or "降噪" in t[0]]), 1, "别的标签还在")


if __name__ == "__main__":
    unittest.main()
