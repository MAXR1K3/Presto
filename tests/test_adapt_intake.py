"""参与适配 → 开发简报（tools/adapt_intake.py）：读导出的报告、找随设置值变化的字节、按类型给清单。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import adapt_intake as ai  # noqa: E402
import adapt_report  # noqa: E402


def send(x: str) -> dict:
    return {"dir": "out", "id": 8, "x": x, "t": 0}


REP = {
    "report": "presto-device-checkup", "report_version": 1, "created": "2026-12-02 12:00",
    "device": {"brand": "VXE", "product": "VXE R1 Pro", "manufacturer": "", "vid": 0x3554, "pid": 0xF58A,
               "version": 0x0100, "category": "mouse", "status": "unsupported", "driver": ""},
    "interfaces": [{"interface": 1, "usage_page": 0xFF02, "usage": 2, "in_len": 17, "out_len": 17,
                    "feature_len": 0, "reports": {"output": [8]}, "similar": ["Pulsar X2 CrazyLight"]}],
    "software": [], "notes": {"driver": "https://www.vxe.com/driver"},
    "capture": {"page": "https://www.vxe.com/driver", "total": 9, "matched": 3, "empty": 0, "baseline": 1,
                "checks": {"same": 1, "near": 0, "diff": 0, "none": 0}, "device_found": True, "devices": [],
                "actions": [
                    {"id": "rate_500", "group": "回报率", "text": "改成 500", "kind": "change", "status": "done",
                     "sends": [send("0701000002")], "replies": [], "background": 0, "check": ""},
                    {"id": "rate_1000", "group": "回报率", "text": "改成 1000", "kind": "change", "status": "done",
                     "sends": [send("0701000001")], "replies": [], "background": 0, "check": ""},
                    {"id": "rate_back", "group": "回报率", "text": "改回", "kind": "restore", "status": "done",
                     "sends": [send("0701000004")], "replies": [], "background": 0, "check": ""}]},
    "verify": [],
}


class IntakeTest(unittest.TestCase):
    def test_reads_exported_report_and_finds_value_byte(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Presto-体检-VXE.txt"
            p.write_text("报告正文……" + adapt_report.file_text.__doc__ + "\n\n----- 机读数据（JSON，请保留）-----\n"
                         + json.dumps(REP, ensure_ascii=False), "utf-8")
            rep = ai.load(str(p))
        self.assertEqual(rep["device"]["pid"], 0xF58A)
        vb = ai.varying_bytes(rep["capture"]["actions"])
        self.assertEqual(vb, [{"group": "回报率", "positions": [4],
                               "values": [("改成 500", "02"), ("改成 1000", "01")]}])  # 「改回」不算
        text = ai.brief(rep)
        for want in ("3554:F58A", "Pulsar X2 CrazyLight", "0701000002", "位置 [4]", "set_dpi_<x>"):
            self.assertIn(want, text)

    def test_family_and_checklist_by_category(self):
        rep = dict(REP, capture=None, device=dict(REP["device"], vid=0x1532, category="keyboard"))
        text = ai.brief(rep)
        self.assertIn("razer_hid.py", text)
        self.assertIn("板载配置", text)
        self.assertIn("没有（用户没录设置", text)


if __name__ == "__main__":
    unittest.main()
