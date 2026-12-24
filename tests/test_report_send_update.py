"""参与适配报告一键发送（report_send：中转服务 → 企业微信群机器人 → Telegram 机器人）+ 检查新版本（updater，GitHub 发布页）。网络全 mock。"""
from __future__ import annotations

import io
import json
import re
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import report_send as rs  # noqa: E402
import updater as up  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ReportSendTest(unittest.TestCase):
    def setUp(self):
        # 这几项只测 Telegram：企业微信关掉
        p = patch.dict("os.environ", {"PRESTO_TG_TOKEN": "123:abc", "PRESTO_TG_CHAT": "42", "PRESTO_WECOM_KEY": "",
                                      "PRESTO_RELAY_URL": ""})
        p.start()
        self.addCleanup(p.stop)

    def test_sends_document_with_caption(self):
        seen = {}

        def fake(req):
            seen["url"], seen["body"], seen["ct"] = req.full_url, req.data, req.headers["Content-type"]
            return _Resp(b'{"ok": true}')
        with patch.object(rs, "_open", fake):
            cap = rs.caption("P-1532-00D4-AB12", "Basilisk Mobile · Razer · 1532:00D4", "3.7", "  @me ", "测试通过 2 项")
            self.assertEqual(rs.send("报告正文", "Presto-P-1532-00D4-AB12.txt", cap), "Telegram")
        self.assertEqual(seen["url"], "https://api.telegram.org/bot123:abc/sendDocument")
        body = seen["body"].decode("utf-8")
        self.assertIn('name="chat_id"\r\n\r\n42', body)
        self.assertIn("联系方式：@me", body)
        self.assertIn('filename="Presto-P-1532-00D4-AB12.txt"', body)
        self.assertIn("报告正文", body)
        self.assertTrue(seen["ct"].startswith("multipart/form-data; boundary="))

    def test_errors_are_short_sentences(self):
        def offline(req):
            raise urllib.error.URLError("timed out")
        with patch.object(rs, "_open", offline), self.assertRaisesRegex(rs.SendError, "连不上 Telegram"):
            rs.send("x", "a.txt", "c")

        def rate(req):
            raise urllib.error.HTTPError(req.full_url, 429, "x", {}, io.BytesIO(b'{"ok":false}'))
        with patch.object(rs, "_open", rate), self.assertRaisesRegex(rs.SendError, "太频繁"):
            rs.send("x", "a.txt", "c")

    def test_not_configured_and_ticket(self):
        with patch.dict("os.environ", {"PRESTO_TG_TOKEN": "", "PRESTO_TG_CHAT": "", "PRESTO_WECOM_KEY": ""}), \
             patch.object(rs, "BOT_TOKEN", ""), patch.object(rs, "CHAT_ID", ""), patch.object(rs, "WECOM_KEY", ""):
            self.assertFalse(rs.configured())
            with self.assertRaises(rs.SendError):
                rs.send("x", "a.txt", "c")
        self.assertRegex(rs.new_ticket(0x1532, 0xD4), r"^P-1532-00D4-[0-9A-F]{4}$")
        self.assertLessEqual(len(rs.caption("t", "d", "1", "c" * 5000)), rs.CAPTION_MAX)


class WecomTest(unittest.TestCase):
    """企业微信群机器人：先传文件拿 media_id，再发说明、发文件；出错退到 Telegram。"""

    def setUp(self):
        p = patch.dict("os.environ", {"PRESTO_WECOM_KEY": "k-1", "PRESTO_TG_TOKEN": "123:abc", "PRESTO_TG_CHAT": "42",
                                      "PRESTO_RELAY_URL": ""})
        p.start()
        self.addCleanup(p.stop)
        self.calls = []

    def fake(self, upload=b'{"errcode":0,"media_id":"m-9"}', send=b'{"errcode":0}', tg=b'{"ok":true}'):
        def f(req):
            self.calls.append((req.full_url, req.data))
            if "upload_media" in req.full_url:
                return _Resp(upload)
            if "qyapi" in req.full_url:
                return _Resp(send)
            return _Resp(tg)
        return f

    def test_upload_then_send(self):
        with patch.object(rs, "_open", self.fake()):
            self.assertEqual(rs.send("报告正文", "Presto-P-1532-00D4-AB12.txt", "说明 编号"), "企业微信")
        urls = [u for u, _ in self.calls]
        self.assertEqual(urls[0], "https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media?key=k-1&type=file")
        self.assertEqual(urls[1:], ["https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k-1"] * 2)
        up_body = self.calls[0][1].decode("utf-8")
        self.assertIn('name="media"; filename="Presto-P-1532-00D4-AB12.txt"', up_body)
        self.assertIn("报告正文", up_body)
        text_msg, file_msg = (json.loads(d) for _, d in self.calls[1:])
        self.assertEqual(text_msg, {"msgtype": "text", "text": {"content": "说明 编号"}})
        self.assertEqual(file_msg, {"msgtype": "file", "file": {"media_id": "m-9"}})

    def test_chinese_file_name_made_safe(self):
        with patch.object(rs, "_open", self.fake()):
            rs.send("x", "Presto-体检.txt", "c")
        self.assertIn('filename="Presto-__.txt"', self.calls[0][1].decode("utf-8"))

    def test_falls_back_to_telegram(self):
        with patch.object(rs, "_open", self.fake(upload=b'{"errcode":93000,"errmsg":"invalid webhook url"}')):
            self.assertEqual(rs.send("x", "a.txt", "c"), "Telegram")
        self.assertIn("api.telegram.org", self.calls[-1][0])

    def test_both_fail_reports_wecom_reason(self):
        def off(req):
            raise urllib.error.URLError("down")
        with patch.object(rs, "_open", off), self.assertRaisesRegex(rs.SendError, "连不上企业微信"):
            rs.send("x", "a.txt", "c")
        with patch.dict("os.environ", {"PRESTO_TG_TOKEN": ""}), patch.object(rs, "BOT_TOKEN", ""), \
                patch.object(rs, "_open", self.fake(send=b'{"errcode":45009,"errmsg":"api freq out of limit"}')), \
                self.assertRaisesRegex(rs.SendError, "企业微信拒收 · api freq"):
            rs.send("x", "a.txt", "c")


class NoSecretsTest(unittest.TestCase):
    def test_no_secrets_in_source(self):
        """程序公开分发：密钥不能写进代码（只放中转服务 / 环境变量里）。"""
        self.assertEqual((rs.WECOM_KEY, rs.BOT_TOKEN, rs.CHAT_ID), ("", "", ""))
        root = Path(__file__).resolve().parents[1]
        pat = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")
        hits = [f"{f.name}:{n}" for f in (*root.glob("*.py*"), *(root / "tools").rglob("*.*")) if f.is_file()
                for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
                if pat.search(line) and "GUID" not in line.upper()]
        self.assertEqual(hits, [])


class RelayTest(unittest.TestCase):
    """自己的中转服务：配置了就先走它，请求里不带任何密钥；不行再退到后两条。"""
    ENV = {"PRESTO_RELAY_URL": "https://relay.example/r", "PRESTO_WECOM_KEY": "k-1", "PRESTO_TG_TOKEN": "123:abc",
           "PRESTO_TG_CHAT": "42"}

    def setUp(self):
        p = patch.dict("os.environ", self.ENV)
        p.start()
        self.addCleanup(p.stop)

    def test_relay_first_without_secrets(self):
        seen = []

        def ok(req):
            seen.append(req)
            return _Resp(b'{"ok":true}')
        with patch.object(rs, "_open", ok):
            self.assertEqual(rs.send("正文", "Presto-体检.txt", "说明"), "中转服务")
        self.assertEqual([r.full_url for r in seen], ["https://relay.example/r"])
        self.assertEqual(json.loads(seen[0].data), {"caption": "说明", "filename": "Presto-__.txt", "text": "正文"})
        self.assertNotIn(b"k-1", seen[0].data)
        self.assertNotIn(b"123:abc", seen[0].data)

    def test_falls_back_when_relay_down(self):
        def f(req):
            if "relay" in req.full_url:
                raise urllib.error.URLError("down")
            return _Resp(b'{"errcode":0,"media_id":"m"}')
        with patch.object(rs, "_open", f):
            self.assertEqual(rs.send("x", "a.txt", "c"), "企业微信")

    def test_relay_only(self):
        with patch.dict("os.environ", {"PRESTO_WECOM_KEY": "", "PRESTO_TG_TOKEN": "", "PRESTO_TG_CHAT": ""}), \
                patch.object(rs, "BOT_TOKEN", ""), patch.object(rs, "CHAT_ID", ""):
            self.assertTrue(rs.configured())

            def busy(req):
                raise urllib.error.HTTPError(req.full_url, 429, "x", {}, io.BytesIO(b""))
            with patch.object(rs, "_open", busy), self.assertRaisesRegex(rs.SendError, "太频繁"):
                rs.send("x", "a.txt", "c")
            with patch.object(rs, "_open", lambda r: _Resp(b'{"ok":false}')), self.assertRaisesRegex(rs.SendError, "中转"):
                rs.send("x", "a.txt", "c")


class UpdaterTest(unittest.TestCase):
    def test_versions(self):
        self.assertTrue(up.newer("v3.7", "3.6"))
        self.assertTrue(up.newer("3.6.1", "3.6"))
        self.assertFalse(up.newer("3.6", "3.6.0"))
        self.assertFalse(up.newer("v3.5", "3.6"))
        self.assertFalse(up.newer("nightly", "3.6"))
        self.assertEqual(up.summary("## 新支持\n- 雷蛇 Basilisk Mobile\n\n细节……"), "新支持 · 雷蛇 Basilisk Mobile")

    def test_summary_is_first_paragraph(self):
        for nl in ("\n", "\r\n"):  # GitHub 网页上填的说明换行是 \r\n
            self.assertEqual(up.summary(nl.join(["新界面。", "", "## 下载", "", "- 安装版"])), "新界面。")

    def test_check_picks_setup_asset(self):
        rel = {"tag_name": "v3.7", "html_url": "https://github.com/o/r/releases/tag/v3.7", "body": "修了好多",
               "assets": [{"name": "Presto-3.7-portable.zip", "browser_download_url": "z"},
                          {"name": "Presto-3.7-Setup.exe", "browser_download_url": "s"}]}
        with patch.object(up, "REPO", "o/r"), patch.object(up, "_get", return_value=json.dumps(rel).encode()):
            r = up.check("3.6")
            self.assertEqual((r["version"], r["download"], r["notes"]), ("3.7", "s", "修了好多"))
            self.assertIsNone(up.check("3.7"))
        with patch.object(up, "REPO", "o/r"), patch.object(up, "_get", side_effect=OSError("墙")):
            self.assertIsNone(up.latest())
        nf = urllib.error.HTTPError("u", 404, "x", {}, io.BytesIO(b""))
        with patch.object(up, "REPO", "o/r"), patch.object(up, "_get", side_effect=nf):
            self.assertEqual(up.latest(), {})  # 还没有发布：查到了，不算失败
            self.assertIsNone(up.check("3.6"))
        with patch.object(up, "REPO", ""):
            self.assertIsNone(up.latest())
            self.assertFalse(up.configured())


if __name__ == "__main__":
    unittest.main()
