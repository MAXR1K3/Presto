"""实测轮询率：Raw Input 头解析（设备句柄含 ≥0x80 字节时不能报错——雷蛇鼠标 2026-12-02 踩过，每个鼠标事件弹一次错误框）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from qa_native_design import load_ui


def hdr(dw_type: int, handle: int) -> bytes:
    return dw_type.to_bytes(4, "little") + (48).to_bytes(4, "little") + handle.to_bytes(8, "little") + bytes(8)


class RawHeaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = load_ui(Path(tempfile.mkdtemp()) / "data")

    def test_high_bytes_handle(self):
        for h in (0x0000_0000_9F8A_04C1, 0x0000_0000_0001_0080, 0xFFFF_FFFF_FFFF_FF80, 0x0003_0045):
            self.assertEqual(self.ui.raw_mouse_handle(hdr(0, h)), h)

    def test_not_mouse(self):
        self.assertIsNone(self.ui.raw_mouse_handle(hdr(1, 0x1234)))  # 键盘
        self.assertIsNone(self.ui.raw_mouse_handle(b"\x00" * 8))


if __name__ == "__main__":
    unittest.main()
