"""离开场景要恢复：「游戏（自动识别）」里设的项、按键重复、屏蔽 Win 键；轮询率命令失败要算没设上；诊断里的程序指纹。"""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import diag_export  # noqa: E402
import scene_switcher as core  # noqa: E402


class RestoreTest(unittest.TestCase):
    def leave(self, raw, scene_of):
        """进场景再回默认：返回 (启动时的值, 进场景后的值, 离开后的值)。"""
        cfg = core.parse_config(raw)
        ap = core.Applier(cfg, dry_run=True)
        before = dict(ap.current)
        ap.apply(scene_of(cfg))
        inside = dict(ap.current)
        ap.apply(cfg.default)
        return before, inside, ap.current

    def test_auto_game_device_items_restored(self):
        for key, value in (("noise_mode", "anc"), ("keyboard_profile", 3), ("rakka_profile", 4), ("pad_profile", 2),
                           ("mic_denoiser", False)):
            with self.subTest(key=key):
                before, inside, after = self.leave({"default": {}, "auto_game": {key: value}}, lambda c: c.auto_game)
                self.assertEqual(inside[key], value)
                self.assertIn(key, before, "启动时要记下原来的值")
                self.assertEqual(after[key], before[key])

    def test_auto_game_off_not_read(self):
        ap = core.Applier(core.parse_config({"default": {}, "auto_game": {"enabled": False, "noise_mode": "anc"}}), dry_run=True)
        self.assertNotIn("noise_mode", ap.baseline)

    def test_keyboard_system_items_restored(self):
        raw = {"default": {}, "scene": [{"name": "A", "processes": ["a.exe"], "block_win_key": True,
                                         "key_repeat_speed": 10, "key_repeat_delay": 0}]}
        before, inside, after = self.leave(raw, lambda c: c.scenes[0])
        self.assertTrue(inside["block_win_key"])
        self.assertIs(after["block_win_key"], False)
        for k in ("key_repeat_speed", "key_repeat_delay"):
            self.assertEqual(after[k], before[k])

    def test_unused_items_stay_out_of_baseline(self):
        ap = core.Applier(core.parse_config({"default": {"polling_rate": 1000}}), dry_run=True)
        self.assertEqual(set(ap.baseline), {"mouse_speed", "enhance_pointer_precision"})


class PollingCommandTest(unittest.TestCase):
    def apply(self, command):
        cfg = core.parse_config({"polling": {"backend": "command", "command": command}, "default": {"polling_rate": 1000}})
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        with patch.object(ap, "_set_generic_polling"):
            return ap, next(r for r in ap.apply(cfg.default) if r["key"] == "polling_rate")

    def test_failure_is_reported_and_retried(self):
        py = Path(sys.executable).as_posix()
        for cmd in (f"{py} -c exit({{rate}}>0)", "no-such-program-xyz {rate}", "tool {wrong}"):
            with self.subTest(cmd=cmd):
                ap, r = self.apply(cmd)
                self.assertFalse(r["ok"])
                self.assertEqual(ap.unapplied, {"polling_rate": 1000})

    def test_success(self):
        ap, r = self.apply(f"{Path(sys.executable).as_posix()} -c exit({{rate}}-1000)")
        self.assertTrue(r["ok"], r["error"])
        self.assertEqual(ap.unapplied, {})


class FingerprintTest(unittest.TestCase):
    def test_changes_with_code_only(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "a.py").write_bytes(b"x = 1\n")
            one = diag_export.fingerprint(p)
            (p / "config.toml").write_text("y", encoding="utf-8")
            (p / "a.py").write_bytes(b"x = 1\r\n")
            self.assertEqual(diag_export.fingerprint(p), one, "配置和换行符不影响")
            (p / "a.py").write_bytes(b"x = 2\n")
            self.assertNotEqual(diag_export.fingerprint(p), one)

    def test_in_export(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "x.zip"
            diag_export.build(dest, Path(d), Path(d) / "config.toml", app="Presto", version="3.6", words=[])
            with zipfile.ZipFile(dest) as z:
                self.assertIn(f"程序指纹：{diag_export.fingerprint()}", z.read("说明.txt").decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
