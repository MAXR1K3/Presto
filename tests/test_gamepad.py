"""手柄：认出飞智等手柄（只读 HID 属性 + XInput），设备页 / 概览卡片、连接提示。不和手柄通信。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import drivers  # noqa: E402
import gamepad  # noqa: E402

# 2026-12-04 用户真机：飞智八爪鱼 4，接收器 Xbox 360 模式
VADER4_COLS = [{"path": r"\\?\hid#vid_045e&pid_028e&ig_01#a&8241caa&0&0000#{4d1e55b2}", "vid": 0x045E,
                "pid": 0x028E, "usage_page": 1, "usage": 5, "in_len": 15, "out_len": 0, "feature_len": 0,
                "manufacturer": "", "product": "Controller (Flydigi VADER4)", "serial": ""}]
AURA_COLS = [{"path": r"\\?\hid#vid_0b05&pid_1aa6&mi_02#a&308b73fc", "vid": 0x0B05, "pid": 0x1AA6,
              "usage_page": 0xFF72, "usage": 0xA1, "in_len": 65, "out_len": 65, "feature_len": 0,
              "manufacturer": "AsusTek Computer Inc.", "product": "AURA LED Controller", "serial": ""}]


def group(cols, key="k"):
    c = cols[0]
    return drivers.classify({"key": key, "vid": c["vid"], "pid": c["pid"], "manufacturer": c["manufacturer"],
                             "product": c["product"], "collections": cols})


class GamepadModuleTest(unittest.TestCase):
    def test_flydigi_vader4(self):
        g = group(VADER4_COLS)
        self.assertEqual(g["category"], "gamepad")
        self.assertEqual(g["brand"], "飞智 Flydigi")
        info = gamepad.identify(g)
        self.assertEqual((info["brand"], info["brand_key"], info["name"], info["model_en"], info["mode"]),
                         ("飞智", "flydigi", "八爪鱼 4", "Vader 4", "Xbox 360 模式"))

    def test_series_names(self):
        for product, name in (("Flydigi APEX 4", "黑武士 4"), ("Flydigi Vader 3 Pro", "八爪鱼 3 Pro"),
                              ("Flydigi Direwolf", "冰原狼"), ("Flydigi Something", "飞智手柄")):
            cols = [dict(VADER4_COLS[0], product=product)]
            self.assertEqual(gamepad.identify(group(cols))["name"], name, product)

    def test_lighting_controller_is_not_a_gamepad(self):
        g = group(AURA_COLS)
        self.assertNotEqual(g["category"], "gamepad")

    def test_keyboard_with_gamepad_interface_stays_keyboard(self):
        cols = VADER4_COLS + [dict(VADER4_COLS[0], usage=6, path="kbd")]
        cols = [dict(c, product="Wooting 60HE") for c in cols]
        self.assertEqual(group(cols)["category"], "keyboard")

    def test_pads_xinput_slot_only_when_unambiguous(self):
        g = group(VADER4_COLS)
        wired = [{"slot": 0, "subtype": 1, "wired": True, "level": None}]
        p = gamepad.pads([g], wired)[0]
        self.assertTrue(p["online"])
        self.assertIsNone(p["level"])
        self.assertTrue(p["wired_report"])
        # 手柄没开（接收器插着、XInput 位置空着）
        self.assertFalse(gamepad.pads([g], [])[0]["online"])
        # 两个 XInput 手柄：位置号对不上，不猜
        two = gamepad.pads([g, group(VADER4_COLS, "k2")], wired * 2)
        self.assertTrue(all("level" not in p and p["online"] is None for p in two))

    def test_xinput_battery_levels(self):
        g = group(VADER4_COLS)
        p = gamepad.pads([g], [{"slot": 1, "subtype": 1, "wired": False, "level": 2}])[0]
        self.assertEqual((p["slot"], p["level"], p["wired_report"]), (1, 2, False))

    def test_no_commands_sent(self):
        with patch("hidio.HidDevice", side_effect=AssertionError("不该打开设备")):
            gamepad.pads([group(VADER4_COLS)], [])


class GamepadUiTest(unittest.TestCase):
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
        for _ in range(100):  # 等演示手柄读到
            QTest.qWait(100)
            if cls.w.devices.gamepad_card.pad() is not None:
                break

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def pad_info(self, pads):
        self.w.ctl.gamepad_info.emit({"pads": pads, "time": "12:00"})
        self.app.processEvents()

    def spec(self):
        return next((s for s in self.w.devices.specs() if s["key"] == "gamepad"), None)

    def test_tile_and_detail(self):
        self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])
        s = self.spec()
        self.assertEqual((s["name"], s["short"], s["sub"], s["big"], s["unit"]),
                         ("飞智 八爪鱼 4", "八爪鱼 4", "配置 2 · FPS · 接收器", "80", "%"))
        self.assertEqual(s["brand"], "flydigi")
        self.assertAlmostEqual(s["bar"], 0.8)
        card = self.w.devices.gamepad_card
        self.assertEqual((card.model.text(), card.v_conn.text(), card.v_batt.text(), card.v_profile.text()),
                         ("八爪鱼 4", "接收器", "80%", "2 · FPS"))
        self.assertTrue(card.web_btn.isHidden())  # 飞智官网对程序人机验证：没有「从官网选择」
        self.assertIn("gamepad", self.w.devices.details)
        for _ in range(50):  # 配置编辑在后台读（演示模式：内存里的假配置）
            if card.editor.orig is not None:
                break
            self.QTest.qWait(50)
        self.assertTrue(card.editor.isVisibleTo(card))
        tiles = [t for t in card.editor.tiles if not t.isHidden()]
        self.assertEqual([t.label() for t in tiles],
                         ["配置 1 · 默认", "配置 2 · FPS", "配置 3 · 赛车", "配置 4 · 动作"])
        self.assertEqual([t.isChecked() for t in tiles], [False, True, False, False])
        self.assertEqual(self.ui.PAD_NAMES, ["默认", "FPS", "赛车", "动作"])

    def test_non_flydigi_pad_has_no_config_rows(self):
        self.pad_info([{"key": "x", "vid": 0x045E, "pid": 0x0B12, "brand": "微软", "brand_key": "xbox",
                        "name": "Xbox 手柄", "mode": "Xbox 360 模式", "online": True, "level": 2,
                        "wired_report": False}])
        card = self.w.devices.gamepad_card
        self.assertEqual((card.v_batt.text(), card.v_profile.text()), ("中", "—"))
        self.assertTrue(card.editor.isHidden())
        self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])

    def test_space_station_open(self):
        busy = {k: v for k, v in self.w.ctl.DEMO_PADS[0].items() if k != "fd"}
        busy["fd_state"] = "busy"
        self.pad_info([busy])
        card = self.w.devices.gamepad_card
        self.assertIn("飞智空间站开着", [b.text for b in card.hero_badges.badges[:card.hero_badges._n]])
        self.assertIn("飞智空间站开着", [b[0] for b in self.w.scenes.prof["pad_profile"].state])
        self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])

    def test_scene_page_and_tray(self):
        self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])
        sp = self.w.scenes
        self.assertFalse(sp.prof["pad_profile"].card.isHidden())  # 演示模式全显示
        self.assertEqual([sp.prof["pad_profile"].box.itemText(i) for i in range(sp.prof["pad_profile"].box.count())][1:],
                         ["配置 1 · 默认", "配置 2 · FPS", "配置 3 · 赛车", "配置 4 · 动作"])
        self.assertTrue(self.w.tray_pad_line().startswith("手柄  80%"))
        self.assertIn("配置 2", self.w.tray_pad_line())
        rows = self.w.dock_state()["rows"]
        self.assertIn("手柄", [r["name"] for r in rows])
        self.assertNotIn("手柄", [i[0] for i in self.w.home.now_items()], "下面有手柄卡片：没手动改过就不重复")
        self.assertIn("pad_profile", [c["field"] for c in sp.wall_specs()])
        self.assertIn("手柄 · 配置 3 赛车", self.ui.describe_settings({"pad_profile": 3}, {}))
        self.assertIn("手柄 赛车", self.ui.scene_tags({"pad_profile": 3}, {}))

    def test_battery_page_entry(self):
        self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])
        ents = self.w.battery.entries()
        e = next(e for e in ents if e["kind"] == "gamepad")
        name, state, pct, charging, facts, badges = self.w.battery._card_values(e)
        self.assertEqual((name, pct, charging), ("八爪鱼 4", 80, False))
        self.assertIn("配置 2", state)

    def test_unplugged_hides_tile(self):
        self.pad_info([])
        self.assertIsNone(self.spec())
        self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])
        self.assertIsNotNone(self.spec())

    def test_not_in_other_devices(self):
        card = self.w.devices.other_card
        card.info = {"groups": [dict(group(VADER4_COLS), status="unsupported")]}
        self.assertEqual(card.peripherals(), [])

    def test_connect_toast_when_controller_turns_on(self):
        self.w.ui["device_toast"] = True
        off = dict(self.w.ctl.DEMO_PADS[0], online=False)
        with patch.object(self.w.device_toast, "show_device") as show, patch.object(self.w.ctl, "hotplug") as hp:
            self.pad_info([off])
            self.assertEqual(self.spec()["big"], "未连接")
            self.pad_info([dict(self.w.ctl.DEMO_PADS[0])])
        show.assert_called_once()
        hp.assert_called()  # 手柄开机：没设上的板载配置马上补
        spec = show.call_args[0][0]
        self.assertEqual((spec["kind"], spec["name"]), ("gamepad", "飞智 八爪鱼 4"))
        self.assertEqual(spec["rings"], [("电量", 80, False)])
        self.assertIn("配置 2 · FPS", [b[0] for b in spec["state"]])


if __name__ == "__main__":
    unittest.main()
