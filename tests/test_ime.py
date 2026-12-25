"""输入法按场景切换（从 FlowIME 搬来的核心功能）：字段校验、每个窗口切一次、美式键盘离开场景换回、界面。
真的 ime 模块一律换成假的，不碰用户的输入法。"""
from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ime as real_ime  # noqa: E402  只测纯逻辑（_apply_chinese 的判断），系统调用全 patch 掉
import scene_switcher as core  # noqa: E402

RAW = {"polling": {"backend": "none", "supported_rates": [1000]},
       "default": {"polling_rate": 1000, "ime_mode": "zh"},
       "scene": [{"name": "终端", "processes": ["windowsterminal.exe"], "ime_mode": "us"},
                 {"name": "办公", "processes": ["code.exe"], "ime_mode": "en"},
                 {"name": "看视频", "processes": ["mpv.exe"]}]}


class FakeIme(types.ModuleType):
    """假的 ime 模块：记下调用；state 按窗口记当前状态。"""

    class ImeSkipped(Exception):
        pass

    class ImeError(Exception):
        pass

    class ImeSlow(ImeError):
        pass

    class ImeNoTextBox(ImeSkipped):
        pass

    class ImeRefused(ImeSkipped):
        pass

    def __init__(self):
        super().__init__("ime")
        self.calls, self.restores, self.state = [], [], {}
        self.skip_left = 0
        self.raise_next = None  # 下一次 apply 抛这个
        self.snap = {"provider": "wechat"}

    def apply(self, mode, hwnd=None):
        self.calls.append((mode, hwnd))
        if self.raise_next is not None:
            e, self.raise_next = self.raise_next, None
            raise e
        if self.skip_left:
            self.skip_left -= 1
            raise self.ImeSkipped("前台程序没有可输入的焦点")
        changed = self.state.get(hwnd) != mode
        self.state[hwnd] = mode
        return changed

    def snapshot(self):
        return dict(self.snap)

    def restore(self, snap, hwnd=None):
        self.restores.append((snap, hwnd))
        return True


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = core.parse_config(RAW)
        self.ap = core.Applier(self.cfg, dry_run=True)
        self.ap.dry_run = False  # 只放开输入法这一块：其他设置项 _set 换成空操作
        p = patch.object(self.ap, "_set", lambda k, v: None)
        p.start()
        self.addCleanup(p.stop)
        self.ime = FakeIme()
        p = patch.dict(sys.modules, {"ime": self.ime})
        p.start()
        self.addCleanup(p.stop)

    def scene(self, name):
        return next(s for s in [self.cfg.default, *self.cfg.scenes] if s.name == name)


class ConfigTest(unittest.TestCase):
    def test_validate(self):
        self.assertEqual(core.parse_config(RAW).scenes[0].settings["ime_mode"], "us")
        with self.assertRaises(ValueError):
            core.parse_config({"default": {"ime_mode": "jp"}})

    def test_inherits_default(self):
        self.assertEqual(core.parse_config(RAW).scenes[2].settings["ime_mode"], "zh", "没设的场景跟随默认")

    def test_not_written_by_apply(self):
        ap = core.Applier(core.parse_config(RAW), dry_run=True)
        keys = []
        with patch.object(ap, "_set", lambda k, v: keys.append(k)):
            ap.apply(ap.cfg.scenes[0], "windowsterminal.exe")
        self.assertNotIn("ime_mode", keys, "输入法跟着窗口走，不走「只改有变化的项」")


class ApplyImeTest(Base):
    def test_per_window(self):
        r = self.ap.apply_ime(self.scene("办公"), 101)
        self.assertEqual((r["key"], r["new"], r["ok"]), ("ime_mode", "en", True))
        self.assertIsNone(self.ap.apply_ime(self.scene("办公"), 101), "本来就是：不算改动")
        self.assertIsNotNone(self.ap.apply_ime(self.scene("办公"), 102), "另一个窗口要单独切")

    def test_no_hwnd_no_write(self):
        self.assertIsNone(self.ap.apply_ime(self.scene("办公"), 0))
        self.assertEqual(self.ime.calls, [])

    def test_skipped_and_failed(self):
        self.ime.skip_left = 1
        r = self.ap.apply_ime(self.scene("办公"), 101)
        self.assertTrue(r["skipped"])
        self.assertFalse(r["ok"])
        with patch.object(self.ime, "apply", side_effect=self.ime.ImeError("写入后读回不一致")):
            r = self.ap.apply_ime(self.scene("办公"), 101)
        self.assertFalse(r["ok"])
        self.assertNotIn("skipped", r)

    def test_us_restores_when_leaving(self):
        self.ap.apply_ime(self.scene("终端"), 201)
        self.ap.apply_ime(self.scene("终端"), 202)
        self.assertTrue(self.ap.ime_forced_us)
        self.assertEqual(self.ap.ime_snap, {"provider": "wechat"}, "切美式键盘前记下原来的输入法，只记一次")
        self.ap.apply_ime(core.Scene("没设输入法"), 301)
        self.assertEqual(self.ime.restores, [({"provider": "wechat"}, 301)], "离开场景：没设输入法也换回去")
        self.assertFalse(self.ap.ime_forced_us)
        self.ap.apply_ime(core.Scene("没设输入法"), 302)
        self.assertEqual(len(self.ime.restores), 1)

    def test_us_then_chinese(self):
        self.ap.apply_ime(self.scene("终端"), 201)
        r = self.ap.apply_ime(self.scene("默认"), 301)
        self.assertEqual(len(self.ime.restores), 1)
        self.assertEqual(r["new"], "zh")
        self.assertEqual(self.ime.calls[-1], ("zh", 301))

    def test_exit_restores(self):
        self.ap.apply_ime(self.scene("终端"), 201)
        self.ap.original = {"mouse_speed": 10, "mouse_accel": [6, 10, 1], "key_repeat_delay": 1,
                            "key_repeat_speed": 31}
        with patch.object(core, "_spi", lambda *a: None, create=True):
            self.ap.restore()
        self.assertEqual(len(self.ime.restores), 1, "暂停 / 退出时停在美式键盘：换回原来的输入法")


class MonitorTest(Base):
    def make(self, fg):
        self.fg = fg
        got = []
        mon = core.Monitor(self.cfg, self.ap, on_switch=lambda sc, exe, title, res: got.append((sc.name, res)),
                           foreground_fn=lambda: self.fg[:3], hwnd_fn=lambda: self.fg[3])
        return mon, got

    def tick(self, mon):
        """跑监控循环的一轮（不起线程）。"""
        mon._stop_evt.set()
        exe, title, pid, hwnd = self.fg
        mon._hwnd = hwnd
        scene = self.cfg.match(exe, title)
        if scene is not mon.active:
            mon._switch(scene, exe, title)
        elif mon._ime_due():
            mon._ime_quiet(scene, exe)

    def test_switch_result_in_toast(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        self.tick(mon)
        self.assertIn(("ime_mode", "en"), [(r["key"], r["new"]) for r in got[-1][1]])

    def test_new_window_same_scene_once(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        self.tick(mon)
        self.fg = ("code.exe", "b.py", 9, 102)
        self.tick(mon)
        self.tick(mon)
        self.tick(mon)
        self.assertEqual(self.ime.calls, [("en", 101), ("en", 102)], "换了窗口切一次，之后不再抢")
        self.assertEqual(len(got), 1, "同一场景里换窗口不弹切换提示")

    def test_on_ime_only_for_quiet_changes(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        quiet = []
        mon.on_ime = lambda exe, r: quiet.append((exe, r["new"]))
        self.tick(mon)
        self.assertEqual(quiet, [], "切场景时不回调：「已切换」提示里已经写着输入法")
        self.fg = ("code.exe", "b.py", 9, 102)
        self.tick(mon)
        self.assertEqual(quiet, [("code.exe", "en")])
        self.ime.state[103] = "en"  # 本来就是英文
        self.fg = ("code.exe", "c.py", 9, 103)
        self.tick(mon)
        self.assertEqual(len(quiet), 1, "没改动不弹")

    def test_retries_until_focus(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        self.ime.skip_left = 2
        for _ in range(5):
            self.tick(mon)
        self.assertEqual(len(self.ime.calls), 3, "焦点还没落到输入框：后面几轮再试，切成了就停")
        self.assertNotIn("ime_mode", [r["key"] for r in got[0][1]], "跳过的不进切换提示")

    def test_gives_up(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        self.ime.skip_left = 99
        for _ in range(5):
            self.tick(mon)
        self.assertEqual(len(self.ime.calls), 5, "限时内每轮都试")
        mon._ime_until = 0.0  # 过了 IME_RETRY_FOR
        self.tick(mon)
        self.assertEqual(len(self.ime.calls), 5, "过了时间就不再试")

    def test_pinned_ime_follows_real_program(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        mon.pinned = self.scene("终端")  # 固定成美式键盘场景
        mon._switch(mon.pinned, "", "", ime=False)
        mon._hwnd = 101
        mon._ime(mon.match("code.exe", "a.py", 9))
        self.assertEqual(self.ime.calls, [("en", 101)], "固定场景只管设备，输入法按实际程序（办公 = 英文）")

    def test_hotplug_keeps_user_choice(self):
        mon, got = self.make(("code.exe", "a.py", 9, 101))
        self.tick(mon)
        n = len(self.ime.calls)
        with patch.object(self.ap, "device_changed", return_value=True):
            mon._handle_hotplug("code.exe", "a.py")
        self.assertEqual(len(self.ime.calls), n, "插拔设备不动输入法")


class TextBoxTest(Base):
    """焦点不在输入框 / 输入框关了输入法：不再定时瞎试、不报失败（12-01 日志：Qt 程序、Bandizip 密码框每次耗 0.4 秒报错）。"""

    def make(self):
        mon = core.Monitor(self.cfg, self.ap, on_switch=lambda *a: None,
                           foreground_fn=lambda: ("code.exe", "a.py", 9), hwnd_fn=lambda: 101)
        mon._hwnd = 101
        mon._switch(self.scene("办公"), "code.exe", "a.py", ime=False)
        return mon

    def test_applier_kinds(self):
        self.ime.raise_next = self.ime.ImeNoTextBox("焦点不在输入框")
        r = self.ap.apply_ime(self.scene("办公"), 101)
        self.assertTrue(r["skipped"] and r["wait_text"] and not r["final"])
        self.ime.raise_next = self.ime.ImeRefused("密码框")
        r = self.ap.apply_ime(self.scene("办公"), 101)
        self.assertTrue(r["skipped"] and r["final"] and not r["wait_text"])

    def test_waits_for_focus_change(self):
        mon = self.make()
        self.ime.raise_next = self.ime.ImeNoTextBox("焦点不在输入框")
        mon._ime(self.scene("办公"))
        for _ in range(5):
            if mon._ime_due():
                mon._ime(self.scene("办公"))
        self.assertEqual(len(self.ime.calls), 1, "焦点不在输入框：不定时瞎试")
        mon._on_focus(555)  # 别的窗口里焦点变化：不管
        self.assertFalse(mon._ime_due())
        mon._on_focus(101)  # 这个窗口里点进了输入框
        self.assertTrue(mon._ime_due())
        mon._ime(self.scene("办公"))
        self.assertEqual(self.ime.calls, [("en", 101), ("en", 101)])
        self.assertFalse(mon._ime_due(), "切成了就不再动")
        mon._on_focus(101)
        self.assertFalse(mon._ime_due(), "切成之后焦点再变也不抢（用户自己按 Shift 换的）")

    def test_slow_window_is_retried_later(self):
        """游戏正在加载、还没处理换布局的请求：隔 0.5 / 1 / 2 / 4 / 8 秒再试，以前一次没成就不管了。"""
        clock = [100.0]
        with patch.object(core.time, "monotonic", lambda: clock[0]):
            mon = self.make()
            self.ime.apply = Mock(side_effect=self.ime.ImeSlow("读回不是美式键盘"))
            mon._ime(self.scene("终端"))
            self.assertTrue(self.ap.ime_forced_us, "请求已经发出去了：离开场景要换回来")
            self.assertFalse(mon._ime_due(), "不马上再试")
            clock[0] += 0.6
            self.assertTrue(mon._ime_due())
            self.ime.apply = Mock(return_value=True)
            self.assertTrue(mon._ime(self.scene("终端"))["ok"])
            clock[0] += 30
            self.assertFalse(mon._ime_due(), "切成了就不再动")

    def test_slow_window_gives_up(self):
        clock = [100.0]
        with patch.object(core.time, "monotonic", lambda: clock[0]):
            mon = self.make()
            self.ime.apply = Mock(side_effect=self.ime.ImeSlow("读回不是美式键盘"))
            mon._ime(self.scene("终端"))
            for _ in range(600):
                clock[0] += 0.1
                if mon._ime_due():
                    mon._ime(self.scene("终端"))
            self.assertEqual(self.ime.apply.call_count, 1 + len(mon.IME_SLOW_WAITS))

    def test_refused_tries_once(self):
        mon = self.make()
        self.ime.raise_next = self.ime.ImeRefused("密码框")
        mon._ime(self.scene("办公"))
        self.assertFalse(mon._ime_due(), "输入框不收输入法：这个窗口不再试")
        mon._on_focus(101)
        self.assertFalse(mon._ime_due())

    def test_new_window_resets_wait(self):
        mon = self.make()
        self.ime.raise_next = self.ime.ImeNoTextBox("焦点不在输入框")
        mon._ime(self.scene("办公"))
        mon._hwnd = 102
        mon._ime(self.scene("办公"))
        self.assertEqual(mon._ime_wait, 0)
        self.assertEqual(self.ime.calls[-1], ("en", 102))


class ApplyChineseTest(unittest.TestCase):
    """真 ime 模块的判断逻辑：写几次没反应就分清是「不在输入框」还是「输入框不收」，不耗满 16 轮。"""

    def run_case(self, focus, caret, reads=None):
        writes = []
        reads = iter(reads) if reads is not None else None
        with patch.object(real_ime, "_request_lang", return_value=True),                 patch.object(real_ime, "_ensure_provider", return_value=("wechat", True)),                 patch.object(real_ime, "_target", return_value=(focus, 7)),                 patch.object(real_ime, "_is_chinese", side_effect=(lambda p, h: next(reads)) if reads else (lambda p, h: False)),                 patch.object(real_ime, "_write_chinese", side_effect=lambda p, h, c: writes.append(c)),                 patch.object(real_ime, "has_caret", return_value=caret),                 patch.object(real_ime.time, "sleep", lambda s: None):
            try:
                return real_ime._apply_chinese(100, True), writes
            except real_ime.ImeSkipped as e:
                return e, writes

    def test_qt_window_no_textbox(self):
        e, writes = self.run_case(focus=100, caret=False)  # 焦点就是顶层窗口（Qt / 网页）
        self.assertIsInstance(e, real_ime.ImeNoTextBox)
        self.assertEqual(len(writes), real_ime.WRITE_TRIES)

    def test_list_no_caret(self):
        e, _ = self.run_case(focus=200, caret=False)  # 列表 / 按钮
        self.assertIsInstance(e, real_ime.ImeNoTextBox)

    def test_password_box(self):
        e, writes = self.run_case(focus=200, caret=True)  # 有光标的输入框，但写了不生效
        self.assertIsInstance(e, real_ime.ImeRefused)
        self.assertEqual(len(writes), real_ime.WRITE_TRIES)

    def timeout_case(self, focus, caret):
        boom = real_ime.ImeTimeout("输入法没有响应（1460）")
        with patch.object(real_ime, "_apply_chinese", side_effect=boom), \
                patch.object(real_ime, "_describe", return_value=""), \
                patch.object(real_ime, "focus_window", return_value=(focus, 7)), \
                patch.object(real_ime, "has_caret", return_value=caret):
            try:
                real_ime.apply("zh", top=100)
            except real_ime.ImeError as e:
                return e
            except real_ime.ImeSkipped as e:
                return e

    def test_timeout_outside_textbox_is_skip(self):
        # 12-07 日志：游戏窗口、任务管理器、Qt 窗口里输入法超时被记成失败
        for focus, caret in ((0, False), (100, True), (200, False)):
            self.assertIsInstance(self.timeout_case(focus, caret), real_ime.ImeNoTextBox, (focus, caret))

    def test_timeout_in_textbox_still_fails(self):
        e = self.timeout_case(200, True)
        self.assertIsInstance(e, real_ime.ImeError)
        self.assertNotIsInstance(e, real_ime.ImeSkipped)

    def test_normal_write_works(self):
        r, writes = self.run_case(focus=200, caret=True, reads=[False, True])
        self.assertTrue(r)
        self.assertEqual(writes, [True])


class TransientTest(Base):
    """点任务栏 / Alt+Tab 时前台短暂落到 explorer 的系统窗口：不切场景、不算新窗口。"""

    def test_taskbar_round_trip(self):
        import threading
        import time as _t
        seq = [("code.exe", "a.py", 9, 101, "Chrome_WidgetWin_1")] * 6 +               [("explorer.exe", "", 5, 900, "Shell_TrayWnd")] * 6 +               [("explorer.exe", "", 5, 901, "XamlExplorerHostIslandWindow")] * 6 +               [("code.exe", "a.py", 9, 101, "Chrome_WidgetWin_1")] * 6
        i = {"n": 0}
        cur = lambda: seq[min(i["n"], len(seq) - 1)]  # noqa: E731
        got = []
        self.cfg.poll_interval = 0.01
        mon = core.Monitor(self.cfg, self.ap, on_switch=lambda sc, exe, t, r: got.append(sc.name),
                           foreground_fn=lambda: (i.__setitem__("n", i["n"] + 1), cur()[:3])[1],
                           hwnd_fn=lambda: cur()[3])
        mon.class_fn = lambda h: {101: "Chrome_WidgetWin_1", 900: "Shell_TrayWnd", 901: "XamlExplorerHostIslandWindow"}[h]
        mon.start()
        end = _t.monotonic() + 3
        while i["n"] < len(seq) + 3 and _t.monotonic() < end:
            _t.sleep(0.01)
        mon.stop()
        mon.join(1)
        self.assertEqual(got, ["默认", "办公"], "经过任务栏 / Alt+Tab 不切到「默认」")
        self.assertEqual(self.ime.calls, [("en", 101)], "回到同一个窗口不重新切输入法（用户手动切的保住）")

    def test_file_explorer_still_counts(self):
        self.assertFalse(core.is_transient("explorer.exe", "CabinetWClass"))
        self.assertTrue(core.is_transient("SearchHost.exe", ""))
        self.assertTrue(core.is_transient("", "Ghost"), "程序没响应时的替身窗口：保持当前场景")


class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-ime-tests/data')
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

    def test_scene_card(self):
        sp = self.w.scenes
        self.w.switchTo(sp)
        sp.list.setCurrentRow(0)
        self.QTest.qWait(100)
        self.assertEqual(sp.ime.itemText(0), "不修改")
        sp.list.setCurrentRow(1)
        self.QTest.qWait(100)
        self.assertEqual(sp.ime.itemText(0), "跟随默认")
        sp.ime.setCurrentIndex(3)
        try:
            self.assertEqual(sp.scene(1).get("ime_mode"), "us")
            self.assertNotIn("本场景", [b.text for b in sp.b_ime.findChildren(self.ui.Badge) if b.isVisible()],
                             "本场景设置的不再标「本场景」（12-02 用户要求）")
        finally:
            sp.ime.setCurrentIndex(0)
        self.assertNotIn("ime_mode", sp.scene(1))

    def test_ime_toast(self):
        from unittest.mock import patch as p
        with p.object(self.w.toast, "popup") as pop, p.dict(self.w.ui, {"toast": True}):
            self.w._on_ime("code.exe", "en")
            args = pop.call_args[0]
            self.assertEqual(args[:3], ("输入法：英文", "EN", "code"))
            self.assertLessEqual(args[4], 1.5, "输入法提示短一点")
            self.w.ui["ime_toast"] = False
            pop.reset_mock()
            self.w._on_ime("code.exe", "zh")
            pop.assert_not_called()
        self.w.ui["ime_toast"] = True

    def test_texts(self):
        self.assertIn("输入法 美式键盘", self.ui.describe_settings({"ime_mode": "us"}, {}))
        self.assertIn("中文", self.ui.scene_tags({"ime_mode": "zh"}, {}))


if __name__ == "__main__":
    unittest.main()
