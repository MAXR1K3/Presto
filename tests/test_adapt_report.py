"""参与适配 · 设备体检报告（后台自动做）：报告内容、隐私（不含序列号 / 路径 / 用户名 / 电脑名）、不和设备通信、
形状比对、相关软件、导出文件读回，以及「其他外设」里的入口和对话框的发送页。不碰硬件。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapt_report as ar  # noqa: E402
import drivers  # noqa: E402
import hidio  # noqa: E402

SERIAL = "A1B2C3771234"


def col(page, usage, inn=0, out=0, feat=0, mi=2, reports=None, vid=0x3554, pid=0xF58A):
    c = {"path": rf"\\?\hid#vid_{vid:04x}&pid_{pid:04x}&mi_{mi:02d}&col01#8&2f1e3c4&0&{SERIAL}#{{guid}}",
         "vid": vid, "pid": pid, "version": 0x0102, "usage_page": page, "usage": usage,
         "in_len": inn, "out_len": out, "feature_len": feat,
         "manufacturer": "Compx", "product": "VXE R1 Pro", "serial": SERIAL}
    if reports is not None:
        c["reports"] = reports
    return c


def vxe_group():
    cols = [col(1, 2, inn=8, mi=0, reports={"input": [1]}),
            col(0xFF02, 2, inn=17, out=17, reports={"input": [8], "output": [8]}),
            col(0xFF01, 1, inn=65, out=65, mi=3, reports={"input": [5], "output": [5]})]
    g = {"key": f"3554:f58a:{SERIAL.lower()}", "vid": 0x3554, "pid": 0xF58A, "manufacturer": "Compx",
         "product": "VXE R1 Pro", "collections": cols}
    return drivers.classify(g)


class ReportTest(unittest.TestCase):
    def test_no_serial_or_path_anywhere(self):
        rep = ar.build(vxe_group(), software=[])
        dump = json.dumps(rep, ensure_ascii=False) + ar.text(rep) + ar.file_text(rep)
        self.assertNotIn(SERIAL, dump)
        self.assertNotIn(SERIAL.lower(), dump)
        self.assertNotIn("hid#", dump.lower())
        self.assertNotIn("2f1e3c4", dump)

    def test_never_talks_to_device(self):
        boom = AssertionError("体检不能和设备通信")
        with patch.object(hidio.HidDevice, "open", side_effect=boom), \
                patch.object(hidio, "report_layout", side_effect=boom):
            rep = ar.build(vxe_group(), software=[])  # 接口自带 reports：不用再问 Windows
        self.assertEqual(len(rep["interfaces"]), 3)

    def test_asks_windows_for_layout_when_missing(self):
        g = vxe_group()
        for c in g["collections"]:
            c.pop("reports")
        with patch.object(hidio, "report_layout", return_value={"output": [8]}) as lay:
            rep = ar.build(g, software=[])
        self.assertEqual(lay.call_count, 3)
        self.assertEqual(rep["interfaces"][0]["reports"], {"output": [8]})

    def test_identity_and_interfaces(self):
        rep = ar.build(vxe_group(), software=[])
        d = rep["device"]
        self.assertEqual((d["vid"], d["pid"], d["version"]), (0x3554, 0xF58A, 0x0102))
        self.assertEqual(d["brand"], "VXE")
        self.assertEqual(d["status"], "unsupported")
        self.assertEqual([i["interface"] for i in rep["interfaces"]], [0, 2, 3])  # 按接口号排
        t = ar.text(rep)
        self.assertIn("厂商号    3554    型号号 F58A    版本号 1.02", t)
        self.assertIn("用途页 FF02/0002  厂商自定义", t)
        self.assertIn("输入 报告 ID 08  输出 报告 ID 08", t)
        self.assertIn("输入 无报告 ID", ar.text(ar.build(drivers.classify(
            {"key": "k", "vid": 1, "pid": 2, "manufacturer": "", "product": "",
             "collections": [col(1, 2, inn=8, reports={"input": [0]})]}), software=[])))

    def test_similar_shapes(self):
        rep = ar.build(vxe_group(), software=[])
        sims = {i["usage_page"]: i["similar"] for i in rep["interfaces"]}
        self.assertEqual(sims[0xFF02], ["Pulsar X2 CrazyLight"])
        self.assertEqual(sims[0xFF01], [])  # 64 字节厂商页太常见，不算相近
        self.assertEqual(sims[0x01], [])    # 标准鼠标接口不比
        self.assertIn("→ Pulsar X2 CrazyLight", ar.text(rep))
        # 罗技 HID++ 的短报告、雷蛇的 91 字节特性报告
        self.assertEqual(ar.similar_to(col(0xFF00, 1, inn=7, out=7)), [("罗技 HID++", ar.SIGNATURES[4][1])])
        self.assertEqual([n for n, _ in ar.similar_to(col(0xFF00, 2, feat=91))], ["雷蛇"])

    def test_signatures_match_driver_modules(self):
        import babao60he
        import logitech_hidpp
        import pulsar_x2cl
        import rakka60atlas
        import razer_hid
        self.assertTrue(ar.similar_to(col(pulsar_x2cl.VENDOR_USAGE_PAGE, 2, inn=pulsar_x2cl.REPORT_LEN,
                                          out=pulsar_x2cl.REPORT_LEN)))
        self.assertIn("八宝 60 HE（无缺）", [n for n, _ in ar.similar_to(col(babao60he.USAGE_PAGE, 1, inn=65, out=65))])
        self.assertIn("Rakka 60 Atlas", [n for n, _ in ar.similar_to(col(rakka60atlas.USAGE_PAGE, 1, inn=65, out=65))])
        for page in logitech_hidpp.USAGE_PAGES:
            for n in (logitech_hidpp.SHORT_LEN, logitech_hidpp.LONG_LEN):
                self.assertIn("罗技 HID++", [x for x, _ in ar.similar_to(col(page, 1, inn=n, out=n))])
        self.assertIn("雷蛇", [n for n, _ in ar.similar_to(col(0xFF00, 2, feat=razer_hid.FEATURE_LEN))])

    def test_related_software(self):
        sw = [{"name": "VXE Hub", "publisher": ""}, {"name": "NVXEdit", "publisher": ""},
              {"name": "Armoury Crate", "publisher": "ASUSTeK COMPUTER INC."}, {"name": "Steam", "publisher": "Valve"},
              {"name": "Compx Driver", "publisher": "Compx"}]
        self.assertEqual(ar.related_software(vxe_group(), sw), ["VXE Hub"])
        asus = {"brand": "华硕 ASUS", "product": "ROG Keris"}
        self.assertEqual(ar.related_software(asus, sw), ["Armoury Crate"])
        chip = {"brand": "Compx 方案", "product": "USB Receiver"}  # 方案厂、通用词都不拿来认软件
        self.assertEqual(ar.brand_tokens(chip), [])
        self.assertEqual(ar.related_software(chip, sw), [])

    def test_notes_and_file_round_trip(self):
        notes = {"driver": "https://example.invalid/hub", "text": "无线 4K\n固件 1.2"}
        rep = ar.build(vxe_group(), software=[], notes=notes)
        t = ar.text(rep)
        self.assertIn("官方驱动  https://example.invalid/hub", t)
        self.assertIn("    固件 1.2", t)
        back = ar.parse_file(ar.file_text(rep))
        self.assertEqual(back["notes"], notes)
        self.assertEqual(back["device"]["pid"], 0xF58A)
        self.assertNotIn("用户补充", ar.text(ar.build(vxe_group(), software=[])))

    def test_scrub_private_words(self):
        words = ["Administrator", r"C:\Users\Administrator", "DESKTOP-AB12"]
        s = ar.scrub(r"用户 administrator 在 DESKTOP-AB12 上，目录 C:\Users\Administrator\Downloads", words)
        self.assertNotIn("administrator", s.lower())
        self.assertNotIn("DESKTOP-AB12", s)
        # JSON 里转义过的路径也换掉；十六进制里碰巧含有的不动
        j = json.dumps({"p": r"C:\Users\Administrator\x"})
        self.assertNotIn("Administrator", ar.scrub(j, words))
        self.assertEqual(ar.scrub("0xab12cd", ["ab12"]), "0xab12cd")
        with patch.dict(os.environ, {"USERNAME": "zhangsan", "COMPUTERNAME": "ZS-PC"}):
            rep = ar.build(vxe_group(), software=[], notes={"text": "zhangsan 的 ZS-PC"})
            t = ar.file_text(rep)
        self.assertNotIn("zhangsan", t)
        self.assertNotIn("ZS-PC", t)

    def test_file_name(self):
        rep = ar.build(vxe_group(), software=[])
        rep["created"] = "2026-12-02 12:00"
        self.assertEqual(ar.file_name(rep), "Presto-体检-VXE-R1-Pro-20261202.txt")
        rep["device"].update(product='A/B:C*"', brand="Compx 方案")
        self.assertEqual(ar.file_name(rep), "Presto-体检-A-B-C-20261202.txt")


class UiTest(unittest.TestCase):
    """演示模式：外设行有「参与适配…」，对话框整理报告、补充内容进全文、导出能读回。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.APP = QApplication.instance() or QApplication([])
        from qa_native_design import load_ui
        cls.data = Path(os.environ.get("LOCALAPPDATA", ".")) / "presto-tests/mss-adapt-tests/data"
        shutil.rmtree(cls.data, ignore_errors=True)
        cls.ui = load_ui(cls.data)
        from PySide6.QtTest import QTest
        cls.QTest = QTest
        cls.APP.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求")),
                       patch.object(cls.ui.GlobalHotkeys, "_register", return_value=True),
                       patch.object(cls.ui.GlobalHotkeys, "_unregister")]
        for p in cls.patches:
            p.start()
        from PySide6.QtCore import Qt
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        QTest.qWait(800)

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

    def groups(self):
        return [dict(g) for g in self.w.ctl.DEMO_OTHER]

    def test_entry_on_unsupported_and_readonly_rows(self):
        card = self.w.devices.other_card
        card.on_info({"groups": self.groups(), "demo": True})
        with_btn = [r for r in card.rows if getattr(r, "adapt_btn", None) is not None]
        self.assertEqual([r.titleLabel.text() for r in with_btn],
                         ["罗技 USB Receiver", "Razer Viper V3 Pro", "VXE R1 Pro"])
        self.assertTrue(all(r.adapt_btn.text() == "参与适配…" for r in with_btn))
        with patch.object(self.ui.AdaptDialog, "exec") as ex:
            with_btn[-1].adapt_btn.click()
        ex.assert_called_once()

    def test_send_to_developer_demo(self):
        """演示模式：「发送给开发者」不联网，假装发成功，编号记进进度、状态行显示编号。"""
        g = next(x for x in self.groups() if x["key"] == "demo-vxe")
        dlg = self.ui.AdaptDialog(g, self.w, demo=True)
        self.assertTrue(self.wait_for(lambda: dlg.rep is not None))
        self.assertTrue(dlg.send_btn.isVisible() or not dlg.isVisible())
        self.assertTrue(dlg.send_btn.isEnabled())
        dlg.send(contact="@tester")
        self.assertTrue(self.wait_for(lambda: dlg.sent_ticket))
        self.assertRegex(dlg.sent_ticket, r"^P-3554-F58A-")
        self.assertIn(dlg.sent_ticket, dlg.foot.text())
        self.assertEqual(dlg.session["sent"][-1]["ticket"], dlg.sent_ticket)
        self.assertEqual(dlg.send_btn.text(), "已发送")

    def test_update_check_demo(self):
        """演示模式：检查更新不联网，假装有新版 → 托盘多一项「下载新版」、弹提示。"""
        import updater
        with patch.object(updater, "REPO", "o/r"), patch.object(self.w.toast, "popup") as pop:
            self.w.check_update(manual=True)
            self.assertTrue(self.wait_for(lambda: self.w.update_state.get("rel")))
            self.assertTrue(self.w.act_update.isVisible())
            self.assertEqual(self.w.act_update.text(), "下载新版 9.9")
            pop.assert_called_once()
            with patch.object(self.ui.QDesktopServices, "openUrl") as op:
                self.w.open_update()
            self.assertIn("github.com/o/r/releases", op.call_args[0][0].toString())

    def test_dialog_builds_report_and_exports(self):
        """发送页：报告在后台整理好 → 大小、查看内容、导出能读回；「在 GitHub 提交」存到桌面并打开新建问题页。"""
        g = next(x for x in self.groups() if x["key"] == "demo-vxe")
        with patch("adapt_report.installed_software", side_effect=AssertionError("演示模式不读安装记录")):
            dlg = self.ui.AdaptDialog(g, self.w, demo=True)
            self.assertTrue(self.wait_for(lambda: dlg.rep is not None))
        dlg.show_page("send")
        self.assertIn("KB", dlg.stat_size.value.text())
        self.assertEqual(dlg.privacy.title.text(), "已脱敏")
        with patch.object(self.ui.ReportPreviewDialog, "exec") as ex:
            dlg.privacy.view_btn.click()
        ex.assert_called_once()
        out = self.data / "report.txt"
        self.assertEqual(dlg.export(str(out)), str(out))
        t = out.read_text("utf-8")
        self.assertIn("型号号 F58A", t)
        self.assertIn("已脱敏", t)
        back = ar.parse_file(t)
        self.assertEqual(back["device"]["pid"], 0xF58A)
        self.assertIn(str(out), dlg.foot.text())
        home = self.data / "home"
        (home / "Desktop").mkdir(parents=True, exist_ok=True)
        with patch.object(self.ui.Path, "home", return_value=home), \
                patch.object(self.ui.QDesktopServices, "openUrl") as op:
            dlg.github()
        url = op.call_args[0][0].toString()
        self.assertIn("/issues/new?", url)
        self.assertTrue(list((home / "Desktop").glob("Presto-体检-*.txt")))
        dlg.deleteLater()

    def test_steps_widget_marks_current(self):
        s = self.ui.AdaptSteps(1)
        self.assertIn("第 1 步", s.accessibleName())
        s.set_current(3, {1}, {2})
        self.assertEqual((s.current, s.done, s.skipped), (3, {1}, {2}))
        self.assertGreater(s.width(), 200)


if __name__ == "__main__":
    unittest.main()
