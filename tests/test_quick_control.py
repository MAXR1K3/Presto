"""打游戏时的快捷控制（全局快捷键、托盘菜单）+ 从切换记录 / 正在运行的程序给程序建场景。界面部分用演示模式。"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class QuickControlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ["LOCALAPPDATA"]) / "presto-tests/mss-quick-control-tests/data")
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        import scene_switcher as core
        cls.Qt, cls.QTest, cls.core = Qt, QTest, core
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.ui.apply_font("Microsoft YaHei UI")
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求")),
                       # 绝不真的注册系统快捷键（会和用户正在用的正式版 / 游戏抢键）
                       patch.object(cls.ui.GlobalHotkeys, "_register", return_value=True),
                       patch.object(cls.ui.GlobalHotkeys, "_unregister")]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        QTest.qWait(500)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(300)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def wait_for(self, cond, seconds=10.0):  # 整套一起跑时界面线程偶尔被占住：上限放宽，满足了就马上返回
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            self.QTest.qWait(50)
        return cond()

    def scene_index(self, name):
        names = [s.get("name") for s in self.w.raw.get("scene", [])]
        return names.index(name) + 1 if name in names else 0

    # ---------- 纯函数 ----------
    def test_parse_hotkey(self):
        u = self.ui
        self.assertEqual(u.parse_hotkey("Ctrl+Alt+P"), (0x3, 0x50))
        self.assertEqual(u.parse_hotkey("Alt+F5"), (0x1, 0x74))
        self.assertIsNone(u.parse_hotkey("Shift+P"), "只带 Shift 会妨碍打字")
        self.assertIsNone(u.parse_hotkey("P"))
        self.assertIsNone(u.parse_hotkey("Ctrl+Alt+?"))
        self.assertIsNone(u.parse_hotkey(""))
        self.assertEqual(u.hotkey_text("Ctrl+Alt+P"), "Ctrl + Alt + P")
        self.assertEqual(u.hotkey_text(""), "未设置")
        Qt = self.Qt
        self.assertEqual(u.hotkey_from_event(Qt.Key_P.value, Qt.ControlModifier | Qt.AltModifier), "Ctrl+Alt+P")
        self.assertEqual(u.hotkey_from_event(Qt.Key_F5.value, Qt.AltModifier), "Alt+F5")
        self.assertEqual(u.hotkey_from_event(Qt.Key_Exclam.value, Qt.ControlModifier | Qt.ShiftModifier, 0x31),
                         "Ctrl+Shift+1", "Windows 上按虚拟键码认：Shift+1 还是 1")
        self.assertIsNone(u.hotkey_from_event(Qt.Key_Space.value, Qt.ControlModifier))

    def test_scene_name_and_assignable(self):
        u = self.ui
        self.assertEqual(u.scene_name_for("cs2.exe", "Counter-Strike 2"), "Counter-Strike 2")
        self.assertEqual(u.scene_name_for("VALORANT-Win64-Shipping.exe", ""), "VALORANT")
        self.assertEqual(u.scene_name_for("valorant-win64-shipping.exe", "  "), "valorant")
        self.assertEqual(u.scene_name_for("pioneergame.exe", ""), "ARC Raiders", "开发代号查 EXE_ALIASES")
        self.assertEqual(u.scene_name_for("tslgame.exe", ""), "PUBG Battlegrounds")
        self.assertEqual(u.scene_name_for("code.exe", "main.py - proj - Visual Studio Code"), "code",
                         "标题像「文件 - 程序」时不用标题")
        self.assertEqual(u.norm_proc(r'"C:\Games\X\Game.EXE"'), "game.exe")
        self.assertEqual(u.norm_proc("cs2"), "cs2.exe")
        self.assertTrue(u.assignable_exe("默认", "NewGame.exe", False))
        self.assertFalse(u.assignable_exe("默认", "explorer.exe", False), "桌面不算")
        self.assertFalse(u.assignable_exe("FPS 竞技", "newgame.exe", False), "已经有场景")
        self.assertFalse(u.assignable_exe("默认", "newgame.exe", True), "手动固定在默认")
        self.assertFalse(u.assignable_exe("默认", "", False))

    def test_window_titles_read_only(self):
        titles = self.ui.window_titles()  # 只枚举窗口，不改任何东西
        self.assertIsInstance(titles, dict)
        self.assertTrue(all(isinstance(k, str) and k == k.lower() for k in titles))

    # ---------- 全局快捷键 ----------
    def test_global_hotkeys_register(self):
        u = self.ui
        calls = []

        def reg(_self, hid, mods, vk):
            calls.append((hid, mods, vk))
            return vk != 0x4E  # N 被别的程序占了

        hk = u.GlobalHotkeys()
        with patch.object(u.GlobalHotkeys, "_register", reg), patch.object(u.GlobalHotkeys, "_unregister") as unreg:
            self.assertEqual(set(hk.configure(False, u.HOTKEY_DEFAULTS).values()), {"off"})
            self.assertEqual(calls, [], "总开关关着不注册")
            st = hk.configure(True, u.HOTKEY_DEFAULTS)
            self.assertEqual(st, {"toggle": "ok", "pin": "ok", "noise": "taken"})
            self.assertTrue(all(m & 0x4000 for _, m, _ in calls), "按住不放只触发一次（MOD_NOREPEAT）")
            self.assertEqual(sorted(hk.ids.values()), ["pin", "toggle"])
            st = hk.configure(True, {"toggle": "Ctrl+Alt+P", "pin": "Ctrl+Alt+P", "noise": ""})
            self.assertEqual(st, {"toggle": "ok", "pin": "dup", "noise": "unset"})
            unreg.reset_mock()
            hk.suspend(True)
            self.assertEqual(hk.ids, {}, "录入组合键时先全部放开")
            self.assertEqual(unreg.call_count, 1)
            self.assertEqual(hk.state["toggle"], "ok", "暂时放开不改状态")
            hk.suspend(False)
            self.assertEqual(list(hk.ids.values()), ["toggle"])
        got = []
        hk.triggered.connect(got.append)
        hk._fire(next(iter(hk.ids)))
        self.assertEqual(got, ["toggle"])

    def test_settings_hotkeys(self):
        w, Qt, QTest = self.w, self.Qt, self.QTest
        s = w.settings
        self.assertFalse(s.sw_hk.isChecked(), "默认关闭")
        self.assertFalse(s.hk_edits["toggle"].isEnabled())
        self.assertEqual(s.hk_edits["toggle"].text(), "Ctrl + Alt + P")
        s.sw_hk.setChecked(True)
        self.assertTrue(w.ui["hotkeys_on"])
        self.assertEqual(w.hotkeys.state, {"toggle": "ok", "pin": "ok", "noise": "ok"})
        badge = lambda a: [b.text for b in s.hk_badges[a].badges[:s.hk_badges[a]._n]]
        self.assertEqual(badge("noise"), ["已生效"])
        ed = s.hk_edits["noise"]
        self.assertTrue(ed.isEnabled())
        # 录入：Ctrl+Alt+M
        ed.click()
        self.assertTrue(ed.capturing_now)
        self.assertEqual(w.hotkeys.ids, {}, "录入时放开所有快捷键")
        QTest.keyClick(ed, Qt.Key_M, Qt.ControlModifier | Qt.AltModifier)
        self.assertFalse(ed.capturing_now)
        self.assertEqual(w.ui["hotkeys"]["noise"], "Ctrl+Alt+M")
        self.assertEqual(ed.text(), "Ctrl + Alt + M")
        self.assertEqual(len(w.hotkeys.ids), 3, "录完重新注册")
        # 只带 Shift 不行；Esc 取消不改
        ed.click()
        QTest.keyClick(ed, Qt.Key_K, Qt.ShiftModifier)
        self.assertTrue(ed.capturing_now)
        self.assertEqual(ed.text(), "要带 Ctrl 或 Alt")
        QTest.keyClick(ed, Qt.Key_Escape)
        self.assertFalse(ed.capturing_now)
        self.assertEqual(w.ui["hotkeys"]["noise"], "Ctrl+Alt+M")
        # 和上面重复
        ed.click()
        QTest.keyClick(ed, Qt.Key_P, Qt.ControlModifier | Qt.AltModifier)
        self.assertEqual(w.hotkeys.state["noise"], "dup")
        self.assertEqual(badge("noise"), ["和上面重复"])
        # Backspace 清除
        ed.click()
        QTest.keyClick(ed, Qt.Key_Backspace)
        self.assertEqual(w.ui["hotkeys"]["noise"], "")
        self.assertEqual(ed.text(), "未设置")
        self.assertEqual(badge("noise"), [])
        # 被其他程序占用
        with patch.object(self.ui.GlobalHotkeys, "_register", return_value=False):
            w.set_hotkey("noise", "Ctrl+Alt+N")
        self.assertEqual(badge("noise"), ["被其他程序占用"])
        w.set_hotkey("noise", "Ctrl+Alt+N")
        # 托盘菜单上带快捷键提示
        w.refresh_tray_menu()
        self.assertIn("\tCtrl + Alt + P", w.act_toggle.text())
        # 存进配置文件（自写的 TOML 序列化要能存这张表）
        saved = self.core.load_raw(self.ui.CONFIG_PATH)["ui"]
        self.assertTrue(saved["hotkeys_on"])
        self.assertEqual(saved["hotkeys"]["noise"], "Ctrl+Alt+N")
        s.sw_hk.setChecked(False)
        self.assertEqual(set(w.hotkeys.state.values()), {"off"})
        self.assertEqual(w.hotkeys.ids, {})
        self.assertFalse(ed.isEnabled())
        w.refresh_tray_menu()
        self.assertNotIn("\t", w.act_toggle.text())

    def test_hotkey_actions(self):
        w = self.w
        told = []
        with patch.object(w.toast, "popup", lambda *a, **k: told.append(a)):
            # 降噪：连按三次一档一档往下走（读数还没回来也不会原地踏步）
            w.ctl.read_headset()
            self.assertTrue(self.wait_for(lambda: (w.devices.headset_card.info or {}).get("connected")))
            sent = []
            with patch.object(w.ctl, "set_headset_mode", sent.append):
                start = w.noise_now()
                for _ in range(3):
                    w.on_hotkey("noise")
            order = ["off", "transparency", "anc"]
            i = order.index(start)
            self.assertEqual(sent, [order[(i + k) % 3] for k in (1, 2, 3)])
            self.assertEqual(told[-1][0], "耳机降噪")
            w._noise_req = None
            # 暂停 / 恢复
            self.assertFalse(w.ctl.running)
            w.on_hotkey("pin")
            self.assertFalse(told[-1][3], "暂停时固定 → 提示先恢复")
            w.on_hotkey("toggle")
            self.assertTrue(w.ctl.running)
            self.assertEqual(told[-1][1], "已恢复")
            self.assertTrue(self.wait_for(lambda: w.ctl.current_scene is not None))
            w.on_hotkey("pin")
            self.assertEqual(w.ctl.pinned_name, w.ctl.current_scene.name)
            self.assertTrue(told[-1][1].startswith("固定在「"))
            w.on_hotkey("pin")
            self.assertIsNone(w.ctl.pinned_name)
            w.on_hotkey("toggle")
            self.assertFalse(w.ctl.running)
            self.assertEqual(told[-1][1], "已暂停")

    def test_pending_noise_not_dropped(self):
        """读耳机期间又要切降噪：读完接着切，不丢。"""
        ctl = self.w.ctl
        self.assertTrue(self.wait_for(lambda: not ctl._hs_busy))
        ctl.read_headset(set_mode="off")
        ctl.read_headset(set_mode="transparency")  # 正忙 → 记下，读完再切
        self.assertTrue(self.wait_for(lambda: not ctl._hs_busy and ctl._demo_noise == "transparency"
                                      and (self.w.devices.headset_card.info or {}).get("noise_mode") == "transparency"))

    # ---------- 托盘菜单 ----------
    def test_tray_menu(self):
        w = self.w
        w.ctl.read_mouse()
        self.assertTrue(self.wait_for(lambda: not w.ctl._hs_busy))
        w.ctl.read_headset()
        self.assertTrue(self.wait_for(lambda: w.devices.active_mouse() is not None
                                      and w.devices.active_mouse().battery is not None
                                      and (w.devices.headset_card.info or {}).get("battery") is not None))
        w.refresh_tray_menu()
        self.assertEqual(w.act_status.text(), "已暂停")
        self.assertTrue(w.act_mouse_batt.isVisible())
        self.assertIn("76%", w.act_mouse_batt.text())
        self.assertTrue(w.act_hs_batt.isVisible())
        self.assertTrue(w.act_hs_batt.text().startswith("耳机  75%"))
        self.assertIn("备用 100%", w.act_hs_batt.text())
        self.assertTrue(w.noise_menu.isEnabled())
        cur = (w.devices.headset_card.info or {}).get("noise_mode")
        self.assertEqual([a.data() for a in w.noise_group.actions() if a.isChecked()], [cur])
        nxt = next(m for m in ("off", "transparency", "anc") if m != cur)
        act = next(a for a in w.noise_group.actions() if a.data() == nxt)
        act.trigger()
        self.assertEqual(w.noise_now(), nxt, "刚点的为准")
        self.assertTrue(self.wait_for(lambda: (w.devices.headset_card.info or {}).get("noise_mode") == nxt))
        # 耳机没连上：降噪菜单变灰
        w.devices.headset_card.info = {"connected": False}
        w.refresh_tray_menu()
        self.assertFalse(w.noise_menu.isEnabled())
        self.assertFalse(w.act_hs_batt.isVisible())
        w._noise_req = None
        w.ctl.read_headset()
        self.assertTrue(self.wait_for(lambda: (w.devices.headset_card.info or {}).get("connected")))

    # ---------- 从切换记录建场景 ----------
    def _default_switch(self, exe):
        cfg = self.core.parse_config(self.w.raw)
        self.w.home.on_switch(cfg.default, exe, [{"key": "polling_rate", "ok": True, "old": 8000, "new": 1000}])
        return self.w.home.history.rows[0]

    def test_history_new_scene(self):
        w = self.w
        row = self._default_switch("newgame.exe")
        self.assertIsNotNone(row.assign_btn)
        self.assertFalse(row.assign_btn.isHidden())
        cfg = self.core.parse_config(w.raw)
        w.home.on_switch(cfg.scenes[0], "cs2.exe", [{"key": "polling_rate", "ok": True, "old": 1000, "new": 8000}])
        self.assertIsNone(w.home.history.rows[0].assign_btn, "已经有场景的不放按钮")
        w.ctl.titles["newgame.exe"] = "New Game"
        menu = w.assign_menu("newgame.exe")
        acts = menu.actions()
        self.assertEqual(acts[0].text(), "新建场景「New Game」")
        sub = acts[1].menu()
        self.assertEqual(sub.title(), "加到已有场景")
        self.assertIn("FPS 竞技", [a.text() for a in sub.actions()])
        n = len(w.raw["scene"])
        acts[0].trigger()
        self.assertEqual(len(w.raw["scene"]), n + 1)
        sc = w.raw["scene"][-1]
        self.assertEqual(sc["name"], "New Game")
        self.assertEqual(sc["processes"], ["newgame.exe"])
        self.assertNotIn("polling_rate", sc, "其他设置先跟随默认")
        self.assertIs(w.stackedWidget.currentWidget(), w.scenes)
        self.assertEqual(w.scenes.sel, n + 1)
        self.assertTrue(row.assign_btn.isHidden(), "建好以后收起按钮")
        w.assign_exe("newgame.exe", None)  # 再点一次：已经在场景里，不重复建
        self.assertEqual(len(w.raw["scene"]), n + 1)

    def test_history_add_to_existing(self):
        w = self.w
        self._default_switch("othergame.exe")
        i = self.scene_index("办公与创作")
        w.assign_exe("othergame.exe", i)
        self.assertIn("othergame.exe", w.raw["scene"][i - 1]["processes"])
        self.assertEqual(w.scenes.sel, i)

    def test_history_row_click_opens_scene(self):
        w = self.w
        cfg = self.core.parse_config(w.raw)
        w.switchTo(w.home)
        w.home.on_switch(cfg.scenes[0], "cs2.exe", [{"key": "polling_rate", "ok": True, "old": 1000, "new": 8000}])
        row = w.home.history.rows[0]
        self.QTest.qWait(50)
        self.QTest.mouseClick(row, self.Qt.LeftButton, pos=row.rect().center() - self.ui.QPoint(row.width() // 4, 0))
        self.assertIs(w.stackedWidget.currentWidget(), w.scenes)
        self.assertEqual(w.scenes.sel, self.scene_index(cfg.scenes[0].name))

    # ---------- 场景页「新建」 ----------
    def test_new_menu_and_unmatched(self):
        w = self.w
        old_mon = w.ctl.monitor
        w.ctl.monitor = SimpleNamespace(cfg=self.core.parse_config(w.raw))
        try:
            w.unmatched = []
            w._note_unmatched("SomeGame.exe")
            w._note_unmatched("cs2.exe")       # 配上了 FPS 场景
            w._note_unmatched("explorer.exe")  # 桌面
        finally:
            w.ctl.monitor = old_mon
        self.assertEqual(w.unmatched, ["somegame.exe"])
        w.ctl.titles["somegame.exe"] = "Some Game"
        texts = [a.text() for a in w.scenes.new_menu().actions() if not a.isSeparator()]
        self.assertEqual(texts[:2], ["空白场景", "从正在运行的程序新建…"])
        self.assertIn("新建「Some Game」（somegame.exe）", texts)
        w.unmatched = ["cs2.exe"]
        texts = [a.text() for a in w.scenes.new_menu().actions()]
        self.assertFalse(any("cs2" in t for t in texts), "已在场景里的不列")
        w.unmatched = []

    def test_create_for_sonar_auto_match(self):
        w = self.w
        old = w.scenes.sonar_card.configs
        w.scenes.sonar_card.configs = [{"id": "x1", "name": "ARC Raiders", "vad": "game", "preset": False},
                                       {"id": "x0", "name": "Default", "vad": "game", "preset": True}]
        try:
            i, created, son = w.scenes.create_for(["PioneerGame.exe"], "")
            self.assertTrue(created)
            self.assertEqual(son, "ARC Raiders")
            sc = w.raw["scene"][i - 1]
            self.assertEqual((sc["name"], sc["processes"], sc.get("sonar_auto_match")),
                             ("ARC Raiders", ["pioneergame.exe"], True))
            i2, created2, son2 = w.scenes.create_for(["arc2.exe"], "ARC Raiders")
            self.assertEqual(w.raw["scene"][i2 - 1]["name"], "ARC Raiders 2", "同名加序号")
            i3, created3, son3 = w.scenes.create_for(["notepad.exe"], "")
            self.assertEqual(son3, "")
            self.assertNotIn("sonar_auto_match", w.raw["scene"][i3 - 1], "Sonar 没有同名配置就不开")
        finally:
            w.scenes.sonar_card.configs = old

    def test_menus_do_not_make_page_native(self):
        """菜单构造时不能建原生句柄：否则场景页的控件全变成原生窗口，之后打开「从运行中的程序选择」
        会被当成原生模态子窗口，整个主窗口被禁用、点不动（2026-11-27 用户遇到）。"""
        from PySide6.QtWidgets import QWidget
        # 按 Win11 走一遍（会取 winId 设圆角），只是不真的调 DWM
        with patch.object(self.ui.Toast, "WIN11", True), patch.object(self.ui, "win11_round"):
            menus = [self.w.scenes.new_menu(), self.w.assign_menu("notepad.exe")]
        native = [type(x).__name__ for x in self.w.findChildren(QWidget) if not x.isWindow() and x.internalWinId()]
        for m in menus:
            m.deleteLater()
        self.assertEqual(native, [])

    def test_pick_dialog_search_keeps_selection(self):
        u = self.ui
        dlg = u.PickProcessDialog({"a.exe": "", "b.exe": "", "c.exe": ""}, set(), self.w)
        dlg.list.item(0).setSelected(True)
        dlg.search.setText("c")
        self.assertEqual(dlg.list.count(), 1)
        dlg.list.item(0).setSelected(True)
        dlg.search.setText("")
        self.assertEqual(dlg.selected(), ["a.exe", "c.exe"], "搜索过滤掉的已选程序不能丢")
        dlg.deleteLater()

    def test_pick_dialog_windowed_first(self):
        u = self.ui
        dlg = u.PickProcessDialog({"a.exe": "", "cs2.exe": "", "zz.exe": ""}, {"cs2.exe"}, self.w,
                                  titles={"zz.exe": "Zed Game", "cs2.exe": "Counter-Strike 2"}, new_scene=True)
        items = [dlg.list.item(k) for k in range(dlg.list.count())]
        self.assertEqual([it.data(self.Qt.UserRole) for it in items], ["cs2.exe", "zz.exe", "a.exe"])
        self.assertIn("已在场景里", items[0].text())
        self.assertIn("Zed Game", items[1].text())
        self.assertEqual(dlg.yesButton.text(), "新建场景")
        items[1].setSelected(True)
        self.assertEqual(dlg.selected(), ["zz.exe"])
        dlg.search.setText("zed")
        self.assertEqual(dlg.list.count(), 1, "能按窗口标题搜")
        dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
