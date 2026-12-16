"""启动后窗口底色要是实色：不能停在 Mica 的透明色（2026-12-16：启动后内容区发白、白字看不清，鼠标移进窗口才好）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))


class StartupBackgroundTest(unittest.TestCase):
    def test_solid_after_start(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from qa_native_design import load_ui
        from ui_kit import FluentWindow

        ui = load_ui(Path(os.environ["LOCALAPPDATA"]) / "Temp" / "mss-startup-bg")
        app = QApplication.instance() or QApplication([])
        with patch.object(FluentWindow, "setMicaEffectEnabled", FluentWindow._set_mica):  # 只走状态变化，不碰 Windows 调用
            w = ui.MainWindow(demo=True)
            self.addCleanup(w.quit_app)
            QTest.qWait(400)
            app.processEvents()
            self.assertFalse(w.isMicaEffectEnabled())
            self.assertEqual(w.backgroundColor.alpha(), 255)
            w._set_mica(True)
            self.assertEqual(w.backgroundColor.alpha(), 0, "开着 Mica 时底色透明，露出系统材质")
            w._set_mica(False)
            self.assertEqual(w.backgroundColor.alpha(), 255)


if __name__ == "__main__":
    unittest.main()
