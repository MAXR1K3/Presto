"""Native design regression tests. UI fixtures only; no HID/Sonar access."""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qa_native_design import load_ui


class NativeDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "presto-tests/mss-native-design-tests"
        cls.ui = load_ui(scratch / "data")
        from PySide6.QtGui import QFont, QFontMetricsF, QPainter
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QAbstractAnimation
        from ui_kit import Theme, setTheme
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.QFont, cls.QFontMetricsF, cls.QPainter = QFont, QFontMetricsF, QPainter
        cls.Animation = QAbstractAnimation
        cls.Theme, cls.setTheme = Theme, staticmethod(setTheme)
        cls.ui.apply_font("Microsoft YaHei UI")

    def setUp(self):
        self.widgets = []
        self.app.setProperty("reduceMotion", False)
        self.setTheme(self.Theme.LIGHT)

    def tearDown(self):
        from PySide6.QtCore import QEvent
        for widget in self.widgets:
            if hasattr(widget, "anim"):
                widget.anim.stop()
            if hasattr(widget, "timer"):
                widget.timer.stop()
            widget.hide()
            widget.deleteLater()
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def keep(self, widget):
        self.widgets.append(widget)
        return widget

    def paint_fonts(self, widget):
        fonts = []
        base = self.QPainter
        font_type = self.QFont

        class RecordingPainter(base):
            def setFont(self, font):
                fonts.append(font_type(font))
                return super().setFont(font)

        with patch.object(self.ui, "QPainter", RecordingPainter):
            image = widget.grab()
            self.assertFalse(image.isNull())
        self.assertTrue(fonts, "必须来自实际 paintEvent，不能只检查字体 token")
        return fonts

    def test_battery_font_really_has_stable_digits(self):
        for family in ("Microsoft YaHei UI", "Segoe UI"):
            with self.subTest(family=family):
                glyph = self.keep(self.ui.BatteryGlyph())
                glyph.setFont(self.QFont(family))
                glyph.set(100)
                font = self.paint_fonts(glyph)[-1]
                metrics = self.QFontMetricsF(font)
                widths = [metrics.horizontalAdvance(text) for text in ("1111", "2222", "8888", "0000")]
                self.assertLess(max(widths) - min(widths), .05, widths)

    def test_caption_has_readable_line_height(self):
        label = self.keep(self.ui.caption("辅助说明", None))
        self.assertGreaterEqual(label.minimumHeight(), 16)

    def test_group_retains_two_pixel_spacing(self):
        group = self.keep(self.ui.group("设置组", None))
        self.assertEqual(group.cardLayout.spacing(), 2)

    def test_group_identifies_only_first_and_last_outer_corners(self):
        group = self.keep(self.ui.group("设置组", None))
        cards = [self.ui.setting_card(self.ui.FIF.SETTING, text, "说明", self.ui.QWidget(group), group)
                 for text in ("第一项", "第二项", "第三项")]
        for card in cards:
            group.addSettingCard(card)
        self.assertEqual([card.property("groupPosition") for card in cards], ["first", "middle", "last"])

    def test_small_active_text_meets_contrast_target(self):
        def luminance(color):
            values = [channel / 255 for channel in color.getRgb()[:3]]
            values = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in values]
            return sum(value * weight for value, weight in zip(values, (.2126, .7152, .0722)))
        for theme in (self.Theme.LIGHT, self.Theme.DARK):
            with self.subTest(theme=theme):
                self.setTheme(theme)
                foreground = luminance(self.ui.tk.color("text3"))
                background = luminance(self.ui.tk.color("card"))
                ratio = (max(foreground, background) + .05) / (min(foreground, background) + .05)
                self.assertGreaterEqual(ratio, 4.5)

    def test_toast_uses_shared_enter_duration(self):
        toast = self.keep(self.ui.Toast())
        toast.popup("界面测试", "1000 → 4000 Hz", "仅演示，不连接硬件", True, 1, "右下角")
        self.assertEqual(toast.anim.duration(), self.ui.Toast.SLIDE_MS)

    def test_toasts_never_take_focus(self):
        """打游戏时弹提示：不激活、不接收焦点；能接鼠标（拖走 / 点击淡出），里面的文字不抢鼠标。"""
        from PySide6.QtCore import Qt
        for cls in (self.ui.Toast, self.ui.DeviceToast):
            toast = self.keep(cls())
            flags = toast.windowFlags()
            self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus, cls.__name__)
            self.assertFalse(flags & Qt.WindowTransparentForInput, cls.__name__)
            self.assertTrue(toast.testAttribute(Qt.WA_ShowWithoutActivating))
            self.assertFalse(toast.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_toast_does_not_animate_when_system_motion_is_reduced(self):
        self.app.setProperty("reduceMotion", True)
        toast = self.keep(self.ui.Toast())
        toast.popup("界面测试", "1000 → 4000 Hz", "仅演示，不连接硬件", True, 1, "右下角")
        self.assertNotEqual(toast.anim.state(), self.Animation.Running)

    def test_toast_exit_is_shorter_and_can_be_reversed(self):
        from PySide6.QtTest import QTest
        toast = self.keep(self.ui.Toast())
        toast.popup("首次", "1000 Hz", "仅演示", True, 10, "右下角")
        toast.dismiss()
        self.assertLess(toast.anim.duration(), self.ui.Toast.SLIDE_MS)
        toast.popup("重新打开", "8000 Hz", "仅演示", True, 10, "右下角")
        # 等到动画走完（最多 1 秒）：整套一起跑时界面线程会被占住，固定等 T_ENTER + 50 毫秒偶尔差最后一帧
        for _ in range(40):
            QTest.qWait(25)
            if toast.windowOpacity() >= 0.999:
                break
        QTest.qWait(self.ui.tk.T_ENTER + 50)
        self.assertTrue(toast.isVisible())
        self.assertAlmostEqual(toast.windowOpacity(), 1.0)

    def test_reduced_motion_dismisses_toast_immediately(self):
        self.app.setProperty("reduceMotion", True)
        toast = self.keep(self.ui.Toast())
        toast.popup("测试", "1000 Hz", "仅演示", True, 10, "右下角")
        toast.dismiss()
        self.assertFalse(toast.isVisible())
        self.assertNotEqual(toast.timer.state(), self.Animation.Running)

    def test_setting_notification_finishes_live_animation(self):
        import ctypes
        from ctypes import wintypes
        from PySide6.QtTest import QTest
        ladder = self.keep(self.ui.RateLadder())
        ladder.set_rate(8000)
        message = wintypes.MSG()
        message.message = 0x001A
        watcher = self.ui.SystemAppearanceWatcher()
        with patch.object(self.ui, "read_system_motion_enabled", return_value=False):
            self.assertEqual(watcher.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(message)), (False, 0))
            QTest.qWait(20)
        self.assertTrue(self.app.property("reduceMotion"))
        self.assertEqual(ladder.anim.state(), self.Animation.Stopped)
        self.assertEqual(ladder._get(), float(len(self.ui.RATES)))

    def test_failed_system_read_does_not_reenable_animation(self):
        self.app.setProperty("reduceMotion", True)
        with patch.object(self.ui, "read_system_motion_enabled", return_value=None):
            self.ui.sync_system_motion()
        self.assertTrue(self.app.property("reduceMotion"))

    def test_maximum_battery_value_fits_its_text_area(self):
        glyph = self.keep(self.ui.BatteryGlyph())
        glyph.set(100)
        font = self.paint_fonts(glyph)[-1]
        self.assertLessEqual(self.QFontMetricsF(font).horizontalAdvance("100%"), glyph.width() - 30)

    def test_status_readout_does_not_move_when_digit_count_changes(self):
        card = self.keep(self.ui.StatusCard())
        card.resize(780, 120)
        card.show()
        positions = []
        for text in ("—", "125 Hz", "8000 Hz"):
            card.rate.setText(text)
            self.app.processEvents()
            positions.append((card.rate.x(), card.rate.width()))
        self.assertEqual(positions, [positions[0]] * len(positions))


if __name__ == "__main__":
    unittest.main(verbosity=2)
