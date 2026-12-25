"""设备能力表：加一把新键盘 / 一台新耳机 / 一种新鼠标，不用改场景层和界面。演示数据，不访问硬件。"""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import device_caps as caps  # noqa: E402
import scene_switcher as core  # noqa: E402

FAKE = caps.KeyboardProfile("fake75_profile", "fake75", "fake75_module", "测试 75 HE", "测试75", 3,
                            demo={"current": 0, "names": ["打字", "游戏", ""]})


class FakeModule(types.ModuleType):
    def __init__(self, cur=0, error=None):
        super().__init__("fake75_module")
        self.cur, self.error, self.written = cur, error, []

    def read_profiles(self):
        if self.error:
            raise RuntimeError(self.error)
        return {"current": self.cur, "names": ["打字", "游戏", ""]}

    def set_profile(self, n):
        if self.error:
            raise RuntimeError(self.error)
        self.written.append(n)
        self.cur = n


class TableTest(unittest.TestCase):
    def test_keys_and_cards_are_unique_and_old_names_kept(self):
        keys = caps.profile_keys()
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len({p.card for p in caps.PROFILES}), len(caps.PROFILES))
        # 字段名在用户的 config.toml 里，发布后不能改
        self.assertEqual(keys[:3], ("keyboard_profile", "rakka_profile", "pad_profile"))
        self.assertTrue(set(keys) <= set(core.SETTING_KEYS))

    def test_modules_are_packed(self):
        build = (ROOT / "packaging" / "build.sh").read_text(encoding="utf-8")
        for m in {"device_caps", *(p.module for p in caps.PROFILES), *(n.module for n in caps.NOISE)}:
            self.assertIn(f'"$SRC/{m}.py"', build, "新模块要加进打包清单")


class NewKeyboardCoreTest(unittest.TestCase):
    def setUp(self):
        self.mod = FakeModule()
        for p in (patch.object(caps, "PROFILES", caps.PROFILES + [FAKE]),
                  patch.object(core, "SETTING_KEYS", (*core.SETTING_KEYS, FAKE.key)),
                  patch.dict(sys.modules, {"fake75_module": self.mod})):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = core.parse_config({"default": {}, "scene": [{"name": "游戏", "processes": ["g.exe"], FAKE.key: 2}]})
        self.ap = core.Applier(self.cfg, dry_run=True)
        self.ap.dry_run = False
        self.ap.baseline[FAKE.key] = self.ap.current[FAKE.key] = 1

    def test_validated_applied_and_restored(self):
        for bad in (0, 4, True, "1"):
            with self.subTest(bad), self.assertRaises(ValueError):
                core.parse_config({"default": {FAKE.key: bad}})
        self.ap.apply(self.cfg.scenes[0])
        self.ap.apply(self.cfg.default)
        self.assertEqual(self.mod.written, [1, 0], "进场景切第 2 套，离开切回原来的第 1 套（模块里从 0 数）")

    def test_absent_is_skipped_and_other_errors_fail(self):
        self.mod.error = "未找到测试键盘"
        self.assertEqual(self.ap.apply(self.cfg.scenes[0]), [])
        self.assertEqual(self.ap.last_skipped[0]["key"], FAKE.key)
        self.mod.error = "写入超时"
        self.assertFalse(self.ap.apply(self.cfg.scenes[0])[0]["ok"])

    def test_baseline_reads_current(self):
        self.mod.cur = 2
        self.assertEqual(self.ap._read_profile(FAKE), 3)
        self.mod.error = "坏了"
        self.assertIsNone(self.ap._read_profile(FAKE))


class NoiseTest(unittest.TestCase):
    def headset(self, name, connected=True, mode="off", modes=caps.NOISE_MODES):
        m = types.ModuleType(name)
        m.mode, m.connected = mode, connected
        m.read_status = lambda: {"connected": m.connected, "noise_mode": m.mode}

        def set_mode(v):
            if not m.connected:
                raise RuntimeError("耳机未连接")
            m.mode = v
        m.set_noise_mode = set_mode
        patch.dict(sys.modules, {name: m}).start()
        return m, caps.NoiseBackend(name, name, modes)

    def setUp(self):
        self.addCleanup(patch.stopall)

    def test_only_the_connected_headset_is_used(self):
        a, ba = self.headset("hs_a", connected=False)
        b, bb = self.headset("hs_b", mode="transparency")
        patch.object(caps, "NOISE", [ba, bb]).start()
        self.assertEqual(caps.read_noise(), "transparency")
        caps.write_noise("anc")
        self.assertEqual((a.mode, b.mode), ("off", "anc"))
        b.connected = False
        self.assertIsNone(caps.read_noise())
        with self.assertRaises(caps.Absent):
            caps.write_noise("off")

    def test_unsupported_mode_is_an_error(self):
        _, b = self.headset("hs_c", modes=("off", "anc"))
        patch.object(caps, "NOISE", [b]).start()
        with self.assertRaises(caps.DeviceError):
            caps.write_noise("transparency")


class NewMouseTest(unittest.TestCase):
    def test_new_backend_gets_rate_and_dpi_and_absent_ones_do_not_matter(self):
        class Mice(caps.MouseBackend):
            name = label = "新鼠标"
            rate, dpi = None, None

            def set_polling(self, hz):
                self.rate = hz
                return 1, 0

            def set_dpi(self, dpi):
                self.dpi = dpi
                return [{"key": "n1", "stage": 0, "old": 800, "new": dpi}]

            def read_all(self):
                return [{"key": "n1"}]

        class Gone(caps.MouseBackend):
            name = label = "没插的"

            def set_polling(self, hz):
                raise caps.Absent("未找到它")

            def set_dpi(self, dpi):
                return []

            def read_all(self):
                raise RuntimeError("未找到它")
        m = Mice()
        cfg = core.parse_config({"default": {}, "polling": {"backend": "pulsar_x2cl", "supported_rates": [1000]}})
        ap = core.Applier(cfg, dry_run=True)
        with patch.object(caps, "MICE", [Gone(), m]), patch.object(ap, "_set_generic_polling"):
            ap._set_polling(1000)
            ap._set_dpi(1600)
            devices, errors = caps.read_mice()
        self.assertEqual((m.rate, m.dpi, devices), (1000, 1600, [{"key": "n1"}]))
        self.assertEqual([n for n, _ in errors], ["没插的"])


class NewKeyboardUiTest(unittest.TestCase):
    """只在能力表里加一项，界面各处就要有它。"""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.patches = [patch.object(caps, "PROFILES", caps.PROFILES + [FAKE]),
                       patch.object(core, "SETTING_KEYS", (*core.SETTING_KEYS, FAKE.key)),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求"))]
        for p in cls.patches:
            p.start()
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(tempfile.mkdtemp(prefix="presto-caps-")) / "data")
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.present()
        cls.w.ctl.read_kb(FAKE.card)
        QTest.qWait(1200)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in cls.patches:
            p.stop()

    def test_everywhere(self):
        w, sp = self.w, self.w.scenes
        card = w.devices.kb_cards[FAKE.card]
        self.assertEqual(card.names(), ["打字", "游戏", ""])
        self.assertIn(FAKE.card, {s["key"] for s in w.devices.specs()}, "设备瓦片")
        row = sp.prof[FAKE.key]
        self.assertEqual(row.box.itemText(2), "配置 2 · 游戏", "全部设置里的下拉框")
        self.assertIn(FAKE.key, {x["field"] for x in sp.wall_specs()}, "场景面板的格子")
        names = w.home._names()
        self.assertIn("测试75 · 配置 2 游戏", self.ui.describe_settings({FAKE.key: 2}, names))
        self.assertIn("测试75 游戏", self.ui.scene_tags({FAKE.key: 2}, names))
        self.assertEqual(w.home.TILE_OF[FAKE.key], FAKE.card)

    def test_edit_saves_the_field(self):
        sp = self.w.scenes
        sp.load(1)
        sp.prof[FAKE.key].box.setCurrentIndex(2)
        self.assertEqual(sp.scene(1)[FAKE.key], 2)
        sp.prof[FAKE.key].box.setCurrentIndex(0)
        self.assertNotIn(FAKE.key, sp.scene(1))

    def test_detail_page_opens_without_official_image_source(self):
        self.w.devices.open_detail(FAKE.card)
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
