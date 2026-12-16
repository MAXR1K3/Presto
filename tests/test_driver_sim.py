"""只读驱动的端到端测试：用模拟设备按公开协议回复，走完整读取流程（没有真机时能测到的最远处）。不碰硬件。

模拟设备照 Solaar / OpenRazer 资料里的回复格式写；真机的行为如果不一样，以真机为准，再回来改这里。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drivers  # noqa: E402
import logitech_hidpp as lg  # noqa: E402
import razer_hid as rz  # noqa: E402


# ---------------- 罗技 ----------------
class FakeHidppDevice:
    """一台 HID++ 2.0 设备：功能表的位置就是功能索引。"""

    def __init__(self, name="PRO X SUPERLIGHT 2", features=(0x0000, 0x0001, 0x0005, 0x1004, 0x8061),
                 battery=(72, 4, 1, 0), rate_idx=4, rate_flags=0x007F, rate_ms=1, rate8060_flags=0x8B,
                 version=(4, 2)):
        self.name, self.features, self.battery = name.encode(), list(features), battery
        self.rate_idx, self.rate_flags, self.rate_ms, self.rate8060 = rate_idx, rate_flags, rate_ms, rate8060_flags
        self.version = version

    def handle(self, idx: int, func: int, params: bytes) -> bytes | int:
        """返回参数字节，或 int = HID++ 2.0 错误码。"""
        if idx == 0 and func == 0:
            fid = params[0] << 8 | params[1]
            return bytes([self.features.index(fid) if fid in self.features else 0])
        if idx == 0 and func == 1:
            return bytes([*self.version, params[2]])
        if idx >= len(self.features):
            return 0x05  # 无效功能索引
        f = self.features[idx]
        if f == lg.F_NAME:
            return bytes([len(self.name)]) if func == 0 else self.name[params[0]:params[0] + 16]
        if f == lg.F_UNIFIED_BATTERY and func == 1:
            return bytes(self.battery)
        if f == lg.F_BATTERY_STATUS and func == 0:
            return bytes(self.battery[:3])
        if f == lg.F_EXT_REPORT_RATE:
            return bytes([self.rate_flags >> 8, self.rate_flags & 0xFF]) if func == 1 else bytes([self.rate_idx])
        if f == lg.F_REPORT_RATE:
            return bytes([self.rate8060]) if func == 0 else bytes([self.rate_ms])
        return 0x07  # 不支持的函数


class FakeLink:
    """接收器 / 直连的 HID++ 通道。HID++ 1.0 的错误用短报告回（Windows 上只出现在短报告集合）。
    noise：每条回复前先插一条无关通知，测过滤。"""

    def __init__(self, direct: FakeHidppDevice | None = None, slots: dict | None = None, offline=(), long=True,
                 noise=True, silent=False):
        self.direct, self.slots, self.offline = direct, slots or {}, set(offline)
        self.long, self.noise, self.silent = long, noise, silent
        self.queue: list[bytes] = []
        self.sent: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.sent.append(bytes(data))
        if self.silent:
            return
        dev, idx, fb = data[1], data[2], data[3]
        func, params = fb >> 4, data[4:]
        if self.noise:
            self.queue.append(bytes([lg.SHORT, dev, 0x41, 0x04, 0x01, 0, 0]))  # 连接通知
        err1 = lambda code: bytes([lg.SHORT, dev, 0x8F, idx, fb, code, 0])  # noqa: E731
        if dev == lg.DIRECT:
            if self.direct is None:
                self.queue.append(err1(lg.ERR1_INVALID_SUBID))  # 接收器本身：HID++ 1.0
                return
            target = self.direct
        elif dev in self.offline:
            self.queue.append(err1(lg.ERR1_RESOURCE))
            return
        elif dev not in self.slots:
            self.queue.append(err1(lg.ERR1_UNKNOWN_DEVICE))
            return
        else:
            target = self.slots[dev]
        r = target.handle(idx, func, params)
        if isinstance(r, int):
            self.queue.append(bytes([lg.LONG, dev, 0xFF, idx, fb, r]).ljust(20, b"\0"))
        else:
            self.queue.append(bytes([lg.LONG, dev, idx, fb]) + r.ljust(16, b"\0")[:16])

    def read(self, timeout_ms: int) -> bytes | None:
        return self.queue.pop(0) if self.queue else None


FAST = patch.multiple(lg, DIRECT_TIMEOUT_MS=40, SLOT_TIMEOUT_MS=20)


class LogitechSimTest(unittest.TestCase):
    def setUp(self):
        FAST.start()
        self.addCleanup(FAST.stop)

    def test_receiver_with_one_online_one_offline(self):
        link = FakeLink(slots={1: FakeHidppDevice()}, offline={3})
        got = lg.read_link(link)
        self.assertTrue(got["receiver"])
        self.assertEqual(len(got["devices"]), 2)
        d = got["devices"][0]
        self.assertEqual((d["index"], d["name"], d["protocol"]), (1, "PRO X SUPERLIGHT 2", "4.2"))
        self.assertEqual(d["battery"], {"percent": 72, "charging": True, "full": False})
        self.assertEqual((d["polling_rate"], d["rates"]), (2000, [125, 250, 500, 1000, 2000, 4000, 8000]))
        self.assertEqual(got["devices"][1], {"index": 3, "offline": True})
        self.assertEqual(drivers.reading_text(got),
                         "PRO X SUPERLIGHT 2 · 72% 充电中 · 2000 Hz；设备 3 未连接（休眠或没开机）")

    def test_receiver_named_skips_direct_probe(self):
        link = FakeLink(slots={2: FakeHidppDevice(name="G502 X PLUS")})
        got = lg.read_link(link, receiver_hint=True)
        self.assertEqual([d["name"] for d in got["devices"]], ["G502 X PLUS"])
        self.assertFalse(any(p[1] == lg.DIRECT for p in link.sent))

    def test_empty_receiver(self):
        got = lg.read_link(FakeLink())
        self.assertEqual(got, {"receiver": True, "devices": []})
        self.assertEqual(drivers.reading_text(got), "接收器上没有配对的设备")

    def test_direct_device_older_features(self):
        dev = FakeHidppDevice(name="G703", features=(0x0000, 0x0001, 0x0005, 0x1000, 0x8060),
                              battery=(90, 50, 3), rate_ms=2)
        got = lg.read_link(FakeLink(direct=dev))
        self.assertFalse(got["receiver"])
        d = got["devices"][0]
        self.assertEqual((d["battery"]["full"], d["polling_rate"], d["rates"]), (True, 500, [125, 250, 500, 1000]))
        self.assertEqual(drivers.reading_text(got), "G703 · 90% 已充满 · 500 Hz")

    def test_wired_device_without_battery(self):
        got = lg.read_link(FakeLink(direct=FakeHidppDevice(features=(0x0000, 0x0001, 0x0005, 0x8061))))
        d = got["devices"][0]
        self.assertIsNone(d["battery"])
        self.assertNotIn("battery_error", d)

    def test_long_name_read_in_chunks(self):
        name = "Logitech G PRO X SUPERLIGHT 2 DEX"
        got = lg.read_link(FakeLink(direct=FakeHidppDevice(name=name)))
        self.assertEqual(got["devices"][0]["name"], name)

    def test_silent_direct_device_reports_error(self):
        with self.assertRaises(lg.HidppError):
            lg.read_link(FakeLink(silent=True))

    def test_short_only_link_sends_short_reports(self):
        link = FakeLink(direct=FakeHidppDevice(), long=False)
        lg.read_link(link)
        self.assertTrue(link.sent and all(len(p) == lg.SHORT_LEN and p[0] == lg.SHORT for p in link.sent))

    def test_only_read_functions_sent(self):
        """只发 getFeature / ping / 读名字 / 读电量 / 读回报率；0x8061 的 set（函数 3）、0x8060 的 set（函数 2）不能出现。"""
        dev = FakeHidppDevice()
        link = FakeLink(slots={1: dev})
        lg.read_link(link)
        for p in link.sent:
            idx, func = p[2], p[3] >> 4
            if idx == 0:
                self.assertIn(func, (0, 1))
                continue
            f = dev.features[idx]
            allowed = {lg.F_NAME: {0, 1}, lg.F_UNIFIED_BATTERY: {1}, lg.F_EXT_REPORT_RATE: {1, 2}}[f]
            self.assertIn(func, allowed, f"功能 0x{f:04X} 函数 {func} 不是读取")

    def test_link_collections_pairs_short_and_long_on_same_interface(self):
        def c(mi, col, out, usage):
            return {"path": rf"\\?\hid#vid_046d&pid_c547&mi_{mi:02d}&col{col:02d}#8&1&0&000{mi}#{{g}}",
                    "vid": 0x046D, "pid": 0xC547, "usage_page": 0xFF00, "usage": usage, "in_len": out,
                    "out_len": out, "feature_len": 0}
        cols = [c(2, 1, 7, 1), c(1, 1, 7, 1), c(2, 2, 20, 2)]
        got = lg.link_collections(cols)
        self.assertEqual([(x["out_len"], lg.hidio.interface_number(x["path"])) for x in got], [(20, 2), (7, 2)])


# ---------------- 雷蛇 ----------------
class FakeRazer:
    """雷蛇特性报告：只认自己的事务 ID；无线设备先回几次「忙」。"""

    def __init__(self, tid=0x3F, busy=2, battery=200, charging=1, hyper=0x02, polling=0x01, firmware=(1, 3),
                 unsupported=()):
        self.tid, self.busy, self.unsupported = tid, busy, set(unsupported)
        self.values = {rz.GET_BATTERY[:2]: bytes([0, battery]), rz.GET_CHARGING[:2]: bytes([0, charging]),
                       rz.GET_HYPERPOLLING[:2]: bytes([0, hyper]), rz.GET_POLLING[:2]: bytes([polling]),
                       rz.GET_FIRMWARE[:2]: bytes(firmware)}
        self.last = bytes(rz.FEATURE_LEN)
        self.sent: list[bytes] = []
        self._busy_left = 0

    def set_feature(self, data: bytes) -> None:
        self.sent.append(bytes(data))
        req = bytearray(data[1:])
        if req[1] != self.tid:
            return  # 事务 ID 不对：设备不理，GetFeature 读到的还是上一条
        self._busy_left = self.busy
        cmd = (req[6], req[7])
        if cmd in self.unsupported:
            req[0] = rz.ST_UNSUPPORTED
        else:
            req[0] = rz.ST_OK
            v = self.values[cmd]
            req[8:8 + len(v)] = v
        self.last = b"\x00" + bytes(req)

    def get_feature(self, report_id: int, size: int) -> bytes:
        if self._busy_left:
            self._busy_left -= 1
            busy = bytearray(self.last)
            busy[1] = rz.ST_BUSY
            return bytes(busy)
        return self.last


class RazerSimTest(unittest.TestCase):
    def setUp(self):
        p = patch.object(rz.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def test_finds_transaction_id_and_reads(self):
        dev = FakeRazer(tid=0x3F)
        r = rz.Razer(dev)
        self.assertEqual(r.firmware(), "1.03")
        self.assertEqual(r.tid, 0x3F)
        self.assertEqual(r.battery(), {"percent": 78, "charging": True})
        self.assertEqual(r.polling(), 4000)
        self.assertEqual({p[2] for p in dev.sent[2:]}, {0x3F}, "找到事务 ID 后不再试别的")

    def test_hyperpolling_unsupported_falls_back(self):
        r = rz.Razer(FakeRazer(tid=0x1F, unsupported={rz.GET_HYPERPOLLING[:2]}, polling=0x02))
        self.assertEqual(r.polling(), 500)

    def test_wrong_tid_everywhere(self):
        r = rz.Razer(FakeRazer(tid=0x55))
        with self.assertRaises(rz.RazerError):
            r.firmware()

    def test_read_group_end_to_end(self):
        dev = FakeRazer(tid=0xFF)
        dev.open = lambda: dev
        dev.close = lambda: None
        group = {"collections": [{"vid": 0x1532, "pid": 0xC0, "usage_page": 0xFF00, "usage": 1, "in_len": 0,
                                  "out_len": 0, "feature_len": 91, "path": "x"}]}
        with patch.object(rz.hidio, "HidDevice", lambda *a, **k: dev):
            got = rz.read_group(group)
        self.assertEqual(got["transaction_id"], "0xFF")
        self.assertEqual(drivers.reading_text(got), "78% 充电中 · 4000 Hz · 固件 1.03")

    def test_only_read_commands_sent(self):
        dev = FakeRazer()
        r = rz.Razer(dev)
        r.firmware(), r.battery(), r.polling()
        for p in dev.sent:
            self.assertIn((p[7], p[8], p[6]), rz.READ_COMMANDS)


class DiagnosticsTest(unittest.TestCase):
    def test_diagnostics_include_readings_and_errors(self):
        g = {"status": "readonly", "brand": "罗技 Logitech", "product": "USB Receiver", "vid": 0x046D,
             "pid": 0xC547, "category": "mouse", "driver_label": "罗技 HID++", "collections": [],
             "details": {"receiver": True, "devices": [
                 {"index": 1, "name": "PRO 2", "protocol": "4.2", "battery_error": "设备没有回复",
                  "polling_rate": 1000, "rates": [125, 1000]}]}}
        text = drivers.diagnostics_text([g])
        self.assertIn("读数：PRO 2 · 1000 Hz", text)
        self.assertIn("设备 1 protocol 4.2  可选 125/1000  battery：设备没有回复", text)
        self.assertIn("读取失败：超时", drivers.diagnostics_text([dict(g, details={"error": "超时"})]))


if __name__ == "__main__":
    unittest.main()
