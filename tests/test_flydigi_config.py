"""飞智手柄板载配置编辑：编码 / 解析（2026-12-07 真机读到的原文）、摇杆曲线（照官方算法）、界面编辑流程（演示后台）。
不连真服务。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flydigi as fd  # noqa: E402
import flydigi_config as fc  # noqa: E402

# 2026-12-07 用户的八爪鱼 4（第 4 套「赛车游戏配置」）读到的原文
VIB = bytes.fromhex("0801105e18ff012032")
TRIG_SIDE = fc._enc_trigger({"start": 0, "end": 255, "vib": {"enable": True, "level": 50, "block": 5, "min": 12, "max": 32}})


class EncodeTest(unittest.TestCase):
    def test_vibration_roundtrip(self):
        v = fc.parse_vibration(VIB)
        self.assertEqual(v, {"enable": True, "min": 94, "max": 255, "scale": 50})
        self.assertEqual(fc.enc_vibration(v), VIB)
        # 和飞智空间站界面日志里发的一样：只改强度
        self.assertEqual(fc.parse_vibration(fc.enc_vibration(dict(v, scale=60)))["scale"], 60)

    def test_triggers_roundtrip_and_keep_adapter(self):
        raw = fd.enc_msg(1, TRIG_SIDE) + fd.enc_msg(2, TRIG_SIDE)
        t = fc.parse_triggers(raw)
        self.assertEqual(t["left"]["vib"], {"enable": True, "level": 50, "block": 5, "min": 12, "max": 32})
        self.assertEqual(fc.enc_triggers(t), raw)
        adapter = fd.enc_int(1, 2) + fd.enc_msg(3, fd.enc_int(1, 10) + fd.enc_int(2, 40))
        side = fd.enc_int(2, 200) + fd.enc_msg(3, adapter)
        t = fc.parse_triggers(fd.enc_msg(1, side) + fd.enc_msg(2, side))
        self.assertIsNone(t["left"]["vib"])
        self.assertEqual(fc.enc_triggers(t), fd.enc_msg(1, side) + fd.enc_msg(2, side))  # 自适应参数原样发回

    def test_sticks_roundtrip(self):
        s = {"map": 0, "circ": 0, "center": 0, "edge": 0, "sens": 0, "p1": (63, 63), "p2": (127, 127),
             "points": [50, 62, 75, 87, 100, 112, 125, 137, 150], "keyboard": None, "mouse": None, "end": 127}
        raw = fc.enc_sticks({"left": s, "right": s})
        back = fc.parse_sticks(raw)
        self.assertEqual(back["left"], s)
        self.assertEqual(fc.enc_sticks(back), raw)
        neg = dict(s, center=-12, edge=-5)
        self.assertEqual(fc.parse_sticks(fc.enc_sticks({"left": neg, "right": s}))["left"]["center"], -12)

    def test_curve_matches_official(self):
        # 默认直线：0 ~ 100 九个点（JS Math.round，.5 往上）
        self.assertEqual(fc.curve_points(0, 0, (63, 63), (127, 127)), [50, 63, 75, 88, 100, 113, 125, 138, 150])
        pts = fc.curve_points(20, 10, (63, 63), (127, 127))
        self.assertEqual(len(pts), 9)
        self.assertEqual(pts[-1], 150)
        self.assertTrue(all(0 <= p <= 150 for p in pts))

    def test_set_stick_custom_and_clamp(self):
        s = fc.parse_sticks(fc.enc_sticks({"left": {"map": 0, "circ": 0, "center": 0, "edge": 30, "sens": 0,
                                                     "p1": (63, 63), "p2": (127, 127), "points": [],
                                                     "keyboard": None, "mouse": None, "end": 127}} | {
            "right": {"map": 0, "circ": 0, "center": 0, "edge": 0, "sens": 0, "p1": (63, 63), "p2": (127, 127),
                      "points": [], "keyboard": None, "mouse": None, "end": 127}}))["left"]
        n = fc.set_stick(s, center=90)
        self.assertEqual(n["center"], 70)  # 死区 + 边缘 ≤ 100
        self.assertEqual(n["sens"], fc.SENS_CUSTOM)
        self.assertEqual(len(n["points"]), 9)
        self.assertEqual(fc.set_stick(s, circ=fc.CIRC_ROUND)["sens"], s["sens"])  # 只改圆率不变自定义

    def test_key_encoding(self):
        self.assertEqual(fc.enc_key(16, 14), bytes.fromhex("08101a02080e"))  # 真机读到的 C → 左摇杆按下
        self.assertEqual(fc.enc_key(0, 0), bytes.fromhex("1a020800"))         # 键 0（上）也要写
        k = fc.parse_key(fc.enc_key(4, 5, fc.TURBO_HOLD, 20))
        self.assertEqual((k["to"], k["turbo"], k["freq"], k["type"]), (5, fc.TURBO_HOLD, 20, fc.KEY_MAP_TURBO))
        self.assertEqual(fc.parse_key(fc.enc_key(4, 5, fc.TURBO_HOLD, 99))["freq"], fc.TURBO_MAX)

    def test_led_roundtrip(self):
        d = {"mode": 2, "period": 15, "brightness": 50, "colors": [(0, 0, 100), (50, 0, 50), (0, 0, 0)],
             "use": 0, "proto": 0, "sync": True}
        raw = fd.enc_msg(1, fc.enc_led(d)) + fd.enc_msg(2, fc.enc_led(d))
        L = fc.parse_leds(raw)
        self.assertEqual(L["current"], d)  # 黑色（全 0）的颜色也保留
        self.assertIn(2, L["modes"])

    def test_hw_commands(self):
        res = fd.enc_int(1, fc.CMD_READ_HW) + fd.enc_int(2, 1) + fd.enc_msg(10, fd.enc_int(15, 5) + fd.enc_int(16, 1))
        self.assertEqual(fc.parse_hw(res), {"rate": 1000, "sleep": 5})
        m = fd.decode(fc.rate_command("u", 500))
        self.assertEqual((fd._i(m, 1), fd._i(fd._m(m, 18), 2)), (4179, 2))
        m = fd.decode(fc.sleep_command("u", 15))
        self.assertEqual((fd._i(m, 1), fd._i(fd._m(m, 19), 2)), (4180, 15))

    def test_motion_roundtrip_and_set(self):
        # 2026-12-07 真机读到的体感（关着、左扳机开启、鼠标灵敏度 -1 = 没设过）
        raw = bytes.fromhex("1a1812020c00181920082a0e1204083f103f1a04087f107f207f"
                            "221a12020c0018ffffffffffffffffff0120ffffffffffffffffff01")
        m = fc.parse_motion(raw)
        self.assertEqual((m["map"], m["joy"]["sens"], m["joy"]["dead"], m["mouse"]["sx"]), (0, 25, 8, -1))
        self.assertEqual(fc.enc_motion(m), raw)  # 逐字节一致（真机读回验证过）
        r = fc.set_motion(m, map=fc.MOTION_LEFT)
        self.assertEqual(r["use"], 1)  # 左摇杆 = 赛车模式
        r = fc.set_motion(r, enable=fc.MOTION_HOLD)
        self.assertEqual(r["joy"]["keys"], [12, fc.KEY_NONE])
        r = fc.set_motion(r, key2=13)
        r = fc.set_motion(r, map=fc.MOTION_MOUSE)
        self.assertEqual((r["use"], r["mouse"]["enable"], r["mouse"]["keys"], r["mouse"]["sx"]),
                         (0, fc.MOTION_HOLD, [12, 13], fc.MOTION_MOUSE_DEFAULT))  # 开启方式带过去
        self.assertEqual(fc.parse_motion(fc.enc_motion(r))["mouse"]["keys"], [12, 13])

    def test_key_kinds(self):
        kb = fc.parse_key(fc.enc_key_cfg(dict(fc.plain_key(18), type=fc.KEY_MAP_KEYBOARD, to=None, kb=70)))
        self.assertEqual((kb["type"], kb["kb"]), (fc.KEY_MAP_KEYBOARD, 70))
        mu = fc.parse_key(fc.enc_key_cfg(dict(fc.plain_key(19), type=fc.KEY_MAP_MULTI, kb=71)))
        self.assertEqual((mu["type"], mu["kb"]), (fc.KEY_MAP_MULTI, 71))
        with self.assertRaises(ValueError):
            fc.enc_key_cfg(dict(fc.plain_key(20), type=fc.KEY_MAP_MACRO))
        self.assertEqual(fc.kb_name(70), "F")
        self.assertEqual(fc.vk_normal(16), 160)

    def test_macro(self):
        steps = [{"key": 4, "mode": fc.EV_HOLD, "delay": 0, "hold": 100},
                 {"key": 161, "mode": fc.EV_LJOY, "delay": 50, "hold": 0},
                 {"key": 160, "mode": fc.EV_LJOY, "delay": 200, "hold": 0}]
        acts = fc.macro_actions(steps)
        self.assertEqual(acts, [(4, 0, 1), (4, 100, 0), (161, 50, 2), (160, 200, 2)])
        self.assertEqual(fc.macro_steps(acts), steps)
        self.assertEqual(fc.macro_problem(acts, 128, 10), "")
        self.assertIn("没松开", fc.macro_problem([(4, 0, 1)], 128))
        self.assertIn("最多 2", fc.macro_problem(acts, 2))
        item = {"type": fc.MACRO_HOLD, "interval": 300, "actions": acts}
        self.assertEqual(fc.parse_macro_item(fc.enc_macro_item(item)), item)
        mc = fc.parse_macro_config(bytes.fromhex("0805108001180520800138" + "0a"))
        self.assertEqual((mc["max_macros"], mc["max_actions"], mc["step_ms"], mc["item"]), (5, 128, 10, None))
        sent = []

        class FakePipe:
            def call(self, payload, want, timeout=3.0):
                sent.append((payload, want))
                return {"cmd": want, "ok": True}
        fd.apply_macro("f4", "u", 0, 20, fc.enc_macro_item(item), FakePipe())
        m = fd.decode(sent[0][0])
        p = fd._m(m, 51)
        self.assertEqual((fd._i(m, 1), fd._i(p, 4), sent[0][1]), (fd.CMD_APPLY_MACRO, 20, fd.CMD_APPLY_MACRO))
        self.assertEqual(fc.parse_macro_item(p[5][0]), item)

    def test_stick_keyboard_mouse(self):
        s = fc.set_stick_map({"map": 0, "keyboard": None, "mouse": None}, map=fc.JOY_MAP_KEYBOARD)
        self.assertEqual(fc.parse_stick_kbd(s["keyboard"]), fc.STICK_KB_DEFAULT)
        s = fc.set_stick_map(s, kbd=dict(fc.STICK_KB_DEFAULT, eight=True, dead=30))
        self.assertEqual(fc.parse_stick_kbd(s["keyboard"])["eight"], True)
        s = fc.set_stick_map(s, map=fc.JOY_MAP_MOUSE)
        self.assertEqual(fc.parse_stick_mouse(s["mouse"]), fc.STICK_MOUSE_DEFAULT)
        self.assertEqual(fc.parse_stick_kbd(s["keyboard"])["dead"], 30)  # 键盘那份留着

    def test_update_payload(self):
        """UpdateConfig 和飞智空间站界面发的一样：{4113, category 手柄, {deviceCode, uid, cfgId, 那一部分}}。"""
        sent = []

        class FakePipe:
            def call(self, payload, want, timeout=3.0):
                sent.append(payload)
                return {"cmd": want, "ok": True}
        fd.update_config("f4", "uid1", 3, fd.UPD_VIBRATION, VIB, FakePipe())
        fd.save_config("f4", "uid1", 3, FakePipe())
        m = fd.decode(sent[0])
        self.assertEqual((fd._i(m, 1), fd._i(m, 2)), (fd.CMD_UPDATE_CONFIG, 1))
        p = fd._m(m, 6)
        self.assertEqual((fd._s(p, 1), fd._s(p, 2), fd._i(p, 3), p[5][0]), ("f4", "uid1", 3, VIB))
        m = fd.decode(sent[1])
        self.assertEqual((fd._i(m, 1), fd._i(fd._m(m, 7), 3)), (fd.CMD_SAVE_CONFIG, 3))


class EditorTest(unittest.TestCase):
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
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求"))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.switchTo(cls.w.devices)
        cls.w.devices.open_detail("gamepad")
        cls.ed = cls.w.devices.gamepad_card.editor
        cls.wait(lambda: cls.ed.orig is not None)

    @classmethod
    def wait(cls, cond, ms=5000):
        for _ in range(ms // 50):
            if cond():
                return True
            cls.QTest.qWait(50)
        return cond()

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        self.wait(lambda: self.ed._queue.empty() and not self.ed.loading)  # 上一个测试的读写（改名后会重读）做完
        self.QTest.qWait(100)
        self.ed.revert()
        self.ed.flush_now()
        self.wait(lambda: not self.ed.dirty())
        self.ed.backend.sent.clear()

    def sent(self, kind="update"):
        self.ed.flush_now()
        self.wait(lambda: self.ed._queue.empty())
        self.QTest.qWait(100)
        return [s for s in self.ed.backend.sent if s[0] == kind]

    def test_loaded_and_tiles(self):
        self.assertEqual(self.ed.cfg, 1)
        self.assertEqual(self.ed.status.text(), "和手柄里存的一样")
        self.assertFalse(self.ed.save_btn.isEnabled())
        self.assertEqual(self.ed.rate_box.currentData(), 1000)
        self.assertEqual(self.ed.sleep_box.currentData(), 5)

    def test_change_send_save(self):
        self.ed.ctrl["vib.scale"][0].setValue(70)
        self.assertEqual(self.ed.dirty(), ["vib"])
        self.assertTrue(self.ed.save_btn.isEnabled())
        self.assertIn("改了 1 项", self.ed.status.text())
        self.assertFalse(self.ed.tiles[0].isEnabled())  # 有没保存的改动时不能换配置
        up = self.sent()
        self.assertEqual(up[-1][1:3], (1, "vib"))
        self.assertEqual(up[-1][3]["scale"], 70)
        self.ed.save()
        self.wait(lambda: not self.ed.dirty())
        self.assertEqual(self.sent("save"), [("save", 1)])
        self.assertTrue(self.ed.tiles[0].isEnabled())
        self.ed.ctrl["vib.scale"][0].setValue(50)  # 改回去再存，别影响别的测试
        self.ed.save()
        self.wait(lambda: not self.ed.dirty())

    def test_revert_sends_original(self):
        self.ed.ctrl["trig.left.level"][0].setValue(80)
        self.assertEqual(self.ed.cur["trig"]["right"]["vib"]["level"], 80)  # 两个扳机同步
        self.ed.ctrl["stick.left.center"][0].setValue(15)
        self.assertEqual(self.ed.cur["stick"]["left"]["sens"], fc.SENS_CUSTOM)
        self.sent()
        self.ed.backend.sent.clear()
        self.ed.revert()
        self.assertEqual(self.ed.dirty(), [])
        parts = {s[2]: s[3] for s in self.sent()}
        self.assertEqual(parts["trig"]["left"]["vib"]["level"], 50)
        self.assertEqual(parts["stick"]["left"]["center"], 0)
        self.assertEqual(self.ed.ctrl["trig.left.level"][0].value(), 50)

    def test_rename_saves_and_needs_clean(self):
        self.ed.ctrl["vib.scale"][0].setValue(60)
        self.assertFalse(self.ed.rename_btn.isEnabled())  # 改名会一起保存：先保存或改回
        self.ed.revert()
        self.assertTrue(self.ed.rename_btn.isEnabled())
        self.sent()
        self.ed.backend.sent.clear()
        self.ed._run("title", self.ed.backend.rename, self.ed.cfg, "新名字")
        self.wait(lambda: any(t.name == "新名字" for t in self.ed.tiles))
        self.assertEqual([s[0] for s in self.ed.backend.sent[:2]], ["update", "save"])
        self.ed._run("title", self.ed.backend.rename, self.ed.cfg, "FPS")
        self.wait(lambda: any(t.name == "FPS" for t in self.ed.tiles))

    def test_trigger_range_pushes(self):
        self.ed.ctrl["trig.left.end"][0].setValue(20)
        self.ed.ctrl["trig.left.start"][0].setValue(40)
        t = self.ed.cur["trig"]["left"]
        self.assertLess(t["start"], t["end"])

    def test_key_mapping_and_turbo(self):
        self.ed._diagram_key(4)  # 点示意图上的 A
        self.assertEqual(self.ed.tab, "key")
        self.assertEqual(self.ed.key_pick.currentData(), 4)
        self.assertFalse(self.ed.ctrl["key.freq"][0].isVisibleTo(self.ed))  # 单击时没有连发项
        self.ed.key_mode.setCurrentItem("1")  # 连发
        self.ed.key_to.setCurrentIndex(self.ed.key_to.findData(5))
        self.assertTrue(self.ed.ctrl["key.freq"][0].isVisibleTo(self.ed))
        self.assertEqual(self.ed.dirty(), ["key:4"])
        self.assertIn("A → B · 连发", self.ed.key_changed.text())
        k = self.sent()[-1]
        self.assertEqual((k[2], k[3]["key"], k[3]["type"], k[3]["to"], k[3]["turbo"]),
                         ("key", 4, fc.KEY_MAP_TURBO, 5, fc.TURBO_HOLD))
        self.ed.key_mode.setCurrentItem("0")  # 回到单击：目标键带过去
        self.assertEqual(self.ed.cur["keys"][4]["type"], fc.KEY_MAP_KEY)
        self.assertEqual(self.ed.cur["keys"][4]["to"], 5)

    def test_key_keyboard_and_multi(self):
        self.ed._diagram_key(18)
        self.ed.key_out.setCurrentItem("1")  # 输出键盘键：选了键才发
        self.assertEqual(self.ed.dirty(), [])
        self.assertTrue(self.ed.key_kb.isVisibleTo(self.ed))
        self.ed.key_kb.box.setCurrentIndex(self.ed.key_kb.box.findData(70))
        self.assertEqual(self.ed.cur["keys"][18]["type"], fc.KEY_MAP_KEYBOARD)
        self.assertIn("M1 → 键盘 F", self.ed.key_changed.text())
        k = self.sent()[-1][3]
        self.assertEqual((k["type"], k["kb"]), (fc.KEY_MAP_KEYBOARD, 70))
        self.ed._diagram_key(19)
        self.ed.key_mode.setCurrentItem("3")  # 多功能
        self.assertTrue(self.ed.key_multi.isVisibleTo(self.ed))
        self.ed.key_multi.set_vk(71)
        self.ed.key_multi.picked.emit(71)
        self.assertEqual((self.ed.cur["keys"][19]["type"], self.ed.cur["keys"][19]["kb"]), (fc.KEY_MAP_MULTI, 71))
        self.assertEqual(self.ed.dirty(), ["key:18", "key:19"])

    def test_macro_apply(self):
        self.ed._diagram_key(20)
        self.ed.key_mode.setCurrentItem("2")
        self.assertTrue(self.ed.macro.isVisibleTo(self.ed))
        self.assertEqual(self.ed.dirty(), [])  # 选宏不发东西
        self.ed.macro._add()
        self.assertEqual(len(self.ed.macro.item()["actions"]), 4)
        self.ed.ctrl["vib.scale"][0].setValue(70)  # 有别的改动：不让写宏（会被一起存进去）
        self.ed._fill_key()
        self.assertFalse(self.ed.macro.apply_btn.isEnabled())
        self.ed.revert()
        self.sent()
        self.assertTrue(self.ed.macro.apply_btn.isEnabled())
        self.ed.backend.sent.clear()
        self.ed.macro.apply_btn.click()
        self.wait(lambda: self.ed.cur and self.ed.cur["keys"][20]["type"] == fc.KEY_MAP_MACRO and not self.ed.loading)
        self.assertEqual(self.ed.dirty(), [])  # 写宏 = 存好了
        self.assertEqual(self.ed.backend.sent[0][2], "key")
        self.ed._diagram_key(20)
        self.ed.key_mode.setCurrentItem("0")  # 改回普通键：这是没保存的改动
        self.assertEqual(self.ed.dirty(), ["key:20"])
        self.ed.save()
        self.wait(lambda: not self.ed.dirty())

    def test_stick_keyboard_mouse(self):
        self.ed.tabs.setCurrentItem("stick")
        self.ed._tab_changed("stick")
        self.ed.ctrl["stick.left.map"][0].setCurrentItem("1")
        s = self.ed.cur["stick"]["left"]
        self.assertEqual(s["map"], fc.JOY_MAP_KEYBOARD)
        self.assertEqual(fc.parse_stick_kbd(s["keyboard"])["keys"][0], 87)  # 默认 WASD
        self.assertTrue(self.ed.ctrl["stick.left.kkey.0"][0].isVisibleTo(self.ed))
        self.assertFalse(self.ed.ctrl["stick.left.center"][0].isVisibleTo(self.ed))
        self.ed.ctrl["stick.left.kkey.0"][0].picked.emit(38)
        self.assertEqual(fc.parse_stick_kbd(self.ed.cur["stick"]["left"]["keyboard"])["keys"][0], 38)
        self.ed.ctrl["stick.left.map"][0].setCurrentItem("2")
        self.ed.ctrl["stick.left.msx"][0].setValue(70)
        self.assertEqual(fc.parse_stick_mouse(self.ed.cur["stick"]["left"]["mouse"])["sx"], 70)
        self.assertEqual(self.sent()[-1][2], "stick")

    def test_motion(self):
        self.ed.tabs.setCurrentItem("motion")
        self.ed._tab_changed("motion")
        self.assertFalse(self.ed.ctrl["motion.sens"][0].isVisibleTo(self.ed))  # 关着
        cb = self.ed.ctrl["motion.map"][0]
        cb.setCurrentIndex(cb.findData(fc.MOTION_RIGHT))
        m = self.ed.cur["motion"]
        self.assertEqual((m["map"], m["use"]), (fc.MOTION_RIGHT, 0))
        self.assertTrue(self.ed.ctrl["motion.sens"][0].isVisibleTo(self.ed))
        self.assertTrue(self.ed.motion_warn.isVisibleTo(self.ed))
        cb.setCurrentIndex(cb.findData(fc.MOTION_MOUSE))
        self.assertEqual(self.ed.cur["motion"]["mouse"]["sx"], fc.MOTION_MOUSE_DEFAULT)
        en = self.ed.ctrl["motion.enable"][0]
        en.setCurrentIndex(en.findData(fc.MOTION_HOLD))
        self.assertTrue(self.ed.ctrl["motion.key2"][0].isVisibleTo(self.ed))
        self.assertEqual(self.ed.ctrl["motion.key2"][0].currentData(), fc.KEY_NONE)  # 默认的 0 不当成「上」
        self.assertEqual(self.ed.dirty(), ["motion"])
        self.assertEqual(self.sent()[-1][2], "motion")

    def test_led_mode_uses_preset(self):
        self.ed.tabs.setCurrentItem("led")
        self.ed._tab_changed("led")
        self.ed.led_mode.setCurrentIndex(self.ed.led_mode.findData(2))
        cur = self.ed.cur["led"]["current"]
        self.assertEqual((cur["mode"], cur["colors"]), (2, [(0, 0, 255), (255, 0, 0)]))
        self.assertTrue(self.ed.swatches[1].isVisibleTo(self.ed))
        self.assertFalse(self.ed.swatches[2].isVisibleTo(self.ed))

    def test_rate_and_sleep_direct(self):
        self.ed.rate_box.setCurrentIndex(self.ed.rate_box.findData(500))
        self.ed.sleep_box.setCurrentIndex(self.ed.sleep_box.findData(15))
        self.wait(lambda: self.ed.backend.sent[-2:] == [("rate", 500), ("sleep", 15)])  # 前一个测试的自动保存可能刚写进来
        self.assertEqual(self.ed.backend.sent[-2:], [("rate", 500), ("sleep", 15)])
        self.assertEqual(self.ed.dirty(), [])  # 整机设置不算没保存
        self.ed.rate_box.setCurrentIndex(self.ed.rate_box.findData(1000))
        self.ed.sleep_box.setCurrentIndex(self.ed.sleep_box.findData(5))

    def test_switch_config_and_busy(self):
        self.ed.tiles[2].click()
        self.wait(lambda: self.ed.cfg == 2 and not self.ed.loading)
        self.assertEqual(self.sent("apply"), [("apply", 2)])
        self.assertTrue(self.ed.tiles[2].isChecked())
        with patch.object(self.ed.backend, "update", side_effect=fd.ServiceBusy("飞智空间站开着")):
            self.ed.ctrl["vib.scale"][0].setValue(30)
            self.ed.flush_now()
            self.wait(lambda: bool(self.ed.err))
        self.assertIn("飞智空间站开着", self.ed.err)
        self.ed.revert()
        self.ed.tiles[1].click()
        self.wait(lambda: self.ed.cfg == 1 and not self.ed.loading)


if __name__ == "__main__":
    unittest.main()
