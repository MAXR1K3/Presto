"""雷蛇正式支持（Basilisk Mobile）：模拟设备按 2026-12-02 真机读数做（不支持 HyperPolling、回「不支持」后
下一条第一次读到上一条的回复），走读取、轮询率、DPI 写入 / 读回、休眠、场景写入。测试绝不碰真设备。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import razer_hid as rz  # noqa: E402


class FakeBasilisk:
    """只认事务 ID 0x1F；不支持 0x00/0xC0；回「不支持」后下一次 GetFeature 先给一份旧回复。"""

    def __init__(self, dpi=1100, polling=0x08, battery=255, asleep=False):
        self.dpi, self.polling, self.battery, self.asleep = dpi, polling, battery, asleep
        self.last = bytes(rz.FEATURE_LEN)
        self.stale = False
        self.sent: list[tuple[int, int, bytes]] = []

    def open(self):
        pass

    def close(self):
        pass

    def set_feature(self, data: bytes) -> None:
        req = bytearray(data[1:])
        cmd = (req[6], req[7])
        self.sent.append((req[6], req[7], bytes(req[8:15])))
        if self.asleep or req[1] != 0x1F:
            return
        prev = self.last
        out = bytearray(req)
        out[0] = rz.ST_OK
        if cmd == (0x00, 0xC0):
            out[0] = rz.ST_UNSUPPORTED
        elif cmd == (0x00, 0x81):
            out[8:10] = bytes([1, 0])
        elif cmd == (0x00, 0x82):
            out[8:23] = b"G00000H00000001"
        elif cmd == (0x07, 0x80):
            out[9] = self.battery
        elif cmd == (0x07, 0x84):
            out[9] = 0
        elif cmd == (0x00, 0x85):
            out[8] = self.polling
        elif cmd == (0x00, 0x05):
            self.polling = req[8]
        elif cmd == (0x04, 0x85):
            out[9:13] = bytes([self.dpi >> 8, self.dpi & 0xFF, self.dpi >> 8, self.dpi & 0xFF])
        elif cmd == (0x04, 0x05):
            self.dpi = req[9] << 8 | req[10]
        else:
            raise AssertionError(f"发了白名单外的命令 {cmd}")
        self.last = bytes(b"\x00" + out)
        if self.stale:  # 上一条回了「不支持」：这一条第一次读到的是上一条的回复
            self._stale_reply, self.stale = prev, False
        if cmd == (0x00, 0xC0):
            self.stale = True

    def get_feature(self, report_id: int, size: int) -> bytes:
        r = getattr(self, "_stale_reply", None)
        if r is not None:
            self._stale_reply = None
            return r
        return self.last


GROUP = {"key": "1532:00d4:p1fdb0b9a", "vid": 0x1532, "pid": 0x00D4,
         "collections": [{"path": "x", "vid": 0x1532, "pid": 0x00D4, "usage_page": 1, "usage": 2, "feature_len": 91}]}


class RazerNativeTest(unittest.TestCase):
    def setUp(self):
        self.dev = FakeBasilisk()
        for p in (patch.object(rz.time, "sleep", lambda s: None),
                  patch.object(rz, "_native_groups", return_value=[GROUP]),
                  patch.object(rz, "_open", side_effect=lambda g: rz.Razer(self.dev))):
            p.start()
            self.addCleanup(p.stop)

    def test_reads_everything_after_unsupported_reply(self):
        info = rz.read_all_native()[0]
        self.assertEqual((info["brand"], info["model"], info["online"]), ("Razer", "Basilisk Mobile", True))
        self.assertEqual(info["battery"], {"percent": 100, "charging": False, "mv": None})
        self.assertEqual((info["polling_rate"], info["dpi"], info["firmware"]), (125, 1100, "1.00"))
        self.assertEqual(info["uid"], "razer-g00000h00000001")
        self.assertEqual(info["key"], "00d4-p1fdb0b9a")
        self.assertEqual(info["rates"], [125, 500, 1000])

    def test_polling_nearest_and_readback(self):
        self.assertEqual(rz.set_polling_native(250), (1, 0))   # 250 → 125（已是 125：不写）
        self.assertNotIn((0x00, 0x05), [s[:2] for s in self.dev.sent])
        self.assertEqual(rz.set_polling_native(8000), (1, 0))  # → 1000
        self.assertEqual(self.dev.polling, 0x01)
        self.assertNotIn((0x00, 0x40), [s[:2] for s in self.dev.sent], "不支持 HyperPolling 的型号不发 0x00/0x40")

    def test_dpi_nostore_and_restore(self):
        rows = rz.set_dpi_native(812)
        self.assertEqual(rows, [{"key": "00d4-p1fdb0b9a", "stage": 0, "old": 1100, "new": 800}])
        sets = [s for s in self.dev.sent if s[:2] == (0x04, 0x05)]
        self.assertEqual(sets[-1][2], bytes([0x00, 0x03, 0x20, 0x03, 0x20, 0, 0]), "不存储、X / Y 一样")
        rows = rz.set_dpi_native({"00d4-p1fdb0b9a": (0, 1100)})
        self.assertEqual((rows[0]["old"], rows[0]["new"], self.dev.dpi), (800, 1100, 1100))
        self.assertEqual(rz.set_dpi_native({"other": (0, 400)}), [])
        self.assertEqual(rz.snap_dpi(30000), 18000)

    def test_asleep(self):
        self.dev.asleep = True
        info = rz.read_all_native()[0]
        self.assertFalse(info["online"])
        self.assertNotIn("error", info)
        self.assertEqual(rz.set_polling_native(1000), (0, 1))
        self.assertEqual(rz.set_dpi_native(800), [{"key": "00d4-p1fdb0b9a", "offline": True}])


class ApplierRazerTest(unittest.TestCase):
    def test_scene_writes_razer_with_others_absent(self):
        import pulsar_x2cl
        import rog_mouse
        import scene_switcher as core
        a = core.Applier.__new__(core.Applier)
        a.cfg = type("C", (), {"polling_backend": "pulsar_x2cl"})()
        a._restoring = True
        a.polling_pending = None
        with patch.object(pulsar_x2cl, "set_polling_rate", side_effect=pulsar_x2cl.PulsarError("未找到")), \
             patch.object(rog_mouse, "set_polling_omni", return_value=(0, 0)), \
             patch.object(rz, "set_polling_native", return_value=(1, 0)) as w:
            a._set_polling(500)
        w.assert_called_once_with(500)
        self.assertIsNone(a.polling_pending)

    def test_stale_generic_original_dropped(self):
        import scene_switcher as core
        self.assertTrue(core._native_razer_key("1532:00d4:p1fdb0b9a#0"))
        self.assertFalse(core._native_razer_key("1532:00c0:abc#0"))
        self.assertFalse(core._native_razer_key("046d:c547:abc#1"))


if __name__ == "__main__":
    unittest.main()
