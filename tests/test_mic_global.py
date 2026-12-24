"""全局麦克风设置：存在「默认」场景里、所有场景继承、场景可单独覆盖；退出后保留全局值；设备页改了立即生效。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scene_switcher as core  # noqa: E402

ORIGINAL = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0, "key_repeat_speed": 31}


class CoreTest(unittest.TestCase):
    def cfg(self, default_mic: dict, scene_mic: dict):
        return core.parse_config({"default": {"polling_rate": 1000, **default_mic},
                                  "scene": [{"name": "唱歌", "processes": ["k.exe"], **scene_mic},
                                            {"name": "开黑", "processes": ["v.exe"]}]})

    def test_scenes_inherit_global_and_override(self):
        cfg = self.cfg({"mic_denoiser": True, "mic_compressor": "light"}, {"mic_denoiser": False})
        self.assertEqual(cfg.scenes[0].settings["mic_denoiser"], False, "场景单独设置覆盖全局")
        self.assertEqual(cfg.scenes[0].settings["mic_compressor"], "light", "没单独设置的跟随全局")
        self.assertEqual(cfg.scenes[1].settings["mic_denoiser"], True)

    def test_leaving_override_scene_returns_to_global(self):
        cfg = self.cfg({"mic_denoiser": True}, {"mic_denoiser": False})
        ap = core.Applier(cfg, dry_run=True)
        ap.apply(cfg.default, "explorer.exe")
        self.assertEqual(ap.current["mic_denoiser"], True)
        ap.apply(cfg.scenes[0], "k.exe")
        self.assertEqual(ap.current["mic_denoiser"], False)
        ap.apply(cfg.scenes[1], "v.exe")
        self.assertEqual(ap.current["mic_denoiser"], True, "回到全局")

    def test_exit_keeps_global_restores_rest(self):
        cfg = self.cfg({"mic_denoiser": True}, {"mic_denoiser": False, "mic_high_pass": 150})
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        ap.original = dict(ORIGINAL)
        ap.baseline.update(mic_denoiser=False, mic_high_pass=75)   # 启动时麦克风的状态
        ap.current.update(mic_denoiser=False, mic_high_pass=150)   # 正在唱歌场景
        written = []
        with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", lambda r: None), \
                patch.object(ap, "_set", lambda k, v: written.append((k, v))):
            ap.restore()
        mic = dict(w for w in written if w[0].startswith("mic_"))
        self.assertEqual(mic["mic_denoiser"], True, "全局设置是用户选的：退出后保留全局值，不退回启动时的状态")
        self.assertEqual(mic["mic_high_pass"], 75, "没设全局的项照旧恢复成启动时的状态")

    def test_new_items_validate_and_convert(self):
        ok = {"mic_playback": 90, "mic_tone": -30, "mic_popper": False, "mic_reverb_type": "hall",
              "mic_reverb_intensity": 40, "mic_reverb_output": True, "mic_reverb_monitor": False}
        st = self.cfg(ok, {}).scenes[0].settings
        self.assertEqual({k: st[k] for k in ok}, ok)
        for k, bad in (("mic_playback", 101), ("mic_tone", 15), ("mic_tone", 110), ("mic_popper", 1),
                       ("mic_reverb_type", "room"), ("mic_reverb_intensity", -1), ("mic_reverb_output", "on")):
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.cfg({k: bad}, {})
        K = core.MIC_KEYS
        self.assertEqual((K["mic_reverb_type"][1]("studio"), K["mic_reverb_type"][2](1)), (2, "hall"))
        self.assertEqual((K["mic_tone"][1](-30), K["mic_popper"][1](True)), (-30, 1))

    def test_write_order(self):
        self.assertEqual(core.mic_write_order({"mic_compressor": "heavy", "mic_auto_level": False, "mic_gain": 20}),
                         ["mic_auto_level", "mic_gain", "mic_compressor"])
        self.assertEqual(core.mic_write_order({"mic_auto_level": True, "mic_limiter": True, "mic_gain": 20,
                                               "mic_denoiser": True}),
                         ["mic_limiter", "mic_denoiser", "mic_auto_level"], "自动电平最后开，增益不写")

    def test_apply_now_stops_when_unplugged(self):
        calls = []

        def fake(k, v):
            calls.append(k)
            raise core.Skipped("未找到 Shure MV7+")
        with patch.object(core, "write_mic", fake):
            res = core.apply_mic_settings({"mic_denoiser": True, "mic_high_pass": 75})
        self.assertEqual(len(calls), 1, "没插就不再挨个试")
        self.assertTrue(res[0].get("skipped"))


class DevicePageGlobalTest(unittest.TestCase):
    """设备页 MV7+ 改全局设置：写进默认场景、场景页显示「跟随全局」、暂停时直接写进麦克风。"""

    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-mic-global-tests/data')
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.ui.apply_font('Microsoft YaHei UI')
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        from PySide6.QtCore import Qt
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.ctl.scan_devices()
        QTest.qWait(800)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(300)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def show_mic(self):
        self.w.devices.open_detail("mic")
        self.w.switchTo(self.w.devices)
        self.QTest.qWait(300)

    def badges(self, row):
        return [b.text for b in row.findChildren(self.ui.Badge) if b.isVisible()]

    def test_edit_global_flows_everywhere(self):
        w, mc = self.w, self.w.devices.mic_card
        writes = []
        with patch.object(w.ctl, "apply_mic_now", lambda vals: writes.append(dict(vals))):
            mc.micc.combos["mic_denoiser"][0].setCurrentIndex(1)  # 降噪：开
            self.QTest.qWait(900)  # 自动保存
        self.assertIs(w.raw["default"].get("mic_denoiser"), True, "存进默认场景")
        saved = json.loads(json.dumps(core.parse_config(w.raw).scenes[0].settings))
        self.assertIs(saved.get("mic_denoiser"), True, "其他场景继承")
        self.assertIn({"mic_denoiser": True}, writes, "暂停时直接写进麦克风")
        self.show_mic()
        self.assertIn("全局", self.badges(mc.micc.combos["mic_denoiser"][2]))
        sp = w.scenes
        w.switchTo(sp)
        sp.show_all()
        self.addCleanup(sp.show_brief)
        sp.list.setCurrentRow(1)
        self.QTest.qWait(200)
        self.assertIn("跟随全局", self.badges(sp.mic_x.badges), "麦克风组收起时的摘要")
        sp.mic_x.set_expanded(True)  # 展开看逐项
        self.QTest.qWait(200)
        self.assertTrue(any(t.startswith("全局 · ") for t in self.badges(sp.mic_combos["mic_denoiser"][2])))
        self.assertEqual(sp.mic_combos["mic_denoiser"][0].itemText(0), "跟随全局")
        sp.list.setCurrentRow(0)
        self.QTest.qWait(200)
        self.assertEqual(sp.mic_combos["mic_denoiser"][0].currentIndex(), 1, "默认场景里看到同一个值")
        self.assertIn("全局", sp.mic_h.text())
        # 改回「不修改」：全局里去掉，不写麦克风
        writes.clear()
        with patch.object(w.ctl, "apply_mic_now", lambda vals: writes.append(dict(vals))):
            mc.micc.combos["mic_denoiser"][0].setCurrentIndex(0)
            self.QTest.qWait(900)
        self.assertNotIn("mic_denoiser", w.raw["default"])
        self.assertEqual(writes, [], "不修改：什么都不写")

    def test_reverb_and_new_items(self):
        """混响「加在哪里」一个下拉写两项；类型选了才显示强度；电脑声音 / 音色 / 防喷存进全局。"""
        w, mc = self.w, self.w.devices.mic_card
        m = mc.micc
        with patch.object(w.ctl, "apply_mic_now", lambda vals: None):
            m.rv_where.setCurrentIndex(3)  # 耳机监听
            m.rv_type.setCurrentIndex(1)   # Studio
            m.sliders["mic_tone"][3].setChecked(True)
            m.sliders["mic_tone"][1].setValue(2)
            m.sliders["mic_playback"][3].setChecked(True)
            m.combos["mic_popper"][0].setCurrentIndex(1)
            self.QTest.qWait(900)
        d = w.raw["default"]
        self.assertEqual((d.get("mic_reverb_output"), d.get("mic_reverb_monitor")), (False, True))
        self.assertEqual((d.get("mic_reverb_type"), d.get("mic_tone"), d.get("mic_popper")), ("studio", 20, True))
        self.assertIn("mic_reverb_intensity", d)
        self.assertEqual(d.get("mic_playback"), 100)
        core.parse_config(w.raw)  # 存的值都能通过校验
        self.show_mic()
        self.assertFalse(m.rv_amt.isHidden())
        self.assertIn("全局", self.badges(m.b_where))
        with patch.object(w.ctl, "apply_mic_now", lambda vals: None):
            m.rv_where.setCurrentIndex(0)
            m.rv_type.setCurrentIndex(0)
            for k in ("mic_tone", "mic_playback"):
                m.sliders[k][3].setChecked(False)
            m.combos["mic_popper"][0].setCurrentIndex(0)
            self.QTest.qWait(900)
        self.assertFalse([k for k in d if k in ("mic_reverb_output", "mic_reverb_monitor", "mic_reverb_type",
                                                "mic_reverb_intensity", "mic_tone", "mic_playback", "mic_popper")])
        self.assertTrue(m.rv_amt.isHidden(), "没选类型时不显示强度滑块")

    def test_scene_override_count_badge(self):
        w, mc = self.w, self.w.devices.mic_card
        w.raw["scene"][0]["mic_limiter"] = False
        w._sync_mic_global()
        self.show_mic()
        self.assertIn("1 个场景单独设置", self.badges(mc.micc.combos["mic_limiter"][2]))
        w.raw["scene"][0].pop("mic_limiter")
        w._sync_mic_global()


if __name__ == "__main__":
    unittest.main()
