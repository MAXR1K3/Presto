"""Sonar 游戏配置自动匹配：进程名别名 / 后缀、单词边界、标题晚出来时补切、GG 晚启动时补记原来的配置。"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scene_switcher as core  # noqa: E402

CONFIGS = [{"id": i, "name": n, "vad": "game"} for i, n in [
    ("val", "Valorant Pro Preset"), ("cs2", "CS2 Pro Preset"), ("arc", "ARC Raiders"), ("pubg", "PUBG: BATTLEGROUNDS"),
    ("df", "Delta Force"), ("ow", "Overwatch"), ("apex", "Apex Legends"), ("f1", "F1 by Mercedes-AMG Petronas Esports Team"),
    ("mc", "Minecraft"), ("raft", "Raft"), ("hk", "Hollow Knight"), ("flat", "Flat"), ("def", "Default")]] + [
    {"id": "chat", "name": "Valorant Comms", "vad": "chatRender"}]


def m(title="", exe=""):
    return core.match_sonar_config(CONFIGS, title, exe)


class MatchTest(unittest.TestCase):
    def test_exe_only(self):
        """游戏刚启动、窗口标题还是空的：只靠进程名也要配上。"""
        for exe, want in [("VALORANT-Win64-Shipping.exe", "val"), ("cs2.exe", "cs2"), ("PioneerGame.exe", "arc"),
                          ("TslGame.exe", "pubg"), ("DeltaForceClient-Win64-Shipping.exe", "df"),
                          ("Overwatch.exe", "ow"), ("r5apex.exe", "apex")]:
            self.assertEqual(m(exe=exe), want, exe)

    def test_title(self):
        self.assertEqual(m("VALORANT  ", "x.exe"), "val")
        self.assertEqual(m("Overwatch 2"), "ow", "配置名整段出现在标题里")
        self.assertEqual(m("Minecraft 1.21", "javaw.exe"), "mc")

    def test_no_false_positives(self):
        """按单词边界比：steam 不会配到「…Esports Team」，Minecraft 不会配到「Raft」。"""
        self.assertIsNone(m("Steam", "steam.exe"))
        self.assertNotEqual(m("Minecraft"), "raft")
        for exe in ("explorer.exe", "chrome.exe", "RiotClientServices.exe", "javaw.exe"):
            self.assertIsNone(m(exe=exe), exe)
        self.assertIsNone(m("Flat"), "通用预设不算")
        self.assertNotEqual(m("Valorant"), "chat", "只看游戏通道")

    def test_exe_game_key(self):
        self.assertEqual(core.exe_game_key("VALORANT-Win64-Shipping.exe"), "valorant")
        self.assertEqual(core.exe_game_key("DeltaForceClient-Win64-Shipping.exe"), "deltaforce")
        self.assertEqual(core.exe_game_key("PioneerGame.exe"), "arcraiders")


def cfg_auto():
    return core.parse_config({"default": {}, "scene": [
        {"name": "游戏", "processes": ["mygame.exe", "valorant-win64-shipping.exe"], "sonar_auto_match": True}]})


class LateTitleTest(unittest.TestCase):
    """同一个进程，窗口标题晚出来才配得上 Sonar：要能补切（以前只按进程名区分状态，标题变了不会再试）。"""

    def test_switches_again_when_title_appears(self):
        cfg = cfg_auto()
        cfg.poll_interval, cfg.stable_ticks = 0.01, 1
        ap = core.Applier(cfg, dry_run=True)
        ap.demo_sonar_configs = CONFIGS
        seq = [("mygame.exe", "", 1)] * 5 + [("mygame.exe", "Hollow Knight", 1)] * 200
        it = iter(seq)
        switches, done = [], threading.Event()

        def on_switch(scene, exe, title, results):
            switches.append((scene.name, title, [r["new"] for r in results if r["key"] == "sonar_configs"]))
            if any(r["key"] == "sonar_configs" for r in results):
                done.set()
        mon = core.Monitor(cfg, ap, on_switch=on_switch, foreground_fn=lambda: next(it, seq[-1]))
        mon.start()
        done.wait(3)
        mon.stop()
        mon.join(1)
        self.assertIn(("游戏", "", []), switches, "标题还是空的时候先切到场景，没有 Sonar 配置")
        self.assertEqual(switches[-1], ("游戏", "Hollow Knight", [{"game": "hk"}]), "标题出来后补切 Sonar")


class SyncRealSonarTest(unittest.TestCase):
    def make(self):
        cfg = cfg_auto()
        ap = core.Applier(cfg, dry_run=True)
        ap.demo_sonar_configs = CONFIGS
        ap.dry_run = False
        ap.baseline.pop("sonar_configs", None)  # Presto 开机自启时 GG 还没开：没记下原来的配置
        ap.current.pop("sonar_configs", None)
        return cfg, ap

    def run_apply(self, ap, scene, exe, real):
        written = []

        def fake_set(k, v):
            written.append((k, v))
            if k == "sonar_configs":
                real.update(v)
        with patch.object(ap, "_set", fake_set), patch.object(ap, "_read_sonar", lambda vads: {v: real[v] for v in vads}), \
                patch.object(ap, "_sonar_match", lambda t, e: core.match_sonar_config(CONFIGS, t, e)):
            ap.apply(scene, exe, "")
        return [v for k, v in written if k == "sonar_configs"]

    def test_late_gg_baseline_and_restore(self):
        cfg, ap = self.make()
        real = {"game": "arc"}
        self.assertEqual(self.run_apply(ap, cfg.scenes[0], "valorant-win64-shipping.exe", real), [{"game": "val"}])
        self.assertEqual(ap.baseline["sonar_configs"], {"game": "arc"}, "第一次用到时补记原来的配置")
        self.assertEqual(self.run_apply(ap, cfg.default, "explorer.exe", real), [{"game": "arc"}], "离开游戏恢复")

    def test_manual_change_in_gg_does_not_block(self):
        """用户在 GG 里手动换过配置：再进游戏要重新切，不能因为「上次切过」就跳过。"""
        cfg, ap = self.make()
        real = {"game": "arc"}
        self.run_apply(ap, cfg.scenes[0], "valorant-win64-shipping.exe", real)
        real["game"] = "cs2"  # 在 GG 里手动换了
        self.assertEqual(self.run_apply(ap, cfg.scenes[0], "valorant-win64-shipping.exe", real), [{"game": "val"}])


class MatchMemoTest(unittest.TestCase):
    def test_cached_and_retries_misses_later(self):
        ap = core.Applier(cfg_auto(), dry_run=True)
        ap.dry_run = False
        calls = []
        import sonar
        with patch.object(sonar, "list_configs", lambda force=False: calls.append(force) or CONFIGS):
            self.assertEqual(ap._sonar_match("", "pioneergame.exe"), "arc")
            ap._sonar_match("", "pioneergame.exe")
            self.assertEqual(len(calls), 1, "匹配结果有缓存，每次轮询不重复拉配置")
            ap._sonar_match("", "newgame.exe")
            ap._sonar_match("", "newgame.exe")
            self.assertEqual(len(calls), 2, "没匹配到的程序不会每次都重拉")
            with patch.object(time, "monotonic", lambda: 10 ** 9):
                ap._sonar_match("", "newgame.exe")
            self.assertEqual(calls[-1], True, "过了重试时间：强制重新拉配置列表（可能刚在 GG 里新建）")


if __name__ == "__main__":
    unittest.main()
