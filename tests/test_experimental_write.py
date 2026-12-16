"""实验性写入：罗技 / 雷蛇 / ROG 的轮询率写入（模拟设备，照公开资料写），开关、读回核对、恢复。不碰硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import drivers  # noqa: E402
import logitech_hidpp as lg  # noqa: E402
import razer_hid as rz  # noqa: E402
import rog_mouse as rog  # noqa: E402
from test_driver_sim import FAST, FakeHidppDevice, FakeLink, FakeRazer  # noqa: E402


class ExpOn:
    def __enter__(self):
        self._old = drivers.EXPERIMENTAL_WRITE
        drivers.EXPERIMENTAL_WRITE = True

    def __exit__(self, *a):
        drivers.EXPERIMENTAL_WRITE = self._old


# ---------------- 罗技 ----------------
class WritableHidpp(FakeHidppDevice):
    def __init__(self, *a, onboard=False, stuck=False, **k):
        super().__init__(*a, **k)
        self.onboard, self.stuck, self.writes = onboard, stuck, []

    def handle(self, idx, func, params):
        f = self.features[idx] if idx < len(self.features) else None
        if f == lg.F_EXT_REPORT_RATE and func == 3:
            self.writes.append(("8061", params[0]))
            if not self.stuck:
                self.rate_idx = params[0]
            return b""
        if f == lg.F_REPORT_RATE and func == 2:
            self.writes.append(("8060", params[0]))
            if not self.stuck:
                self.rate_ms = params[0]
            return b""
        if f == lg.F_ONBOARD_PROFILES and func == 2:
            return bytes([1 if self.onboard else 2])
        return super().handle(idx, func, params)


class LogitechWriteTest(unittest.TestCase):
    def setUp(self):
        FAST.start()
        self.addCleanup(FAST.stop)

    def test_ext_rate_written_and_read_back(self):
        dev = WritableHidpp(rate_idx=6)  # 8000 Hz
        got = lg.write_polling_link(FakeLink(direct=dev), 1000)
        self.assertEqual(got[0]["old"], 8000)
        self.assertEqual(got[0]["new"], 1000)
        self.assertEqual(dev.writes, [("8061", 3)])

    def test_same_rate_not_written(self):
        dev = WritableHidpp(rate_idx=3)
        got = lg.write_polling_link(FakeLink(direct=dev), 1000)
        self.assertEqual((got[0]["old"], got[0]["new"]), (1000, 1000))
        self.assertEqual(dev.writes, [])

    def test_nearest_supported_rate(self):
        dev = WritableHidpp(features=(0x0000, 0x0001, 0x0005, 0x1000, 0x8060), rate_ms=1, rate8060_flags=0x8B)
        got = lg.write_polling_link(FakeLink(direct=dev), 8000)  # 只支持到 1000
        self.assertEqual(got[0]["new"], 1000)
        got = lg.write_polling_link(FakeLink(direct=dev), 300)    # 250 最近
        self.assertEqual(got[0]["new"], 250)
        self.assertEqual(dev.writes, [("8060", 4)])

    def test_onboard_mode_readback_mismatch_explained(self):
        dev = WritableHidpp(features=(0x0000, 0x0001, 0x0005, 0x8061, 0x8100), rate_idx=6, onboard=True, stuck=True)
        got = lg.write_polling_link(FakeLink(direct=dev), 1000)
        self.assertIn("板载配置", got[0]["error"])

    def test_receiver_slots_each_written_offline_reported(self):
        a, b = WritableHidpp(rate_idx=6), WritableHidpp(rate_idx=5)
        got = lg.write_polling_link(FakeLink(slots={1: a, 2: b}, offline={3}), 1000)
        self.assertEqual(sorted((r["index"], r.get("new"), r.get("offline")) for r in got),
                         [(1, 1000, None), (2, 1000, None), (3, None, True)])


# ---------------- 雷蛇 ----------------
class WritableRazer(FakeRazer):
    def __init__(self, *a, accept=True, **k):
        super().__init__(*a, **k)
        self.accept, self.writes = accept, []

    def set_feature(self, data):
        req = bytes(data[1:])
        cmd = (req[6], req[7])
        if req[1] == self.tid and cmd in ((0x00, 0x05), (0x00, 0x40)):
            self.writes.append((cmd, bytes(req[8:8 + req[5]])))
            if self.accept:
                if cmd == (0x00, 0x05):
                    self.values[rz.GET_POLLING[:2]] = bytes([req[8]])
                else:
                    self.values[rz.GET_HYPERPOLLING[:2]] = bytes([0, req[9]])
            self.values.setdefault(cmd, b"")
        super().set_feature(data)


class RazerWriteTest(unittest.TestCase):
    def setUp(self):
        p = patch.object(rz.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def test_hyperpolling_writes_both_subitems(self):
        dev = WritableRazer(tid=0x1F, hyper=0x01)  # 8000
        old, new = rz.Razer(dev).set_polling(1000)
        self.assertEqual((old, new), (8000, 1000))
        self.assertEqual(dev.writes, [((0x00, 0x40), bytes([0x00, 0x08])), ((0x00, 0x40), bytes([0x01, 0x08]))])

    def test_classic_polling(self):
        dev = WritableRazer(tid=0x3F, polling=0x08, unsupported={rz.GET_HYPERPOLLING[:2]})
        old, new = rz.Razer(dev).set_polling(900)
        self.assertEqual((old, new), (125, 1000))
        self.assertEqual(dev.writes, [((0x00, 0x05), bytes([0x01]))])

    def test_same_rate_not_written(self):
        dev = WritableRazer(tid=0x3F, hyper=0x08)
        self.assertEqual(rz.Razer(dev).set_polling(1000), (1000, 1000))
        self.assertEqual(dev.writes, [])

    def test_readback_mismatch_raises(self):
        dev = WritableRazer(tid=0x3F, hyper=0x08, accept=False)
        with self.assertRaises(rz.RazerError):
            rz.Razer(dev).set_polling(8000)

    def test_write_commands_only_via_write_flag(self):
        r = rz.Razer(WritableRazer())
        with self.assertRaises(rz.RazerError):
            r.request(rz.SET_POLLING, b"\x01")  # 不带 write=True 不能发


# ---------------- ROG ----------------
class FakeRog:
    """ROG 厂商集合：报告 ID 0xEE（OpenRGB 的格式）；4 档 DPI 的 0x0412 回复。"""

    def __init__(self, pid=0x195C, rate_idx=3, rid=0xEE, asleep=False, accept=True):
        self.dpis = rog.MODELS[pid][1]
        self.rate_idx, self.rid, self.asleep, self.accept = rate_idx, rid, asleep, accept
        self.queue: list[bytes] = []
        self.sent: list[bytes] = []

    def open(self):
        return self

    def close(self):
        pass

    def write(self, data):
        if data[0] != self.rid:
            raise rog.hidio.HidError("报告 ID 不对")
        self.sent.append(bytes(data))
        raw = data[1:]
        cmd = raw[0] | raw[1] << 8
        out = bytearray(64)
        if self.asleep:
            out[0:2] = (0xFF, 0xAA)
        elif cmd == rog.CMD_GET_SETTINGS:
            out[0:2] = raw[0:2]
            pos = 12 if self.dpis == 4 else 8
            out[pos] = self.rate_idx
        elif cmd == rog.CMD_GET_PROFILE:
            out[0:2] = raw[0:2]
            out[10] = 1
            out[13:16] = bytes([1, 2, 3])
        elif cmd == rog.CMD_SET_SETTING:
            out[0:2] = raw[0:2]
            if raw[2] == self.dpis and self.accept:
                self.rate_idx = raw[4]
        self.queue.append(bytes([self.rid]) + bytes(out))

    def read(self, size, timeout_ms=None):
        return self.queue.pop(0) if self.queue else None


class RogTest(unittest.TestCase):
    def test_probe_report_id_then_read(self):
        dev = FakeRog()
        r = rog.Rog(dev, rog.MODELS[0x195C])
        self.assertEqual(r.polling(), 1000)
        self.assertEqual(r.report_id, 0xEE)
        self.assertEqual(r.profile(), (2, "1.02.03"))

    def test_set_polling_field_is_dpi_count(self):
        dev = FakeRog(pid=0x1846, rate_idx=3)  # Pugio：2 档 DPI
        r = rog.Rog(dev, rog.MODELS[0x1846])
        self.assertEqual(r.set_polling(500), (1000, 500))
        sets = [p for p in dev.sent if p[1:3] == bytes([0x51, 0x31])]
        self.assertEqual([p[1:6] for p in sets], [bytes([0x51, 0x31, 2, 0, 2])])
        self.assertNotIn(bytes([0x50, 0x03]), [p[1:3] for p in dev.sent], "不发保存命令")

    def test_rate_above_1000_clamped(self):
        dev = FakeRog(rate_idx=0)
        self.assertEqual(rog.Rog(dev, rog.MODELS[0x195C]).set_polling(8000), (125, 1000))

    def test_readback_mismatch(self):
        dev = FakeRog(accept=False)
        with self.assertRaises(rog.RogError):
            rog.Rog(dev, rog.MODELS[0x195C]).set_polling(125)

    def test_asleep(self):
        with self.assertRaises(rog.RogAsleep):
            rog.Rog(FakeRog(asleep=True), rog.MODELS[0x195C]).polling()

    def test_write_needs_confirmed_report_id_and_whitelist(self):
        r = rog.Rog(FakeRog(), rog.MODELS[0x195C])
        with self.assertRaises(rog.RogError):
            r.query(rog.CMD_SET_SETTING, b"\x04\x00\x03", write=True)
        with self.assertRaises(rog.RogError):
            r.query(0x0350)  # 保存：不在白名单

    def test_unknown_model_and_omni_not_matched(self):
        col = {"vid": 0x0B05, "usage_page": 0xFF01, "usage": 1, "out_len": 65, "in_len": 65, "feature_len": 0, "path": "x"}
        self.assertTrue(drivers.RogDriver().match({"vid": 0x0B05, "pid": 0x195C, "collections": [col]}))
        self.assertFalse(drivers.RogDriver().match({"vid": 0x0B05, "pid": 0x1ACE, "collections": [col]}))
        self.assertFalse(drivers.RogDriver().match({"vid": 0x0B05, "pid": 0x1234, "collections": [col]}))


# ---------------- 开关 / 注册表 ----------------
class GateTest(unittest.TestCase):
    def test_off_by_default_refuses(self):
        self.assertFalse(drivers.EXPERIMENTAL_WRITE)
        for d in (drivers.LogitechDriver(), drivers.RazerDriver(), drivers.RogDriver()):
            with self.assertRaises(drivers.NotVerified):
                d.set({}, "polling_rate", 1000)

    def test_on_allows_polling_only(self):
        with ExpOn():
            d = drivers.RazerDriver()
            self.assertTrue(d.can_write("polling_rate"))
            with self.assertRaises(drivers.NotVerified):
                d.set({}, "dpi", 800)

    def test_arctis_xbox_pids_supported(self):
        for pid in (0x12E0, 0x12E5, 0x225D):
            g = drivers.classify({"vid": 0x1038, "pid": pid, "manufacturer": "", "product": "", "collections": []})
            self.assertEqual((g["status"], g["category"]), ("supported", "audio"))

    def test_set_all_isolates_errors_and_skips_native(self):
        groups = [
            {"key": "a", "driver": "razer", "brand": "雷蛇 Razer", "product": "Viper"},
            {"key": "b", "driver": "logitech_hidpp", "brand": "罗技 Logitech", "product": "Receiver"},
            {"key": "c", "driver": "pulsar_x2cl", "brand": "Pulsar", "product": "X2"},
        ]
        with ExpOn(), patch.object(drivers.RazerDriver, "_write", side_effect=OSError("坏了")), \
                patch.object(drivers.LogitechDriver, "_write", return_value=[{"index": 1, "name": "G PRO", "old": 2000, "new": 1000}]):
            rows = drivers.set_all("polling_rate", 1000, groups)
        self.assertEqual([(r["key"], r.get("new"), "error" in r) for r in rows],
                         [("a#0", None, True), ("b#1", 1000, False)])


class ApplierGenericTest(unittest.TestCase):
    def test_remember_original_and_restore(self):
        import scene_switcher as core
        ap = core.Applier.__new__(core.Applier)
        rows1 = [{"key": "b#1", "label": "G PRO", "old": 2000, "new": 1000}]
        rows2 = [{"key": "b#1", "label": "G PRO", "old": 1000, "new": 500}]
        with ExpOn(), patch.object(drivers, "set_all", side_effect=[rows1, rows2]):
            ap._set_generic_polling(1000)
            ap._set_generic_polling(500)
        self.assertEqual(ap.generic_original, {"b#1": 2000})
        with patch.object(drivers, "scan", return_value=[]), \
                patch.object(drivers, "set_one", return_value=[{"old": 500, "new": 2000}]) as one:
            ap.restore_generic_polling()
        one.assert_called_once_with("b#1", "polling_rate", 2000, [])
        self.assertEqual(ap.generic_original, {})

    def test_off_does_nothing(self):
        import scene_switcher as core
        ap = core.Applier.__new__(core.Applier)
        with patch.object(drivers, "any_verified_models", return_value=False),                 patch.object(drivers, "set_all") as sa:
            ap._set_generic_polling(1000)
        sa.assert_not_called()

    def test_off_still_writes_verified_models_only(self):
        """「实验性写入」关着：真机验证过的型号（VERIFIED_MODELS）照样写，其他雷蛇 / 罗技不写。"""
        import scene_switcher as core
        ap = core.Applier.__new__(core.Applier)
        verified = patch.object(drivers.RazerDriver, "VERIFIED_MODELS", {"polling_rate": frozenset({(0x1532, 0x00AA)})})
        verified.start()
        self.addCleanup(verified.stop)
        groups = [{"key": "bm", "vid": 0x1532, "pid": 0x00AA, "driver": "razer", "brand": "雷蛇 Razer",
                   "product": "Razer Basilisk Mobile"},
                  {"key": "vp", "vid": 0x1532, "pid": 0x00C0, "driver": "razer", "brand": "雷蛇 Razer",
                   "product": "Razer Viper V3 Pro"},
                  {"key": "lg", "vid": 0x046D, "pid": 0xC547, "driver": "logitech_hidpp", "brand": "罗技",
                   "product": "Receiver"}]
        self.assertFalse(drivers.EXPERIMENTAL_WRITE)
        with patch.object(drivers, "scan", return_value=groups),                 patch.object(drivers.RazerDriver, "_write", return_value=[{"old": 1000, "new": 500}]) as w,                 patch.object(drivers.LogitechDriver, "_write") as lw:
            ap._set_generic_polling(500)
        w.assert_called_once_with(groups[0], "polling_rate", 500)
        lw.assert_not_called()
        self.assertEqual(ap.generic_original, {"bm#0": 1000})


class VerifiedModelTest(unittest.TestCase):
    def test_basilisk_mobile_is_supported_mouse(self):
        """Basilisk Mobile 参与适配通过后正式支持：走鼠标卡片，不进「其他外设」、不走通用写入。"""
        cols = [{"path": "", "vid": 0x1532, "pid": 0x00D4, "usage_page": 1, "usage": 2, "in_len": 9, "out_len": 0,
                 "feature_len": 91},
                {"path": "", "vid": 0x1532, "pid": 0x00D4, "usage_page": 1, "usage": 6, "in_len": 16, "out_len": 2,
                 "feature_len": 0}]
        g = drivers.classify({"vid": 0x1532, "pid": 0x00D4, "manufacturer": "Razer",
                              "product": "Razer Basilisk Mobile", "collections": cols})
        self.assertEqual((g["category"], g["status"], g["driver"]), ("mouse", "supported", "razer_native"))
        other = drivers.classify({"vid": 0x1532, "pid": 0x00C0, "manufacturer": "Razer",
                                  "product": "Razer Viper V3 Pro", "collections": [dict(c, pid=0xC0) for c in cols]})
        self.assertEqual((other["status"], other["driver"]), ("readonly", "razer"))
        self.assertEqual(drivers.writable_groups("polling_rate", [g]), [])

    def test_verified_models_make_partial(self):
        cols = [{"path": "", "vid": 0x1532, "pid": 0x00AA, "usage_page": 1, "usage": 2, "in_len": 9, "out_len": 0,
                 "feature_len": 91}]
        with patch.object(drivers.RazerDriver, "VERIFIED_MODELS", {"polling_rate": frozenset({(0x1532, 0x00AA)})}):
            g = drivers.classify({"vid": 0x1532, "pid": 0x00AA, "manufacturer": "Razer",
                                  "product": "Razer Test Mouse", "collections": cols})
            self.assertEqual(g["status"], "partial")
            d = drivers.RazerDriver()
            self.assertTrue(d.can_write("polling_rate", g))
            with self.assertRaises(drivers.NotVerified):
                d.set(g, "dpi", 800)


if __name__ == "__main__":
    unittest.main()
