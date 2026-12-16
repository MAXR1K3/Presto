"""自动认出游戏 +「游戏（自动识别）」场景：识别依据、缓存、名单、场景匹配、界面。不读真实注册表 / 进程。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import game_detect  # noqa: E402
import scene_switcher as core  # noqa: E402

FORZA = r"I:\SteamLibrary\steamapps\common\ForzaHorizon6\forzahorizon6.exe"
CRACKED = r"E:\Cyberpunk2077\bin\x64\Cyberpunk2077.exe"


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class DetectorTest(unittest.TestCase):
    def make(self, store=(), fullscreen=False):
        self.clock = Clock()
        self.reads = 0

        def store_fn():
            self.reads += 1
            return {game_detect._norm(p) for p in store}
        self.fs = [fullscreen]
        return game_detect.GameDetector(store_fn, lambda: self.fs[0], self.clock)

    def test_windows_store(self):
        d = self.make([CRACKED])
        self.assertEqual(d.detect("cyberpunk2077.exe", CRACKED.upper()), "store", "路径不分大小写")
        self.assertIsNone(d.detect("chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"))

    def test_library_and_shipping(self):
        d = self.make()
        self.assertEqual(d.detect("forzahorizon6.exe", FORZA), "name")
        self.assertEqual(d.detect("b1-win64-shipping.exe", r"E:\x\b1-Win64-Shipping.exe"), "name")

    def test_launchers_never(self):
        p = r"I:\SteamLibrary\steamapps\common\Delta Force\Launcher\df_launcher.exe"
        d = self.make([p], fullscreen=True)
        self.assertIsNone(d.detect("df_launcher.exe", p), "启动器即使在 Windows 游戏记录里也不算")

    def test_fullscreen_last_resort(self):
        d = self.make(fullscreen=True)
        self.assertEqual(d.detect("game.exe", r"D:\x\game.exe"), "fullscreen")

    def test_fps_title(self):
        d = self.make()
        larp = r"C:\Users\x\AppData\Local\CNF-Larp-Community\bin\larp.exe"
        self.assertIsNone(d.detect("larp.exe", larp, "larp"), "标题还没帧率")
        self.assertEqual(d.detect("larp.exe", larp, "Americas | larp 77 fps 13.0 ms/frame 20"), "title",
                         "刚记过「不是游戏」也马上认")
        self.assertEqual(d.detect("larp.exe", larp, "larp"), "title", "认出后记住")
        self.assertIsNone(d.detect("chrome.exe", "", "4K 60FPS 风景 - YouTube"), "浏览器标签不算")
        self.assertIsNone(d.detect("notepad.exe", "", "gfps.txt"))
        self.assertIsNone(d.detect("df_launcher.exe", r"D:\Delta Force\Launcher\df_launcher.exe", "144 fps"), "启动器不算")

    def test_exclude(self):
        d = self.make([CRACKED])
        d.exclude = {"cyberpunk2077.exe"}
        self.assertIsNone(d.detect("cyberpunk2077.exe", CRACKED))

    def test_negative_rechecked(self):
        d = self.make()
        self.assertIsNone(d.detect("game.exe", r"D:\x\game.exe"))
        self.fs[0] = True  # 进了独占全屏
        self.assertIsNone(d.detect("game.exe", r"D:\x\game.exe"), "短时间内用缓存")
        self.clock.t += game_detect.NEGATIVE_TTL + 1
        self.assertEqual(d.detect("game.exe", r"D:\x\game.exe"), "fullscreen")

    def test_store_cached(self):
        d = self.make([CRACKED])
        d.detect("a.exe", r"D:\a.exe")
        d.detect("b.exe", r"D:\b.exe")
        self.assertEqual(self.reads, 1)
        self.clock.t += game_detect.STORE_TTL + 1
        d.detect("c.exe", r"D:\c.exe")
        self.assertEqual(self.reads, 2)


RAW = {"polling": {"backend": "none", "supported_rates": [250, 1000]},
       "default": {"polling_rate": 250, "ime_mode": "zh"},
       "auto_game": {"polling_rate": 1000, "ime_mode": "us", "exclude": ["javaw.exe"]},
       "scene": [{"name": "CS2", "processes": ["cs2.exe"], "polling_rate": 2000}]}


class SceneTest(unittest.TestCase):
    def mon(self, raw=RAW, games=("forzahorizon6.exe", "cs2.exe")):
        cfg = core.parse_config(raw)
        ap = core.Applier(cfg, dry_run=True)
        return core.Monitor(cfg, ap, foreground_fn=lambda: ("", "", 0), hwnd_fn=lambda: 0,
                            game_fn=lambda exe, pid: "store" if exe in games else None)

    def test_parse(self):
        cfg = core.parse_config(RAW)
        self.assertEqual(cfg.auto_game.name, core.AUTO_GAME_NAME)
        self.assertEqual(cfg.auto_game.settings["polling_rate"], 1000)
        self.assertEqual(cfg.game_exclude, {"javaw.exe"})
        self.assertNotIn("exclude", cfg.auto_game.settings)

    def test_absent_means_on_and_follows_default(self):
        cfg = core.parse_config({"default": {"polling_rate": 250}})
        self.assertEqual(cfg.auto_game.settings, {"polling_rate": 250}, "没设置的跟随默认：老用户升级后没有变化")

    def test_disabled(self):
        self.assertIsNone(core.parse_config({"auto_game": {"enabled": False}}).auto_game)

    def test_match_order(self):
        m = self.mon()
        self.assertEqual(m.match("forzahorizon6.exe", "").name, core.AUTO_GAME_NAME)
        self.assertEqual(m.match("cs2.exe", "").name, "CS2", "自己建的场景优先")
        self.assertIs(m.match("chrome.exe", ""), m.cfg.default)
        self.assertEqual(m.game_reason, None)

    def test_exclude_uses_default(self):
        cfg = core.parse_config(RAW)
        m = core.Monitor(cfg, core.Applier(cfg, dry_run=True), foreground_fn=lambda: ("", "", 0))
        with patch("game_detect.GameDetector.detect", return_value="store") as det:
            self.assertIs(m.match("javaw.exe", "", 1), cfg.default)
            det.assert_not_called()

    def test_switch_applies_game_settings(self):
        m = self.mon()
        got = []
        m.on_switch = lambda sc, exe, title, res: got.append((sc.name, {r["key"]: r["new"] for r in res}))
        m._switch(m.match("forzahorizon6.exe", "", 5), "forzahorizon6.exe", "")
        self.assertEqual(got[-1][0], core.AUTO_GAME_NAME)
        self.assertEqual(got[-1][1].get("polling_rate"), 1000)


class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-game-tests/data')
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

    def open_auto(self):
        sp = self.w.scenes
        self.w.switchTo(sp)
        sp.list.setCurrentRow(sp.auto_row())
        self.QTest.qWait(150)
        return sp

    def test_last_row_and_layout(self):
        sp = self.open_auto()
        self.assertEqual(sp.list.count(), sp.auto_row() + 1)
        self.assertTrue(sp.auto_tip.isVisible())
        self.assertFalse(sp.c_name.isVisible())
        self.assertFalse(sp.match.isVisible())
        self.assertEqual(sp.ime.itemText(0), "跟随默认")

    def test_edit_and_toggle(self):
        sp = self.open_auto()
        sp.seg.setCurrentItem("1000")
        sp._edit("polling_rate", 1000)
        self.assertEqual(self.w.raw["auto_game"]["polling_rate"], 1000)
        sp.auto_sw.setChecked(False)
        self.assertIs(self.w.raw["auto_game"]["enabled"], False)
        self.assertIsNone(self.ui.core.parse_config(self.w.raw).auto_game)
        sp.auto_sw.setChecked(True)
        self.assertNotIn("enabled", self.w.raw["auto_game"])
        self.w.raw["auto_game"].pop("polling_rate")

    def test_add_scene_keeps_auto_last(self):
        sp = self.open_auto()
        n = len(self.w.raw.get("scene", []))
        sp.add_scene()
        self.assertEqual(sp.sel, n + 1, "新场景选中，在「游戏（自动识别）」前面")
        self.assertEqual(sp.list.count(), n + 3)
        sp.del_scene = sp.del_scene  # 不弹确认框：直接删
        del self.w.raw["scene"][-1]
        sp.refresh(0)

    def test_auto_row_cannot_move_or_delete(self):
        sp = self.open_auto()
        before = [s.get("name") for s in self.w.raw.get("scene", [])]
        sp.move_scene(-1)
        sp.del_scene()
        self.assertEqual([s.get("name") for s in self.w.raw.get("scene", [])], before)

    def test_not_game(self):
        self.w.auto_games = {"forzahorizon6.exe"}
        menu = self.w.assign_menu("forzahorizon6.exe")
        texts = [a.text() for a in menu.actions()]
        self.assertTrue(any("不是游戏" in t for t in texts), texts)
        self.w.mark_not_game("forzahorizon6.exe")
        self.assertIn("forzahorizon6.exe", self.w.raw["auto_game"]["exclude"])
        self.assertFalse(any("不是游戏" in a.text() for a in self.w.assign_menu("forzahorizon6.exe").actions()))
        self.w.scenes.unexclude("forzahorizon6.exe")
        self.assertNotIn("exclude", self.w.raw["auto_game"])

    def test_undo_covers_auto_game(self):
        state = self.w._scene_state()
        self.assertIn("auto_game", state)


if __name__ == "__main__":
    unittest.main()
