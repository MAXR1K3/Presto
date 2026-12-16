"""新品牌框架：品牌识别、设备归组、罗技 HID++ / 雷蛇报告的打包与解析、未验证写入被拒绝。不碰硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drivers  # noqa: E402
import hidio  # noqa: E402
import logitech_hidpp as lg  # noqa: E402
import razer_hid as rz  # noqa: E402


def col(vid, pid, page, usage, inn=0, out=0, feat=0, product="", mfr="", mi=1, inst="8&abc&0&0000"):
    return {"path": rf"\\?\hid#vid_{vid:04x}&pid_{pid:04x}&mi_{mi:02d}&col01#{inst}#{{guid}}",
            "vid": vid, "pid": pid, "usage_page": page, "usage": usage, "in_len": inn, "out_len": out,
            "feature_len": feat, "manufacturer": mfr, "product": product, "serial": ""}


class BrandTest(unittest.TestCase):
    def test_vid_and_keywords(self):
        self.assertEqual(drivers.brand_of(0x046D), "罗技 Logitech")
        self.assertEqual(drivers.brand_of(0x1532), "雷蛇 Razer")
        self.assertEqual(drivers.brand_of(0x258A, "", "VXE R1 Pro"), "VXE")  # 关键词优先于芯片厂 VID
        self.assertEqual(drivers.brand_of(0x258A), "中颖 SinoWealth 方案")
        self.assertEqual(drivers.brand_of(0x9999, "Attack Shark", "X3"), "Attack Shark")
        self.assertEqual(drivers.brand_of(0x9999, "", ""), "未知品牌")

    def test_category(self):
        self.assertEqual(drivers.category_of([], "PRO X Wireless Gaming Headset"), "audio")
        nkro = [col(1, 1, 1, 6, inn=33), col(1, 1, 1, 2, inn=6)]
        self.assertEqual(drivers.category_of(nkro), "keyboard")
        self.assertEqual(drivers.category_of([col(1, 1, 1, 2, inn=8), col(1, 1, 1, 6, inn=9)]), "mouse")
        self.assertEqual(drivers.category_of([col(1, 1, 0xFF72, 0xA1)]), "other")


class GroupingTest(unittest.TestCase):
    def test_collections_of_one_device_grouped(self):
        cols = [col(0x046D, 0xC547, 1, 2, inn=8, mi=0, product="USB Receiver", inst="8&a1&0&0000"),
                col(0x046D, 0xC547, 0xFF00, 2, inn=20, out=20, mi=2, product="USB Receiver", inst="8&a1&0&0002"),
                col(0x1532, 0x00C0, 1, 2, inn=8, feat=91, mi=0, product="Razer Viper V3 Pro")]
        groups = [drivers.classify(g) for g in drivers.group_collections(cols)]
        self.assertEqual(len(groups), 2)
        by = {g["vid"]: g for g in groups}
        self.assertEqual(len(by[0x046D]["collections"]), 2)
        self.assertEqual(by[0x046D]["status"], "readonly")
        self.assertEqual(by[0x046D]["driver"], "logitech_hidpp")
        self.assertEqual(by[0x1532]["driver"], "razer")

    def test_native_devices_supported(self):
        g = drivers.classify(drivers.group_collections([col(0x5249, 0xA203, 0xFF43, 0x46, 65, 65)])[0])
        self.assertEqual((g["status"], g["category"]), ("supported", "keyboard"))

    def test_unknown_unsupported_and_diagnostics_hide_serial(self):
        c = col(0x3554, 0xF58A, 1, 2, inn=8, product="VXE R1 Pro")
        c["serial"] = "SECRET123456"
        g = drivers.classify(drivers.group_collections([c])[0])
        self.assertEqual(g["status"], "unsupported")
        text = drivers.diagnostics_text([g])
        self.assertIn("VID 3554", text)
        self.assertNotIn("SECRET", text)

    def test_interface_number(self):
        self.assertEqual(hidio.interface_number(r"\\?\hid#vid_3710&pid_5406&mi_01&col05#x#{g}"), 1)
        self.assertIsNone(hidio.interface_number(r"\\?\hid#vid_05a7&pid_40fe#x#{g}"))


class WriteGateTest(unittest.TestCase):
    def test_unverified_write_refused(self):
        for d in drivers.DRIVERS:
            if d.status == "readonly":
                self.assertFalse(d.WRITE_VERIFIED, f"{d.id} 未经真机验证不应开放写入")
                with self.assertRaises(drivers.NotVerified):
                    d.set({}, "polling_rate", 1000)

    def test_razer_rejects_non_read_commands(self):
        r = rz.Razer.__new__(rz.Razer)
        with self.assertRaises(rz.RazerError):
            r._once(0x1F, (0x00, 0x05, 0x01), b"\x01")  # 设置轮询率：不在白名单
        self.assertTrue(all(c[1] & 0x80 for c in rz.READ_COMMANDS), "白名单里只能有读取命令")


class HidppTest(unittest.TestCase):
    def test_build_request(self):
        r = lg.build_request(0xFF, 0x00, 0, bytes([0x80, 0x60]))
        self.assertEqual(len(r), 20)
        self.assertEqual(r[:6], bytes([0x11, 0xFF, 0x00, 0x0B, 0x80, 0x60]))

    def test_parse_ok_error_and_foreign(self):
        ok = bytes([0x11, 0x01, 0x05, 0x1B, 0x48, 0x00]) + bytes(14)
        self.assertEqual(lg.parse_reply(ok, 0x01, 0x05, 1)[0], "ok")
        self.assertEqual(lg.parse_reply(ok, 0x01, 0x05, 1)[1][0], 0x48)
        err = bytes([0x11, 0x01, 0xFF, 0x05, 0x1B, 0x02]) + bytes(14)
        self.assertEqual(lg.parse_reply(err, 0x01, 0x05, 1), ("err", 0x02))
        err1 = bytes([0x10, 0x01, 0x8F, 0x00, 0x1B, 0x09, 0x00])
        self.assertEqual(lg.parse_reply(err1, 0x01, 0x00, 1), ("err1", 0x09))  # HID++ 1.0 错误单独标出
        other_sw = bytes([0x11, 0x01, 0x05, 0x1A, 0x48]) + bytes(15)
        self.assertIsNone(lg.parse_reply(other_sw, 0x01, 0x05, 1))
        self.assertIsNone(lg.parse_reply(ok, 0x02, 0x05, 1))  # 别的设备号

    def test_rates_and_battery(self):
        self.assertEqual(lg.rates_from_8060_flags(0b10001011), [125, 250, 500, 1000])
        self.assertEqual(lg.rates_from_8061_flags(0b1111111), [125, 250, 500, 1000, 2000, 4000, 8000])
        self.assertEqual(lg.parse_unified_battery(bytes([72, 4, 1, 1])), {"percent": 72, "charging": True, "full": False})
        self.assertEqual(lg.parse_battery_status(bytes([90, 50, 3]))["full"], True)

    def test_collection_choice_prefers_long(self):
        cols = [col(0x046D, 0xC547, 0xFF00, 1, 7, 7), col(0x046D, 0xC547, 0xFF00, 2, 20, 20)]
        self.assertEqual(lg.hidpp_collections(cols)[0]["out_len"], 20)
        self.assertEqual(lg.hidpp_collections([col(0x1038, 1, 0xFF00, 1, 64, 64)]), [])


class RazerTest(unittest.TestCase):
    def test_build_report_and_crc(self):
        r = rz.build_report(0x1F, rz.GET_BATTERY)
        self.assertEqual(len(r), 90)
        self.assertEqual(r[1], 0x1F)
        self.assertEqual((r[5], r[6], r[7]), (0x02, 0x07, 0x80))
        self.assertEqual(r[88], 0x02 ^ 0x07 ^ 0x80)

    def test_parse(self):
        reply = bytearray(rz.build_report(0x1F, rz.GET_POLLING))
        reply[0] = rz.ST_OK
        reply[8] = 0x01
        st, args = rz.parse_reply(bytes(reply), rz.GET_POLLING)
        self.assertEqual(st, rz.ST_OK)
        self.assertEqual(rz.parse_polling(args), 1000)
        self.assertEqual(rz.parse_reply(bytes(reply), rz.GET_BATTERY)[0], -1)
        self.assertEqual(rz.parse_hyperpolling(bytes([0x00, 0x02]) + bytes(78)), 4000)

    def test_control_collection(self):
        cols = [col(0x1532, 0xC0, 1, 2, 8, 0, 91, mi=0), col(0x1532, 0xC0, 0xFF00, 1, 0, 0, 91, mi=3),
                col(0x1532, 0xC0, 1, 6, 9, 2, 0, mi=1)]
        got = rz.control_collections(cols)
        self.assertEqual([c["usage_page"] for c in got], [0xFF00, 1])


if __name__ == "__main__":
    unittest.main()
