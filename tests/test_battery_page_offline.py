"""续航页：设备有电量记录、但现在都没连接时也要能打开（2026-12-16：手柄用过、没连着，点「续航」直接闪退）。"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))


class OfflineDevicesTest(unittest.TestCase):
    def test_opens_with_records_only(self):
        from PySide6.QtWidgets import QApplication
        from qa_native_design import load_ui
        ui = load_ui(Path(os.environ["LOCALAPPDATA"]) / "Temp" / "mss-battery-offline")
        app = QApplication.instance() or QApplication([])
        w = ui.MainWindow(demo=True)
        self.addCleanup(w.quit_app)
        now = time.time()
        st = {"start": now - 9000, "start_pct": 80, "pct": 60, "low": 60, "seen": now - 60, "used": 7200, "drop": 20,
              "exact": True, "why": "charge"}
        page, dev = w.battery, w.devices
        with patch.object(w.ctl.runtime, "state", {"uid-aaaaaa": dict(st)}), \
                patch.object(w.ctl.headset_runtime, "state", {"headset": dict(st)}), \
                patch.object(w.ctl.pad_runtime, "state", {"gamepad": dict(st)}), \
                patch.object(dev.headset_card, "info", {}), patch.object(dev.gamepad_card, "pad", lambda: None), \
                patch.object(page, "isVisible", lambda: True):
            page.refresh()  # 直接调：在 showEvent 里出错会被 Qt 吞掉或直接闪退，测不出来
            app.processEvents()
            self.assertLessEqual({"uid-aaaaaa", "headset", "gamepad"}, set(page.cards))
            self.assertEqual(page.cards["gamepad"].state.text(), "关机或不在范围内")
            self.assertEqual(page.cards["gamepad"].pct.text(), "60%")


if __name__ == "__main__":
    unittest.main()
