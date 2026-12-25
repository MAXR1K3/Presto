"""场景列表：标出正在用的场景、临时停用（不参与匹配，设置保留）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scene_switcher as core  # noqa: E402

RAW = {"polling": {"backend": "none", "supported_rates": [250, 1000]},
       "default": {"polling_rate": 250},
       "scene": [{"name": "CS2", "processes": ["cs2.exe"], "polling_rate": 1000, "disabled": True},
                 {"name": "游戏", "processes": ["cs2.exe", "val.exe"], "polling_rate": 1000}]}


class CoreTest(unittest.TestCase):
    def test_disabled_skipped(self):
        cfg = core.parse_config(RAW)
        self.assertTrue(cfg.scenes[0].disabled)
        self.assertEqual(cfg.scenes[0].settings["polling_rate"], 1000, "设置保留")
        self.assertEqual(cfg.match("cs2.exe", "").name, "游戏", "停用的场景跳过，往下找")
        cfg.scenes[1].disabled = True
        self.assertIs(cfg.match("cs2.exe", ""), cfg.default)

    def test_no_unknown_warning(self):
        with self.assertNoLogs("scene", "WARNING"):
            core.parse_config(RAW)


class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-scene-state-tests/data')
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

    def data(self, row):
        sp = self.w.scenes
        return sp.list.item(row).data(sp.list_delegate.ROLE)

    def test_active_marker(self):
        sp = self.w.scenes
        self.assertGreater(len(self.w.raw.get("scene", [])), 0)
        name = self.w.raw["scene"][0]["name"]
        sp.set_active(name)
        self.assertTrue(self.data(1)["active"])
        self.assertFalse(self.data(0)["active"])
        sp.set_active("默认")
        self.assertTrue(self.data(0)["active"])
        self.assertFalse(self.data(1)["active"])
        self.w._on_running(False)
        self.assertIsNone(sp.active_name, "暂停时不标")
        self.assertFalse(any(self.data(i)["active"] for i in range(sp.list.count())))

    def test_disable_switch(self):
        sp = self.w.scenes
        self.w.switchTo(sp)
        sp.list.setCurrentRow(1)
        self.QTest.qWait(100)
        sc = self.w.raw["scene"][0]
        self.assertTrue(sp.enable_sw.isChecked())
        sp.enable_sw.setChecked(False)
        self.assertIs(sc.get("disabled"), True)
        self.assertTrue(self.data(1)["disabled"])
        self.assertTrue(core.parse_config(self.w.raw).scenes[0].disabled)
        sp.list.setCurrentRow(0)
        sp.list.setCurrentRow(1)
        self.assertFalse(sp.enable_sw.isChecked(), "切回来显示停用")
        sp.enable_sw.setChecked(True)
        self.assertNotIn("disabled", sc)
        self.assertFalse(self.data(1)["disabled"])

    def wait(self, cond, ms=3000):
        for _ in range(ms // 50):
            if cond():
                return True
            self.QTest.qWait(50)
        return cond()

    def test_keyboard_switch_and_use(self):
        """键盘详情配置行：「切到这套」马上切（演示模式），「用于…」勾选场景。"""
        card = self.w.devices.kb_cards["keyboard"]
        self.w.ctl.read_kb("keyboard")
        self.assertTrue(self.wait(lambda: "current" in card.info))
        cur = card.info["current"]
        self.assertFalse(card.row_switch[cur].isVisibleTo(card), "正在用的那套不放按钮")
        target = (cur + 1) % card.count
        self.assertTrue(card.row_switch[target].isVisibleTo(card))
        card.row_switch[target].click()
        self.assertTrue(self.wait(lambda: card.info.get("current") == target))
        self.assertFalse(card.row_switch[target].isVisibleTo(card))
        # 用于…：勾上第 1 个场景 → 场景设成这套；去掉 → 不改
        sc = self.w.raw["scene"][0]
        old = sc.get("keyboard_profile")
        menu = card._use_menu(3)
        acts = [a for a in menu.actions() if a.isCheckable()]
        self.assertEqual(len(acts), len(self.w.raw["scene"]) + 1, "默认 + 每个场景")
        acts[1].setChecked(old != 3)
        self.assertEqual(sc.get("keyboard_profile"), None if old == 3 else 3)
        self.assertIn(sc["name"], card.usage().get(3, []) if old != 3 else [sc["name"]])
        acts[1].setChecked(old == 3)
        if old is None or old == 3:
            self.assertEqual(sc.get("keyboard_profile"), 3 if old == 3 else None)
        if old is not None:
            sc["keyboard_profile"] = old


if __name__ == "__main__":
    unittest.main()
