"""场景墙：固定面板（直接改设置、跟随默认）+ 可以滑动的竖条（滚轮、箭头、回到正在用的、拖动排序）。鼠标事件走真的 Qt 事件。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class SceneWallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent, QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QEvent, cls.QPoint, cls.QPointF, cls.Qt = QEvent, QPoint, QPointF, Qt
        cls.QMouseEvent, cls.QWheelEvent, cls.QTest = QMouseEvent, QWheelEvent, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.app.setProperty("reduceMotion", True)
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.switchTo(cls.w.scenes)
        cls.w.resize(1240, 800)
        QTest.qWait(1500)

    @classmethod
    def tearDownClass(cls):
        cls.app.setProperty("reduceMotion", False)
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def setUp(self):
        self.sp, self.st = self.w.scenes, self.w.scenes.strips
        self.w.resize(1240, 800)
        self.fill(10)

    def fill(self, n):
        self.w.raw["default"] = {"polling_rate": 1000, "noise_mode": "transparency"}
        self.w.raw["scene"] = [{"name": f"场景{i}", "processes": [f"p{i}.exe"]} for i in range(1, n + 1)]
        self.sp.active_name = None
        self.sp.refresh(1)
        self.st.scroll_to(0)
        self.QTest.qWait(30)

    def names(self):
        return [s["name"] for s in self.w.raw["scene"]]

    def wheel(self, dy):
        pos = self.QPointF(200, 300)
        self.app.sendEvent(self.st, self.QWheelEvent(pos, self.st.mapToGlobal(pos), self.QPoint(), self.QPoint(0, dy),
                                                     self.Qt.NoButton, self.Qt.NoModifier, self.Qt.ScrollUpdate, False))

    def mouse(self, kind, pos):
        Qt, T = self.Qt, self.QEvent
        t = {"press": T.MouseButtonPress, "move": T.MouseMove, "release": T.MouseButtonRelease}[kind]
        self.app.sendEvent(self.st, self.QMouseEvent(
            t, pos, self.QPointF(self.st.mapToGlobal(pos.toPoint())), Qt.NoButton if kind == "move" else Qt.LeftButton,
            Qt.NoButton if kind == "release" else Qt.LeftButton, Qt.NoModifier))

    def drag(self, a, b, release=True):
        p, q = self.st.rect_of(a).center(), self.st.rect_of(b).center()
        self.mouse("press", p)
        for i in range(1, 9):
            self.mouse("move", p + (q - p) * (i / 8))
        if release:
            self.mouse("release", q)

    # ---- 滑动 ----
    def test_half_a_strip_shows_there_is_more(self):
        part = self.st.width() / self.st.pitch() % 1
        self.assertTrue(0.3 < part < 0.7, part)
        self.assertEqual(self.st.W, 76)
        self.fill(30)
        self.assertEqual(self.st.rect_of(3).width(), 76, "场景再多也不变窄")

    def test_wheel_one_notch_one_strip(self):
        self.wheel(-120)
        self.assertEqual(self.st.sx.value, self.st.pitch())
        self.wheel(-60)
        self.assertEqual(self.st.sx.value, self.st.pitch(), "半格先攒着")
        self.wheel(-60)
        self.assertEqual(self.st.sx.value, 2 * self.st.pitch())
        self.wheel(120 * 9)
        self.assertEqual(self.st.sx.value, 0)
        self.wheel(-120 * 50)
        self.assertEqual(self.st.sx.value, self.st.limit(), "最右边停住")

    def test_arrows_appear_only_when_needed(self):
        self.assertFalse(self.st.btn_l.isVisible())
        self.assertTrue(self.st.btn_r.isVisible())
        self.st.scroll_to(9999)
        self.assertTrue(self.st.btn_l.isVisible())
        self.assertFalse(self.st.btn_r.isVisible())
        self.fill(2)
        self.assertFalse(self.st.btn_l.isVisible() or self.st.btn_r.isVisible())

    def test_back_to_live(self):
        self.sp.set_active("场景1")
        self.assertFalse(self.st.live_l.isVisible())
        self.st.scroll_to(9999)
        self.assertTrue(self.st.live_l.isVisible())
        self.assertEqual(self.st.live_l.text(), "场景1正在用")
        self.sp.list.setCurrentRow(9)
        self.st.live_l.click()
        self.assertEqual(self.sp.sel, 1)
        self.assertTrue(self.st.rect().contains(self.st.rect_of(1).toRect()))

    def test_click_selects_and_reveals(self):
        self.st.scroll_to(0)
        half = next(i for i in range(self.st.count()) if self.st.rect_of(i).right() > self.st.width())
        p = self.QPointF(self.st.width() - 10, 600)
        self.mouse("press", p)
        self.mouse("release", p)
        self.assertEqual(self.sp.sel, half)
        self.assertLessEqual(self.st.rect_of(half).right(), self.st.width() + 1, "半根点了要完整露出来")

    def test_shrinking_keeps_selection_in_view(self):
        self.sp.list.setCurrentRow(6)
        self.w.resize(800, 640)
        self.QTest.qWait(50)
        r = self.st.rect_of(6)
        self.assertTrue(r.left() >= -1 and r.right() <= self.st.width() + 1)

    # ---- 排序 ----
    def test_drag_reorders_both_ways(self):
        self.drag(1, 3)
        self.assertEqual(self.names()[:4], ["场景2", "场景3", "场景1", "场景4"])
        self.assertEqual(self.sp.panel.info["name"], self.sp._row_name(self.sp.sel))
        self.drag(3, 1)
        self.assertEqual(self.names()[:4], ["场景1", "场景2", "场景3", "场景4"])

    def test_fixed_ends_do_not_move(self):
        self.drag(0, 3)
        self.drag(2, 0)
        self.assertEqual(self.names()[0], "场景2", "最多拖到「默认」后面")
        self.assertEqual(self.sp._row_name(0), "默认")
        self.assertEqual(self.sp.auto_row(), self.st.count() - 1)

    def test_escape_cancels_drag(self):
        before = self.names()
        self.drag(1, 4, release=False)
        self.assertEqual(self.st.drag, 1)
        self.QTest.keyClick(self.st, self.Qt.Key_Escape)
        self.assertEqual(self.names(), before)
        self.assertEqual(self.st.drag, -1)

    def test_small_move_is_a_click(self):
        before, p = self.names(), self.st.rect_of(3).center()
        self.mouse("press", p)
        self.mouse("move", p + self.QPointF(4, 0))
        self.mouse("release", p + self.QPointF(4, 0))
        self.assertEqual(self.names(), before)
        self.assertEqual(self.sp.sel, 3)

    def test_rebuild_while_dragging_is_safe(self):
        self.drag(5, 6, release=False)
        self.w.raw["scene"] = self.w.raw["scene"][:2]
        self.sp.refresh(0)
        self.st.grab()
        self.mouse("release", self.QPointF(100, 300))
        self.assertEqual(self.names(), ["场景1", "场景2"])

    def test_keyboard(self):
        self.st.setFocus()
        self.QTest.keyClick(self.st, self.Qt.Key_Right)
        self.assertEqual(self.sp.sel, 2)
        self.QTest.keyClick(self.st, self.Qt.Key_Right, self.Qt.ControlModifier)
        self.assertEqual(self.names()[:3], ["场景1", "场景3", "场景2"])
        self.QTest.keyClick(self.st, self.Qt.Key_Delete)
        self.assertNotIn("场景2", self.names())
        self.sp.list.setCurrentRow(0)
        self.QTest.keyClick(self.st, self.Qt.Key_Delete)
        self.assertEqual(len(self.names()), 9, "「默认」删不掉")

    # ---- 面板 ----
    def spec(self, key):
        return next(s for s in self.sp.wall_specs() if s["key"] == key)

    def test_quick_edit_and_follow(self):
        s = self.w.raw["scene"][0]
        self.assertFalse(self.spec("mouse")["own"])
        self.assertEqual(self.spec("mouse")["value"], "1000 Hz", "没设的显示默认场景的值")
        self.sp.panel.edited.emit("mouse", 4000)
        self.assertEqual(s["polling_rate"], 4000)
        self.assertEqual(self.sp.seg.currentRouteKey(), "4000", "全部设置里跟着变")
        self.sp.panel.edited.emit("mouse", None)
        self.assertNotIn("polling_rate", s)
        self.sp.panel.edited.emit("headset", "anc")
        self.assertEqual(s["noise_mode"], "anc")
        self.sp.panel.edited.emit("headset", None)
        self.assertNotIn("noise_mode", s)
        self.assertEqual(self.spec("headset")["value"], "通透")

    def test_same_value_as_default_can_be_pinned(self):
        self.sp.panel.edited.emit("mouse", 1000)
        self.assertEqual(self.w.raw["scene"][0]["polling_rate"], 1000, "点了和默认一样的值：算单独设置")

    def test_mic_follow_clears_only_mic(self):
        s = self.w.raw["scene"][0]
        s.update(mic_gain=20, mic_denoiser=True, polling_rate=500)
        self.sp.refresh(1)
        self.assertTrue(self.spec("mic")["own"])
        self.sp.panel.edited.emit("mic", None)
        self.assertEqual({k for k in s if k not in ("name", "processes")}, {"polling_rate"})

    def test_default_scene_rate_cannot_be_unset(self):
        self.sp.list.setCurrentRow(0)
        self.assertEqual(self.spec("mouse")["follow"], "")
        self.assertFalse(self.spec("headset")["inherits"])

    def test_full_settings_follow_the_scene_at_once(self):
        """换场景时轮询率选中块直接到位：滑到一半会被入场动画拍下来，像是设错了。"""
        self.app.setProperty("reduceMotion", False)
        self.addCleanup(self.app.setProperty, "reduceMotion", True)
        self.w.raw["scene"][0]["polling_rate"] = 4000
        self.sp.refresh(1)
        self.sp.show_all()
        self.addCleanup(self.sp.show_brief)
        self.QTest.qWait(500)
        self.sp.list.setCurrentRow(0)
        self.assertEqual(self.sp.seg.currentRouteKey(), "1000")
        self.assertEqual(self.sp.seg.selection_rect().x(), self.sp.seg.items["1000"].x())
        self.assertEqual(self.w.raw["default"]["polling_rate"], 1000)

    def test_full_settings_never_cut_off(self):
        self.addCleanup(self.sp.show_brief)
        self.sp.show_all()
        for width in (760, 860, 1000, 1240, 1600):
            self.w.resize(width, 700)
            self.QTest.qWait(80)
            sa = self.sp.editor_scroll
            self.assertLessEqual(sa.widget().width(), sa.viewport().width(), f"窗口宽 {width}：右边不能被切掉")
            for row in self.sp.procs.findChildren(self.ui.ProcRow):
                self.assertLessEqual(row.width(), self.sp.procs.viewport().width(), f"窗口宽 {width}：程序行跟着变窄")
        self.w.resize(760, 640)
        self.QTest.qWait(50)
        self.sp.show_brief()
        self.assertTrue(self.st.isVisible(), "返回后竖条还在")

    def test_small_icon_fills_the_frame_on_hidpi(self):
        """exe 只带小图标时系统放在大画布左上角，还带像素比：裁完要占满，不能缩成角上一个点。"""
        from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
        for dpr in (1, 1.5, 2, 4):
            img = QImage(256, 256, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QPainter(img)
            p.fillRect(0, 0, 54, 54, QColor("red"))
            p.end()
            img.setDevicePixelRatio(dpr)
            out = self.ui.trim_icon(QPixmap.fromImage(img)).toImage()
            for x, y in ((2, 2), (32, 32), (61, 61)):
                self.assertGreater(out.pixelColor(x, y).alpha(), 200, f"像素比 {dpr}：({x}, {y}) 应该有图")

    # ---- 动效 ----
    def animated(self):
        self.st.grab()
        self.app.setProperty("reduceMotion", False)
        self.addCleanup(self.app.setProperty, "reduceMotion", True)
        self.addCleanup(self.QTest.qWait, 600)

    def test_selection_slides_from_the_old_strip(self):
        self.sp.list.setCurrentRow(1)
        self.animated()
        self.sp.list.setCurrentRow(3)
        self.st.grab()
        self.assertTrue(self.st.mark.running())
        self.assertLess(self.st.mark.value, -self.st.pitch(), "从原来那根出发，不是直接出现在新的一根上")
        self.QTest.qWait(120)
        self.st.grab()
        mid = self.st.mark.value
        self.sp.list.setCurrentRow(2)  # 半路改主意：从现在的位置接着走
        before = self.st._x(3) + mid
        self.st.grab()
        self.assertLess(abs(self.st._x(2) + self.st.mark.value - before), self.st.pitch() * 0.6)
        self.QTest.qWait(600)
        self.st.grab()
        self.assertEqual(self.st.mark.value, 0)
        self.assertEqual(self.st._shots, {}, "停下后不留缓存图")

    def test_live_block_slides(self):
        self.sp.set_active("场景1")
        self.animated()
        self.sp.set_active("场景3")
        self.st.grab()
        self.assertEqual(self.st.live, 3)
        self.assertTrue(self.st.gold.running())

    def test_reorder_slides_and_lifts_the_moved_strip(self):
        self.sp.refresh(4)
        self.animated()
        self.sp.reorder_scene(4, 2)
        self.st.grab()
        self.assertEqual(self.st._lift, 2)
        self.assertGreater(self.st._shift[2].value, self.st.pitch(), "从原来的位置滑过来")
        self.assertLess(self.st._shift[3].value, 0)
        self.QTest.qWait(500)
        self.st.grab()
        self.assertEqual({round(x.value) for x in self.st._shift.values()}, {0})

    def test_only_changed_values_move(self):
        self.w.raw["scene"][0]["polling_rate"] = 4000
        self.w.raw["scene"][1]["polling_rate"] = 500
        self.sp.refresh(1)
        self.QTest.qWait(50)
        self.animated()
        self.sp.list.setCurrentRow(2)
        self.app.processEvents()
        p = self.sp.panel
        moving = {c.spec["key"] for c in p.cells if c.was is not None}
        self.assertEqual(moving, {"mouse"}, "两个场景只有轮询率不同")
        self.assertEqual(p.turn, 1, "选右边的：从右边过来")
        self.QTest.qWait(600)
        self.assertTrue(all(c.was is None for c in p.cells))

    # ---- 其他四页和场景页同一套 ----
    def wait_devices(self):
        """设备是后台读的：读到了设备页上面那排才有内容。"""
        self.addCleanup(self.w.switchTo, self.sp)
        for _ in range(100):
            if all("keyboard" in p.selector.tiles for p in self.w.devices.details.values()):
                return
            self.QTest.qWait(50)
        self.fail("一直没读到设备")

    def test_every_page_is_one_panel(self):
        w = self.w
        self.wait_devices()
        pages = [w.home, w.battery, w.settings, *w.devices.details.values()]
        for page in pages:
            w.switchTo(page if page in (w.home, w.battery, w.settings) else w.devices)
            if page.rail is not None:
                w.devices.open_detail(next(k for k, p in w.devices.details.items() if p is page))
            self.QTest.qWait(40)
            with self.subTest(page=page.objectName()):
                self.assertEqual((page.back.x(), page.back.width()), (20, page.width() - 40), "面板和场景页一样宽")
                self.assertTrue(page.back.name, "有大标题")
                cards = [c for c in page.view.findChildren(self.ui.SettingCard) if c.plain is None]
                self.assertEqual(cards, [], "设置行只用细线，不画卡片")
        w.switchTo(self.sp)

    def test_overview_title_is_the_running_scene(self):
        home = self.w.home
        home.status.scene.setText("场景2")
        home._sync_title()
        self.assertEqual(home.back.name, "场景2")
        home.status.scene.setText("—")
        home._sync_title()
        self.assertEqual(home.back.name, "概览")

    def test_device_rail_joins_the_panel(self):
        d = self.w.devices
        self.w.switchTo(d)
        self.wait_devices()
        d.open_detail("headset")
        self.QTest.qWait(50)
        page = d.stack.currentWidget()
        rail, r = page.selector, page.selector.sel_rect()
        self.assertEqual(rail.y() + r.bottom() + rail.GAP, page.back.y())
        self.assertGreater(rail.geometry().bottom(), page.back.y(), "选中的那块往下盖住接缝")
        self.assertEqual(rail.width(), page.back.width())
        self.animated()
        d.open_detail("keyboard")
        page = d.stack.currentWidget()
        self.assertTrue(page.selector._tw.running())
        self.assertEqual((page.back.old, page.back.turn), ("Arctis Nova Pro", 1), "大标题从旧设备名滑过来")
        self.w.switchTo(self.sp)

    def test_click_survives_a_stray_leave(self):
        """透明穿透层会让 Qt 在按下和松开之间收到一次「离开」：点击照样要生效；拖到外面松开才算取消。"""
        from PySide6.QtCore import QEvent, QPoint, Qt
        from PySide6.QtTest import QTest
        self.wait_devices()
        d = self.w.devices
        self.w.switchTo(d)
        for where, want in ((None, "keyboard"), (QPoint(-20, -20), "headset")):
            d.open_detail("headset")
            tile = d.stack.currentWidget().selector.tiles["keyboard"]
            QTest.mousePress(tile, Qt.LeftButton)
            self.app.sendEvent(tile, QEvent(QEvent.Leave))
            QTest.mouseRelease(tile, Qt.LeftButton, pos=where or tile.rect().center())
            self.assertEqual(d._selected_key, want)
            self.assertFalse(tile._down)

    def test_product_images_upright_and_on_one_line(self):
        """各家官网图留白不同：裁掉留白、不倾斜，左边对齐文字，底边在同一条线上。"""
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QColor, QPainter, QPixmap
        ui, edges = self.ui, []
        for kind, box in (("mouse", QRect(150, 40, 300, 560)), ("keyboard", QRect(20, 300, 560, 200)),
                          ("mic", QRect(260, 10, 90, 400))):
            pix = QPixmap(600, 640)
            pix.fill(Qt.transparent)
            p = QPainter(pix)
            p.fillRect(box, QColor("#c04050"))
            p.end()
            got = ui.solid_box(pix)
            for x, y in zip(got.getRect(), box.getRect()):
                self.assertLessEqual(abs(x - y), 8)
            cell = ui.SettingCell()
            cell.art = ui.DeviceArt(kind, cell, "no-such-image", stage=False)
            cell.art.pix, cell.art._box = pix, None
            shot = cell._pixmap(170, 140)
            left, low = cell._gaps(shot)
            img, dpr = shot.toImage(), shot.devicePixelRatio()
            solid = [(x, y) for y in range(img.height()) for x in range(img.width()) if img.pixelColor(x, y).alpha() > 90]
            edges.append((min(x for x, _ in solid) / dpr - left, (max(y for _, y in solid) + 1) / dpr + low))
            wide = (max(x for x, _ in solid) - min(x for x, _ in solid) + 1) / (max(y for _, y in solid) - min(y for _, y in solid) + 1)
            self.assertAlmostEqual(wide, box.width() / box.height(), delta=0.12 * box.width() / box.height(), msg="没有转动")
        for left, bottom in edges:
            self.assertAlmostEqual(left, 0, delta=1.5)
            self.assertAlmostEqual(bottom, 140, delta=1.5)

    # ---- 2026-12-24 显示问题全面扫描 ----
    def test_sleeping_receiver_reason_not_on_wired_mouse(self):
        """插着线的鼠标下面不写另一只（接收器上在睡的）的「休眠」；没连着的设备只写「未连接」。"""
        from types import SimpleNamespace
        self.wait_devices()
        w, home = self.w, self.w.home
        card = w.devices.active_mouse()
        last = card.last
        why = "鼠标休眠或未开机（动一下鼠标会在稍后自动补上）"
        marks = {"mouse:": ("已跳过", "warn", why)}
        try:
            with patch.object(home, "_tile_marks", lambda: marks):
                card.last = {**last, "wired": True}
                with patch.object(w.devices, "active_mouse", lambda: card):
                    home._refresh_devices()
                    self.assertIsNone(home.tiles.tiles[f"mouse:{card.key}"].mark)
                    card.last = {**last, "wired": False}
                    home._refresh_devices()
                    self.assertEqual(home.tiles.tiles[f"mouse:{card.key}"].mark[2], why, "完整原因在悬停提示里")
        finally:
            card.last = last
            home._refresh_devices()
        self.assertEqual(self.ui.short_reason(why), "鼠标休眠或未开机")
        self.assertEqual(self.ui.short_reason("检测到 X2 CL 有线连接：有线模式下不修改轮询率（最高 1000Hz），请用 8K 接收器"),
                         "插着线时不改轮询率")

    def test_other_mice_note_only_on_mouse_pages(self):
        self.wait_devices()
        d = self.w.devices
        old, d.other_text = d.other_text, "另外连接着：Tokyo（休眠）"
        try:
            d._refresh_tiles()
            for key, page in d.details.items():
                self.assertEqual(page.extra_mice.isHidden(), not key.startswith("mouse:"), key)
        finally:
            d.other_text = old
            d._refresh_tiles()

    def test_long_names_end_with_ellipsis(self):
        ui = self.ui
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        long = "Counter-Strike 2 竞技排位赛专用配置（周末版）加长加长加长"
        for size in ("标准", "大"):
            t = ui.Toast(size, "不透明")
            t.popup(long, "4000 Hz", [], True, 0, "右下角")
            self.app.processEvents()
            self.assertTrue(QLabel.text(t.title).endswith("…"), size)
            self.assertLessEqual(t.title.geometry().right(), t.width() - 10)
            t.hide()
        t = ui.DeviceToast("大", "不透明")
        t.show_device({"kind": "keyboard", "stem": "rakka", "name": "Rakka 60 Atlas", "rings": [],
                       "state": [("已连接", "ok", "", True), ("有线", "neutral"), ("配置 3 " + long, "accent")]}, 0, "右下角")
        self.app.processEvents()
        self.assertTrue(all(not b.isHidden() for b in t.state.badges[:3]), "配置名缩短，不是整块藏掉")
        self.assertLessEqual(t.state.badges[2].geometry().right(), t.state.width())
        t.hide()
        tile = ui.DeviceTile("mouse", "mouse", None, compact=True)
        tile.resize(160, 56)
        tile.set_spec({"name": long, "short": long, "status": "8%", "chip": "8%"})
        self.assertTrue(tile.name.text().endswith("…"))

    def test_unnamed_mouse_and_stale_charging(self):
        ui, bat = self.ui, self.w.battery
        self.assertEqual(ui.unnamed_mouse("uid-razer-g00000h00000001"), "雷蛇 鼠标 0001")
        self.assertEqual(ui.unnamed_mouse("uid-rog-b00000000002"), "ROG 鼠标 0002")
        rt = self.w.ctl.runtime
        now = rt.clock()
        with patch.dict(rt.state, {"uid-zz": {"charging": True, "seen": now, "pct": 60}}):
            e = {"key": "uid-zz", "kind": "mouse", "stem": "mouse", "name": "甲", "short": "甲", "rt": rt, "card": None}
            self.assertTrue(bat._card_values(e)[3])
            rt.state["uid-zz"]["seen"] = now - 600
            self.assertFalse(bat._card_values(e)[3], "十分钟没读到过：不能还写着充电中")

    def test_dialog_and_notice_stay_clear(self):
        """对话框比主窗口大时以主窗口为中心；通知条在标题栏下面，不压关闭按钮。"""
        ui, w = self.ui, self.w
        size = w.size()
        w.resize(w.minimumSize())
        dlg = ui.MessageBox("标题", "内容", w)
        dlg.widget.setMinimumWidth(w.width() + 200)
        dlg.show()
        self.app.processEvents()
        try:
            self.assertGreaterEqual(dlg.width(), dlg.widget.width())
            self.assertGreaterEqual(dlg.widget.x(), 0)
        finally:
            dlg.close()
            w.resize(size)
        bar = ui.InfoBar.info("甲", "乙", duration=-1, parent=w)
        self.QTest.qWait(250)
        self.assertGreaterEqual(bar.y(), w.titleBar.height())
        bar.close()

    def test_nothing_animates_with_system_motion_off(self):
        self.sp.list.setCurrentRow(1)
        self.st.grab()
        self.sp.list.setCurrentRow(4)
        self.app.processEvents()
        self.st.grab()
        self.assertEqual((self.st.mark.value, self.sp.panel.old), (0, None))
        self.sp.show_all()
        self.assertEqual([f for f in self.w.findChildren(self.ui.FadeOver) if f.isVisible()], [])
        self.sp.show_brief()

    def test_focus_ring_only_for_keyboard(self):
        from PySide6.QtCore import Qt
        self.st.setFocus(Qt.MouseFocusReason)
        self.assertFalse(self.st._kbd_focus)
        self.QTest.keyClick(self.st, Qt.Key_Right)
        self.assertTrue(self.st._kbd_focus)

    def test_full_settings_share_the_panel(self):
        """「全部设置」和概况同一块面板：场景名位置一样，设置行不画卡片，左右都对齐。"""
        self.sp.show_all()
        self.addCleanup(self.sp.show_brief)
        self.QTest.qWait(100)
        self.assertEqual(self.sp.full.width(), self.sp.left.width())
        self.assertEqual(self.sp.full.back_btn.y(), self.sp.panel.all_btn.y())
        ed = self.sp.editor_scroll.widget()
        rows = [c for c in (self.sp.c_name, self.sp.match, self.sp.c_rate, self.sp.c_noise, self.sp.sonar_card)]
        self.assertTrue(all(c.plain is not None for c in rows))
        self.assertEqual({c.mapTo(ed, self.QPoint(0, 0)).x() for c in rows}, {0})

    def test_every_setting_still_reachable(self):
        self.sp.show_all("match")
        self.QTest.qWait(50)
        self.assertTrue(self.sp.full.isVisible())
        for w in (self.sp.c_name, self.sp.match, self.sp.c_rate, self.sp.c_dpi, self.sp.mic_x, self.sp.ptr_x, self.sp.sonar_card):
            self.assertTrue(w.isVisible())
        self.sp.show_brief()
        self.assertTrue(self.sp.panel.isVisible())


if __name__ == "__main__":
    unittest.main()
