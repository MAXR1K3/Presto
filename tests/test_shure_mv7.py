"""Shure MV7+：报文打包 / 校验和对照公开资料里的样本，模拟设备走完整读写流程，写入门禁。不碰硬件。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import drivers  # noqa: E402
import shure_mv7 as mv  # noqa: E402

# jacoblbagent/mv7plus-dashboard test/go-vectors.txt 里的请求报文（去掉补零）
VECTORS = {
    "get_gain": (0x11, mv.CMD_GET, "00 01 02", "01 10 11 22 11 03 08 08 70 08 01 02 02 00 01 02 7d cb"),
    "set_gain_2450": (0x13, mv.CMD_SET, "00 01 02 09 92", "01 12 11 22 13 00 08 0a 70 0a 02 02 02 00 01 02 09 92 20 44"),
    "set_mute_on": (0x14, mv.CMD_SET, "00 01 04 01", "01 11 11 22 14 00 08 09 70 09 02 02 02 00 01 04 01 ff 55"),
    "set_mix_60": (0x19, mv.CMD_SET, "00 01 86 3c", "01 11 11 22 19 00 08 09 70 09 02 02 02 00 01 86 3c c3 e7"),
    "set_tone_-40": (0x15, mv.CMD_SET, "00 02 04 ff d8", "01 12 11 22 15 00 08 0a 70 0a 02 02 02 00 02 04 ff d8 34 64"),
    "lock_get_led": (0x16, mv.CMD_LOCK_GET, "0c 00 a4", "01 10 11 22 16 03 08 08 70 08 01 02 01 0c 00 a4 1b 7f"),
    "confirm": (0x18, mv.CMD_CONFIRM, "", "01 0d 11 22 18 03 08 05 70 05 01 00 00 db 83"),
}


def hx(s: str) -> bytes:
    return bytes.fromhex(s.replace(" ", ""))


class FakeMv7:
    """照资料写的 MV7+：读功能 / 读识别信息有回复；写要等确认包才生效，生效后主动发确认应答 + 写回显。"""

    def __init__(self, **values):
        self.values = {"gain": 2450, "mute": 0, "auto_level": 0, "monitor_mix": 60, "playback": 80,
                       "high_pass": 1, "limiter": 1, "compressor": 2, "denoiser": 0, "popper": 1, "tone": -40,
                       "reverb_output": 0, "reverb_type": 2, "reverb_intensity": 40, "reverb_monitor": 1}
        self.values.update(values)
        self.ident = {0x12: "Shure MV7+", 0x09: "1.6.0"}
        self.queue: list[bytes] = []
        self.sent: list[bytes] = []
        self.pending = None
        self.silent = set()

    def reply(self, cmd: bytes, payload: bytes) -> None:
        self.queue.append(mv.build_frame(0x00, cmd, payload))

    def write(self, data: bytes) -> None:
        self.sent.append(bytes(data))
        f = mv.parse_frame(data)
        assert f is not None, "发出去的报文校验和不对"
        by_addr = {(p, a): k for k, (p, a, *_) in mv.FEATURES.items()}
        if f["cmd"] == mv.CMD_GET:
            k = by_addr[(f["prefix"], f["addr"])]
            if k not in self.silent:
                self.reply(mv.R_GET, bytes([f["prefix"]]) + f["addr"] + mv.encode_value(k, self.values[k]))
        elif f["cmd"] == mv.CMD_LOCK_GET:
            s = self.ident[f["addr"][1]].encode()
            self.reply(mv.R_LOCK_GET, bytes([0x00]) + f["addr"] + len(s + b"xx").to_bytes(2, "big") + s)
        elif f["cmd"] == mv.CMD_SET:
            self.pending = (by_addr[(f["prefix"], f["addr"])], f["value"], f)
        elif f["cmd"] == mv.CMD_CONFIRM and self.pending:
            k, raw, sf = self.pending
            self.pending = None
            self.reply(mv.R_CONFIRM, b"")
            new = mv.decode_value(k, raw)
            if new != self.values[k]:
                self.values[k] = new
                self.reply(mv.R_SET_ECHO, bytes([sf["prefix"]]) + sf["addr"] + raw)

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        return self.queue.pop(0) if self.queue else None


class FrameTest(unittest.TestCase):
    def test_crc_check_value(self):
        self.assertEqual(mv.crc16(b"123456789"), 0xBB3D)  # CRC-16/ARC 标准校验值

    def test_frames_match_published_vectors(self):
        for name, (seq, cmd, payload, want) in VECTORS.items():
            got = mv.build_frame(seq, cmd, hx(payload))
            self.assertEqual(len(got), 64, name)
            self.assertEqual(got[:len(hx(want))].hex(" "), want, name)
            self.assertFalse(any(got[len(hx(want)):]), name)

    def test_parse_rejects_bad_crc_and_foreign(self):
        good = mv.build_frame(1, mv.R_GET, hx("00 01 02 09 92"))
        f = mv.parse_frame(good)
        self.assertEqual((f["cmd"], f["prefix"], f["addr"], f["value"]), (mv.R_GET, 0, b"\x01\x02", b"\x09\x92"))
        bad = bytearray(good)
        bad[17] ^= 1
        self.assertIsNone(mv.parse_frame(bytes(bad)))
        self.assertIsNone(mv.parse_frame(b"\x02" + good[1:]))
        self.assertIsNone(mv.parse_frame(None))

    def test_values(self):
        self.assertEqual(mv.encode_value("gain", 2450), b"\x09\x92")
        self.assertEqual(mv.encode_value("tone", -40), b"\xff\xd8")
        self.assertEqual(mv.decode_value("tone", b"\xff\xd8"), -40)
        with self.assertRaises(ValueError):
            mv.encode_value("gain", 3700)
        self.assertEqual(mv.decode_string(hx("00 0c") + b"Shure MV7+"), "Shure MV7+")

    def test_control_collection_by_length(self):
        def c(page, inn, out):
            return {"vid": mv.VID, "pid": mv.PID, "usage_page": page, "usage": 1, "in_len": inn, "out_len": out,
                    "feature_len": 0, "path": "x"}
        cols = [c(0x000B, 2, 2), c(0xFF99, 3, 0), c(0xFF01, 64, 64)]
        self.assertEqual(mv.control_collection(cols)["usage_page"], 0xFF01)
        self.assertIsNone(mv.control_collection(cols[:2]))


class DeviceTest(unittest.TestCase):
    def setUp(self):
        p = patch.multiple(mv, READ_TIMEOUT_MS=30, ACK_DRAIN_MS=5)
        p.start()
        self.addCleanup(p.stop)

    def test_read_all(self):
        st = mv.Mv7(FakeMv7()).read_all()
        self.assertEqual((st["name"], st["firmware"]), ("Shure MV7+", "1.6.0"))
        self.assertEqual((st["gain"], st["tone"], st["playback"], st["compressor"]), (2450, -40, 80, 2))
        self.assertEqual(st["errors"], {})
        st["present"] = True
        self.assertEqual(mv.describe(st), "增益 24.5 dB · 监听 60%")
        self.assertEqual(mv.describe(dict(st, auto_level=1, mute=1)), "自动电平 · 已静音 · 监听 60%")

    def test_missing_reply_recorded_not_fatal(self):
        dev = FakeMv7()
        dev.silent = {"denoiser"}
        st = mv.Mv7(dev).read_all()
        self.assertNotIn("denoiser", st)
        self.assertIn("denoiser", st["errors"])
        self.assertEqual(st["gain"], 2450)

    def test_monitor_and_playback_share_address(self):
        """监听混音和回放音量地址相同，靠前缀区分：回复配对不能串。"""
        m = mv.Mv7(FakeMv7(monitor_mix=30, playback=90))
        self.assertEqual((m.get("monitor_mix"), m.get("playback")), (30, 90))

    def test_only_known_reads_sent(self):
        dev = FakeMv7()
        mv.Mv7(dev).read_all()
        for p in dev.sent:
            f = mv.parse_frame(p)
            self.assertIn(f["cmd"], (mv.CMD_GET, mv.CMD_LOCK_GET))
            if f["cmd"] == mv.CMD_LOCK_GET:  # 只读名字 / 固件号；绝不读 0C 00 A6
                self.assertEqual((f["prefix"], f["addr"][0]), (0x00, 0x00))
                self.assertIn(f["addr"][1], mv.IDENTITY.values())

    def test_write_only_verified_items(self):
        dev = FakeMv7()
        for k in mv.WRITABLE - mv.WRITE_VERIFIED:
            with self.assertRaises(mv.Mv7Error, msg=k):
                mv.Mv7(dev).set(k, 1)
        self.assertFalse([p for p in dev.sent if mv.parse_frame(p)["cmd"] == mv.CMD_SET])

    def test_write_whitelist(self):
        with patch.object(mv, "WRITE_VERIFIED", frozenset(mv.FEATURES)):
            for k in ("mute",):
                with self.assertRaises(mv.Mv7Error, msg=k):
                    mv.Mv7(FakeMv7()).set(k, 0)
        self.assertLessEqual(mv.WRITE_VERIFIED, mv.WRITABLE)

    def test_set_with_confirm_and_readback(self):
        with patch.object(mv, "WRITE_VERIFIED", mv.WRITABLE):
            dev = FakeMv7()
            m = mv.Mv7(dev)
            self.assertTrue(m.set("gain", 3000))
            self.assertEqual(dev.values["gain"], 3000)
            cmds = [mv.parse_frame(p)["cmd"] for p in dev.sent]
            i = cmds.index(mv.CMD_SET)
            self.assertEqual(cmds[i + 1], mv.CMD_CONFIRM, "写入后必须紧跟确认包")
            self.assertEqual(m.get("compressor"), 2, "确认应答 / 写回显被读掉，后面的读取不拿错回复")
            n = len(dev.sent)
            self.assertFalse(m.set("gain", 3000), "值相同不写")
            self.assertEqual([mv.parse_frame(p)["cmd"] for p in dev.sent[n:]], [mv.CMD_GET])

    def test_sequence_increments_and_wraps(self):
        dev = FakeMv7()
        m = mv.Mv7(dev)
        m.seq = 0xFE
        m.get("gain"), m.get("mute")
        self.assertEqual([p[4] for p in dev.sent], [0xFF, 0x00])


class DriverTableTest(unittest.TestCase):
    def test_mv7_recognised_as_partial_mic(self):
        cols = [{"path": r"\\?\hid#vid_14ed&pid_1019&mi_00&col02#8&x&0&0001#{g}", "vid": 0x14ED, "pid": 0x1019,
                 "usage_page": 0xFF01, "usage": 1, "in_len": 64, "out_len": 64, "feature_len": 0,
                 "manufacturer": "Shure Inc", "product": "Shure MV7+", "serial": ""}]
        g = drivers.classify(drivers.group_collections(cols)[0])
        self.assertEqual((g["driver"], g["status"], g["category"]), ("shure_mv7", "partial", "audio"))
        text = drivers.reading_text({"present": True, "gain": 2450, "auto_level": 0, "monitor_mix": 60})
        self.assertEqual(text, "增益 24.5 dB · 监听 60%")


class SceneTest(unittest.TestCase):
    """场景字段 mic_monitor_mix：校验、启动时的值、切换、离开恢复、没插跳过。"""

    def raw(self, **sc):
        return {"default": {"polling_rate": 1000}, "scene": [{"name": "开黑", "processes": ["v.exe"], **sc}]}

    def test_only_verified_items_are_scene_keys(self):
        import scene_switcher as core
        self.assertTrue({spec[0] for spec in core.MIC_KEYS.values()} <= mv.WRITE_VERIFIED)

    def test_validate(self):
        import scene_switcher as core
        self.assertEqual(core.parse_config(self.raw(mic_monitor_mix=0)).scenes[0].settings["mic_monitor_mix"], 0)
        for bad in (-1, 101, True, "50", 50.5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                core.parse_config(self.raw(mic_monitor_mix=bad))

    def test_apply_and_leave(self):
        import scene_switcher as core
        cfg = core.parse_config(self.raw(mic_monitor_mix=40))
        ap = core.Applier(cfg, dry_run=True)
        self.assertEqual(ap.baseline["mic_monitor_mix"], 85)
        self.assertIn({"key": "mic_monitor_mix", "old": 85, "new": 40, "ok": True, "error": None},
                      ap.apply(cfg.scenes[0], "v.exe"))
        self.assertIn({"key": "mic_monitor_mix", "old": 40, "new": 85, "ok": True, "error": None},
                      ap.apply(cfg.default, "explorer.exe"))

    def test_baseline_zero_kept(self):
        """启动时监听是 0 也要记下来（0 不能当成「没读到」）。"""
        import scene_switcher as core
        cfg = core.parse_config(self.raw(mic_monitor_mix=40))
        ap = core.Applier(cfg, dry_run=True)
        ap.baseline.pop("mic_monitor_mix")
        ap._baseline_tried.discard("mic_monitor_mix")
        ap.dry_run = False
        with patch.object(core.Applier, "_read_mic", staticmethod(lambda f: 0)):
            ap.capture_baseline(cfg)
        self.assertEqual(ap.baseline["mic_monitor_mix"], 0)

    def test_restore_on_exit(self):
        import scene_switcher as core
        cfg = core.parse_config(self.raw(mic_monitor_mix=40))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        ap.original = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0, "key_repeat_speed": 31}
        ap.baseline["mic_monitor_mix"], ap.current["mic_monitor_mix"] = 0, 40
        written = []
        with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", lambda r: None), \
                patch.object(ap, "_set", lambda k, v: written.append((k, v))):
            ap.restore()
        self.assertIn(("mic_monitor_mix", 0), written)

    def test_missing_mic_skipped(self):
        import scene_switcher as core
        cfg = core.parse_config(self.raw(mic_monitor_mix=40))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        with patch.object(mv, "find", lambda: None):
            with self.assertRaises(core.Skipped):
                ap._set("mic_monitor_mix", 40)

    def test_set_goes_through_device(self):
        import scene_switcher as core
        cfg = core.parse_config(self.raw(mic_monitor_mix=40))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        dev = FakeMv7(monitor_mix=85)
        dev.open = lambda: dev
        dev.close = lambda: None
        with patch.object(mv, "find", lambda: {"path": "x"}), patch.object(mv.hidio, "HidDevice", lambda *a, **k: dev), \
                patch.multiple(mv, READ_TIMEOUT_MS=30, ACK_DRAIN_MS=5):
            ap._set("mic_monitor_mix", 40)
        self.assertEqual(dev.values["monitor_mix"], 40)


class MicSettingsSceneTest(unittest.TestCase):
    """增益 / 自动电平 / 低切 / 限幅器 / 压缩器 / 降噪 的场景字段。"""

    def raw(self, **sc):
        return {"default": {"polling_rate": 1000}, "scene": [{"name": "直播", "processes": ["obs64.exe"], **sc}]}

    def core(self):
        import scene_switcher as core
        return core

    def test_validate(self):
        core = self.core()
        ok = dict(mic_gain=24.5, mic_auto_level=False, mic_high_pass=150, mic_limiter=True,
                  mic_compressor="heavy", mic_denoiser=False)
        st = core.parse_config(self.raw(**ok)).scenes[0].settings
        self.assertEqual({k: v for k, v in st.items() if k.startswith('mic_')}, ok)
        for k, bad in (("mic_gain", 24.3), ("mic_gain", 37), ("mic_gain", True), ("mic_auto_level", 1),
                       ("mic_high_pass", 100), ("mic_high_pass", True), ("mic_compressor", "max"), ("mic_denoiser", "on")):
            with self.subTest(k=k, bad=bad), self.assertRaises(ValueError):
                core.parse_config(self.raw(**{k: bad}))

    def test_round_trip_through_toml(self):
        core = self.core()
        raw = self.raw(mic_gain=20.5, mic_compressor="light")
        st = core.parse_config(__import__("tomllib").loads(core.dump_config(raw))).scenes[0].settings
        self.assertEqual({k: v for k, v in st.items() if k.startswith("mic_")}, {"mic_gain": 20.5, "mic_compressor": "light"})

    def test_conversions(self):
        K = self.core().MIC_KEYS
        self.assertEqual(K["mic_gain"][1](24.5), 2450)
        self.assertEqual(K["mic_gain"][2](1450), 14.5)
        self.assertEqual((K["mic_high_pass"][1](150), K["mic_high_pass"][2](1)), (2, 75))
        self.assertEqual((K["mic_compressor"][1]("heavy"), K["mic_compressor"][2](0)), (3, "off"))
        self.assertEqual((K["mic_denoiser"][1](True), K["mic_denoiser"][2](0)), (1, False))

    def test_baseline_read_from_device_values(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_gain=20.0, mic_compressor="heavy", mic_high_pass=150))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        for k in ("mic_gain", "mic_compressor", "mic_high_pass"):
            ap.baseline.pop(k)
            ap._baseline_tried.discard(k)
        raw = {"gain": 1450, "compressor": 2, "high_pass": 1}
        with patch.object(mv, "read_feature", lambda f: raw[f]):
            ap.capture_baseline(cfg)
        self.assertEqual((ap.baseline["mic_gain"], ap.baseline["mic_compressor"], ap.baseline["mic_high_pass"]),
                         (14.5, "medium", 75))

    def test_manual_gain_written_after_auto_level_off(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_gain=20.0, mic_auto_level=False))
        ap = core.Applier(cfg, dry_run=True)
        ap.baseline["mic_auto_level"] = ap.current["mic_auto_level"] = True
        ap.current.pop("mic_gain", None)
        keys = [r["key"] for r in ap.apply(cfg.scenes[0], "obs64.exe")]
        self.assertLess(keys.index("mic_auto_level"), keys.index("mic_gain"))

    def test_auto_level_scene_does_not_write_gain(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_auto_level=True))
        cfg.default.settings["mic_gain"] = 18.0
        ap = core.Applier(cfg, dry_run=True)
        res = ap.apply(cfg.scenes[0], "obs64.exe")
        self.assertIn("mic_auto_level", [r["key"] for r in res])
        self.assertNotIn("mic_gain", [r["key"] for r in res])
        self.assertNotIn("mic_gain", ap.current, "自动电平会改增益：之后要手动值时必须重新写")
        back = ap.apply(cfg.default, "explorer.exe")
        keys = [r["key"] for r in back]
        self.assertLess(keys.index("mic_auto_level"), keys.index("mic_gain"))

    def test_restore_order_and_skip_gain_when_baseline_auto(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_gain=20.0, mic_auto_level=False, mic_denoiser=False))
        for base_auto, expect in ((False, ["mic_auto_level", "mic_gain", "mic_denoiser"]),
                                  (True, ["mic_denoiser", "mic_auto_level"])):  # 自动电平最后开回
            ap = core.Applier(cfg, dry_run=True)
            ap.dry_run = False
            ap.original = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0, "key_repeat_speed": 31}
            ap.baseline.update(mic_auto_level=base_auto, mic_gain=14.5, mic_denoiser=True)
            ap.current.update(mic_auto_level=not base_auto, mic_gain=20.0, mic_denoiser=False)
            written = []
            with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", lambda r: None),                     patch.object(ap, "_set", lambda k, v: written.append(k)):
                ap.restore()
            self.assertEqual([k for k in written if k.startswith("mic_")], expect, f"启动时自动电平={base_auto}")

    def test_auto_level_drops_compressor_and_limiter(self):
        """官方说明：压缩器 / 限幅器只在手动模式可用。自动电平的场景不写这两项。"""
        core = self.core()
        cfg = core.parse_config(self.raw(mic_auto_level=True, mic_compressor="heavy", mic_limiter=False,
                                         mic_denoiser=False))
        ap = core.Applier(cfg, dry_run=True)
        keys = [r["key"] for r in ap.apply(cfg.scenes[0], "obs64.exe")]
        self.assertIn("mic_auto_level", keys)
        self.assertIn("mic_denoiser", keys, "降噪不受自动电平影响，照常写")
        for k in ("mic_compressor", "mic_limiter", "mic_gain"):
            self.assertNotIn(k, keys)

    def test_manual_scene_writes_auto_off_first(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_auto_level=False, mic_compressor="heavy", mic_limiter=False))
        ap = core.Applier(cfg, dry_run=True)
        ap.baseline["mic_auto_level"] = ap.current["mic_auto_level"] = True
        keys = [r["key"] for r in ap.apply(cfg.scenes[0], "obs64.exe")]
        self.assertEqual([k for k in keys if k.startswith("mic_")][0], "mic_auto_level", "先切到手动，压缩器 / 限幅器才会生效")
        self.assertIn("mic_compressor", keys)
        self.assertIn("mic_limiter", keys)

    def test_restore_compressor_before_auto_back_on(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_auto_level=False, mic_compressor="heavy"))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        ap.original = {"mouse_speed": 10, "mouse_accel": [0, 0, 0], "key_repeat_delay": 0, "key_repeat_speed": 31}
        ap.baseline.update(mic_auto_level=True, mic_compressor="medium")
        ap.current.update(mic_auto_level=False, mic_compressor="heavy")
        written = []
        with patch.object(core, "_spi", create=True), patch.object(ap, "_set_polling", lambda r: None),                 patch.object(ap, "_set", lambda k, v: written.append((k, v))):
            ap.restore()
        mic = [w for w in written if w[0].startswith("mic_")]
        self.assertEqual(mic, [("mic_compressor", "medium"), ("mic_auto_level", True)])

    def test_set_converts_to_device_units(self):
        core = self.core()
        cfg = core.parse_config(self.raw(mic_gain=20.0))
        ap = core.Applier(cfg, dry_run=True)
        ap.dry_run = False
        got = []
        with patch.object(mv, "set_feature", lambda f, v: got.append((f, v))):
            ap._set("mic_gain", 20.5)
            ap._set("mic_compressor", "heavy")
            ap._set("mic_high_pass", 0)
        self.assertEqual(got, [("gain", 2050), ("compressor", 3), ("high_pass", 0)])


class HotplugTest(unittest.TestCase):
    """麦克风启动时没插 / 中途重插：补记原始状态、补应用当前场景、离开场景能恢复。"""

    def setUp(self):
        import scene_switcher as core
        self.core = core
        self.cfg = core.parse_config({"default": {"polling_rate": 1000},
                                      "scene": [{"name": "开黑", "processes": ["v.exe"], "mic_denoiser": False}]})

    def applier(self, mic_at_start: bool):
        ap = self.core.Applier(self.cfg, dry_run=True)
        if not mic_at_start:  # 模拟启动时没插：原始状态没读到，只试过一次
            ap.baseline.pop("mic_denoiser")
            ap.current.pop("mic_denoiser", None)
            ap._baseline_tried.add("mic_denoiser")
        ap._mic_seen = mic_at_start
        ap.dry_run = False
        self.written = []
        ap._set = lambda k, v: self.written.append((k, v))
        return ap

    def test_plugged_in_after_start(self):
        ap = self.applier(mic_at_start=False)
        with patch.object(self.core.Applier, "_mic_present", staticmethod(lambda: True)),                 patch.object(self.core.Applier, "_read_mic", staticmethod(lambda k: True)):
            self.assertTrue(ap.device_changed(self.cfg))
        self.assertIs(ap.baseline["mic_denoiser"], True, "插上时的设备状态就是用户原来的设置")
        ap.apply(self.cfg.scenes[0], "v.exe")
        self.assertIn(("mic_denoiser", False), self.written)
        ap.apply(self.cfg.default, "explorer.exe")
        self.assertEqual(self.written[-1], ("mic_denoiser", True), "离开场景恢复成插上时的设置")

    def test_replugged_mid_scene_rewrites(self):
        ap = self.applier(mic_at_start=True)
        ap.apply(self.cfg.scenes[0], "v.exe")
        n = len(self.written)
        ap._mic_seen = False  # 拔掉后的那次插拔事件
        with patch.object(self.core.Applier, "_mic_present", staticmethod(lambda: True)):
            self.assertTrue(ap.device_changed(self.cfg))
        ap.apply(self.cfg.scenes[0], "v.exe")
        self.assertIn(("mic_denoiser", False), self.written[n:], "重插后按设备实际值再写一遍（相同的 set 内部会跳过）")

    def test_unrelated_device_does_nothing(self):
        ap = self.applier(mic_at_start=True)
        ap.apply(self.cfg.scenes[0], "v.exe")
        with patch.object(self.core.Applier, "_mic_present", staticmethod(lambda: True)):
            self.assertFalse(ap.device_changed(self.cfg))
        n = len(self.written)
        ap.apply(self.cfg.scenes[0], "v.exe")
        self.assertEqual(self.written[n:], [], "插了别的设备：不重复写")

    def test_still_missing_stays_quiet(self):
        ap = self.applier(mic_at_start=False)
        with patch.object(self.core.Applier, "_mic_present", staticmethod(lambda: False)),                 patch.object(self.core.Applier, "_read_mic", staticmethod(lambda k: None)):
            self.assertFalse(ap.device_changed(self.cfg))
        self.assertNotIn("mic_denoiser", ap.baseline)

    def test_monitor_applies_only_when_changed(self):
        ap = self.core.Applier(self.cfg, dry_run=True)
        mon = self.core.Monitor(self.cfg, ap)
        mon.active = self.cfg.scenes[0]
        calls = []
        mon._switch = lambda sc, exe, title, **kw: calls.append(sc.name)
        for changed, expect in ((False, []), (True, ["开黑"])):
            calls.clear()
            with patch.object(ap, "device_changed", lambda cfg, c=changed: c):
                mon.hotplug()
                mon._handle_hotplug("v.exe", "")
            self.assertEqual(calls, expect)
            self.assertFalse(mon._hotplug.is_set())


if __name__ == "__main__":
    unittest.main()
