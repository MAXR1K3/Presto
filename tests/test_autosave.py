"""自动保存相关：配置改动后新用到的设备项要补记「原来的状态」，离开场景才能恢复。纯逻辑，不访问硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scene_switcher as core  # noqa: E402


def cfg(**scene):
    return core.parse_config({"default": {"polling_rate": 1000},
                              "scene": [{"name": "游戏", "processes": ["cs2.exe"], **scene}]})


class CaptureBaseline(unittest.TestCase):
    def test_new_key_after_edit_gets_a_baseline(self):
        ap = core.Applier(cfg(), dry_run=True)
        self.assertNotIn("rakka_profile", ap.baseline)
        ap.capture_baseline(cfg(rakka_profile=2))       # 自动保存后：场景里新加了 Rakka 配置
        self.assertEqual(ap.baseline["rakka_profile"], 1)
        self.assertEqual(ap.current["rakka_profile"], 1)  # 设备现在就是它，不需要写

    def test_existing_baseline_is_not_overwritten(self):
        ap = core.Applier(cfg(keyboard_profile=3), dry_run=True)
        ap.baseline["keyboard_profile"] = 4
        ap.capture_baseline(cfg(keyboard_profile=2))
        self.assertEqual(ap.baseline["keyboard_profile"], 4)

    def test_unreadable_device_is_tried_once(self):
        ap = core.Applier(cfg(), dry_run=True)
        ap.dry_run = False
        calls = []
        with patch.object(ap, "_read_keyboard_profile", lambda: calls.append(1)):
            ap.capture_baseline(cfg(keyboard_profile=2))
            ap.capture_baseline(cfg(keyboard_profile=3))
        self.assertEqual(len(calls), 1)               # 键盘没插：不在每次自动保存时反复读
        self.assertNotIn("keyboard_profile", ap.baseline)

    def test_leaving_scene_restores_key_added_while_running(self):
        ap = core.Applier(cfg(), dry_run=True)
        new = cfg(rakka_profile=2)
        ap.capture_baseline(new)
        ap.cfg = new
        self.assertIn({"key": "rakka_profile", "old": 1, "new": 2, "ok": True, "error": None},
                      ap.apply(new.scenes[0], "cs2.exe"))
        self.assertIn({"key": "rakka_profile", "old": 2, "new": 1, "ok": True, "error": None},
                      ap.apply(new.default, "explorer.exe"))


if __name__ == "__main__":
    unittest.main()
