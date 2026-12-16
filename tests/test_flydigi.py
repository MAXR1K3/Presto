"""飞智手柄：经飞智空间站后台服务的管道协议、并进手柄列表、按场景切板载配置。全部 mock，不连真服务。"""
import os
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flydigi  # noqa: E402
import gamepad  # noqa: E402
import scene_switcher as core  # noqa: E402


def device_msg(name="VADER 4 PRO", code="f4", uid="17213738d62b234330ffffffff", connected=True, battery=4):
    return (flydigi.enc_str(1, name) + flydigi.enc_int(2, 1) + flydigi.enc_int(3, 2) + flydigi.enc_str(4, code)
            + flydigi.enc_str(7, uid) + flydigi.enc_int(8, int(connected)) + flydigi.enc_int(9, battery)
            + flydigi.enc_str(10, "6.9.3.3"))


def config_msg(i, title, active):
    return flydigi.enc_int(1, i) + flydigi.enc_str(2, title) + flydigi.enc_int(4, int(active))


def configs_msg(cur, titles=("默认", "FPS", "赛车", "动作")):
    return flydigi.enc_int(1, 1) + b"".join(flydigi.enc_msg(3, config_msg(i, t, i == cur))
                                            for i, t in enumerate(titles))


class ProtocolTest(unittest.TestCase):
    def test_commands_match_space_station(self):
        # 飞智空间站界面日志：{"cmdId":4097}
        self.assertEqual(flydigi.command(4097), bytes([0x08, 0x81, 0x20]))
        # {"cmdId":4115,"category":1,"deviceCode":"f4","uid":"…","cfgId":3}
        raw = flydigi.decode(flydigi.command(flydigi.CMD_APPLY_ONBOARD, apply=("f4", "abc", 3)))
        self.assertEqual((raw[1], raw[2]), ([4115], [1]))
        p = flydigi.decode(raw[8][0])
        self.assertEqual((p[1], p[2], p[3]), ([b"f4"], [b"abc"], [3]))
        d = flydigi.decode(flydigi.decode(flydigi.command(flydigi.CMD_DETAIL, detail=("f4", "abc")))[4][0])
        self.assertEqual((d[1], d[2]), ([b"f4"], [b"abc"]))

    def test_cfg_zero_is_still_a_field_value(self):
        # 配置 1 = 飞智编号 0：protobuf 默认值不写，服务那边读出来也是 0
        p = flydigi.decode(flydigi.decode(flydigi.command(flydigi.CMD_APPLY_ONBOARD, apply=("f4", "u", 0)))[8][0])
        self.assertNotIn(3, p)

    def test_frame(self):
        f = flydigi.frame(b"\x08\x01")
        self.assertEqual(f, b"FDG_PROTOCOL\n" + struct.pack("<i", 2) + b"\x08\x01")

    def test_real_empty_reply(self):
        # 2026-12-04 真机：手柄关着时 GetConnectedDevices 的回复
        r = flydigi.parse_result(bytes.fromhex("08812010012a00"))
        self.assertEqual(r, {"cmd": 4097, "ok": True, "code": 0, "devices": []})

    def test_devices_and_detail(self):
        devs = flydigi.enc_int(1, 4097) + flydigi.enc_int(2, 1) + flydigi.enc_msg(5, flydigi.enc_msg(1, device_msg()))
        r = flydigi.parse_result(devs)
        d = r["devices"][0]
        self.assertEqual((d["name"], d["code"], d["connected"], d["battery"], d["connect"], d["firmware"]),
                         ("VADER 4 PRO", "f4", True, 4, 2, "6.9.3.3"))
        ctl = flydigi.enc_msg(1, device_msg())
        det = flydigi.enc_int(1, 4099) + flydigi.enc_int(2, 1) + flydigi.enc_msg(
            7, flydigi.enc_msg(1, ctl) + flydigi.enc_msg(6, configs_msg(3)))
        r = flydigi.parse_result(det)
        self.assertEqual([c["title"] for c in r["configs"]], ["默认", "FPS", "赛车", "动作"])
        self.assertEqual([c["id"] for c in r["configs"] if c["active"]], [3])
        self.assertEqual(r["device"]["uid"], "17213738d62b234330ffffffff")

    def test_battery(self):
        self.assertEqual([flydigi.battery_pct(i) for i in range(7)], [None, 20, 40, 60, 80, 100, None])


class FakePipe:
    """按命令回结果的假管道：记下发出去的命令。"""
    def __init__(self, cur=3, battery=4, connected=True, apply_to=None):
        self.cur, self.battery, self.connected, self.sent = cur, battery, connected, []
        self.apply_to = apply_to

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def call(self, payload, want, timeout=3.0):
        c = flydigi.decode(payload)
        self.sent.append(c[1][0])
        if want == flydigi.CMD_GET_DEVICES:
            return flydigi.parse_result(flydigi.enc_int(1, 4097) + flydigi.enc_int(2, 1) + flydigi.enc_msg(
                5, flydigi.enc_msg(1, device_msg(connected=self.connected, battery=self.battery))))
        if want == flydigi.CMD_DETAIL:
            return flydigi.parse_result(flydigi.enc_int(1, 4099) + flydigi.enc_int(2, 1) + flydigi.enc_msg(
                7, flydigi.enc_msg(6, configs_msg(self.cur))))
        if want == flydigi.CMD_APPLY_ONBOARD:
            cfg = flydigi.decode(c[8][0]).get(3, [0])[0]
            self.cur = cfg if self.apply_to is None else self.apply_to
            return flydigi.parse_result(flydigi.enc_int(1, 4115) + flydigi.enc_int(2, 1)
                                        + flydigi.enc_msg(8, configs_msg(self.cur)))
        raise AssertionError(want)


class ApiTest(unittest.TestCase):
    def setUp(self):
        flydigi._last_switch.clear()
        p = patch.multiple(flydigi, SWITCH_GAP=0, RETRY_AFTER=0)
        p.start()
        self.addCleanup(p.stop)

    def test_retry_once_when_pad_does_not_answer(self):
        """真机：刚换过配置时手柄不应答，服务回失败；隔一会儿再发一次就好。"""
        fake = FakePipe(cur=3)
        real = fake.call
        fails = []

        def flaky(payload, want, timeout=3.0):
            if want == flydigi.CMD_APPLY_ONBOARD and not fails:
                fails.append(1)
                return {"cmd": want, "ok": False, "code": 0}
            return real(payload, want, timeout)
        fake.call = flaky
        with patch.object(flydigi, "Pipe", return_value=fake):
            self.assertTrue(flydigi.set_profile(1))
        self.assertEqual((fake.cur, len(fails)), (0, 1))

    def test_waits_after_recent_switch(self):
        fake = FakePipe(cur=3)
        slept = []
        with patch.object(flydigi, "Pipe", return_value=fake), patch.object(flydigi, "SWITCH_GAP", 2.5),                 patch.object(flydigi.time, "sleep", side_effect=slept.append):
            flydigi.set_profile(1)
            flydigi.set_profile(4)
        self.assertEqual(len(slept), 1)
        self.assertGreater(slept[0], 2.0)
    def test_read_all(self):
        fake = FakePipe()
        with patch.object(flydigi, "Pipe", return_value=fake):
            out = flydigi.read_all()
        self.assertEqual((out[0]["current"], out[0]["battery"], len(out[0]["configs"])), (3, 4, 4))
        self.assertNotIn(flydigi.CMD_APPLY_ONBOARD, fake.sent)

    def test_set_profile_writes_once_and_checks(self):
        fake = FakePipe(cur=3)
        with patch.object(flydigi, "Pipe", return_value=fake):
            self.assertTrue(flydigi.set_profile(2))
            self.assertEqual(fake.cur, 1)
            fake.sent.clear()
            self.assertFalse(flydigi.set_profile(2))  # 已经是：不写
        self.assertNotIn(flydigi.CMD_APPLY_ONBOARD, fake.sent)

    def test_set_profile_readback_mismatch(self):
        with patch.object(flydigi, "Pipe", return_value=FakePipe(cur=3, apply_to=3)):
            with self.assertRaises(flydigi.FlydigiError):
                flydigi.set_profile(1)

    def test_set_profile_rejects_missing_slot(self):
        fake = FakePipe(cur=0)
        with patch.object(flydigi, "Pipe", return_value=fake):
            with self.assertRaises(flydigi.FlydigiError):
                flydigi.set_profile(6)
        self.assertNotIn(flydigi.CMD_APPLY_ONBOARD, fake.sent)

    def test_controller_off(self):
        with patch.object(flydigi, "Pipe", return_value=FakePipe(connected=False)):
            with self.assertRaises(flydigi.NoController):
                flydigi.set_profile(1)
            self.assertIsNone(flydigi.current_profile())


class MergeTest(unittest.TestCase):
    PAD = {"key": "k", "vid": 0x045E, "pid": 0x028E, "brand_key": "flydigi", "brand": "飞智", "name": "八爪鱼 4",
           "online": True, "xinput": True}

    def test_one_pad_one_service_device(self):
        fd = {"name": "VADER 4 PRO", "uid": "u", "connected": False, "battery": 0}
        out = gamepad.merge_flydigi([dict(self.PAD)], {"state": "ok", "list": [fd]})
        self.assertEqual((out[0]["fd"], out[0]["online"], out[0]["fd_state"]), (fd, False, "ok"))

    def test_service_busy(self):
        out = gamepad.merge_flydigi([dict(self.PAD)], {"state": "busy"})
        self.assertEqual(out[0]["fd_state"], "busy")
        self.assertNotIn("fd", out[0])

    def test_service_only_device(self):
        out = gamepad.merge_flydigi([], {"state": "ok", "list": [
            {"name": "APEX 4", "uid": "x", "code": "a4", "connected": True, "connect": 3}]})
        self.assertEqual((out[0]["name"], out[0]["mode"], out[0]["brand_key"]), ("黑武士 4", "蓝牙", "flydigi"))


class ApplierTest(unittest.TestCase):
    @staticmethod
    def raw(**scene):
        return {"default": {}, "scene": [dict({"name": "游戏", "processes": ["game.exe"]}, **scene)]}

    def test_validation_and_toml(self):
        for bad in (0, 9, True, "2"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                core.parse_config(self.raw(pad_profile=bad))
        import tomllib
        self.assertEqual(tomllib.loads(core.dump_config(self.raw(pad_profile=4)))["scene"][0]["pad_profile"], 4)

    def test_scene_switch_and_back(self):
        cfg = core.parse_config(self.raw(pad_profile=3))
        ap = core.Applier(cfg, dry_run=True)  # 演示模式：启动时的配置记为 1
        self.assertEqual(ap.baseline["pad_profile"], 1)
        res = ap.apply(cfg.scenes[0], "game.exe")
        self.assertIn({"key": "pad_profile", "old": 1, "new": 3, "ok": True, "error": None}, res)
        res = ap.apply(cfg.default, "explorer.exe")
        self.assertIn({"key": "pad_profile", "old": 3, "new": 1, "ok": True, "error": None}, res)

    def test_set_goes_through_service(self):
        ap = core.Applier(core.parse_config(self.raw(pad_profile=3)), dry_run=True)
        ap.dry_run = False
        fake = FakePipe(cur=0)
        with patch.object(flydigi, "Pipe", return_value=fake):
            ap._set("pad_profile", 3)
        self.assertEqual(fake.cur, 2)

    def test_restore_on_exit(self):
        cfg = core.parse_config({"default": {}, "scene": [{"name": "游戏", "processes": ["g.exe"], "pad_profile": 2}]})
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        ap.original = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0, "key_repeat_speed": 31}
        ap.baseline["pad_profile"] = 4
        ap.current["pad_profile"] = 2
        written = []
        with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", lambda r: None),                 patch.object(ap, "_set", lambda k, v: written.append((k, v))):
            ap.restore()
        self.assertIn(("pad_profile", 4), written)

    def test_busy_or_off_is_skipped(self):
        ap = core.Applier(core.parse_config(self.raw(pad_profile=2)), dry_run=True)
        ap.dry_run = False
        for exc in (flydigi.ServiceBusy("飞智空间站开着"), flydigi.ServiceMissing("飞智空间站没运行")):
            with self.subTest(exc=exc), patch.object(flydigi, "Pipe", side_effect=exc):
                with self.assertRaises(core.Skipped):
                    ap._set("pad_profile", 2)
        with patch.object(flydigi, "Pipe", return_value=FakePipe(connected=False)):
            with self.assertRaises(core.Skipped):
                ap._set("pad_profile", 2)

    def test_controller_back_on_rewrites(self):
        """手柄关机期间可能在手柄上换过配置：开机后（hotplug）忘掉当前值，下次应用以手柄实际为准。"""
        cfg = core.parse_config(self.raw(pad_profile=2))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        ap.current["pad_profile"] = 2
        ap._pad_seen = False
        with patch.object(core.Applier, "_pad_present", staticmethod(lambda: True)),                 patch.object(core.Applier, "_mic_present", staticmethod(lambda: False)):
            self.assertTrue(ap.device_changed(cfg))
        self.assertNotIn("pad_profile", ap.current)


if __name__ == "__main__":
    unittest.main()
