"""Compx 方案鼠标：识别、只读查询、场景里绝不写、参与适配里实测能抓出「读回一致但档位不对」。模拟设备，不访问硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adapt_verify as av  # noqa: E402
import compx_mouse as cm  # noqa: E402
import drivers  # noqa: E402
import hidio  # noqa: E402
import pulsar_x2cl as px  # noqa: E402


def col(page, usage, i=17, o=17):
    return {"path": f"{page:x}", "vid": 0, "pid": 0, "usage_page": page, "usage": usage, "in_len": i, "out_len": o,
            "feature_len": 0}


def group(vid=0x3554, pid=0xF58A, cols=None, product="VXE Mouse 1K Dongle"):
    return {"key": "k", "vid": vid, "pid": pid, "manufacturer": "Compx", "product": product,
            "collections": cols or [col(1, 2, 8, 0), col(0xFF02, 2)]}


class FakeMouse:
    """按协议回话的鼠标。legacy：老固件，1000 Hz 以上的档位编码和新的不一样。"""

    def __init__(self, asleep=False, ignore=0, legacy=False, conn=0x05, need_write=False, noise=False):
        self.mem = bytearray(256)
        self.mem[0:2] = [0x01, 0x54]
        self.mem[4:6] = [1, 0x54]
        self.mem[16:20] = px.stage_record(1600)
        self.asleep, self.ignore, self.legacy, self.conn = asleep, ignore, legacy, conn
        self.need_write, self.noise = need_write, noise
        self.queue, self.sent = [], []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def set_output(self, pkt):
        if self.need_write:
            raise hidio.HidError("不支持")
        self.write(pkt)

    def write(self, pkt):
        assert len(pkt) == 17 and px.checksum(pkt) == pkt[16]
        self.sent.append(bytes(pkt))
        if self.ignore:
            self.ignore -= 1
            return
        r = bytearray(pkt)
        cmd, addr, n = pkt[1], pkt[3] << 8 | pkt[4], pkt[5]
        if cmd == px.CMD_STATUS:
            r[6] = 0 if self.asleep else 1
        elif cmd == px.CMD_BATTERY:
            r[5:10] = bytes([2, 64, 0, 0x0F, 0x20])
        elif cmd == px.CMD_FIRMWARE:
            r[6:8] = bytes([1, 0x42])
        elif cmd == px.CMD_MEM_GET:
            r[6:6 + n] = self.mem[addr:addr + n]
        elif cmd == px.CMD_MEM_SET:
            self.mem[addr:addr + n] = pkt[6:6 + n]
        elif cmd == px.CMD_IDENTITY:
            ch, plain = pkt[6:10], bytes([9, 9, 0, 0])
            for i in range(4):
                r[6 + i] = (plain[i] + ch[i] * (i + 1) + ch[(i + 1) % 4]) & 0xFF
            r[10:14] = bytes([9, 9, self.conn, 0])
        else:
            raise AssertionError(f"发了不该发的命令 {cmd:02X}")
        r[16] = px.checksum(r)
        if self.noise:
            self.queue.append(bytes([8, 0x0A] + [0] * 15))
        self.queue.append(bytes(r))

    def read(self, size, timeout_ms=None):
        return self.queue.pop(0) if self.queue else None

    @property
    def real_rate(self):
        v = self.mem[0]
        return {0x10: 1000, 0x20: 2000, 0x40: 4000}.get(v, px.VAL_TO_HZ[v]) if self.legacy else px.VAL_TO_HZ[v]


class CompxTest(unittest.TestCase):
    def use(self, dev):
        p = patch.object(cm.hidio, "HidDevice", lambda *a, **k: dev)
        p.start()
        self.addCleanup(p.stop)
        return dev

    def test_recognised_by_shape(self):
        self.assertEqual(drivers.classify(group())["driver"], "compx")
        self.assertEqual((drivers.classify(group())["status"], drivers.classify(group())["brand"]), ("readonly", "VXE"))
        # 同 VID 的键盘接收器：20 字节报告，不能当成鼠标
        kb = group(pid=0xFA09, cols=[col(0xFF02, 2, 20, 20)], product="2.4G Wireless Receiver")
        self.assertNotEqual(drivers.classify(kb)["driver"], "compx")
        # ATK 的 VID 下有好几种方案：没有 FF04 的不认
        self.assertNotEqual(drivers.classify(group(0x373B, 0x1031))["driver"], "compx")
        self.assertEqual(drivers.classify(group(0x373B, 0x1031, [col(0xFF02, 2), col(0xFF04, 2)]))["driver"], "compx")
        self.assertEqual(drivers.classify(group(0x3710, 0x5406))["driver"], "pulsar_x2cl", "已支持的 Pulsar 不受影响")
        self.assertNotEqual(drivers.classify(group(0x1234, 0x1))["driver"], "compx", "不认识的 VID 不发命令")

    def test_read(self):
        dev = self.use(FakeMouse(noise=True))
        d = cm.read_group(group())
        self.assertEqual((d["battery"], d["firmware"], d["polling_rate"], d["dpi"]),
                         ({"percent": 64, "charging": False, "mv": 3872}, "1.42", 1000, 1600))
        self.assertEqual(d["rates"][-1], 8000)
        self.assertIn("1600 DPI", drivers.reading_text(d))
        self.assertNotIn(px.CMD_MEM_SET, {p[1] for p in dev.sent}, "读取不写任何东西")

    def test_poke_until_answer_and_write_fallback(self):
        self.use(FakeMouse(ignore=2, need_write=True))
        self.assertEqual(cm.read_group(group())["polling_rate"], 1000)

    def test_asleep(self):
        self.use(FakeMouse(asleep=True))
        d = cm.read_group(group())
        self.assertEqual(drivers.reading_text(d), "休眠或没开机 · 动一下再看")
        it = av.run_builtin(drivers.classify(group()), settle=0)["items"][0]
        self.assertIn("可能在休眠", it["error"])

    def test_battery_variants(self):
        def r(**k):
            b = bytearray(17)
            for i, v in k.items():
                b[int(i[1:])] = v
            return bytes(b)
        self.assertEqual(cm.parse_battery(r(b5=1, b6=8))["percent"], 80, "只报 0~10 档的固件")
        self.assertIsNone(cm.parse_battery(r(b5=2, b6=0)), "没准备好")
        self.assertTrue(cm.parse_battery(r(b5=2, b6=50, b7=2), cm.VID_DAREU)["charging"])
        self.assertFalse(cm.parse_battery(r(b5=2, b6=50, b7=2))["charging"])

    def test_scene_never_writes_even_with_experimental_on(self):
        g = drivers.classify(group())
        dev = self.use(FakeMouse())
        with patch.object(drivers, "EXPERIMENTAL_WRITE", True):
            self.assertEqual(drivers.set_all("polling_rate", 500, [g]), [])
            with self.assertRaises(drivers.NotVerified):
                drivers.driver_by_id("compx").set(g, "polling_rate", 500)
        self.assertEqual(dev.sent, [])

    def test_adapt_measures_and_catches_wrong_encoding(self):
        g = drivers.classify(group())
        good = self.use(FakeMouse())
        it = av.run_builtin(g, settle=0, measure=lambda v: good.real_rate)["items"][0]
        self.assertEqual((it["verdict"], [t["value"] for t in it["tests"]], good.mem[0]), ("pass", [500, 2000], 0x01))
        old = self.use(FakeMouse(legacy=True))
        it = av.run_builtin(g, settle=0, measure=lambda v: old.real_rate)["items"][0]
        self.assertEqual((it["verdict"], it["restored"]), ("unreal", True), "读回一致，但实际跑的是另一档")
        self.assertTrue(all(t["ok"] for t in it["tests"]))

    def test_1k_receiver_only_tests_up_to_1000(self):
        g = drivers.classify(group())
        dev = self.use(FakeMouse(conn=0x00))
        it = av.run_builtin(g, settle=0, measure=lambda v: dev.real_rate)["items"][0]
        self.assertEqual([t["value"] for t in it["tests"]], [500, 125])


if __name__ == "__main__":
    unittest.main()
