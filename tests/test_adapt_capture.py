"""参与适配 ·「录设置」：动作清单（必做 + 可选）、进度记录 / 重做 / 存取、录到的命令按时间分到每一项、
后台命令去掉、实时回传（合并去重、本机接收端、自动打勾）、书签 / 录制脚本（有 node 时跑一遍），
以及对话框里的「选类型」「录设置」两页。不碰硬件、不联网（接收端只在测试里开随机端口）。"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapt_capture as ac  # noqa: E402
import adapt_report as ar  # noqa: E402

VID, PID = 0x3554, 0xF58A


def run_through(actions, statuses=None, t0=1000.0, step=10.0):
    """按顺序把每一项做完（statuses 里给了的按它），每项 step 秒。返回 session。"""
    s = ac.new_session("mouse")
    s["cur_start"] = t0
    t = t0
    for a in actions:
        t += step
        ac.mark(s, actions, (statuses or {}).get(a["id"], "done"), now=t)
    return s


def ev(t, x, dir="out", id=8, d=0):
    return {"t": t * 1000, "d": d, "dir": dir, "id": id, "x": x}


def capture(events, vid=VID, pid=PID):
    return {"tool": ac.CAPTURE_TOOL, "version": 1, "page": "https://hub.example.invalid", "started": 0,
            "devices": [{"vendorId": vid, "productId": pid, "productName": "R1", "collections": []}],
            "events": events}


class ActionsTest(unittest.TestCase):
    def test_lists_per_category(self):
        for cat in ("mouse", "keyboard", "audio"):
            core, full = ac.actions_for(cat), ac.actions_for(cat, more=True)
            for acts in (core, full):
                ids = [a["id"] for a in acts]
                self.assertEqual(len(ids), len(set(ids)), cat)
                self.assertEqual(ids[:2], ["connect", "idle"])
                self.assertEqual([a["kind"] for a in acts].count("restore"), 1)  # 只在最后改回一次
                self.assertEqual(acts[-1]["id"], "restore")
            self.assertFalse(any(a["more"] for a in core))
            self.assertTrue(any(a["more"] for a in full))
            self.assertEqual([a for a in full if not a["more"]], core)  # 展开可选：必做的顺序不变
            self.assertEqual(ac.core_count(cat), sum(a["kind"] in ("change", "restore") for a in core))
        self.assertEqual(ac.actions_for("other"), ac.actions_for("mouse"))  # 不认识的类型按鼠标
        mouse = {a["group"] for a in ac.actions_for("mouse")}
        self.assertTrue({"回报率", "DPI", "板载配置"} <= mouse)
        self.assertNotIn("抬升高度", mouse)  # 不是场景切的：放在可选里
        self.assertIn("抬升高度", {a["group"] for a in ac.actions_for("mouse", True)})
        self.assertIn("快速触发", {a["group"] for a in ac.actions_for("keyboard", True)})
        self.assertIn("降噪", {a["group"] for a in ac.actions_for("audio")})
        self.assertEqual([k for k, _ in ac.CATEGORIES], ["mouse", "keyboard", "audio"])

    def test_script_and_bookmarklet(self):
        raw = ac.script_text()
        self.assertIn(ac.CAPTURE_TOOL, raw)
        self.assertIn("下载", raw)
        js = ac.script_text("abc12345", 50000)
        self.assertIn("'abc12345'", js)
        self.assertIn("'50000'", js)
        self.assertNotIn("__PRESTO_", js)
        bm = ac.bookmarklet("abc12345")
        self.assertTrue(bm.startswith("javascript:"))
        code = urllib.parse.unquote(bm[len("javascript:"):])
        self.assertNotIn("/*", code)          # 注释去掉了
        self.assertIn("abc12345", code)
        self.assertIn(str(ac.LIVE_PORT), code)
        self.assertNotEqual(ac.new_token(), ac.new_token())


class SessionTest(unittest.TestCase):
    def test_mark_undo_and_windows(self):
        acts = ac.actions_for("mouse")
        s = ac.new_session("mouse")
        ac.begin(s, now=100)
        ac.begin(s, now=150)  # 已经在计时就不动
        ac.mark(s, acts, "done", now=110)
        ac.mark(s, acts, "skipped", now=120)
        self.assertEqual([(m["start"], m["end"], m["status"]) for m in s["marks"]],
                         [(100, 110, "done"), (110, 120, "skipped")])
        ac.undo(s, now=200)  # 重做：从现在重新计时
        self.assertEqual(ac.current_index(s, acts), 1)
        ac.mark(s, acts, "done", now=205)
        self.assertEqual((s["marks"][1]["start"], s["marks"][1]["end"]), (200, 205))
        self.assertFalse(ac.finished(s, acts))
        s = run_through(acts)
        self.assertTrue(ac.finished(s, acts))
        self.assertIsNone(s["cur_start"])
        ac.mark(s, acts, "done")  # 做完了再点也不多记
        self.assertEqual(len(s["marks"]), len(acts))

    def test_expand_more_midway(self):
        """做到一半展开可选项：下一项是第一个还没做的（可选项插在「改回」前面）。"""
        core = ac.actions_for("mouse")
        s = run_through(core[:-1])  # 除了「全部改回」都做了
        full = ac.actions_for("mouse", more=True)
        i = ac.current_index(s, full)
        self.assertTrue(full[i]["more"])
        self.assertEqual(full[i]["id"], ac.MOUSE_MORE[0]["id"])
        ac.mark(s, full, "skipped", now=5000)
        self.assertEqual(s["marks"][-1]["id"], ac.MOUSE_MORE[0]["id"])

    def test_save_load(self):
        d = Path(tempfile.mkdtemp())
        try:
            p = ac.session_path(d, VID, PID)
            self.assertEqual(p.name, "3554-f58a.json")
            s = run_through(ac.actions_for("mouse")[:5])
            ac.save_session(p, s)
            self.assertEqual(ac.load_session(p), s)
            p.write_text("坏了", "utf-8")
            self.assertIsNone(ac.load_session(p))
            self.assertIsNone(ac.load_session(d / "没有.json"))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class AnalyzeTest(unittest.TestCase):
    def setUp(self):
        self.acts = ac.actions_for("mouse")
        self.idx = {a["id"]: i for i, a in enumerate(self.acts)}
        # 每项 10 秒：第 i 项在 [1000 + 10i, 1000 + 10(i+1))
        self.s = run_through(self.acts, {"profile_2": "skipped", "profile_1": "skipped"})

    def at(self, aid, off=1.0):
        return 1000 + 10 * self.idx[aid] + off

    def test_assign_and_filter(self):
        poll = "0803000000000000000000000000000000"
        evs = [ev(self.at("connect"), "0801"), ev(self.at("connect", 2), "0801aa", dir="in"),
               ev(self.at("idle"), poll), ev(self.at("idle", 3), poll),
               ev(self.at("rate_500"), "0807000102"), ev(self.at("rate_500", 4), poll),
               ev(self.at("rate_500", 5), "0807000102ff", dir="in"),
               ev(self.at("dpi_800"), "0809001f2000"),
               ev(self.at("rate_1000"), "0807000202", d=1)]                                   # 别的设备
        cap = capture(evs)
        cap["devices"].append({"vendorId": 0x046D, "productId": 0xC547, "productName": "别的"})
        an = ac.analyze(self.s, cap, self.acts, VID, PID)
        rows = {r["id"]: r for r in an["actions"]}
        self.assertTrue(an["device_found"])
        self.assertEqual(an["baseline"], 1)
        self.assertEqual([e["x"] for e in rows["rate_500"]["sends"]], ["0807000102"])
        self.assertEqual(rows["rate_500"]["background"], 1)  # 后台轮询去掉了
        self.assertEqual(len(rows["rate_500"]["replies"]), 1)
        self.assertEqual(len(rows["idle"]["sends"]), 2)
        self.assertEqual(len(rows["connect"]["sends"]), 1)
        self.assertEqual(rows["rate_1000"]["sends"], [])  # 别的设备的命令不算
        self.assertEqual(rows["profile_1"]["status"], "skipped")
        t = "\n".join(ac.text(an))
        self.assertIn("录设置 · 网页 https://hub.example.invalid", t)
        self.assertIn("回报率改成 500 Hz —— 1 条命令，去掉后台 1 条", t)
        self.assertIn("发 输出 08: 08 07 00 01 02", t)
        self.assertIn("切回配置 1 —— 跳过", t)

    def test_wrong_device_and_reply_cap(self):
        many = [ev(self.at("rate_500", 0.001 * k), "01", dir="in") for k in range(ac.MAX_REPLIES + 50)]
        an = ac.analyze(self.s, capture(many, vid=1, pid=2), self.acts, VID, PID)
        self.assertFalse(an["device_found"])  # 没有这台：退回看全部设备，并在报告里说明
        r = next(r for r in an["actions"] if r["id"] == "rate_500")
        self.assertEqual(len(r["replies"]), ac.MAX_REPLIES)
        self.assertEqual(r["replies_total"], ac.MAX_REPLIES + 50)
        self.assertIn("录制文件里没有这台设备", "\n".join(ac.text(an)))

    def test_compare(self):
        a = [("out", 8, "0801020304")]
        self.assertEqual(ac.compare([], []), "none")
        self.assertEqual(ac.compare(a, a), "same")
        self.assertEqual(ac.compare(a, [("out", 8, "0801020399")]), "near")
        self.assertEqual(ac.compare(a, [("out", 8, "08ffff0399")]), "diff")
        self.assertEqual(ac.compare(a, a + a), "diff")
        self.assertEqual(ac.compare(a, [("fset", 8, "0801020304")]), "diff")

    def test_parse_capture(self):
        with self.assertRaises(ac.CaptureError):
            ac.parse_capture("not json")
        with self.assertRaises(ac.CaptureError):
            ac.parse_capture(json.dumps({"tool": "别的"}))
        with self.assertRaises(ac.CaptureError):
            ac.parse_capture(json.dumps({"tool": ac.CAPTURE_TOOL, "events": {}}))
        self.assertEqual(ac.parse_capture(json.dumps(capture([])))["page"], "https://hub.example.invalid")

    def test_report_includes_capture(self):
        an = ac.analyze(self.s, capture([ev(self.at("rate_500"), "0807")]), self.acts, VID, PID)
        g = {"key": "k", "vid": VID, "pid": PID, "manufacturer": "", "product": "R1", "brand": "VXE",
             "category": "mouse", "status": "unsupported", "collections": []}
        rep = {**ar.build(g, software=[]), "capture": an}
        self.assertIn("录设置 · 网页", ar.text(rep))
        back = ar.parse_file(ar.file_text(rep))
        self.assertEqual(back["capture"]["actions"][self.idx["rate_500"]]["sends"][0]["x"], "0807")


class LiveTest(unittest.TestCase):
    """实时回传：合并 + 去重、新命令（去掉后台）、连上判断、本机接收端。"""

    def batch(self, started, start, evs, devs=None):
        return {"started": started, "from": start, "page": "https://hub.example.invalid",
                "devices": devs if devs is not None else [{"vendorId": VID, "productId": PID, "productName": "R1"}],
                "events": evs}

    def test_merge_dedupes_resends(self):
        e1, e2, e3 = ev(1, "01"), ev(2, "02"), ev(3, "03")
        cap = ac.merge_live(None, self.batch(7, 0, [e1, e2]))
        self.assertEqual(cap["tool"], ac.CAPTURE_TOOL)
        self.assertTrue(ac.connected(cap, VID, PID))
        self.assertFalse(ac.connected(cap, 1, 2))
        self.assertFalse(ac.connected(None, VID, PID))
        cap = ac.merge_live(cap, self.batch(7, 1, [e2, e3]))      # 重发了一条：只收新的
        self.assertEqual([e["x"] for e in cap["events"]], ["01", "02", "03"])
        cap = ac.merge_live(cap, self.batch(7, 0, [e1, e2, e3]))  # 网页那边没收到回应、从头再发
        self.assertEqual(len(cap["events"]), 3)
        cap = ac.merge_live(cap, self.batch(8, 0, [ev(4, "04")]))  # 网页刷新：新的一次录制
        self.assertEqual(len(cap["events"]), 4)
        bad = [{"t": "x"}, {"t": 5, "d": 0, "dir": "rm -rf", "id": 1, "x": "00"}, "字符串", ev(6, "06")]
        cap = ac.merge_live(cap, self.batch(9, 0, bad))
        self.assertEqual([e["x"] for e in cap["events"]][-1], "06")
        self.assertEqual(len(cap["events"]), 5)  # 格式不对的丢掉
        # 合出来的和下载的录制文件一样能分析
        ac.parse_capture(json.dumps(cap))

    def test_new_sends_skips_background(self):
        acts = ac.actions_for("mouse")
        s = ac.new_session("mouse")
        s["cur_start"] = 100
        ac.mark(s, acts, "done", now=110)   # 连接
        ac.mark(s, acts, "done", now=115)   # 空闲 110~115
        poll = "0803000000000000"
        cap = capture([ev(111, poll), ev(116, "0803000000000001"),  # 和后台只差一个字节（序号）
                       ev(117, "0807000102"), ev(117.5, "0807000102ff", dir="in"), ev(118, "0807", d=3)])
        got = ac.new_sends(s, cap, VID, PID, since=115)
        self.assertEqual([e["x"] for e in got], ["0807000102"])
        self.assertEqual(ac.new_sends(s, cap, VID, PID, since=118), [])
        self.assertEqual(ac.new_sends(s, None, VID, PID, since=0), [])

    def test_server_round_trip(self):
        got = []
        srv = ac.LiveServer("tok12345", got.append, port=0)  # 0 = 系统给一个空闲端口
        self.assertTrue(srv.start())
        try:
            port = srv.httpd.server_address[1]
            self.assertEqual(srv.httpd.server_address[0], "127.0.0.1")  # 只听本机

            def req(method, path, body=None):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request(method, path, body=body, headers={"Content-Type": "text/plain"})
                r = c.getresponse()
                r.read()
                c.close()
                return r

            r = req("OPTIONS", "/presto/tok12345")
            self.assertEqual(r.status, 204)
            self.assertEqual(r.getheader("Access-Control-Allow-Private-Network"), "true")
            self.assertEqual(req("POST", "/presto/wrong", b"{}").status, 404)   # 口令不对不收
            self.assertEqual(req("POST", "/presto/tok12345", b"not json").status, 400)
            self.assertEqual(req("GET", "/presto/tok12345").status, 200)
            body = json.dumps(self.batch(1, 0, [ev(1, "01")])).encode()
            self.assertEqual(req("POST", "/presto/tok12345", body).status, 200)
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["events"][0]["x"], "01")
            # 端口被占用：start 返回 False（退回下载文件）
            other = ac.LiveServer("x", got.append, port=port)
            self.assertFalse(other.start())
        finally:
            srv.stop()
        self.assertIsNone(srv.httpd)


@unittest.skipUnless(shutil.which("node"), "没有 node，跳过录制脚本的实际运行")
class ScriptRunTest(unittest.TestCase):
    """用 node 跑录制脚本：假的 WebHID 设备发几条报告；没有口令时点「下载」检查文件内容，
    有口令时检查实时传给 Presto 的内容。"""

    HARNESS = r"""
const fs = require('fs');
const store = {}; const created = []; const body = []; const timers = []; const posts = [];
const mkEl = (tag) => { const e = { tag, style: {}, children: [], append(...c) { this.children.push(...c); },
  remove() {}, click() {}, get isConnected() { return body.includes(this); } }; created.push(e); return e; };
global.window = global; global.location = { origin: 'https://hub.example.invalid' };
global.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; }, removeItem: (k) => { delete store[k]; } };
global.document = { createElement: mkEl, body: { append: (e) => body.push(e) } };
let blobText = null;
global.Blob = class { constructor(parts) { blobText = parts.join(''); } };
global.URL = { createObjectURL: () => 'blob:x' };
global.fetch = (url, o) => { posts.push({ url, body: JSON.parse(o.body) }); return Promise.resolve({ ok: true }); };
const listeners = [];
global.HIDDevice = class {
  constructor() { this.vendorId = 0x3554; this.productId = 0xF58A; this.productName = 'R1';
    this.collections = [{ usagePage: 0xFF02, usage: 2, inputReports: [{ reportId: 8 }], outputReports: [{ reportId: 8 }], featureReports: [] }]; }
  addEventListener(n, f) { listeners.push(f); }
  async open() {} async sendReport(id, data) { return 'sent'; } async sendFeatureReport() {}
  async receiveFeatureReport(id) { return new DataView(new Uint8Array([id, 1, 2]).buffer); }
};
const dev = new HIDDevice();
Object.defineProperty(globalThis, 'navigator', { value: { hid: { getDevices: async () => [], requestDevice: async () => [dev] } }, configurable: true });
global.setInterval = (f) => { timers.push(f); return 0; };
const tick = async () => { for (let k = 0; k < 3; k++) { timers.forEach((f) => f()); await new Promise((r) => setImmediate(r)); } };
const src = fs.readFileSync(process.argv[2], 'utf8');
eval(src);
(async () => {
  const [d] = await navigator.hid.requestDevice({});
  await d.open();
  const ret = await d.sendReport(8, new Uint8Array([7, 0, 1, 2]));
  await d.receiveFeatureReport(6);
  listeners.forEach((f) => f({ device: d, reportId: 8, data: new DataView(new Uint8Array([9, 9]).buffer) }));
  eval(src);  // 再点一次书签：不会重复挂钩
  await d.sendFeatureReport(5, new Uint8Array([1]));
  await tick();
  const btn = created.find((e) => e.tag === 'button');
  const label = created.find((e) => e.tag === 'span' && typeof e.textContent === 'string' && e.textContent.includes('条'));
  const out = { ret, listeners: listeners.length, posts, btnHidden: btn.style.display === 'none',
    label: label ? label.textContent : '' };
  if (process.argv[3] === 'download') {
    btn.onclick();
    const a = created.filter((e) => e.tag === 'a').pop();
    Object.assign(out, { download: a.download, file: JSON.parse(blobText), left: Object.keys(store).length });
  }
  process.stdout.write(JSON.stringify(out));
})();
"""

    def run_js(self, script: str, mode: str) -> dict:
        with tempfile.TemporaryDirectory() as d:
            h, js = Path(d) / "h.js", Path(d) / "s.js"
            h.write_text(self.HARNESS, "utf-8")
            js.write_text(script, "utf-8")
            out = subprocess.run(["node", str(h), str(js), mode], capture_output=True, text=True, encoding="utf-8",
                                 timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])  # 前面是脚本自己的 console.log

    def test_records_and_downloads(self):
        r = self.run_js(ac.script_text(), "download")
        self.assertEqual(r["ret"], "sent")          # 原来的调用照常返回
        self.assertEqual(r["listeners"], 1)         # 点两次也只挂一个监听
        self.assertEqual(r["posts"], [])            # 没有口令：不往外发
        self.assertFalse(r["btnHidden"])
        self.assertTrue(r["download"].startswith("presto-capture-") and r["download"].endswith(".json"))
        self.assertEqual(r["left"], 0)              # 下载后清掉本地存储
        cap = ac.parse_capture(json.dumps(r["file"]))
        self.assertEqual(cap["page"], "https://hub.example.invalid")
        self.assertEqual(cap["devices"][0]["vendorId"], VID)
        self.assertEqual(cap["devices"][0]["collections"][0]["output"], [8])
        self.assertEqual([(e["dir"], e["id"], e["x"]) for e in cap["events"]],
                         [("out", 8, "07000102"), ("fget", 6, "060102"), ("in", 8, "0909"), ("fset", 5, "01")])

    def test_live_push(self):
        r = self.run_js(ac.script_text("tok12345", 47615), "live")
        self.assertTrue(r["posts"])
        self.assertTrue(all(p["url"] == "http://127.0.0.1:47615/presto/tok12345" for p in r["posts"]))
        cap = None
        for p in r["posts"]:  # Presto 这边照样合并：重发的去掉
            self.assertTrue(all("key" not in d for d in p["body"]["devices"]))
            cap = ac.merge_live(cap, p["body"])
        self.assertEqual([e["x"] for e in cap["events"]], ["07000102", "060102", "0909", "01"])
        self.assertTrue(ac.connected(cap, VID, PID))
        self.assertTrue(r["btnHidden"])            # 连上了：不用下载
        self.assertIn("已连上 Presto", r["label"])


class UiTest(unittest.TestCase):
    """对话框：选类型 → 录设置（实时回传自动打勾、没有这项 / 重做 / 可选项、读录制文件）→ 发送页导出；关掉再打开接着做。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.APP = QApplication.instance() or QApplication([])
        from qa_native_design import load_ui
        cls.data = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "presto-tests/mss-adapt-cap-tests"
        shutil.rmtree(cls.data, ignore_errors=True)
        cls.ui = load_ui(cls.data / "data")
        from PySide6.QtTest import QTest
        cls.QTest = QTest
        cls.APP.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求")),
                       patch.object(cls.ui.GlobalHotkeys, "_register", return_value=True),
                       patch.object(cls.ui.GlobalHotkeys, "_unregister"),
                       patch.object(ac, "IDLE_SECONDS", 1), patch.object(ac, "QUIET", 0.2),
                       patch.object(ac.LiveServer, "start", return_value=False)]  # 不占真端口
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

    def group(self):
        g = dict(next(x for x in self.w.ctl.DEMO_OTHER if x["key"] == "demo-vxe"))
        g["collections"] = [dict(c) for c in self.ui.AdaptDialog.DEMO_COLLECTIONS]
        return g

    def dialog(self, sub="s"):
        dd = self.data / sub
        with patch("adapt_report.installed_software", return_value=[]):
            dlg = self.ui.AdaptDialog(self.group(), self.w, demo=False, data_dir=dd)
            self.assertTrue(self.wait_for(lambda: dlg.rep is not None))
        return dlg, dd

    def live(self, dlg, evs, devs=True):
        n = len((dlg.capture or {}).get("events", []))
        dev = [{"vendorId": VID, "productId": PID, "productName": "R1", "collections": []}] if devs else []
        dlg._on_live({"started": 1, "from": n, "page": "https://hub.example.invalid", "devices": dev, "events": evs})

    def cur(self, dlg):
        return ac.current_index(dlg.session, dlg.actions)

    def test_flow(self):
        dlg, dd = self.dialog("flow")
        self.assertEqual(dlg.page, "pick")
        self.assertEqual(dlg.steps.current, 1)
        self.assertFalse(dlg.back_btn.isVisibleTo(dlg))
        self.assertFalse(dlg.known_badge.isVisibleTo(dlg))
        self.assertEqual(dlg.yesButton.text(), "下一步：录设置")
        dlg.pick("keyboard")
        self.assertEqual(dlg.actions[2]["id"], "kprofile_2")
        dlg.pick("mouse")
        dlg.yesButton.click()
        self.assertEqual(dlg.page, "rec")
        self.assertTrue(dlg.pages["rec"].isVisibleTo(dlg) and not dlg.pages["pick"].isVisibleTo(dlg))
        self.assertTrue(dlg.server_failed)                     # 端口用不了 → 提示下载文件
        self.assertEqual(dlg.link_title.text(), "没法实时接收")
        self.assertTrue(dlg.bookmark.url.startswith("javascript:"))
        self.assertEqual(dlg.yesButton.text(), "先跳过，去发送")
        self.assertEqual(dlg.rows[0].state, "cur")
        # 网页连上了（录制脚本报上这台设备）→ 「连接」自动打勾
        self.live(dlg, [])
        self.assertTrue(dlg.linked)
        self.assertEqual(dlg.link_title.text(), "已连上网页")
        self.assertEqual(self.cur(dlg), 1)
        # 空闲：倒计时自己打勾；这时网页的后台命令记下来
        self.live(dlg, [{"t": time.time() * 1000, "d": 0, "dir": "out", "id": 8, "x": "0803000000"}])
        self.assertTrue(self.wait_for(lambda: self.cur(dlg) == 2, 4))
        # 改回报率：后台命令不算；收到新命令、安静一会儿 → 自动打勾跳下一项
        self.live(dlg, [{"t": time.time() * 1000, "d": 0, "dir": "out", "id": 8, "x": "0803000001"}])
        self.QTest.qWait(400)
        self.assertEqual(self.cur(dlg), 2)
        self.assertEqual(dlg.rows[2].btn.text(), "没有这项")
        self.live(dlg, [{"t": time.time() * 1000, "d": 0, "dir": "out", "id": 8, "x": "0807000102"}])
        self.assertTrue(self.wait_for(lambda: self.cur(dlg) == 3, 3))
        self.assertEqual(dlg.rows[2].state, "done")
        self.assertEqual(dlg.rows[2].note.text(), "收到 1 条")
        # 没有这项 → 跳过；重做 → 回到它
        dlg.rows[3].btn.click()
        self.assertEqual(dlg.rows[3].state, "skipped")
        dlg.undo_btn.click()
        self.assertEqual(self.cur(dlg), 3)
        self.assertEqual(dlg.count_lbl.text(), "1 / 8")
        # 进度存盘了（定时存：关对话框时也会存）
        dlg._flush_save()
        saved = ac.load_session(ac.session_path(dd, VID, PID))
        self.assertEqual(len(saved["marks"]), 3)
        self.assertTrue(saved["picked"])
        self.assertEqual(len(saved["capture"]["events"]), 3)
        # 可选项：展开后清单变长，做过可选项就不收起
        n = len(dlg.rows)
        dlg.more_btn.click()
        self.assertGreater(len(dlg.rows), n)
        self.assertEqual(len(dlg.rows), len(dlg.actions))
        self.assertEqual(dlg.more_btn.text(), "收起可选项")
        dlg.more_btn.click()
        self.assertEqual(len(dlg.rows), n)
        # 录制文件（传不过来时）
        bad = dd / "bad.json"
        bad.write_text("{}", "utf-8")
        self.assertFalse(dlg.load_capture_file(str(bad)))
        self.assertTrue(dlg.file_btn.text().startswith("读不了"))
        # 发送页：统计、导出（带录到的命令，已脱敏）
        dlg.yesButton.click()
        self.assertEqual(dlg.page, "send")
        self.assertEqual(dlg.steps.current, 3)
        self.assertEqual(dlg.steps.skipped, {2})               # 没有测试：画成跳过
        self.assertFalse(dlg.yesButton.isVisibleTo(dlg))
        self.assertIn(">1<", dlg.stat_rec.value.text())
        self.assertIn("开发者会发测试文件", dlg.stat_test.value.text())
        out = dd / "report.txt"
        self.assertEqual(dlg.export(str(out)), str(out))
        back = ar.parse_file(out.read_text("utf-8"))
        self.assertEqual(back["capture"]["actions"][2]["sends"][0]["x"], "0807000102")
        self.assertEqual(back["notes"]["driver"], "https://hub.example.invalid")
        dlg.back_btn.click()
        self.assertEqual(dlg.page, "rec")                      # 没测试：上一步直接回录设置
        dlg.close()
        dlg.deleteLater()
        # 关掉再打开：直接回到录设置，接着上次的进度，录到的命令也还在
        dlg2, _ = self.dialog("flow")
        self.assertEqual(dlg2.page, "rec")
        self.assertEqual(self.cur(dlg2), 3)
        self.assertIsNotNone(dlg2.analysis)
        dlg2.restart_btn.click()
        self.assertEqual(self.cur(dlg2), 0)
        self.assertIsNone(dlg2.analysis)
        dlg2.close()
        dlg2.deleteLater()

    def test_manual_without_link(self):
        """网页没连上（用下载文件的办法）：每项手动点「做完了」，最后「都改回了」。"""
        dlg, _ = self.dialog("manual")
        dlg.yesButton.click()
        self.assertEqual(dlg.rows[0].btn.text(), "连上了")
        dlg.rows[0].btn.click()
        self.assertTrue(self.wait_for(lambda: self.cur(dlg) == 2, 4))
        self.assertEqual(dlg.rows[2].btn.text(), "做完了")
        while dlg.actions[self.cur(dlg)]["kind"] == "change":
            dlg.rows[self.cur(dlg)].btn.click()
        self.assertEqual(dlg.rows[self.cur(dlg)].btn.text(), "都改回了")
        dlg.rows[self.cur(dlg)].btn.click()
        self.assertTrue(ac.finished(dlg.session, dlg.actions))
        self.assertEqual(dlg.yesButton.text(), "下一步：发送")
        dlg.close()
        dlg.deleteLater()

    def test_demo_does_not_save(self):
        g = self.group()
        with patch("adapt_report.installed_software", side_effect=AssertionError("演示模式不读安装记录")):
            dlg = self.ui.AdaptDialog(g, self.w, demo=True)
            self.assertTrue(self.wait_for(lambda: dlg.rep is not None))
        self.assertIsNone(dlg.session_file)
        dlg._primary()
        self.assertEqual(dlg.page, "rec")
        dlg.copy_bookmark()
        self.assertTrue(self.APP.clipboard().text().startswith("javascript:"))
        dlg.demo_step()  # 假装网页连上
        self.assertTrue(dlg.linked)
        self.assertEqual(self.cur(dlg), 1)
        dlg.close()
        dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
