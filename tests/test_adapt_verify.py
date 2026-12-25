"""参与适配 ·「测试」：Ed25519 验签、测试驱动文件格式、读写编码 / 校验和、测试流程（改过去 → 读回 →
改回原样）、内置驱动验证、报告文字，以及对话框的测试页。全部用模拟设备，不碰硬件。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapt_report as ar  # noqa: E402
import adapt_verify as av  # noqa: E402
import hidio  # noqa: E402

SECRET = bytes(range(32))
KEYS = {"test": av.public_key(SECRET).hex()}
VXE = {"vid": 0x3554, "pid": 0xF58A}


def signed(drv=None) -> str:
    return json.dumps(av.sign_driver(drv or av.DEMO_DRIVER, SECRET))


def demo() -> dict:
    return av.parse_driver(json.dumps(av.DEMO_DRIVER), require_signature=False)


class Ed25519Test(unittest.TestCase):
    def test_rfc8032_vector(self):
        sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertEqual(av.public_key(sk), pk)
        self.assertEqual(av.sign(sk, b""), sig)
        self.assertTrue(av.verify(pk, b"", sig))
        self.assertFalse(av.verify(pk, b"x", sig))
        self.assertFalse(av.verify(pk, b"", sig[:-1] + b"\0"))

    def test_trusted_key_is_valid(self):
        self.assertTrue(av.TRUSTED_KEYS)
        for pub in av.TRUSTED_KEYS.values():
            self.assertIsNotNone(av._decompress(bytes.fromhex(pub)))


class ParseTest(unittest.TestCase):
    def test_signature_required(self):
        with self.assertRaisesRegex(av.DriverError, "没有开发者签名"):
            av.parse_driver(json.dumps(av.DEMO_DRIVER), keys=KEYS)
        d = av.parse_driver(signed(), keys=KEYS)
        self.assertEqual(d["signer"], "test")
        self.assertEqual(len(d["_items"]), 3)
        # 改了一个字节：签名不对
        bad = json.loads(signed())
        bad["items"][0]["write"]["send"] = "ff 00 01 {v8}"
        with self.assertRaisesRegex(av.DriverError, "被改过"):
            av.parse_driver(json.dumps(bad), keys=KEYS)
        # 别人的密钥签的也不认
        with self.assertRaisesRegex(av.DriverError, "被改过"):
            av.parse_driver(signed(), keys={"other": av.public_key(b"\1" * 32).hex()})

    def test_format_errors(self):
        def broken(**changes):
            d = json.loads(json.dumps(av.DEMO_DRIVER))
            for k, v in changes.items():
                if k == "item":
                    d["items"][0].update(v)
                else:
                    d[k] = v
            with self.assertRaises(av.DriverError) as cm:
                av.parse_driver(json.dumps(d), require_signature=False)
            return str(cm.exception)
        self.assertIn("不是测试驱动", broken(format="x"))
        self.assertIn("版本", broken(version=2))
        self.assertIn("一次最多", broken(items=av.DEMO_DRIVER["items"] * 3))
        self.assertIn("十六进制", broken(item={"read": {"send": "zz"}}))
        self.assertIn("有且只有一个占位符", broken(item={"write": {"send": "07 {v8} {v8}"}}))
        self.assertIn("看不懂", broken(item={"write": {"send": "07 {v9}"}}))
        self.assertIn("不在对照表", broken(item={"test_values": [333]}))
        self.assertIn("发送方式", broken(transport={"usage_page": 1, "method": "magic"}))
        self.assertIn("不是 JSON", str(self._err("not json")))

    def _err(self, text):
        try:
            av.parse_driver(text, require_signature=False)
        except av.DriverError as e:
            return e

    def test_encode_decode_and_checksum(self):
        d = demo()
        rate, dpi = d["_items"][0], d["_items"][1]
        self.assertEqual(av.encode_write(rate, 500), bytes.fromhex("07000102"))
        self.assertEqual(av.encode_write(dpi, 1600), bytes.fromhex("07000c4006"))
        self.assertEqual(av.decode_read(rate, bytes.fromhex("0400010001")), 1000)
        self.assertEqual(av.decode_read(dpi, bytes.fromhex("04000c002003")), 800)
        with self.assertRaisesRegex(av.TestError, "不在对照表"):
            av.decode_read(rate, bytes.fromhex("0400010063"))
        with self.assertRaisesRegex(av.TestError, "太短"):
            av.decode_read(dpi, bytes.fromhex("04000c00"))
        frame = av.with_checksum(d, av.encode_write(rate, 500), 16)
        self.assertEqual(len(frame), 16)
        self.assertEqual(frame[15], (0x55 - sum(frame[:15])) & 0xFF)  # Pulsar 那种校验
        self.assertEqual(av.describe(d)[0]["write"], "07 00 01 {v8}")

    def test_matches_device_and_collection(self):
        d = demo()
        self.assertTrue(av.matches_device(d, VXE))
        self.assertFalse(av.matches_device(d, {"vid": 1, "pid": 2}))
        cols = [{"usage_page": 0xFF02, "out_len": 0, "feature_len": 0},
                {"usage_page": 0xFF02, "out_len": 17, "feature_len": 0, "path": "p"}]
        self.assertEqual(av.find_collection(d, {"collections": cols})["path"], "p")


class RunTest(unittest.TestCase):
    def test_pass_and_restore(self):
        d = demo()
        link = av.SimLink(d)
        before = dict(link.state)
        steps = []
        res = av.run_file(d, VXE, link=link, progress=steps.append)
        self.assertEqual((res["pass"], res["fail"], res["restored"]), (3, 0, True))
        self.assertEqual(link.state, before)  # 测完改回原样
        self.assertEqual(res["items"][0]["tests"], [{"value": 500, "got": 500, "ok": True}])
        self.assertIn("回报率：改成 500", steps)
        self.assertIn("回报率：改回 1000", steps)
        self.assertTrue(res["items"][0]["log"])

    def test_write_not_taking_effect(self):
        d = demo()
        res = av.run_file(d, VXE, link=av.SimLink(d, broken={"dpi"}))
        it = res["items"][1]
        self.assertEqual(it["verdict"], "mismatch")
        self.assertEqual(it["tests"][0], {"value": 800, "got": 1600, "ok": False})
        self.assertTrue(it["restored"])  # 值没变过，读回仍是原来的
        self.assertEqual((res["pass"], res["fail"]), (2, 1))

    def test_error_mid_test_still_restores(self):
        d = demo()
        link = av.SimLink(d)
        orig = link.exchange
        calls = {"n": 0}

        def flaky(payload, match):
            if match is None and payload == av.encode_write(d["_items"][0], 500):
                calls["n"] += 1
                link.state["polling_rate"] = 500  # 写进去了，但随后报错
                raise av.TestError("超时")
            return orig(payload, match)
        link.exchange = flaky
        res = av.run_file(d, VXE, link=link)
        it = res["items"][0]
        self.assertEqual(it["verdict"], "error")
        self.assertIn("超时", it["error"])
        self.assertTrue(it["restored"])
        self.assertEqual(link.state["polling_rate"], 1000)

    def test_wrong_device_refused(self):
        with self.assertRaisesRegex(av.TestError, "不是给这台设备"):
            av.run_file(demo(), {"vid": 1, "pid": 2}, link=av.SimLink(demo()))

    def test_holds_device_lock(self):
        d = demo()
        link = av.SimLink(d)
        orig = link.exchange
        seen = []

        def check(payload, match):
            got = []
            t = threading.Thread(target=lambda: got.append(hidio.DEVICE_LOCK.acquire(blocking=False)))
            t.start()
            t.join()
            if got[0]:
                hidio.DEVICE_LOCK.release()
            seen.append(got[0])
            return orig(payload, match)
        link.exchange = check
        av.run_file(d, VXE, link=link)
        self.assertTrue(seen)
        self.assertFalse(any(seen))  # 测试期间别的线程拿不到设备锁

    def test_hid_link_framing(self):
        d = av.parse_driver(json.dumps({**av.DEMO_DRIVER, "transport": {
            "usage_page": 0xFF02, "report_id": 8, "method": "output_set"}}), require_signature=False)
        col = {"path": "x", "usage_page": 0xFF02, "in_len": 17, "out_len": 17, "feature_len": 0}
        sent = []

        class Dev:
            def __init__(self, *a, **k):
                pass

            def open(self):
                return self

            def close(self):
                pass

            def set_output(self, b):
                sent.append(b)

            def read(self, size, timeout_ms=None):
                if not sent:
                    return None
                return bytes([8]) + bytes.fromhex("0400010001") + bytes(11)
        with patch.object(hidio, "HidDevice", Dev):
            with av.HidLink(d, col) as ln:
                r = ln.exchange(d["_items"][0]["read_send"], d["_items"][0]["match"])
        self.assertEqual(sent[0][0], 8)
        self.assertEqual(len(sent[0]), 17)
        self.assertEqual(av.decode_read(d["_items"][0], r), 1000)

    def test_builtin_polling(self):
        sim = av.SimPolling("雷蛇", rate=1000, rates=[125, 500, 1000])
        res = av.run_builtin({"driver": "razer"}, drv=sim, settle=0)
        self.assertEqual(sim.writes, [500, 125, 1000])  # 试两档，最后改回
        self.assertEqual((res["kind"], res["pass"], res["restored"]), ("builtin", 1, True))
        broken = av.SimPolling("雷蛇", rate=1000, broken=True)
        res = av.run_builtin({"driver": "razer"}, drv=broken, settle=0)
        self.assertEqual(res["items"][0]["verdict"], "mismatch")
        # 罗技：接收器下面第一台在线的
        self.assertEqual(av._polling_of({"devices": [{"index": 1, "offline": True},
                                                     {"index": 2, "polling_rate": 2000, "rates": [1000, 2000]}]}),
                         (2000, [1000, 2000]))

    def test_measured_rate_decides(self):
        """读回一致但实际跑的是另一档（档位编码猜错）：不能算通过。"""
        def run(measure, **kw):
            sim = av.SimPolling("雷蛇", rate=1000, rates=[125, 500, 1000], **kw)
            return sim, av.run_builtin({"driver": "razer"}, drv=sim, settle=0, measure=measure)["items"][0]
        self.assertEqual(run(lambda v: v * 0.97)[1]["verdict"], "pass")
        sim, it = run(lambda v: v * 2)
        self.assertEqual((it["verdict"], it["restored"], sim.rate), ("unreal", True, 1000))
        self.assertIn("设成 500 Hz、读回一致，实测约 1000 Hz", it["error"])
        sim, it = run(lambda v: None)
        self.assertEqual((it["verdict"], it["restored"], len(it["tests"])), ("unmeasured", True, 1), "没晃就不接着测后面的档")
        asked = []
        self.assertEqual(run(lambda v: asked.append(v), broken=True)[1]["verdict"], "mismatch")
        self.assertEqual(asked, [], "读回都对不上，不用实测")
        res = av.run_file(demo(), VXE, link=av.SimLink(demo()), measure=lambda v: v)
        self.assertEqual([("measured" in i["tests"][0]) for i in res["items"]], [True, False, False], "只有轮询率要实测")
        rep = ar.build({"vid": 0x3554, "pid": 0xF58A, "collections": []}, software=[])
        rep["verify"] = [av.run_builtin({"driver": "razer"}, drv=av.SimPolling("雷蛇"), settle=0, measure=lambda v: v * 2)]
        self.assertIn("500→500（实测 1000✗）", ar.text(rep))
        self.assertIn("实测对不上", ar.text(rep))

    def test_builtin_only_for_known_readonly_drivers(self):
        self.assertIsNone(av.builtin_driver({"driver": ""}))
        self.assertIsNone(av.builtin_driver({"driver": "shure_mv7"}))
        self.assertEqual(av.builtin_driver({"driver": "razer"}).id, "razer")

    def test_report_text(self):
        res = av.run_file(demo(), VXE, link=av.SimLink(demo(), broken={"dpi"}))
        rep = ar.build({"vid": 0x3554, "pid": 0xF58A, "collections": []}, software=[])
        rep["verify"] = [res]
        t = ar.text(rep)
        self.assertIn("\n测试\n", t)
        self.assertIn("通过 2 项，失败 1 项，设备已改回原样", t)
        self.assertIn("800→1600✗", t)
        self.assertEqual(ar.parse_file(ar.file_text(rep))["verify"][0]["fail"], 1)


class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.APP = QApplication.instance() or QApplication([])
        from qa_native_design import load_ui
        cls.data = Path(os.environ.get("LOCALAPPDATA", ".")) / "presto-tests/mss-verify-tests/data"
        shutil.rmtree(cls.data, ignore_errors=True)
        cls.ui = load_ui(cls.data)
        from PySide6.QtTest import QTest
        cls.QTest = QTest
        cls.APP.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求")),
                       patch.object(cls.ui.GlobalHotkeys, "_register", return_value=True),
                       patch.object(cls.ui.GlobalHotkeys, "_unregister"),
                       patch("adapt_report.installed_software", return_value=[])]
        for p in cls.patches:
            p.start()
        from PySide6.QtCore import Qt
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        QTest.qWait(500)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(200)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.APP.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def wait_for(self, cond, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            self.QTest.qWait(50)
        return cond()

    def group(self, key):
        return dict(next(g for g in self.w.ctl.DEMO_OTHER if g["key"] == key))

    def test_unsupported_device_runs_demo_driver(self):
        dlg = self.ui.AdaptDialog(self.group("demo-vxe"), self.w, demo=True)
        self.assertEqual(dlg.page, "pick")
        self.assertFalse(dlg.known_badge.isVisibleTo(dlg))
        dlg.show_page("test")
        self.assertEqual(dlg.steps.current, 2)
        self.assertFalse(dlg._test_pending())
        self.assertIn("会发一个测试文件", dlg.test_box.itemAt(0).widget().text())
        self.assertEqual(dlg.yesButton.text(), "下一步：发送")
        self.assertTrue(dlg.load_driver_data(json.dumps(av.DEMO_DRIVER)))
        self.assertEqual(dlg.yesButton.text(), "开始测试")
        self.assertEqual(len(dlg._test_plan()), 3)
        self.assertTrue(self.wait_for(lambda: dlg.rep is not None))
        dlg.yesButton.click()
        self.assertFalse(dlg.cancelButton.isEnabled())  # 测的时候不能关
        self.assertTrue(self.wait_for(lambda: not dlg.testing))
        self.assertTrue(dlg.cancelButton.isEnabled())
        self.assertIn("通过 3 项", dlg.test_summary.toolTip())
        self.assertEqual(dlg.yesButton.text(), "下一步：发送")
        dlg.yesButton.click()
        self.assertEqual(dlg.page, "send")
        self.assertEqual(dlg.steps.skipped, set())
        self.assertIn(">3<", dlg.stat_test.value.text())
        self.assertIn("\n测试\n", dlg.ar.file_text(dlg._full()))
        out = self.data / "verify.txt"
        self.assertEqual(dlg.export(str(out)), str(out))
        self.assertEqual(ar.parse_file(out.read_text("utf-8"))["verify"][0]["pass"], 3)
        # 不是这台设备的测试驱动
        other = {**av.DEMO_DRIVER, "device": {"vid": 1, "pid": 2}}
        self.assertFalse(dlg.load_driver_data(json.dumps(other)))
        self.assertIn("不是这台设备", dlg.drv_drop.title.text())
        dlg.deleteLater()

    def test_readonly_device_opens_step3_with_builtin(self):
        dlg = self.ui.AdaptDialog(self.group("demo-razer"), self.w, demo=True)
        self.assertEqual(dlg.page, "test")
        self.assertTrue(dlg.known_badge.isVisibleTo(dlg))   # 认得的协议：只标「已识别」，不用录设置
        self.assertEqual(dlg.steps.skipped, {1})
        self.assertFalse(dlg.back_btn.isVisibleTo(dlg))
        self.assertEqual(dlg.test_kind, "builtin")
        self.assertEqual(dlg.yesButton.text(), "开始测试")
        dlg.start_test()
        self.assertTrue(self.wait_for(lambda: not dlg.testing))
        res = dlg.verify_results["builtin"]
        self.assertEqual((res["pass"], res["restored"]), (1, True))
        self.assertEqual(dlg.yesButton.text(), "下一步：发送")
        dlg.yesButton.click()
        self.assertEqual(dlg.page, "send")
        dlg.back_btn.click()
        self.assertEqual(dlg.page, "test")
        dlg.deleteLater()

    def test_real_mode_measures_only_this_mouse(self):
        """真机流程：收 Raw Input、只数正在测的这只、测完停收；没晃可以重新测，第二次还没测成就放行。"""
        import threading

        import rate_meter
        calls, stop = [], threading.Event()
        names = {1: r"\\?\HID#VID_1532&PID_00C0&MI_00#7", 2: r"\\?\HID#VID_046D&PID_C547&MI_00#8"}
        sim = av.SimPolling("雷蛇", rate=1000, rates=[500, 1000])
        moving = {"dev": 2}

        def feed(cb):
            calls.append("start")
            stop.clear()

            def loop():
                t = time.perf_counter()
                while not stop.is_set():      # 按鼠标现在的轮询率送事件
                    n = time.perf_counter()
                    while t < n:
                        cb(moving["dev"])
                        t += 1 / sim.rate
                    time.sleep(0.002)
            threading.Thread(target=loop, daemon=True).start()

        def unfeed():
            calls.append("stop")
            stop.set()
        orig = rate_meter.RateMeter.measure
        with patch.object(self.ui, "IS_WIN", True), patch.object(self.ui, "raw_device_name", names.get), \
                patch.object(rate_meter, "MAX_GAP", 0.4), \
                patch.object(self.w, "start_raw_input", feed), patch.object(self.w, "stop_raw_input", unfeed), \
                patch.object(av, "builtin_driver", lambda g: sim), \
                patch.object(rate_meter.RateMeter, "measure", lambda m, only, **k: orig(m, only, **{**k, "timeout": 5.0 if moving["dev"] == 1 else 1.5})):
            dlg = self.ui.AdaptDialog(self.group("demo-razer"), self.w, demo=False, data_dir=self.data / "measure")
            dlg.show_page("test")
            dlg.start_test()
            self.assertTrue(self.wait_for(lambda: not dlg.testing, 15))
            self.assertEqual(dlg.verify_results["builtin"]["unmeasured"], 1, "晃的是别的鼠标，不算")
            self.assertEqual((calls, dlg.yesButton.text()), (["start", "stop"], "重新测"))
            moving["dev"] = 1
            dlg.start_test()
            self.assertTrue(self.wait_for(lambda: not dlg.testing, 15))
            res = dlg.verify_results["builtin"]
            self.assertEqual((res["pass"], res["restored"], sim.rate), (1, True, 1000), res)
            self.assertEqual(rate_meter.nearest_tier(res["items"][0]["tests"][0]["measured"]), 500)
            self.assertEqual(dlg.yesButton.text(), "下一步：发送")
            dlg.done(0)
        dlg.deleteLater()

    def test_real_mode_needs_signature_and_saves_results(self):
        dd = self.data / "real"
        g = self.group("demo-vxe")
        g["collections"] = [{"path": "x", "vid": 0x3554, "pid": 0xF58A, "version": 1, "usage_page": 0xFF02,
                             "usage": 2, "in_len": 17, "out_len": 17, "feature_len": 0, "reports": {}}]
        dlg = self.ui.AdaptDialog(g, self.w, demo=False, data_dir=dd)
        self.assertFalse(dlg.load_driver_data(json.dumps(av.DEMO_DRIVER)))
        self.assertIn("没有开发者签名", dlg.drv_drop.title.text())
        with patch.object(av, "TRUSTED_KEYS", KEYS):
            self.assertTrue(dlg.load_driver_data(signed()))
        self.assertIn("开发者签名 test", dlg.drv_drop.sub.text())
        dlg.show_page("test")
        sim = av.SimLink(dlg.test_driver)
        with patch.object(av, "HidLink", lambda drv, col: sim):
            dlg.start_test()
            self.assertTrue(self.wait_for(lambda: not dlg.testing))
        self.assertEqual(dlg.verify_results["file"]["pass"], 3)
        import adapt_capture as ac
        saved = ac.load_session(ac.session_path(dd, 0x3554, 0xF58A))
        self.assertEqual(saved["verify"][0]["pass"], 3)
        dlg.deleteLater()
        # 发过报告后再打开：直接到测试页（拿着开发者的测试文件回来）
        saved["sent"] = [{"ticket": "P-3554-F58A-TEST", "time": "", "via": "演示"}]
        ac.save_session(ac.session_path(dd, 0x3554, 0xF58A), saved)
        dlg2 = self.ui.AdaptDialog(g, self.w, demo=False, data_dir=dd)
        self.assertEqual(dlg2.page, "test")
        self.assertTrue(dlg2.back_btn.isVisibleTo(dlg2))
        dlg2.deleteLater()


if __name__ == "__main__":
    unittest.main()
