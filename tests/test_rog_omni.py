"""华硕 Omni 接收器（龙鳞 ACE mini）只读驱动：报文样本取自 2026-12-01 真机读数。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drivers  # noqa: E402
import rog_mouse as rog  # noqa: E402
import razer_hid  # noqa: E402

_NO_RAZER = patch.object(razer_hid, "_native_groups", return_value=[])  # 测试绝不碰真雷蛇鼠标


def setUpModule():
    _NO_RAZER.start()


def tearDownModule():
    _NO_RAZER.stop()


def pad(*b):
    return bytes(b).ljust(64, b"\x00")


# 真机回复（龙鳞 ACE mini，81%，1000 Hz）
PAIRING = pad(0x01, 0xA0, 0x00, 0x01, 0x00, 0x65, 0x1B, 0x03, 0x05)
BATTERY = pad(0x03, 0x12, 0x07, 0x00, 0x00, 0x51, 0x00, 0x14, 0x97, 0x0F, 0x00, 0x00, 0x01)
SETTINGS = pad(0x03, 0x12, 0x04, 0x00, 0x00, *([0xFF] * 8), 0x03, 0x00, 0x02)
ASLEEP = pad(0x03, 0xFF, 0xAA)


class FakeOmni:
    def __init__(self, replies: dict, stale: bytes | None = None):
        self.replies, self.sent, self.queue = replies, [], [stale] if stale else []

    def open(self):
        return self

    def close(self):
        pass

    def write(self, data):
        assert len(data) == 64
        self.sent.append(bytes(data))
        reply = next((v for k, v in self.replies.items() if bytes(data).startswith(k)), None)
        if reply is not None:  # 没准备回复的命令：不回（超时）
            self.queue.append(reply)

    def read(self, size, timeout_ms=None):
        return self.queue.pop(0) if self.queue else None


def col(page, path):
    return {"vid": 0x0B05, "pid": 0x1ACE, "usage_page": page, "usage": 1, "in_len": 64, "out_len": 64,
            "feature_len": 0, "path": path}


GROUP = {"vid": 0x0B05, "pid": 0x1ACE, "product": "ROG OMNI RECEIVER", "manufacturer": "ASUSTeK",
         "collections": [col(0xFF02, "rx"), col(0xFF00, "kb"), col(0xFF01, "mouse"),
                         {**col(0x0001, "boot"), "usage": 6, "in_len": 20, "out_len": 0}]}


class OmniTest(unittest.TestCase):
    def run_read(self, mouse_replies, rx_replies=None):
        rx = FakeOmni(rx_replies or {rog.OMNI_PAIRING: PAIRING})
        mouse = FakeOmni(mouse_replies)
        with patch.object(rog.hidio, "HidDevice", side_effect=lambda path, t: {"rx": rx, "mouse": mouse}[path]):
            out = rog.read_omni(GROUP)
        return out, rx, mouse

    def test_real_device_sample(self):
        out, rx, mouse = self.run_read({rog.OMNI_BATTERY: BATTERY, rog.OMNI_SETTINGS: SETTINGS})
        self.assertEqual(out["devices"][0]["name"], "ROG 龙鳞 ACE mini")
        self.assertEqual(out["devices"][0]["battery"]["percent"], 81)
        self.assertFalse(out["devices"][0]["battery"]["charging"])
        self.assertEqual(out["devices"][0]["polling_rate"], 1000)
        self.assertEqual(drivers.reading_text(out), "ROG 龙鳞 ACE mini · 81% · 1000 Hz")
        sent = rx.sent + mouse.sent
        self.assertTrue(all(p in {r.ljust(64, b"\x00") for r in rog.OMNI_READS} for p in sent), "只发白名单里的读取命令")

    def test_asleep(self):
        out, _rx, _m = self.run_read({rog.OMNI_BATTERY: ASLEEP})
        self.assertTrue(out["devices"][0]["offline"])
        self.assertEqual(drivers.reading_text(out), "ROG 龙鳞 ACE mini 未连接（休眠或没开机）")

    def test_rates(self):
        self.assertEqual(rog.omni_rate(0x03), 1000)
        self.assertEqual(rog.omni_rate(0x63), 8000, "8K 加速：高 4 位是档位")
        self.assertEqual(rog.omni_rate(0x00), 125)

    def test_whitelist(self):
        o = rog.Omni(FakeOmni({}))
        with self.assertRaises(rog.RogError):
            o.ask(bytes([0x03, 0x51, 0x31, 0x04, 0x00, 0x03]))
        with self.assertRaises(rog.RogError):
            o.ask(bytes([0x03, 0x50, 0x03]))

    def test_driver_match(self):
        g = drivers.classify(dict(GROUP))
        self.assertEqual((g["driver"], g["status"], g["category"]), ("rog_omni", "supported", "mouse"),
                         "当正式支持的鼠标：不放进「其他外设」")
        self.assertFalse(drivers.driver_by_id("rog_omni").can_write("polling_rate"), "不走通用驱动的写入")

    def test_mouse_info_like_pulsar(self):
        g = {**GROUP, "collections": [{**c, "serial": "S6MPGDD02RAL"} for c in GROUP["collections"]]}
        rx = FakeOmni({rog.OMNI_PAIRING: PAIRING})
        mouse = FakeOmni({rog.OMNI_BATTERY: BATTERY, rog.OMNI_SETTINGS: SETTINGS})
        with patch.object(rog.hidio, "HidDevice", side_effect=lambda path, t: {"rx": rx, "mouse": mouse}[path]):
            d = rog.omni_mouse_info(g)
        self.assertEqual((d["brand"], d["model"], d["online"], d["wired"]), ("ROG", "龙鳞 ACE mini", True, False))
        self.assertEqual(d["battery"]["percent"], 81)
        self.assertEqual(d["polling_rate"], 1000)
        self.assertEqual(d["uid"], "rog1b65-s6mpgdd02ral", "读不到鼠标序列号：退回旧编号")
        self.assertEqual(d["key"], "1ace-S6MPGDD02RAL")


SERIAL = pad(0x03, 0x12, 0x12, 0x02, 0x00, *b"B00000000001")   # 2026-12-02 真机回复
NO_BOOSTER = pad(0x03, 0xFF, 0xAA)                              # 真机：Omni 接收器不支持 8K 加速


class SerialBoosterTest(unittest.TestCase):
    def test_parse_serial(self):
        self.assertEqual(rog.parse_serial(SERIAL), "B00000000001")
        self.assertEqual(rog.parse_serial(pad(0x03, 0x12, 0x12, 0x02)), "")

    def test_info_uses_mouse_serial_and_max_rate(self):
        g = {**GROUP, "collections": [{**c, "serial": "S6MPGDD02RAL"} for c in GROUP["collections"]]}
        rx = FakeOmni({rog.OMNI_PAIRING: PAIRING})
        profile = bytearray(pad(0x03, 0x12, 0x00, 0x00))
        profile[12] = 3
        dpi = bytearray(pad(0x03, 0x12, 0x04, 0x02))
        dpi[13] = 0x15  # 第 3 档 1100
        mouse = FakeOmni({rog.OMNI_BATTERY: BATTERY, rog.OMNI_SETTINGS: SETTINGS, rog.OMNI_SERIAL: SERIAL,
                          rog.OMNI_BOOSTER: NO_BOOSTER, rog.OMNI_PROFILE: bytes(profile), rog.OMNI_DPI: bytes(dpi)})
        with patch.object(rog.hidio, "HidDevice", side_effect=lambda path, t: {"rx": rx, "mouse": mouse}[path]):
            d = rog.omni_mouse_info(g)
        self.assertEqual(d["uid"], "rog-b00000000001", "换接收器也不变")
        self.assertEqual(d["legacy_uid"], "rog1b65-s6mpgdd02ral", "旧编号留着，界面用来迁移记录")
        self.assertEqual((d["max_rate"], d["rates"]), (1000, [125, 250, 500, 1000]))
        self.assertIn("最高 1000 Hz", d["connection"])
        self.assertEqual(d["dpi"], 1100)

    def test_asleep_has_no_uid(self):
        """休眠时读不到序列号：不给编号（界面沿用上次的），只带旧编号。"""
        g = {**GROUP, "collections": [{**c, "serial": "S6MPGDD02RAL"} for c in GROUP["collections"]]}
        rx = FakeOmni({rog.OMNI_PAIRING: PAIRING})
        mouse = FakeOmni({rog.OMNI_BATTERY: NO_BOOSTER})
        with patch.object(rog.hidio, "HidDevice", side_effect=lambda path, t: {"rx": rx, "mouse": mouse}[path]):
            d = rog.omni_mouse_info(g)
        self.assertFalse(d["online"])
        self.assertNotIn("uid", d)
        self.assertEqual(d["legacy_uid"], "rog1b65-s6mpgdd02ral")

    def test_no_booster_caps_at_1000(self):
        state = {"rate": 2}

        class Dev(FakeOmni):
            def write(self, data):
                self.sent.append(bytes(data))
                if data[1:3] == b"\x51\x31":
                    state["rate"] = data[5]
                    self.queue.append(pad(0x03, 0x51, 0x31))
                elif data.startswith(rog.OMNI_SETTINGS):
                    s = bytearray(SETTINGS)
                    s[13] = state["rate"]
                    self.queue.append(bytes(s))
                elif data.startswith(rog.OMNI_BOOSTER):
                    self.queue.append(NO_BOOSTER)

        dev = Dev({})
        self.assertEqual(rog.OmniWriter(dev).set_polling(8000), (500, 1000))
        self.assertEqual([p[5] for p in dev.sent if p[1:3] == b"\x51\x31"], [3], "写的是 1000 Hz 那一档")

    def test_runtime_rename(self):
        import mouse_runtime
        rt = mouse_runtime.BatteryRuntime(None)
        rt.state["uid-old"] = {"x": 1}
        rt.daily["uid-old"] = {"2026-12-01": 60}
        self.assertTrue(rt.rename("uid-old", "uid-new"))
        self.assertEqual((rt.state, rt.daily), ({"uid-new": {"x": 1}}, {"uid-new": {"2026-12-01": 60}}))
        self.assertFalse(rt.rename("uid-old", "uid-new"), "只挪一次")


class OmniWriteTest(unittest.TestCase):
    def test_set_packet_and_readback(self):
        state = {"rate": 3}

        class Dev(FakeOmni):
            def write(self, data):
                self.sent.append(bytes(data))
                if data[1:3] == b"\x51\x31":
                    state["rate"] = data[5]
                    self.queue.append(pad(0x03, 0x51, 0x31))
                elif data.startswith(rog.OMNI_SETTINGS):
                    s = bytearray(SETTINGS)
                    s[13] = state["rate"]
                    self.queue.append(bytes(s))
                elif data.startswith(rog.OMNI_BOOSTER):
                    self.queue.append(pad(0x03, 0x7D, 0x20, 0x02, 0x00, 0x01))  # 插着 8K 加速接收器

        dev = Dev({})
        old, new = rog.OmniWriter(dev).set_polling(8000)
        self.assertEqual((old, new), (1000, 8000))
        writes = [p for p in dev.sent if p[1:3] == b"\x51\x31"]
        self.assertEqual(writes, [pad(0x03, 0x51, 0x31, 0x04, 0x00, 0x06)])
        self.assertFalse(any(p[1:3] == b"\x50\x03" for p in dev.sent), "不发保存命令")
        dev.sent.clear()
        rog.OmniWriter(dev).set_polling(8000)
        self.assertFalse(any(p[1:3] == b"\x51\x31" for p in dev.sent), "相同不写")

    def test_readback_mismatch(self):
        class Dev(FakeOmni):
            def write(self, data):
                self.sent.append(bytes(data))
                if data.startswith(rog.OMNI_SETTINGS):
                    self.queue.append(SETTINGS)  # 一直是 1000

        with self.assertRaises(rog.RogError):
            rog.OmniWriter(Dev({})).set_polling(500)


class ApplierPollingTest(unittest.TestCase):
    """场景切换写轮询率：Pulsar 和 ROG 一起写，哪个没插着就跳过。"""

    def run_set(self, pulsar, omni):
        import scene_switcher as core
        import pulsar_x2cl
        a = core.Applier.__new__(core.Applier)
        a.cfg = type("C", (), {"polling_backend": "pulsar_x2cl"})()
        a._restoring = True
        a.polling_pending = None
        with patch.object(pulsar_x2cl, "set_polling_rate", side_effect=pulsar), \
             patch.object(rog, "set_polling_omni", side_effect=omni):
            a._set_polling(4000)
        return a

    def test_only_rog(self):
        import pulsar_x2cl
        a = self.run_set(pulsar_x2cl.PulsarError("未找到 Pulsar X2 CL 8K 接收器"), lambda hz: (1, 0))
        self.assertIsNone(a.polling_pending)

    def test_both_absent_is_skipped(self):
        import scene_switcher as core
        import pulsar_x2cl
        with self.assertRaises(core.Skipped):
            self.run_set(pulsar_x2cl.PulsarError("未找到 Pulsar X2 CL 8K 接收器"), lambda hz: (0, 0))

    def test_rog_asleep_pending(self):
        import scene_switcher as core
        import pulsar_x2cl
        with self.assertRaises(core.Skipped):
            self.run_set(pulsar_x2cl.PulsarError("未找到"), lambda hz: (0, 1))

    def test_rog_error_with_pulsar_ok(self):
        a = self.run_set(lambda hz: (1, 0), rog.RogError("写入后读回 1000 Hz"))
        self.assertIsNone(a.polling_pending, "Pulsar 成功：整体算成功，ROG 的错误记日志")

    def test_all_fail(self):
        import pulsar_x2cl
        with self.assertRaises(OSError):
            self.run_set(pulsar_x2cl.PulsarError("设备未响应"), rog.RogError("写入后读回 1000 Hz"))


if __name__ == "__main__":
    unittest.main()
