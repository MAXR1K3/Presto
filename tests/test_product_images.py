"""官网产品图：各品牌页面解析、型号匹配、解码 / 去背景、自动下载（每个目标一次、不覆盖用户的图）、详情页「外观」。
网络一律 mock，不真的联网；界面部分用演示模式 + 隔离的数据目录。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import product_images as pi  # noqa: E402

APP = QApplication.instance() or QApplication([])


def png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def product_on(bg: str, w: int = 200, h: int = 120) -> QImage:
    """纯色底上一个深灰色「产品」（中间有一块和底色一样的洞，不能被当成背景清掉）。"""
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(bg))
    p = QPainter(img)
    p.fillRect(50, 30, 100, 60, QColor("#404040"))
    p.fillRect(90, 50, 20, 20, QColor(bg))  # 被产品围住的洞
    p.end()
    return img


def shure_page(variants: list[dict]) -> str:
    data = {"props": {"pageProps": {"productData": {"data": {"attributes": {"title": "MV7+"}},
                                                    "included": variants}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def shure_variant(sku: str, color: str, files: list[str]) -> dict:
    def im(folder: str, f: str) -> dict:
        base = f"https://products.shure.com.cn/shure_product_db/{folder}/files/a/b/c-"
        return {"styles": {"large_transparent": {"url": f"{base}/large_transparent/{f}.png"},
                           "thumb_transparent": {"url": f"{base}/thumb_transparent/{f}.png"}}}
    return {"type": "microphone_variants", "attributes": {
        "sku": sku, "color": color, "main_image": im("product_main_images", files[0]),
        "images": [im("product_images", f) for f in files]}}


class ParseTest(unittest.TestCase):
    def test_shure_colors_bundle_and_dedupe(self):
        html = shure_page([shure_variant("MV7+-W-CN", "white", ["w1", "w2"]),
                           shure_variant("MV7+-K-BNDL-CN", "black", ["bundle1"]),
                           shure_variant("MV7+-K-CN", "black", ["k1", "k2", "k3"])])
        items = pi.parse_shure(html)
        self.assertEqual([it["label"] for it in items], ["黑色 · 1", "黑色 · 2", "黑色 · 3", "白色 · 1", "白色 · 2"])
        self.assertTrue(items[0]["primary"])
        self.assertEqual(sum(it["primary"] for it in items), 1)
        self.assertNotIn("bundle1", " ".join(it["url"] for it in items))  # 套装不要
        self.assertIn("/large_transparent/k1.png", items[0]["full"])      # 大图用透明底
        self.assertIn("/thumb_transparent/k1.png", items[0]["thumb"])     # 缩略图用小图

    def test_shure_page_changed_uses_fallback(self):
        items = pi.parse_shure("<html>改版了</html>")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], pi.SHURE_FALLBACK)
        self.assertIn("shure.com.cn", items[0]["url"])

    def test_rakka_skips_2x_and_video_posters(self):
        b = "https://static.rakka.dev/product/rakka-60-atlas-mod/"
        html = (f'<img src="{b}key-visual.avif"><img src="{b}key-visual@2x.avif">'
                f'<img srcset="{b}photos-v2/white1.avif 1x, {b}photos-v2/white1@2x.avif 2x">'
                f'<img src="{b}layout.avif"><img src="{b}layout.avif">'
                '<video poster="https://static.rakka.dev/product/rakka-60-atlas/arrow-key-normal.jpg">')
        items = pi.parse_rakka(html)
        self.assertEqual([it["label"] for it in items], ["键帽布局", "主视觉", "实拍 1"])
        self.assertTrue(items[0]["primary"] and items[0]["url"].endswith("layout.avif"))
        self.assertFalse(any("@2x" in it["url"] or "arrow-key" in it["url"] for it in items))
        self.assertEqual(pi.parse_rakka("")[0]["url"], pi.RAKKA_FALLBACK)

    def test_babao_prefers_white_background_variant(self):
        data = {"product": {"variants": [{"id": 1, "title": "With WS Flux Ocean Whisper switches"},
                                         {"id": 2, "title": "Without WS Flux Ocean Whisper switches"}],
                            "images": [{"position": 1, "src": "https://cdn.shopify.com/a.png", "variant_ids": [1]},
                                       {"position": 2, "src": "https://cdn.shopify.com/b.png", "variant_ids": []},
                                       {"position": 3, "src": "https://cdn.shopify.com/c.png", "variant_ids": [2]}]}}
        items = pi.parse_babao(data)
        self.assertEqual([it["primary"] for it in items], [False, False, True])
        self.assertEqual(items[2]["label"], "白底 · 不带轴")
        self.assertTrue(all("variant" not in it for it in items))

    def test_page_json_ld_colors_and_razer_proxy(self):
        ld = {"@context": "https://schema.org", "@type": "Product", "name": "X",
              "image": ["https://resource.logitechg.com/a/x-top-angle-white-gallery-1.png",
                        "//resource.logitechg.com/a/x-top-angle-black-gallery-1.png",
                        "https://assets3.razerzone.com/sig=/300x300/https%3A%2F%2Fmedias-p1.phoenix.razer.com"
                        "%2Fh08%2Fviper-v3-pro-black-500x500.png"]}
        html = f'<script type="application/ld+json">{json.dumps(ld)}</script>'
        items = pi.parse_page_images(html)
        self.assertEqual([it["label"] for it in items], ["白色", "黑色", "黑色"])
        self.assertTrue(items[1]["url"].startswith("https://resource.logitechg.com/"))
        # 雷蛇缩放代理的证书链不全：还原成雷蛇自己的原图地址
        self.assertEqual(items[2]["url"], "https://medias-p1.phoenix.razer.com/h08/viper-v3-pro-black-500x500.png")
        og = '<meta property="og:image" content="//assets2.razerzone.com/x/og.jpg">'
        self.assertEqual(pi.parse_page_images(og)[0]["url"], "https://assets2.razerzone.com/x/og.jpg")
        self.assertEqual(pi.parse_page_images("<html></html>"), [])

    def test_steelseries_label_without_number(self):
        u = "https://images.ctfassets.net/abc/def/0123abcd/arctis_nova_pro_wl_black_img_buy.png"
        self.assertEqual(pi.parse_steelseries(u)[0]["label"], "黑色 PC 版")


class PulsarTest(unittest.TestCase):
    PRODUCTS = [
        {"handle": "x2-crazylight-gaming-mouse-1", "title": "X2 CrazyLight Medium Gaming Mouse", "images": [1]},
        {"handle": "x2-crazylight-gaming-mouse", "title": "X2 CrazyLight Mini Gaming Mouse", "images": [1]},
        {"handle": "x2h-crazylight-medium-gaming-mouse", "title": "X2H CrazyLight Medium Gaming Mouse", "images": [1]},
        {"handle": "badseed-x2h", "title": "[BadSeed Tech Edition] X2H CrazyLight Medium Gaming Mouse", "images": [1]},
        {"handle": "x2-crazylight-mini-pikachu", "title": "[Pokemon Pikachu Edition] X2 CrazyLight Mini Gaming Mouse",
         "images": [1]},
        {"handle": "prx-edition", "title": "[PRX Edition] X2 CrazyLight Mini Gaming Mouse", "images": [1]},
        {"handle": "xlite-v4-mini", "title": "Xlite v4 Mini Gaming Mouse", "images": [1]},
    ]

    def test_model_to_product(self):
        f = lambda m: pi.pulsar_handle_for(m, self.PRODUCTS)  # noqa: E731
        self.assertEqual(f("X2 CrazyLight"), "x2-crazylight-gaming-mouse-1")
        self.assertEqual(f("X2 CrazyLight Medium"), "x2-crazylight-gaming-mouse-1")
        self.assertEqual(f("X2H CrazyLight Medium"), "x2h-crazylight-medium-gaming-mouse")  # 标准款优先于联名款
        self.assertEqual(f("X2 CrazyLight Pokémon Pikachu (Mini)"), "x2-crazylight-mini-pikachu")
        self.assertEqual(f("X2 CrazyLight PRX Pacific Gold (Mini)"), "prx-edition")
        self.assertEqual(f("Xlite V4 Mini"), "xlite-v4-mini")
        self.assertEqual(f("X9 Ultra"), "x2-crazylight-gaming-mouse-1")  # 认不出：退回标准款
        self.assertEqual(pi.resolve_pulsar("mini"), "x2-crazylight-gaming-mouse")
        self.assertEqual(pi.resolve_pulsar("some-handle"), "some-handle")
        self.assertEqual(pi.resolve_pulsar("model:X2H CrazyLight Medium", self.PRODUCTS),
                         "x2h-crazylight-medium-gaming-mouse")

    def test_filter_mice_drops_pads_and_bags(self):
        prods = self.PRODUCTS + [
            {"handle": "pad", "title": "Superglide3 Glass Mouse Pad", "images": [1], "product_type": "mouse pad"},
            {"handle": "bag", "title": "Pulsar eS Mouse Pad eSports Gear Carrying bag", "images": [1]},
            {"handle": "t", "title": "[TEST] Xlite v3 Large Gaming Mouse", "images": [1]},
            {"handle": "noimg", "title": "X3 Gaming Mouse", "images": []}]
        got = [p["handle"] for p in pi.filter_mice(prods)]
        self.assertEqual(got[:2], ["x2-crazylight-gaming-mouse-1", "x2-crazylight-gaming-mouse"])
        self.assertNotIn("pad", got)
        self.assertNotIn("bag", got)
        self.assertNotIn("t", got)
        self.assertNotIn("noimg", got)
        self.assertEqual(got[-1], "xlite-v4-mini")  # X2 CrazyLight 家族排在其他型号前面
        self.assertEqual(len(pi.filter_x2cl(prods)), 4)


class RogTest(unittest.TestCase):
    """龙鳞 ACE mini：华硕 ROG 官网画廊页（2026-12-02 实测 20 张：黑白合照 2 + 黑色 9 + 白色 9）。"""
    IDS = ["3E3EEEBF-D1CB-4F38-84DD-0C760D49EA76", "781F4693-8352-43CD-90DE-D5ED9B99FCCE",
           "5616B063-CF36-4AE1-9F10-F37DC82591CB"] + [f"00000000-0000-0000-0000-{n:012d}" for n in range(17)]

    def page(self, ids):
        return "".join(f'<img src="https://dlcdnwebimgs.asus.com/gain/{i}/w1000/h732">' for i in ids + ids[:3])

    def test_model_key(self):
        for name in ("model:龙鳞 ACE mini", "ROG Harpe Ace Mini", "龙鳞 ACE mini"):
            self.assertEqual(pi.rog_model_key(name), "ace mini")

    def test_gallery_labels_and_default(self):
        items = pi.parse_rog_gallery(self.page(self.IDS), pi.ROG_MODELS["ace mini"][1])
        self.assertEqual(len(items), 20, "重复的不算")
        self.assertEqual([i["label"] for i in items[:4]], ["黑白 · 1", "黑白 · 2", "黑色 · 1", "黑色 · 2"])
        self.assertEqual(items[-1]["label"], "白色 · 9")
        self.assertEqual(pi.auto_pick(items)["url"], pi.ROG_GAIN + self.IDS[2], "默认黑色正面俯视图")
        self.assertTrue(items[2]["full"].endswith("/w900/h660"))

    def test_other_count_only_numbers(self):
        items = pi.parse_rog_gallery(self.page(self.IDS[:5]), "nope")
        self.assertEqual([i["label"] for i in items], [f"图片 {n}" for n in range(1, 6)])
        self.assertTrue(items[0]["primary"], "默认那张不在时用第一张")

    def test_fetch_falls_back(self):
        with patch.object(pi, "http_get", side_effect=OSError("断网")):
            items = pi.candidates("rog", "model:龙鳞 ACE mini")
        self.assertEqual(len(items), 1)
        self.assertIn("5616B063", items[0]["url"])
        self.assertEqual(pi.site_of("rog"), "rog.asus.com")


class CatalogTest(unittest.TestCase):
    def test_match_by_brand_and_name(self):
        p = pi.catalog_match("罗技 Logitech", ["USB Receiver", "PRO X SUPERLIGHT 2"])
        self.assertIsNotNone(p)
        self.assertIn("logitechg.com", p.page)
        self.assertEqual(pi.catalog_match("雷蛇 Razer", ["Razer Viper V3 Pro"]).name, "Viper V3 Pro")
        self.assertIsNone(pi.catalog_match("雷蛇 Razer", ["Razer Basilisk V3"]))
        self.assertIsNone(pi.catalog_match("VXE", ["VXE R1 Pro"]))
        pulsar = pi.catalog_match("Pulsar", ["Xlite V4 Mini"])
        self.assertEqual(pi.other_variant(pulsar, ["Xlite V4 Mini"]), "pulsar:Xlite V4 Mini")
        self.assertEqual(pi.site_of("other", "pulsar:Xlite"), "pulsar.gg")
        self.assertEqual(pi.site_of("other", "https://www.razer.com/gaming-mice/x"), "razer.com")
        self.assertEqual(pi.site_of("mic"), "shure.com.cn")
        self.assertEqual(pi.site_of("keyboard"), "meletrix.com")
        self.assertEqual(pi.site_of("rakka"), "rakka.dev")


class FetchTest(unittest.TestCase):
    """candidates() 走注册表；网络 mock。"""

    def test_mic_candidates_from_page(self):
        html = shure_page([shure_variant("MV7+-K-CN", "black", ["k1"])]).encode()
        with patch.object(pi, "http_get", return_value=html) as get:
            items = pi.candidates("mic")
        self.assertEqual(get.call_args[0][0], pi.SHURE_PAGE)
        self.assertEqual(pi.auto_pick(items)["label"], "黑色 · 1")

    def test_offline_falls_back_quietly(self):
        with patch.object(pi, "http_get", side_effect=OSError("没联网")):
            self.assertEqual(pi.candidates("keyboard")[0]["url"], pi.BABAO_FALLBACK)
            self.assertEqual(pi.candidates("rakka")[0]["url"], pi.RAKKA_FALLBACK)
            self.assertEqual(pi.candidates("mic")[0]["url"], pi.SHURE_FALLBACK)
            with self.assertRaises(OSError):  # 通用商品页没有后备：调用方安静失败
                pi.candidates("other", "https://www.razer.com/gaming-mice/x")

    def test_shopify_sizes(self):
        data = {"product": {"variants": [], "images": [{"position": 1, "src": "https://cdn.shopify.com/a.png?v=1"}]}}
        with patch.object(pi, "http_get", return_value=json.dumps(data).encode()):
            it = pi.candidates("keyboard")[0]
        self.assertTrue(it["thumb"].endswith("&width=240"))
        self.assertTrue(it["full"].endswith("&width=900"))


class ImageTest(unittest.TestCase):
    def test_white_background_removed_hole_kept(self):
        out = pi.prepare_image(png_bytes(product_on("#ffffff")))
        self.assertLess(out.width(), 130)  # 裁到产品附近
        self.assertEqual(out.pixelColor(0, 0).alpha(), 0)
        cx, cy = out.width() // 2, out.height() // 2
        self.assertEqual(out.pixelColor(cx, cy).alpha(), 255)  # 被围住的白洞不是背景
        self.assertEqual(out.pixelColor(cx, cy).red(), 255)

    def test_black_background_removed(self):
        out = pi.prepare_image(png_bytes(product_on("#000000")))
        self.assertEqual(out.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(out.pixelColor(out.width() // 2, 5 + out.height() // 4).alpha(), 255)

    def test_big_image_scaled_down(self):
        out = pi.prepare_image(png_bytes(product_on("#ffffff", 2400, 1400)))
        self.assertLessEqual(max(out.width(), out.height()), pi.MAX_SIDE)

    def test_garbage_raises(self):
        with self.assertRaises(ValueError):
            pi.decode(b"<html>Just a moment...</html>")

    @unittest.skipUnless(sys.platform == "win32", "WIC 只在 Windows 上有")
    def test_wic_decodes_with_correct_channels(self):
        img = QImage(4, 3, QImage.Format_ARGB32)
        img.fill(QColor(10, 120, 230, 255))
        img.setPixelColor(0, 0, QColor(200, 20, 30, 128))
        out = pi.wic_decode(png_bytes(img))  # PNG 也走一遍 WIC：验证 BGRA 顺序和透明度
        self.assertEqual((out.width(), out.height()), (4, 3))
        self.assertEqual(out.pixelColor(2, 2).getRgb(), (10, 120, 230, 255))
        c = out.pixelColor(0, 0)
        self.assertEqual(c.alpha(), 128)
        self.assertLess(abs(c.red() - 200), 3)
        with self.assertRaises(OSError):
            pi.wic_decode(b"not an image")


class UiTest(unittest.TestCase):
    """演示模式界面：自动下载的开关 / 只下一次 / 不覆盖；MV7+、键盘详情的「外观」；其他外设的小图。"""

    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.data = Path(os.environ["LOCALAPPDATA"]) / "presto-tests/mss-product-image-tests/data"
        shutil.rmtree(cls.data, ignore_errors=True)
        cls.ui = load_ui(cls.data)
        from PySide6.QtTest import QTest
        cls.QTest = QTest
        APP.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, "locate_installed"), patch.object(cls.ui.AppIcons, "scan"),
                       patch("urllib.request.urlopen", side_effect=AssertionError("禁止网络请求")),
                       patch.object(cls.ui.GlobalHotkeys, "_register", return_value=True),
                       patch.object(cls.ui.GlobalHotkeys, "_unregister")]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        QTest.qWait(1500)

    @classmethod
    def tearDownClass(cls):
        cls.QTest.qWait(300)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        APP.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        for f in self.data.glob("*_image.*"):
            f.unlink()
        self.w.ui["official_images"] = True
        self.w.ui["auto_image_done"] = []
        self.ui.DeviceArt.reload_stem("keyboard")
        self.ui.DeviceArt.reload_stem("mic")

    def wait_for(self, cond, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            self.QTest.qWait(50)
        return cond()

    def fake_download(self, fail=False):
        """mock 掉联网：candidates 返回一张图，下载返回一张白底产品图。"""
        cand = patch.object(pi, "candidates", side_effect=OSError("没联网") if fail else
                            (lambda kind, variant="": [{"label": "x", "url": "u", "full": "u", "thumb": "u",
                                                         "primary": True}]))
        get = patch.object(pi, "get_image", return_value=png_bytes(product_on("#ffffff")))
        return cand, get

    def auto(self, target, variant=""):
        self.w.ctl.demo = False  # 演示模式默认不自动下载；这里只在调用时打开
        try:
            self.w._auto_image(target, variant)
        finally:
            self.w.ctl.demo = True

    def test_demo_mode_never_downloads(self):
        with patch.object(pi, "candidates") as cand:
            self.w._auto_image("keyboard")
        cand.assert_not_called()

    def test_auto_download_once_and_refresh_everywhere(self):
        cand, get = self.fake_download()
        with cand as c, get:
            self.auto("keyboard")
            self.assertTrue(self.wait_for(lambda: self.ui.custom_device_image("keyboard") is not None))
            self.assertTrue(self.wait_for(lambda: "keyboard" in self.w.ui["auto_image_done"]))
            self.assertEqual(c.call_args[0][0], "keyboard")
            # 设备页瓦片 / 详情的「恢复默认」都跟着更新
            import shiboken6
            tile_arts = [a for a in self.ui.DeviceArt._all if shiboken6.isValid(a) and a.stem == "keyboard"]
            self.assertTrue(tile_arts and all(a.has_image() for a in tile_arts))
            self.assertTrue(self.w.devices.kb_cards["keyboard"].reset_btn.isVisibleTo(self.w.devices.kb_cards["keyboard"]))
            # 只自动下一次：用户恢复默认后不会再自己下回来
            self.w.devices.kb_cards["keyboard"].reset_image()
            self.assertIsNone(self.ui.custom_device_image("keyboard"))
            self.auto("keyboard")
            self.QTest.qWait(200)
            self.assertEqual(c.call_count, 1)
            self.assertIsNone(self.ui.custom_device_image("keyboard"))

    def test_user_image_not_overwritten_and_switch_off(self):
        cand, get = self.fake_download()
        mine = self.data / "mic_image.png"
        product_on("#123456").save(str(mine))
        before = mine.read_bytes()
        with cand as c, get:
            self.auto("mic")
            self.w.ui["official_images"] = False
            self.auto("rakka")
            self.QTest.qWait(200)
        c.assert_not_called()
        self.assertEqual(mine.read_bytes(), before)

    def test_failure_is_quiet_and_retried_next_time(self):
        cand, get = self.fake_download(fail=True)
        with cand, get, patch.object(self.ui.log, "info") as log:
            self.auto("rakka")
            self.assertTrue(self.wait_for(lambda: log.called))
        self.assertIsNone(self.ui.custom_device_image("rakka"))
        self.assertNotIn("rakka", self.w.ui["auto_image_done"])  # 没记成「下过」：下次启动再试
        self.assertNotIn("rakka", self.w._auto_img_busy)

    def test_other_devices_trigger_targets(self):
        groups = [dict(g) for g in self.w.ctl.DEMO_OTHER]
        self.w.devices.other_card.on_info({"groups": groups})
        self.w.devices.mic_card.on_info({"groups": groups})
        with patch.object(self.w, "_auto_image") as auto:
            self.w._on_other_devices({"groups": groups})
        calls = {c.args[0]: (c.args[1] if len(c.args) > 1 else "") for c in auto.call_args_list}
        self.assertIn("mic", calls)
        self.assertIn("logitechg.com", calls["other:046d-c547-pro-x-superlight-2"])
        self.assertIn("razer-viper-v3-pro", calls["other:1532-00c0-viper-v3-pro"])
        self.assertFalse(any("f58a" in t for t in calls))  # 不认识的型号不下

    def test_other_device_row_shows_image_aligned(self):
        groups = [dict(g) for g in self.w.ctl.DEMO_OTHER]
        razer = next(g for g in groups if g["vid"] == 0x1532)
        product_on("#000000").save(str(self.data / (self.ui.image_stem(self.ui.other_target(razer)) + "_image.png")))
        card = self.w.devices.other_card
        card.on_info({"groups": groups})
        self.w.switchTo(self.w.devices)
        self.w.devices.open_detail("others")
        self.QTest.qWait(200)
        with_art = [r for r in card.rows if getattr(r, "art", None) is not None]
        self.assertEqual(len(with_art), 1)
        self.assertTrue(with_art[0].art.has_image())
        self.assertTrue(with_art[0].iconLabel.isHidden())
        plain = next(r for r in card.rows if getattr(r, "art", None) is None and not r.iconLabel.isHidden())
        # 有图的行和只有图标的行，标题左边对齐
        self.assertEqual(with_art[0].titleLabel.mapTo(card, with_art[0].titleLabel.rect().topLeft()).x(),
                         plain.titleLabel.mapTo(card, plain.titleLabel.rect().topLeft()).x())

    def test_mic_and_keyboard_detail_have_appearance(self):
        mic = self.w.devices.mic_card
        self.assertTrue(hasattr(mic, "web_btn") and hasattr(mic, "img_btn"))
        self.assertIn("shure.com.cn", mic.web_btn.toolTip())
        self.assertIn("meletrix.com", self.w.devices.kb_cards["keyboard"].web_btn.toolTip())
        self.assertIn("rakka.dev", self.w.devices.kb_cards["rakka"].web_btn.toolTip())
        product_on("#ffffff").save(str(self.data / "mic_image.png"))
        self.ui.DeviceArt.reload_stem("mic")
        mic.reset_btn.show()
        mic.reset_image()
        self.assertIsNone(self.ui.custom_device_image("mic"))
        self.assertFalse(mic.reset_btn.isVisibleTo(mic))

    def test_official_dialog_mic(self):
        items = [{"label": "黑色 · 1", "url": "a", "thumb": "a", "full": "a", "primary": True},
                 {"label": "白色 · 1", "url": "b", "thumb": "b", "full": "b", "primary": False}]
        with patch.object(pi, "candidates", return_value=items) as cand, \
                patch.object(pi, "get_image", return_value=png_bytes(product_on("#ffffff"))):
            dlg = self.ui.OfficialImageDialog("mic", "", self.w)
            self.assertTrue(self.wait_for(lambda: len(dlg.cards) == 2 and all(c.pix for c in dlg.cards)))
            self.assertEqual(cand.call_args[0][0], "mic")
            self.assertFalse(hasattr(dlg, "product_box"))  # 款式下拉只有 Pulsar 鼠标有
            dlg._pick(1)
            self.assertTrue(self.wait_for(lambda: dlg.result_image is not None))
        self.assertEqual(dlg.result_image.pixelColor(0, 0).alpha(), 0)
        dlg.deleteLater()

    def test_official_dialog_mouse_resolves_model(self):
        prods = PulsarTest.PRODUCTS
        with patch.object(pi, "pulsar_products", return_value=prods), \
                patch.object(pi, "candidates", return_value=[]) as cand, \
                patch.object(pi, "get_image", return_value=png_bytes(product_on("#ffffff"))):
            dlg = self.ui.OfficialImageDialog("mouse", "model:X2H CrazyLight Medium", self.w)
            self.assertTrue(self.wait_for(lambda: dlg.product_box.isEnabled() and cand.called))
        self.assertEqual(cand.call_args[0][1], "x2h-crazylight-medium-gaming-mouse")
        self.assertEqual(dlg.products[dlg.product_box.currentIndex()]["handle"], "x2h-crazylight-medium-gaming-mouse")
        dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
