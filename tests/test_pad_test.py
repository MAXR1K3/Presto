"""手柄测试：圆率算法、XInput 读取 / 回报率 / 震动（假 XInput）、飞智原始数据（假管道）、界面（演示模式）。"""
import ctypes
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import flydigi  # noqa: E402
import pad_test as pt  # noqa: E402


class CircularityTest(unittest.TestCase):
    def test_perfect_circle_is_zero(self):
        c = pt.Circularity()
        for i in range(64):
            a = i * math.pi / 32
            c.add(math.cos(a), math.sin(a))
        self.assertEqual(c.coverage(), 32)
        self.assertAlmostEqual(c.error(), 0.0, places=6)

    def test_official_formula(self):
        c = pt.Circularity()
        c.add(0.9, 0.0)       # 差 0.1
        c.add(0.0, 1.1)       # 多 0.1
        c.add(0.1, 0.05)      # 没推过 0.2：不算
        self.assertEqual(c.coverage(), 2)
        self.assertAlmostEqual(c.error(), 10.0, places=6)

    def test_keeps_max_per_sector(self):
        c = pt.Circularity()
        c.add(0.5, 0.0)
        c.add(0.95, 0.0)
        c.add(0.7, 0.0)
        self.assertEqual(list(c.sectors.values()), [0.95])

    def test_minus_pi_folds_to_pi(self):
        c = pt.Circularity()
        c.add(-1.0, -1e-9)
        c.add(-1.0, 1e-9)
        self.assertEqual(c.coverage(), 1)

    def test_reset_and_empty(self):
        c = pt.Circularity()
        self.assertEqual(c.error(), 0.0)
        c.add(1, 0)
        c.reset()
        self.assertEqual(c.coverage(), 0)


class KeysTest(unittest.TestCase):
    def test_xinput_buttons(self):
        k = pt.keys_from_xinput(0x1000 | 0x0400 | 0x0001, 0, 30)
        self.assertTrue(k[pt.KEY_A] and k[pt.KEY_HOME] and k[pt.KEY_UP] and k[pt.KEY_RT])
        self.assertFalse(k[pt.KEY_B] or k[pt.KEY_LT])

    def test_stick_range(self):
        self.assertEqual(pt.stick(-32768), -1.0)
        self.assertAlmostEqual(pt.stick(32767), 1.0, places=4)


class FakeXInput:
    """假 XInput：位置 1 有手柄；每次读包号 +step。记下震动。"""

    def __init__(self, slot=1, step=1):
        self.slot, self.step, self.packet = slot, step, 0
        self.lx = self.ly = 0
        self.lt = self.rt = 0
        self.buttons = 0
        self.rumbles = []

    def get(self, i, ref):
        if i != self.slot:
            return 1167  # ERROR_DEVICE_NOT_CONNECTED
        st = ctypes.cast(ref, ctypes.POINTER(pt._State)).contents
        self.packet += self.step
        st.dwPacketNumber = self.packet
        g = st.Gamepad
        g.wButtons, g.bLeftTrigger, g.bRightTrigger = self.buttons, self.lt, self.rt
        g.sThumbLX, g.sThumbLY = self.lx, self.ly
        return 0

    def set(self, i, ref):
        v = ctypes.cast(ref, ctypes.POINTER(pt._Vibration)).contents
        self.rumbles.append((i, v.wLeftMotorSpeed, v.wRightMotorSpeed))
        return 0


class XInputTesterTest(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.xi = FakeXInput()
        self.t = pt.XInputTester(get=self.xi.get, set_=self.xi.set, clock=lambda: self.now[0])

    def test_finds_slot_and_reads(self):
        self.xi.lx, self.xi.ly, self.xi.lt, self.xi.buttons = 32767, -32768, 200, 0x2000
        self.t.poll_once()
        s = self.t.snapshot()
        self.assertTrue(s["connected"])
        self.assertEqual(s["slot"], 1)
        self.assertEqual(s["lt"], 200)
        self.assertAlmostEqual(s["left"][0], 1.0, places=4)
        self.assertEqual(s["left"][1], -1.0)
        self.assertTrue(s["keys"][pt.KEY_B] and s["keys"][pt.KEY_LT])

    def test_rate_counts_packet_changes(self):
        for i in range(501):
            self.now[0] = i * 0.002
            self.t.poll_once()
        self.assertEqual(self.t.snapshot()["rate"], 500)

    def test_same_packet_not_counted(self):
        self.xi.step = 0
        for i in range(501):
            self.now[0] = i * 0.002
            self.t.poll_once()
        self.assertEqual(self.t.snapshot()["rate"], 0)

    def test_disconnected(self):
        self.xi.slot = 9
        self.t.poll_once()
        self.assertFalse(self.t.snapshot()["connected"])

    def test_rumble_follows_triggers_and_stops(self):
        self.t.poll_once()
        self.assertEqual(self.xi.rumbles, [])  # 开关没开：不震
        self.t.set_vibrate(True)
        self.xi.lt, self.xi.rt = 255, 128
        self.t.poll_once()
        self.assertEqual(self.xi.rumbles[-1], (1, 65535, 128 * 257))  # LT → 左边大马达，RT → 右边小马达
        self.t.poll_once()
        self.assertEqual(len(self.xi.rumbles), 1)  # 没变不重发
        self.t.set_vibrate(False)
        self.assertEqual(self.xi.rumbles[-1], (1, 0, 0))

    def test_stop_stops_rumble(self):
        self.t.set_vibrate(True)
        self.xi.lt = 100
        self.t.poll_once()
        self.t.stop()
        self.assertEqual(self.xi.rumbles[-1], (1, 0, 0))

    def test_thread_start_stop(self):
        self.t.clock = __import__("time").monotonic
        self.t.start()
        __import__("time").sleep(0.05)
        self.t.stop()
        self.assertTrue(self.t.snapshot()["connected"])
        self.assertIsNone(self.t._thread)

    def test_circularity_only_when_on(self):
        self.xi.lx = 32767
        self.t.poll_once()
        self.assertEqual(self.t.snapshot()["circ"][0], {})
        self.t.set_circularity(True)
        self.t.poll_once()
        self.assertEqual(len(self.t.snapshot()["circ"][0]), 1)

    def test_no_xinput(self):
        with patch.object(pt, "_xinput", return_value=(None, None)):
            t = pt.XInputTester()
        self.assertFalse(t.available)
        t.start()
        self.assertIsNone(t._thread)


# ---- 飞智原始数据 ----
def joy(x, y, center=0):
    return flydigi.enc_int(1, x) + flydigi.enc_int(2, y) + flydigi.enc_int(4, center)


def operator_result(uid="u1", lx=32767, keys=((4, 1), (16, 1)), lt=255):
    op = flydigi.enc_str(1, uid) + flydigi.enc_msg(2, joy(lx, 0)) + flydigi.enc_msg(3, joy(128, 255, 1))
    for k, v in keys:
        op += flydigi.enc_msg(4, flydigi.enc_int(1, k) + flydigi.enc_int(2, v))
    op += flydigi.enc_int(5, lt) + flydigi.enc_int(6, 0)
    return flydigi.enc_int(1, flydigi.CMD_OPERATOR) + flydigi.enc_int(2, 1) + flydigi.enc_msg(50, op)


class RawTest(unittest.TestCase):
    def test_raw_command(self):
        c = flydigi.decode(flydigi.raw_command("u1", True))
        self.assertEqual(c[1][0], 12)
        self.assertEqual(c[2][0], flydigi.CATEGORY_CONTROLLER)  # 不带类别服务不处理
        p = flydigi.decode(c[13][0])
        self.assertEqual((p[1][0], p[2][0], p[3][0]), (b"u1", 1, flydigi.RAW_SCENE_TEST))
        off = flydigi.decode(flydigi.decode(flydigi.raw_command("u1", False))[13][0])
        self.assertEqual(off.get(2, [0])[0], 0)

    def test_parse_operator(self):
        r = flydigi.parse_result(operator_result())
        op = r["operator"]
        self.assertEqual(op["uid"], "u1")
        self.assertAlmostEqual(op["left"][0], 1.0, places=3)
        self.assertAlmostEqual(op["right"][1], 1.0, places=3)  # centerValue 非 0：(x − 128) / 127
        self.assertEqual(op["right"][0], 0.0)
        self.assertEqual(op["keys"], {4: True, 16: True})
        self.assertEqual(op["lt"], 255)

    def test_session_enables_receives_and_disables(self):
        sent = []
        frames = [operator_result(), operator_result(uid="other", lt=1), operator_result(lt=9)]

        class P:
            def send(self, payload):
                sent.append(flydigi.decode(flydigi.decode(payload)[13][0]).get(2, [0])[0])

            def recv(self, deadline):
                if frames:
                    return frames.pop(0)
                __import__("time").sleep(0.01)
                return None

            def close(self):
                sent.append("closed")

        s = flydigi.RawSession("u1", pipe_factory=P)
        for _ in range(100):
            if s.snapshot()[1] >= 2:
                break
            __import__("time").sleep(0.01)
        last, n, err = s.snapshot()
        self.assertEqual((n, err, last["lt"]), (2, "", 9))  # 别的手柄的推送不算
        s.stop()
        self.assertEqual(sent, [1, 0, "closed"])  # 先开、离开时先关原始数据再断开


# ---- 界面 ----
class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.m = load_ui(Path(cls.tmp.name))
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setProperty("reduceMotion", True)

    def panel(self, demo=True):
        class Ctl:
            pass
        ctl = Ctl()
        ctl.demo = demo
        if demo:
            return self.m.PadTestPanel(ctl)
        with patch.object(pt, "_xinput", return_value=(None, None)):
            return self.m.PadTestPanel(ctl)

    def test_demo_draws_and_raw_only_for_flydigi(self):
        p = self.panel()
        p.resize(960, 420)
        p.set_pad({})
        self.assertTrue(p.seg.items["raw"].isHidden())
        p.set_pad({"fd": {"uid": "u", "keys": [16, 17, 18, 24, 4]}})
        self.assertFalse(p.seg.items["raw"].isHidden())
        self.assertEqual(p.extra, [pt.KEY_C, pt.KEY_Z, pt.KEY_M1, pt.KEY_MENU])
        p._tick()
        self.assertEqual(p.rate.text(), "1000 Hz")
        img = p.grab()
        self.assertFalse(img.isNull())

    def test_circularity_switch_disables_zoom(self):
        p = self.panel()
        p.circ.setChecked(True)
        self.assertFalse(p.zoom.isEnabled())
        p._tick()
        self.assertTrue(p.sticks[0].circ)
        p.circ.setChecked(False)
        self.assertTrue(p.zoom.isEnabled())

    def test_no_xinput_badge(self):
        p = self.panel(demo=False)
        p._tick()
        self.assertEqual(p.badges.badges[0].text, "读不到 XInput")
        self.assertEqual(p.rate.text(), "—")

    def test_raw_mode_uses_session_and_stop_closes(self):
        p = self.panel(demo=False)
        p.set_pad({"fd": {"uid": "u1", "keys": [16]}})

        class Sess:
            stopped = False

            def snapshot(self):
                return ({"keys": {16: True}, "lt": 5, "rt": 0, "left": (0.5, 0.0), "right": (0.0, 0.0)}, 3, "")

            def stop(self):
                Sess.stopped = True

        p.mode = "raw"
        p.raw = Sess()
        p.circ.setChecked(True)
        p._tick()
        self.assertEqual(p.rate.text(), "—")
        self.assertEqual(p.sticks[0].pt, (0.5, 0.0))
        self.assertTrue(p.diagram.extra_live)
        p.stop()
        for _ in range(50):
            if Sess.stopped:
                break
            __import__("time").sleep(0.01)
        self.assertTrue(Sess.stopped)
        self.assertIsNone(p.raw)
        self.assertEqual(p.mode, "map")
        self.assertFalse(flydigi.RAW_ACTIVE)

    def test_busy_error_badge(self):
        p = self.panel(demo=False)
        p.mode = "raw"
        p._raw_err = "飞智空间站开着"
        p._tick()
        self.assertIn(p.badges.badges[0].text, (self.m.FD_STATE_BADGE["busy"][0],))

    def test_raw_no_data_badge(self):
        p = self.panel(demo=False)
        p.mode = "raw"

        class Sess:
            started = 0.0

            def snapshot(self):
                return None, 0, ""

            def stop(self):
                pass

        p.raw = Sess()
        p._tick()
        self.assertEqual(p.badges.badges[0].text, "没有原始数据")
        p.raw.started = __import__("time").monotonic()
        p._tick()
        self.assertEqual(p.badges.badges[0].text, "正在连接…")
        p.stop()

    def test_controller_reuses_fd_while_raw(self):
        Ctl = self.m.Controller
        c = Ctl.__new__(Ctl)
        c._fd_last = {"state": "ok", "list": ["cached"]}
        with patch.object(flydigi, "RAW_ACTIVE", True), \
                patch.object(flydigi, "read_all", side_effect=AssertionError("不该连管道")):
            self.assertEqual(c._read_flydigi()["list"], ["cached"])


if __name__ == "__main__":
    unittest.main()


# ---- 官方线框图（飞智空间站 app.asar） ----
WIRE_JS = ('import{a as e}from"./antd.js";const l=t=>e.createElement("svg",{width:508,height:421,viewBox:"0 0 508 421",'
           'fill:"none",xmlns:"http://www.w3.org/2000/svg",...t},e.createElement("g",{filter:"url(#filter0_f_1)"},'
           'e.createElement("ellipse",{cx:1,cy:2,rx:3,ry:4})),e.createElement("path",{d:"M1 2H3Z",fill:"#1E1F22",'
           'fillOpacity:.1,stroke:"#777777"}),e.createElement("defs",null,e.createElement("linearGradient",'
           '{id:"p0",x1:0,gradientUnits:"userSpaceOnUse"},e.createElement("stop",{stopColor:"#141414",offset:1}))));'
           'export{l as default};')
CONF_JS = ('const i=[{id:240,name:"JsLeft",shape:"circle",clickable:!0,rotation:0,size:{width:65,height:65},'
           'position:{x:100,y:136}},{id:4,name:"A",shape:"circle",clickable:!0,rotation:0,size:{width:32,height:32},'
           'position:{x:364,y:188}},{id:6,name:"Select",shape:"roundRect",clickable:!0,rotation:41,'
           'size:{width:40,height:18},position:{x:171,y:118}}],e={supported_keys:i};export{e as default};')


def make_asar(path: Path, files: dict) -> None:
    import json as _j
    import struct as _s
    tree, blob, off = {"files": {}}, b"", 0
    for name, data in files.items():
        node = tree
        parts = name.strip("/").split("/")
        for part in parts[:-1]:
            node = node["files"].setdefault(part, {"files": {}})
        node["files"][parts[-1]] = {"size": len(data), "offset": str(off)}
        blob += data
        off += len(data)
    hdr = _j.dumps(tree).encode()
    path.write_bytes(_s.pack("<4I", 4, len(hdr) + 8, len(hdr) + 4, len(hdr)) + hdr + blob)


class FlydigiArtTest(unittest.TestCase):
    def test_wireframe_to_svg(self):
        import flydigi_art
        svg = flydigi_art.wireframe_svg(WIRE_JS)
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn('fill-opacity="0.1"', svg)
        self.assertIn('stop-color="#141414"', svg)
        self.assertIn('gradientUnits="userSpaceOnUse"', svg)  # SVG 自己的驼峰属性不改
        self.assertNotIn("ellipse", svg)  # 模糊投影去掉
        from PySide6.QtSvg import QSvgRenderer
        self.assertTrue(QSvgRenderer(svg.encode()).isValid())

    def test_keys_config(self):
        import flydigi_art
        keys = flydigi_art.keys_config(CONF_JS)
        self.assertEqual([k["id"] for k in keys], [240, 4, 6])
        self.assertEqual(keys[2]["rotation"], 41)
        self.assertEqual(keys[1]["position"], {"x": 364, "y": 188})
        self.assertIs(keys[0]["clickable"], True)

    def test_load_from_asar_and_cache(self):
        import tempfile
        import flydigi_art
        with tempfile.TemporaryDirectory() as d:
            inst = Path(d) / "fss"
            (inst / "resources").mkdir(parents=True)
            make_asar(inst / "resources" / "app.asar", {
                "/.vite/renderer/main_window/assets/device_wireframe_f4-abc.js": WIRE_JS.encode(),
                "/.vite/renderer/main_window/assets/device_config_f4-xyz.js": CONF_JS.encode()})
            cache = Path(d) / "cache"
            art = flydigi_art.load("f4", cache, install=inst)
            self.assertEqual(art["size"], (508.0, 421.0))
            self.assertEqual(len(art["keys"]), 3)
            self.assertTrue((cache / "f4.svg").is_file())
            with patch.object(flydigi_art, "asar_files", side_effect=AssertionError("该用缓存")):
                self.assertEqual(flydigi_art.load("f4", cache, install=inst)["keys"], art["keys"])
            self.assertIsNone(flydigi_art.load("k9", cache, install=inst))  # 没有这个型号
            self.assertIsNone(flydigi_art.load("../x", cache, install=inst))

    def test_diagram_paints_art(self):
        import flydigi_art
        PanelTest.setUpClass() if not hasattr(PanelTest, "m") else None
        m = PanelTest.m
        art = {"svg": flydigi_art.wireframe_svg(WIRE_JS), "keys": flydigi_art.keys_config(CONF_JS) + [
            {"id": 14, "name": "Thl", "shape": "circle", "size": {"width": 32, "height": 32},
             "position": {"x": 116.5, "y": 152.5}},
            {"id": 12, "name": "Lt", "size": {"width": 40, "height": 48}, "position": {"x": 6, "y": 3}},
            {"id": 16, "name": "C", "shape": "circle", "size": {"width": 26, "height": 26},
             "position": {"x": 379, "y": 239}}], "size": (508.0, 421.0)}
        dg = m.PadDiagram()
        dg.resize(500, 420)
        dg.set_art(art)
        self.assertIsNotNone(dg._svg)
        dg.set_state({"keys": {4: True, 14: True}, "lt": 200, "left": (1.0, 0.0)}, [], False)
        self.assertFalse(dg.grab().isNull())
        dg.set_art({**art, "svg": "<not svg"})
        self.assertIsNone(dg.art)  # 坏图退回自己画的
