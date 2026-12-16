"""设计 token 门禁：界面代码不许新增写死的颜色 / 字号（规则见 tools/check_tokens.py）。"""
import importlib.util
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_tokens", ROOT / "tools" / "check_tokens.py")
ct = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ct)


class TokenGateTest(unittest.TestCase):
    def test_no_new_hardcoded_values(self):
        problems, _ = ct.check()
        self.assertEqual(problems, [], "\n新增了写死的颜色 / 字号，改用 tokens.py，"
                         "确实要写死就在行尾加 # token-ok: 理由：\n" + "\n".join(problems))

    def _check_source(self, src, baseline):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ui.py"
            f.write_text(src, encoding="utf-8")
            with mock.patch.object(ct, "files", return_value=[f]), \
                    mock.patch.object(ct, "load_baseline", return_value={"ui.py": Counter(baseline)}):
                return ct.check()

    def test_catches_each_rule(self):
        src = ('a = QColor("#12AB34")\n'
               "b = QColor(255, 255, 255, 30)\n"
               "f.setPixelSize(13)\n"
               'css = f"font-size:11px"\n')
        problems, _ = self._check_source(src, {})
        self.assertEqual(len(problems), 4)

    def test_baseline_and_marker_pass(self):
        src = ('a = QColor("#12AB34")\n'
               'b = QColor("#000000")  # token-ok: 插画\n'
               "c = tk.color('text')\n"
               "f.setPixelSize(tk.F_BODY)\n")
        problems, fixed = self._check_source(src, {'a = QColor("#12AB34")': 1})
        self.assertEqual(problems, [])
        self.assertEqual(fixed, 0)

    def test_copy_of_baseline_line_is_new(self):
        line = 'a = QColor("#12AB34")'
        problems, _ = self._check_source(line + "\n" + line + "\n", {line: 1})
        self.assertEqual(len(problems), 1)

    def test_reports_fixed(self):
        _, fixed = self._check_source("x = 1\n", {'a = QColor("#12AB34")': 1})
        self.assertEqual(fixed, 1)


if __name__ == "__main__":
    unittest.main()
