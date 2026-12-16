"""从游戏库新建场景（2026-12-08）：Windows 游戏记录 → 游戏名、过滤、去重、排序；对话框和批量新建。不读真实注册表。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import game_detect as gd  # noqa: E402


class NameTest(unittest.TestCase):
    def test_clean_name(self):
        cases = {"DAVE.THE.DIVER.v1.0.6.2087": "DAVE THE DIVER",
                 "The.Witcher.3.Wild.Hunt.Remastered-InsaneRamZes": "The Witcher 3 Wild Hunt Remastered",
                 "Teardown.v20260901-P2P": "Teardown",
                 "Into.the.Dead.Our.Darkest.Days.v0.18.21812.Early.Access": "Into the Dead Our Darkest Days",
                 "Hogwarts Legacy Complete": "Hogwarts Legacy",
                 "Resonance - A Plague Tale Legacy": "Resonance - A Plague Tale Legacy",
                 "ForzaHorizon6": "Forza Horizon 6", "StarCitizen": "Star Citizen", "VALORANT": "VALORANT",
                 "Assassin's Creed Shadows": "Assassin's Creed Shadows"}
        for raw, want in cases.items():
            self.assertEqual(gd.clean_name(raw), want, raw)

    def test_game_name(self):
        self.assertEqual(gd.game_name(r"J:\SteamLibrary\steamapps\common\Battlefield 6\bf6.exe"), "Battlefield 6")
        self.assertEqual(gd.game_name(r"E:\Riot Games\VALORANT\live\ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe"),
                         "VALORANT", "跳过游戏库大目录")
        self.assertEqual(gd.game_name(r"J:\Delta Force\DeltaForce\Binaries\Win64\DeltaForceClient-Win64-Shipping.exe"),
                         "Delta Force")
        self.assertEqual(gd.game_name(r"C:\Users\Bob\AppData\Local\X\victory.exe"), "", "用户目录里的不猜")
        self.assertEqual(gd.game_name(r"D:\game.exe"), "")


class LibraryTest(unittest.TestCase):
    def test_filter_dedupe_sort(self):
        entries = [
            (r"D:\SteamLibrary\steamapps\common\Arc Raiders\PioneerGame\Binaries\Win64\PioneerGame.exe", 100),
            (r"D:\Old\PioneerGame.exe", 50),                                   # 同名进程：留最近的
            (r"C:\Users\Bob\AppData\Roaming\.minecraft\runtime\bin\java.exe", 999),  # 通用进程不列
            (r"D:\Riot Client\RiotClientServices.exe", 300),                  # 启动器不列
            (r"D:\Gone\gone.exe", 400),                                       # 文件不在了
            (r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe", 200),
            (r"E:\Cyberpunk2077\bin\x64\Cyberpunk2077.exe", 0),
        ]
        lib = gd.library(entries, exists=lambda p: "Gone" not in p)
        self.assertEqual([g["exe"] for g in lib], ["cs2.exe", "pioneergame.exe", "cyberpunk2077.exe"])
        self.assertEqual(lib[0]["name"], "CS2", "文件夹名对不上的用已知名字")
        self.assertEqual(lib[1]["name"], "Arc Raiders")
        self.assertIn("Arc Raiders", lib[1]["path"])
        self.assertEqual(lib[2]["name"], "Cyberpunk 2077")

    def test_store_still_works(self):
        with patch.object(gd, "_read_entries", return_value=[(r'"D:\G\Game.exe"', 1)]):
            self.assertEqual(gd._read_store(), {r"d:\g\game.exe"})


class DialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-game-library-tests/data')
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
        QTest.qWait(300)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def test_menu_has_entry(self):
        texts = [a.text() for a in self.w.scenes.new_menu().actions()]
        self.assertIn("从游戏库新建…", texts)

    def test_click_box_and_row_toggle_once(self):
        """点在勾选框上、点在行上都只切一次（列表自己切 + itemClicked 不能叠加成没变）。"""
        from PySide6.QtCore import QPoint, Qt
        dlg = self.ui.GameLibraryDialog([dict(g) for g in self.ui.DEMO_LIBRARY][1:], lambda e: "", self.w)
        dlg.show()
        self.QTest.qWait(200)
        it = dlg.list.item(0)
        r = dlg.list.visualItemRect(it)
        vp = dlg.list.viewport()
        for x, want in ((r.left() + 22, True), (r.left() + 22, False), (r.left() + 220, True), (r.left() + 220, False)):
            self.QTest.mouseClick(vp, Qt.LeftButton, pos=QPoint(x, r.center().y()))
            self.QTest.qWait(30)
            self.assertEqual(it.checkState() == Qt.Checked, want, f"x={x}")
        dlg.reject()
        dlg.deleteLater()

    def test_dialog_and_batch_create(self):
        sp = self.w.scenes
        games = [dict(g) for g in self.ui.DEMO_LIBRARY]
        sp.create_for(["cs2.exe"], name="已有 CS2", select=False)  # cs2 已经在场景里（演示配置里本来就有）
        have = sp.scene_name_of("cs2.exe")
        dlg = self.ui.GameLibraryDialog(games, sp.scene_name_of, self.w)
        items = {dlg.list.item(k).data(0x0100): dlg.list.item(k) for k in range(dlg.list.count())}
        self.assertIn(f"已在「{have}」", items["cs2.exe"].text())
        self.assertFalse(items["cs2.exe"].flags() & self.ui.Qt.ItemIsSelectable)
        self.assertFalse(dlg.yesButton.isEnabled(), "没勾时不能点")
        dlg.set_checked("forzahorizon6.exe")
        dlg._toggle(items["pioneergame.exe"])  # 点整行也能勾
        self.assertEqual(dlg.yesButton.text(), "新建 2 个场景")
        dlg.search.setText("forza")
        self.assertEqual(dlg.list.count(), 1)
        dlg.search.setText("")
        self.assertEqual([g["exe"] for g in dlg.selected()], ["forzahorizon6.exe", "pioneergame.exe"], "搜索过滤后选中的还在")
        before = len(self.w.raw["scene"])
        made = self.w.create_scenes_for_games(dlg.selected() + [games[0]])
        dlg.deleteLater()
        self.assertEqual(len(made), 2, "已在场景里的不重复建")
        self.assertEqual(len(self.w.raw["scene"]), before + 2)
        new = self.w.raw["scene"][-2:]
        self.assertEqual([s["name"] for s in new], ["Forza Horizon 6", "Arc Raiders"])
        self.assertEqual(new[0]["processes"], ["forzahorizon6.exe"])
        self.assertEqual(set(new[0]) - {"name", "processes", "sonar_auto_match"}, set(), "其他项跟随默认")
        self.assertEqual(sp.sel, made[0], "建完打开第一个")


if __name__ == "__main__":
    unittest.main()
