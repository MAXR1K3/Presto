"""鼠标 DPI：Pulsar 编码 / 读写、龙鳞（Omni）读写、场景应用与恢复。硬件全部模拟。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pulsar_x2cl as P  # noqa: E402
import rog_mouse as R  # noqa: E402
import scene_switcher as core  # noqa: E402
import razer_hid  # noqa: E402

_NO_RAZER = patch.object(razer_hid, "_native_groups", return_value=[])  # 测试绝不碰真雷蛇鼠标


def setUpModule():
    _NO_RAZER.start()


def tearDownModule():
    _NO_RAZER.stop()


# ---------------- Pulsar ----------------
class FakePulsar(P.PulsarX2CL):
    """内存模拟：出厂档位表（pulsar-mouse-linux 里的真机转储），当前第 3 档（1600）。"""

    def __init__(self):
        super().__init__()
        self.pid = P.PID_DONGLE_8K
        self.mem = bytearray(0x40)
        self.mem[0x04:0x06] = bytes([0x02, 0x53])
        table = bytes.fromhex("27 27 00 07 4f 4f 00 b7 9f 9f 00 17 3f 3f 44 93 7f 7f 88 cf 37 37 22 c5")
        self.mem[0x0C:0x0C + len(table)] = table
        self.sent: list[bytes] = []

    def _command(self, pkt: bytes) -> bytes:
        self.sent.append(pkt)
        addr, n = pkt[3] << 8 | pkt[4], pkt[5]
        r = bytearray(17)
        r[0], r[1], r[3], r[4], r[5] = 0x08, pkt[1], pkt[3], pkt[4], n
        if pkt[1] == P.CMD_MEM_SET:
            self.mem[addr:addr + n] = pkt[6:6 + n]
        elif pkt[1] == P.CMD_MEM_GET:
            r[6:6 + n] = self.mem[addr:addr + n]
        return bytes(r)


class PulsarDpiTest(unittest.TestCase):
    SAMPLES = {"272700": 400, "4f4f00": 800, "9f9f00": 1600, "3f3f44": 3200, "e7e7cc": 10000,
               "373722": 12800, "373766": 25600, "777733": 32000}

    def test_encoding_matches_hardware_samples(self):
        for raw, dpi in self.SAMPLES.items():
            self.assertEqual(P.decode_dpi(bytes.fromhex(raw)), dpi)
            self.assertEqual(P.encode_dpi(dpi).hex(), raw)
        self.assertEqual(P.stage_record(800).hex(" "), "4f 4f 00 b7")

    def test_snap(self):
        self.assertEqual(P.snap_dpi(1234), 1230)
        self.assertEqual(P.snap_dpi(12345), 12350)
        self.assertEqual(P.snap_dpi(31234), 31200)
        self.assertEqual(P.snap_dpi(99999), 32000)

    def test_read_and_set_active_stage(self):
        m = FakePulsar()
        self.assertEqual(m.get_dpi(), (2, 1600))
        self.assertEqual(m.set_dpi(800), (1600, 800))
        writes = [p for p in m.sent if p[1] == P.CMD_MEM_SET]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][3:10].hex(" "), "00 14 04 4f 4f 00 b7", "只写第 3 档的 4 字节记录")
        self.assertEqual(m.mem[0x04], 0x02, "不切档")
        self.assertEqual(m.mem[0x0C:0x10].hex(), "27270007", "别的档不动")
        m.sent.clear()
        m.set_dpi(800)
        self.assertFalse(any(p[1] == P.CMD_MEM_SET for p in m.sent), "相同不写")

    def test_restore_writes_the_same_stage(self):
        m = FakePulsar()
        m.set_dpi(800)
        m.mem[0x04:0x06] = bytes([0x00, 0x55])  # 用户按 DPI 键换到第 1 档
        self.assertEqual(m.set_dpi(1600, stage=2), (800, 1600))
        self.assertEqual(P.decode_dpi(m.mem[0x14:0x17]), 1600)
        self.assertEqual(P.decode_dpi(m.mem[0x0C:0x0F]), 400, "当前档（第 1 档）不动")

    def test_wired_not_written(self):
        m = FakePulsar()
        m.pid = P.PID_WIRED[0]
        with self.assertRaises(P.PulsarError):
            m.set_dpi(800)


# ---------------- 龙鳞（Omni）----------------
def pad(*b):
    return bytes(b).ljust(64, b"\x00")


class FakeOmniMouse:
    """龙鳞：4 档 400 / 800 / 1600 / 3200，当前第 2 档（从 1 数），每档一种颜色。"""

    def __init__(self, active=2):
        self.dpis = [400, 800, 1600, 3200]
        self.colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
        self.active = active
        self.sent, self.queue = [], []

    def open(self):
        return self

    def close(self):
        pass

    def write(self, data):
        d = bytes(data)
        self.sent.append(d)
        if d.startswith(R.OMNI_PROFILE):
            r = bytearray(pad(0x03, 0x12, 0x00, 0x00))
            r[12] = self.active
        elif d.startswith(R.OMNI_DPI):
            r = bytearray(pad(0x03, 0x12, 0x04, 0x02))
            for i, v in enumerate(self.dpis):
                e = (v - 50) // 50
                r[5 + i * 4:9 + i * 4] = bytes([e & 0xFF, e >> 8, e & 0xFF, e >> 8])
        elif d.startswith(R.OMNI_DPI_COLORS):
            r = bytearray(pad(0x03, 0x12, 0x04, 0x03))
            for i, c in enumerate(self.colors):
                r[5 + i * 3:8 + i * 3] = bytes(c)
        elif d[1:3] == b"\x51\x31":
            slot = d[3]
            self.dpis[slot] = (d[5] | d[6] << 8) * 50 + 50
            self.colors[slot] = tuple(d[7:10])
            r = pad(0x03, 0x51, 0x31)
        else:
            return
        self.queue.append(bytes(r))

    def read(self, size, timeout_ms=None):
        return self.queue.pop(0) if self.queue else None


class OmniDpiTest(unittest.TestCase):
    def test_read(self):
        self.assertEqual(R.OmniWriter(FakeOmniMouse()).get_dpi(), (1, 800))

    def test_set_keeps_color_and_stage(self):
        dev = FakeOmniMouse()
        self.assertEqual(R.OmniWriter(dev).set_dpi(1234), (800, 1250), "步进 50")
        w = [p for p in dev.sent if p[1:3] == b"\x51\x31"]
        self.assertEqual(w, [pad(0x03, 0x51, 0x31, 0x01, 0x00, 24, 0, 0, 255, 0)], "第 2 档、颜色原样写回")
        self.assertEqual((dev.active, dev.dpis), (2, [400, 1250, 1600, 3200]))
        self.assertFalse(any(p[1:3] == b"\x50\x03" for p in dev.sent), "不发保存")

    def test_limits(self):
        self.assertEqual(R.omni_snap_dpi(30), 100)
        self.assertEqual(R.omni_snap_dpi(50000), 42000)


# ---------------- 场景：应用 / 恢复 ----------------
class ApplierDpiTest(unittest.TestCase):
    def make(self):
        a = core.Applier.__new__(core.Applier)
        a.dry_run = False
        a.dpi_original = {}
        a.last_dpi = None
        return a

    def test_apply_records_original_then_restores(self):
        a = self.make()
        pulsar = [{"key": "5406-a", "stage": 2, "old": 1600, "new": 800}]
        rog = [{"key": "1ace-S", "stage": 1, "old": 800, "new": 800}]
        with patch.object(P, "set_dpi_all", return_value=pulsar) as p1, patch.object(R, "set_dpi_omni", return_value=rog):
            a._set_dpi(800)
        self.assertEqual(p1.call_args[0][0], 800)
        self.assertEqual(a.dpi_original, {"5406-a": (2, 1600)}, "没变的不用恢复")
        self.assertEqual(a.last_dpi, (1600, 800))
        back = [{"key": "5406-a", "stage": 2, "old": 800, "new": 1600}]
        with patch.object(P, "set_dpi_all", return_value=back) as p1, patch.object(R, "set_dpi_omni", return_value=[]) as p2:
            a._set_dpi(core.DPI_ORIGINAL)
        self.assertEqual(p1.call_args[0][0], {"5406-a": (2, 1600)})
        self.assertEqual(p2.call_args[0][0], {"5406-a": (2, 1600)})
        self.assertEqual(a.dpi_original, {})

    def test_nothing_plugged_is_skipped(self):
        a = self.make()
        with patch.object(P, "set_dpi_all", return_value=[]), patch.object(R, "set_dpi_omni", return_value=[]):
            with self.assertRaises(core.Skipped):
                a._set_dpi(800)

    def test_asleep_is_skipped(self):
        a = self.make()
        with patch.object(P, "set_dpi_all", return_value=[{"key": "x", "offline": True}]), \
             patch.object(R, "set_dpi_omni", return_value=[]):
            with self.assertRaises(core.Skipped):
                a._set_dpi(800)

    def test_error_only_fails(self):
        a = self.make()
        with patch.object(P, "set_dpi_all", return_value=[{"key": "x", "error": "读回不符"}]), \
             patch.object(R, "set_dpi_omni", side_effect=R.RogError("没回复")):
            with self.assertRaises(OSError):
                a._set_dpi(800)

    def test_scene_without_dpi_restores(self):
        """场景 A 设了 DPI、切到没设 DPI 的场景 B：写回原值，current 里不留 dpi。"""
        cfg = core.parse_config({"default": {}, "scene": [{"name": "A", "processes": ["a.exe"], "dpi": 800},
                                                          {"name": "B", "processes": ["b.exe"]}]})
        a = core.Applier.__new__(core.Applier)
        a.cfg, a.dry_run, a.baseline, a.current, a.polling_cap = cfg, False, {}, {}, None
        a.dpi_original, a.last_dpi, a.polling_pending = {}, None, None
        calls = []

        def fake(key, value):
            calls.append((key, value))

        with patch.object(a, "_set", side_effect=fake), patch.object(a, "_sync_sonar"):
            a.apply(cfg.scenes[0], "a.exe")
            a.apply(cfg.scenes[1], "b.exe")
            a.apply(cfg.scenes[1], "b.exe")
        self.assertEqual(calls, [("dpi", 800), ("dpi", core.DPI_ORIGINAL)])
        self.assertNotIn("dpi", a.current)

    def test_originals_survive_restart(self):
        """暂停时鼠标在休眠、写不回：原值存进文件，下次启动的 Applier 读出来，切到不设 DPI 的场景时写回，写回后删文件。"""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "pending_restore.json"
            with patch.object(core, "RESTORE_FILE", f):
                a = self.make()
                with patch.object(P, "set_dpi_all", return_value=[{"key": "5406-a", "stage": 2, "old": 1600, "new": 800}]), \
                     patch.object(R, "set_dpi_omni", return_value=[]):
                    a._set_dpi(800)
                self.assertTrue(f.exists())
                with patch.object(P, "set_dpi_all", return_value=[{"key": "5406-a", "offline": True}]), \
                     patch.object(R, "set_dpi_omni", return_value=[]):
                    with self.assertRaises(core.Skipped):
                        a._set_dpi(core.DPI_ORIGINAL)   # 暂停时鼠标在休眠
                self.assertTrue(f.exists(), "没写回：原值还在文件里")

                cfg = core.parse_config({"default": {}, "scene": []})
                b = core.Applier.__new__(core.Applier)
                b.cfg, b.dry_run, b.baseline, b.current, b.polling_cap = cfg, False, {}, {}, None
                b.last_dpi, b.polling_pending = None, None
                b._load_restore()
                self.assertEqual(b.dpi_original, {"5406-a": (2, 1600)})
                back = [{"key": "5406-a", "stage": 2, "old": 800, "new": 1600}]
                with patch.object(P, "set_dpi_all", return_value=back) as p1, \
                     patch.object(R, "set_dpi_omni", return_value=[]), patch.object(b, "_sync_sonar"):
                    b.apply(cfg.default)
                self.assertEqual(p1.call_args[0][0], {"5406-a": (2, 1600)})
                self.assertEqual(b.dpi_original, {})
                self.assertFalse(f.exists(), "都写回了：删掉文件")
                self.assertNotIn("dpi", b.current)

    def test_restore_with_mouse_gone_keeps_original(self):
        a = self.make()
        a.dpi_original = {"1ace-S": (1, 800)}
        with patch.object(P, "set_dpi_all", return_value=[]), patch.object(R, "set_dpi_omni", return_value=[]):
            a._set_dpi(core.DPI_ORIGINAL)  # 鼠标不在：不报错，原值留着
        self.assertEqual(a.dpi_original, {"1ace-S": (1, 800)})

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            core.parse_config({"default": {"dpi": 50}, "scene": []})
        self.assertEqual(core.parse_config({"default": {"dpi": 1600}, "scene": []}).default.settings["dpi"], 1600)


if __name__ == "__main__":
    unittest.main()
