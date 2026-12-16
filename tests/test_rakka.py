"""Rakka 60 Atlas 接入：命令白名单、读回校验、场景配置与恢复。纯逻辑，不访问硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rakka60atlas as rk  # noqa: E402
import scene_switcher as core  # noqa: E402


class Whitelist(unittest.TestCase):
    def test_layout(self):
        pkt = rk.build_command(0x1234, 0x10)
        self.assertEqual(len(pkt), 64)
        self.assertEqual(pkt[:5], bytes([0x34, 0x12, 0x10, 0, 0]))

    def test_switch_range(self):
        self.assertEqual(rk.build_command(1, 0x11, 5)[2:5], bytes([0x11, 0, 5]))
        for bad in ((), (6,), (0, 1)):
            with self.subTest(bad=bad), self.assertRaises(rk.RakkaError):
                rk.build_command(1, 0x11, *bad)

    def test_unknown_and_args_refused(self):
        for cmd in (0x22, 0x0D, 0x85, 0x89, 0xFF):
            with self.subTest(cmd=cmd), self.assertRaises(rk.RakkaError):
                rk.build_command(1, cmd)
        with self.assertRaises(rk.RakkaError):
            rk.build_command(1, 0x10, 1)

    def test_names(self):
        self.assertEqual(rk.display_name("@typing_profile"), "打字")
        self.assertEqual(rk.display_name("瓦GO"), "瓦GO")
        r = bytes([1, 0, 0x0A, 0, 1]) + "瓦GO".encode() + bytes(53)
        self.assertEqual(rk.parse_name(r), "瓦GO")


class Fake(rk.Rakka60Atlas):
    def __init__(self, current=2, apply=True):
        super().__init__()
        self.cur, self.apply, self.sent = current, apply, []

    def query(self, cmd, *args):
        rk.build_command(1, cmd, *args)
        self.sent.append((cmd, *args))
        if cmd == 0x11:
            old = self.cur
            if self.apply:
                self.cur = args[0]
            return bytes([0, 0, 0x11, 0, old]) + bytes(59)
        if cmd == 0x10:
            return bytes([0, 0, 0x10, 0, self.cur]) + bytes(59)
        raise AssertionError(cmd)


class Switch(unittest.TestCase):
    def setUp(self):
        patch.object(rk.time, "sleep").start()
        self.addCleanup(patch.stopall)

    def test_same_not_written(self):
        d = Fake(current=2)
        self.assertFalse(d.set_profile(2))
        self.assertEqual(d.sent, [(0x10,)])

    def test_switch_verified(self):
        d = Fake(current=2)
        self.assertTrue(d.set_profile(1))
        self.assertIn((0x11, 1), d.sent)

    def test_unchanged_is_error(self):
        with self.assertRaises(rk.RakkaError):
            Fake(current=2, apply=False).set_profile(1)


class Scene(unittest.TestCase):
    def raw(self, **sc):
        return {"default": {"polling_rate": 1000}, "scene": [{"name": "瓦", "processes": ["v.exe"], **sc}]}

    def test_validate(self):
        self.assertEqual(core.parse_config(self.raw(rakka_profile=6)).scenes[0].settings["rakka_profile"], 6)
        for bad in (0, 7, True, "2"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                core.parse_config(self.raw(rakka_profile=bad))

    def test_apply_and_leave(self):
        cfg = core.parse_config(self.raw(rakka_profile=2))
        ap = core.Applier(cfg, dry_run=True)
        self.assertEqual(ap.baseline["rakka_profile"], 1)
        self.assertIn({"key": "rakka_profile", "old": 1, "new": 2, "ok": True, "error": None},
                      ap.apply(cfg.scenes[0], "v.exe"))
        self.assertIn({"key": "rakka_profile", "old": 2, "new": 1, "ok": True, "error": None},
                      ap.apply(cfg.default, "explorer.exe"))

    def test_restore_on_exit(self):
        cfg = core.parse_config(self.raw(rakka_profile=2))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        ap.original = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0, "key_repeat_speed": 31}
        ap.baseline["rakka_profile"], ap.current["rakka_profile"] = 3, 2
        written = []
        with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", lambda r: None), \
                patch.object(ap, "_set", lambda k, v: written.append((k, v))):
            ap.restore()
        self.assertIn(("rakka_profile", 3), written)


if __name__ == "__main__":
    unittest.main()
