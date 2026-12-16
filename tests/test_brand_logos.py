"""品牌 logo 水印：下载（网络全 mock）、品牌对应、界面画法（有文件画形状，没有退回品牌名）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import brand_logos as bl  # noqa: E402

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 20"><rect width="100" height="20"/></svg>'


class BrandLogoFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dd = Path(self.tmp.name)

    def test_brand_of(self):
        self.assertEqual(bl.brand_of("mouse", "Pulsar"), "pulsar")
        self.assertEqual(bl.brand_of("mouse", "ROG"), "rog")
        self.assertEqual(bl.brand_of("mouse", "Razer"), "razer")
        self.assertEqual(bl.brand_of("headset"), "steelseries")
        self.assertEqual(bl.brand_of("keyboard"), "wuque")
        self.assertEqual(bl.brand_of("rakka"), "rakka")
        self.assertEqual(bl.brand_of("mic"), "shure")
        self.assertEqual(bl.brand_of("other"), "")

    def test_download_svg_once(self):
        with patch.object(bl.product_images, "http_get", return_value=SVG) as g:
            p = bl.download(self.dd, "rog")
            self.assertEqual(p, self.dd / "logos" / "rog.svg")
            self.assertEqual(p.read_bytes(), SVG)
            self.assertEqual(bl.download(self.dd, "rog"), p)   # 已有就不再下
        self.assertEqual(g.call_count, 1)
        self.assertEqual(bl.path_of(self.dd, "rog"), p)

    def test_bad_content_and_network_error(self):
        with patch.object(bl.product_images, "http_get", return_value=b"<!DOCTYPE html><html>403</html>"):
            self.assertIsNone(bl.download(self.dd, "rog"))
        with patch.object(bl.product_images, "http_get", return_value=b"not a png"):
            self.assertIsNone(bl.download(self.dd, "pulsar"))
        with patch.object(bl.product_images, "http_get", side_effect=OSError("down")):
            self.assertIsNone(bl.download(self.dd, "shure"))
        self.assertIsNone(bl.path_of(self.dd, "rog"))
        self.assertFalse(any((self.dd / "logos").glob("*.tmp")) if (self.dd / "logos").exists() else False)

    def test_no_source_no_request(self):
        with patch.object(bl.product_images, "http_get") as g:
            self.assertIsNone(bl.download(self.dd, "rakka"))
        g.assert_not_called()


class BrandMarkPaint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _ink(self, brand):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter, QColor
        img = QImage(300, 60, QImage.Format_ARGB32)
        img.fill(QColor(255, 255, 255, 0))
        p = QPainter(img)
        self.ui.paint_brand_mark(p, QRectF(0, 0, 300, 60), brand)
        p.end()
        return sum(1 for y in range(0, 60, 2) for x in range(0, 300, 2) if img.pixelColor(x, y).alpha() > 0)

    def test_text_fallback_and_logo_file(self):
        ui = self.ui
        old = ui.LOGO_FETCHER
        asked = []
        ui.LOGO_FETCHER = asked.append
        try:
            self.assertGreater(self._ink("rakka"), 0)        # 没有文件：画品牌名
            self.assertIn("rakka", asked)                     # 并请求下载
            d = bl.folder(ui.DATA_DIR)
            d.mkdir(parents=True, exist_ok=True)
            (d / "rog.svg").write_bytes(SVG)
            self.assertIsNotNone(ui.brand_mask("rog"))
            self.assertGreater(self._ink("rog"), 0)
            self.assertEqual(self._ink(""), 0)                # 没有品牌：什么都不画
        finally:
            ui.LOGO_FETCHER = old


if __name__ == "__main__":
    unittest.main()
