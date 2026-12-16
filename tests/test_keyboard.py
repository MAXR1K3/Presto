"""八宝 60 HE 接入：命令白名单、配置校验、场景应用。纯逻辑，不访问硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import babao60he as kb  # noqa: E402
import scene_switcher as core  # noqa: E402


class CommandWhitelist(unittest.TestCase):
    def test_read_commands_are_64_bytes_zero_padded(self):
        pkt = kb.build_command(0x02, 0x03, 0x01)
        self.assertEqual(len(pkt), 64)
        self.assertEqual(pkt[:4], bytes([2, 3, 1, 0]))
        self.assertFalse(any(pkt[3:]))

    def test_profile_switch_is_allowed_only_in_range(self):
        self.assertEqual(kb.build_command(0x02, 0x03, 0x02, 3)[:4], bytes([2, 3, 2, 3]))
        for bad in (4, 255):
            with self.assertRaises(kb.BabaoError):
                kb.build_command(0x02, 0x03, 0x02, bad)
        with self.assertRaises(kb.BabaoError):
            kb.build_command(0x02, 0x03, 0x02)  # 缺参数

    def test_dangerous_commands_are_refused(self):
        for cmd in [(0x02, 0x01, 0x00),   # 恢复出厂
                    (0x02, 0x02, 0x00),   # 保存参数
                    (0x02, 0x06, 0x01),   # 校准
                    (0x08, 0x01, 0x00),   # 固件升级
                    (0x02, 0x05, 0x02, 0)]:  # 回报率写入暂不开放
            with self.subTest(cmd=cmd), self.assertRaises(kb.BabaoError):
                kb.build_command(*cmd)

    def test_reply_matching_and_name_parsing(self):
        cmd = kb.build_command(0x02, 0x03, 0x03, 1)
        reply = bytes([2, 3, 3, 1]) + "瓦".encode() + bytes(57)
        self.assertTrue(kb.is_reply(reply, cmd))
        self.assertFalse(kb.is_reply(bytes([2, 5, 1, 0]), cmd))
        self.assertEqual(kb.parse_name(reply), "瓦")


class FakeKeyboard(kb.Babao60HE):
    """模拟设备：记录发出的命令，按协议回复。"""

    def __init__(self, current=3, echo_write=True, apply_write=True):
        super().__init__()
        self.cur, self.echo_write, self.apply_write = current, echo_write, apply_write
        self.sent: list[bytes] = []

    def query(self, *data):
        cmd = kb.build_command(*data)
        self.sent.append(cmd[:4])
        if data[:3] == (2, 3, 2):
            if self.apply_write:
                self.cur = data[3]
            if not self.echo_write:
                raise kb.BabaoError("键盘没有回复")
            return bytes([2, 3, 2, data[3]]) + bytes(60)
        if data[:3] == (2, 3, 1):
            return bytes([2, 3, 1, self.cur]) + bytes(60)
        raise AssertionError(data)


class ProfileSwitch(unittest.TestCase):
    def setUp(self):
        patch.object(kb.time, "sleep").start()
        self.addCleanup(patch.stopall)

    def test_same_profile_is_not_written(self):
        dev = FakeKeyboard(current=2)
        self.assertFalse(dev.set_profile(2))
        self.assertEqual([c[:3] for c in dev.sent], [bytes([2, 3, 1])])

    def test_switch_is_verified_by_reading_back(self):
        dev = FakeKeyboard(current=3)
        self.assertTrue(dev.set_profile(0))
        self.assertEqual(dev.sent[1], bytes([2, 3, 2, 0]))
        self.assertEqual(dev.sent[-1][:3], bytes([2, 3, 1]))

    def test_missing_echo_still_succeeds_if_readback_matches(self):
        self.assertTrue(FakeKeyboard(current=3, echo_write=False).set_profile(1))

    def test_unchanged_readback_is_an_error_not_success(self):
        with self.assertRaises(kb.BabaoError):
            FakeKeyboard(current=3, apply_write=False).set_profile(1)


class SceneConfig(unittest.TestCase):
    def raw(self, **scene):
        return {"default": {"polling_rate": 1000},
                "scene": [{"name": "游戏", "processes": ["cs2.exe"], **scene}]}

    def test_valid_profile_is_kept(self):
        cfg = core.parse_config(self.raw(keyboard_profile=4))
        self.assertEqual(cfg.scenes[0].settings["keyboard_profile"], 4)

    def test_invalid_profiles_are_rejected(self):
        for bad in (0, 5, True, "2"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                core.parse_config(self.raw(keyboard_profile=bad))

    def test_toml_roundtrip_keeps_profile(self):
        raw = self.raw(keyboard_profile=2)
        import tomllib
        back = tomllib.loads(core.dump_config(raw))
        self.assertEqual(back["scene"][0]["keyboard_profile"], 2)

    def test_old_config_without_profile_is_unchanged(self):
        cfg = core.parse_config(self.raw())
        self.assertNotIn("keyboard_profile", cfg.scenes[0].settings)
        ap = core.Applier(cfg, dry_run=True)
        self.assertNotIn("keyboard_profile", ap.baseline)

    def test_leaving_scene_restores_start_profile(self):
        cfg = core.parse_config(self.raw(keyboard_profile=4))
        ap = core.Applier(cfg, dry_run=True)   # 演示模式：启动时的配置记为 1，不碰硬件
        self.assertEqual(ap.baseline["keyboard_profile"], 1)
        res = ap.apply(cfg.scenes[0], "cs2.exe")
        self.assertIn({"key": "keyboard_profile", "old": 1, "new": 4, "ok": True, "error": None}, res)
        res = ap.apply(cfg.default, "explorer.exe")
        self.assertIn({"key": "keyboard_profile", "old": 4, "new": 1, "ok": True, "error": None}, res)


class RestoreContinues(unittest.TestCase):
    def test_sleeping_mouse_does_not_stop_other_restores(self):
        """退出时鼠标休眠（轮询率恢复被跳过），键盘配置仍要恢复。真机上测出来的问题。"""
        raw = {"default": {"polling_rate": 1000},
               "scene": [{"name": "游戏", "processes": ["cs2.exe"], "keyboard_profile": 1}]}
        cfg = core.parse_config(raw)
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False                       # 以下全部打桩，不碰系统和硬件
        ap.original = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0,
                       "key_repeat_speed": 31}
        ap.baseline["keyboard_profile"] = 4
        ap.current["keyboard_profile"] = 1
        written = []

        def fake_set(key, value):
            written.append((key, value))

        def sleeping_mouse(rate):
            raise core.Skipped("鼠标休眠")
        with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", sleeping_mouse), \
                patch.object(ap, "_set", fake_set):
            ap.restore()
        self.assertIn(("keyboard_profile", 4), written)


if __name__ == "__main__":
    unittest.main()
