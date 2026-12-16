"""动效（2026-12-04）：Tween 补间、侧栏选中竖条滑动、状态坞、展开卡、换数标签、打开窗口错开淡入。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class MotionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qa_native_design import load_ui
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ui = load_ui(Path(cls.tmp.name))
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.Qt, cls.QTest = Qt, QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setProperty("reduceMotion", False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        cls.w.resize(1300, 900)
        QTest.qWait(300)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()
        cls.tmp.cleanup()

    def wait_until(self, cond, ms=2000):
        for _ in range(ms // 20):
            if cond():
                return True
            self.QTest.qWait(20)
        return cond()

    def tearDown(self):
        self.app.setProperty("reduceMotion", False)

    # ---- Tween ----
    def test_tween_hidden_widget_jumps(self):
        from PySide6.QtWidgets import QWidget
        w = QWidget()  # 没显示：直接到位，不跑动画
        t = self.ui.Tween(w, 0.0)
        t.to(1.0)
        self.assertEqual(t.value, 1.0)
        self.assertFalse(t.running())
        w.deleteLater()

    def test_tween_runs_and_can_be_interrupted(self):
        tile = next(iter(self.w.home.tiles.tiles.values()))
        t = self.ui.Tween(tile, 0.0, 400)
        t.to(1.0)
        self.assertTrue(t.running())
        self.QTest.qWait(120)
        mid = t.value
        self.assertGreater(mid, 0.0)
        self.assertLess(mid, 1.0)
        t.to(0.0)  # 中途反向：从当前值接着走，不跳回起点
        self.assertAlmostEqual(t.anim.startValue(), mid, places=3)
        self.assertTrue(self.wait_until(lambda: not t.running()))
        self.assertEqual(t.value, 0.0)

    def test_reduce_motion_is_instant(self):
        self.app.setProperty("reduceMotion", True)
        tile = next(iter(self.w.home.tiles.tiles.values()))
        t = self.ui.Tween(tile, 0.0)
        t.to(1.0)
        self.assertEqual(t.value, 1.0)
        self.assertFalse(t.running())

    # ---- 换数标签 ----
    def test_swap_label_animates_real_changes_only(self):
        st = self.w.home.status
        st.scene.setText("—")
        st.scene.setText("FPS")
        self.assertFalse(st.scene.tw.running(), "从「—」换成内容（刚读到）不播")
        st.scene.setText("办公")
        self.assertEqual(st.scene.text(), "办公")
        self.assertTrue(st.scene.tw.running())
        self.assertTrue(self.wait_until(lambda: not st.scene.tw.running()))
        st.rate.setTextColor(self.ui.ERR, self.ui.ERR)  # 和标签一样的接口还在

    # ---- 侧栏 ----
    def test_nav_indicator_follows_page(self):
        ind = self.w.nav_indicator
        self.w.switchTo(self.w.home)
        self.assertTrue(self.wait_until(lambda: not ind.tw.running()))
        self.w.switchTo(self.w.scenes)
        self.QTest.qWait(30)
        self.assertEqual(ind.cur.text(), "场景")
        self.assertTrue(ind.tw.running(), "换页时竖条滑过去")
        self.w.switchTo(self.w.home)
        self.QTest.qWait(30)
        self.assertEqual(ind.cur.text(), "概览")
        self.assertTrue(self.wait_until(lambda: not ind.tw.running()))

    def test_dock_noise_segment_slides(self):
        dock = self.w.nav_dock
        dock.set_state({"headset": True, "noise": "off", "has_noise": True})
        dock.tw_noise.jump(0.0)
        dock.set_state({"noise": "anc"})
        self.assertEqual(dock.tw_noise.target, 2.0)
        self.assertTrue(self.wait_until(lambda: dock.tw_noise.value == 2.0))
        dock.set_state({"headset": False})
        self.assertEqual(dock.tw_noise.value, -1.0, "耳机断开：选中块直接消失")

    # ---- 展开卡 ----
    def test_expand_card_animates_on_click_only(self):
        sp = self.w.scenes
        self.w.switchTo(sp)
        self.addCleanup(self.w.switchTo, self.w.home)
        sp.list.setCurrentRow(1)
        self.QTest.qWait(100)
        x = sp.ptr_x
        x.set_expanded(False)
        self.assertFalse(x.body.isVisible())
        x.toggle()  # 用户点开：播动画
        self.assertTrue(x.body.isVisible())
        self.assertTrue(x._open.running())
        self.assertTrue(self.wait_until(lambda: x._open.value == 1.0))
        self.assertEqual(x.chevron.angle, 180.0)
        x.toggle()
        self.assertTrue(x.body.isVisible(), "收起动画播完才藏")
        self.assertTrue(self.wait_until(lambda: not x.body.isVisible()))
        self.assertEqual(x.chevron.angle, 0.0)

    # ---- 最近切换 ----
    def test_history_new_row_grows_in(self):
        hist = self.w.home.history
        hist.add("12:00:00", "默认", "a.exe", "1000 Hz", 1000, False)
        hist.add("12:00:01", "FPS", "b.exe", "8000 Hz", 8000, False)
        row = hist.rows[0]
        self.assertLess(row.height(), 44)
        self.assertTrue(self.wait_until(lambda: row.height() == 44))
        self.assertTrue(self.wait_until(lambda: row._tint.value == 0.0, 3000))

    # ---- 打开窗口 ----
    def test_reveal_overlay_removes_itself(self):
        self.w.hide()
        self.w.present()
        ov = self.w._reveal_overlay
        self.assertTrue(self.wait_until(lambda: bool(ov.items)), "截到了概览上的各块")
        from shiboken6 import isValid
        self.assertTrue(self.wait_until(lambda: not isValid(ov), 3000))

    def test_page_switch_cascades_cards(self):
        from shiboken6 import isValid
        self.w.switchTo(self.w.battery)
        self.addCleanup(self.w.switchTo, self.w.home)
        ov = self.w._reveal_overlay
        self.assertIsNotNone(ov)
        self.assertTrue(self.wait_until(lambda: len(ov.items) > 1), "页面里的卡片一块块飞入")
        self.assertTrue(self.wait_until(lambda: not isValid(ov), 3000))

    def test_scene_row_change_cascades_editor(self):
        sp = self.w.scenes
        self.w.switchTo(sp)
        self.addCleanup(self.w.switchTo, self.w.home)
        self.QTest.qWait(50)
        sp.list.setCurrentRow(0)
        self.QTest.qWait(50)
        sp.list.setCurrentRow(1)
        ov = self.w._reveal_overlay
        self.assertIs(ov.viewport, sp.editor_scroll.viewport())
        self.assertTrue(self.wait_until(lambda: len(ov.items) > 2))

    def test_scene_switch_flashes_status(self):
        st = self.w.home.status
        st.scene.setText("FPS")
        st.flash()
        self.assertGreater(st._flash.value, 0.5)
        self.assertTrue(self.wait_until(lambda: st._flash.value == 0.0, 3000))

    # ---- 2026-12-08：场景列表选中块滑动、今天的使用条补间、换配置亮一下 ----
    def test_scene_list_selection_slides(self):
        w = self.w
        w.switchTo(w.scenes)
        lst, slide = w.scenes.list, w.scenes.list_slide
        lst.setCurrentRow(0)
        self.QTest.qWait(500)
        lst.setCurrentRow(2)
        self.assertTrue(slide.tw.running(), "换场景：选中块开始滑")
        self.assertTrue(w.scenes.list_delegate.slide_running(), "滑的时候 delegate 不画选中底")
        r0 = slide._rect(0)
        r2 = slide._rect(2)
        self.QTest.qWait(120)
        mid = slide.current_rect()
        self.assertTrue(r0.y() < mid.y() < r2.y(), "中途在两行之间")
        self.assertTrue(self.wait_until(lambda: not slide.tw.running(), 2000))
        self.assertEqual(slide.current_rect(), r2)
        self.app.setProperty("reduceMotion", True)
        lst.setCurrentRow(1)
        self.assertFalse(slide.tw.running(), "减少动画：直接到位")

    def test_today_bars_tween_to_new_values(self):
        today = self.w.home.today
        rows = [{"name": "A", "today": 3600.0, "avg": 1800.0}]
        today.set_rows(rows)
        self.assertTrue(self.wait_until(lambda: not today._k.running(), 2000))
        full = today._frac("A")[0]
        today.set_rows([{"name": "A", "today": 1800.0, "avg": 3600.0}])
        self.assertTrue(today._k.running() or not today.isVisible())
        if today._k.running():
            self.assertGreater(today._frac("A")[0], today._new["A"][0], "从旧长度往新长度走")
        self.assertTrue(self.wait_until(lambda: not today._k.running(), 2000))
        self.assertLess(today._frac("A")[0], full)

    def test_flash_widget_fades_and_removes_itself(self):
        from PySide6.QtWidgets import QWidget
        w = self.w
        w.switchTo(w.settings)
        target = QWidget(w.settings.view)
        target.setGeometry(0, 0, 200, 40)
        target.show()
        self.ui.flash_widget(target)
        ovs = target.findChildren(self.ui.FlashOverlay)
        self.assertEqual(len(ovs), 1)
        self.assertTrue(self.wait_until(lambda: not target.findChildren(self.ui.FlashOverlay), 3000))
        self.app.setProperty("reduceMotion", True)
        self.ui.flash_widget(target)
        self.assertFalse(target.findChildren(self.ui.FlashOverlay), "减少动画：不亮")
        target.deleteLater()

    def test_keyboard_profile_change_flashes_row(self):
        w = self.w
        w.switchTo(w.devices)
        w.devices.open_detail("keyboard")
        kb = w.devices.keyboard_card
        self.assertTrue(self.wait_until(lambda: bool(kb.info), 3000))
        self.QTest.qWait(300)
        info = dict(kb.info)
        cur = info.get("current", 0)
        info["current"] = (cur + 1) % len(kb.rows)
        kb.on_info(info)
        self.assertTrue(kb.rows[info["current"]].findChildren(self.ui.FlashOverlay), "新的那一行亮一下")
        kb.on_info(dict(info))
        info["current"] = cur
        kb.on_info(info)


    def test_fact_tile_swaps_value(self):
        w = self.w
        w.switchTo(w.devices)
        tile = self.ui.FactTile("测试", w.devices)
        tile.show()
        self.assertIsInstance(tile.value, self.ui.SwapLabel)
        tile.setText("50%")
        self.assertFalse(tile.value.tw.running(), "从「—」换成内容（刚读到）不播")
        tile.setText("60%")
        self.assertTrue(tile.value.tw.running(), "数变了换数")
        self.assertEqual(tile.text(), "60%")
        tile.deleteLater()

    def test_segmented_selection_width_tweens(self):
        w = self.w
        w.switchTo(w.settings)
        seg = self.ui.SegmentedWidget(w.settings.view)
        seg.addItem("a", "短")
        seg.addItem("b", "很长很长的一项")
        seg.setCurrentItem("a")
        seg.show()
        self.QTest.qWait(50)
        wa, wb = seg.items["a"].width(), seg.items["b"].width()
        self.assertGreater(wb, wa)
        seg.setCurrentItem("b")
        self.QTest.qWait(120)
        if seg.slideAni.state() == seg.slideAni.State.Running:
            self.assertTrue(wa < seg.selection_rect().width() < wb, "宽度跟着位置补间")
        self.assertTrue(self.wait_until(lambda: seg.slideAni.state() != seg.slideAni.State.Running, 2000))
        self.assertEqual(seg.selection_rect().width(), wb)
        self.app.setProperty("reduceMotion", True)
        seg.setCurrentItem("a")
        self.assertEqual(seg.selection_rect().x(), seg.items["a"].x(), "减少动画：直接到位")
        seg.deleteLater()

    def test_rate_card_bars_tween(self):
        w = self.w
        w.switchTo(w.settings)
        card = self.ui.RateCard(w.settings.view)
        card.show()
        self.QTest.qWait(50)
        rows = [{"rate": 8000, "per_hour": 4.0, "full": 90000, "used": 7200},
                {"rate": 1000, "per_hour": 2.0, "full": 180000, "used": 7200}]
        card.set_rows(rows)
        self.assertTrue(self.wait_until(lambda: not any(b.tw.running() for b in card._bars.values()), 2000))
        self.assertAlmostEqual(card._bars[1000].tw.value, 0.5)
        rows[1]["per_hour"] = 1.0
        card.set_rows(rows)
        bar = card._bars[1000]
        self.assertTrue(bar.tw.running(), "长度变了补间")
        self.assertGreater(bar.tw.value, 0.25, "重建的条从旧长度接着走")
        self.assertTrue(self.wait_until(lambda: not bar.tw.running(), 2000))
        self.assertAlmostEqual(bar.tw.value, 0.25)
        card.deleteLater()


    def test_scene_rate_segment_slide_not_cut(self):
        w = self.w
        w.switchTo(w.scenes)
        self.QTest.qWait(400)
        seg = w.scenes.seg
        keys = [k for k, it in seg.items.items() if it.isVisible()]
        old = seg.currentRouteKey()
        target = keys[-1] if old != keys[-1] else keys[0]
        seg.items[target].click()
        self.QTest.qWait(60)
        self.assertEqual(seg.slideAni.state(), seg.slideAni.State.Running, "改了设置重排后还在滑")
        self.assertTrue(self.wait_until(lambda: seg.slideAni.state() != seg.slideAni.State.Running, 2000))
        self.assertEqual(seg.selection_rect().x(), seg.items[target].x())
        if old in seg.items:
            seg.items[old].click()
        self.QTest.qWait(500)


if __name__ == "__main__":
    unittest.main()
