"""手动调的降噪 / 键盘配置不能被抢回去（2026-12-23 用户反馈：调了降噪总被关掉）。
起因：Rakka 没插 → 一直有「没设上的项」→ 每 20 秒补应用一次，补的时候把整个场景重新比对了一遍，连手动改的降噪也写回去。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scene_switcher as core  # noqa: E402


def raw(default_noise=None):
    d = {"polling_rate": 250, "rakka_profile": 1}
    if default_noise:
        d["noise_mode"] = default_noise
    return {"polling": {"backend": "none", "supported_rates": [250, 500, 2000]}, "default": d,
            "scene": [{"name": "瓦", "processes": ["val.exe"], "polling_rate": 2000, "noise_mode": "off"},
                      {"name": "办公", "processes": ["wps.exe"], "polling_rate": 500}]}


class ManualHoldTest(unittest.TestCase):
    def make(self, default_noise=None, baseline="off"):
        self.cfg = core.parse_config(raw(default_noise))
        self.ap = core.Applier(self.cfg, dry_run=True)
        self.ap.baseline["noise_mode"] = self.ap.current["noise_mode"] = baseline
        self.writes = []

        def fake(key, value):
            if key == "rakka_profile":
                raise core.Skipped("未找到 Rakka 60 Atlas")
            self.writes.append((key, value))
        self.ap.current.pop("rakka_profile", None)
        p = patch.object(self.ap, "_set", fake)
        p.start()
        self.addCleanup(p.stop)
        self.mon = core.Monitor(self.cfg, self.ap, foreground_fn=lambda: ("", "", 0))
        self.val, self.office = self.cfg.scenes
        self.go(self.cfg.default)

    def go(self, scene):
        self.mon._switch(scene, "x.exe", "")

    def noise(self):
        got = [v for k, v in self.writes if k == "noise_mode"]
        self.writes.clear()
        return got

    def test_retry_keeps_manual(self):
        for default_noise in (None, "off"):
            with self.subTest(default=default_noise):
                self.make(default_noise)
                self.assertIn("rakka_profile", self.ap.unapplied)
                self.noise()
                self.ap.note_manual("noise_mode", "anc")
                self.mon._retry()
                self.mon._handle_hotplug("x.exe", "")
                self.assertEqual(self.noise(), [])

    def test_retry_only_touches_unapplied(self):
        self.make()
        self.noise()
        self.ap.current["noise_mode"] = "anc"  # 不管是谁改的，补应用都只补没设上的项
        self.mon._retry()
        self.assertEqual(self.noise(), [])

    def test_same_scene_reapply_keeps_manual(self):
        """改配置自动保存、固定当前场景、低电量封顶都会重新应用同一个场景。"""
        for default_noise in (None, "off"):
            with self.subTest(default=default_noise):
                self.make(default_noise)
                self.noise()
                self.ap.note_manual("noise_mode", "anc")
                self.go(core.parse_config(raw(default_noise)).default)
                self.assertEqual(self.noise(), [])

    def test_unset_scene_follows_manual(self):
        """默认 / 办公都没设降噪：换来换去不动它；进出「瓦」后恢复成手动调的，不是启动时的。"""
        self.make()
        self.noise()
        self.ap.note_manual("noise_mode", "anc")
        self.go(self.office)
        self.assertEqual(self.noise(), [])
        self.go(self.val)
        self.assertEqual(self.noise(), ["off"])
        self.go(self.cfg.default)
        self.assertEqual(self.noise(), ["anc"])

    def test_scene_value_wins_after_switch(self):
        """场景自己设了降噪：手动改的只管到切场景为止，离开后仍恢复原来的。"""
        self.make(baseline="transparency")
        self.go(self.val)
        self.noise()
        self.ap.note_manual("noise_mode", "anc")
        self.go(self.cfg.default)
        self.assertEqual(self.noise(), ["transparency"])
        self.go(self.val)
        self.assertEqual(self.noise(), ["off"])

    def test_edit_scene_value_applies(self):
        """手动调过以后，又在场景里改了降噪：按新设置来。"""
        self.make("off")
        self.noise()
        self.ap.note_manual("noise_mode", "anc")
        self.go(core.parse_config(raw("transparency")).default)
        self.assertEqual(self.noise(), ["transparency"])

    def test_remove_scene_value_keeps_manual(self):
        """用户的实际操作：先手动开降噪，再把默认场景里的「关闭」删掉。"""
        self.make("off")
        self.noise()
        self.ap.note_manual("noise_mode", "anc")
        cfg = core.parse_config(raw())
        self.go(cfg.default)
        self.go(cfg.scenes[1])
        self.assertEqual(self.noise(), [])

    def test_manual_cancels_pending(self):
        """耳机刚开机、场景的降噪还没补上时手动调了：不再补。"""
        self.make()
        self.ap.unapplied["noise_mode"] = "off"
        self.noise()
        self.ap.note_manual("noise_mode", "anc")
        self.mon._retry()
        self.assertEqual(self.noise(), [])


if __name__ == "__main__":
    unittest.main()
