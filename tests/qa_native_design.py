"""Run the real Qt UI with isolated demo data; never run main()/single-instance IPC.

Usage: python tests/qa_native_design.py --output <artifact-dir>
Requires the project Qt dependencies. Files below --output are test fixtures,
not real device readings. No installed application configuration is loaded.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load_ui(data_dir: Path):
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["MSW_DATA_DIR"] = str(data_dir)
    # 外面指定了平台（比如 offscreen：跑测试不弹窗、不抢前台焦点）就用外面的
    os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=gdi")
    import scene_switcher as core
    raw = {
        "polling": {"backend": "none", "supported_rates": [125, 250, 500, 1000, 2000, 4000, 8000]},
        "ui": {"config_version": 3, "theme": "浅色", "font": "Microsoft YaHei UI",
               "font_render": "cleartype", "start_monitoring": False,
               "close_to_tray": False, "official_images": False, "toast": False},
        "default": {"polling_rate": 1000},
        "scene": [{"name": "FPS 竞技", "processes": ["cs2.exe"], "polling_rate": 8000,
                   "noise_mode": "anc", "sonar_configs": {"game": "d1"}},
                  {"name": "办公与创作", "processes": ["code.exe"], "polling_rate": 1000}],
    }
    core.save_raw(data_dir / "config.toml", raw)
    loader = importlib.machinery.SourceFileLoader("mss_native_ui_qa", str(ROOT / "mouse_switcher.pyw"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    assert module.CONFIG_PATH == data_dir / "config.toml"
    return module


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--single-mouse", action="store_true", help="仅显示一个演示鼠标，用于对照用户布局")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    module = load_ui(output / "demo-data")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    import PySide6
    import ui_kit as fluent

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setProperty("reduceMotion", True)
    with patch.object(module, "read_system_motion_enabled", return_value=False):
        module.install_system_appearance_watcher(app)
    module.apply_font("Microsoft YaHei UI")
    callback_errors = []
    original_hook = sys.excepthook
    def record_callback_error(kind, value, trace):
        callback_errors.append({"type": kind.__name__, "message": str(value)})
        original_hook(kind, value, trace)
    sys.excepthook = record_callback_error
    read_mouse, read_headset = module.Controller.read_mouse, module.Controller.read_headset
    # Avoid enumerating actual programs while loading icon fixtures.
    with patch.object(module.AppIcons, "locate_installed"), patch.object(module.AppIcons, "scan"), \
            patch.object(module.Controller, 'read_mouse'), patch.object(module.Controller, 'read_headset'), \
            patch("urllib.request.urlopen", side_effect=AssertionError("界面验收禁止网络请求")) as network:
        window = module.MainWindow(demo=True)
        window.setAttribute(Qt.WA_ShowWithoutActivating, True)
        window.setWindowTitle(module.APP_NAME + " — 隔离设计验收（示例数据）")
        window.resize(module.tk.WINDOW_W, module.tk.WINDOW_H)
        window.show()
        # 只执行一次应用内置的演示读取，导航绑定和延后回调均不能重置夹具。
        read_mouse(window.ctl)
        read_headset(window.ctl)
        QTest.qWait(2200)
        window.info_timer.stop()
        if args.single_mouse:
            info = dict(window._last_mouse_info)
            info['devices'] = info['devices'][:1]
            window.home.on_mouse_info(info)
            assert len(window.devices.mouse_cards) == 1
        # 明确的演示夹具，不是从机器读取的进程历史。
        for when, scene, exe, text, rate in [
            ('10:41:12', 'FPS 竞技', 'cs2.exe', '1000 → 8000 Hz', 8000),
            ('10:43:25', '默认', 'chrome.exe', '8000 → 1000 Hz', 1000),
            ('10:45:08', '办公与创作', 'code.exe', '1000 → 1000 Hz', 1000),
            ('10:48:36', '默认', 'chrome.exe', '1000 → 1000 Hz', 1000),
        ]:
            window.home.history.add(when, scene, exe, text, rate, False)
        QTest.qWait(120)
        config_before = hashlib.sha256(module.CONFIG_PATH.read_bytes()).hexdigest()
        report = {"scope": "真实 Qt 窗口，独立演示配置；非真实硬件验收", "qt": PySide6.__version__,
                  "config_path": str(module.CONFIG_PATH),
                  "device_pixel_ratio": window.devicePixelRatioF(), "screenshots": [], "layouts": [],
                  "single_mouse": args.single_mouse, "history_fixture": True, "detail_layouts": [],
                  "navigation": []}
        try:
            for theme_name, theme in [("light", fluent.Theme.LIGHT), ("dark", fluent.Theme.DARK)]:
                fluent.setTheme(theme)
                for name in ("home", "devices", "scenes", "settings"):
                    page = getattr(window, name)
                    navigation = window.navigationInterface.widget(page.objectName())
                    QTest.mouseClick(navigation, Qt.LeftButton)
                    QTest.qWait(350)
                    assert window.stackedWidget.currentWidget() is page, f"导航未切换到 {name}"
                    if args.single_mouse:
                        assert len(window.devices.mouse_cards) == 1, '单鼠标夹具被异步读取覆盖'
                    report['navigation'].append({'theme': theme_name, 'page': name, 'clicked': True})
                    destination = output / f"native-{theme_name}-{name}.png"
                    if not window.grab().save(str(destination)):
                        raise RuntimeError("无法保存真实 Qt 截图")
                    report["screenshots"].append(str(destination))
            for width, height in ((1240, 720), (1120, 720), (900, 680), (760, 600)):
                window.resize(width, height)
                for name in ("home", "devices", "scenes", "settings"):
                    page = getattr(window, name)
                    window.switchTo(page)
                    QTest.qWait(100)
                    if name == "scenes":
                        target = window.scenes.list.item(1)
                        window.scenes.list.scrollToItem(target)
                        rectangle = window.scenes.list.visualItemRect(target)
                        assert rectangle.width() > 0 and rectangle.height() > 0, "场景项不可见"
                        saved_scenes = json.dumps(window.raw["scene"], sort_keys=True)
                        QTest.mouseClick(window.scenes.list.viewport(), Qt.LeftButton, pos=rectangle.center())
                        assert window.scenes.sel == 1, "场景选择未生效"
                        assert json.dumps(window.raw["scene"], sort_keys=True) == saved_scenes, "选择场景改变了配置"
                        window.scenes.list.setCurrentRow(0)
                    scrolls = [page] if isinstance(page, module.ScrollArea) else page.findChildren(module.ScrollArea)
                    overflows = [scroll.horizontalScrollBar().maximum() for scroll in scrolls if scroll.isVisible()]
                    report["layouts"].append({"view": name, "size": [window.width(), window.height()],
                                              "horizontal_overflow": max(overflows, default=0),
                                              "active_page": window.stackedWidget.currentWidget() is page})
                window.switchTo(window.devices)
                for key in (*window.devices.details.keys(), 'sonar'):
                    window.devices.open_detail(key)
                    QTest.qWait(100)
                    detail = window.devices.stack.currentWidget()
                    overflow = detail.horizontalScrollBar().maximum()
                    report['detail_layouts'].append({'key': key, 'size': [window.width(), window.height()],
                                                    'horizontal_overflow': overflow})
                    assert overflow == 0, f"设备详情 {key} 横向溢出"
            report['config_bytes_preserved'] = hashlib.sha256(module.CONFIG_PATH.read_bytes()).hexdigest() == config_before
            assert report['config_bytes_preserved']
            report["qt_callback_errors"] = callback_errors
            report["network_requests"] = network.call_count
            report["monitor_started"] = window.ctl.running
            report["hardware_modules_loaded"] = [name for name in ("pulsar_x2cl", "arctis_nova", "babao60he") if name in sys.modules]
            assert not window.ctl.running
            assert not report["hardware_modules_loaded"]
            assert not report["qt_callback_errors"]
            assert report["network_requests"] == 0
            (output / "native-baseline.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False))
            assert all(row["active_page"] and row["horizontal_overflow"] == 0 for row in report["layouts"]), "原生页面横向溢出"
        finally:
            window.info_timer.stop()
            QTest.qWait(600)
            window.dirty = False
            window.quit_app(external=True)
            app.processEvents()
            sys.excepthook = original_hook


if __name__ == "__main__":
    main()
