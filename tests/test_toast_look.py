"""提示卡外观：三种尺寸（迷你 / 标准 / 大）、两种材质（液态玻璃 / 不透明，亚克力 12-01 去掉）、透明度；设置页改了马上重建。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class ToastLookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.ui = load_ui(Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-toast-look-tests/data')
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.Qt, cls.QTest = Qt, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setProperty("reduceMotion", True)  # 不等动画
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.present()
        QTest.qWait(300)
        cls.made = []

    @classmethod
    def tearDownClass(cls):
        cls.app.setProperty("reduceMotion", None)
        for t in cls.made:
            t.close()
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def toast(self, *a):
        t = self.ui.Toast(*a)
        self.made.append(t)
        return t

    def test_defaults_are_standard_liquid_glass(self):
        self.assertEqual((self.ui.UI_DEFAULTS["toast_size"], self.ui.UI_DEFAULTS["toast_material"]), ("标准", "液态玻璃"))
        t = self.w.toast
        self.assertEqual((t.size_name, t.material), ("标准", "液态玻璃"))
        self.assertTrue(t.testAttribute(self.Qt.WA_TranslucentBackground))

    def test_sizes(self):
        std, big, mini = self.toast("标准"), self.toast("大"), self.toast("迷你")
        for t in (std, big, mini):
            t.popup("已切换到「FPS 竞技」", "1000 → 4000 Hz", "cs2.exe · 指针精确度 关", True, 3, "右下角")
        self.assertEqual(std.width(), 296)
        self.assertEqual(big.width(), 340)
        self.assertEqual(mini.height(), 40)
        self.assertLess(std.height(), big.height(), "标准比大矮")
        self.assertEqual(mini.rate.text(), "4000 Hz", "迷你只说结果")
        self.assertTrue(mini.detail.isHidden())
        self.assertFalse(std.detail.isHidden())
        self.assertTrue(std.app.isHidden(), "标准不显示程序名，时间和标题同一行")
        self.assertLessEqual(mini.width(), 460)

    def test_materials(self):
        glass, opaque = self.toast("标准", "液态玻璃", 0.55), self.toast("标准", "不透明", 0.55)
        self.assertTrue(glass.testAttribute(self.Qt.WA_TranslucentBackground))
        self.assertFalse(opaque.testAttribute(self.Qt.WA_TranslucentBackground))
        old = self.toast("标准", "亚克力", 0.55)
        self.assertEqual(old.material, "不透明", "去掉的亚克力按不透明")
        self.assertFalse(old.testAttribute(self.Qt.WA_TranslucentBackground))
        self.assertEqual([v for _, v in self.ui.TOAST_MATERIAL_CHOICES], ["液态玻璃", "不透明"])
        self.assertEqual(self.toast("标准", "玻璃?", 5).material, "液态玻璃", "不认识的材质用默认")
        self.assertEqual(self.toast("标准", "液态玻璃", 5).opacity, 1.0)
        self.assertEqual(self.toast("标准", "液态玻璃", 0).opacity, 0.2, "最低 20%，免得字看不见")

    def test_liquid_is_clear_with_halo_text(self):
        """液态玻璃清透：不用系统模糊（所以能用胶囊 / 大圆角），字加光晕；不透明不加光晕、小圆角。"""
        liquid = self.toast("迷你", "液态玻璃", 0.55)
        liquid.popup("已切换到「FPS」", "4000 Hz", "", True, 3, "右下角")
        self.assertEqual(liquid._radius(), liquid.height() / 2, "迷你液态玻璃是胶囊")
        self.assertIsNotNone(liquid.title.halo)
        opaque = self.toast("迷你", "不透明", 0.55)
        opaque.popup("已切换到「FPS」", "4000 Hz", "", True, 3, "右下角")
        self.assertEqual(opaque._radius(), self.ui.Toast.RADIUS)
        self.assertIsNone(opaque.title.halo)
        self.assertFalse(hasattr(self.ui, "glass_blur"), "系统模糊整个去掉了")

    def test_liquid_opacity_is_one_to_one(self):
        """不透明度滑块对液态玻璃全程有效：设多少，底色就是多少（以前乘 0.6，拉满也只有 60%，看着像没用）。"""
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QImage, QPainter
        for op in (0.2, 0.5, 1.0):
            img = QImage(300, 80, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QPainter(img)
            self.ui.paint_glass(p, QRectF(0, 0, 300, 80), 14, "液态玻璃", op, True)
            p.end()
            a = QColor.fromRgba(img.pixel(250, 45)).alpha() / 255
            self.assertAlmostEqual(a, op, delta=0.06, msg=f"设 {op} 实际 {a:.2f}")

    def test_halo_follows_opacity(self):
        self.assertGreater(self.ui.halo_color(True, 0.2).alpha(), self.ui.halo_color(True, 0.9).alpha(),
                           "越透明，字上的光晕越重")

    def test_pointer_settings_not_on_toast(self):
        """指针速度 / 指针精确度优先级最低：切换提示上不显示（12-01 用户要求）。"""
        import scene_switcher as core
        w = self.w
        scene = core.Scene("FPS 竞技", {"cs2.exe"}, settings={"polling_rate": 4000})
        res = [{"key": "polling_rate", "old": 1000, "new": 4000, "ok": True, "error": None},
               {"key": "enhance_pointer_precision", "old": True, "new": False, "ok": True, "error": None},
               {"key": "mouse_speed", "old": 10, "new": 8, "ok": True, "error": None},
               {"key": "noise_mode", "old": "transparency", "new": "anc", "ok": True, "error": None}]
        popups = []
        old = w.ui["toast"]
        w.ui["toast"] = True
        try:
            with patch.object(w.toast, "popup", lambda *a, **k: popups.append(a)):
                w._on_switch(scene, "cs2.exe", res)
        finally:
            w.ui["toast"] = old
        detail = " ".join(f"{k} {v}" for k, v in popups[-1][2])
        self.assertNotIn("指针", detail)
        self.assertIn("耳机", detail, "别的改动照常列出")

    def test_no_sweep(self):
        """弹出扫光去掉了（12-01 用户：太惹眼）。"""
        t = self.toast("标准", "液态玻璃", 0.35)
        self.assertFalse(hasattr(t, "_sweep_anim"))

    def test_logo_icon(self):
        """成功提示左边是程序的像素「P」logo（不再是旧版黄圆鼠标），失败是红圆「!」。"""
        from PySide6.QtGui import QColor
        t = self.toast("标准", "液态玻璃", 0.35)
        t.popup("已切换", "4000 Hz", "", True, 3, "右下角")
        img = t.badge.grab().toImage()
        self.assertEqual(t.badge.width(), 32)
        dark = sum(1 for x in range(img.width()) for y in range(img.height())
                   if QColor.fromRgba(img.pixel(x, y)).lightness() < 40 and QColor.fromRgba(img.pixel(x, y)).alpha() > 200)
        self.assertGreater(dark, 40, "像素 logo 有墨黑描边和字母 P")

    def test_device_toast_follows_size(self):
        """设备连接卡片也跟着「提示卡大小」走（以前固定是大卡片，用户以为设置不生效）。"""
        spec = {"kind": "headset", "stem": "headset", "name": "Arctis Nova Pro",
                "state": [("已连接", "ok", "", True), ("降噪 主动降噪", "neutral")],
                "rings": [("耳机", 75, False), ("备用电池", 100, False)]}
        kb = {"kind": "keyboard", "stem": "keyboard", "name": "八宝 60 HE",
              "state": [("已连接", "ok", "", True), ("有线", "neutral"), ("配置 1 日常打字", "accent")], "rings": []}
        mini = self.ui.DeviceToast("迷你", "液态玻璃", 0.35)
        std = self.ui.DeviceToast("标准", "液态玻璃", 0.35)
        big = self.ui.DeviceToast("大", "液态玻璃", 0.35)
        self.made += [mini, std, big]
        for d in (mini, std, big):
            d.show_device(spec, 3, "右下角")
        self.assertEqual(mini.height(), 40)
        self.assertEqual(mini.value.text(), "75%")
        self.assertEqual(std.width(), 296)
        self.assertEqual(std.value.text(), "耳机 75% · 备用电池 100%")
        self.assertEqual(big.width(), 300)
        self.assertLess(std.height(), big.height())
        mini.show_device(kb, 3, "右下角")
        self.assertEqual(mini.value.text(), "配置 1 日常打字", "没电池的写最具体的状态")
        std.show_device(kb, 3, "右下角")
        self.assertEqual(std.value.text(), "配置 1 日常打字")
        w = self.w
        s = w.settings
        with patch.object(self.ui.Toast, "popup"):
            s.toast_size.setCurrentIndex([v for _, v in self.ui.TOAST_SIZE_CHOICES].index("迷你"))
            self.assertEqual(w.device_toast.size_name, "迷你", "改尺寸设置，设备卡片跟着变")
            s.toast_size.setCurrentIndex([v for _, v in self.ui.TOAST_SIZE_CHOICES].index("标准"))
        self.assertEqual(w.device_toast.size_name, "标准")

    def test_system_transparency_off_makes_opaque(self):
        w = self.w
        with patch.object(self.ui, "transparency_enabled", lambda: False):
            w._make_toasts()
            self.assertEqual(w.toast.material, "不透明")
            self.assertEqual(w.device_toast.material, "不透明")
        w._make_toasts()
        self.assertEqual(w.toast.material, w.ui["toast_material"])

    def test_old_default_opacity_migrates(self):
        import tempfile
        import scene_switcher as core
        d = Path(tempfile.mkdtemp())
        cfg = d / "config.toml"
        core.save_raw(cfg, {"default": {}, "scene": [], "ui": {"config_version": 3, "toast_opacity": 0.55}})
        with patch.object(self.ui, "CONFIG_PATH", cfg):
            raw = self.ui.MainWindow._load_raw(self.w)
        self.assertEqual(raw["ui"]["toast_opacity"], 0.35, "程序写进去的旧默认值换成新的")
        core.save_raw(cfg, {"default": {}, "scene": [], "ui": {"config_version": 3, "toast_opacity": 0.7}})
        with patch.object(self.ui, "CONFIG_PATH", cfg):
            raw = self.ui.MainWindow._load_raw(self.w)
        self.assertEqual(raw["ui"]["toast_opacity"], 0.7, "用户自己拖过的不动")

    def test_glass_paints_translucent_corners(self):
        from PySide6.QtGui import QColor
        t = self.toast("标准", "液态玻璃", 0.55)
        t.popup("已切换到「FPS」", "4000 Hz", "", True, 3, "右下角")
        img = t.grab().toImage()
        self.assertTrue(img.hasAlphaChannel())
        self.assertEqual(QColor.fromRgba(img.pixel(0, 0)).alpha(), 0, "圆角外面完全透明")
        mid = QColor.fromRgba(img.pixel(img.width() - 20, img.height() // 2))
        self.assertTrue(0 < mid.alpha() < 255, "卡片本身半透明")

    def test_settings_rebuild_and_preview(self):
        w = self.w
        s = w.settings
        popups = []
        with patch.object(self.ui.Toast, "popup", lambda self_, *a, **k: popups.append((self_.size_name, self_.material))):
            s.toast_size.setCurrentIndex([v for _, v in self.ui.TOAST_SIZE_CHOICES].index("迷你"))
            self.assertEqual(w.toast.size_name, "迷你")
            self.assertEqual(w.ui["toast_size"], "迷你")
            s.toast_mat.setCurrentIndex([v for _, v in self.ui.TOAST_MATERIAL_CHOICES].index("不透明"))
            self.assertEqual(w.toast.material, "不透明")
            self.assertEqual(w.device_toast.material, "不透明", "设备连接卡片也跟着换")
            self.assertFalse(s.toast_op.isEnabled(), "不透明时透明度滑块变灰")
            s.toast_mat.setCurrentIndex(0)
            self.assertTrue(s.toast_op.isEnabled())
            s.toast_op.setValue(70)
            self.QTest.qWait(700)
            self.assertAlmostEqual(w.ui["toast_opacity"], 0.7)
            self.assertAlmostEqual(w.toast.opacity, 0.7)
            s.toast_size.setCurrentIndex([v for _, v in self.ui.TOAST_SIZE_CHOICES].index("标准"))
        self.assertIn(("迷你", "液态玻璃"), popups, "改了马上弹一张预览")
        self.assertEqual(w.toast.size_name, "标准")


if __name__ == "__main__":
    unittest.main()
