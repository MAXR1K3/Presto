"""撤销 / 配置备份：每天第一次保存前备份、保留份数、场景页撤销（可连撤）、恢复到某天（只动场景部分）。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scene_switcher as core  # noqa: E402


class BackupFilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cfg = self.tmp / "config.toml"
        self.folder = self.tmp / "backups"

    def test_once_per_day_and_before_change(self):
        self.assertIsNone(core.backup_daily(self.cfg, self.folder, "2026-11-30"), "还没有配置文件：不备份")
        self.cfg.write_text("a = 1\n", encoding="utf-8")
        p = core.backup_daily(self.cfg, self.folder, "2026-11-30")
        self.assertEqual(p.name, "config-2026-11-30.toml")
        self.cfg.write_text("a = 2\n", encoding="utf-8")
        self.assertIsNone(core.backup_daily(self.cfg, self.folder, "2026-11-30"), "同一天只备份一次")
        self.assertEqual(p.read_text(encoding="utf-8"), "a = 1\n", "留的是当天第一次改之前的样子")

    def test_keeps_14_days_and_5_manual(self):
        self.cfg.write_text("a = 1\n", encoding="utf-8")
        for d in range(1, 21):
            core.backup_daily(self.cfg, self.folder, f"2026-11-{d:02d}")
        for s in range(8):
            core.backup_now(self.cfg, self.folder, stamp=f"2026-11-20-1200{s:02d}")
        items = core.list_backups(self.folder)
        daily = [b for b in items if not b["tag"]]
        manual = [b for b in items if b["tag"]]
        self.assertEqual(len(daily), 14)
        self.assertEqual(daily[0]["date"], "2026-11-20")
        self.assertEqual(daily[-1]["date"], "2026-11-07")
        self.assertEqual(len(manual), 5)

    def test_list_order_and_fields(self):
        self.cfg.write_text("a = 1\n", encoding="utf-8")
        core.backup_daily(self.cfg, self.folder, "2026-11-29")
        core.backup_daily(self.cfg, self.folder, "2026-11-30")
        core.backup_now(self.cfg, self.folder, stamp="2026-11-30-213005")
        items = core.list_backups(self.folder)
        self.assertEqual([(b["date"], b["time"], b["tag"]) for b in items],
                         [("2026-11-30", "21:30", "恢复前"), ("2026-11-30", "", ""), ("2026-11-29", "", "")])
        (self.folder / "notes.txt").write_text("x", encoding="utf-8")
        self.assertEqual(len(core.list_backups(self.folder)), 3, "别的文件不算")


class UndoRestoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from qa_native_design import load_ui
        cls.data = Path(os.environ['LOCALAPPDATA']) / 'presto-tests/mss-undo-tests/data'
        shutil.rmtree(cls.data, ignore_errors=True)
        cls.ui = load_ui(cls.data)
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        cls.QTest = QTest
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.patches = [patch.object(cls.ui.AppIcons, 'locate_installed'), patch.object(cls.ui.AppIcons, 'scan'),
                       patch('urllib.request.urlopen', side_effect=AssertionError('禁止网络请求'))]
        for p in cls.patches:
            p.start()
        cls.w = cls.ui.MainWindow(demo=True)
        cls.w.setAttribute(Qt.WA_ShowWithoutActivating, True)
        cls.w.present()
        QTest.qWait(300)

    @classmethod
    def tearDownClass(cls):
        cls.w.dirty = False
        cls.w.quit_app(external=True)
        cls.app.processEvents()
        for p in reversed(cls.patches):
            p.stop()

    def edit(self, fn):
        fn(self.w.raw)
        self.w._on_scenes_edited()
        self.w.save()

    def names(self):
        return [s.get("name") for s in self.w.raw.get("scene", [])]

    def test_undo_steps_back(self):
        w = self.w
        w._undo_stack.clear()
        start = self.names()
        self.edit(lambda r: r.setdefault("scene", []).append({"name": "撤销测试", "processes": ["u.exe"]}))
        self.assertFalse(w.scenes.undo_btn.isHidden(), "保存后显示「撤销」")
        self.edit(lambda r: r["scene"][-1].update(name="改过名"))
        self.assertEqual(self.names()[-1], "改过名")
        w.undo_scenes()
        self.assertEqual(self.names()[-1], "撤销测试")
        self.assertIn("已撤销", w.scenes.save_state.text)
        w.undo_scenes()
        self.assertEqual(self.names(), start, "可以连着往回撤")
        saved = core.load_raw(self.ui.CONFIG_PATH)
        self.assertEqual([s.get("name") for s in saved.get("scene", [])], start, "撤销后已经存进文件")
        self.assertFalse(w._undo_stack)

    def test_undo_discards_invalid_pending_edit(self):
        w = self.w
        self.edit(lambda r: r.setdefault("scene", []).append({"name": "正则", "title_regex": "ok"}))
        w.raw["scene"][-1]["title_regex"] = "("  # 正则只打了一半：存不了
        w._on_scenes_edited()
        w.save()
        self.assertTrue(w.dirty)
        w.undo_scenes()
        self.assertEqual(w.raw["scene"][-1]["title_regex"], "ok")
        self.assertFalse(w.dirty)
        w.undo_scenes()  # 把加的场景也撤掉，不影响别的测试

    def test_daily_backup_and_restore(self):
        w = self.w
        self.edit(lambda r: r.setdefault("scene", []).append({"name": "备份前", "processes": ["b.exe"]}))
        self.edit(lambda r: r["scene"][-1].update(name="备份后"))
        backups = core.list_backups(w.backup_folder())
        self.assertTrue(any(not b["tag"] for b in backups), "今天第一次保存前已备份")
        # 造一份「那天」的备份：只有一个场景
        old = w.backup_folder() / "config-2026-11-01.toml"
        core.save_raw(old, {"polling": {"backend": "none"}, "default": {"polling_rate": 500},
                            "scene": [{"name": "旧场景", "processes": ["old.exe"]}], "ui": {"toast_seconds": 9.0}})
        w.ui["toast_seconds"] = 4.5
        before = self.names()
        self.assertTrue(w.restore_backup(old))
        self.assertEqual(self.names(), ["旧场景"])
        self.assertEqual(w.raw["default"].get("polling_rate"), 500)
        self.assertEqual(w.ui["toast_seconds"], 4.5, "界面偏好不跟着恢复")
        self.assertTrue(any(b["tag"] == "恢复前" for b in core.list_backups(w.backup_folder())))
        w.undo_scenes()
        self.assertEqual(self.names(), before, "恢复后也能撤销回来")
        w.settings.refresh_backups()
        self.assertGreaterEqual(w.settings.backup_box.count(), 3)
        self.assertTrue(w.settings.restore_btn.isEnabled())

    def test_restore_rejects_broken_file(self):
        w = self.w
        bad = w.backup_folder() / "config-2026-10-01.toml"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("这不是 toml ===", encoding="utf-8")
        before = self.names()
        with patch.object(self.ui.InfoBar, "error"):
            self.assertFalse(w.restore_backup(bad))
        self.assertEqual(self.names(), before)
        bad.unlink()


if __name__ == "__main__":
    unittest.main()
