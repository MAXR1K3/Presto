"""
Presto（原名「鼠标场景切换」）—— Fluent (WinUI 3 风格) 界面 + 系统托盘

安装依赖：  pip install -r requirements.txt
运行：      双击 mouse_switcher.pyw   （或 pythonw mouse_switcher.pyw）
参数：      --demo       演示模式：模拟前台程序，不修改任何设置
            --minimized  启动后直接缩到托盘（开机自启用）
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import logging
import math
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import (Property, QAbstractNativeEventFilter, QEasingCurve, QElapsedTimer, QEvent, QObject, QProcess, QParallelAnimationGroup, QPoint, QPointF, QRect,
                            QPropertyAnimation, QRectF, QSequentialAnimationGroup, QSize, Qt, QTimer, QUrl, QVariantAnimation, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QGuiApplication, QColor, QFont, QFontDatabase, QFontMetricsF, QIcon, QPainter, QPainterPath, QPainterPathStroker, QPolygonF,
                           QCursor, QDesktopServices, QImage, QLinearGradient, QPen, QPixmap, QRadialGradient, QTransform)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QBoxLayout, QFrame, QGridLayout, QLabel, QLayout, QMenu,
                               QHBoxLayout, QListView, QListWidgetItem, QScrollArea, QSizePolicy, QStyle,
                               QStyleOptionViewItem, QSystemTrayIcon, QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scene_switcher as core  # noqa: E402
import tokens as tk  # noqa: E402
import ui_kit  # noqa: E402
from ui_kit import (BodyLabel, CaptionLabel, ComboBox, CompactSpinBox, DisplayLabel, DoubleSpinBox, SpinBox,  # noqa: E402
                    FlowLayout, FluentIcon as FIF, FluentIconBase, FluentWindow, IconWidget, InfoBar, InfoBarIcon, InfoBarPosition,
                    LineEdit, ListItemDelegate, ListWidget, MessageBox, MessageBoxBase,
                    NavigationItemPosition, NavigationPushButton, NavigationWidget, PlainTextEdit, PrimaryPushButton,
                    PushButton, ScrollArea, SearchLineEdit, SegmentedWidget, SettingCard, SettingCardGroup,
                    SimpleCardWidget, Slider, StrongBodyLabel, SubtitleLabel, SwitchButton,
                    Theme, TitleLabel, ToolTipFilter, TransparentDropDownPushButton, TransparentPushButton,
                    TransparentToolButton, isDarkTheme, qconfig, setFont, setTheme, themeColor)
import mouse_runtime  # noqa: E402

APP_NAME = "Presto"  # 显示名（原名「鼠标场景切换」）；内部标识 APP_ID 不变，配置 / 启动项都靠它
APP_ID = "MouseSceneSwitcher"
VERSION = "1.1"
APP_DIR = Path(__file__).resolve().parent
# 打包版由启动器设置 MSW_DATA_DIR：便携版 = 程序目录\data，安装版 = %APPDATA%\MouseSceneSwitcher
DATA_DIR = Path(os.environ.get("MSW_DATA_DIR") or APP_DIR)
CONFIG_PATH = DATA_DIR / "config.toml"
core.RESTORE_FILE = DATA_DIR / "pending_restore.json"  # 鼠标休眠时没写回的 DPI / 轮询率原值（演示模式不读写）
if not CONFIG_PATH.exists() and (APP_DIR / "config.toml").exists():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(APP_DIR / "config.toml", CONFIG_PATH)  # 首次运行：复制默认配置
RATES = [125, 250, 500, 1000, 2000, 4000, 8000]
# 按固定型号做的设备卡片 → 场景里用到它的字段。这台电脑没见过、场景也没设过的，界面上不给它留位置
SEEN_FIELDS = {"headset": ("noise_mode",), "keyboard": ("keyboard_profile",), "rakka": ("rakka_profile",),
               "flydigi": ("pad_profile",)}
IS_WIN = sys.platform == "win32"
UI_DEFAULTS = {"toast": True, "toast_seconds": 3.0, "toast_position": "右下角",
               "start_monitoring": True, "close_to_tray": True, "theme": "跟随系统",
               "font": "Microsoft YaHei UI", "font_render": "cleartype", "mica": False,
               "official_images": True, "auto_image_done": [], "show_cable_mice": True,
               "device_toast": True, "mic_autocheck": True, "ime_toast": True,
               "toast_size": "标准", "toast_material": "液态玻璃", "toast_opacity": 0.35,  # 提示卡外观（11-30 用户选的默认）
               "low_mouse": 15, "low_headset": 13, "low_pad": 20, "low_cap": 0,  # 低电量提醒阈值（0 = 不提醒）；低电量封顶轮询率（0 = 不降）
               "experimental_write": False,  # 给没有真机验证的外设（罗技 / 雷蛇 / ROG）写轮询率，默认关
               "update_check": True, "update_last": 0, "update_told": "",  # 每天查一次新版本；上次查的时间；已提示过的版本
               "seen_devices": [], "mouse_max_rate": 0}  # 这台电脑上见过的固定型号设备；见过的鼠标最高能设的轮询率（0 = 还没读到）
TOAST_SIZE_CHOICES = [("迷你", "迷你"), ("标准（默认）", "标准"), ("大", "大")]
TOAST_MATERIAL_CHOICES = [("液态玻璃（默认）", "液态玻璃"), ("不透明", "不透明")]
LOW_MOUSE_CHOICES = [("不提醒", 0), ("10%", 10), ("15%（默认）", 15), ("20%", 20), ("30%", 30)]
LOW_HEADSET_CHOICES = [("不提醒", 0), ("最后一档 13%（默认）", 13), ("倒数第二档 25%", 25)]  # 耳机电量是 8 档
LOW_PAD_CHOICES = [("不提醒", 0), ("最后一档 20%（默认）", 20), ("倒数第二档 40%", 40)]  # 飞智手柄电量是 5 档
LOW_CAP_CHOICES = [("不降（默认）", 0), ("降到 2000 Hz", 2000), ("降到 1000 Hz", 1000), ("降到 500 Hz", 500)]
# (显示名, 字体族名)；设置里只列出本机已安装的
FONT_CHOICES = [("微软雅黑 UI（推荐）", "Microsoft YaHei UI"), ("微软雅黑", "Microsoft YaHei"),
                ("HarmonyOS Sans", "HarmonyOS Sans SC"), ("MiSans", "MiSans"), ("OPPO Sans", "OPPOSans"),
                ("思源黑体", "Source Han Sans SC"), ("Noto Sans SC", "Noto Sans SC"),
                ("更纱黑体 UI", "Sarasa UI SC"), ("等线", "DengXian")]
RENDER_CHOICES = [("清晰（ClearType，推荐）", "cleartype"), ("平滑（DirectWrite）", "directwrite")]
POSITIONS = ["右下角", "右上角", "顶部居中"]
THEMES = {"跟随系统": Theme.AUTO, "浅色": Theme.LIGHT, "深色": Theme.DARK}
PRECISION = ["不修改", "开启", "关闭"]
ERR = QColor("#c42b1c")

log = logging.getLogger("scene")


def rate_label(r: int) -> str:
    return f"{r // 1000}K" if r >= 1000 else str(r)


# ============================================================
#  字体和品牌色：交给界面组件（ui_kit.py）
# ============================================================
def apply_font(family: str) -> None:
    ui_kit.set_font_families([family, "Segoe UI", "Microsoft YaHei"])
    f = QFont(family)
    f.setPixelSize(14)
    QApplication.setFont(f)


def install_brand_theme() -> None:
    """配色方案 A：主题色固定为品牌黄（不跟随 Windows 强调色），导航栏墨黑底。
    黄底上的字和图标用墨黑；浅色主题的链接用深琥珀（黄字在白底上看不清）；
    深色主题的主按钮比开关暗一档：整块亮黄在深灰底上刺眼（2026-11-21 界面审查记下）。"""
    ui_kit.set_accent(tk.BRAND, dark=tk.BRAND_DARK, ink=tk.INK, link=tk.color("accent_text", dark=False),
                      button_dark=tk.BRAND_BUTTON_DARK)
    NavigationPushButton.colors = staticmethod(lambda: {
        "text": tk.color("nav_text"), "current": QColor(tk.BRAND), "hover": QColor(255, 255, 255, 12),  # token-ok: 墨黑底上的淡白
        "selected": tk.color("nav_sel")})
    NavigationPushButton.draw_text = staticmethod(draw_text_gray)


def draw_text_gray(p: QPainter, rect: QRectF, flags, text: str) -> None:
    """灰度抗锯齿画字：先画到透明层再贴上去。GDI 的 ClearType 在墨黑底和粗体上红 / 蓝彩边很重，用户说侧栏、
    设备名「毛边很严重」（2026-12-02）；Qt 的 NoSubpixelAntialias 在 GDI 引擎下不起作用，透明层上 Qt 只能用灰度，
    字形仍是 GDI 微调，比画成路径清楚。只用在侧栏和设备名称，别的字照旧用 ClearType。"""
    r = QRectF(rect)
    box = r.toAlignedRect()
    if box.width() <= 0 or box.height() <= 0 or not text:
        return
    dev = p.device()
    dpr = dev.devicePixelRatioF() if dev is not None else 1.0
    img = QImage(int(box.width() * dpr) + 1, int(box.height() * dpr) + 1, QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.transparent)
    q = QPainter(img)
    q.setRenderHints(p.renderHints())
    q.setFont(p.font())
    q.setPen(p.pen())
    q.drawText(r.translated(-box.left(), -box.top()), int(flags), text)
    q.end()
    p.drawImage(box.topLeft(), img)


# ============================================================
#  Presto 字标（2026-12-02 用户从效果图里选的 C「斜切速度」）
# ============================================================
#  自绘图形，不依赖字体：等宽线条（线宽 2 单位）+ 45° 切角，整体前倾 12°，前面三道黄色速度线。
#  字母在 10 单位高的格子里，描边后每个字母都正好 7 宽 10 高（竖笔终点必须在 y = 0 / 10：
#  平切的线头不会往外伸，以前 P / R / T 因此矮一截，用户一眼看出高低不齐）。
_WM_GLYPHS = (
    "M1,10 V1 H4.5 L6,2.5 V4 L4.5,5.5 H1",                          # P
    "M1,10 V1 H4.5 L6,2.5 V4 L4.5,5.5 H1 M4,5.5 L6,7.5 V10",        # R
    "M7,1 H1 V9 H7 M1,5 H5.6",                                      # E
    "M7,1 H2.5 L1,2.5 V3.6 L2.4,5 H4.6 L6,6.4 V7.5 L4.5,9 H0",      # S
    "M0,1 H7 M3.5,1 V10",                                           # T
    "M2.5,1 H4.5 L6,2.5 V7.5 L4.5,9 H2.5 L1,7.5 V2.5 Z",            # O
)
_WM_SPEED = ((1.2, 6.0), (4.2, 4.2), (7.2, 2.4))  # 速度线：(中线 y, 长度)，右端对齐，越往下越短
WM_ACCENT_LIGHT = "#D9A300"  # 浅色底上的速度线（品牌黄在白底上太淡）


def _wm_parse(d: str) -> QPainterPath:
    path, x, y, sx, sy = QPainterPath(), 0.0, 0.0, 0.0, 0.0
    for cmd, args in re.findall(r"([MLHVZ])([^MLHVZ]*)", d):
        n = [float(v) for v in re.findall(r"-?[\d.]+", args)]
        if cmd == "M":
            x, y = n
            sx, sy = x, y
            path.moveTo(x, y)
        elif cmd == "L":
            x, y = n
            path.lineTo(x, y)
        elif cmd == "H":
            x = n[0]
            path.lineTo(x, y)
        elif cmd == "V":
            y = n[0]
            path.lineTo(x, y)
        else:
            path.closeSubpath()
            x, y = sx, sy
    return path


_WM_CACHE: dict = {}


def _wordmark_shapes() -> tuple[QPainterPath, QPainterPath, float]:
    """(字母轮廓, 速度线, 总宽)，单位坐标：高 10，左边对齐到 0。"""
    if not _WM_CACHE:
        st = QPainterPathStroker()
        st.setWidth(2)
        st.setCapStyle(Qt.FlatCap)
        st.setJoinStyle(Qt.MiterJoin)
        st.setMiterLimit(4)
        letters = QPainterPath()
        letters.setFillRule(Qt.WindingFill)  # 描边轮廓在拐角处自相重叠：默认的奇偶填充会在笔画里留下一排小洞
        x = 10.5  # 前面留给速度线
        for d in _WM_GLYPHS:
            outline = st.createStroke(_wm_parse(d)).translated(x, 0)
            outline.setFillRule(Qt.WindingFill)
            letters.addPath(outline.simplified())
            x += 7 + 2.4
        bars = QPainterPath()
        for y, length in _WM_SPEED:
            bars.addRect(QRectF(7.4 - length, y - 0.8, length, 1.6))
        shear = QTransform(1, 0, -math.tan(math.radians(12)), 1, 0, 0)  # 前倾：越往下越靠左
        letters, bars = shear.map(letters), shear.map(bars)
        left = min(letters.boundingRect().left(), bars.boundingRect().left())
        letters.translate(-left, 0)
        bars.translate(-left, 0)
        _WM_CACHE["v"] = (letters, bars, max(letters.boundingRect().right(), bars.boundingRect().right()))
    return _WM_CACHE["v"]


def _wm_scale(height: float, dpr: float) -> float:
    """每单位的逻辑像素：对齐到半个物理像素，线宽（2 单位）就是整数物理像素，横笔边缘不发虚。"""
    unit = max(0.5, math.floor(height * dpr / 10 * 2 + 0.5) / 2)
    return unit / dpr


def wordmark_width(height: float, dpr: float = 1.0) -> float:
    return _wordmark_shapes()[2] * _wm_scale(height, dpr)


def paint_wordmark(p: QPainter, x: float, center_y: float, height: float, color: QColor, accent: QColor,
                   halo: QColor | None = None) -> float:
    """在 (x, 垂直居中 center_y) 画字标，返回画出的宽度。都是填充图形：灰度抗锯齿，没有 ClearType 彩边。"""
    letters, bars, width = _wordmark_shapes()
    dev = p.device()
    dpr = dev.devicePixelRatioF() if dev is not None else 1.0
    s = _wm_scale(height, dpr)
    top = round((center_y - 5 * s) * dpr) / dpr
    left = round(x * dpr) / dpr
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(left, top)
    p.scale(s, s)
    p.setPen(Qt.NoPen)
    if halo is not None:  # 清透玻璃上：和 _Halo 一样沿轮廓叠几层淡柔光
        for w, share in ((5.0, 0.22), (3.4, 0.32), (2.0, 0.5)):
            c = QColor(halo)
            c.setAlpha(int(c.alpha() * share))
            pen = QPen(c, w / s)
            pen.setJoinStyle(Qt.RoundJoin)
            p.strokePath(letters, pen)
    p.fillPath(bars, accent)
    p.fillPath(letters, color)
    p.restore()
    return width * s


class Wordmark(QWidget):
    """提示卡顶行的字标（替换原来的「Presto」文字标签）。颜色跟样式表的 color 走（和旁边的时间一致），
    halo 接口和 _Halo 标签相同，提示卡改配色 / 材质时照常设置。"""
    HEIGHT = 9

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.halo: QColor | None = None
        self.setAccessibleName(APP_NAME)
        self.setToolTip(APP_NAME)

    def sizeHint(self) -> QSize:
        return QSize(math.ceil(wordmark_width(self.HEIGHT, self.devicePixelRatioF())) + 2, 16)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, e) -> None:
        self.ensurePolished()
        p = QPainter(self)
        color = self.palette().color(self.foregroundRole())
        accent = QColor(tk.BRAND) if isDarkTheme() else QColor(WM_ACCENT_LIGHT)
        paint_wordmark(p, 1, self.height() / 2, self.HEIGHT, color, accent, self.halo)


def read_system_motion_enabled() -> bool | None:
    """只读取 Windows 动画偏好；失败不覆盖最后一次已知状态。"""
    if not IS_WIN:
        return None
    try:
        import ctypes
        enabled = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return bool(enabled.value)
    except (OSError, AttributeError):
        pass
    return None


def sync_system_motion() -> None:
    app = QApplication.instance()
    if app is None:
        return
    enabled = read_system_motion_enabled()
    if enabled is None:
        if app.property("reduceMotion") is None:
            app.setProperty("reduceMotion", True)
        return
    app.setProperty("reduceMotion", not enabled)
    if not enabled:
        for widget in QApplication.allWidgets():
            if isinstance(widget, (Toast, RateLadder)):
                widget.finish_motion()


class SystemAppearanceWatcher(QAbstractNativeEventFilter):
    """监听偏好通知，不修改系统设置，也不介入 Raw Input。"""
    def nativeEventFilter(self, event_type, message):
        if IS_WIN:
            import ctypes
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x001A:  # WM_SETTINGCHANGE
                QTimer.singleShot(0, sync_system_motion)
        return False, 0


def install_system_appearance_watcher(app) -> None:
    if not hasattr(app, "_mss_appearance_watcher"):
        app._mss_appearance_watcher = SystemAppearanceWatcher()
        app.installNativeEventFilter(app._mss_appearance_watcher)
    sync_system_motion()


# ============================================================
#  图标（运行时绘制，不需要额外图片文件）
# ============================================================
#  像素风：黄底黑色字母 P（Presto），16×16 像素格，粗黑描边，托盘里一眼能找到。
_ICON_PALETTE = {"K": "#10131c", "F": "#ffc21a", "H": "#ffe07a", "S": "#cc9200"}


def _icon_grid() -> list[str]:
    g = [["."] * 16 for _ in range(16)]

    def rect(x, y, w, h, c):
        for j in range(y, y + h):
            for i in range(x, x + w):
                if 0 <= i < 16 and 0 <= j < 16:
                    g[j][i] = c
    # 方块底：阶梯圆角 + 黑描边，上边 / 左边亮、下边 / 右边暗
    rect(2, 0, 12, 1, "K"); rect(2, 15, 12, 1, "K")
    for x, y in ((1, 1), (14, 1), (1, 14), (14, 14)):
        rect(x, y, 1, 1, "K")
    rect(0, 2, 1, 12, "K"); rect(15, 2, 1, 12, "K")
    rect(2, 1, 12, 1, "F"); rect(2, 14, 12, 1, "F"); rect(1, 2, 14, 12, "F")
    rect(2, 1, 12, 1, "H"); rect(1, 2, 1, 5, "H")
    rect(2, 14, 12, 1, "S"); rect(14, 9, 1, 5, "S")

    def letter(dx, dy, c):
        rect(4 + dx, 3 + dy, 7, 2, c); rect(9 + dx, 4 + dy, 3, 4, c)
        rect(4 + dx, 7 + dy, 7, 2, c); rect(4 + dx, 3 + dy, 3, 10, c)
    letter(1, 1, "S")     # 一格阴影
    letter(0, 0, "K")
    g[3][10] = g[8][10] = "F"  # P 的右侧两个角削圆
    return ["".join(r) for r in g]


ICON_GRID = _icon_grid()


def _icon_pixmap(scale: int, paused: bool) -> QPixmap:
    pm = QPixmap(16 * scale, 16 * scale)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    colors = {}
    for k, hexc in _ICON_PALETTE.items():
        c = QColor(hexc)
        if paused:  # 暂停：按亮度换成灰色，图案不变
            v = round((0.3 * c.red() + 0.59 * c.green() + 0.11 * c.blue()) * 0.75 + 40)
            c = QColor(v, v, v)
        colors[k] = c
    for j, row in enumerate(ICON_GRID):
        for i, ch in enumerate(row):
            if ch in colors:
                p.fillRect(i * scale, j * scale, scale, scale, colors[ch])
    p.end()
    return pm


def icon_pixmap(size: int, paused: bool = False) -> QPixmap:
    """size 是 16 的整数倍时逐像素放大（最清楚）；其他尺寸先画到大一档的整数倍再平滑缩小。"""
    scale = max(1, -(-size // 16))
    pm = _icon_pixmap(scale, paused)
    if pm.width() != size:
        pm = pm.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return pm


def make_icon(color: QColor = None, size: int = 64, paused: bool = False) -> QIcon:
    """程序图标（窗口 / 托盘 / 提示）。color 参数留着兼容旧调用，像素图标配色固定。"""
    ic = QIcon()
    for s in sorted({16, 20, 24, 32, 40, 48, 64, 128, 256, size}):
        ic.addPixmap(icon_pixmap(s, paused))
    return ic


# ============================================================
#  后台控制器：负责监控线程，所有回调转成 Qt 信号（自动排队到 UI 线程）
# ============================================================
class LogBridge(logging.Handler):
    def __init__(self, sig) -> None:
        super().__init__()
        self.sig = sig
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record) -> None:
        self.sig.emit(self.format(record), record.levelno)


def demo_battery_history(rt, hrt, now: float) -> None:
    """演示模式的续航数据（不是真实读数）：东京限定这一轮 + 4 次充电记录，粉色充电中，耳机这一轮 + 5 次换电池。"""
    H, D = 3600, 86400
    day = lambda i: time.strftime("%Y-%m-%d", time.localtime(now - i * D))  # noqa: E731
    rt.state["uid-a1b2c3"] = {"start": now - (D + 9 * H), "start_pct": 100, "pct": 76, "low": 76, "seen": now,
                              "used": 9 * H + 30 * 60, "drop": 24, "exact": True, "why": "charge",
                              "rate_s": {"8000": 8 * H, "1000": 1.5 * H}}
    rt.history["uid-a1b2c3"] = [
        {"start": now - 20 * D, "end": now - 16 * D, "start_pct": 100, "end_pct": 5, "used": 47 * H, "drop": 95,
         "why": "charge", "end_why": "charge", "exact": True, "rate": 1000},
        {"start": now - 16 * D, "end": now - 13 * D, "start_pct": 100, "end_pct": 12, "used": 44 * H, "drop": 88,
         "why": "charge", "end_why": "charge", "exact": True, "rate": 0},
        {"start": now - 13 * D, "end": now - 9 * D, "start_pct": 100, "end_pct": 9, "used": 52 * H, "drop": 91,
         "why": "charge", "end_why": "charge", "exact": True, "rate": 1000},
        {"start": now - 9 * D, "end": now - 6 * D, "start_pct": 100, "end_pct": 6, "used": 31 * H, "drop": 94,
         "why": "charge", "end_why": "charge", "exact": True, "rate": 8000}]
    rt.rates["uid-a1b2c3"] = {"8000": [68 * H, 211], "4000": [12 * H, 24], "1000": [95 * H, 114]}
    tokyo = [3.2, 4.1, 2.5, 5.6, 6.0, 1.2, 0, 3.8, 4.4, 5.1, 2.9, 6.3, 4.0, 3.5]
    pink = [0.5, 0, 1.2, 0, 0.8, 2.5, 3.0, 0, 0, 0.6, 0, 0, 0.4, 0]
    hs = [2.8, 3.5, 2.0, 4.8, 5.2, 0.5, 0, 3.0, 4.1, 4.6, 2.2, 5.5, 3.6, 2.9]
    for key, hours, target in (("uid-a1b2c3", tokyo, rt), ("uid-d4e5f6", pink, rt), ("headset", hs, hrt)):
        target.daily[key] = {day(i): h * H for i, h in enumerate(reversed(hours * 2)) if h}  # 30 天：两周重复一遍
    rt.state["uid-d4e5f6"] = {"charging": True, "seen": now, "pct": 41}
    rt.history["uid-d4e5f6"] = [
        {"start": now - 30 * D, "end": now - 16 * D, "start_pct": 100, "end_pct": 4, "used": 56 * H, "drop": 96,
         "why": "charge", "end_why": "charge", "exact": True, "rate": 1000},
        {"start": now - 16 * D, "end": now - 2 * D, "start_pct": 100, "end_pct": 31, "used": 40 * H, "drop": 69,
         "why": "charge", "end_why": "charge", "exact": True, "rate": 1000}]
    rt.rates["uid-d4e5f6"] = {"1000": [96 * H, 165]}
    hrt.state["headset"] = {"start": now - 26 * H, "start_pct": 100, "pct": 75, "low": 75, "seen": now,
                            "used": 5 * H + 10 * 60, "drop": 25, "exact": True, "why": "jump"}
    hrt.history["headset"] = [
        {"start": now - (25 - 5 * i) * D, "end": now - (20 - 5 * i) * D, "start_pct": 100, "end_pct": 12,
         "used": (18 + i % 3) * H, "drop": 88, "why": "jump", "end_why": "jump", "exact": True} for i in range(5)]


class Controller(QObject):
    switched = Signal(object, str, list)     # scene, exe, results
    retried = Signal(object, list)           # scene, results：补上了之前没设上的项（设备后来才开机等）
    ime_switched = Signal(str, str)          # exe, 输入法（zh / en / us）：同一场景里换窗口时切了输入法
    foreground = Signal(str)
    running_changed = Signal(bool)
    manual_changed = Signal()                # 手动改了设备（切到这套 / 托盘切降噪…）或切场景后清掉
    _manual_req = Signal(str, object)        # 后台线程切完：回界面线程记「手动」
    mouse_info = Signal(object)             # dict（read_info 的结果，或 {"error": ...}）
    headset_info = Signal(object)           # dict（arctis_nova.read_status 的结果，或 {"error": ...}）
    keyboard_info = Signal(object)          # dict（babao60he.read_profiles 的结果，或 {"error": ...}）
    rakka_info = Signal(object)             # dict（rakka60atlas.read_profiles 的结果，或 {"error": ...}）
    other_devices = Signal(object)          # dict：{"groups": drivers.scan() 的结果（含只读读数）} 或 {"error": ...}
    gamepad_info = Signal(object)           # dict：{"pads": gamepad.pads() 的结果} 或 {"error": ...}
    log_line = Signal(str, int)

    def __init__(self, raw: dict, demo: bool) -> None:
        super().__init__()
        self.raw, self.demo = raw, demo
        self.monitor: core.Monitor | None = None
        self.applier: core.Applier | None = None
        self.pinned_name: str | None = None
        self.last_exe = ""
        self.current_scene = None
        self.current_rate: int | None = None
        self._reading = False
        self._hs_busy = False
        self._hs_pending: str | None = None   # 读耳机期间又要切降噪（快捷键连按）：读完再切，不丢
        self._demo_kb: dict[str, int] = {}     # 演示模式：「切到这套」后读回的当前配置
        # 手动改过、还没被场景盖回去的项：场景字段 → 手动设的值。切场景 / 暂停时清掉（那时按场景设置重新应用）
        self.manual: dict[str, object] = {}
        self._demo_noise = "anc"
        self.titles: dict[str, str] = {}      # 进程名 → 最近一次的窗口标题（给程序建场景时取名字）
        # 鼠标 / 耳机续航计时（只读电量推算）：演示模式不读写文件，给一份演示数据
        hs_rules = {"jump": mouse_runtime.HEADSET_JUMP, "min_drop": mouse_runtime.HEADSET_MIN_DROP,
                    "active_only": True}  # 耳机只算开着的时间（关机不耗电）
        pad_rules = {"jump": mouse_runtime.PAD_JUMP, "min_drop": mouse_runtime.PAD_MIN_DROP, "active_only": True}
        if demo:
            self.runtime = mouse_runtime.BatteryRuntime(None)
            self.headset_runtime = mouse_runtime.BatteryRuntime(None, **hs_rules)
            self.pad_runtime = mouse_runtime.BatteryRuntime(None, **pad_rules)
            demo_battery_history(self.runtime, self.headset_runtime, time.time())
        else:
            self.runtime = mouse_runtime.BatteryRuntime(DATA_DIR / "mouse_runtime.json")
            self.headset_runtime = mouse_runtime.BatteryRuntime(DATA_DIR / "headset_runtime.json", **hs_rules)
            self.pad_runtime = mouse_runtime.BatteryRuntime(DATA_DIR / "gamepad_runtime.json", **pad_rules)
        log.addHandler(LogBridge(self.log_line))
        log.setLevel(logging.INFO)
        self.switched.connect(self._remember)
        self._manual_req.connect(self.mark_manual)
        self.switched.connect(lambda *a: self.clear_manual())
        self.running_changed.connect(lambda *a: self.clear_manual())
        self.retried.connect(lambda sc, res: self._remember(sc, "", res))

    @property
    def running(self) -> bool:
        return self.monitor is not None

    def mark_manual(self, key: str, value) -> None:
        """手动改了一项（不是场景切的）：告诉 Applier（切场景前不写回去），概览标「手动」。"""
        if self.applier is not None:
            self.applier.note_manual(key, value)
        if self.running:
            self.manual[key] = value
            self.manual_changed.emit()

    def clear_manual(self) -> None:
        held = self.applier.held if self.applier is not None else {}  # 同一场景重新应用：手动值还在，标记也留着
        keep = {k: v for k, v in self.manual.items() if k in held}
        if keep != self.manual:
            self.manual = keep
            self.manual_changed.emit()

    def _remember(self, scene, exe, results) -> None:
        self.current_scene = scene
        for r in results:
            if r["key"] == "polling_rate" and r["ok"]:
                self.current_rate = r["new"]

    def start(self) -> None:
        if self.monitor:
            return
        cfg = core.parse_config(self.raw)
        self.applier = core.Applier(cfg, dry_run=self.demo)
        self.applier.polling_cap = self.polling_cap
        self.monitor = core.Monitor(
            cfg, self.applier, foreground_fn=self._demo_fg() if self.demo else None,
            on_switch=lambda sc, exe, title, res: self.switched.emit(sc, exe, res),
            on_foreground=self._on_fg, on_retry=lambda sc, res: self.retried.emit(sc, res),
            on_ime=lambda exe, r: self.ime_switched.emit(exe, r["new"]))
        self._apply_pin(cfg)
        self.monitor.start()
        log.info("开始监控%s", "（演示模式，不修改任何设置）" if self.demo else "")
        self.running_changed.emit(True)

    def stop(self) -> None:
        if not self.monitor:
            return
        self.monitor.stop()
        self.monitor.join(3)
        self.monitor = None
        try:
            self.applier.restore()
        except Exception as e:  # noqa: BLE001
            log.error("恢复设置失败: %s", e)
        self.applier = None
        self.current_scene = None
        log.info("已暂停监控，轮询率已恢复为默认场景")
        self.running_changed.emit(False)

    def toggle(self) -> None:
        self.stop() if self.running else self.start()

    polling_cap: int | None = None   # 鼠标低电量时的轮询率上限（界面设置，默认不用）
    quiet_switch = False             # 下一次切换是封顶 / 取消封顶引起的：不弹「已切换」（低电量提示自己说明）

    def set_polling_cap(self, rate: int | None, quiet: bool = False) -> None:
        """设上 / 取消低电量轮询率上限；监控中马上按当前场景重新应用。"""
        if rate == self.polling_cap:
            return
        self.polling_cap = rate
        log.info("鼠标低电量：轮询率临时封顶 %d Hz", rate) if rate else log.info("取消低电量轮询率封顶")
        if self.applier is not None:
            self.applier.polling_cap = rate
            self.quiet_switch = quiet
            self.monitor.reapply()

    def hotplug(self) -> None:
        """插拔了设备：监控线程补读原始状态、给刚插上的设备补应用当前场景。"""
        if self.monitor:
            self.monitor.hotplug()

    mic_applied = Signal(object)  # 暂停时直接写全局麦克风设置的结果

    def apply_mic_now(self, values: dict) -> None:
        """监控暂停时，全局麦克风设置改了也立即写进麦克风（监控中由场景切换负责）。"""
        if self.demo or not values:
            return

        def work():
            try:
                res = core.apply_mic_settings(values)
            except Exception as e:  # noqa: BLE001
                res = [{"key": "", "ok": False, "error": str(e)}]
            try:
                self.mic_applied.emit(res)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="mic-global").start()

    def reload(self, raw: dict) -> None:
        self.raw = raw
        if self.monitor:
            cfg = core.parse_config(raw)
            self.applier.capture_baseline(cfg)  # 新用到的设备项：先记下现在的状态，离开场景才能恢复
            self.monitor.cfg = self.applier.cfg = cfg
            self._apply_pin(cfg)
            self.monitor.reapply()

    def pin(self, name: str | None) -> None:
        self.pinned_name = name
        if self.monitor:
            self._apply_pin(self.monitor.cfg)
        log.info("已固定到场景【%s】", name) if name else log.info("恢复按前台程序自动切换")

    def _apply_pin(self, cfg) -> None:
        scene = None
        if self.pinned_name:
            scene = next((s for s in [cfg.default, *cfg.scenes] if s.name == self.pinned_name), None)
            if scene is None:
                self.pinned_name = None
        if scene is not None or self.monitor.pinned is not None:
            self.monitor.pin(scene)

    def _on_fg(self, exe: str, title: str) -> None:
        self.last_exe = exe
        if exe and title and title.strip():
            self.titles[exe] = title.strip()
        self.foreground.emit(exe)

    def read_mouse(self) -> None:
        """后台读取鼠标信息（型号、电量、固件、轮询率），结果通过 mouse_info 信号返回。全部只读。"""
        if self._reading:
            return
        self._reading = True

        def work():
            try:
                if self.demo or not IS_WIN:
                    time.sleep(0.4)
                    base = {"model": "X2 CrazyLight", "model_guess": False, "wired": False, "online": True,
                            "connection": "无线（8K 接收器，最高 8000 Hz）", "firmware": "2.18",
                            "polling_rate": self.current_rate or 1000}
                    devices = [{**base, "key": "5406-demo-a", "uid": "a1b2c3",
                                "battery": {"percent": 76, "charging": False, "mv": 3912}},
                               {**base, "key": "5406-demo-b", "uid": "d4e5f6", "model": "X2 CrazyLight Mini",
                                "battery": {"percent": 41, "charging": True, "mv": 3700}}]
                    info = {"devices": devices, "demo": True}
                else:
                    import pulsar_x2cl
                    import razer_hid
                    import rog_mouse
                    devices, errors = [], []
                    try:
                        devices += [{"brand": "Pulsar", **d} for d in pulsar_x2cl.read_all_info()]
                    except pulsar_x2cl.PulsarError as e:
                        errors.append(str(e))
                    try:
                        devices += rog_mouse.read_all_omni()  # 华硕 Omni 接收器（龙鳞 ACE mini）
                    except Exception as e:  # noqa: BLE001
                        log.warning("读取 ROG 鼠标失败：%s", e)
                    try:
                        devices += razer_hid.read_all_native()  # 正式支持的雷蛇（Basilisk Mobile）
                    except Exception as e:  # noqa: BLE001
                        log.warning("读取雷蛇鼠标失败：%s", e)
                    if not devices:
                        raise RuntimeError(errors[0] if errors and "未找到" not in errors[0] else
                                           "未找到鼠标（Pulsar、龙鳞、雷蛇 Basilisk Mobile）")
                    info = {"devices": devices}
                rates = [d["polling_rate"] for d in info["devices"] if d.get("polling_rate")]
                if rates:
                    self.current_rate = rates[0]
            except Exception as e:  # noqa: BLE001
                info = {"error": str(e)}
            finally:
                self._reading = False
            info["time"] = time.strftime("%H:%M")
            self.mouse_info.emit(info)
        threading.Thread(target=work, daemon=True).start()

    def read_headset(self, set_mode: str | None = None) -> None:
        """后台读取耳机状态；set_mode 不为空时先设置降噪模式再读取。"""
        if self._hs_busy:
            if set_mode:
                self._hs_pending = set_mode
            return
        self._hs_busy = True

        def work():
            info: dict
            try:
                if self.demo or not IS_WIN:
                    time.sleep(0.4)
                    if set_mode:
                        self._demo_noise = set_mode
                    info = {"connected": True, "battery": 75, "spare_battery": 100, "charging": False,
                            "noise_mode": self._demo_noise, "model": "Arctis Nova Pro Wireless", "demo": True}
                else:
                    import arctis_nova
                    if set_mode:
                        arctis_nova.set_noise_mode(set_mode)
                    info = arctis_nova.read_status()
            except Exception as e:  # noqa: BLE001
                info = {"error": str(e), "from_set": bool(set_mode)}
            finally:
                self._hs_busy = False
            try:  # Sonar 是 GG 里的软件功能，和耳机连没连无关
                if self.demo or not IS_WIN:
                    info["sonar"] = {"game": "Call of Duty: Modern Warfare 3", "chatRender": "Custom",
                                     "media": "Movie: Immersion", "aux": "Custom", "chatCapture": "Deep Voice"}
                else:
                    import sonar
                    info["sonar"] = {v: c["name"] for v, c in sonar.selected().items()}
            except Exception as e:  # noqa: BLE001
                info["sonar_error"] = str(e)
            info["time"] = time.strftime("%H:%M")
            try:
                self.headset_info.emit(info)
            except RuntimeError:  # 读取还没回来程序就退出了
                return
            pending, self._hs_pending = self._hs_pending, None
            if pending and pending != info.get("noise_mode"):
                self.read_headset(set_mode=pending)
        threading.Thread(target=work, daemon=True).start()

    def read_keyboard(self) -> None:
        """后台读取八宝 60 HE 的当前板载配置、4 套配置名称、回报率（只读）。"""
        self._read_kb("babao60he", self.keyboard_info,
                      {"current": 3, "names": ["日常打字", "瓦", "GO", "Game"], "polling_rate": 8000})

    def read_rakka(self) -> None:
        """后台读取 Rakka 60 Atlas 的当前板载配置、6 套配置名称（只读）。"""
        self._read_kb("rakka60atlas", self.rakka_info,
                      {"current": 2, "names": ["打字", "瓦GO", "FPS", "普通", "默认", "默认"]})

    DEMO_PADS = [{"key": "demo-pad", "vid": 0x045E, "pid": 0x028E, "product": "Controller (Flydigi VADER4)",
                  "xinput": True, "brand": "飞智", "brand_key": "flydigi", "name": "八爪鱼 4", "model_en": "Vader 4",
                  "mode": "Xbox 360 模式", "online": True, "slot": 0, "level": None, "wired_report": True,
                  "fd_state": "ok", "fd": {"name": "VADER 4 PRO", "code": "f4", "uid": "demo", "connected": True,
                                           "battery": 4, "connect": 2, "firmware": "6.9.3.3", "current": 1,
                                           "keys": [240, 241, 14, 15, 4, 5, 7, 8, 0, 1, 2, 3, 12, 10, 13, 11,
                                                    16, 17, 6, 9, 27, 24, 18, 19, 20, 21],
                                           "configs": [{"id": 0, "title": "默认", "active": False},
                                                       {"id": 1, "title": "FPS", "active": True},
                                                       {"id": 2, "title": "赛车", "active": False},
                                                       {"id": 3, "title": "动作", "active": False}]}}]

    def _read_flydigi(self) -> dict:
        """经飞智空间站的后台服务读飞智手柄的电量 / 板载配置（只读；服务忙 / 没装时给原因）。
        手柄测试开着原始数据时管道被自己占着：沿用上次读到的。"""
        import flydigi
        last = getattr(self, "_fd_last", None)
        if flydigi.RAW_ACTIVE and last is not None:
            return last
        try:
            self._fd_last = {"state": "ok", "list": flydigi.read_all()}
            return self._fd_last
        except flydigi.ServiceBusy:
            return {"state": "busy"}
        except flydigi.ServiceMissing:
            return {"state": "missing"}
        except flydigi.FlydigiError as e:
            return {"state": "error", "reason": e.reason}
        except Exception as e:  # noqa: BLE001
            log.warning("读飞智手柄失败: %s", e)
            return {"state": "error", "reason": str(e)}

    def read_gamepads(self) -> None:
        """后台找手柄：只查 HID 属性 + XInput 状态，不和手柄通信。"""
        if getattr(self, "_busy_pad", False):
            return
        self._busy_pad = True

        def work():
            try:
                if self.demo or not IS_WIN:
                    info = {"pads": [dict(p) for p in self.DEMO_PADS], "demo": True}
                else:
                    import drivers
                    import gamepad
                    pads = gamepad.pads(drivers.scan())
                    fd = self._read_flydigi() if any(p.get("brand_key") == "flydigi" for p in pads) else None
                    info = {"pads": gamepad.merge_flydigi(pads, fd)}
            except Exception as e:  # noqa: BLE001
                info = {"error": str(e)}
            finally:
                self._busy_pad = False
            info["time"] = time.strftime("%H:%M")
            try:
                self.gamepad_info.emit(info)
            except RuntimeError:  # 还没回来程序就退出了
                pass
        threading.Thread(target=work, daemon=True).start()

    DEMO_OTHER = [
        {"key": "demo-logi", "vid": 0x046D, "pid": 0xC547, "brand": "罗技 Logitech", "product": "USB Receiver",
         "category": "mouse", "status": "readonly", "driver": "logitech_hidpp", "driver_label": "罗技 HID++",
         "collections": [], "details": {"receiver": True, "devices": [
             {"index": 1, "name": "PRO X SUPERLIGHT 2", "protocol": "4.2", "battery": {"percent": 72, "charging": False},
              "polling_rate": 2000, "rates": [125, 250, 500, 1000, 2000]},
             {"index": 2, "offline": True}]}},
        {"key": "demo-razer", "vid": 0x1532, "pid": 0x00C0, "brand": "雷蛇 Razer", "product": "Razer Viper V3 Pro",
         "category": "mouse", "status": "readonly", "driver": "razer", "driver_label": "雷蛇",
         "collections": [], "details": {"firmware": "1.03", "battery": {"percent": 45, "charging": True},
                                        "polling_rate": 1000}},
        {"key": "demo-mv7", "vid": 0x14ED, "pid": 0x1019, "brand": "舒尔 Shure", "product": "Shure MV7+",
         "category": "audio", "status": "partial", "driver": "shure_mv7", "driver_label": "Shure MV7+",
         "collections": [], "details": {"present": True, "name": "MV7+", "firmware": "1.6.0.1", "gain": 1450,
                                        "auto_level": 0, "mute": 0, "monitor_mix": 85, "playback": 100,
                                        "high_pass": 1, "limiter": 1, "compressor": 2, "denoiser": 1, "popper": 1,
                                        "tone": 30, "reverb_output": 0, "reverb_type": 0, "reverb_intensity": 100,
                                        "reverb_monitor": 1, "errors": {}}},
        {"key": "demo-vxe", "vid": 0x3554, "pid": 0xF58A, "brand": "VXE", "product": "VXE R1 Pro",
         "category": "mouse", "status": "unsupported", "driver": "", "driver_label": "", "collections": []},
        {"key": "demo-aura", "vid": 0x0B05, "pid": 0x1AA6, "brand": "华硕 ASUS", "product": "AURA LED Controller",
         "category": "other", "status": "unsupported", "driver": "", "driver_label": "", "collections": []},
    ]

    def scan_devices(self) -> None:
        """后台列出其他 HID 外设（只查属性）；有只读驱动的再读一次电量 / 轮询率（只发读取命令）。"""
        if getattr(self, "_busy_scan", False):
            return
        self._busy_scan = True

        def work():
            try:
                if self.demo or not IS_WIN:
                    time.sleep(0.2)
                    info = {"groups": [dict(g) for g in self.DEMO_OTHER], "demo": True}
                else:
                    import drivers
                    groups = drivers.scan()
                    for g in groups:
                        if g["status"] in ("partial", "readonly"):
                            try:
                                g["details"] = drivers.read_details(g)
                            except Exception as e:  # noqa: BLE001  设备休眠 / 协议不匹配：只显示认出来了
                                g["details"] = {"error": str(e)}
                    info = {"groups": groups}
            except Exception as e:  # noqa: BLE001
                info = {"error": str(e)}
            finally:
                self._busy_scan = False
            info["time"] = time.strftime("%H:%M")
            try:
                self.other_devices.emit(info)
            except RuntimeError:  # 扫描还没回来程序就退出了
                pass
        threading.Thread(target=work, daemon=True).start()

    KB_MODULES = {"keyboard_profile": "babao60he", "rakka_profile": "rakka60atlas"}

    def switch_kb_profile(self, key: str, n: int) -> None:
        """设备页「切到这套」：马上把键盘切到第 n 套（1 起，和场景切换发的是同一条已验证命令），再读回。
        记进 Applier.current：之后切场景时按键盘实际的配置比较。"""
        module = self.KB_MODULES[key]
        reader = self.read_keyboard if key == "keyboard_profile" else self.read_rakka

        def work():
            try:
                if self.demo or not IS_WIN:
                    time.sleep(0.2)
                    self._demo_kb[module] = n - 1
                else:
                    importlib.import_module(module).set_profile(n - 1)
                    log.info("手动切换 %s -> 配置 %d", module, n)
                self._manual_req.emit(key, n)  # 回到界面线程记
            except RuntimeError:  # 切完程序已经退出
                return
            except Exception as e:  # noqa: BLE001  切不了：读回来的就是实际状态
                log.warning("手动切换 %s 失败: %s", module, e)
            try:
                reader()
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="kb-switch").start()

    def _read_kb(self, module: str, signal, demo_info: dict) -> None:
        busy = "_busy_" + module
        if getattr(self, busy, False):
            return
        setattr(self, busy, True)

        def work():
            try:
                if self.demo or not IS_WIN:
                    time.sleep(0.3)
                    info = dict(demo_info, demo=True)
                    if module in self._demo_kb:
                        info["current"] = self._demo_kb[module]
                else:
                    info = importlib.import_module(module).read_profiles()
            except Exception as e:  # noqa: BLE001
                info = {"error": str(e)}
            finally:
                setattr(self, busy, False)
            info["time"] = time.strftime("%H:%M")
            signal.emit(info)
        threading.Thread(target=work, daemon=True).start()

    def set_headset_mode(self, mode: str) -> None:
        self.mark_manual("noise_mode", mode)  # 让下次场景切换知道当前实际模式
        self.read_headset(set_mode=mode)

    @staticmethod
    def _demo_fg():
        seq = ["explorer.exe"] * 6 + ["cs2.exe"] * 12 + ["code.exe"] * 10 + ["vlc.exe"] * 10
        i = {"n": 0}

        def fg():
            exe = seq[i["n"] % len(seq)]
            i["n"] += 1
            return exe, "", 1
        return fg


# ============================================================
#  托盘菜单：原生 QMenu（系统负责定位、子菜单、点外部关闭）+ Win11 风格样式
#  不自己画菜单窗口：透明窗口 + 自绘阴影的文字会发虚，托盘上定位也不准
# ============================================================
def menu_qss(dark: bool, win11: bool) -> str:
    bg, fg, sub = ("#2c2c2c", "#ffffff", "#9a9a9a") if dark else ("#f9f9f9", "#1a1a1a", "#8a8a8a")
    hover = "rgba(255,255,255,0.08)" if dark else "rgba(0,0,0,0.055)"
    line = "#3d3d3d" if dark else "#e5e5e5"
    border = "border:none;" if win11 else f"border:1px solid {line};"  # Win11 由系统画边框
    return f"""
    QMenu {{ background:{bg}; color:{fg}; {border} padding:4px; font-size:{tk.F_BODY}px; }}
    QMenu::item {{ padding:7px 32px 7px 10px; margin:1px 0; border-radius:4px; background:transparent; }}
    QMenu::item:selected {{ background:{hover}; }}
    QMenu::item:disabled {{ color:{sub}; }}
    QMenu::icon {{ padding-left:10px; }}
    QMenu::separator {{ height:1px; background:{line}; margin:4px 2px; }}
    QMenu::indicator {{ width:16px; height:16px; padding-left:8px; }}
    QMenu::right-arrow {{ width:12px; height:12px; padding-right:8px; }}
    """


class TrayMenu(QMenu):
    def __init__(self, title: str = "", parent=None) -> None:
        super().__init__(title, parent)
        self._icons: dict[QAction, object] = {}
        self.aboutToShow.connect(self._restyle)
        # 构造时只设样式，不碰 winId：有父控件的菜单在第一次显示前就建原生句柄，Qt 会把父控件下的兄弟控件全变成原生窗口，
        # 之后再打开遮罩对话框（PickProcessDialog 等）会被当成原生模态子窗口，整个主窗口被禁用、点什么都没反应。
        self._restyle(native=False)

    def add(self, icon, text: str, slot=None) -> QAction:
        a = QAction(text, self)
        if icon is not None:
            self._icons[a] = icon
        if slot is not None:
            a.triggered.connect(slot)
        self.addAction(a)
        return a

    def set_icon(self, action: QAction, icon) -> None:
        self._icons[action] = icon
        action.setIcon(icon.icon(Theme.DARK if isDarkTheme() else Theme.LIGHT))

    def add_submenu(self, icon, menu: "TrayMenu") -> None:
        a = self.addMenu(menu)
        self._icons[a] = icon

    def _restyle(self, native: bool = True) -> None:
        dark = isDarkTheme()
        self.setStyleSheet(menu_qss(dark, Toast.WIN11))
        for a, ic in self._icons.items():
            a.setIcon(ic.icon(Theme.DARK if dark else Theme.LIGHT))
        if native and Toast.WIN11:
            win11_round(int(self.winId()), "#3d3d3d" if dark else "#e5e5e5", small=True)


class _MouseGlyph(FluentIconBase):
    """鼠标图标（Fluent 图标集里没有）：线条粗细和其他图标一样；按主题出黑 / 白，不可点时跟着变灰。"""

    def draw(self, painter: QPainter, rect: QRectF, color: QColor) -> None:
        k, c = min(rect.width(), rect.height()) / 16, rect.center()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(c.x(), c.y())
        painter.scale(k, k)
        painter.setPen(QPen(color, max(1.0, 1 / k)))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(-4, -6.5, 8, 13), 4, 4)
        painter.drawLine(QPointF(0, -4), QPointF(0, -1.5))
        painter.restore()


MouseGlyph = _MouseGlyph()


class NativeDropDownButton(TransparentDropDownPushButton):
    """带下拉箭头的透明按钮，菜单用原生 TrayMenu（文字清晰）；菜单每次点开时现建（内容随时会变）。"""

    build_menu = None  # 返回菜单的函数

    def _showMenu(self) -> None:
        if self.build_menu is not None:
            self.build_menu().exec(self.mapToGlobal(QPoint(0, self.height() + 2)))


# ============================================================
#  全局快捷键（RegisterHotKey，线程级：窗口隐藏 / 打全屏游戏时也有效）
# ============================================================
#  (动作, 设置页标题, 默认组合键)。默认组合键都带 Ctrl+Alt：游戏里几乎不用，和打字也不冲突
HOTKEY_ACTIONS = (("toggle", "暂停 / 恢复自动切换", "Ctrl+Alt+P"),
                  ("pin", "固定当前场景 / 恢复自动", "Ctrl+Alt+L"),
                  ("noise", "耳机降噪换下一档", "Ctrl+Alt+N"))
HOTKEY_DEFAULTS = {a: k for a, _, k in HOTKEY_ACTIONS}
_HK_MODS = {"Ctrl": 0x0002, "Alt": 0x0001, "Shift": 0x0004, "Win": 0x0008}
_HK_KEYS = {**{chr(c): c for c in range(0x41, 0x5B)}, **{str(d): 0x30 + d for d in range(10)},
            **{f"F{n}": 0x6F + n for n in range(1, 13)},
            "Home": 0x24, "End": 0x23, "Insert": 0x2D, "PgUp": 0x21, "PgDown": 0x22, "Pause": 0x13}
_HK_VK_NAMES = {v: k for k, v in _HK_KEYS.items()}


def parse_hotkey(text) -> tuple[int, int] | None:
    """「Ctrl+Alt+P」→ (RegisterHotKey 的修饰键, 虚拟键码)。必须带 Ctrl 或 Alt（只带 Shift 会妨碍打字）。"""
    parts = [p.strip() for p in str(text or "").split("+") if p.strip()]
    if len(parts) < 2 or parts[-1] not in _HK_KEYS:
        return None
    mods = 0
    for p in parts[:-1]:
        if p not in _HK_MODS:
            return None
        mods |= _HK_MODS[p]
    return (mods, _HK_KEYS[parts[-1]]) if mods & 0x3 else None


def hotkey_text(text) -> str:
    """显示用：「Ctrl + Alt + P」；没设置时「未设置」。"""
    parts = [p.strip() for p in str(text or "").split("+") if p.strip()]
    return " + ".join(parts) if parts else "未设置"


def hotkey_from_event(key: int, mods, native_vk: int = 0) -> str | None:
    """按键事件 → 「Ctrl+Alt+P」。Windows 上优先用虚拟键码（Shift+1 也认成 1，不受键盘布局影响）。"""
    name = _HK_VK_NAMES.get(native_vk) if native_vk else None
    if name is None:
        if Qt.Key_A.value <= key <= Qt.Key_Z.value or Qt.Key_0.value <= key <= Qt.Key_9.value:
            name = chr(key)
        elif Qt.Key_F1.value <= key <= Qt.Key_F12.value:
            name = f"F{key - Qt.Key_F1.value + 1}"
        else:
            name = {Qt.Key_Home.value: "Home", Qt.Key_End.value: "End", Qt.Key_Insert.value: "Insert",
                    Qt.Key_PageUp.value: "PgUp", Qt.Key_PageDown.value: "PgDown", Qt.Key_Pause.value: "Pause"}.get(key)
    if name is None:
        return None
    held = [n for n, flag in (("Ctrl", Qt.ControlModifier), ("Alt", Qt.AltModifier),
                              ("Shift", Qt.ShiftModifier), ("Win", Qt.MetaModifier)) if mods & flag]
    return "+".join(held + [name])


class _HotkeyFilter(QAbstractNativeEventFilter):
    """WM_HOTKEY 是发给线程的消息（没有窗口），在应用级的原生事件过滤器里收。"""

    def __init__(self, cb) -> None:
        super().__init__()
        self.cb = cb

    def nativeEventFilter(self, event_type, message):
        if IS_WIN and event_type == b"windows_generic_MSG":
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312:  # WM_HOTKEY
                hid = int(msg.wParam)
                QTimer.singleShot(0, lambda: self.cb(hid))
                return True, 0
        return False, 0


class GlobalHotkeys(QObject):
    """注册 / 注销全局快捷键。state：动作 → ok（已生效）/ taken（被其他程序占用）/ dup（和前面重复）/
    invalid（组合键不对）/ unset（没设置）/ off（总开关关着）。"""
    triggered = Signal(str)
    BASE_ID = 0x5A00

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.ids: dict[int, str] = {}
        self.state: dict[str, str] = {}
        self._on = False
        self._bindings: dict[str, str] = {}
        self._suspended = False
        self._filter = None

    def configure(self, on: bool, bindings: dict) -> dict:
        self._on, self._bindings = bool(on), dict(bindings)
        self._apply()
        return self.state

    def suspend(self, yes: bool) -> None:
        """设置快捷键时先全部放开：否则按下现有的组合键会被自己注册的快捷键吃掉，输入框收不到。"""
        self._suspended = bool(yes)
        self._apply()

    def _apply(self) -> None:
        for hid in list(self.ids):
            self._unregister(hid)
        self.ids.clear()
        state, seen = {}, set()
        for i, (action, _title, _default) in enumerate(HOTKEY_ACTIONS):
            text = self._bindings.get(action) or ""
            hk = parse_hotkey(text)
            if not self._on:
                state[action] = "off"
            elif not text:
                state[action] = "unset"
            elif hk is None:
                state[action] = "invalid"
            elif hk in seen:
                state[action] = "dup"
            elif self._suspended:
                state[action] = self.state.get(action, "ok")  # 暂时放开，状态不变
                seen.add(hk)
            else:
                seen.add(hk)
                hid = self.BASE_ID + i
                if self._register(hid, hk[0] | 0x4000, hk[1]):  # MOD_NOREPEAT：按住不放只算一次
                    self.ids[hid] = action
                    state[action] = "ok"
                else:
                    state[action] = "taken"
        self.state = state

    def _register(self, hid: int, mods: int, vk: int) -> bool:
        if not IS_WIN:
            return False
        import ctypes
        if self._filter is None:
            self._filter = _HotkeyFilter(self._fire)
            QApplication.instance().installNativeEventFilter(self._filter)
        return bool(ctypes.windll.user32.RegisterHotKey(None, hid, mods, vk))

    def _unregister(self, hid: int) -> None:
        if IS_WIN:
            import ctypes
            ctypes.windll.user32.UnregisterHotKey(None, hid)

    def _fire(self, hid: int) -> None:
        action = self.ids.get(hid)
        if action:
            self.triggered.emit(action)


class HotkeyEdit(PushButton):
    """设置组合键：点一下进入录入，按下组合键就记下；Esc 取消，Backspace 清除。"""
    changed = Signal(object)    # 新的组合键文字；None = 清除
    capturing = Signal(bool)
    _MOD_KEYS = {Qt.Key_Control.value, Qt.Key_Alt.value, Qt.Key_Shift.value, Qt.Key_Meta.value,
                 Qt.Key_AltGr.value, Qt.Key_Super_L.value, Qt.Key_Super_R.value}

    def __init__(self, value: str, parent=None) -> None:
        super().__init__(parent)
        self.value = value or ""
        self.capturing_now = False
        self.setMinimumWidth(168)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip("点一下，再按下想用的组合键（要带 Ctrl 或 Alt）\nEsc 取消 · Backspace 清除")
        self.installEventFilter(ToolTipFilter(self, 300))
        self.clicked.connect(self.start)
        self._show()

    def set_value(self, value: str) -> None:
        self.value = value or ""
        self._show()

    def _show(self, hint: str = "") -> None:
        self.setText((hint or "请按组合键…") if self.capturing_now else hotkey_text(self.value))

    def start(self) -> None:
        if self.capturing_now:
            return
        self.capturing_now = True
        self.capturing.emit(True)
        self._show()
        self.setFocus()

    def stop(self) -> None:
        if self.capturing_now:
            self.capturing_now = False
            self.capturing.emit(False)
            self._show()

    @staticmethod
    def _held(mods) -> str:
        return " + ".join(n for n, f in (("Ctrl", Qt.ControlModifier), ("Alt", Qt.AltModifier),
                                         ("Shift", Qt.ShiftModifier), ("Win", Qt.MetaModifier)) if mods & f)

    def keyPressEvent(self, e) -> None:
        if not self.capturing_now:
            return super().keyPressEvent(e)
        key, mods = e.key(), e.modifiers()
        if key == Qt.Key_Escape.value:
            self.stop()
        elif key in (Qt.Key_Backspace.value, Qt.Key_Delete.value) and not mods & (Qt.ControlModifier | Qt.AltModifier):
            self.value = ""
            self.stop()
            self.changed.emit(None)
        elif key in self._MOD_KEYS:
            held = self._held(mods)
            self._show(held + " + …" if held else "")
        else:
            text = hotkey_from_event(key, mods, e.nativeVirtualKey())
            if text is None or parse_hotkey(text) is None:
                self._show("要带 Ctrl 或 Alt")
                return
            self.value = text
            self.stop()
            self.changed.emit(text)
        e.accept()

    def keyReleaseEvent(self, e) -> None:
        if not self.capturing_now:
            return super().keyReleaseEvent(e)
        if e.key() in self._MOD_KEYS:  # 松开修饰键：更新「Ctrl + …」；都松开了而刚才按错了，留着「要带 Ctrl 或 Alt」
            held = self._held(e.modifiers())
            if held or self.text() != "要带 Ctrl 或 Alt":
                self._show(held + " + …" if held else "")
        e.accept()

    def focusOutEvent(self, e) -> None:
        self.stop()
        super().focusOutEvent(e)


def norm_proc(name: str) -> str:
    """场景里的进程名：小写、去引号；粘贴了完整路径只留文件名；没写扩展名补 .exe。"""
    n = (name or "").strip().strip('"').lower()
    n = n.replace("\\", "/").rsplit("/", 1)[-1]
    if n and "." not in n:
        n += ".exe"
    return n


_GAME_DETECTOR = None


def game_detector():
    """共用一个游戏识别器（Windows 游戏记录有缓存）。"""
    global _GAME_DETECTOR
    if _GAME_DETECTOR is None:
        import game_detect
        _GAME_DETECTOR = game_detect.GameDetector()
    return _GAME_DETECTOR


def assignable_exe(scene_name: str, exe: str, pinned: bool) -> bool:
    """落到「默认」场景的真实程序（不是桌面 / 任务栏、不是手动固定）：可以一键给它建场景。"""
    e = (exe or "").lower()
    return (scene_name in ("默认", core.AUTO_GAME_NAME) and not pinned and e.endswith(".exe") and e not in SHELL_PROCS
            and e not in SKIP_PROCS)


_EXE_TAIL = re.compile(r"(?:[-_. ]?(?:win64|win32|x64|x86|shipping|dx1[12]|vulkan|client|launcher))+$", re.I)
_ALIAS_CASE = {"Arc": "ARC", "Gta": "GTA", "Pubg": "PUBG"}


def scene_name_for(exe: str, title: str = "") -> str:
    """给程序建场景时的名字：窗口标题短而干净就用标题（游戏标题一般就是游戏名），
    否则用进程名推出来的游戏名（开发代号查 EXE_ALIASES，去掉 -Win64-Shipping 这类后缀）。"""
    t = " ".join((title or "").split())
    if 2 <= len(t) <= 24 and not re.search(r"\s[-–—|·:]\s", t) and not t.lower().endswith(".exe"):
        return t
    stem = exe[:-4] if exe.lower().endswith(".exe") else exe
    alias = core.EXE_ALIASES.get(core._norm(stem))
    if alias:
        return " ".join(_ALIAS_CASE.get(w, w) for w in alias.title().split())
    return _EXE_TAIL.sub("", stem) or stem


def window_titles() -> dict[str, str]:
    """有可见窗口的程序：{进程名(小写): 窗口标题}（只读，枚举顶层窗口）。同一程序多个窗口时取最长的标题。"""
    if not IS_WIN:
        return {"cs2.exe": "Counter-Strike 2", "valorant-win64-shipping.exe": "VALORANT"}
    import ctypes
    from ctypes import wintypes
    u, k32 = ctypes.windll.user32, ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    u.GetWindowLongW.restype = ctypes.c_long
    out: dict[str, str] = {}
    names: dict[int, str] = {}

    def exe_of(pid: int) -> str:
        if pid not in names:
            names[pid] = ""
            h = k32.OpenProcess(0x1000, False, pid)
            if h:
                try:
                    buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        names[pid] = Path(buf.value).name.lower()
                finally:
                    k32.CloseHandle(h)
        return names[pid]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not u.IsWindowVisible(hwnd) or u.GetWindow(hwnd, 4):  # GW_OWNER：对话框之类的附属窗口不算
            return True
        if u.GetWindowLongW(hwnd, -20) & 0x80:  # WS_EX_TOOLWINDOW
            return True
        n = u.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = exe_of(pid.value)
        if exe and len(buf.value) > len(out.get(exe, "")):
            out[exe] = buf.value
        return True
    u.EnumWindows(each, 0)
    return out


def win11_round(hwnd: int, border: str, small: bool = False) -> None:
    """Win11：系统圆角 + 系统边框颜色。"""
    import ctypes
    from ctypes import wintypes
    dwm = ctypes.windll.dwmapi
    pref = ctypes.c_int(3 if small else 2)  # DWMWCP_ROUNDSMALL / DWMWCP_ROUND
    dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(pref), 4)
    c = QColor(border)
    ref = ctypes.c_uint(c.red() | (c.green() << 8) | (c.blue() << 16))
    dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 34, ctypes.byref(ref), 4)


TOAST_SIZES = ["迷你", "标准", "大"]
TOAST_MATERIALS = ["液态玻璃", "不透明"]
# 「亚克力」（系统模糊打底的磨砂）2026-12-01 去掉了：用户说和不透明差别不大、还有显示问题。
#   真机结论（别再试）：系统模糊在鼠标穿透要用的分层窗口上铺满整个窗口矩形，圆角 / 窗口区域都裁不掉，角上总有方块模糊；
#   底色又要比设置值浓 12% 才压得住模糊后的画面，用户的 85% 一加就接近实心。旧配置里的「亚克力」按「不透明」算。


def glass_text(dark: bool, sub: bool = False) -> str:
    """玻璃上的字色：深色底用浅字，浅色底用深字（比卡片上的次要文字稍深，压在模糊的游戏画面上也看得清）。"""
    if dark:
        return "#C9C7C0" if sub else "#F4F3EF"
    return "#45433E" if sub else "#141310"


def paint_glass(p: QPainter, rect: QRectF, radius: float, material: str, opacity: float, dark: bool) -> None:
    """提示卡的玻璃底。
    液态玻璃（清透）：后面的画面直接透出来；底色不透明度 = 设置值（20% 几乎全透，100% 实心）。
    玻璃感全靠自己画（Windows 上覆盖在游戏上拿不到实时背景，做不了真折射），走「轻」：
      发丝细的边（上亮下淡）、顶部一道细高光线、左上一点点光。
      （弹出扫光 12-01 按用户要求去掉了：太惹眼，打游戏时分心。）"""
    r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    a = int(255 * min(1.0, opacity))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(16, 16, 20, a) if dark else QColor(252, 252, 250, a))
    p.drawRoundedRect(r, radius, radius)
    # 2026-11-30 用户说「整体太厚重、不轻盈」：去掉 3 像素斜面、色散彩边、下沿暗影，只留发丝细的边和一点光
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    p.save()
    p.setClipPath(path)
    # 左上角一点点光（很淡，只让玻璃不「死」）
    spec = QRadialGradient(QPointF(r.left() + r.width() * 0.15, r.top()), max(r.width(), r.height()) * 0.5)
    spec.setColorAt(0.0, QColor(255, 255, 255, 26 if dark else 60))
    spec.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(r, spec)
    p.restore()
    p.setBrush(Qt.NoBrush)
    # 发丝细的边：上面亮（光从上面来），往下几乎消失
    hair = QLinearGradient(QPointF(0, r.top()), QPointF(0, r.bottom()))
    hair.setColorAt(0.0, QColor(255, 255, 255, 105 if dark else 230))
    hair.setColorAt(0.5, QColor(255, 255, 255, 38 if dark else 120))
    hair.setColorAt(1.0, QColor(255, 255, 255, 16 if dark else 70))
    pen = QPen(hair, 1)
    pen.setCosmetic(True)
    p.setPen(pen)
    p.drawRoundedRect(r, radius, radius)
    # 顶部一道很细的高光线：中间亮、两头淡
    inset = min(radius, r.height() / 2) + 4
    top = QLinearGradient(QPointF(r.left() + inset, 0), QPointF(r.right() - inset, 0))
    top.setColorAt(0.0, QColor(255, 255, 255, 0))
    top.setColorAt(0.35, QColor(255, 255, 255, 140 if dark else 230))
    top.setColorAt(1.0, QColor(255, 255, 255, 0))
    pen = QPen(top, 0.8)
    p.setPen(pen)
    p.drawLine(QPointF(r.left() + inset, r.top() + 1), QPointF(r.right() - inset, r.top() + 1))


class _FitText:
    """放不下时末尾省略，完整内容放悬停提示；最小宽度只要几个字，不把整行撑宽。地方够时和普通标签一样。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._full = ""

    def text(self) -> str:
        return self._full

    def setText(self, text) -> None:
        self._full = str(text or "")
        self._elide()
        self.updateGeometry()

    def _elide(self) -> None:
        fm = self.fontMetrics()
        shown = fm.elidedText(self._full, Qt.ElideRight, self.width()) if self._full else ""
        if shown != super().text():
            super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        return QSize(min(hint.width(), self.fontMetrics().horizontalAdvance("…") * 6), hint.height())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()


class _Halo:
    """清透玻璃上的字：先沿字形描一圈平滑的柔光（深色主题暗、浅色主题亮），再画字。
    后面是大号白字、亮色天空时，字的轮廓也分得出来。halo = None 时照常画。
    （2026-11-30 改：以前把字往四周各挪 1 像素再画，放大看是一圈锯齿状的深色毛边，用户说字难看；
    现在用字形轮廓做抗锯齿描边，边缘是柔和的。）"""
    halo: QColor | None = None

    def _origin(self, fm: QFontMetricsF, r: QRectF, text: str) -> QPointF:
        """单行文字的基线起点，按标签的对齐方式算（和 QLabel 自己画的位置一致）。"""
        al, w = self.alignment(), fm.horizontalAdvance(text)
        x = r.right() - w if al & Qt.AlignRight else r.left() + (r.width() - w) / 2 if al & Qt.AlignHCenter else r.left()
        if al & Qt.AlignTop:
            y = r.top() + fm.ascent()
        elif al & Qt.AlignBottom:
            y = r.bottom() - fm.descent()
        else:
            y = r.top() + (r.height() - fm.height()) / 2 + fm.ascent()
        return QPointF(x, y)

    def paintEvent(self, e) -> None:
        if self.halo is None:
            return super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        f = self.font()
        p.setFont(f)
        r = QRectF(self.contentsRect())
        text = QLabel.text(self)  # 显示出来的字（放不下时已经省略过）
        fm = QFontMetricsF(f)
        fg = self.palette().color(self.foregroundRole())
        if text and "\n" not in text and fm.horizontalAdvance(text) <= r.width() + 0.5:
            o = self._origin(fm, r, text)
            path = QPainterPath()
            path.addText(o, f, text)
            # 几层由宽到窄、很淡的柔光叠起来：像一层柔和的阴影，不是一圈描边（描边像贴纸，显得廉价）
            for width, share in ((5.0, 0.22), (3.4, 0.32), (2.0, 0.5)):
                c = QColor(self.halo)
                c.setAlpha(int(c.alpha() * share))
                pen = QPen(c, width)
                pen.setJoinStyle(Qt.RoundJoin)
                pen.setCapStyle(Qt.RoundCap)
                p.strokePath(path, pen)
            p.setPen(fg)
            p.drawText(o, text)
            return
        # 多行（说明文字换行）：轮廓描边不好对齐，退回很淡的上下左右光晕
        flags = int(self.alignment()) | (int(Qt.TextWordWrap) if self.wordWrap() else 0)
        soft = QColor(self.halo)
        soft.setAlpha(soft.alpha() // 2)
        p.setPen(soft)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            p.drawText(r.translated(dx, dy), flags, text)
        p.setPen(fg)
        p.drawText(r, flags, text)


HaloStrong = type("HaloStrong", (_Halo, StrongBodyLabel), {})
HaloFit = type("HaloFit", (_FitText, _Halo, StrongBodyLabel), {})  # 场景名 / 设备名：太长时末尾省略，不压到旁边的时间
HaloCaption = type("HaloCaption", (_Halo, CaptionLabel), {})
HaloTitle = type("HaloTitle", (_Halo, TitleLabel), {})

SPEED_RE = re.compile(r"^\s*(\d+)\s*→\s*(\d+)\s*(.*)$")


class _Speeding(_Halo):
    """提示卡大字的「速度模糊换数」（2026-12-01 用户要求，参照 React Bits Pro 的 Speeding Text）：
    数字从旧值一路数到新值，先快后慢；数得越快字越糊（横向拖影）、越往前倾，停下时变回清楚的正体字。
    单位（Hz）不动、保持清楚。标签的 text() 一直是最终结果（无障碍、布局、测试都按它）。
    模糊是把数字沿横向画几遍叠起来（不用 QGraphicsEffect，那会让整张卡的字发虚）。"""
    SPEED_MS = 1000     # 数完要多久（含减速收尾）
    SPEED_DELAY = 140   # 卡片滑进来一点再开始数，先让人看清旧值
    MAX_BLUR = 0.34     # 最大拖影半宽 = 字号 × 这个比例
    MAX_SLANT = 0.16    # 最快时的前倾（shear）
    _spd: dict | None = None

    def speed_to(self, old: int, new: int, suffix: str) -> None:
        """从 old 数到 new。动效关掉（系统「显示动画」关）或两数相同时直接显示结果。"""
        self.stop_speed()
        final = f"{new} {suffix}".strip()
        self.setText(final)
        ms = tk.motion_duration(self.SPEED_MS)
        if not ms or old == new:
            return
        fm = QFontMetricsF(self.font())
        widest = max(fm.horizontalAdvance(f"{v} {suffix}".strip()) for v in (old, new))
        self.setMinimumWidth(math.ceil(widest) + 2)  # 位数不一样（125 → 8000）时数到中途不被裁掉
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(ms)
        anim.valueChanged.connect(lambda _v: self.update())
        anim.finished.connect(self.stop_speed)
        group = QSequentialAnimationGroup(self)
        group.addPause(tk.motion_duration(self.SPEED_DELAY))
        group.addAnimation(anim)
        self._spd = {"old": old, "new": new, "suffix": suffix, "anim": anim, "group": group}
        group.start()
        self.update()

    def stop_speed(self) -> None:
        s, self._spd = self._spd, None
        if s is not None:
            s["group"].stop()
            s["group"].deleteLater()
        self.update()

    def speed_state(self) -> tuple[int, float]:
        """(此刻显示的数, 速度 0~1)。缓动 easeOutCubic：起步最快，速度 = (1 - t)²。"""
        s = self._spd
        t = float(s["anim"].currentValue() or 0.0) if s["anim"].currentTime() > 0 else 0.0
        k = 1 - (1 - t) ** 3
        return round(s["old"] + (s["new"] - s["old"]) * k), ((1 - t) ** 2 if t > 0 else 0.0)

    def paintEvent(self, e) -> None:
        if self._spd is None:
            return super().paintEvent(e)
        value, speed = self.speed_state()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        f = self.font()
        p.setFont(f)
        fm = QFontMetricsF(f)
        digits = str(value)
        tail = f" {self._spd['suffix']}" if self._spd["suffix"] else ""
        o = self._origin(fm, QRectF(self.contentsRect()), digits + tail)
        fg = self.palette().color(self.foregroundRole())
        dig_w = fm.horizontalAdvance(digits)
        # 单位：清楚、不动（光晕照常）
        if tail:
            to = QPointF(o.x() + dig_w, o.y())
            if self.halo is not None:
                self._halo_path(p, to, f, tail, 1.0)
            p.setPen(fg)
            p.drawText(to, tail)
        # 数字：前倾 + 横向拖影，速度越快越明显
        blur = self.MAX_BLUR * f.pixelSize() if f.pixelSize() > 0 else self.MAX_BLUR * f.pointSizeF() * 1.33
        blur *= speed
        p.save()
        p.translate(o)
        if tail:  # 拖影不压到单位上：在数字和「Hz」之间的空格里收住
            gap = fm.horizontalAdvance(" ") * 0.6
            p.setClipRect(QRectF(-o.x() - 10, -fm.ascent() - 10, o.x() + 10 + dig_w + gap, fm.height() + 20))
        p.setTransform(QTransform().shear(-self.MAX_SLANT * speed, 0), True)
        origin = QPointF(0, 0)
        if self.halo is not None and blur < 0.6:  # 光晕只给清楚的字：糊的时候描一圈清楚的轮廓反而像重影
            self._halo_path(p, origin, f, digits, 1.0)
        if blur < 0.6:
            p.setPen(fg)
            p.drawText(origin, digits)
        else:
            n = max(5, min(11, int(blur) | 1))
            for i in range(n):  # 中间重、两头轻：拖影边缘是渐淡的，不是一块一块的
                x = (i / (n - 1) * 2 - 1) * blur
                w = 1.0 - abs(x) / (blur * 1.15)
                c = QColor(fg)
                c.setAlphaF(min(1.0, fg.alphaF() * w * 2.6 / n))
                p.setPen(c)
                p.drawText(QPointF(x, 0), digits)
        p.restore()

    def _halo_path(self, p: QPainter, o: QPointF, f: QFont, text: str, share: float) -> None:
        path = QPainterPath()
        path.addText(o, f, text)
        for width, s in ((5.0, 0.22), (3.4, 0.32), (2.0, 0.5)):
            c = QColor(self.halo)
            c.setAlpha(int(c.alpha() * s * share))
            pen = QPen(c, width)
            pen.setJoinStyle(Qt.RoundJoin)
            p.strokePath(path, pen)


SpeedStrong = type("SpeedStrong", (_Speeding, StrongBodyLabel), {})
SpeedTitle = type("SpeedTitle", (_Speeding, TitleLabel), {})


class ToastRows(QWidget):
    """切换提示下半部分的对照清单（2026-12-02 用户选的 A：以前一整串用「·」连着，没有层次、看着累）。
    细线下面一项一行：左列灰色类别名对齐，右列是值，放不下从中间截断（游戏名末尾的序号留得住）；「程序」（触发来源）整行灰色放最后。"""
    MAX = 4         # 改动最多列这么多行，多的收成「另 N 项」
    CONTEXT = ("程序", "来源")

    def __init__(self, width: int, parent=None) -> None:
        super().__init__(parent)
        self._width = width
        box = QVBoxLayout(self)
        box.setContentsMargins(0, tk.S1, 0, 0)
        box.setSpacing(0)
        self.line = QWidget(self)
        self.line.setAttribute(Qt.WA_StyledBackground)
        self.line.setFixedHeight(1)
        box.addWidget(self.line)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, tk.S1, 0, 0)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(2)
        self.grid.setColumnStretch(1, 1)
        box.addLayout(self.grid)
        self.cells: list = []
        self.hide()

    @classmethod
    def limit(cls, rows: list) -> list:
        main = [r for r in rows if r[0] not in cls.CONTEXT]
        if len(main) > cls.MAX:
            main = main[:cls.MAX - 1] + [("其他", f"另 {len(main) - cls.MAX + 1} 项")]
        return main + [r for r in rows if r[0] in cls.CONTEXT]

    def set_rows(self, rows: list, key_css: str, value_css: str, halo: QColor | None, spacing: float) -> None:
        for pair in self.cells:
            for w in pair:
                self.grid.removeWidget(w)
                w.setParent(None)
                w.deleteLater()
        self.cells = []
        rows = self.limit(rows)
        for key, value in rows:
            pair = (HaloCaption(key, self), HaloCaption("", self))
            for lbl, css in zip(pair, (key_css, key_css if key in self.CONTEXT else value_css)):
                lbl.halo = halo
                f = lbl.font()
                f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
                lbl.setFont(f)
                lbl.setStyleSheet(f"color:{css};background:transparent;")
                lbl.ensurePolished()
                lbl.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.cells.append(pair)
        column = max((k.sizeHint().width() for k, _ in self.cells), default=0)
        room = max(40, self._width - column - self.grid.horizontalSpacing())
        for i, ((k, v), (_, value)) in enumerate(zip(self.cells, rows)):
            v.setText(v.fontMetrics().elidedText(value, Qt.ElideMiddle, room - 2))
            self.grid.addWidget(k, i, 0)
            self.grid.addWidget(v, i, 1)
            k.show()
            v.show()
        self.line.setStyleSheet(f"background:{'rgba(255,255,255,28)' if isDarkTheme() else 'rgba(0,0,0,28)'};")
        self.setVisible(bool(rows))

    def text(self) -> str:
        return " ".join(f"{k.text()} {v.text()}" for k, v in self.cells)


def toast_number_font(size: int, base: QFont | None = None) -> QFont:
    """提示卡上的大字（轮询率、电量、dB）：数字角色的半粗体，中文退回界面字体。"""
    return tk.numeric_font(size, QFont.DemiBold, base)


def halo_color(dark: bool, opacity: float = 0.35) -> QColor:
    """文字光晕：底色越透明，光晕越重（后面的画面越容易和字搅在一起）；底色接近实心时几乎不要光晕。"""
    k = max(0.0, min(1.0, 1.0 - opacity))
    return QColor(0, 0, 0, int(25 + 105 * k)) if dark else QColor(255, 255, 255, int(50 + 130 * k))


def transparency_enabled() -> bool:
    """Windows「设置 → 个性化 → 颜色 → 透明效果」开着没有；关掉时提示卡的玻璃材质自动变实心（尊重系统的降低透明度）。"""
    if not IS_WIN:
        return True
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "EnableTransparency")[0])
    except OSError:
        return True


# ============================================================
#  Toast：Fluent 风格通知，滑入 + 淡入，不抢焦点
# ============================================================
class Toast(QWidget):
    """切换提示。三种尺寸（迷你 / 标准 / 大）、两种材质（液态玻璃 / 不透明），由设置决定，改了重建窗口。
    不透明：系统绘制圆角/阴影，文字能用 ClearType，最清晰。
    玻璃（2026-11-30 用户选的默认：标准 + 液态玻璃）：半透明窗口 + 系统模糊，文字是灰度抗锯齿，比不透明略软
    （用户看过效果图后接受；觉得发软可以在设置里切回不透明）。仍然不用 QGraphicsEffect（会让文字发虚）。
    """
    W = 340
    MARGIN = 12
    # 不抢焦点：打游戏时弹出来，键盘照样落在游戏里（设备连接卡片也用这一套）。
    # 鼠标能按住往屏幕边缘拖走关闭（所以不鼠标穿透），点一下 = 原地淡出关闭；按下也不激活窗口（WS_EX_NOACTIVATE）。
    FLAGS = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)

    SLIDE_MS = tk.T_ENTER   # 出场 / 退场
    TRAVEL = 28             # 出场时从边缘方向挪进来多少像素（主要靠淡入，不是整张卡飞进来）
    FUSE_H = 2              # 底边倒计时线的粗细

    def _passive(self) -> None:
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)

    def _init_motion(self, seconds: float) -> None:
        """出场 / 退场动画 + 底边倒计时线（timer 同时是计时器：线走完就关）+ 拖动状态。"""
        self.anim = QParallelAnimationGroup(self)
        self.a_pos = QPropertyAnimation(self, b"pos", self)
        self.a_op = QPropertyAnimation(self, b"windowOpacity", self)
        for a in (self.a_pos, self.a_op):
            self.anim.addAnimation(a)
        self._hiding = False
        self.anim.finished.connect(self._anim_done)
        self._seconds = seconds
        self.fuse = 1.0
        self.timer = QVariantAnimation(self)
        self.timer.setStartValue(1.0)
        self.timer.setEndValue(0.0)
        self.timer.valueChanged.connect(self._on_fuse)
        self.timer.finished.connect(self.dismiss)
        self._drag: dict | None = None
        self._rest = QPoint()   # 停靠位置（拖动、回位都以它为准）
        self._edge = 1          # 往哪边拖算关闭：1 = 往下（右下角），-1 = 往上（顶部的位置）
        self.setCursor(Qt.OpenHandCursor)

    def _on_fuse(self, v) -> None:
        self.fuse = float(v)
        self.update(0, self.height() - self.FUSE_H - 1, self.width(), self.FUSE_H + 1)

    def _paint_fuse(self, p: QPainter) -> None:
        """底边一条品牌黄的线，从两头往中间缩短，缩没了就关。"""
        if self._seconds <= 0 or self.fuse <= 0.001:
            return
        w = self.width() * self.fuse
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self._radius(), self._radius())
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF((self.width() - w) / 2, self.height() - self.FUSE_H, w, self.FUSE_H), QColor(tk.BRAND))
        p.restore()

    # ---- 拖走关闭：往屏幕边缘拖，越远越淡，过了关闭线松手就关 ----
    def _close_line(self) -> float:
        """拖过卡片高度的三分之一就算要关。"""
        return self.height() / 3

    def _pull(self) -> float:
        """现在往边缘方向拖出去了多少。"""
        return float((self.y() - self._rest.y()) * self._edge)

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton or self._hiding or self._drag is not None:
            return
        self.anim.stop()  # 还在出场：停在当前位置，从这里开始拖
        self.setWindowOpacity(1.0)
        self.timer.pause()  # 按住时不倒计时
        self._drag = {"from": e.globalPosition().y(), "pull": self._pull(), "far": 0.0, "last": None}
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e) -> None:
        d = self._drag
        if d is None:
            return
        step = (e.globalPosition().y() - d["from"]) * self._edge
        d["far"] = max(d["far"], abs(step))
        if d["far"] < QApplication.startDragDistance() / 2:  # 手抖一下不算拖
            return
        pull = max(0.0, d["pull"] + step)  # 只能往边缘拖，反方向拖不动
        self.move(self._rest.x(), self._rest.y() + round(pull) * self._edge)
        self.setWindowOpacity(1.0 - 0.6 * min(1.0, pull / max(1, self.height())))
        now = time.monotonic()
        last = d["last"]
        if last is None or now - last[0] >= 0.05:  # 每 50 毫秒记一个点，松手时看最后这一小段有多快
            d["prev"], d["last"] = last, (now, pull)

    def mouseReleaseEvent(self, e) -> None:
        d = self._drag
        if d is None or e.button() != Qt.LeftButton:
            return
        self._drag = None
        self.setCursor(Qt.OpenHandCursor)
        pull = self._pull()
        if d["far"] < QApplication.startDragDistance() / 2:  # 只是点了一下：原地淡出（2026-12-01 用户要的点击反馈）
            self._leave(0, tk.T_ENTER)
        elif pull >= self._close_line() or self._thrown(d, pull):
            self._leave(round(pull) + self.TRAVEL, tk.T_NORMAL)
        else:
            self._animate(self._rest, 1.0, tk.T_NORMAL)
            if self.timer.state() == QVariantAnimation.Paused:
                self.timer.resume()

    @staticmethod
    def _thrown(d: dict, pull: float) -> bool:
        """没拖到关闭线、但松手前很快地往外一甩：也算。"""
        a = d.get("prev") or d["last"]
        if a is None:
            return False
        dt = time.monotonic() - a[0]
        return 0.0 < dt < 0.15 and (pull - a[1]) / dt > 700  # 像素 / 秒

    def _animate(self, pos: QPoint, opacity: float, ms: int) -> None:
        """从现在的位置、透明度走到 pos、opacity。系统关了动画就直接到位。"""
        self.anim.stop()
        ms = tk.motion_duration(ms)
        for a, start, end in ((self.a_pos, self.pos(), pos), (self.a_op, self.windowOpacity(), opacity)):
            a.setStartValue(start)
            a.setEndValue(end)
            a.setDuration(ms)
            a.setEasingCurve(tk.ease_out())
        if ms:
            self.anim.start()
        elif self._hiding:
            self._anim_done()
        else:
            self.move(pos)
            self.setWindowOpacity(opacity)

    def _leave(self, pull: int, ms: int) -> None:
        """往边缘方向挪到 pull 像素处并淡掉，然后隐藏；pull = 0 是原地淡出。"""
        self._hiding = True
        self.timer.stop()
        self._animate(self._rest + QPoint(0, pull * self._edge), 0.0, ms)

    WIN11 = IS_WIN and sys.getwindowsversion().build >= 22000

    # 三种尺寸（设置 ui.toast_size）：宽度、内边距、左边圆标大小、大字字号
    # 图标是像素「P」logo：16 的整数倍最清楚（迷你 24 由 32 平滑缩小，也够清楚）
    SIZES = {"迷你": {"w": 0, "pad": (8, 0, 15, 0), "gap": 9, "icon": 24, "rate": tk.F_BODY - 1},
             "标准": {"w": 296, "pad": (14, 12, 15, 12), "gap": 12, "icon": 32, "rate": tk.F_SUBTITLE - 2},
             "大": {"w": 340, "pad": (16, 15, 17, 15), "gap": 14, "icon": 40, "rate": tk.F_TITLE}}
    MINI_H = 40

    def __init__(self, size: str = "标准", material: str = "液态玻璃", opacity: float = 0.35) -> None:
        super().__init__(None, self.FLAGS)
        self._passive()
        self._init_surface(material, opacity)
        self.setObjectName("toast")
        self.size_name = size if size in self.SIZES else "标准"
        spec = self.SIZES[self.size_name]
        mini = self.size_name == "迷你"
        if spec["w"]:
            self.setFixedWidth(spec["w"])
        else:
            self.setFixedHeight(self.MINI_H)
            self.setMaximumWidth(460)
        self.card = self
        self._native_done = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(*spec["pad"])
        lay.setSpacing(spec["gap"])
        self.badge = QLabelIcon(self.card, spec["icon"])
        lay.addWidget(self.badge, 0, Qt.AlignVCenter if self.size_name != "大" else Qt.AlignTop)
        self.art = None  # 正在用的鼠标的产品图（只有「大」显示；第一次弹出时再建，避免和主窗口初始化顺序纠缠）
        self._lay = lay
        self.app = Wordmark(self.card)  # 顶行「Presto」字标（大尺寸才显示）
        self.when = HaloCaption("", self.card)
        self.title = HaloFit(self.card)
        self.rate = SpeedTitle("", self.card) if self.size_name == "大" else SpeedStrong("", self.card)
        # 字体（2026-11-30 用户先说厚重、改细后又说难看）：只用字体真实有的字形。
        # 数字用 Bahnschrift 半粗体（toast_number_font），中文自动退回界面字体；
        # 标题用微软雅黑 UI 常规体、比正文大一号（2026-12-02 用户屏幕实拍对比后选的）：提示卡是半透明窗口，只能灰度抗锯齿，
        # 14 像素粗体每笔 2 像素宽，「换」「到」这类字挤成一团；半粗在这里画出来和粗体一样，Medium 不是系统自带。
        self.rate.setFont(toast_number_font(spec["rate"], self.rate.font()))
        self.title.setFont(tk.font(tk.F_BODY + (1 if self.size_name == "大" else 0), QFont.Normal, self.title.font()))
        self.detail = HaloCaption("", self.card)
        self.detail.setWordWrap(True)
        left, _, right, _ = spec["pad"]
        self.rows = ToastRows((spec["w"] or 296) - left - right - spec["icon"] - spec["gap"], self.card)
        if mini:  # 一行胶囊：圆标 · 标题 · 数值；不显示程序名、时间、说明
            lay.addWidget(self.title)
            lay.addWidget(self.rate)
            for w in (self.app, self.when, self.detail):
                w.hide()
        else:
            col = QVBoxLayout()
            col.setSpacing(2 if self.size_name == "大" else 1)
            head = QHBoxLayout()
            if self.size_name == "大":  # 顶上一行「Presto · 时间」，下面标题
                head.addWidget(self.app)
                head.addStretch()
                head.addWidget(self.when)
                col.addLayout(head)
                col.addWidget(self.title)
            else:  # 标准：标题和时间同一行，不显示程序名
                self.app.hide()
                head.addWidget(self.title, 1)
                head.addWidget(self.when, 0, Qt.AlignVCenter)
                col.addLayout(head)
            col.addWidget(self.rate)
            col.addWidget(self.detail)
            col.addWidget(self.rows)
            lay.addLayout(col, 1)

        self._init_motion(3.0)

    # ---- 材质：不透明（ClearType 最清晰）/ 液态玻璃（清透，自己画底色、细边和一点光） ----
    def _init_surface(self, material: str, opacity: float) -> None:
        """要在建原生窗口之前调：半透明窗口的属性建好之后再设不生效。"""
        material = "不透明" if material == "亚克力" else material  # 去掉的亚克力：按不透明（用户说两者差别不大）
        self.material = material if material in TOAST_MATERIALS else "液态玻璃"
        self.opacity = max(0.2, min(1.0, float(opacity)))
        self.glass = self.material != "不透明"
        if self.glass:
            self.setAttribute(Qt.WA_TranslucentBackground)  # 圆角外面完全透明
        else:
            self.setAttribute(Qt.WA_StyledBackground)

    RADIUS = 8.0  # 不透明（Win11 标准圆角）

    def _radius(self) -> float:
        if getattr(self, "material", "") == "液态玻璃":  # 清透玻璃不用系统模糊：可以用大圆角 / 胶囊
            return self.height() / 2 if getattr(self, "size_name", "") == "迷你" else 16.0
        return self.RADIUS

    def _surface_style(self) -> str:
        """玻璃：窗口本身透明（底色在 paintEvent 里画）；不透明：卡片色 + Win10 自己画细边框。"""
        border = tk.color("stroke2").name()
        self._border = border
        if self.glass:
            return "#toast{background:transparent;}"
        # Win11 的边框由系统绘制（_native_style）；Win10 没有系统圆角，自己画一圈细边框
        edge = "" if self.WIN11 else f"border:1px solid {border};"
        return f"#toast{{background:{tk.color('card').name()};{edge}}}"

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.glass:  # 不透明：WA_StyledBackground 已按样式表画好底
            paint_glass(p, QRectF(self.rect()), self._radius(), self.material, self.opacity, isDarkTheme())
        self._paint_fuse(p)

    def _style(self, ok: bool) -> None:
        self.setStyleSheet(self._surface_style())
        if self._native_done:
            self._native_style()
        sub = tk.css("text2") if not self.glass else glass_text(isDarkTheme(), sub=True)
        for lbl in (self.app, self.when, self.detail):
            lbl.setStyleSheet(f"color:{sub};background:transparent;")
        self.title.setStyleSheet(f"color:{glass_text(isDarkTheme()) if self.glass else tk.css('text')};background:transparent;")
        color = tk.color("accent_text") if ok else tk.color("bad")
        self.rate.setStyleSheet(f"color:{color.name()};background:transparent;")
        self.badge.set(ok)
        liquid = self.material == "液态玻璃"
        halo = halo_color(isDarkTheme(), self.opacity) if liquid else None  # 清透玻璃：字加一圈光晕
        for lbl in (self.app, self.when, self.title, self.rate, self.detail):
            lbl.halo = halo
        for lbl in (self.app, self.when, self.detail):  # 玻璃上的小字字距略加宽，更好认
            f = lbl.font()
            f.setLetterSpacing(QFont.AbsoluteSpacing, 0.3 if liquid else 0.0)
            lbl.setFont(f)

    def _target(self, position: str) -> QPoint:
        geo = QApplication.primaryScreen().availableGeometry()
        self.adjustSize()
        w, h, m = self.width(), self.height(), self.MARGIN
        if position == "右上角":
            return QPoint(geo.right() - w - m, geo.top() + m)
        if position == "顶部居中":
            return QPoint(geo.left() + (geo.width() - w) // 2, geo.top() + m)
        return QPoint(geo.right() - w - m, geo.bottom() - h - m)

    def popup(self, title: str, rate: str, detail: str | list, ok: bool, seconds: float, position: str,
              stem: str | None = None) -> None:
        self._seconds = seconds
        self._style(ok)
        # 「1000 → 4000 Hz」：大字从 1000 速度模糊地数到 4000（Speeding Text），停下只留结果
        speed = SPEED_RE.match(rate)
        if "→" in rate:
            rate = rate.split("→")[-1].strip()
        show_art = bool(ok and stem and self.size_name == "大" and custom_device_image(stem) is not None)
        if show_art:
            if self.art is None:
                self.art = DeviceArt("mouse", self.card, stem, w=52, h=60, stage=False)
                self._lay.insertWidget(1, self.art, 0, Qt.AlignVCenter)
            self.art.set_stem("mouse", stem)
        if self.art is not None:
            self.art.setVisible(show_art)
        self.badge.setVisible(not show_art)
        self.title.setText(title)
        self.rate.stop_speed()
        self.rate.setMinimumWidth(0)
        self.rate.setText(rate)
        self.rate.setVisible(bool(rate))  # 没有数值可显示时（补上了几项设置）不留一行空白
        if speed:
            self.rate.speed_to(int(speed.group(1)), int(speed.group(2)), speed.group(3).strip())
        # 说明：一段话，或 [(类别, 值), …]（场景切换：分行清单）
        rows = detail if isinstance(detail, list) else []
        detail = "" if rows else (detail or "")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail) and self.size_name != "迷你")
        glass, dark = self.glass, isDarkTheme()
        liquid = self.material == "液态玻璃"
        self.rows.set_rows(rows if self.size_name != "迷你" else [],
                           glass_text(dark, sub=True) if glass else tk.css("text2"),
                           glass_text(dark) if glass else tk.css("text"),
                           halo_color(dark, self.opacity) if liquid else None, 0.3 if liquid else 0.0)
        self.when.setText(time.strftime("%H:%M"))
        self.setAccessibleName(" ".join(t for t in (title, rate, detail, self.rows.text()) if t))
        self._present(position, seconds)

    def _present(self, position: str, seconds: float, avoid: "Toast | None" = None) -> None:
        """移到目标位置并淡入；avoid 是同一角落里已经显示着的另一张提示，排在它旁边不重叠。"""
        end = self._target(position)
        if avoid is not None and avoid.isVisible() and not avoid._hiding:
            gap = avoid.height() + tk.S2
            end += QPoint(0, -gap) if position == "右下角" else QPoint(0, gap)
        self._edge = 1 if position == "右下角" else -1  # 从靠近的那条屏幕边淡入，也往那边拖走
        for w in self.findChildren(QWidget):  # 里面的文字 / 图标不接鼠标：按哪儿都是在拖卡片
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.anim.stop()
        self._hiding = False
        self._drag = None
        self._rest = end
        if not self.isVisible():
            self.setWindowOpacity(0)
            self.move(end + QPoint(0, self.TRAVEL * self._edge))
            if IS_WIN and not self._native_done:
                self._no_activate()  # 第一次显示之前就设好：不激活、不进任务栏
            self.show()
            if IS_WIN and not self._native_done:
                self._native_style()
                self._native_done = True
        self._animate(end, 1.0, self.SLIDE_MS)
        self._seconds = seconds
        self.timer.stop()
        self.fuse = 1.0
        if seconds > 0:
            self.timer.setDuration(int(seconds * 1000))
            self.timer.start()

    def _native_style(self) -> None:
        """不透明：Win11 系统圆角 + 系统边框颜色（阴影由 Qt 给 Tool 窗口加的 CS_DROPSHADOW 提供）。
        液态玻璃：清透，不用系统模糊，什么都不用设。"""
        if QGuiApplication.platformName() != "windows":
            return
        if not self.glass and self.WIN11:
            win11_round(int(self.winId()), self._border)

    def _no_activate(self) -> None:
        if QGuiApplication.platformName() != "windows":
            return
        import ctypes
        hwnd = int(self.winId())  # 建好原生窗口（还没显示）
        u = ctypes.windll.user32
        style = u.GetWindowLongW(hwnd, -20)
        # NOACTIVATE | TOOLWINDOW | LAYERED（不再加 TRANSPARENT：要能按住拖走）
        u.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080 | 0x00080000)

    def dismiss(self) -> None:
        """时间到（线走完）/ 外部关闭：往边缘挪一点并淡掉。"""
        if not self.isVisible() or self._hiding:
            return
        if self._drag is not None:  # 正按着拖：等松手再说（松手时没拖够会接着倒计时）
            return
        self._leave(self.TRAVEL, tk.T_EXIT)

    def finish_motion(self) -> None:
        self.anim.stop()
        if self._hiding:
            self._anim_done()
        elif self.isVisible() and self._drag is None:
            self.move(self._rest)
            self.setWindowOpacity(1.0)

    def _anim_done(self) -> None:
        if self._hiding:
            self.hide()
            self._hiding = False


class DeviceToast(Toast):
    """设备连上时的提示（参照 AirPods 连上 iPhone 时那张卡片）：产品图居中，下面名称、状态，
    再下面一排电量圆环（耳机：耳机 + 备用电池；鼠标：一个）。键盘没有电池，显示连接方式和当前板载配置。
    窗口、动画、材质（液态玻璃 / 不透明）沿用 Toast。
    尺寸跟「提示卡大小」走（2026-12-01：以前固定是大卡片，用户改了尺寸看它没变，以为设置不生效）：
      迷你 = 一行胶囊（产品小图 · 设备名 · 电量）；标准 = 横向卡片（产品图 · 设备名 / 状态徽章 / 电量一行）；
      大 = 居中大图 + 电量圆环（AirPods 那种）。"""
    W = 300

    def __init__(self, size: str = "标准", material: str = "液态玻璃", opacity: float = 0.35) -> None:
        QWidget.__init__(self, None, self.FLAGS)
        self._passive()
        self._init_surface(material, opacity)
        self.setObjectName("toast")
        self.size_name = size if size in self.SIZES else "标准"
        self.card = self
        self._native_done = False
        self.app = Wordmark(self)
        self.when = HaloCaption("", self)
        self.name = HaloFit(self)
        self.value = HaloFit(self)   # 迷你：电量数字；标准：电量一行
        self.state = BadgeRow(self, squeeze=True)
        self.rings_box = QWidget(self)
        self.rings = QHBoxLayout(self.rings_box)
        if self.size_name == "迷你":
            self.setFixedHeight(self.MINI_H)
            self.setMaximumWidth(460)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(8, 0, 15, 0)
            lay.setSpacing(9)
            self.art = DeviceArt("headset", self, "headset", w=30, h=30, stage=False)
            lay.addWidget(self.art, 0, Qt.AlignVCenter)
            self.name.setFont(tk.font(tk.F_BODY, QFont.Normal, self.name.font()))  # 标题规则同 Toast
            self.value.setFont(toast_number_font(tk.F_BODY - 1, self.value.font()))
            lay.addWidget(self.name)
            lay.addWidget(self.value)
            for w in (self.app, self.when, self.state, self.rings_box):
                w.hide()
        elif self.size_name == "标准":
            self.setFixedWidth(296)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(12, 12, 15, 12)
            lay.setSpacing(12)
            self.art = DeviceArt("headset", self, "headset", w=64, h=56, stage=False)
            lay.addWidget(self.art, 0, Qt.AlignVCenter)
            col = QVBoxLayout()
            col.setSpacing(3)
            head = QHBoxLayout()
            self.name.setFont(tk.font(tk.F_BODY + 1, QFont.Normal, self.name.font()))
            head.addWidget(self.name, 1)
            head.addWidget(self.when, 0, Qt.AlignVCenter)
            col.addLayout(head)
            col.addWidget(self.state, 0, Qt.AlignLeft)
            self.value.setFont(toast_number_font(tk.F_BODY - 1, self.value.font()))
            col.addWidget(self.value)
            lay.addLayout(col, 1)
            for w in (self.app, self.rings_box):
                w.hide()
        else:  # 大：居中产品图 + 电量圆环
            self.setFixedWidth(self.W)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(20, 16, 20, 18)
            lay.setSpacing(0)
            head = QHBoxLayout()
            head.addWidget(self.app)
            head.addStretch()
            head.addWidget(self.when)
            lay.addLayout(head)
            lay.addSpacing(tk.S2)
            self.art = DeviceArt("headset", self, "headset", w=112, h=84, stage=False)
            lay.addWidget(self.art, 0, Qt.AlignHCenter)
            lay.addSpacing(tk.S2)
            self.name.setFont(tk.font(tk.F_SUBTITLE, QFont.Normal, self.name.font()))
            self.name.setAlignment(Qt.AlignCenter)
            lay.addWidget(self.name)
            srow = QHBoxLayout()
            srow.addStretch()
            srow.addWidget(self.state)
            srow.addStretch()
            lay.addSpacing(tk.S1)
            lay.addLayout(srow)
            self.rings.setContentsMargins(0, tk.S4, 0, 0)  # 圆环上方的间距跟着圆环走：键盘没圆环时上下对称
            self.rings.setSpacing(tk.S8)
            lay.addWidget(self.rings_box, 0, Qt.AlignHCenter)
            self.value.hide()
        self._init_motion(4.0)

    def _style(self, ok: bool = True) -> None:
        self.setStyleSheet(self._surface_style())
        if self._native_done:
            self._native_style()
        dark = isDarkTheme()
        sub = glass_text(dark, sub=True) if self.glass else tk.css("text2")
        for lbl in (self.app, self.when):
            lbl.setStyleSheet(f"color:{sub};background:transparent;")
        self.name.setStyleSheet(f"color:{glass_text(dark) if self.glass else tk.css('text')};background:transparent;")
        if self.size_name == "迷你":  # 迷你的电量数字用强调色（和切换提示的数值一致）
            self.value.setStyleSheet(f"color:{tk.color('accent_text').name()};background:transparent;")
        else:
            self.value.setStyleSheet(f"color:{sub};background:transparent;")
        self._halo = halo_color(dark, self.opacity) if self.material == "液态玻璃" else None
        for lbl in (self.app, self.when, self.name, self.value):
            lbl.halo = self._halo

    def _ring(self, label: str, pct: int | None, charging: bool) -> QWidget:
        box = QWidget(self.rings_box)
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(tk.S1)
        ring = RingGauge(64, box)
        low = pct is not None and pct <= 20 and not charging
        ring.set(pct, charging, tk.color("bad") if low else (tk.color("ok") if charging else themeColor()))
        col.addWidget(ring, 0, Qt.AlignHCenter)
        cap = HaloCaption(label, box)
        cap.setAlignment(Qt.AlignCenter)
        sub = glass_text(isDarkTheme(), sub=True) if self.glass else tk.css("text2")
        cap.setStyleSheet(f"color:{sub};background:transparent;")
        cap.halo = getattr(self, "_halo", None)
        col.addWidget(cap, 0, Qt.AlignHCenter)
        return box

    def show_device(self, spec: dict, seconds: float, position: str, avoid: Toast | None = None) -> None:
        """spec: kind / stem / name / state=[(文字, 种类)] / rings=[(标签, 百分比, 充电中)]"""
        self._style()
        self.art.set_stem(spec["kind"], spec["stem"])
        self.name.setText(spec["name"])
        rings = spec.get("rings", [])
        states = spec.get("state", [])
        if self.size_name == "大":
            self.state.set(states)
            while self.rings.count():
                w = self.rings.takeAt(0).widget()
                if w:
                    discard(w)
            for label, pct, charging in rings:
                self.rings.addWidget(self._ring(label, pct, charging))
            self.rings_box.setVisible(bool(rings))
        else:
            # 电量写成一行：「耳机 75% · 备用电池 100%」；没有电池的（键盘）写状态（「有线 · 配置 1」）
            parts = [f"{label} {pct}%" + ("（充电中）" if charging else "") for label, pct, charging in rings if pct is not None]
            extra = [s[0] for s in states if s and s[0] != "已连接"]
            if self.size_name == "迷你":
                self.name.setMinimumWidth(min(240, self.name.sizeHint().width()))  # 挤的时候先省略后面的状态，设备名写全
                # 有电量写电量；没有（键盘 / 麦克风）写最具体的那个状态（「配置 1 日常打字」而不是「有线」）
                self.value.setText(f"{rings[0][1]}%" if rings and rings[0][1] is not None else (extra[-1] if extra else "已连接"))
            else:
                self.state.set(states[:2])  # 徽章放前两个状态（已连接 · 降噪 / 有线 …），电量另起一行
                self.value.setText(" · ".join(parts or [s[0] for s in states[2:] if s]))
                self.value.setVisible(bool(self.value.text()))
        self.when.setText(time.strftime("%H:%M"))
        self.setAccessibleName(f"{spec['name']} 已连接")
        self.layout().activate()
        self.adjustSize()
        self._present(position, seconds, avoid)


class QLabelIcon(QWidget):
    """Toast 左侧的图标：成功 = 程序的像素「P」logo（2026-12-01 换掉了旧版的黄圆鼠标图案）；失败 / 警告 = 红圆「!」。"""

    def __init__(self, parent=None, size: int = 40) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.ok = True

    def set(self, ok: bool) -> None:
        self.ok = ok
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.ok:
            dpr = self.devicePixelRatioF()
            pm = icon_pixmap(max(16, round(self.width() * dpr)))  # 按物理像素画，像素图标不发糊
            pm.setDevicePixelRatio(dpr)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF(0, 0, self.width(), self.height()), pm, QRectF(pm.rect()))
            return
        p.scale(self.width() / 40, self.height() / 40)  # 按 40 像素画，缩放到迷你 / 标准的大小
        p.setPen(Qt.NoPen)
        p.setBrush(ERR)
        p.drawEllipse(QRectF(2, 2, 36, 36))
        p.setPen(QPen(QColor("white"), 3.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(20, 11, 20, 23)
        p.drawPoint(20, 29)


# ============================================================
#  通用小组件
# ============================================================
class Page(ScrollArea):
    """一页 = 一块面板（和场景页同一套）：44 号大标题和第二行小字固定在上面，下面的内容自己滚。
    内容里不再放卡片：各块之间只用细线隔开。第二行右边放这一页的按钮（title_row）。"""
    SIDE, HEAD = 20, 122   # 面板离窗口边；标题区高度（和场景页的「全部设置」一样）
    GUTTER = 10            # 视口左边多留一点：悬停底、选中框可以往外探出，文字仍和标题对齐

    def __init__(self, name: str, title: str, subtitle: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.top = 0       # 面板上边（设备页上面还有一排设备）
        self.back = PanelBack(self)
        self.back.set_name(title)
        self.view = QWidget(self)
        self.view.setObjectName("view")
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea{background:transparent;border:none}"
                           "#view{background:transparent}")
        self.vbox = QVBoxLayout(self.view)
        self.vbox.setContentsMargins(self.GUTTER, 0, 16, tk.S3)
        self.vbox.setSpacing(tk.S2)
        self.head = QWidget(self)
        self.title_row = QHBoxLayout(self.head)
        self.title_row.setContentsMargins(0, 0, 0, 0)
        self.title_row.setSpacing(tk.S3)
        self.sub = FitCaption(self.head)
        self.sub.setFont(tk.font(tk.F_BODY, base=self.sub.font()))
        self.sub.setTextColor(tk.color("text2", dark=False), tk.color("text2", dark=True))
        self.sub.setText(subtitle)
        self.title_row.addWidget(self.sub)
        self.title_row.addStretch(1)
        self.back.lower()
        self.set_top(0)

    def set_top(self, top: int) -> None:
        """面板从多高开始（设备页：让出上面那排设备）。"""
        self.top = top
        self.view_inset = (self.SIDE + ScenePanel.PAD - self.GUTTER, top + self.HEAD, self.SIDE + 10, tk.S3)
        self.setViewportMargins(*self.view_inset)
        self._place_head()

    rail: QWidget | None = None

    def set_rail(self, rail: QWidget) -> None:
        self.rail = rail
        self.set_top(DeviceStrip.TILE_H + DeviceStrip.GAP)
        rail.raise_()

    def set_title(self, text: str, turn: int = 0) -> None:
        self.back.set_name(text, turn)

    def _place_head(self) -> None:
        r = self.rect().adjusted(self.SIDE, self.top, -self.SIDE, 0)
        self.back.setGeometry(r)
        if self.rail is not None:  # 比面板上边多探下去一截：选中的那块要盖住接缝和面板的圆角
            self.rail.setGeometry(self.SIDE, 0, r.width(), self.top + tk.R_WALL)
        pad = ScenePanel.PAD
        self.head.setGeometry(r.x() + pad, r.y() + 78, max(0, r.width() - 2 * pad), 36)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "head"):
            self._place_head()


class ResponsiveColumns(QWidget):
    """按真实内容宽度切换两栏 / 单栏；保留原控件和焦点，不重建数据。"""
    split_changed = Signal(bool)

    def __init__(self, breakpoint: int, parent=None):
        super().__init__(parent)
        self.breakpoint = breakpoint
        self._split = None
        self.box = QHBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(tk.S4)
        self.left, self.right = QWidget(self), QWidget(self)
        self.left_box, self.right_box = QVBoxLayout(self.left), QVBoxLayout(self.right)
        for layout in (self.left_box, self.right_box):
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(tk.S2)
            layout.setAlignment(Qt.AlignTop)
        self.box.addWidget(self.left)
        self.box.addWidget(self.right)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "box"):
            return
        split = self.width() >= self.breakpoint
        if split != self._split:
            self._split = split
            self.box.setDirection(QBoxLayout.LeftToRight if split else QBoxLayout.TopToBottom)
            self.box.setStretch(0, 1 if split else 0)
            self.box.setStretch(1, 1 if split else 0)
            self.split_changed.emit(split)


def switch(parent, checked: bool, on: str = "开", off: str = "关") -> SwitchButton:
    sw = SwitchButton(parent, on, off)  # 和系统一样：「开 / 关」在开关左边
    sw.setChecked(checked)
    return sw


class JoinedSettingCard(SettingCard):
    """同组仅首尾保留外圆角；控件、信号和内容仍沿用原 SettingCard。"""
    def __init__(self, icon, title, content=None, parent=None):
        super().__init__(icon, title, content, parent)
        self.setProperty("groupPosition", "single")
        self.titleLabel.setFont(tk.font(tk.F_BODY))
        self.titleLabel.setMinimumHeight(tk.L_BODY)
        self.contentLabel.setFont(tk.font(tk.F_CAPTION))
        self.contentLabel.setMinimumHeight(tk.L_CAPTION)
        self.vBoxLayout.setSpacing(tk.S1)
        qconfig.themeChangedFinished.connect(self._update_text_colors)
        self._update_text_colors()

    def enable_wrap(self):
        """设置双栏中说明随可用宽度换行，不缩小字号或裁掉文字。"""
        self._wrapped = True
        self._wrap_timer = QTimer(self)
        self._wrap_timer.setSingleShot(True)
        self._wrap_timer.timeout.connect(self._update_wrapped_height)
        self.titleLabel.setWordWrap(not getattr(self, "_inline_badges", False))
        self.contentLabel.setWordWrap(True)
        for label in (self.titleLabel, self.contentLabel):
            if not (label is self.titleLabel and getattr(self, "_inline_badges", False)):
                label.setMinimumWidth(tk.S1)  # 徽章跟在标题后面的卡：标题保持完整宽度，放不下时藏的是徽章
            self.vBoxLayout.setAlignment(label, Qt.AlignmentFlag(0))
            label.installEventFilter(self)
        self.hBoxLayout.setStretch(2, 1)
        self.hBoxLayout.setStretch(4, 0)

    def eventFilter(self, obj, event):
        if (getattr(self, "_wrapped", False) and obj in (self.titleLabel, self.contentLabel)
                and event.type() in (QEvent.Resize, QEvent.FontChange)):
            self._wrap_timer.start(0)
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_wrapped", False):
            self._wrap_timer.start(0)

    def _update_wrapped_height(self):
        if self.width() < 300:
            return
        self.hBoxLayout.activate()
        title = max(tk.L_BODY, self.titleLabel.heightForWidth(self.titleLabel.width()))
        content = (max(tk.L_CAPTION, self.contentLabel.heightForWidth(self.contentLabel.width()))
                   if self.contentLabel.text() else 0)
        self.titleLabel.setFixedHeight(title)
        if content:
            self.contentLabel.setFixedHeight(content)
        height = max(70 if content else 50, title + content + (tk.S1 if content else 0) + tk.S6)
        if height != self.height():
            self.setFixedHeight(height)
            parent = self.parentWidget()
            if isinstance(parent, SettingCardGroup):
                parent.adjustSize()

    def _update_text_colors(self):
        self.titleLabel.setStyleSheet(f"color:{tk.css('text')};background:transparent;")
        self.contentLabel.setStyleSheet(f"color:{tk.css('text2')};background:transparent;")
        self.update()

    def paintEvent(self, event):
        if self.plain is not None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        position = self.property("groupPosition")
        path = QPainterPath()
        if position == "middle":
            path.addRect(rect)
        else:
            path.addRoundedRect(rect, tk.R_CARD, tk.R_CARD)
            square = QPainterPath()
            if position == "first":
                square.addRect(rect.adjusted(0, tk.R_CARD, 0, 0))
            elif position == "last":
                square.addRect(rect.adjusted(0, 0, 0, -tk.R_CARD))
            path = path.united(square)
        painter.setPen(QPen(tk.color("stroke"), 1))
        painter.setBrush(tk.color("card"))
        painter.drawPath(path)


class JoinedSettingCardGroup(SettingCardGroup):
    def __init__(self, title, parent=None):
        super().__init__(title, parent)
        self._joined_cards = []

    def addSettingCard(self, card):
        super().addSettingCard(card)
        if getattr(self, "wrap_contents", False):
            card.enable_wrap()
        if card not in self._joined_cards:
            self._joined_cards.append(card)
        cards = self._joined_cards
        for index, item in enumerate(cards):
            position = "single" if len(cards) == 1 else "first" if index == 0 else "last" if index == len(cards) - 1 else "middle"
            item.setProperty("groupPosition", position)
            item.update()


BADGE_KINDS = ("neutral", "accent", "ok", "warn", "bad")


class SettingSlider(Slider):
    """设置行里的滑块。右边开关关着（不修改 / 跟随）时变灰、不能拖（还是主题色的话看着像已生效）；
    滚轮只在点过它（有焦点）之后才调值：滚动页面时光标经过滑块，不会误改设置。"""

    def __init__(self, orientation=Qt.Horizontal, parent=None) -> None:
        super().__init__(orientation, parent)
        self.setFocusPolicy(Qt.StrongFocus)

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == QEvent.EnabledChange:
            self.handle.setVisible(self.isEnabled())  # 灰的时候自己画一个灰色圆钮
            self.update()

    def wheelEvent(self, e) -> None:
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()  # 交给外面的滚动区域

    def paintEvent(self, e) -> None:
        if self.isEnabled():
            super().paintEvent(e)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r, w = self.handle.width() / 2, self.width()
        p.setBrush(tk.color("track"))
        p.drawRoundedRect(QRectF(r, r - 2, w - r * 2, 4), 2, 2)
        span = self.maximum() - self.minimum()
        x = r + ((self.value() - self.minimum()) / span if span else 0) * (w - r * 2)
        dark = isDarkTheme()
        p.setBrush(QColor(255, 255, 255, 60) if dark else QColor(0, 0, 0, 60))  # 比轨道深一点，看得出位置，但明显是灰的
        p.drawRoundedRect(QRectF(r, r - 2, x - r, 4), 2, 2)
        p.setPen(QPen(tk.color("stroke2"), 1))
        p.setBrush(tk.color("card"))
        p.drawEllipse(QPointF(x, r), r - 1.5, r - 1.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 90) if dark else QColor(0, 0, 0, 90))
        p.drawEllipse(QPointF(x, r), 4, 4)


def mute_slider(sl: "SettingSlider", lbl, on: bool) -> None:
    """开关打开才能拖滑块；关着时滑块和数值一起变灰（显示的是跟随的值）。"""
    sl.setEnabled(on)
    if on:
        lbl.setTextColor(QColor(0, 0, 0), QColor(255, 255, 255))
    else:
        lbl.setTextColor(tk.color("text3", dark=False), tk.color("text3", dark=True))


class Badge(QWidget):
    """小徽章：把状态 / 提示做成一块一块的，代替长句说明。
    kind：neutral 普通 · accent 主题色（本场景设置的值）· ok 成功 · warn 跳过 / 提醒 · bad 失败。"""

    def __init__(self, text: str = "", kind: str = "neutral", parent=None, dot: bool = False) -> None:
        super().__init__(parent)
        self.kind, self.dot = kind, dot
        self.setFont(tk.font(tk.F_CAPTION, base=self.font()))
        self.set(text, kind)

    def set(self, text: str, kind: str | None = None, tip: str = "") -> None:
        self.text = text
        if kind:
            self.kind = kind
        fm = QFontMetricsF(self.font())
        self.full_w = int(fm.horizontalAdvance(text)) + (24 if self.dot else 14)
        self.setFixedSize(self.full_w, 20)
        self.setToolTip(tip)
        self.setAccessibleName(text)
        self.update()

    def _colors(self) -> tuple[QColor, QColor]:
        dark = isDarkTheme()
        if self.kind == "accent":  # 浅黄底 + 深琥珀字（黄字在浅色底上看不清）
            return tk.color("accent_bg"), tk.color("accent_text")
        if self.kind in ("ok", "warn", "bad"):
            c = tk.color(self.kind)
            bg = QColor(c)
            bg.setAlpha(46 if dark else 26)
            return bg, c
        return tk.color("sel"), tk.color("text2")

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg, fg = self._colors()
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 4, 4)
        x = 7.0
        if self.dot:
            p.setBrush(fg)
            p.drawEllipse(QRectF(x, r.height() / 2 - 3, 6, 6))
            x += 10
        p.setPen(fg)
        w = r.width() - x - 6
        text = self.text if w >= QFontMetricsF(self.font()).horizontalAdvance(self.text) - 1 else \
            QFontMetricsF(self.font()).elidedText(self.text, Qt.ElideRight, w)
        p.drawText(QRectF(x, 0, w, r.height()), Qt.AlignLeft | Qt.AlignVCenter, text)


class BadgeRow(QWidget):
    """一排徽章。set([(文字, 种类), ...]) 或 (文字, 种类, 提示[, 是否带点])。
    自己排版：从左往右放，放不下的整块藏起来（不重叠、不撑宽父控件），全部内容在悬停提示里。"""
    GAP = 4
    SQUEEZE = 56  # squeeze 时：剩下的地方至少这么宽才放缩短的徽章

    def __init__(self, parent=None, squeeze: bool = False) -> None:
        super().__init__(parent)
        self.squeeze = squeeze  # 放不下的那个缩短、末尾省略，而不是整块藏掉（提示卡没有悬停提示，藏了就看不到了）
        self.badges: list[Badge] = []
        self._n = 0
        self.setFixedHeight(20)

    def set(self, items) -> None:
        items = [i for i in items if i and i[0]]
        while len(self.badges) < len(items):
            self.badges.append(Badge("", parent=self))
        for b, it in zip(self.badges, items):
            b.dot = bool(it[1] in ("ok", "warn", "bad") and len(it) > 3 and it[3])
            b.set(it[0], it[1], it[2] if len(it) > 2 else "")
        for b in self.badges[len(items):]:
            b.hide()
        self._n = len(items)
        self.setToolTip("\n".join(i[0] + (f"：{i[2]}" if len(i) > 2 and i[2] else "") for i in items))
        self.setVisible(bool(items))
        self.updateGeometry()
        self._place()

    def sizeHint(self) -> QSize:
        w = sum(b.full_w for b in self.badges[:self._n]) + self.GAP * max(0, self._n - 1)
        return QSize(w, 20)

    def minimumSizeHint(self) -> QSize:
        if getattr(self, "shrink_to_zero", False):  # 跟在标题后面的徽章：空间不够时可以全藏起来
            return QSize(0, 20)
        return QSize(self.badges[0].width() if self._n else 0, 20)

    def _place(self) -> None:
        x = 0
        for i, b in enumerate(self.badges[:self._n]):
            if self.squeeze:
                b.setFixedWidth(b.full_w)
                if x + b.width() > self.width() and self.width() - x >= self.SQUEEZE:
                    b.setFixedWidth(self.width() - x)
            fits = x + b.width() <= self.width()
            b.setVisible(fits)
            if fits:
                b.move(x, 0)
                x += b.width() + self.GAP
            else:
                for rest in self.badges[i:self._n]:
                    rest.hide()
                break

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()


def card_badges(card: SettingCard) -> BadgeRow:
    """在设置卡标题下面插一排徽章（代替说明文字）。"""
    row = BadgeRow(card)
    card.vBoxLayout.insertSpacing(1, 3)
    card.vBoxLayout.insertWidget(2, row, 0, Qt.AlignLeft)
    card.contentLabel.hide()
    card.setFixedHeight(70)
    return row


def setting_card(icon, title: str, content: str, widget: QWidget, parent) -> SettingCard:
    card = JoinedSettingCard(icon, title, content, parent)
    card.hBoxLayout.addWidget(widget, 0, Qt.AlignRight | Qt.AlignVCenter)
    card.hBoxLayout.addSpacing(16)
    return card


def badge_card(badges, icon, title: str, tip: str, widget: QWidget, parent) -> SettingCard:
    """设置卡：徽章跟在标题同一行（卡片保持单行高度，和没徽章的卡一样高），完整说明放在悬停提示里。"""
    card = setting_card(icon, title, None, widget, parent)
    card._inline_badges = True
    row = BadgeRow(card)
    line = QHBoxLayout()
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(tk.S2)
    card.vBoxLayout.removeWidget(card.titleLabel)
    # 标题永远完整显示；空间不够时被裁掉的是右边的徽章，不是标题
    card.titleLabel.setMinimumWidth(int(card.titleLabel.fontMetrics().horizontalAdvance(title)) + 2)
    card.titleLabel.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
    row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)  # 占满标题右边剩下的宽度，放不下的徽章自动藏起
    row.shrink_to_zero = True
    line.addWidget(card.titleLabel, 0, Qt.AlignVCenter)
    line.addWidget(row, 1, Qt.AlignVCenter)
    card.vBoxLayout.insertLayout(0, line)
    row.set(badges)
    if tip:
        card.setToolTip(tip)
        card.installEventFilter(ToolTipFilter(card, 300))
    return card


def head_text(title: str, hint: str = "") -> str:
    """分组标题 + 同一行的灰色小字提示。"""
    return title + (f"  <span style='font-weight:400;font-size:{tk.F_CAPTION}px;color:gray'>{hint}</span>" if hint else "")


# ============================================================
# 动效（2026-12-04）：动效只用来说明「什么变了」，时长只用 tk.T_*，可被打断，系统「减少动画」时直接到位。
# 不用 QGraphicsEffect（文字发虚）：淡入淡出都在自绘控件里用 setOpacity 画。
# ============================================================
def mix_color(a: QColor, b: QColor, t: float) -> QColor:
    """两个颜色按 t（0~1）混合，含透明度。"""
    t = max(0.0, min(1.0, t))
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t), round(a.alpha() + (b.alpha() - a.alpha()) * t))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def discard(w: QWidget) -> None:
    """重建一块内容时丢掉旧控件。deleteLater 要等下一轮事件循环才真删，先藏起来，免得和新的叠在一起。"""
    w.hide()
    w.deleteLater()


class Tween(QObject):
    """补间一个数（悬停进度 0~1、指示块位置、电量条长度……），每一帧调 on_step（默认 owner.update）。
    to() 中途被打断时从当前值接着走，不跳回起点；窗口没显示 / 系统「减少动画」时直接到位（后台不耗资源）。"""

    def __init__(self, owner: QWidget, value: float = 0.0, ms: int = tk.T_NORMAL,
                 curve: QEasingCurve | None = None, on_step=None) -> None:
        super().__init__(owner)
        self.owner = owner
        self.value = self.target = float(value)
        self.ms = ms
        self.on_step = on_step or owner.update
        self.anim = QVariantAnimation(self)
        self.anim.setEasingCurve(curve if curve is not None else tk.ease_out())
        self.anim.valueChanged.connect(self._step)

    def _step(self, v) -> None:
        self.value = float(v)
        self.on_step()

    def running(self) -> bool:
        return self.anim.state() == QVariantAnimation.Running

    def jump(self, value: float) -> None:
        self.anim.stop()
        self.value = self.target = float(value)
        self.on_step()

    def to(self, target: float, ms: int | None = None, start: float | None = None) -> None:
        target = float(target)
        if start is None and target == self.target:
            return
        self.anim.stop()
        self.target = target
        if start is not None:
            self.value = float(start)
        d = tk.motion_duration(self.ms if ms is None else ms)
        win = self.owner.window()
        if not d or not win.isVisible() or win.isMinimized() or self.value == target:
            self.jump(target)
            return
        # 停住的动画改终值时 Qt 会立刻发出终值（等于直接跳到终点），配置期间先不收信号
        self.anim.blockSignals(True)
        self.anim.setStartValue(self.value)
        self.anim.setEndValue(target)
        self.anim.setDuration(d)
        self.anim.blockSignals(False)
        if start is not None:
            self.on_step()  # 从指定起点开始：这一帧就画起点
        self.anim.start()


class FlashOverlay(QWidget):
    """刚变成「正在用」的一行 / 一块：盖一层淡黄底 + 品牌黄细边，1 秒褪掉（和最近切换新行、状态卡同一种提示）。
    只给真实变化用（读到设备换了配置），不挡鼠标，褪完自己删掉。用 flash_widget(控件)。"""

    def __init__(self, target: QWidget, radius: float = tk.R_CARD) -> None:
        super().__init__(target)
        self.radius = radius
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(target.rect())
        self._tw = Tween(self, 1.0, tk.T_SETTLE, QEasingCurve(QEasingCurve.InQuad), on_step=self._step)
        self._tw.anim.finished.connect(self.deleteLater)  # 最后一帧发出时动画还算在跑：结束信号里再删

    def _step(self) -> None:
        self.update()
        if self._tw.value <= 0.0 and not self._tw.running():
            self.deleteLater()

    def start(self) -> None:
        self.show()
        self.raise_()
        self._tw.to(0.0, start=1.0)

    def paintEvent(self, e) -> None:
        k = self._tw.value
        if k <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        # 只给底色染黄、字的深浅不变：浅色正片叠底（白底变黄、黑字还是黑），深色滤色（深底变琥珀、白字还是白）
        dark = isDarkTheme()
        p.setCompositionMode(QPainter.CompositionMode_Screen if dark else QPainter.CompositionMode_Multiply)
        p.setOpacity(k)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("accent_bg"))
        p.drawRoundedRect(r, self.radius, self.radius)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setPen(QPen(QColor(tk.BRAND), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, self.radius, self.radius)


def flash_widget(target: QWidget, radius: float = tk.R_CARD) -> None:
    """target 亮一下再褪掉；窗口没显示 / 系统减少动画时什么也不做。"""
    win = target.window()
    if not target.isVisible() or not win.isVisible() or not tk.motion_duration(tk.T_SETTLE):
        return
    for old in target.findChildren(FlashOverlay, options=Qt.FindDirectChildrenOnly):
        old.deleteLater()
    FlashOverlay(target, radius).start()


class SelectionSlide(QObject):
    """列表换选中项时，灰底 + 黄竖条从旧行滑到新行（场景列表；和侧栏竖条、设备切换条一样）。
    滑的时候 delegate 不画选中行的底和竖条（delegate.slide_running()），由这里在列表画内容之前画一块移动的。"""

    def __init__(self, lst, delegate) -> None:
        super().__init__(lst)
        self.lst, self.d = lst, delegate
        self._row = lst.currentRow()
        self._from: QRectF | None = None
        self.tw = Tween(lst, 1.0, tk.T_PAGE, tk.ease_move(), on_step=lst.viewport().update)
        delegate.slide_running = self.tw.running
        lst.currentRowChanged.connect(self._changed)
        lst.viewport().installEventFilter(self)

    def _rect(self, row: int) -> QRectF | None:
        if row < 0:
            return None
        r = QRectF(self.lst.visualRect(self.lst.model().index(row, 0)))
        return None if r.isEmpty() else r

    def current_rect(self) -> QRectF | None:
        to = self._rect(self._row)
        if to is None or self._from is None or not self.tw.running():
            return to
        t = self.tw.value
        f = self._from
        return QRectF(lerp(f.x(), to.x(), t), lerp(f.y(), to.y(), t),
                      lerp(f.width(), to.width(), t), lerp(f.height(), to.height(), t))

    def _changed(self, row: int) -> None:
        start = self.current_rect()  # 滑到一半又换了：从现在的位置接着滑
        self._row = row
        if start is None or row < 0 or self.lst.busy():
            self._from = None
            self.tw.jump(1.0)
            return
        self._from = start
        self.tw.to(1.0, start=0.0)

    def eventFilter(self, obj, ev) -> bool:
        if ev.type() == QEvent.Paint and self.tw.running() and not self.lst.busy():
            r = self.current_rect()
            if r is not None:
                m = getattr(self.d, "margin", 2)
                r = r.adjusted(0, m, 0, -m)
                p = QPainter(obj)
                p.setRenderHint(QPainter.Antialiasing)
                p.setPen(Qt.NoPen)
                p.setBrush(ui_kit.pal("selected_hover" if self.d.hoverRow == self._row else "selected"))
                p.drawRoundedRect(r, 5, 5)
                ph = round(0.257 * r.height())
                p.setBrush(themeColor())
                p.drawRoundedRect(QRectF(0, r.y() + ph, 3, r.height() - 2 * ph), 1.5, 1.5)
                p.end()
        return False


class SwapLabel(QWidget):
    """一行文字：换成新内容时旧的往上淡出、新的从下面升上来（T_ENTER，tk.RISE）。放不下时末尾省略。
    接口和 ui_kit 的标签一样：text / setText / setTextColor(浅, 深)；从「—」或空换成内容（刚读到）不播。"""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self._text, self._old = str(text), ""
        self._colors: tuple[QColor, QColor] | None = None
        self._pending = ""
        self.tw = Tween(self, 1.0, tk.T_ENTER)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def text(self) -> str:
        return self._text

    def setText(self, text) -> None:
        text = str(text)
        if text == self._text:
            return
        old, self._text = self._text, text
        self.updateGeometry()
        if old not in ("", "—") and text:
            self._old = old
            self.tw.to(1.0, start=0.0)
        else:
            self.tw.jump(1.0)
        self.update()

    def swap_from(self, old: str) -> None:
        """新建的标签替换掉旧的那一格：显示出来时从旧内容换过来。"""
        if old not in ("", "—") and old != self._text:
            self._pending = old

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self._pending:
            self._old, self._pending = self._pending, ""
            self.tw.to(1.0, start=0.0)

    def setTextColor(self, light, dark) -> None:
        self._colors = (QColor(light), QColor(dark))
        self.update()

    def _color(self) -> QColor:
        if self._colors is None:
            return tk.color("text")
        return self._colors[1 if isDarkTheme() else 0]

    def _box(self, text: str) -> QRectF:
        """和 QLabel 一样量（含中文退回字体的行高），换成它以后布局不跳。"""
        return QFontMetricsF(self.font()).boundingRect(QRectF(0, 0, 4000, 4000), int(Qt.AlignLeft | Qt.AlignVCenter),
                                                      text or " ")

    def sizeHint(self) -> QSize:
        b = self._box(self._text)
        return QSize(math.ceil(b.width()) + 2, math.ceil(b.height()))

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        return QSize(min(hint.width(), math.ceil(self._box("…").width() * 4)), hint.height())

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(self.font())
        p.setPen(self._color())
        fm = QFontMetricsF(self.font())
        w, h = self.width(), self.height()
        align = Qt.AlignLeft | Qt.AlignVCenter
        t = self.tw.value
        rise = tk.RISE
        if t < 1.0 and self._old:
            p.setOpacity(1.0 - t)
            p.drawText(QRectF(0, -rise * t, w, h), align, fm.elidedText(self._old, Qt.ElideRight, w))
            p.setOpacity(t)
            p.drawText(QRectF(0, rise * (1.0 - t), w, h), align, fm.elidedText(self._text, Qt.ElideRight, w))
            return
        p.drawText(QRectF(0, 0, w, h), align, fm.elidedText(self._text, Qt.ElideRight, w))


class RevealOverlay(QWidget):
    """卡片依次飞入（换页、换场景、从托盘打开窗口）：每块错开 tk.STAGGER，从下面 tk.RISE_PAGE 升上来并淡入（T_PAGE）。
    先给每块截图，盖一层页面底色，按进度画截图，播完删掉自己；不接鼠标，播放时照常能点；一滚动就提前结束。
    delay：开头先空着（从托盘打开时等 Windows 自己的开窗动画）。MAX 块以后的和最后一块一起出来。
    revealed：真控件开始露出来（或提前结束）时发一次；页面里自己的入场动画等它再播，不然在遮罩底下就播完了。"""
    MAX = 12
    revealed = Signal()

    def __init__(self, viewport: QWidget, items: list[tuple[QPixmap, QPointF]], bg: QColor, delay: int = 0) -> None:
        super().__init__(viewport)
        self.viewport = viewport
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)  # 整块盖住：Qt 不用再画下面被盖住的页面
        self.setGeometry(viewport.rect())
        self.bg = QColor(bg)
        self.items = items  # [(截图, 在视口里的位置)]；空 = 先只盖底色，等 set_items
        self.curve = tk.ease_out()
        self.delay = delay
        self.now = 0.0
        self.total = 0
        self._flat: QPixmap | None = None  # 淡出用：停稳后的整幅画面（底色 + 所有卡片）
        # 自己走时钟：每帧最多前进 34 毫秒。新页第一次画很慢（会卡一下）时动画变慢，不会直接跳过一半
        self.clock = QElapsedTimer()
        self.ticker = QTimer(self, interval=16, timeout=self._advance)
        viewport.installEventFilter(self)
        self.raise_()
        self.show()
        if items:
            self.set_items(items)

    def set_items(self, items: list, bg: QColor | None = None) -> None:
        self.items = items
        if bg is not None:
            self.bg = QColor(bg)
        if not items:
            self.finish()
            return
        n = min(len(items), self.MAX)
        self.total = self.delay + tk.T_PAGE + tk.STAGGER * max(0, n - 1)
        self.fade = tk.T_NORMAL  # 最后整块淡出、露出真的控件：截图和真控件的文字抗锯齿略有不同，硬切换会闪一下
        self.clock.start()
        self.ticker.start()
        self.update()

    def running(self) -> bool:
        return self.ticker.isActive()

    def _advance(self) -> None:
        self.now += min(34, self.clock.restart())
        if self.now >= self.total and self.testAttribute(Qt.WA_OpaquePaintEvent):
            self.setAttribute(Qt.WA_OpaquePaintEvent, False)  # 开始淡出：下面的真控件要画出来
            self._announce()
        self.update()
        if self.now >= self.total + self.fade:
            self.finish()

    def _announce(self) -> None:
        if not getattr(self, "_announced", False):
            self._announced = True
            self.revealed.emit()

    def finish(self) -> None:
        if getattr(self, "_done", False):
            return
        self._done = True
        self._announce()
        try:
            self.viewport.removeEventFilter(self)
        except RuntimeError:
            pass
        self.ticker.stop()
        self.hide()
        self.deleteLater()

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.Wheel or (e.type() == QEvent.Resize and self.items):  # 滚动 / 窗口变了：截图对不上，直接显示真内容
            QTimer.singleShot(0, self.finish)
        return False

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        dpr = self.devicePixelRatioF() or 1.0
        if self.total and self.now >= self.total:
            # 淡出：先合成一整幅再统一变透明。底色和卡片各自半透明地叠，中途内容会淡掉四分之一，看着像闪一下
            if self._flat is None:
                self._flat = QPixmap(math.ceil(self.width() * dpr), math.ceil(self.height() * dpr))
                self._flat.setDevicePixelRatio(dpr)
                self._flat.fill(self.bg)
                q = QPainter(self._flat)
                for pm, pos in self.items:
                    q.drawPixmap(pos, pm)
                q.end()
            p.setOpacity(max(0.0, 1.0 - (self.now - self.total) / max(1, self.fade)))
            p.drawPixmap(0, 0, self._flat)
            return
        p.fillRect(self.rect(), self.bg)
        for i, (pm, pos) in enumerate(self.items):
            t = max(0.0, min(1.0, (self.now - self.delay - min(i, self.MAX - 1) * tk.STAGGER) / tk.T_PAGE))
            if t <= 0:
                continue
            k = self.curve.valueForProgress(t)
            p.setOpacity(min(1.0, k * 1.4))
            dy = round(tk.RISE_PAGE * (1.0 - k) * dpr) / dpr  # 对齐物理像素：截图不被重采样，最后一格正好落在原位
            p.drawPixmap(pos + QPointF(0, dy), pm)


def reveal_targets(layout, viewport: QWidget) -> list[QWidget]:
    """页面布局里看得见的各块（展台卡片网格拆成一张张卡片），按从上到下、从左到右排好。"""
    out: list[QWidget] = []

    def walk(lay) -> None:
        for i in range(lay.count()):
            it = lay.itemAt(i)
            w = it.widget()
            if w is not None:
                if not w.isVisible():
                    continue
                if isinstance(w, TileGrid):
                    out.extend(t for t in w.tiles.values() if t.isVisible())
                else:
                    out.append(w)
            elif it.layout() is not None:
                walk(it.layout())

    walk(layout)
    vr = viewport.rect()
    out = [w for w in out if QRect(w.mapTo(viewport, QPoint(0, 0)), w.size()).intersects(vr)]
    out.sort(key=lambda w: (w.mapTo(viewport, QPoint(0, 0)).y() // 8, w.mapTo(viewport, QPoint(0, 0)).x()))
    return out


class Chevron(QWidget):
    """展开卡右边的箭头：收起朝下，展开转成朝上（照 Win11 展开卡）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(32, 32)
        self.up = False
        self.angle = 0.0  # 展开动画时由 ExpandCard 设中间角度

    def set_up(self, up: bool) -> None:
        self.up = up
        self.angle = 180.0 if up else 0.0
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.translate(16, 16)
        if self.angle:
            p.rotate(self.angle)
        FIF.CHEVRON_DOWN_MED.render(p, QRectF(-6, -6, 12, 12))


def still_pressed() -> bool:
    """鼠标左键还按着：这时的「离开」不作废点击，松开时再看还在不在上面。
    屏幕上有别的程序的透明穿透层时，Windows 会在按下和松开之间误发一次离开，那一块就怎么点都没反应。"""
    return bool(QApplication.mouseButtons() & Qt.LeftButton)


class ExpandCard(JoinedSettingCard):
    """能展开的设置卡（Win11「设置」的展开卡）：收起时标题下面用徽章做摘要，点整张卡展开 / 收起 body。"""

    def __init__(self, icon, title: str, body: QWidget, parent) -> None:
        super().__init__(icon, title, None, parent)
        self.body = body
        self.expanded = False
        self._hover = self._down = False
        self.chevron = Chevron(self)
        self.hBoxLayout.addWidget(self.chevron, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.hBoxLayout.addSpacing(10)
        self.badges = card_badges(self)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleDescription("已收起")
        body.hide()
        self._hv = Tween(self, 0.0, tk.T_FAST)
        self._open = Tween(self, 0.0, tk.T_NORMAL, on_step=self._open_step)  # 点开：内容往下展开、箭头转过去

    def set_expanded(self, on: bool, animate: bool = False) -> None:
        """animate：用户点开 / 收起时播动画；程序里换场景、恢复状态时直接到位。"""
        self.expanded = bool(on)
        self.chevron.up = self.expanded
        self.setAccessibleDescription("已展开" if self.expanded else "已收起")
        if self.expanded:
            self.body.show()
        if animate:
            self._open.to(1.0 if self.expanded else 0.0, tk.T_NORMAL if self.expanded else tk.T_FAST)
        else:
            self._open.jump(1.0 if self.expanded else 0.0)

    def _open_step(self) -> None:
        v = self._open.value
        self.chevron.angle = 180.0 * v
        self.chevron.update()
        if v >= 1.0:
            self.body.setMaximumHeight(16777215)
        elif v <= 0.0 and not self.expanded:
            self.body.hide()
            self.body.setMaximumHeight(16777215)
        else:
            self.body.setMaximumHeight(max(1, round(self.body.sizeHint().height() * v)))

    def toggle(self) -> None:
        self.set_expanded(not self.expanded, animate=True)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._down = True  # 接住按下事件，松开才会发到这里
            self.update()
        else:
            super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        was, self._down = self._down, False
        self.update()
        if was and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.toggle()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not e.isAutoRepeat():
                self.toggle()
            return
        super().keyPressEvent(e)

    def enterEvent(self, e) -> None:
        self._hover = True
        self._hv.to(1.0, tk.T_FAST)
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover = False
        self._down = self._down and still_pressed()
        self._hv.to(0.0, tk.T_NORMAL)
        self.update()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        hv = self._hv.value
        if not (hv > 0 or self._down or self.hasFocus()):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        if self._down or hv > 0:
            p.setOpacity(1.0 if self._down else hv)
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("sel" if self._down else "hover"))
            p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)
            p.setOpacity(1.0)
        if self.hasFocus():
            p.setPen(QPen(themeColor(), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)


class WarnBar(QFrame):
    """页面里的提醒条（照 WinUI InfoBar「警告」）。"""

    def __init__(self, title: str, text: str, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 11, 16, 11)
        lay.setSpacing(12)
        icon = IconWidget(InfoBarIcon.WARNING, self)
        icon.setFixedSize(16, 16)
        lay.addWidget(icon, 0, Qt.AlignVCenter)
        self.title_lbl = StrongBodyLabel(title, self)
        lay.addWidget(self.title_lbl, 0, Qt.AlignVCenter)
        self.text_lbl = BodyLabel(text, self)
        self.text_lbl.setWordWrap(True)
        lay.addWidget(self.text_lbl, 1, Qt.AlignVCenter)
        self.setAccessibleName(f"{title}：{text}")

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(tk.color("stroke"), 1))
        p.setBrush(tk.color("warn_bg"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), tk.R_CARD, tk.R_CARD)


def group(title: str, parent, *, wrap: bool = False) -> SettingCardGroup:
    """设置分组：标题用 14px 半粗（Win11「设置」的分组标题），和卡片间距 8。"""
    g = JoinedSettingCardGroup(title, parent)
    g.wrap_contents = wrap
    g.cardLayout.setSpacing(tk.GROUP_GAP)
    setFont(g.titleLabel, tk.F_BODY, QFont.DemiBold)
    g.titleLabel.adjustSize()
    g.vBoxLayout.itemAt(1).changeSize(0, tk.S2)
    g.vBoxLayout.setContentsMargins(0, tk.S3, 0, 0)
    # 高度按内容：两栏等高时多出来的高度不平摊进每个分组底部（设置页右栏「快捷键」「关于」下面空一截）
    g.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    return g


def caption(text: str, parent) -> CaptionLabel:
    lbl = CaptionLabel(text, parent)
    lbl.setFont(tk.font(tk.F_CAPTION, base=lbl.font()))
    lbl.setMinimumHeight(tk.L_CAPTION)
    lbl.setTextColor(tk.color("text2", dark=False), tk.color("text2", dark=True))
    return lbl


class FitCaption(_FitText, CaptionLabel):
    """说明小字（「更新于 …」这类次要信息）。"""


class FitName(_FitText, StrongBodyLabel):
    """设备名这类可能很长的名字。"""


def fit_caption(parent, text: str = "") -> FitCaption:
    lbl = FitCaption(parent)
    lbl.setFont(tk.font(tk.F_CAPTION, base=lbl.font()))
    lbl.setMinimumHeight(tk.L_CAPTION)
    lbl.setTextColor(tk.color("text2", dark=False), tk.color("text2", dark=True))
    lbl.setText(text)
    return lbl


class BatteryGlyph(QWidget):
    """小电池图标 + 百分比（充电时绿色、低电量时红色）。"""

    def __init__(self, parent=None, text: bool = True) -> None:
        super().__init__(parent)
        self.pct: int | None = None
        self.charging = False
        self.text = text
        text_width = int(QFontMetricsF(tk.numeric_font(tk.F_BODY, base=self.font())).horizontalAdvance("100%")) + tk.S1
        self.setFixedSize(max(64, 30 + text_width) if text else 26, 20)

    def set(self, pct: int | None, charging: bool = False) -> None:
        self.pct, self.charging = pct, charging
        self.setToolTip("" if pct is None else f"电量 {pct}%" + ("，充电中" if charging else ""))
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fg = tk.color("text2")
        body = QRectF(1.5, 5.5, 20, 10)
        p.setPen(QPen(fg, 1.3))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body, 2.5, 2.5)
        p.setPen(Qt.NoPen)
        p.setBrush(fg)
        p.drawRoundedRect(QRectF(22.4, 8.5, 2, 4), 1, 1)
        if self.pct is not None:
            low = self.pct <= 20 and not self.charging
            c = tk.color("ok") if self.charging else tk.color("bad") if low else tk.color("text")
            p.setBrush(c)
            p.drawRoundedRect(QRectF(3.2, 7.2, max(1.5, 16.6 * self.pct / 100), 6.6), 1, 1)
        if self.text:
            p.setPen(tk.color("text"))
            f = tk.numeric_font(tk.F_BODY, base=self.font())
            p.setFont(f)
            p.drawText(QRectF(30, 0, self.width() - 30, self.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       "—" if self.pct is None else f"{self.pct}%")


class RateLadder(QWidget):
    """轮询率档位条：125 … 8K 七格，亮到当前档位。变化时滑动过去（167ms）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(4)
        self.setMinimumWidth(84)
        self._level = 0.0
        self.rate: int | None = None
        self.anim = QPropertyAnimation(self, b"level", self)
        self.anim.setDuration(tk.T_NORMAL)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)

    def _get(self) -> float:
        return self._level

    def _set(self, v: float) -> None:
        self._level = v
        self.update()

    level = Property(float, _get, _set)

    def set_rate(self, rate: int | None) -> None:
        self.rate = rate
        target = float(RATES.index(rate) + 1) if rate in RATES else 0.0
        self.anim.stop()
        if QApplication.instance().property("reduceMotion"):
            self._set(target)
            return
        self.anim.setStartValue(self._level)
        self.anim.setEndValue(target)
        self.anim.start()

    def finish_motion(self) -> None:
        self.anim.stop()
        self._set(float(RATES.index(self.rate) + 1) if self.rate in RATES else 0.0)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n, gap = len(RATES), 3
        w = (self.width() - gap * (n - 1)) / n
        on = tk.rate_color(self.rate)
        for i in range(n):
            r = QRectF(i * (w + gap), 0, w, self.height())
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("track"))
            p.drawRoundedRect(r, 2, 2)
            fill = max(0.0, min(1.0, self._level - i))
            if fill > 0:
                p.setBrush(on)
                p.drawRoundedRect(QRectF(r.left(), 0, w * fill, self.height()), 2, 2)


# ============================================================
#  产品展台（2026-12-01 用户选的效果图）：面板、产品图后面的柔光、落地阴影
# ============================================================
def paint_rule(p: QPainter, rect: QRectF) -> None:
    """一块内容的开头：上边一条细线。页面本身就是一块面板，里面的块不再画卡片（和场景页「全部设置」一样）。"""
    p.fillRect(QRectF(rect.x(), rect.y(), rect.width(), 1), tk.color("full_line"))


def paint_panel(p: QPainter, rect: QRectF, radius: float = tk.R_PANEL, fill: QColor | None = None) -> None:
    """能点、要和旁边分开的小块（一套配置、一个选项）：底色 + 很淡的细边。整块内容用 paint_rule。"""
    p.save()
    p.setPen(QPen(tk.color("panel_edge"), 1))
    p.setBrush(fill if fill is not None else tk.color("card"))
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.restore()


def paint_spot(p: QPainter, rect: QRectF, clip: QPainterPath | None = None) -> None:
    """产品图后面的光：竖向渐变底 + 中间偏上一团柔光（浅色主题是白光，深色是很淡的白）。"""
    p.save()
    if clip is not None:
        p.setClipPath(clip)
    g = QLinearGradient(QPointF(0, rect.top()), QPointF(0, rect.bottom()))
    g.setColorAt(0, tk.color("spot_top"))
    g.setColorAt(1, tk.color("spot_bottom"))
    p.fillRect(rect, g)
    c = rect.center()
    rg = QRadialGradient(QPointF(c.x(), rect.top() + rect.height() * 0.46), max(rect.width(), rect.height()) * 0.5)
    spot = tk.color("spot")
    rg.setColorAt(0, spot)
    end = QColor(spot)
    end.setAlpha(0)
    rg.setColorAt(1, end)
    p.fillRect(rect, rg)
    p.restore()


def is_photo(pix: QPixmap | None) -> bool:
    """产品图是不是带背景的实拍照（四个角不透明）：这种图铺满展台区，不放成小方块。"""
    if pix is None or pix.isNull():
        return False
    img = pix.toImage()
    w, h = img.width(), img.height()
    return all(img.pixelColor(x, y).alpha() > 240 for x, y in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)))


def solid_box(pix: QPixmap) -> QRect:
    """产品图里真正有东西的范围：各家官网图四周的透明留白不一样，裁掉以后大小、阴影、对齐才一致。"""
    img = pix.toImage()
    small = img.scaled(160, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation) if max(img.width(), img.height()) > 160 else img
    ww, hh = small.width(), small.height()
    on = [(x, y) for y in range(hh) for x in range(ww) if small.pixelColor(x, y).alpha() > 40]
    if not on:
        return img.rect()
    kx, ky = img.width() / ww, img.height() / hh
    x0, x1 = min(x for x, _ in on), max(x for x, _ in on) + 1
    y0, y1 = min(y for _, y in on), max(y for _, y in on) + 1
    return QRect(int(x0 * kx), int(y0 * ky), math.ceil((x1 - x0) * kx), math.ceil((y1 - y0) * ky)) & img.rect()


# ---- 品牌 logo 淡水印（2026-12-02 用户要求：展台卡片下半部分、详情信息列的背景，作点缀识别）----
LOGO_FETCHER = None          # MainWindow 设：callable(品牌)，后台下载官网 logo（演示模式 / 关了官网图片时不设）
_LOGO_MASKS: dict = {}       # 品牌 → (文件修改时间, 蒙版 QImage)
_LOGO_TINTED: dict = {}      # (品牌, 颜色, 宽, 高) → 染好色的 QImage
LOGO_OPACITY = (0.07, 0.09)  # 浅色 / 深色主题


def brand_mask(brand: str) -> QImage | None:
    """品牌 logo 的形状（只用透明度）。没下好返回 None，并请 MainWindow 去下。"""
    import brand_logos
    if not brand:
        return None
    path = brand_logos.path_of(DATA_DIR, brand)
    if path is None:
        if LOGO_FETCHER is not None:
            LOGO_FETCHER(brand)
        return None
    mtime = path.stat().st_mtime
    hit = _LOGO_MASKS.get(brand)
    if hit and hit[0] == mtime:
        return hit[1]
    H = 240  # 蒙版统一渲染成 240 像素高，画的时候再缩
    img = None
    if path.suffix == ".svg":
        from PySide6.QtSvg import QSvgRenderer
        r = QSvgRenderer(str(path))
        sz = r.defaultSize()
        if r.isValid() and sz.width() > 0 and sz.height() > 0:
            w = max(1, round(sz.width() * H / sz.height()))
            img = QImage(w, H, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.transparent)
            pp = QPainter(img)
            pp.setRenderHint(QPainter.Antialiasing)
            r.render(pp, QRectF(0, 0, w, H))
            pp.end()
    else:
        src = QImage(str(path))
        if not src.isNull():
            img = src.convertToFormat(QImage.Format_ARGB32_Premultiplied).scaledToHeight(H, Qt.SmoothTransformation)
    if img is None or img.isNull():
        _LOGO_MASKS[brand] = (mtime, None)
        return None
    # 裁掉四周的透明边，logo 才能贴着对齐线放
    xs, ys = [], []
    step = 2
    for y in range(0, img.height(), step):
        for x in range(0, img.width(), step):
            if img.pixelColor(x, y).alpha() > 24:
                xs.append(x)
                ys.append(y)
    if xs:
        img = img.copy(max(0, min(xs) - 2), max(0, min(ys) - 2),
                       min(img.width(), max(xs) + 4) - max(0, min(xs) - 2),
                       min(img.height(), max(ys) + 4) - max(0, min(ys) - 2))
    _LOGO_MASKS[brand] = (mtime, img)
    return img


def paint_brand_mark(p: QPainter, rect: QRectF, brand: str, align=Qt.AlignRight | Qt.AlignVCenter) -> None:
    """在 rect 里淡淡地画品牌 logo：按高度缩放、宽度不超过 rect，统一染成正文色。没有 logo 文件时画品牌名。"""
    import brand_logos
    if not brand or rect.width() < 8 or rect.height() < 8:
        return
    dark = isDarkTheme()
    col = tk.color("text")
    p.save()
    p.setOpacity(p.opacity() * LOGO_OPACITY[1 if dark else 0])
    mask = brand_mask(brand)
    if mask is None:  # 没有 logo：品牌名（粗体，按高度定字号）
        name = brand_logos.NAMES.get(brand, "")
        if name:
            f = tk.font(tk.F_BODY, QFont.Bold, base=p.font())
            f.setPixelSize(max(10, int(rect.height() * 0.8)))
            fm = QFontMetricsF(f)
            while fm.horizontalAdvance(name) > rect.width() and f.pixelSize() > 10:
                f.setPixelSize(f.pixelSize() - 2)
                fm = QFontMetricsF(f)
            p.setFont(f)
            p.setPen(col)
            p.drawText(rect, int(align), name)
        p.restore()
        return
    k = min(rect.height() / mask.height(), rect.width() / mask.width())
    w, h = mask.width() * k, mask.height() * k
    x = rect.right() - w if align & Qt.AlignRight else rect.left() if align & Qt.AlignLeft else rect.center().x() - w / 2
    y = rect.top() if align & Qt.AlignTop else rect.bottom() - h if align & Qt.AlignBottom else rect.center().y() - h / 2
    dpr = p.device().devicePixelRatioF() if p.device() is not None else 1.0
    pw, ph = max(1, round(w * dpr)), max(1, round(h * dpr))
    key = (brand, col.rgba(), pw, ph, id(mask))
    tinted = _LOGO_TINTED.get(key)
    if tinted is None:
        tinted = QImage(pw, ph, QImage.Format_ARGB32_Premultiplied)
        tinted.fill(col)
        tp = QPainter(tinted)
        tp.setRenderHint(QPainter.SmoothPixmapTransform)
        tp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        tp.drawImage(QRectF(0, 0, pw, ph), mask)
        tp.end()
        tinted.setDevicePixelRatio(dpr)
        if len(_LOGO_TINTED) > 64:
            _LOGO_TINTED.clear()
        _LOGO_TINTED[key] = tinted
    p.drawImage(QPointF(x, y), tinted)
    p.restore()


def short_reason(text: str) -> str:
    """格子里只有一小行：去掉括号里的补充说明。"""
    if "有线模式下不修改轮询率" in (text or ""):
        return "插着线时不改轮询率"
    return re.sub(r"（[^（）]*）", "", text or "").strip()


class ShowTile(QWidget):
    """概览「我的设备」的一格，和场景页面板里的格子同一种样子：产品图靠左、下面粗体读数、状态点 · 名称、
    一道细条（电量或第几套配置）、一行小字。不画卡片，鼠标移上来才铺底。
    接口和 DeviceTile 一样（TileGrid 共用）；内容由 set_spec 给，全部自己画。"""
    clicked = Signal()
    ART_H, H = 100, 200

    def __init__(self, kind: str, stem: str, parent=None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(self.H)
        self.setMinimumWidth(140)
        self.selected = False
        self._hover = self._down = False
        self._kbd_focus = False
        self.spec: dict = {}
        self.mark = None
        self.art = DeviceArt(kind, self, stem, w=120, h=self.ART_H, stage=False)
        self.art.glow = False
        self.art.hide()  # 只借它读图和画插画
        self._shot: tuple | None = None
        # 动效：悬停淡入 + 产品图轻轻放大；细条长度 / 配置格补间；读数换数；刚连上时状态点扩散一圈
        self._hv = Tween(self, 0.0, tk.T_NORMAL)
        self._bar = Tween(self, 0.0, tk.T_ENTER)
        self._step_pos = Tween(self, 0.0, tk.T_ENTER, tk.ease_move())
        self._swap = Tween(self, 1.0, tk.T_ENTER)
        self._pulse = Tween(self, 1.0, tk.T_PULSE, QEasingCurve(QEasingCurve.OutCubic))
        self._old_parts: tuple = ()

    # ---- 数据 ----
    def set(self, name: str, status: str, pct: int | None = None, charging: bool = False,
            extra: str = "", show_batt: bool = True) -> None:
        self.set_spec({"name": name, "status": status, "pct": pct, "charging": charging, "extra": extra,
                       "show_batt": show_batt})

    def _parts(self, s: dict) -> tuple:
        return (s.get("pre", ""), s.get("big", "—"), s.get("unit", ""))

    def set_spec(self, s: dict) -> None:
        old = self.spec
        self.spec = dict(s)
        if old:
            was_off = bool(old.get("off") or old.get("idle"))
            if was_off and not (s.get("off") or s.get("idle")):
                self._pulse.to(1.0, start=0.0)  # 刚连上 / 唤醒
            if self._parts(old) != self._parts(s) and old.get("big") not in (None, "", "—") \
                    and s.get("big") not in (None, "", "—") and old.get("pre", "") == s.get("pre", ""):
                self._old_parts = self._parts(old)
                self._swap.to(1.0, start=0.0)
        bar, steps = s.get("bar"), s.get("steps")
        if bar is not None:
            v = max(0.0, min(1.0, float(bar)))
            self._bar.to(v) if old.get("bar") is not None else self._bar.jump(v)
        if steps:
            self._step_pos.to(float(steps[0])) if old.get("steps") else self._step_pos.jump(float(steps[0]))
        tip = [s.get("name", ""), s.get("status", ""), s.get("extra", "")]
        if self.mark and len(self.mark) > 2 and self.mark[2]:
            tip.append(f"{self.mark[0]}：{self.mark[2]}")
        self.setToolTip("\n".join(t for t in tip if t))
        self.setAccessibleName(s.get("name", ""))
        self.setAccessibleDescription(" ".join(t for t in (s.get("big_text", ""), s.get("sub", "")) if t))
        self.update()

    def set_badge(self, item) -> None:
        """本场景对这台设备做了什么：变成名称前的状态点颜色（失败 / 跳过时下面那行小字写原因）。"""
        self.mark = item
        self.set_spec(self.spec)

    def set_selected(self, selected: bool) -> None:
        if self.selected != selected:
            self.selected = selected
            self.update()

    # ---- 交互（和 DeviceTile 一样） ----
    def focusInEvent(self, e) -> None:
        self._kbd_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:
        self._kbd_focus = False
        self.update()
        super().focusOutEvent(e)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():
                self.clicked.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, e) -> None:
        self._hover = True
        self._hv.to(1.0, tk.T_NORMAL)
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover = False
        self._down = self._down and still_pressed()
        self._hv.to(0.0, tk.T_NORMAL)
        self.update()

    def mousePressEvent(self, e) -> None:
        self._down = True
        self._hv.to(0.0, tk.T_FAST)
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        was, self._down = self._down, False
        if self._hover:
            self._hv.to(1.0, tk.T_FAST)
        self.update()
        if was and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    # ---- 画 ----
    def _dot_color(self) -> QColor | None:
        s, m = self.spec, self.mark
        if s.get("off"):
            return None
        if m:
            return {"ok": tk.color("ok"), "bad": tk.color("bad"), "warn": QColor(tk.BRAND)}.get(m[1], tk.color("ok"))
        return tk.color("ok") if not s.get("idle") else tk.color("text3")

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        s, r = self.spec, QRectF(self.rect())
        off = bool(s.get("off"))
        if self._hv.value > 0 or self._down:
            p.setOpacity(1.0 if self._down else self._hv.value)
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("hover"))
            p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)
            p.setOpacity(1.0)
        x, w = 10.0, r.width() - 20
        # 产品图：靠左对齐到文字、底边在一条线上；没连着的变淡
        pm = SettingCell._pixmap(self, int(min(w, 150)), self.ART_H)
        p.setOpacity(0.42 if off else 1.0)
        left, low = (0.0, 0.0) if is_photo(self.art.pix) else SettingCell._gaps(self, pm)
        p.drawPixmap(QPointF(x - left, 10 + low - SettingCell.LIFT), pm)
        p.setOpacity(1.0)
        # 读数
        y = 10.0 + self.ART_H + 8
        f = wall_font(tk.F_SUBTITLE, self.font(), not off)

        def reading(parts: tuple) -> None:
            pre, big, unit = parts
            p.setFont(f)
            p.setPen(tk.color("text2" if off else "text"))
            p.drawText(QRectF(x, y, w, 26), Qt.AlignVCenter | Qt.AlignLeft, QFontMetricsF(f).elidedText(
                pre + big + (unit if unit == "%" else " " + unit if unit else ""), Qt.ElideRight, w))
        p.save()
        p.setClipRect(QRectF(0, y - 2, r.width(), 30))
        flow_draw(p, self._swap.value, 0, tk.RISE, lambda: reading(self._parts(s)),
                  (lambda: reading(self._old_parts)) if self._old_parts else None)
        p.restore()
        # 状态点 + 名称
        y += 27
        dot = self._dot_color()
        if dot is None:
            p.setPen(QPen(tk.color("text3"), 1))
            p.setBrush(Qt.NoBrush)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(dot)
        p.drawEllipse(QRectF(x, y + 6, 6, 6))
        if dot is not None and self._pulse.value < 1.0:  # 刚连上：状态点外扩散一圈
            k = self._pulse.value
            ring = QColor(dot)
            ring.setAlphaF(0.6 * (1.0 - k))
            p.setPen(QPen(ring, 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(x + 3, y + 9), 3 + 9 * k, 3 + 9 * k)
        cap = wall_font(tk.F_CAPTION, self.font())
        p.setFont(cap)
        p.setPen(tk.color("text2"))
        p.drawText(QRectF(x + 12, y, w - 12, 18), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetricsF(cap).elidedText(s.get("short") or s.get("name", ""), Qt.ElideRight, w - 12))
        # 细条：电量（0~1）或「第几套配置」分段
        y += 23
        bar, steps, bw = s.get("bar"), s.get("steps"), min(w, 150.0)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("track"))
        if steps:
            cur, n = steps
            sw = (bw - 3 * (n - 1)) / n
            for i in range(n):
                p.drawRoundedRect(QRectF(x + i * (sw + 3), y, sw, 3), 1.5, 1.5)
            pos = max(0.0, min(n - 1.0, self._step_pos.value))  # 换配置：滑到新的一格
            p.setBrush(tk.color("text"))
            p.drawRoundedRect(QRectF(x + pos * (sw + 3), y, sw, 3), 1.5, 1.5)
        elif bar is not None:
            p.drawRoundedRect(QRectF(x, y, bw, 3), 1.5, 1.5)
            p.setBrush(tk.color("ok" if s.get("charging") else "bad" if s.get("low") else "text"))
            p.drawRoundedRect(QRectF(x, y, max(3.0, bw * max(0.0, min(1.0, self._bar.value))), 3), 1.5, 1.5)
        # 一行小字：跳过 / 失败时写原因
        y += 7
        sub, role = s.get("sub", ""), "text3"
        m = self.mark
        if off:  # 没连着：直接写「未连接」，不重复「已跳过 · 没找到 …」（完整原因在悬停提示里）
            role = "accent_text"
        elif m and m[1] in ("warn", "bad"):
            why = short_reason(m[2]) if len(m) > 2 else ""
            sub = f"{m[0]} · {why}" if why else m[0]
            role = "bad" if m[1] == "bad" else "accent_text"
        p.setFont(cap)
        p.setPen(tk.color(role))
        p.drawText(QRectF(x, y, w, 18), Qt.AlignVCenter | Qt.AlignLeft, QFontMetricsF(cap).elidedText(sub, Qt.ElideRight, w))
        if self._kbd_focus and self.hasFocus():
            p.setPen(QPen(tk.color("text"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), tk.R_CARD, tk.R_CARD)


class DeviceTile(QWidget):
    """设备瓦片（照「蓝牙和其他设备」顶部）：产品图 + 名称 + 状态 + 电量。点击打开设备详情。
    compact = 设备页顶部的切换条：一行小标签（小图 · 名字 / 一个数）。"""
    clicked = Signal()

    def __init__(self, kind: str, stem: str, parent=None, compact: bool = False) -> None:
        super().__init__(parent)
        self.compact = compact
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(DeviceStrip.TILE_H if compact else 84)
        self.setFocusPolicy(Qt.StrongFocus)
        self.selected = False
        self._hover = self._down = False
        self._hv = Tween(self, 0.0, tk.T_FAST)  # 悬停底色淡入淡出
        lay = QHBoxLayout(self)
        lay.setContentsMargins(*((10, 6, 10, 6) if compact else (10, 10, 14, 10)))
        lay.setSpacing(8 if compact else 12)
        aw, ah = (30, 34) if compact else (56, 64)
        if kind in ("sonar", "other"):  # 软件功能 / 其他外设合集，没有产品图：用图标
            self.art = None
            box = QWidget(self)
            box.setFixedSize(aw, ah)
            iw = IconWidget(FIF.MUSIC if kind == "sonar" else FIF.IOT, box)
            isz = 18 if compact else 26
            iw.setFixedSize(isz, isz)
            iw.move((aw - isz) // 2, (ah - isz) // 2)
            lay.addWidget(box)
        else:
            self.art = DeviceArt(kind, self, stem, w=aw, h=ah, stage=False)
            lay.addWidget(self.art)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.name = BodyLabel("", self)
        self.badge = Badge("", "neutral", self)
        self.badge.hide()
        nrow = QHBoxLayout()
        nrow.setSpacing(6)
        nrow.addWidget(self.name, 1)
        nrow.addWidget(self.badge, 0, Qt.AlignVCenter)
        self.status = caption("", self)
        meta = QHBoxLayout()
        meta.setSpacing(8)
        meta.setContentsMargins(0, 4, 0, 0)
        self.batt = BatteryGlyph(self)
        self.extra = caption("", self)
        meta.addWidget(self.batt)
        meta.addWidget(self.extra)
        meta.addStretch()
        col.addStretch()
        col.addLayout(nrow)
        col.addWidget(self.status)
        col.addLayout(meta)
        col.addStretch()
        lay.addLayout(col, 1)
        for w in (self.name, self.status, self.extra):
            w.setMinimumWidth(10)
        if compact:  # 切换条：名字 + 一个数，宽度跟着字走
            self.batt.hide()
            self.extra.hide()
            self.badge.hide()
            col.setSpacing(0)

    def set_spec(self, s: dict) -> None:
        if not self.compact:
            self.set(s["name"], s["status"], s.get("pct"), s.get("charging", False), s.get("extra", ""),
                     s.get("show_batt", True))
            return
        name = s.get("short") or s["name"]
        val = s.get("chip") or s.get("status", "")
        self._texts = (name, val, "")
        self.setAccessibleName(s["name"])
        self.setAccessibleDescription(val)
        self.setToolTip(chr(10).join(t for t in (s["name"], s.get("status", ""), s.get("extra", "")) if t))
        self.name.setText(name)
        self.status.setText(val)
        role = "strip_text2"
        self.status.setTextColor(tk.color(role, dark=False), tk.color(role, dark=True))
        fm = self.name.fontMetrics()
        w = int(max(fm.horizontalAdvance(name), self.status.fontMetrics().horizontalAdvance(val))) + 6 + 30 + 8 + 14
        self.nat_w = min(220, w)
        self._fit_compact()

    nat_w = 90

    def _fit_compact(self) -> None:
        room = self.width() - 10 - 30 - self.layout().spacing() - 10
        for lbl, t in zip((self.name, self.status), self._texts):
            shown = lbl.fontMetrics().elidedText(t, Qt.ElideRight, max(20, room))
            if shown != lbl.text():
                lbl.setText(shown)

    def set_brief(self, brief: bool) -> None:
        """窄窗口：只留产品图（名字在悬停提示里）。"""
        self.name.setVisible(not brief)
        self.status.setVisible(not brief)
        side = max(0, (self.width() - 30) // 2) if brief else 10  # 只剩图：居中
        self.layout().setContentsMargins(side, 6, 0 if brief else 10, 6)

    def set(self, name: str, status: str, pct: int | None = None, charging: bool = False,
            extra: str = "", show_batt: bool = True) -> None:
        self._texts = (name, status, extra)
        self.setAccessibleName(name)
        self.setAccessibleDescription(status)
        self.setToolTip("\n".join(t for t in self._texts if t))
        self.batt.set(pct, charging)
        self.batt.setVisible(show_batt and pct is not None)
        off = any(w in status for w in ("未连接", "未检测", "未运行", "未插", "休眠"))
        role = "warn" if off else "text2"
        self.status.setTextColor(tk.color(role, dark=False), tk.color(role, dark=True))
        self.extra.setVisible(bool(extra))
        self._elide()

    def set_badge(self, item) -> None:
        """名称右边的徽章：本场景对这台设备做了什么。item = (文字, 种类, 提示) 或 None。"""
        if self.compact:
            return
        if item:
            self.badge.set(item[0], item[1], item[2] if len(item) > 2 else "")
        self.badge.setVisible(bool(item))
        self._elide()

    def _elide(self) -> None:
        if self.compact:
            if hasattr(self, "_texts"):
                self._fit_compact()
            return
        name, status, extra = getattr(self, "_texts", ("", "", ""))
        room = max(40, self.width() - 56 - 12 - 24)
        name_room = room - (self.badge.width() + 6 if self.badge.isVisible() else 0)
        for lbl, t, w in ((self.name, name, name_room), (self.status, status, room),
                          (self.extra, extra, room - (self.batt.width() + 8 if self.batt.isVisible() else 0))):
            mode = Qt.ElideMiddle if lbl is self.name else Qt.ElideRight
            lbl.setText(lbl.fontMetrics().elidedText(t, mode, max(20, w)))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._elide()

    def set_selected(self, selected: bool) -> None:
        if self.selected != selected:
            self.selected = selected
            self.update()
            if self.compact and self.parentWidget() is not None:
                self.parentWidget()._place()  # 选中块由 DeviceStrip 画；窄窗口里选中的那块要展开

    _kbd_focus = False  # 用键盘（Tab）移过来的焦点才画焦点框；点击 / 程序给的焦点不画，免得和「选中」混在一起

    def focusInEvent(self, e) -> None:
        self._kbd_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:
        self._kbd_focus = False
        self.update()
        super().focusOutEvent(e)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():
                self.clicked.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, e) -> None:
        self._hover = True
        self._hv.to(1.0, tk.T_FAST)
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover = False
        self._down = self._down and still_pressed()
        self._hv.to(0.0, tk.T_NORMAL)
        self.update()

    def mousePressEvent(self, e) -> None:
        self._down = True  # 按下立即反馈，不等松开
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        was, self._down = self._down, False
        self.update()
        if was and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.compact:  # 切换条里的标签：选中的铺底 + 黄线由 DeviceStrip 画（换设备时滑过去），这里只画悬停
            if not self.selected and (self._hv.value > 0 or self._down):
                p.setOpacity(1.0 if self._down else self._hv.value)
                p.setPen(Qt.NoPen)
                p.setBrush(tk.color("hover"))
                p.drawRoundedRect(QRectF(self.rect()), tk.R_WALL, tk.R_WALL)
                p.setOpacity(1.0)
            if self._kbd_focus and self.hasFocus():
                p.setPen(QPen(tk.color("text"), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(2, 2, -2, -2), 7, 7)
            return
        bg = tk.color("card2" if self._down else "card")
        # 黄框只表示「选中」（正在看的设备）
        p.setPen(QPen(themeColor() if self.selected else tk.color("stroke2" if self._hover else "stroke"), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)
        if self._hv.value > 0 and not self._down:
            p.setOpacity(self._hv.value)
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("hover"))
            p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)
            p.setOpacity(1.0)
        if self._kbd_focus and self.hasFocus():  # 键盘焦点：Win11 的焦点框（正文色 2 像素，往里收一点）
            p.setPen(QPen(tk.color("text"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(2, 2, -2, -2), tk.R_CARD - 2, tk.R_CARD - 2)


# ============================================================
#  页面：概览
# ============================================================
# ============================================================
#  我的鼠标：插画（或用户自选图片）+ 信息
# ============================================================
def custom_device_image(kind: str = "mouse") -> Path | None:
    for ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        p = DATA_DIR / f"{kind}_image{ext}"
        if p.exists():
            return p
    return None


class DeviceArt(QWidget):
    """设备图片（官网图 / 用户自选图；都没有时画原创插画）。kind = mouse / headset

    w, h：尺寸；stage：是否画“展台”底（浅灰竖向渐变 + 落地阴影）；
    图摆正，不倾斜；按高度对齐（鼠标占框高 86%，其他 80%）。
    同一个 stem 的所有实例共用一张图，任何一处换图后 reload() 会刷新全部。
    """
    _all: "list[DeviceArt]" = []

    def __init__(self, kind: str = "mouse", parent=None, stem: str | None = None,
                 w: int = 168, h: int | None = None, stage: bool = True) -> None:
        super().__init__(parent)
        self.kind = kind
        self.stem = stem or kind  # 图片文件名前缀：多只鼠标时为 mouse_<设备ID>
        self.stage = stage
        self.setFixedSize(w, h or w)
        self.pix: QPixmap | None = None
        self._cache: tuple | None = None
        self._box: QRect | None = None
        DeviceArt._all.append(self)
        self._load()

    def set_stem(self, kind: str, stem: str) -> None:
        if (kind, stem) != (self.kind, self.stem):
            self.kind, self.stem = kind, stem
            self._load()

    def _load(self) -> None:
        p = custom_device_image(self.stem)
        self.pix = QPixmap(str(p)) if p else None
        if self.pix is not None and self.pix.isNull():
            self.pix = None
        self._cache = self._box = None
        self.update()

    def reload(self) -> None:
        DeviceArt.reload_stem(self.stem)

    @staticmethod
    def reload_stem(stem: str) -> None:
        """换图后刷新用这个 stem 的所有实例（瓦片、详情大图、设备连接卡片、导航头）。"""
        import shiboken6
        DeviceArt._all = [a for a in DeviceArt._all if shiboken6.isValid(a)]  # 去掉已销毁的
        for a in DeviceArt._all:
            if a.stem == stem:
                a._load()

    def has_image(self) -> bool:
        return self.pix is not None

    def _paint_stage(self, p: QPainter) -> None:
        from PySide6.QtGui import QLinearGradient
        r = QRectF(self.rect())
        g = QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0, tk.color("stage_top"))
        g.setColorAt(1, tk.color("stage_bottom"))
        path = QPainterPath()
        path.addRoundedRect(r, tk.R_CARD, tk.R_CARD)
        p.fillPath(path, g)

    def _paint_glow(self, p: QPainter) -> None:
        """小图（瓦片 / 提示卡 / 导航头）没有展台底：深色主题下在产品后面打一圈柔光，黑色产品才不会融进深色卡片。"""
        from PySide6.QtGui import QRadialGradient
        r = QRectF(self.rect())
        rad = min(r.width(), r.height()) / 2  # 整圈都在控件里，边缘淡到透明（超出会被裁成硬边）
        g = QRadialGradient(r.center(), rad)
        g.setColorAt(0, QColor(255, 255, 255, 38))
        g.setColorAt(0.45, QColor(255, 255, 255, 22))
        g.setColorAt(0.8, QColor(255, 255, 255, 6))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(r.center(), rad, rad)
        p.restore()

    @staticmethod
    def _rim(dark: bool) -> QPen:
        """插画外轮廓：深色主题下 1 像素亮边（cosmetic：缩到瓦片大小也保持 1 像素，不会细到看不见）。"""
        if not dark:
            return QPen(Qt.NoPen)
        pen = QPen(QColor(255, 255, 255, 64), 1)
        pen.setCosmetic(True)
        return pen

    def _floor(self, p: QPainter, cx: float, y: float, w: float) -> None:
        from PySide6.QtGui import QRadialGradient
        g = QRadialGradient(cx, y, w / 2)
        c = tk.color("floor")
        g.setColorAt(0, c)
        c2 = QColor(c)
        c2.setAlpha(0)
        g.setColorAt(1, c2)
        p.save()
        p.translate(cx, y)
        p.scale(1, 0.18)
        p.translate(-cx, -y)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QRectF(cx - w / 2, y - w / 2, w, w))
        p.restore()

    def _rendered(self) -> QPixmap:
        """裁掉透明留白、缩放后的图片（按尺寸缓存）。"""
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, self.kind)
        if self._cache and self._cache[0] == key:
            return self._cache[1]
        if self._box is None:
            self._box = self.pix.rect() if is_photo(self.pix) else solid_box(self.pix)
        src = self.pix.copy(self._box) if self._box != self.pix.rect() else self.pix
        fill = 0.86 if self.kind == "mouse" else 0.80
        if not self.stage:
            fill += 0.08
        bw, bh = self.width() * (0.94 if self.stage else 1.0), self.height() * fill
        sc = src.scaled(int(bw * dpr), int(bh * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        sc.setDevicePixelRatio(dpr)
        self._cache = (key, sc)
        return sc

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if getattr(self, "dim", False):  # 没连上的设备：图变淡
            p.setOpacity(0.32)
        if self.stage:
            self._paint_stage(p)
        elif (isDarkTheme() or getattr(self, "on_dark", False)) and getattr(self, "glow", True):
            self._paint_glow(p)
        if self.pix is not None:
            sc = self._rendered()
            dpr = sc.devicePixelRatio()
            sw, sh = sc.width() / dpr, sc.height() / dpr
            x = (self.width() - sw) / 2
            y = (self.height() - sh) / 2 - (self.height() * 0.02 if self.stage else 0)
            self._floor(p, self.width() / 2, y + sh - sh * 0.04, sw * 0.95)
            p.drawPixmap(QPoint(int(x), int(y)), sc)
            return
        # 没有图片：原创插画，按 168×168 画好后缩放到当前尺寸
        s = min(self.width(), self.height()) / 168
        p.translate((self.width() - 168 * s) / 2, (self.height() - 168 * s) / 2)
        p.scale(s, s)
        r = QRectF(0, 0, 168, 168)
        if self.kind == "headset":
            self._paint_headset(p, r)
            return
        if self.kind == "keyboard":
            self._paint_keyboard(p)
            return
        if self.kind == "mic":
            self._paint_mic(p)
            return
        if self.kind == "gamepad":
            self._paint_gamepad(p)
            return
        dark = isDarkTheme()
        cx, top, w, h = r.width() / 2, 12.0, 82.0, 140.0
        # 阴影
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60 if dark else 35))
        p.drawEllipse(QRectF(cx - w * 0.52, top + h - 6, w * 1.04, 16))
        # 机身：前窄后宽的对称外形
        body = QPainterPath()
        body.moveTo(cx, top)
        body.cubicTo(cx + w * 0.42, top, cx + w * 0.46, top + h * 0.28, cx + w * 0.47, top + h * 0.48)
        body.cubicTo(cx + w * 0.5, top + h * 0.72, cx + w * 0.44, top + h, cx, top + h)
        body.cubicTo(cx - w * 0.44, top + h, cx - w * 0.5, top + h * 0.72, cx - w * 0.47, top + h * 0.48)
        body.cubicTo(cx - w * 0.46, top + h * 0.28, cx - w * 0.42, top, cx, top)
        from PySide6.QtGui import QLinearGradient
        g = QLinearGradient(cx - w / 2, 0, cx + w / 2, 0)
        g.setColorAt(0, QColor("#1b1b1d"))
        g.setColorAt(0.45, QColor("#3a3a3e"))
        g.setColorAt(1, QColor("#151517"))
        p.setBrush(g)
        p.setPen(self._rim(dark))
        p.drawPath(body)
        # 左右键分割线
        p.setPen(QPen(QColor(0, 0, 0, 160), 1.6))
        p.drawLine(QPoint(int(cx), int(top + 2)), QPoint(int(cx), int(top + h * 0.40)))
        for sgn in (-1, 1):
            seam = QPainterPath()
            seam.moveTo(cx + sgn * w * 0.44, top + h * 0.40)
            seam.quadTo(cx + sgn * w * 0.22, top + h * 0.45, cx, top + h * 0.42)
            p.setBrush(Qt.NoBrush)
            p.drawPath(seam)
        # 滚轮
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0c0c0d"))
        p.drawRoundedRect(QRectF(cx - 6, top + h * 0.12, 12, 26), 6, 6)
        p.setBrush(QColor(255, 255, 255, 55))
        for k in range(4):
            p.drawRect(QRectF(cx - 3.5, top + h * 0.12 + 5 + k * 5, 7, 1.4))
        # 高光
        hl = QLinearGradient(0, top, 0, top + h * 0.5)
        hl.setColorAt(0, QColor(255, 255, 255, 45))
        hl.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(hl)
        p.drawEllipse(QRectF(cx - w * 0.30, top + 6, w * 0.22, h * 0.32))
        # 主题色指示灯
        p.setBrush(themeColor())
        p.drawEllipse(QRectF(cx - 3, top + h * 0.78, 6, 6))

    def _paint_mic(self, p: QPainter) -> None:
        """桌面动圈麦（原创线稿）：圆柱机身（上半截网罩），U 形支架从机身下面兜过来接到两侧旋钮，立杆 + 圆底座。"""
        from PySide6.QtGui import QLinearGradient
        dark = isDarkTheme()
        cx = 84.0
        metal = QColor("#55555c") if dark else QColor("#2b2b30")  # 支架 / 旋钮：深色主题下提亮，免得和背景糊在一起
        top, bottom, half = 12.0, 104.0, 24.0       # 机身
        knob_y = 80.0                               # 支架接机身的高度
        # 落地阴影 + 底座
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60 if dark else 35))
        p.drawEllipse(QRectF(cx - 40, 148, 80, 12))
        base = QLinearGradient(0, 140, 0, 154)
        base.setColorAt(0, QColor("#4a4a50") if dark else QColor("#3a3a3e"))
        base.setColorAt(1, QColor("#141416"))
        p.setBrush(base)
        p.drawRoundedRect(QRectF(cx - 34, 140, 68, 13), 6.5, 6.5)
        # 立杆
        p.setBrush(metal)
        p.drawRect(QRectF(cx - 4, 118, 8, 24))
        # U 形支架：两侧从旋钮往下，在机身下方兜成弧（画在机身后面）
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(metal, 6, Qt.SolidLine, Qt.RoundCap))
        yoke = QPainterPath()
        yoke.moveTo(cx - half - 7, knob_y)
        yoke.lineTo(cx - half - 7, 100)
        yoke.cubicTo(cx - half - 7, 124, cx + half + 7, 124, cx + half + 7, 100)
        yoke.lineTo(cx + half + 7, knob_y)
        p.drawPath(yoke)
        # 机身
        body = QLinearGradient(cx - half, 0, cx + half, 0)
        body.setColorAt(0, QColor("#141416"))
        body.setColorAt(0.45, QColor("#3c3c41"))
        body.setColorAt(1, QColor("#111113"))
        p.setPen(self._rim(dark))
        p.setBrush(body)
        p.drawRoundedRect(QRectF(cx - half, top, half * 2, bottom - top), 22, 22)
        # 网罩：上半截，横向开槽
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0b0b0c"))
        p.drawRoundedRect(QRectF(cx - half + 4, top + 4, (half - 4) * 2, 50), 18, 18)
        p.setBrush(QColor(255, 255, 255, 38))
        for k in range(7):
            y = top + 12 + k * 6
            w = 15 if 1 <= k <= 5 else 11
            p.drawRoundedRect(QRectF(cx - w, y, w * 2, 2), 1, 1)
        # 主题色触摸灯条
        p.setBrush(themeColor())
        p.drawRoundedRect(QRectF(cx - 9, top + 62, 18, 3), 1.5, 1.5)
        # 两侧旋钮（支架接在这里）
        p.setBrush(metal)
        for sgn in (-1, 1):
            p.drawEllipse(QRectF(cx + sgn * (half + 7) - 6, knob_y - 6, 12, 12))
        p.setBrush(QColor(255, 255, 255, 30))
        for sgn in (-1, 1):
            p.drawEllipse(QRectF(cx + sgn * (half + 7) - 2.5, knob_y - 2.5, 5, 5))

    def _paint_gamepad(self, p: QPainter) -> None:
        """手柄正视图（原创线稿）：两侧握把、肩键，左上摇杆 + 左下十字键、右上四个圆键 + 右下摇杆，中间主题色灯条。"""
        from PySide6.QtGui import QLinearGradient
        dark = isDarkTheme()
        # 落地阴影
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60 if dark else 35))  # token-ok: 产品插画阴影 / 高光
        p.drawEllipse(QRectF(22, 132, 124, 12))
        # 肩键（画在机身后面）
        p.setBrush(QColor("#2a2a2e"))  # token-ok: 产品插画材质色
        p.drawRoundedRect(QRectF(30, 44, 36, 14), 6, 6)
        p.drawRoundedRect(QRectF(102, 44, 36, 14), 6, 6)
        # 机身：上沿平直，两侧往下长成握把
        body = QPainterPath()
        body.moveTo(52, 50)
        body.lineTo(116, 50)
        body.cubicTo(142, 50, 154, 62, 158, 88)
        body.cubicTo(162, 114, 160, 134, 144, 138)
        body.cubicTo(131, 141, 123, 130, 114, 114)
        body.lineTo(54, 114)
        body.cubicTo(45, 130, 37, 141, 24, 138)
        body.cubicTo(8, 134, 6, 114, 10, 88)
        body.cubicTo(14, 62, 26, 50, 52, 50)
        g = QLinearGradient(0, 50, 0, 140)
        g.setColorAt(0, QColor("#3c3c41"))  # token-ok: 产品插画材质色
        g.setColorAt(1, QColor("#131315"))  # token-ok: 产品插画材质色
        p.setBrush(g)
        p.setPen(self._rim(dark))
        p.drawPath(body)
        p.setPen(Qt.NoPen)
        # 摇杆：外圈凹槽 + 杆帽
        for x, y in ((48, 76), (108, 98)):
            p.setBrush(QColor("#0b0b0c"))  # token-ok: 产品插画材质色
            p.drawEllipse(QRectF(x - 13, y - 13, 26, 26))
            p.setBrush(QColor("#46464c"))  # token-ok: 产品插画材质色
            p.drawEllipse(QRectF(x - 9, y - 9, 18, 18))
            p.setBrush(QColor(255, 255, 255, 30))  # token-ok: 产品插画阴影 / 高光
            p.drawEllipse(QRectF(x - 5, y - 6, 8, 6))
        # 十字键
        p.setBrush(QColor("#0b0b0c"))  # token-ok: 产品插画材质色
        p.drawRoundedRect(QRectF(61, 92, 6, 18), 1.5, 1.5)
        p.drawRoundedRect(QRectF(55, 98, 18, 6), 1.5, 1.5)
        # 四个圆键：上面一个用主题色
        for k, (dx, dy) in enumerate(((0, -9), (-9, 0), (9, 0), (0, 9))):
            p.setBrush(themeColor() if k == 0 else QColor("#0b0b0c"))  # token-ok: 产品插画材质色
            p.drawEllipse(QRectF(120 + dx - 4.5, 76 + dy - 4.5, 9, 9))
        # 中间灯条 + 两个小功能键
        p.setBrush(themeColor())
        p.drawRoundedRect(QRectF(77, 60, 14, 3), 1.5, 1.5)
        p.setBrush(QColor(255, 255, 255, 40))  # token-ok: 产品插画阴影 / 高光
        p.drawEllipse(QRectF(72, 74, 6, 6))
        p.drawEllipse(QRectF(90, 74, 6, 6))

    def _paint_keyboard(self, p: QPainter) -> None:
        """60% 键盘俯视图（原创线稿）：外壳 + 5 排键帽。
        两把键盘配色不同，方便一眼区分：八宝深色 + 主题色 Esc；Rakka 浅灰 + 莓红 Esc。"""
        dark = isDarkTheme()
        rakka = self.stem == "rakka"
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 70 if dark else 38))
        p.drawEllipse(QRectF(14, 118, 140, 12))
        p.setBrush(QColor("#c9cdd4" if rakka else "#2a2b30"))
        p.setPen(self._rim(dark and not rakka))
        p.drawRoundedRect(QRectF(8, 54, 152, 64), 8, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#e6e8ec" if rakka else "#3a3c42"))
        rows = [(14, 1.0), (13, 1.0), (12, 1.0), (11, 1.0), (0, 0)]
        y, key = 59.0, 9.0
        for i, (n, _) in enumerate(rows):
            if i == 4:  # 空格排
                p.drawRoundedRect(QRectF(13, y, 18, key), 2, 2)
                p.drawRoundedRect(QRectF(34, y, 92, key), 2, 2)
                p.drawRoundedRect(QRectF(129, y, 26, key), 2, 2)
                break
            w = (142 - (n - 1) * 1.6) / n
            for k in range(n):
                p.drawRoundedRect(QRectF(13 + k * (w + 1.6), y, w, key), 2, 2)
            y += key + 2.2
        p.setBrush(QColor("#c2185b") if rakka else themeColor())
        p.drawRoundedRect(QRectF(13, 59, (142 - 13 * 1.6) / 14, 9), 2, 2)  # Esc 键用强调色

    def _paint_headset(self, p: QPainter, r: QRectF) -> None:
        """头戴式耳机正视图：头梁 + 两个耳罩。"""
        from PySide6.QtGui import QLinearGradient
        cx, cy = r.width() / 2, r.height() / 2 + 8
        dark = isDarkTheme()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60 if dark else 35))
        p.drawEllipse(QRectF(cx - 62, cy + 58, 124, 14))
        # 头梁（外层钢架 + 内层头带）
        band = QPainterPath()
        band.moveTo(cx - 52, cy + 10)
        band.cubicTo(cx - 56, cy - 78, cx + 56, cy - 78, cx + 52, cy + 10)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#2a2a2e"), 9, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(band)
        p.setPen(QPen(QColor("#55555c"), 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(band)
        inner = QPainterPath()
        inner.moveTo(cx - 40, cy - 16)
        inner.cubicTo(cx - 38, cy - 58, cx + 38, cy - 58, cx + 40, cy - 16)
        p.setPen(QPen(QColor("#1c1c1f"), 7, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(inner)
        # 耳罩
        for sgn in (-1, 1):
            x = cx + sgn * 50
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#3a3a40"))
            p.drawRoundedRect(QRectF(x - 6, cy - 12, 12, 26), 4, 4)  # 转轴
            g = QLinearGradient(x - 22, 0, x + 22, 0)
            g.setColorAt(0, QColor("#151517"))
            g.setColorAt(0.5, QColor("#34343a"))
            g.setColorAt(1, QColor("#151517"))
            p.setBrush(g)
            cup = QRectF(x - 22, cy + 2, 44, 62)
            p.setPen(self._rim(dark))
            p.drawRoundedRect(cup, 18, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 30))
            p.drawRoundedRect(cup.adjusted(6, 6, -26 if sgn < 0 else -6, -30), 8, 8)
            # 主题色灯环
            p.setPen(QPen(themeColor(), 2.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(cup.adjusted(9, 12, -9, -12), 10, 10)


class ImageBridge(QObject):
    """后台线程 → UI 线程。"""
    products = Signal(object)       # (list[dict], 当前 handle) 或 Exception
    items = Signal(object)          # list[dict] 或 Exception
    thumb = Signal(int, object)     # 序号, QImage（后台解码好：AVIF 要走 WIC，不放在界面线程）
    ready = Signal(str, object)     # kind, QImage 或 Exception
    logo = Signal(str, bool)        # 品牌, 下好了没有


OFFICIAL_IMAGE_SITES = ("图片来源：Pulsar 鼠标 pulsar.gg · 赛睿耳机 steelseries.com · 八宝 60 HE meletrix.com（无缺官方商店）\n"
                        "Rakka 60 Atlas rakka.dev · Shure MV7+ shure.com.cn · 龙鳞 ACE mini rog.asus.com · 雷蛇 razer.com · 其他外设：罗技 G、雷蛇等认得出型号的官网商品页")


def image_stem(target: str) -> str:
    """自动下图目标 → 图片文件名前缀：mouse:<ID> → mouse_<ID>，other:<标识> → other_<标识>，其他原样。"""
    kind, _, key = target.partition(":")
    return f"{kind}_{key}" if key else kind


def other_device_names(g: dict) -> list[str]:
    """「其他外设」一台设备能用来认型号的名字：USB 产品名 + 只读驱动读到的名字（如罗技接收器上连着的鼠标）。"""
    d = g.get("details") or {}
    names = [g.get("product") or "", d.get("name") or ""]
    names += [x.get("name") or "" for x in d.get("devices") or [] if not x.get("offline")]
    return [n for n in names if n]


def other_target(g: dict) -> str:
    """「其他外设」一台设备的自动下图目标：VID / PID + 认出的型号（同一个接收器换了鼠标就是新目标）。"""
    import product_images
    names = other_device_names(g)
    prod = product_images.catalog_match(g.get("brand", ""), names)
    model = prod.name if prod is not None and prod.page != "pulsar" else (names[-1] if names else "")
    slug = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")[:40]
    return f"other:{g['vid']:04x}-{g['pid']:04x}" + (f"-{slug}" if slug else "")


def other_image_stem(g: dict) -> str | None:
    """「其他外设」这台设备有图就返回图片前缀：优先现在认出的型号；鼠标休眠认不出型号时用这个 VID / PID 以前下过的图。"""
    stem = image_stem(other_target(g))
    if custom_device_image(stem) is not None:
        return stem
    for p in sorted(DATA_DIR.glob(f"other_{g['vid']:04x}-{g['pid']:04x}*_image.*")):
        return p.name.rsplit("_image", 1)[0]
    return None


def save_device_image(kind: str, qimage) -> None:
    while (p := custom_device_image(kind)) is not None:
        p.unlink()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    qimage.save(str(DATA_DIR / f"{kind}_image.png"), "PNG")


def fetch_official_image(kind: str, url: str, bridge: ImageBridge) -> None:
    """后台下载并处理一张官网图片，结果通过 bridge.ready 返回。"""
    def work():
        try:
            import product_images
            img = product_images.prepare_image(product_images.get_image(url))
            bridge.ready.emit(kind, img)
        except Exception as e:  # noqa: BLE001
            bridge.ready.emit(kind, e)
    threading.Thread(target=work, daemon=True).start()


class ThumbCard(QWidget):
    clicked = Signal(int)

    def __init__(self, idx: int, label: str, parent=None) -> None:
        super().__init__(parent)
        self.idx, self.label, self.pix = idx, label, None
        self.setFixedSize(132, 150)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        self._hover = False

    def set_image(self, img) -> None:
        pm = QPixmap.fromImage(img)
        if not pm.isNull():
            self.pix = pm
            self.update()

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        self.clicked.emit(self.idx)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        dark = isDarkTheme()
        box = QRectF(1, 1, self.width() - 2, 126)
        p.setPen(QPen(themeColor() if self._hover else QColor(255, 255, 255, 25) if dark else QColor(0, 0, 0, 25),
                      2 if self._hover else 1))
        p.setBrush(QColor(255, 255, 255, 12) if dark else QColor(0, 0, 0, 6))
        p.drawRoundedRect(box, 8, 8)
        if self.pix is not None:
            dpr = self.devicePixelRatioF()
            sc = self.pix.scaled(int(112 * dpr), int(112 * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            sc.setDevicePixelRatio(dpr)
            p.drawPixmap(QPoint(int(box.center().x() - sc.width() / dpr / 2),
                                int(box.center().y() - sc.height() / dpr / 2)), sc)
        else:
            p.setPen(QColor(128, 128, 128))
            p.drawText(box, Qt.AlignCenter, "加载中…")
        p.setPen(tk.color("text2"))
        f = tk.font(tk.F_CAPTION, base=self.font())
        p.setFont(f)
        p.drawText(QRectF(0, 130, self.width(), 20), Qt.AlignCenter,
                   p.fontMetrics().elidedText(self.label, Qt.ElideRight, self.width()))


class OfficialImageDialog(MessageBoxBase):
    """从官网挑选产品图（颜色 / 角度）。kind 是 product_images.SOURCES 里的来源；鼠标多一个「款式」下拉（Pulsar 全部鼠标）。"""

    def __init__(self, kind: str, size: str, parent) -> None:
        super().__init__(parent)
        import product_images
        # img_size：鼠标是 medium / mini / 商品 handle / "model:<型号名>"；「其他外设」是官网商品页
        self.kind, self.img_size = kind, size
        self.chosen_product = None
        self.products: list[dict] = []
        self.items: list[dict] = []
        self.cards: list[ThumbCard] = []
        self.result_image = None
        self.bridge = ImageBridge(self)
        self.bridge.items.connect(self._on_items)
        self.bridge.products.connect(self._on_products)
        self.bridge.thumb.connect(self._on_thumb)
        self.bridge.ready.connect(self._on_ready)

        site = product_images.site_of(kind, size) or "官网"
        self.viewLayout.addWidget(SubtitleLabel("官网产品图", self))
        tip = CaptionLabel(f"来自 {site} · 只存在本机 · 点一张就用", self)
        tip.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        self.viewLayout.addWidget(tip)
        if kind == "mouse":
            row = QHBoxLayout()
            row.addWidget(BodyLabel("款式", self))
            self.product_box = ComboBox(self)
            self.product_box.setMinimumWidth(420)
            self.product_box.addItem("加载中…")
            self.product_box.setEnabled(False)
            self.product_box.currentIndexChanged.connect(self._product_changed)
            row.addWidget(self.product_box)
            row.addStretch()
            self.viewLayout.addLayout(row)
        self.status = BodyLabel("正在获取图片列表…", self)
        self.viewLayout.addWidget(self.status)
        sa = ScrollArea(self)
        sa.setWidgetResizable(True)
        sa.setStyleSheet("QScrollArea{background:transparent;border:none}#grid{background:transparent}")
        holder = QWidget()
        holder.setObjectName("grid")
        self.grid = QGridLayout(holder)
        self.grid.setSpacing(10)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        sa.setWidget(holder)
        sa.setMinimumSize(590, 360)
        self.viewLayout.addWidget(sa)
        self.yesButton.hide()
        self.cancelButton.setText("关闭")
        self.widget.setMinimumWidth(640)
        self._load()

    def _product_changed(self, i: int) -> None:
        if 0 <= i < len(self.products) and self.products[i]["handle"] != self.img_size:
            self.img_size = self.products[i]["handle"]
            self._load()

    def _on_products(self, got) -> None:
        import product_images
        self.product_box.blockSignals(True)
        self.product_box.clear()
        if isinstance(got, Exception) or not got[0]:
            self.product_box.addItems(["X2 CrazyLight Medium（标准款）", "X2 CrazyLight Mini（标准款）"])
            self.products = [{"handle": h} for h in product_images.PULSAR_HANDLES.values()]
            want = product_images.resolve_pulsar(self.img_size)
        else:
            self.products, want = got
            self.product_box.addItems([product_images.product_label(p) for p in self.products])
        self.img_size = want
        handles = [p["handle"] for p in self.products]
        self.product_box.setCurrentIndex(handles.index(want) if want in handles else 0)
        self.product_box.blockSignals(False)
        self.product_box.setEnabled(True)

    def _load(self) -> None:
        for c in self.cards:
            discard(c)
        self.cards, self.items = [], []
        self.status.setText("正在获取图片列表…")
        kind, size, bridge = self.kind, self.img_size, self.bridge
        need_products = kind == "mouse" and not self.products

        def work():
            import product_images
            variant = size
            if need_products:  # Pulsar：先拿全部鼠标，按读到的型号定位到对应款式
                try:
                    prods = product_images.pulsar_products()
                    variant = product_images.resolve_pulsar(size, prods)
                    bridge.products.emit((prods, variant))
                except Exception as e:  # noqa: BLE001
                    variant = product_images.resolve_pulsar(size)
                    bridge.products.emit(e)
            try:
                bridge.items.emit(product_images.candidates(kind, variant))
            except Exception as e:  # noqa: BLE001
                bridge.items.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _on_items(self, items) -> None:
        if isinstance(items, Exception):
            self.status.setWordWrap(True)
            self.status.setText("连不上官网，拿不到图片。检查一下网络再试，或者改用本地图片。")
            self.status.setToolTip(str(items))
            return
        self.items = items
        self.status.setText(f"共 {len(items)} 张")
        for i, it in enumerate(items):
            card = ThumbCard(i, it["label"])
            card.clicked.connect(self._pick)
            self.grid.addWidget(card, i // 4, i % 4)
            self.cards.append(card)
        bridge = self.bridge

        def work():
            import product_images
            for i, it in enumerate(items):
                try:
                    img = product_images.decode(product_images.get_image(it["thumb"]))
                    if max(img.width(), img.height()) > 360:
                        img = img.scaled(360, 360, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    bridge.thumb.emit(i, img)
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=work, daemon=True).start()

    def _on_thumb(self, i: int, img) -> None:
        if i < len(self.cards):
            self.cards[i].set_image(img)

    def _pick(self, i: int) -> None:
        self.status.setText(f"正在下载并处理「{self.items[i]['label']}」…")
        for c in self.cards:
            c.setEnabled(False)
        fetch_official_image(self.kind, self.items[i]["full"], self.bridge)

    def _on_ready(self, kind: str, img) -> None:
        if isinstance(img, Exception):
            self.status.setText(f"下载失败：{img}")
            for c in self.cards:
                c.setEnabled(True)
            return
        self.result_image = img
        if self.kind == "mouse":
            import product_images
            self.chosen_product = product_images.resolve_pulsar(self.img_size)
        self.accept()


class ImageMixin:
    """「从官网选择 / 本地图片 / 恢复默认」：需要 self.reset_btn。
    img_source：product_images.SOURCES 里的来源（mouse / headset / keyboard / rakka / mic）；
    img_stem：图片文件名前缀（和 DeviceArt.stem 一致）。没设时用 self.art 的。"""

    def _img_source(self) -> str:
        return getattr(self, "img_source", None) or self.art.kind

    def _img_stem(self) -> str:
        return getattr(self, "img_stem", None) or self.art.stem

    def official_image(self) -> None:
        win = self.window()
        initial = ""
        if self._img_source() == "mouse":
            remembered = win.ui.get("mouse_products", {}).get(getattr(self, "key", None) or "")
            initial = remembered or "model:" + getattr(self, "model_text", "X2 CrazyLight")
        elif self._img_source() in ("rog", "razer"):
            initial = "model:" + getattr(self, "model_text", "")
        dlg = OfficialImageDialog(self._img_source(), initial, win)
        if dlg.exec() and dlg.result_image is not None:
            save_device_image(self._img_stem(), dlg.result_image)
            DeviceArt.reload_stem(self._img_stem())
            self.reset_btn.show()
            if self._img_source() == "mouse" and getattr(self, "key", None) and dlg.chosen_product:
                prods = dict(win.ui.get("mouse_products", {}))
                prods[self.key] = dlg.chosen_product  # 记住这只鼠标对应的款式
                win.set_ui("mouse_products", prods)

    def choose_image(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        f, _ = QFileDialog.getOpenFileName(self, "选择图片", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not f:
            return
        if QPixmap(f).isNull():
            InfoBar.error("无法读取图片", f, parent=self.window(), position=InfoBarPosition.TOP_RIGHT)
            return
        self._remove_image()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, DATA_DIR / f"{self._img_stem()}_image{Path(f).suffix.lower()}")
        DeviceArt.reload_stem(self._img_stem())
        self.reset_btn.show()

    def _remove_image(self) -> None:
        while (p := custom_device_image(self._img_stem())) is not None:
            p.unlink()

    def reset_image(self) -> None:
        self._remove_image()
        DeviceArt.reload_stem(self._img_stem())
        self.reset_btn.hide()


NOISE_NAMES = {"off": "关闭", "transparency": "通透", "anc": "主动降噪"}
IME_NAMES = {"zh": "中文", "en": "英文", "us": "美式键盘"}
IME_SHORT = {"zh": "中", "en": "EN", "us": "US"}  # 输入法提示卡的大字  # 输入法（ime.py；从 FlowIME 搬来）


class HeadsetCard(ImageMixin, QWidget):
    """赛睿 Arctis Nova Pro Wireless 详情：电量 / 备用电池 / 降噪模式 / 外观。
    Sonar 是软件不是耳机：它现在用的配置显示在场景页 Sonar 卡每个通道旁边（2026-12-08 挪走）。"""

    def __init__(self, ctl: Controller, parent=None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.art = DeviceArt("headset", self, w=tk.DETAIL_ART_W, h=tk.DETAIL_ART_H)
        hero, mid = detail_hero(self, self.art, "SteelSeries · 我的耳机", self)
        outer.addLayout(hero)
        self.model = SubtitleLabel("SteelSeries Arctis Nova Pro Wireless", self)
        self.model.setWordWrap(True)
        mid.addWidget(self.model)
        self.v_conn = caption("—", self)
        mid.addWidget(self.v_conn)
        self.note = caption("", self)
        self.note.setWordWrap(True)
        mid.addWidget(self.note)
        mid.addSpacing(10)
        facts = QHBoxLayout()
        facts.setSpacing(0)  # 展台风格：数值块之间靠细竖线分开，不留缝（横线才连得上）
        self.bar_main, self.v_main, w_main = self._battery_row("耳机电量")
        self.bar_spare, self.v_spare, w_spare = self._battery_row("备用电池")
        self.v_noise = FactTile("降噪", self)
        facts.addWidget(w_main, 1)
        facts.addWidget(w_spare, 1)
        facts.addWidget(self.v_noise, 1)
        mid.addLayout(facts)
        # 续航：充满 / 换电池以后开着用了多久 + 预计还能用多久（只读电量推算）
        self.v_runtime = RuntimeTile("headset", HEADSET_RUNTIME_TIP, self)
        mid.addSpacing(tk.S2)
        mid.addWidget(self.v_runtime)
        mid.addSpacing(12)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新", self)
        self.refresh_btn.clicked.connect(self.refresh)
        btns.addWidget(self.refresh_btn)
        btns.addSpacing(8)
        self.updated = fit_caption(self)
        btns.addWidget(self.updated, 1)
        btns.addStretch()
        mid.addLayout(btns)
        mid.addStretch()

        outer.addSpacing(tk.SECTION_GAP + 8)
        self.history = RuntimeHistory("headset", self)  # 续航记录：充电 / 换电池记录
        outer.addWidget(self.history)
        outer.addSpacing(tk.SECTION_GAP)
        g = group("降噪", self)
        self.seg = SegmentedWidget(self)
        for key in ("off", "transparency", "anc"):
            self.seg.addItem(key, NOISE_NAMES[key])
        self._setting_seg = False
        self.seg.currentItemChanged.connect(self._seg_changed)
        g.addSettingCard(badge_card([("切换场景时按场景设置", "neutral")], FIF.HEADPHONE, "降噪模式",
                                    "在这里手动切换后，下次切换场景时会按场景的设置覆盖", self.seg, g))
        outer.addWidget(g)

        outer.addSpacing(tk.SECTION_GAP)
        g3 = group("外观", self)
        g3.addSettingCard(image_card(self, "headset", g3))
        outer.addWidget(g3)
        self.reset_btn.setVisible(custom_device_image("headset") is not None)

        self.info: dict = {}
        self._manual = False
        ctl.headset_info.connect(self.on_info)

    def _battery_row(self, title: str):
        tile = FactTile(title, self)
        bar = RingGauge(40, tile)
        bar.setToolTip("耳机按 8 档上报电量，每档 12.5%")
        tile.side.addWidget(bar)
        lbl = tile.cap
        lbl.base = title
        lbl.tile = tile
        return bar, lbl, tile

    def refresh(self) -> None:
        self._manual = True
        self.refresh_btn.setEnabled(False)
        self.ctl.read_headset()

    def _seg_changed(self, key: str) -> None:
        if self._setting_seg:
            return
        self.note.setText(f"正在切换到「{NOISE_NAMES[key]}」…")
        self.note.show()
        self.ctl.set_headset_mode(key)

    @staticmethod
    def _set_bar(bar, lbl, pct, charging=False, low_at=20) -> None:
        base = getattr(lbl, "base", "")
        tile = getattr(lbl, "tile", None)
        if pct is None:
            bar.set(None)
            lbl.setText(base)
            if tile:
                tile.setText("—")
            return
        low = pct <= low_at and not charging
        c = tk.color("bad") if low else (tk.color("ok") if charging else themeColor())
        bar.set(pct, charging, c)
        lbl.setText(base + (" · 充电中" if charging else "") + (" · 电量低" if low else ""))
        if tile:
            tile.setText(f"{pct}%")

    def runtime_info(self) -> dict | None:
        """耳机续航计时的结果；没记录时返回 None。读不到电量（关机）时沿用上次记下的电量。"""
        rt = getattr(self.ctl, "headset_runtime", None)
        if rt is None:
            return None
        i = self.info
        pct = i.get("battery") if i.get("connected") and not i.get("charging") else None
        return rt.info("headset", pct)

    def on_info(self, info: dict) -> None:
        self.info = info
        rt = getattr(self.ctl, "headset_runtime", None)
        if rt is not None and "error" not in info and info.get("connected") and info.get("battery") is not None:
            rt.update("headset", info["battery"], bool(info.get("charging")))  # 只读：只记电量读数
        self.v_runtime.show_info(self.runtime_info())
        self.history.refresh(rt, "headset")
        self.refresh_btn.setEnabled(True)
        manual, self._manual = self._manual, False
        self.updated.setText(f"更新于 {info.get('time', '')}" + ("（演示数据）" if info.get("demo") else ""))
        if "error" in info:
            self.v_conn.setText("未检测到基座")
            self.note.setText(info["error"])
            self.note.show()
            self._set_bar(self.bar_main, self.v_main, None)
            self._set_bar(self.bar_spare, self.v_spare, None)
            self.v_noise.setText("—")
            self.seg.setEnabled(False)
            if manual or info.get("from_set"):
                InfoBar.warning("耳机", info["error"], duration=5000, parent=self.window(),
                                position=InfoBarPosition.TOP_RIGHT)
            return
        self.model.setText("SteelSeries " + info.get("model", "Arctis Nova Pro Wireless"))
        self._set_bar(self.bar_spare, self.v_spare, info.get("spare_battery"), low_at=0)
        if not info.get("connected"):
            self.v_conn.setText("基座已连接 · 耳机未连接")
            self.note.setText("耳机关机或不在基座范围内")
            self.note.show()
            self._set_bar(self.bar_main, self.v_main, None)
            self.v_noise.setText("—")
            self.seg.setEnabled(False)
            return
        self.v_conn.setText("已连接（无线基座）")
        self.note.setText("")  # 「切换场景时会覆盖」已经写在降噪卡的徽章上
        self.note.hide()
        self._set_bar(self.bar_main, self.v_main, info.get("battery"), info.get("charging"))
        self.seg.setEnabled(True)
        mode = info.get("noise_mode")
        self.v_noise.setText(NOISE_NAMES.get(mode, "—"))
        if mode in NOISE_NAMES:
            self._setting_seg = True
            self.seg.setCurrentItem(mode)
            self._setting_seg = False


def split_mice(devices: list[dict]) -> tuple[list[dict], list[dict]]:
    """连了哪只就显示哪只：
    有鼠标通过接收器在线 → 只显示这些；否则显示有线连接的；都没有 → 显示（休眠中的）接收器。
    返回 (显示的, 其余只在底部一行里提一下的)。"""
    ok = [d for d in devices if "error" not in d]
    active = [d for d in ok if not d.get("wired") and d.get("online")]
    if not active:
        active = [d for d in ok if d.get("wired")]
    if not active:
        return devices, []
    return active, [d for d in devices if d not in active]


class RenameDialog(MessageBoxBase):
    def __init__(self, current: str, parent, others: list[tuple[str, str]] | None = None,
                 wired: bool = False) -> None:
        super().__init__(parent)
        self.others = others or []
        self.viewLayout.addWidget(SubtitleLabel("这只鼠标", self))
        self.alias_box = None
        if self.others:
            t = CaptionLabel("接收器和数据线会被认成两只鼠标；选上是哪一只，名字和图片就共用" if wired else
                             "命名过的鼠标（比如换了 USB 口）直接选它", self)
            t.setWordWrap(True)
            t.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
            self.viewLayout.addWidget(t)
            row = QHBoxLayout()
            row.addWidget(BodyLabel("这是", self))
            self.alias_box = ComboBox(self)
            self.alias_box.addItems(["一只单独的鼠标（自己起名）"] + [n for _, n in self.others])
            self.alias_box.setMinimumWidth(260)
            self.alias_box.currentIndexChanged.connect(lambda i: self.edit.setEnabled(i == 0))
            row.addWidget(self.alias_box)
            row.addStretch()
            self.viewLayout.addLayout(row)
        tip = CaptionLabel("比如「粉色」「东京限定」；留空显示型号", self)
        tip.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        self.viewLayout.addWidget(tip)
        self.edit = LineEdit(self)
        self.edit.setText(current)
        self.edit.setMinimumWidth(320)
        self.viewLayout.addWidget(self.edit)
        self.yesButton.setText("保存")
        self.cancelButton.setText("取消")

    def alias(self) -> str | None:
        if self.alias_box is None or self.alias_box.currentIndex() <= 0:
            return None
        return self.others[self.alias_box.currentIndex() - 1][0]


class FactTile(QFrame):
    """详情页的关键数值块：说明 + 数值（可放额外控件）。"""

    def __init__(self, label: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("fact")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(10)
        self.side = QHBoxLayout()
        lay.addLayout(self.side)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.cap = fit_caption(self, label)  # 窄窗口下说明末尾省略，不把一排数值撑宽
        self.value = SwapLabel("—", self)  # 数变了换数（旧的上移淡出），刚读到不播
        self.value.setFont(wall_font(self.VALUE_SIZE, self.value.font(), True))
        col.addWidget(self.cap)
        col.addWidget(self.value)
        lay.addLayout(col, 1)

    VALUE_SIZE = tk.F_HERO

    def setText(self, text: str) -> None:  # 兼容原来直接给标签 setText 的代码
        self.value.setText(text)

    def text(self) -> str:
        return self.value.text()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        QTimer.singleShot(0, self._align)

    def _align(self) -> None:
        """一行里的第一块不缩进，和标题、细线左对齐。"""
        lay = self.layout()
        m, left = lay.contentsMargins(), 0 if self._first_in_row() else 14
        if m.left() != left:
            lay.setContentsMargins(left, m.top(), m.right(), m.bottom())

    def _first_in_row(self) -> bool:
        par = self.parentWidget()
        if par is None:
            return True
        return not any(isinstance(w, FactTile) and w is not self and w.isVisible() and abs(w.y() - self.y()) < 4
                       and w.x() < self.x() for w in par.children())

    def paintEvent(self, e) -> None:
        """展台风格（2026-12-01）：不画方框；上面一道细线，同一行里不是第一块的左边一道竖线。"""
        p = QPainter(self)
        p.setPen(QPen(tk.color("hair"), 1))
        w, h = self.width(), self.height()
        p.drawLine(QPointF(0, 0.5), QPointF(w, 0.5))
        if not self._first_in_row():
            p.drawLine(QPointF(0.5, 10), QPointF(0.5, h - 10))


class HeroPanel(QFrame):
    """设备详情顶部的展台面板（2026-12-01 效果图）：左边一块打光的产品区（细线隔开），右边信息。
    带背景的实拍图（八宝 60 HE 那种）铺满产品区，不缩成小方块。
    窗口窄（面板宽不到 NARROW_BELOW）时产品区收成 STAGE_NARROW、信息列边距变小，内容不被裁掉。"""
    STAGE_W = 300
    STAGE_NARROW = 180
    NARROW_BELOW = 880

    def __init__(self, art: "DeviceArt", parent=None) -> None:
        super().__init__(parent)
        self.art = art
        self._shot: tuple | None = None
        art.stage = False
        art.glow = False
        art.setFixedSize(self.STAGE_W - 48, 230)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.stage = QWidget(self)
        self.stage.setFixedWidth(self.STAGE_W)
        sl = QVBoxLayout(self.stage)
        sl.setContentsMargins(0, 8, 40, 8)
        sl.addStretch()
        sl.addWidget(art, 0, Qt.AlignLeft)
        sl.addStretch()
        self.stage.setMinimumHeight(170 if art.kind == "keyboard" else 250)  # 键盘是扁的，不留一大块空
        lay.addWidget(self.stage)
        self.info = QVBoxLayout()
        self.info.setContentsMargins(0, 8, 0, 14)
        self.info.setSpacing(2)
        lay.addLayout(self.info, 1)
        self._narrow = False

    def _set_narrow(self, narrow: bool) -> None:
        self._narrow = narrow
        sw = self.STAGE_NARROW if narrow else self.STAGE_W
        self.stage.setFixedWidth(sw)
        self.art.setFixedSize(sw - 48, 190 if narrow else 230)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        if not self._narrow:  # 窄了会收产品区：按收起后的宽度报，不然父布局永远不给窄
            hint.setWidth(hint.width() - (self.STAGE_W - self.STAGE_NARROW))
        return hint

    def resizeEvent(self, e) -> None:
        narrow = self.width() < self.NARROW_BELOW
        if narrow != self._narrow:
            self._set_narrow(narrow)
        super().resizeEvent(e)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        st = QRectF(0, 8, self.stage.width() - 40, r.height() - 22)
        clip = QPainterPath()
        clip.addRoundedRect(st, tk.R_CARD, tk.R_CARD)
        self.art.hide()  # 只借它读图和画插画
        if is_photo(self.art.pix):
            pm = self.art.pix
            sc = max(st.width() / pm.width(), st.height() / pm.height())
            sw, sh = st.width() / sc, st.height() / sc
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(st, pm, QRectF((pm.width() - sw) / 2, (pm.height() - sh) / 2, sw, sh))
            p.restore()
        else:  # 靠左和标题对齐
            w, h = int(st.width()), min(190 if self._narrow else 230, int(r.height()) - 22)
            pm = SettingCell._pixmap(self, w, h)
            p.drawPixmap(QPointF(-SettingCell._gaps(self, pm)[0], max(8.0, (r.height() - 14 - h) / 2)), pm)

    @property
    def brand(self) -> str:
        """品牌键：鼠标详情由 set_brand 设（Pulsar / ROG / 雷蛇），其他按产品图种类认。"""
        import brand_logos
        if getattr(self, "_brand", ""):
            return self._brand
        st = getattr(self.art, "stem", "")
        return brand_logos.brand_of(st if st in ("headset", "keyboard", "rakka", "mic") else self.art.kind)

    @brand.setter
    def brand(self, value: str) -> None:
        self._brand = value
        if self.window() is not self:
            self.window().update()  # 水印画在页面标题右边


def image_card(owner, kind: str, parent) -> SettingCard:
    """「外观 › 产品图片」：从官网选 / 本地图片 / 恢复默认。owner 是带 ImageMixin 的设备详情，kind 是图片来源。"""
    import product_images
    site = product_images.site_of(kind)
    row = QWidget(parent)
    rl = QHBoxLayout(row)
    rl.setContentsMargins(0, 0, 0, 0)
    rl.setSpacing(8)
    owner.web_btn = PushButton(FIF.GLOBE, "从官网选择…", row)
    owner.web_btn.clicked.connect(owner.official_image)
    owner.img_btn = PushButton(FIF.PHOTO, "本地图片…", row)
    owner.img_btn.clicked.connect(owner.choose_image)
    owner.reset_btn = TransparentPushButton("恢复默认", row)
    owner.reset_btn.clicked.connect(owner.reset_image)
    for b in (owner.web_btn, owner.img_btn, owner.reset_btn):
        rl.addWidget(b)
    owner.web_btn.setToolTip(f"从官网（{site}）挑一张：颜色、角度都可以选")
    owner.web_btn.installEventFilter(ToolTipFilter(owner.web_btn))
    owner.reset_btn.setToolTip("删掉换上的图片，恢复成 Presto 自带的插画")
    owner.reset_btn.installEventFilter(ToolTipFilter(owner.reset_btn))
    return badge_card([("只存在本机", "neutral")], FIF.PHOTO, "产品图片",
                      f"可以从官网（{site}）选一张，也可以用你自己的图片；图片只保存在本机", row, parent)


# 官方网页驱动（浏览器里调设备的官网工具）。赛睿耳机（SteelSeries GG）和 Shure MV7+（MOTIV Mix）只有电脑软件，没有网页版。
WEB_DRIVERS = {
    "mouse": ("https://bbb.pulsar.gg/", "Pulsar 官方网页驱动（Bibimbap）：DPI、按键、抬升高度等"),
    "keyboard": ("https://drives-hid.wuquestudio.cn/hub/performance", "无缺官方网页驱动：键程、快速触发、各套板载配置的内容"),
    "rakka": ("https://kb.rakka.dev/#/", "Rakka 官方网页驱动：键程、快速触发、各套板载配置的内容（需固件 0.4.0 以上）"),
}


def web_driver_button(kind: str, parent) -> PushButton:
    """设备详情里的「官方网页驱动」按钮：用系统默认浏览器打开官网驱动页。"""
    url, what = WEB_DRIVERS[kind]
    btn = PushButton(FIF.LINK, "官方网页驱动", parent)
    btn.setToolTip(f"{what}\n在浏览器打开 {url}\n网页驱动连着设备时 Presto 读写不到它，调完关掉网页")
    btn.installEventFilter(ToolTipFilter(btn))
    btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
    return btn


def detail_hero(owner, art: "DeviceArt", eyebrow: str, parent) -> tuple[QHBoxLayout, QVBoxLayout]:
    """设备详情顶部：展台面板（左边打光的产品图，右边信息列）。返回 (整行布局, 信息列布局)。"""
    hero = QHBoxLayout()
    hero.setSpacing(0)
    panel = HeroPanel(art, parent)
    owner.hero_panel = panel
    hero.addWidget(panel)
    panel.info.addWidget(caption(eyebrow, panel))
    return hero, panel.info


class KeyboardCard(ImageMixin, QWidget):
    """键盘详情：当前板载配置、各套配置名称、回报率。配置内容在官方网页驱动里调，这里只读 / 按场景切换。
    八宝 60 HE 和 Rakka 60 Atlas 共用，靠参数区分。"""

    def __init__(self, ctl: Controller, parent=None, *, stem: str = "keyboard",
                 brand: str = "无缺 WuqueStudio · 我的键盘", model: str = "八宝 BABAO60 HE",
                 count: int = 4, signal=None, reader=None, has_rate: bool = True,
                 profile_key: str = "keyboard_profile") -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.info: dict = {}
        self.key = None
        self.count = count
        self.has_rate = has_rate
        self.profile_key = profile_key
        self._reader = reader or ctl.read_keyboard
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.art = DeviceArt("keyboard", self, stem, w=tk.DETAIL_ART_W, h=tk.DETAIL_ART_H)
        hero, mid = detail_hero(self, self.art, brand, self)
        outer.addLayout(hero)
        self.model = SubtitleLabel(model, self)
        mid.addWidget(self.model)
        self.hero_badges = BadgeRow(self)
        self.hero_badges.setContentsMargins(0, 0, 0, 0)
        mid.addSpacing(2)
        mid.addWidget(self.hero_badges)
        self.hero_badges.set(self.HERO)
        self.note = caption("", self)  # 只在读不到键盘时显示原因
        self.note.setWordWrap(True)
        self.note.hide()
        mid.addWidget(self.note)
        mid.addSpacing(10)
        facts = QHBoxLayout()
        facts.setSpacing(0)  # 展台风格：数值块之间靠细竖线分开，不留缝（横线才连得上）
        self.v_profile = FactTile("当前板载配置", self)
        self.v_rate = FactTile("回报率", self)
        self.v_conn = FactTile("连接", self)
        self.v_count = FactTile("板载配置", self)
        facts.addWidget(self.v_profile, 2)
        facts.addWidget(self.v_rate, 1)
        facts.addWidget(self.v_conn, 1)
        facts.addWidget(self.v_count, 1)
        self.v_rate.setVisible(has_rate)
        self.v_count.setVisible(not has_rate)  # 没有回报率可读的键盘，用配置数补齐这一排
        self.v_count.setText(f"{count} 套")
        mid.addLayout(facts)
        mid.addSpacing(12)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新", self)
        self.refresh_btn.clicked.connect(self.refresh)
        btns.addWidget(self.refresh_btn)
        self.driver_btn = web_driver_button(stem, self)
        btns.addWidget(self.driver_btn)
        btns.addSpacing(8)
        self.updated = fit_caption(self)
        btns.addWidget(self.updated, 1)
        btns.addStretch()
        mid.addLayout(btns)
        mid.addStretch()

        outer.addSpacing(tk.SECTION_GAP + 8)
        g = group("板载配置", self)
        self.rows: list[SettingCard] = []
        self.row_state: list[BadgeRow] = []
        self.row_switch: list[PushButton] = []
        self.row_use: list[NativeDropDownButton] = []
        for n in range(count):
            w = QWidget(g)
            wl = QHBoxLayout(w)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setSpacing(tk.S2)
            st = BadgeRow(w)
            wl.addWidget(st)
            use = NativeDropDownButton("用于…", w)
            use.setToolTip("勾选用这套的场景")
            use.build_menu = lambda n=n: self._use_menu(n + 1)
            sw = PushButton("切到这套", w)
            sw.setToolTip("马上切过去 · 切换场景时仍按场景设置")
            sw.clicked.connect(lambda _=False, n=n: self._switch_to(n + 1))
            wl.addWidget(sw)
            wl.addWidget(use)  # 「用于…」固定在最右边，各行对齐
            card = setting_card(FIF.TILES, f"配置 {n + 1}", None, w, g)
            g.addSettingCard(card)
            self.rows.append(card)
            self.row_state.append(st)
            self.row_switch.append(sw)
            self.row_use.append(use)
        outer.addWidget(g)
        outer.addSpacing(tk.SECTION_GAP)
        g3 = group("外观", self)
        self.img_source = stem  # 八宝：Meletrix 官方商店；Rakka：rakka.dev
        g3.addSettingCard(image_card(self, stem, g3))
        outer.addWidget(g3)
        self.reset_btn.setVisible(custom_device_image(stem) is not None)
        (signal or ctl.keyboard_info).connect(self.on_info)

    HERO = [("按场景切换", "neutral", "在「场景」页给每个场景选一套；离开场景、暂停或退出 Presto 时切回启动时的那套"),
            ("配置内容在官方网页驱动里调", "neutral", "键程、快速触发等在官方网页驱动里调；Presto 只切换用哪一套")]

    def refresh(self) -> None:
        self.refresh_btn.setEnabled(False)
        self._reader()

    def names(self) -> list[str]:
        names = list(self.info.get("names") or [])
        return (names + [""] * self.count)[:self.count]

    def _switch_to(self, n: int) -> None:
        for b in self.row_switch:
            b.setEnabled(False)  # 读回来以后 on_info 再按状态打开
        self.ctl.switch_kb_profile(self.profile_key, n)

    def _use_menu(self, n: int) -> "TrayMenu":
        """勾选哪些场景用第 n 套：勾上 = 那个场景设成这套（原来设的别的套被换掉），去掉 = 那个场景不改键盘配置。"""
        m = TrayMenu("", self)
        sp = getattr(self.window(), "scenes", None)
        raw = (sp.raw if sp is not None else getattr(self.ctl, "raw", None)) or {}
        items = [("默认", raw.get("default", {}))] + [(sc.get("name", ""), sc) for sc in raw.get("scene", [])]
        for i, (name, sc) in enumerate(items):
            a = m.add(None, name)
            a.setCheckable(True)
            a.setChecked(sc.get(self.profile_key) == n)
            other = sc.get(self.profile_key)
            if isinstance(other, int) and other != n:
                a.setText(f"{name}（现在是配置 {other}）")
            a.setEnabled(sp is not None)
            a.toggled.connect(lambda on, i=i: sp.set_scene_value(i, self.profile_key, n if on else None))
        return m

    def usage(self) -> dict[int, list[str]]:
        """配置号（1 起）→ 会切到它的场景名，按场景列表顺序。读的是当前已保存的配置。"""
        raw = getattr(self.ctl, "raw", None) or {}
        out: dict[int, list[str]] = {}
        d = raw.get("default", {})
        if isinstance(d.get(self.profile_key), int):
            out.setdefault(d[self.profile_key], []).append("默认")
        for sc in raw.get("scene", []):
            n = sc.get(self.profile_key)
            if isinstance(n, int):
                out.setdefault(n, []).append(sc.get("name", ""))
        return out

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self.info:
            self.on_info(self.info)  # 场景可能刚改过

    def on_info(self, info: dict) -> None:
        self.info = info
        self.refresh_btn.setEnabled(True)
        self.updated.setText(f"更新于 {info.get('time', '')}" + ("（演示数据）" if info.get("demo") else ""))
        use = self.usage()
        ap = getattr(self.ctl, "applier", None)
        start = ap.baseline.get(self.profile_key) if ap is not None else None
        names = self.names()
        err = "error" in info
        cur = None if err else info.get("current")
        self.note.setVisible(err)
        if err:
            self.note.setText(info["error"])
            self.hero_badges.set([("未连接", "warn", "场景里设置了也会自动跳过", True)])
            self.v_profile.setText("—")
            self.v_rate.setText("—")
            self.v_conn.setText("未连接")
        else:
            self.hero_badges.set(self.HERO)
            self.v_profile.setText(f"{cur + 1} · {names[cur] or '未命名'}" if isinstance(cur, int) else "—")
            r = info.get("polling_rate")
            self.v_rate.setText(f"{r} Hz" if r else "—")
            self.v_conn.setText("有线")
        last = getattr(self, "_last_cur", None)
        self._last_cur = cur
        if isinstance(cur, int) and isinstance(last, int) and cur != last and cur < len(self.rows):
            flash_widget(self.rows[cur])  # 键盘换了配置（场景切换 / 切到这套）：新的那一行亮一下
        for n, (card, st) in enumerate(zip(self.rows, self.row_state)):
            card.titleLabel.setText(f"配置 {n + 1} · {names[n] or '未命名'}")
            scenes = use.get(n + 1, [])
            card.setContent("用于：" + "、".join(scenes) if scenes else "没有场景使用")
            self.row_switch[n].setVisible(not err and isinstance(cur, int) and n != cur)
            self.row_switch[n].setEnabled(True)
            st.set([("正在使用", "ok", "键盘现在用的是这一套", True) if n == cur else None,
                    ("启动时的配置", "neutral", "离开场景、暂停或退出 Presto 时切回这一套") if start == n + 1 else None])


PAD_BATTERY_TIP = "接收器不把手柄电量交给 Windows"
FD_STATE_BADGE = {
    "busy": ("飞智空间站开着", "neutral", "开着时读不到电量和配置、也不切换 · 关掉它的窗口就行（后台服务不用关）"),
    "missing": ("没装飞智空间站", "warn", "电量和板载配置要靠飞智空间站的后台服务"),
}
PAD_HERO = ("按场景切换", "neutral", "在「场景」页给每个场景选一套板载配置；离开场景、暂停或退出 Presto 时切回启动时的那套")


def pad_battery(d: dict) -> tuple[int | None, bool]:
    """(大概百分比, 充电中)。飞智服务报 1~5 档 → 20%~100%；6 = 充电中；读不到 None。"""
    import flydigi
    b = (d.get("fd") or {}).get("battery")
    if b == flydigi.BATTERY_CHARGING:
        return None, True
    return flydigi.battery_pct(b or 0), False


def pad_profile(d: dict) -> tuple[int | None, str]:
    """(当前板载配置号 1 起, 名字)；读不到 (None, "")。"""
    fd = d.get("fd") or {}
    cur = fd.get("current")
    if not isinstance(cur, int):
        return None, ""
    name = next((c.get("title") or "" for c in fd.get("configs") or [] if c.get("id") == cur), "")
    return cur + 1, name


def pad_texts(d: dict) -> dict:
    """手柄读数 → 界面用的几段短字：conn 连接 / mode 模式 / level 电量（没有为 None）/ status 一行状态 / on 连着没有。"""
    import gamepad
    on = d.get("online") is not False
    fd = d.get("fd") or {}
    conn = gamepad.CONNECT_MODE.get(fd.get("connect")) or ("无线" if d.get("wired_report") is False else "USB")
    mode = (d.get("mode") or "").replace(" 模式", "")
    pct, charging = pad_battery(d)
    lvl = d.get("level")
    level = "充电中" if charging else (f"{pct}%" if pct is not None else
                                     gamepad.LEVEL_NAMES[lvl].removeprefix("电量") if lvl in gamepad.LEVEL_NAMES else None)
    n, name = pad_profile(d)
    return {"on": on, "conn": conn, "mode": mode, "level": level, "pct": pct, "charging": charging,
            "profile": n, "profile_name": name,
            "status": " · ".join(dict.fromkeys(x for x in (conn, mode) if x)) if on else "手柄没连上"}


def gamepad_level_frac(d: dict) -> float | None:
    import gamepad
    pct, _ = pad_battery(d)
    if pct is not None:
        return pct / 100
    lvl = d.get("level")
    return gamepad.LEVEL_PCT[lvl] / 100 if lvl in gamepad.LEVEL_PCT else None


def pad_full_name(d: dict) -> str:
    """「飞智 八爪鱼 4」：名字里已经带品牌（「飞智手柄」）就不重复。"""
    n, b = d.get("name") or "手柄", d.get("brand") or ""
    return n if not b or n.startswith(b) else f"{b} {n}"


class GamepadCard(ImageMixin, QWidget):
    """手柄详情：型号、电量、当前板载配置、连接，下面列出板载配置（用于哪些场景、正在用哪套）。
    飞智手柄的电量 / 配置经飞智空间站的后台服务读（`flydigi.py`）；其他手柄只有 HID 属性 + XInput 状态。
    插着才在设备页 / 概览出现（和 MV7+ 一样）。"""

    MAX_ROWS = 8

    def __init__(self, ctl: Controller, parent=None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.info: dict = {}
        self.key = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.art = DeviceArt("gamepad", self, "gamepad", w=tk.DETAIL_ART_W, h=tk.DETAIL_ART_H)
        hero, mid = detail_hero(self, self.art, "我的手柄", self)
        self.eyebrow = mid.itemAt(0).widget()
        outer.addLayout(hero)
        self.model = SubtitleLabel("手柄", self)
        mid.addWidget(self.model)
        self.hero_badges = BadgeRow(self)
        self.hero_badges.setContentsMargins(0, 0, 0, 0)
        mid.addSpacing(2)
        mid.addWidget(self.hero_badges)
        self.note = caption("", self)  # 只在找不到手柄时显示原因
        self.note.setWordWrap(True)
        self.note.hide()
        mid.addWidget(self.note)
        mid.addSpacing(10)
        facts = QHBoxLayout()
        facts.setSpacing(0)
        self.v_batt = FactTile("电量", self)
        self.v_profile = FactTile("当前板载配置", self)
        self.v_conn = FactTile("连接", self)
        self.v_mode = self.v_conn  # 旧名字：模式并进连接一格
        facts.addWidget(self.v_batt, 1)
        facts.addWidget(self.v_profile, 2)
        facts.addWidget(self.v_conn, 1)
        mid.addLayout(facts)
        mid.addSpacing(12)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新", self)
        self.refresh_btn.clicked.connect(self.refresh)
        btns.addWidget(self.refresh_btn)
        btns.addSpacing(8)
        self.updated = fit_caption(self)
        btns.addWidget(self.updated, 1)
        btns.addStretch()
        mid.addLayout(btns)
        mid.addStretch()

        outer.addSpacing(tk.SECTION_GAP + 8)
        self.editor = PadConfigEditor(ctl, self)  # 飞智：板载配置编辑（读到配置才显示）
        self.editor.hide()
        outer.addWidget(self.editor)
        self.cfg_gap = QWidget(self)
        self.cfg_gap.setFixedHeight(tk.SECTION_GAP + 8)
        self.cfg_gap.hide()
        outer.addWidget(self.cfg_gap)
        th = StrongBodyLabel(self)
        th.setTextFormat(Qt.RichText)
        th.setText(head_text("手柄测试", "动一动手柄看反应 · 离开页面自动停"))
        th.setContentsMargins(0, 0, 0, tk.S2)
        outer.addWidget(th)
        self.test = PadTestPanel(ctl, self)
        outer.addWidget(self.test)
        outer.addSpacing(tk.SECTION_GAP + 8)
        g3 = group("外观", self)
        self.img_source = "gamepad"
        card = image_card(self, "gamepad", g3)
        self.web_btn.hide()  # 飞智官网对程序一律人机验证，取不到官网图
        card.setToolTip("用你自己的图片 · 只存在本机")
        g3.addSettingCard(card)
        outer.addWidget(g3)
        self.reset_btn.setVisible(custom_device_image("gamepad") is not None)
        ctl.gamepad_info.connect(self.on_info)

    def refresh(self) -> None:
        self.refresh_btn.setEnabled(False)
        self.ctl.read_gamepads()

    def pad(self) -> dict | None:
        """第一个手柄（飞智优先）；没插返回 None。"""
        pads = self.info.get("pads") or []
        return next((p for p in pads if p.get("brand_key") == "flydigi"), pads[0] if pads else None)

    def configs(self) -> list[dict]:
        return list(((self.pad() or {}).get("fd") or {}).get("configs") or [])

    def names(self) -> list[str]:
        """板载配置名（按配置号排，1 起的第 n 个是 names[n - 1]）。"""
        cfgs = sorted(self.configs(), key=lambda c: c.get("id", 0))
        out = [""] * (max((c.get("id", 0) for c in cfgs), default=-1) + 1)
        for c in cfgs:
            if 0 <= c.get("id", -1) < self.MAX_ROWS:
                out[c["id"]] = c.get("title") or ""
        return out[:self.MAX_ROWS]

    def usage(self) -> dict[int, list[str]]:
        """配置号（1 起）→ 会切到它的场景名。"""
        raw = getattr(self.ctl, "raw", None) or {}
        out: dict[int, list[str]] = {}
        d = raw.get("default", {})
        if isinstance(d.get("pad_profile"), int):
            out.setdefault(d["pad_profile"], []).append("默认")
        for sc in raw.get("scene", []):
            n = sc.get("pad_profile")
            if isinstance(n, int):
                out.setdefault(n, []).append(sc.get("name", ""))
        return out

    def runtime_info(self) -> dict | None:
        """手柄续航计时的结果；没记录时返回 None。读不到电量时沿用上次记下的电量。"""
        rt = getattr(self.ctl, "pad_runtime", None)
        if rt is None:
            return None
        d = self.pad() or {}
        pct, charging = pad_battery(d)
        return rt.info("gamepad", None if charging or d.get("online") is False else pct)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self.info:
            self.on_info(self.info)  # 场景可能刚改过

    def on_info(self, info: dict) -> None:
        self.info = info
        self.refresh_btn.setEnabled(True)
        self.updated.setText(f"更新于 {info.get('time', '')}" + ("（演示数据）" if info.get("demo") else ""))
        self.note.setVisible("error" in info)
        if "error" in info:
            self.note.setText(info["error"])
        d = self.pad()
        if d is None:
            self.hero_badges.set([("未连接", "warn", "", True)])
            for f in (self.v_conn, self.v_profile, self.v_batt):
                f.setText("—")
            self._show_editor(None)
            return
        t = pad_texts(d)
        rt = getattr(self.ctl, "pad_runtime", None)
        if rt is not None and t["on"] and (t["pct"] is not None or t["charging"]):
            rt.update("gamepad", t["pct"] if t["pct"] is not None else 100, t["charging"])  # 只记电量读数
        self.model.setText(d.get("name") or "手柄")
        self.eyebrow.setText(" · ".join(x for x in (d.get("brand"), "我的手柄") if x))
        self.hero_panel.brand = d.get("brand_key", "")
        self.v_conn.setText(t["conn"] if t["on"] else "未连接")
        self.v_batt.setText(t["level"] or "—")
        fly = d.get("brand_key") == "flydigi"
        set_tip(self.v_batt, "飞智只报 5 档 · 约数" if t["pct"] is not None else
                ("XInput 只报 4 档" if t["level"] and not t["charging"] else
                 ("" if t["charging"] else (FD_STATE_BADGE.get(d.get("fd_state"), ("",) * 3)[2] or PAD_BATTERY_TIP))))
        self.v_profile.setText(f"{t['profile']} · {t['profile_name'] or '未命名'}" if t["profile"] else "—")
        model_en = d.get("model_en") or ""
        fd_badge = FD_STATE_BADGE.get(d.get("fd_state")) if fly else None
        if fly and d.get("fd_state") == "error":
            fd_badge = ("读不到配置", "warn", d.get("fd_reason", ""))
        self.hero_badges.set([
            ("已连接", "ok", "", True) if t["on"] else ("手柄没连上", "warn", "接收器插着 · 手柄关机或不在范围内", True),
            fd_badge,
            PAD_HERO if fly and d.get("fd") else None,
            (model_en, "neutral", f"Windows 里的名字：{d.get('product', '')}") if model_en and model_en != d.get("name") else None,
            (t["mode"], "neutral") if t["mode"] and t["mode"] != t["conn"] else None])
        self.test.set_pad(d)
        if d.get("fd"):
            PAD_NAMES[:] = self.names()
        self._show_editor(d)

    def _show_editor(self, d: dict | None) -> None:
        on = bool(d and d.get("fd") and d.get("online", True))
        self.editor.setVisible(on)
        self.cfg_gap.setVisible(on)
        if on:
            self.editor.set_pad(d)

RUNTIME_TIP = ("拔线以后连续用了多久（含休眠），充电时清零；只靠读电量推算。\n"
               "掉电 5% 以上、用够半小时后估算剩余。")
HEADSET_RUNTIME_TIP = ("拔线或换电池以后开机用了多久（关机不算），充电时清零；只靠读电量推算。\n"
                       "电量只有 8 档，掉两档、用够半小时后估算剩余，比较粗。")


RUNTIME_BASIS_TIP = {
    "now": "按这次实际使用时（不含休眠）掉电的速度估算，单位是实际使用的小时",
    "history": "这次掉的电还不够多，先按以往几次充电的平均耗电估算（实际使用的小时）",
    "wall": "按这次拔线以来的平均耗电估算（包括休眠的时间），用法变了会不准",
}


class RuntimeTile(FactTile):
    """续航数值块：已经用了多久（鼠标另有不含休眠的实际使用时间）+ 徽章（预计还能用多久 / 比平时快慢 / 从什么时候算起）。
    鼠标、耳机共用。"""
    VALUE_SIZE = tk.F_SUBTITLE
    WORDS = {
        "mouse": {"cap": "已连续使用", "wait": "拔掉充电线后开始计时", "charge": "拔线算起", "jump": "充电后算起"},
        "headset": {"cap": "已使用（开机时间）", "wait": "拔线或换上电池后开始计时", "charge": "拔线算起",
                    "jump": "换电池算起"},
    }

    def __init__(self, kind: str, tip: str, parent=None) -> None:
        self.kind = kind
        super().__init__(self.WORDS[kind]["cap"], parent)
        icon = IconWidget(FIF.STOP_WATCH, self)
        icon.setFixedSize(20, 20)
        self.side.addWidget(icon, 0, Qt.AlignVCenter)
        self.awake_cap = self.awake = None
        if kind == "mouse":  # 鼠标：「已连续使用」从拔线算（含休眠），旁边并排放不含休眠的实际使用时间
            col = QVBoxLayout()
            col.setSpacing(0)
            self.awake_cap = caption("实际使用（不含休眠）", self)
            self.awake = SwapLabel("—", self)
            self.awake.setFont(wall_font(tk.F_SUBTITLE, self.awake.font(), True))
            col.addWidget(self.awake_cap)
            col.addWidget(self.awake)
            self.layout().addLayout(col, 1)
        self.badges = BadgeRow(self)
        self.badges.shrink_to_zero = True
        self.layout().addWidget(self.badges, 0, Qt.AlignVCenter)
        set_tip(self, tip)
        self.hide()

    def show_info(self, r: dict | None) -> None:
        """r = BatteryRuntime.info() 的结果；None（没记录）时整块藏起来。"""
        self.setVisible(r is not None)
        if r is None:
            return
        w = self.WORDS[self.kind]
        if r.get("charging"):
            self.cap.setText("续航计时")
            self.setText("充电中")
            if self.awake is not None:
                self.awake_cap.hide()
                self.awake.hide()
            self.badges.set([(w["wait"], "neutral")])
            return
        self.cap.setText(w["cap"])
        self.setText(mouse_runtime.fmt_elapsed(r["elapsed"]))  # 时长要写全：先让徽章收起来
        self.value.setMinimumWidth(math.ceil(QFontMetricsF(self.value.font()).horizontalAdvance(self.value.text())) + 4)
        if self.awake is not None:
            self.awake_cap.show()
            self.awake.show()
            self.awake.setText(mouse_runtime.fmt_elapsed(r.get("awake", 0.0)))
            self.awake.setMinimumWidth(math.ceil(QFontMetricsF(self.awake.font()).horizontalAdvance(self.awake.text())) + 4)
            self.awake.setToolTip("鼠标醒着、Presto 每 20 秒都读得到电量的时间（休眠、关机、Presto 没开时不算）")
        items = []
        if r.get("remaining") is not None:
            items.append((f"预计还能用 {mouse_runtime.fmt_remaining(r['remaining'])}", "accent",
                          RUNTIME_BASIS_TIP.get(r.get("basis"), "")))
        c = r.get("compare")
        if c is not None and abs(c) >= 0.1:
            items.append((f"比平时{'快' if c > 0 else '省'} {round(abs(c) * 100)}%", "warn" if c > 0 else "neutral",
                          "这次实际使用时的耗电速度，和以往几次充电的平均比"))
        since = time.strftime("%m-%d %H:%M", time.localtime(r["since"]))
        why = r.get("why")
        if why in ("charge", "jump"):
            items.append((f"从 {since} {w[why]}", "neutral"))
        else:
            items.append((f"从 {since} 首次检测算起", "warn",
                          "Presto 没看到这次充电，从第一次读到电量时开始算，实际用的时间可能更长"))
        self.badges.set(items)


# ============================================================
#  续航记录：设备详情里的「按轮询率比较耗电」「充电记录」，「续航」页的卡片 / 每日使用 / 对比
# ============================================================
class FlipRow(QWidget):
    """一排内容：放得下横排，放不下（窄窗口）自动改成上下排，不把页面撑宽、不被裁掉。
    用法和 QHBoxLayout 一样往 self.box 里加；报的最小宽度按上下排算，父布局才肯给窄。"""

    def __init__(self, parent=None, spacing: int = tk.S6) -> None:
        super().__init__(parent)
        self.box = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(spacing)
        self.box.setSizeConstraint(QLayout.SetNoConstraint)

    def _items(self) -> list:
        return [it for it in (self.box.itemAt(i) for i in range(self.box.count())) if it and not it.isEmpty()]

    def row_min(self) -> int:
        items = self._items()
        return sum(it.minimumSize().width() for it in items) + self.box.spacing() * max(0, len(items) - 1)

    def vertical(self) -> bool:
        return self.box.direction() == QBoxLayout.TopToBottom

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(max((it.minimumSize().width() for it in self._items()), default=0), hint.height())

    def resizeEvent(self, e) -> None:
        vertical = self.width() < self.row_min()
        if vertical != self.vertical():
            self.box.setDirection(QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight)
        super().resizeEvent(e)


class PlainCard(QFrame):
    """一块内容：上边一条细线，里面放一个竖排布局 self.box；左右不留边，和标题对齐。"""

    def __init__(self, parent=None, margins=(0, 16, 0, 16), spacing: int = tk.S2) -> None:
        super().__init__(parent)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(*margins)
        self.box.setSpacing(spacing)

    def paintEvent(self, e) -> None:
        paint_rule(QPainter(self), QRectF(self.rect()))


RAW_WAIT = 3.0  # 开了原始数据这么久还没推送：提示没有
PAD_VIBRATE_TIP = "按下扳机 · 对应侧握把震动 · 扣得越深越强"
PAD_CIRC_TIP = ("转动摇杆画圆 · 记下轨迹和画圆平均误差\n"
                "飞智默认是矩形调教（多数游戏更快更准）；圆形调教指向性更好，适合球类和 FPS")
PAD_RAW_TIP = "手柄按键的原始状态 · 能看到 C / Z、背键 M1~M4 · 经飞智空间站服务读"


class PadDiagram(QWidget):
    """手柄测试里的手柄示意图：按下的键亮品牌黄，摇杆头跟着推的方向挪，LT / RT 按扣下的深度填充。
    飞智手柄用本机飞智空间站里的官方线框图和按键位置（`flydigi_art`，和官方测试页同一份；`set_art`）；
    没有时画自己的简笔线框，下面一排是 XInput 看不到的键（C / Z、背键…）。读不到的键画虚线。"""

    BASE_W, BASE_H = 400, 300
    key_clicked = Signal(int)  # 配置编辑里点了某个键（pickable 时）
    # 官方按键名 → 显示的字（十字键 / 选择 / 开始 / 摇杆画图形，不写字）
    ART_LABEL = {"Lt": "LT", "Rt": "RT", "Lb": "LB", "Rb": "RB", "Fn": "Fn"}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.art: dict | None = None
        self._svg = None
        self.keys: dict[int, bool] = {}
        self.lt = self.rt = 0
        self.left = self.right = (0.0, 0.0)
        self.extra: list[int] = []
        self.extra_live = False
        self.pickable = False
        self.show_depth = True  # LT / RT 下面写扣下的深度（配置编辑里不写）
        self.setMinimumSize(320, 250)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def key_at(self, pos) -> int | None:
        """官方线框图上这个位置是哪个键（摇杆底座算摇杆按下）；没有线框图 / 不在键上 None。"""
        if not self.art:
            return None
        import pad_test as pt
        aw, ah = self.art["size"]
        s = min(self.width() / aw, self.height() / ah)
        x = (pos.x() - (self.width() - aw * s) / 2) / s
        y = (pos.y() - (self.height() - ah * s) / 2) / s
        hit = None
        for d in self.art["keys"]:
            r = QRectF(d["position"]["x"], d["position"]["y"], d["size"]["width"], d["size"]["height"])
            if r.contains(QPointF(x, y)):
                kid = {240: pt.KEY_THL, 241: pt.KEY_THR}.get(d["id"], d["id"])
                if hit is None or d["id"] not in (240, 241):
                    hit = kid
        return hit

    def mousePressEvent(self, e) -> None:
        k = self.key_at(e.position()) if self.pickable else None
        if k is not None:
            self.key_clicked.emit(k)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self.pickable:
            self.setCursor(Qt.PointingHandCursor if self.key_at(e.position()) is not None else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def sizeHint(self) -> QSize:
        return QSize(self.BASE_W, self.BASE_H)

    def set_art(self, art: dict | None) -> None:
        """官方线框图 + 按键表（`flydigi_art.load` 的结果）；None = 用自己画的。"""
        self.art, self._svg = art, None
        self._svgs: dict[bool, object] = {}
        self.setMinimumSize(320, 330 if art else 250)
        if art:
            self._svg = self._renderer()
            if self._svg is None:
                self.art = None
        self.update()

    # 官方线框图是给深色界面画的（机身黑色一成透明度、V 字深灰）：深色主题下换亮一点，不然看不见
    DARK_SWAP = (('fill="#1E1F22"', 'fill="#FFFFFF"'), ('fill="#2E3035"', 'fill="#4A4D55"'))  # token-ok: 官方线框图换色

    def _renderer(self):
        dark = isDarkTheme()
        if dark not in self._svgs:
            from PySide6.QtSvg import QSvgRenderer
            svg = self.art["svg"]
            if dark:
                for a, b in self.DARK_SWAP:
                    svg = svg.replace(a, b)
            r = QSvgRenderer(svg.encode("utf-8"))
            self._svgs[dark] = r if r.isValid() else None
        return self._svgs[dark]

    def set_state(self, st: dict, extra: list[int], live: bool) -> None:
        self.keys, self.lt, self.rt = st.get("keys", {}), st.get("lt", 0), st.get("rt", 0)
        self.left, self.right = st.get("left", (0.0, 0.0)), st.get("right", (0.0, 0.0))
        self.extra, self.extra_live = extra, live
        self.update()

    def _key(self, p: QPainter, r: QRectF, on: bool, label: str = "", radius: float | None = None) -> None:
        p.setPen(QPen(tk.color("stroke2"), 1.2))
        p.setBrush(QColor(tk.BRAND) if on else tk.color("card"))
        rad = r.height() / 2 if radius is None else radius
        p.drawRoundedRect(r, rad, rad)
        if label:
            p.setPen(QColor(tk.INK) if on else tk.color("text2"))
            p.drawText(r, Qt.AlignCenter, label)

    def paintEvent(self, e) -> None:
        if self.art and self._svg is not None:
            self._svg = self._renderer() or self._svg
            self._paint_art()
            return
        import pad_test as pt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        extra_h = 34 if self.extra else 0
        s = min(self.width() / self.BASE_W, (self.height() - extra_h) / (self.BASE_H - 34))
        p.translate((self.width() - self.BASE_W * s) / 2, 0)
        p.scale(s, s)
        k = self.keys.get
        p.setFont(tk.font(tk.F_CAPTION))
        # 扳机：肩键上方，按深度从下往上填
        for x, val, name in ((78, self.lt, "LT"), (262, self.rt, "RT")):
            r = QRectF(x, 6, 60, 30)
            p.setPen(QPen(tk.color("stroke2"), 1.2))
            p.setBrush(tk.color("card"))
            p.drawRoundedRect(r, 6, 6)
            if val:
                f = QRectF(r.x(), r.bottom() - r.height() * val / 255, r.width(), r.height() * val / 255)
                p.save()
                clip = QPainterPath()
                clip.addRoundedRect(r, 6, 6)
                p.setClipPath(clip)
                p.fillRect(f, QColor(tk.BRAND))
                p.restore()
            p.setPen(QColor(tk.INK) if val > 127 else tk.color("text2"))
            p.setFont(tk.numeric_font(tk.F_CAPTION))
            p.drawText(r, Qt.AlignCenter, f"{name} {val}")
        p.setFont(tk.font(tk.F_CAPTION))
        self._key(p, QRectF(72, 44, 72, 16), bool(k(pt.KEY_LB)), "LB", 8)
        self._key(p, QRectF(256, 44, 72, 16), bool(k(pt.KEY_RB)), "RB", 8)
        # 机身：中间圆角矩形 + 两个握把
        body = QPainterPath()
        body.addRoundedRect(QRectF(60, 62, 280, 112), 46, 46)
        for cx in (108, 292):
            g = QPainterPath()
            g.addEllipse(QPointF(cx, 178), 52, 78)
            body = body.united(g)
        p.setPen(QPen(tk.color("stroke2"), 1.4))
        p.setBrush(tk.color("card2"))
        p.drawPath(body)
        # 摇杆：外圈 + 跟着推的方向挪的杆头；按下（L3 / R3）亮黄
        for (cx, cy), (x, y), key in (((118, 112), self.left, pt.KEY_THL), ((250, 168), self.right, pt.KEY_THR)):
            p.setPen(QPen(tk.color("stroke2"), 1.2))
            p.setBrush(tk.color("card"))
            p.drawEllipse(QPointF(cx, cy), 26, 26)
            on = bool(k(key))
            p.setBrush(QColor(tk.BRAND) if on else tk.color("stroke"))
            p.drawEllipse(QPointF(cx + x * 12, cy + y * 12), 15, 15)
        # 十字键
        dx, dy = 150, 168
        for key, r in ((pt.KEY_UP, QRectF(dx - 8, dy - 30, 16, 22)), (pt.KEY_DOWN, QRectF(dx - 8, dy + 8, 16, 22)),
                       (pt.KEY_LEFT, QRectF(dx - 30, dy - 8, 22, 16)), (pt.KEY_RIGHT, QRectF(dx + 8, dy - 8, 22, 16))):
            self._key(p, r, bool(k(key)), "", 3)
        # ABXY（Xbox 排法）
        ax, ay = 284, 112
        for key, (ox, oy), name in ((pt.KEY_Y, (0, -22), "Y"), (pt.KEY_X, (-22, 0), "X"), (pt.KEY_B, (22, 0), "B"),
                                     (pt.KEY_A, (0, 22), "A")):
            self._key(p, QRectF(ax + ox - 11, ay + oy - 11, 22, 22), bool(k(key)), name)
        # 选择 / 开始 / Home
        self._key(p, QRectF(168, 100, 24, 12), bool(k(pt.KEY_SELECT)), "", 6)
        self._key(p, QRectF(208, 100, 24, 12), bool(k(pt.KEY_START)), "", 6)
        self._key(p, QRectF(190, 122, 20, 20), bool(k(pt.KEY_HOME)), "", 10)
        # XInput 看不到的键：一排小胶囊（原始数据才会亮）
        if self.extra:
            y = self.BASE_H - 34 + 8
            n = len(self.extra)
            w = min(48, (self.BASE_W - 8 * (n - 1)) / n)
            x0 = (self.BASE_W - (w * n + 8 * (n - 1))) / 2
            for i, key in enumerate(self.extra):
                r = QRectF(x0 + i * (w + 8), y, w, 22)
                if self.extra_live:
                    self._key(p, r, bool(k(key)), pt.KEY_NAMES.get(key, str(key)), 6)
                else:
                    p.setPen(QPen(tk.color("stroke"), 1, Qt.DashLine))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(r, 6, 6)
                    p.setPen(tk.color("text3"))
                    p.drawText(r, Qt.AlignCenter, pt.KEY_NAMES.get(key, str(key)))
        p.end()


    def _paint_art(self) -> None:
        """官方线框图：机身照官方 SVG 画，按键按官方位置 / 大小 / 角度叠上去。"""
        import pad_test as pt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        aw, ah = self.art["size"]
        s = min(self.width() / aw, self.height() / ah)
        p.translate((self.width() - aw * s) / 2, (self.height() - ah * s) / 2)
        p.scale(s, s)
        self._svg.render(p, QRectF(0, 0, aw, ah))
        k = self.keys.get
        by_id = {d["id"]: d for d in self.art["keys"]}
        readable = set(pt.XI_BUTTONS.values()) | {pt.KEY_LT, pt.KEY_RT}
        # 键帽：浅色白键、深色比面板更深（像官方的深色键帽）
        stroke, text = tk.color("stroke2"), tk.color("text2")
        fill = tk.color("bg") if isDarkTheme() else tk.color("card")
        hi, ink = QColor(tk.BRAND), QColor(tk.INK)

        def geo(d):
            w, h = d["size"]["width"], d["size"]["height"]
            return d["position"]["x"] + w / 2, d["position"]["y"] + h / 2, w, h

        def shape(r: QRectF, d) -> QPainterPath:
            path = QPainterPath()
            if d.get("shape") == "circle":
                path.addEllipse(r)
            else:
                rad = min(r.width(), r.height()) / (2 if d.get("shape") == "roundRect" else 3.2)
                path.addRoundedRect(r, rad, rad)
            return path

        sticks = {pt.KEY_THL: (240, self.left), pt.KEY_THR: (241, self.right)}
        for d in self.art["keys"]:
            kid = d["id"]
            if kid in (240, 241):
                continue  # 摇杆底座：和杆头一起画
            cx, cy, w, h = geo(d)
            live = self.extra_live or kid in readable
            on = live and bool(k(kid))
            p.save()
            if kid in sticks:  # 杆头：底座里按推的方向挪
                base = by_id.get(sticks[kid][0])
                if base is not None:
                    bx, by_, bw, _ = geo(base)
                    br = QRectF(-bw / 2, -bw / 2, bw, bw)
                    p.translate(bx, by_)
                    p.setPen(QPen(stroke, 1.2))
                    p.setBrush(tk.color("card2"))
                    p.drawEllipse(br)
                    x, y = sticks[kid][1]
                    travel = (bw - w) / 2
                    p.translate(x * travel + (cx - bx), y * travel + (cy - by_))
                else:
                    p.translate(cx, cy)
                r = QRectF(-w / 2, -h / 2, w, h)
                p.setPen(QPen(stroke, 1.2))
                p.setBrush(hi if on else fill)
                p.drawEllipse(r)
                p.restore()
                continue
            p.translate(cx, cy)
            p.rotate(d.get("rotation", 0) or 0)
            r = QRectF(-w / 2, -h / 2, w, h)
            path = shape(r, d)
            p.setPen(QPen(stroke, 1.2) if live else QPen(tk.color("text3"), 1.1, Qt.DashLine))
            p.setBrush(fill if live else Qt.NoBrush)
            p.drawPath(path)
            val = self.lt if kid == pt.KEY_LT else self.rt if kid == pt.KEY_RT else None
            if val is not None:  # 扳机：从下往上按深度填
                if val:
                    p.save()
                    p.setClipPath(path)
                    p.fillRect(QRectF(r.x(), r.bottom() - r.height() * val / 255, r.width(), r.height() * val / 255), hi)
                    p.restore()
                on = val > 127
            elif on:
                p.setBrush(hi)
                p.drawPath(path)
            col = ink if on else (text if live else tk.color("text3"))
            p.setPen(col)
            name = d.get("name", "")
            if kid in (pt.KEY_UP, pt.KEY_DOWN, pt.KEY_LEFT, pt.KEY_RIGHT):  # 十字键：三角
                ang = {pt.KEY_UP: 0, pt.KEY_RIGHT: 90, pt.KEY_DOWN: 180, pt.KEY_LEFT: 270}[kid]
                p.save()
                p.rotate(ang)
                a = min(w, h) * 0.2
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawPolygon(QPolygonF([QPointF(0, -a), QPointF(a, a * 0.7), QPointF(-a, a * 0.7)]))
                p.restore()
            elif kid == pt.KEY_SELECT:  # 两个叠着的小方块
                p.rotate(-(d.get("rotation", 0) or 0))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(col, 1.2))
                p.drawRect(QRectF(-4.5, -3.5, 6, 5))
                p.drawRect(QRectF(-1.5, -1.5, 6, 5))
            elif kid == pt.KEY_START:  # 三道横线
                p.rotate(-(d.get("rotation", 0) or 0))
                p.setPen(QPen(col, 1.4))
                for yy in (-3, 0, 3):
                    p.drawLine(QPointF(-4.5, yy), QPointF(4.5, yy))
            elif kid == pt.KEY_HOME:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(col, 1.2))
                p.drawEllipse(QPointF(0, 0), 3.2, 3.2)
            else:
                label = self.ART_LABEL.get(name, name)
                f = tk.numeric_font(tk.F_CAPTION)
                # 屏幕上保持说明字号，不跟着图缩小；小键（Fn）按键高收一点
                f.setPixelSize(max(6, round(min(tk.F_CAPTION, h * s - 1) / s)))
                p.setFont(f)
                if val is not None and self.show_depth:
                    lh = f.pixelSize() * 1.2  # 名字 / 数值两行，整体居中
                    p.drawText(QRectF(r.x(), r.center().y() - lh, r.width(), lh), Qt.AlignCenter, label)
                    p.drawText(QRectF(r.x(), r.center().y(), r.width(), lh), Qt.AlignCenter, str(val))
                else:
                    p.drawText(r, Qt.AlignCenter, label)
            p.restore()
        p.end()


class StickView(QWidget):
    """一根摇杆的测试圈（照官方）：十字轴、中心点、当前位置和连线；圆率测试开着时画 32 个扇区的最远轨迹
    （超出圆圈偏红、没推到偏绿）和「画圆平均误差」；关着时可以缩放，看中心附近的小幅移动。"""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.title = title
        self.pt = (0.0, 0.0)
        self.sectors: dict[float, float] = {}
        self.circ = False
        self.error = 0.0
        self.zoom = 1.0
        self.setMinimumSize(170, 210)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(210, 236)

    def set_state(self, pt_, sectors: dict, circ: bool, error: float, zoom: float) -> None:
        self.pt, self.sectors, self.circ, self.error, self.zoom = pt_, sectors, circ, error, zoom
        self.update()

    def paintEvent(self, e) -> None:
        import pad_test as pt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x, y = self.pt
        p.setFont(tk.font(tk.F_CAPTION))
        p.setPen(tk.color("text2"))
        p.drawText(QRectF(0, 0, self.width() / 2, 18), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        p.setFont(tk.numeric_font(tk.F_CAPTION))
        p.drawText(QRectF(self.width() / 2, 0, self.width() / 2, 18), Qt.AlignRight | Qt.AlignVCenter,
                   f"{x:+.3f}, {y:+.3f}")
        top = 26
        side = min(self.width(), self.height() - top) - 4
        rad = side / 2 * 0.95
        c = QPointF(self.width() / 2, top + side / 2 + 2)
        z = 1.0 if self.circ else self.zoom
        p.save()
        clip = QPainterPath()
        clip.addEllipse(c, side / 2, side / 2)
        p.setClipPath(clip)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("card2"))
        p.drawEllipse(c, side / 2, side / 2)
        if self.circ:  # 扇区：每个方向推到的最远处
            neutral = tk.color("stroke2")
            for a, r in self.sectors.items():
                dev = max(-1.0, min(1.0, (r - 1) * 5))
                col = mix_color(neutral, tk.color("bad") if dev > 0 else tk.color("ok"), abs(dev))
                col.setAlphaF(0.55)
                poly = QPolygonF([c, QPointF(c.x() + math.cos(a - pt.SECTOR / 2) * r * rad,
                                             c.y() + math.sin(a - pt.SECTOR / 2) * r * rad),
                                  QPointF(c.x() + math.cos(a + pt.SECTOR / 2) * r * rad,
                                          c.y() + math.sin(a + pt.SECTOR / 2) * r * rad)])
                p.setBrush(col)
                p.drawPolygon(poly)
        hair = QPen(tk.color("stroke2"), 1)
        p.setPen(hair)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, rad * z, rad * z)
        p.drawLine(QPointF(c.x() - side, c.y()), QPointF(c.x() + side, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - side), QPointF(c.x(), c.y() + side))
        p.setBrush(tk.color("stroke2"))
        p.drawEllipse(c, 3, 3)
        dot = QPointF(c.x() + x * rad * z, c.y() + y * rad * z)
        hi = QColor(tk.BRAND)
        p.setPen(QPen(hi, 1.5))
        p.drawLine(c, dot)
        p.setPen(Qt.NoPen)
        p.setBrush(hi)
        p.drawEllipse(dot, 4.5, 4.5)
        p.restore()
        p.setPen(QPen(tk.color("stroke2"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, side / 2, side / 2)
        if self.circ and not self.sectors:
            p.setPen(tk.color("text2"))
            p.setFont(tk.font(tk.F_CAPTION))
            p.drawText(QRectF(c.x() - 80, c.y() + 10, 160, 18), Qt.AlignCenter, "推到底转一圈")
        elif self.circ:
            p.setPen(tk.color("text"))
            p.setFont(tk.font(tk.F_CAPTION))
            p.drawText(QRectF(c.x() - 80, c.y() + 10, 160, 18), Qt.AlignCenter, "画圆平均误差")
            p.setFont(tk.numeric_font(tk.F_SUBTITLE))
            p.drawText(QRectF(c.x() - 80, c.y() + 28, 160, 26), Qt.AlignCenter, f"{self.error:.1f}%")
        p.end()


class PadTestPanel(PlainCard):
    """手柄详情里的「手柄测试」（照飞智空间站官方页）：映射 / 原始数据、LT / RT、手柄示意图、回报率、
    左右摇杆测试圈、握把震动测试、摇杆圆率测试。只在看得见时读手柄（离开页面马上停、停震、关原始数据）。"""

    def __init__(self, ctl, parent=None) -> None:
        super().__init__(parent, spacing=tk.S3)
        import pad_test as pt
        self.ctl = ctl
        self.tester = pt.DemoTester() if getattr(ctl, "demo", False) else pt.XInputTester()
        self.raw = None            # flydigi.RawSession
        self._raw_busy = False
        self._raw_err = ""
        self.pad: dict = {}
        self.mode = "map"
        head = QHBoxLayout()
        head.setSpacing(tk.S3)
        t = StrongBodyLabel("手柄数据", self)
        head.addWidget(t)
        self.seg = SegmentedWidget(self)
        self.seg.addItem("map", "映射")
        self.seg.addItem("raw", "原始")
        self.seg.setCurrentItem("map")
        self.seg.currentItemChanged.connect(self._mode_changed)
        set_tip(self.seg.items["raw"], PAD_RAW_TIP)
        head.addWidget(self.seg, 0, Qt.AlignVCenter)
        self.badges = BadgeRow(self)
        head.addWidget(self.badges, 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.rate_cap = caption("回报率", self)
        head.addWidget(self.rate_cap, 0, Qt.AlignVCenter)
        self.rate = QLabel("—", self)
        self.rate.setFont(tk.numeric_font(tk.F_SUBTITLE))
        head.addWidget(self.rate, 0, Qt.AlignVCenter)
        self.box.addLayout(head)
        self.body_row = FlipRow(self)  # 窄窗口下线框图在上、摇杆在下
        body = self.body_row.box
        self.diagram = PadDiagram(self)
        body.addWidget(self.diagram, 5)
        sticks = QVBoxLayout()
        sticks.setSpacing(tk.S2)
        pair = QHBoxLayout()
        pair.setSpacing(tk.S4)
        self.sticks = (StickView("左摇杆", self), StickView("右摇杆", self))
        for sv in self.sticks:
            pair.addWidget(sv, 1)
        sticks.addLayout(pair, 1)
        zr = QHBoxLayout()
        zr.setSpacing(tk.S2)
        self.zoom_cap = caption("缩放", self)
        zr.addWidget(self.zoom_cap)
        self.zoom = SettingSlider(Qt.Horizontal, self)
        self.zoom.setRange(1, 10)
        self.zoom.setValue(1)
        zr.addWidget(self.zoom, 1)
        self.zoom_val = caption("1×", self)
        self.zoom_val.setMinimumWidth(28)
        zr.addWidget(self.zoom_val)
        self.zoom.valueChanged.connect(lambda v: self.zoom_val.setText(f"{v}×"))
        sticks.addLayout(zr)
        body.addLayout(sticks, 6)
        self.box.addWidget(self.body_row, 1)
        foot = QHBoxLayout()
        foot.setSpacing(tk.S3)
        self.vib_lbl = BodyLabel("握把震动测试", self)
        set_tip(self.vib_lbl, PAD_VIBRATE_TIP)
        foot.addWidget(self.vib_lbl)
        self.vib = switch(self, False)
        self.vib.checkedChanged.connect(self.tester.set_vibrate)
        foot.addWidget(self.vib)
        foot.addStretch(1)
        self.circ_lbl = BodyLabel("摇杆圆率测试", self)
        set_tip(self.circ_lbl, PAD_CIRC_TIP)
        foot.addWidget(self.circ_lbl)
        self.circ = switch(self, False)
        self.circ.checkedChanged.connect(self._circ_changed)
        foot.addWidget(self.circ)
        self.box.addLayout(foot)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self._circ_raw = None
        self._art_code = None
        self.set_pad({})

    # ---- 外部 ----
    def set_pad(self, d: dict) -> None:
        """手柄信息变了：飞智（服务读到了）才有「原始」。"""
        import pad_test as pt
        self.pad = d or {}
        fly = bool(self.pad.get("fd"))
        self.seg.items["raw"].setVisible(fly or self.mode == "raw")
        keys = (self.pad.get("fd") or {}).get("keys") or []
        self.extra = [k for k in pt.EXTRA_KEYS if k in keys]
        code = (self.pad.get("fd") or {}).get("code") or ""
        if code != self._art_code:  # 换了型号才重读（有缓存，空间站没升级时只读两个小文件）
            self._art_code = code
            art = None
            if code:
                import flydigi_art
                try:
                    art = flydigi_art.load(code, DATA_DIR / "flydigi_art")
                except Exception:  # noqa: BLE001  读不到就用自己画的
                    art = None
            if art and keys:  # 只画这台手柄有的键（同官方 containKeys）
                art = {**art, "keys": [d for d in art["keys"] if d["id"] in keys]}
            self.diagram.set_art(art)
        self._tick()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.tester.start()
        self.timer.start()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.stop()

    def stop(self) -> None:
        """离开页面 / 退出：停读、停震、关原始数据。"""
        self.timer.stop()
        if self.vib.isChecked():
            self.vib.setChecked(False)
        self.tester.stop()
        self.mode = "map"
        self.seg.blockSignals(True)
        self.seg.setCurrentItem("map")
        self.seg.blockSignals(False)
        self._close_raw()

    # ---- 映射 / 原始 ----
    def _mode_changed(self, key: str) -> None:
        self.mode = key
        if key == "raw":
            self._open_raw()
        else:
            self._close_raw()
        self._circ_changed(self.circ.isChecked())
        self._tick()

    def _open_raw(self) -> None:
        uid = (self.pad.get("fd") or {}).get("uid")
        if self.raw is not None or self._raw_busy or not uid:
            return
        if getattr(self.ctl, "demo", False):
            return
        self._raw_busy, self._raw_err = True, ""

        def work():
            import flydigi
            try:
                sess = flydigi.RawSession(uid)
            except flydigi.FlydigiError as ex:
                self._raw_err = ex.reason
                sess = None
            self._raw_busy = False
            if sess is not None:
                if self.mode == "raw" and self.isVisible():
                    self.raw = sess
                    flydigi.RAW_ACTIVE = True
                else:
                    sess.stop()
        threading.Thread(target=work, daemon=True).start()

    def _close_raw(self) -> None:
        sess, self.raw = self.raw, None
        if sess is None:
            return

        def work():
            import flydigi
            try:
                sess.stop()
            finally:
                flydigi.RAW_ACTIVE = False
        threading.Thread(target=work, daemon=True).start()

    def _circ_changed(self, on: bool) -> None:
        import pad_test as pt
        self.tester.set_circularity(on)
        self._circ_raw = (pt.Circularity(), pt.Circularity()) if on else None
        self.zoom.setEnabled(not on)
        mute_slider(self.zoom, self.zoom_val, not on)

    # ---- 每帧 ----
    def _tick(self) -> None:
        import pad_test as pt
        snap = self.tester.snapshot()
        badges = []
        if self.mode == "raw":
            op, n, err = self.raw.snapshot() if self.raw is not None else (None, 0, self._raw_err)
            if op is not None:
                st = {"keys": op["keys"], "lt": op["lt"], "rt": op["rt"], "left": op["left"], "right": op["right"],
                      "connected": True}
                if self._circ_raw is not None:
                    self._circ_raw[0].add(*op["left"])
                    self._circ_raw[1].add(*op["right"])
            else:
                st = {"keys": {}, "lt": 0, "rt": 0, "left": (0.0, 0.0), "right": (0.0, 0.0), "connected": False}
            circ = self._circ_raw or (pt.Circularity(), pt.Circularity())
            sectors, errors = [dict(c.sectors) for c in circ], [c.error() for c in circ]
            if err:
                badges.append((FD_STATE_BADGE["busy"][0] if "开着" in err else "读不到原始数据", "warn", err, True))
            elif self.raw is not None and op is None and time.monotonic() - getattr(self.raw, "started", 0) > RAW_WAIT:
                badges.append(("没有原始数据", "warn", "飞智服务没推这台手柄的原始数据 · 用「映射」看", True))
            elif self._raw_busy or (self.raw is not None and op is None):
                badges.append(("正在连接…", "neutral"))
            rate, rate_tip = "—", "回报率只在映射数据时测"
        else:
            st = {**snap, "left": (snap["left"][0], -snap["left"][1]), "right": (snap["right"][0], -snap["right"][1])}
            sectors = [{-a if abs(a) != math.pi else a: r for a, r in s.items()} for s in snap["circ"]]
            errors = snap["error"]
            if not self.tester.available:
                badges.append(("读不到 XInput", "warn"))
            elif not snap["connected"]:
                badges.append(("没有手柄", "warn", "手柄开机、接收器插着 · Xbox 360 模式（XInput）", True))
            rate = f"{snap['rate']} Hz" if snap["connected"] and snap["rate"] else "—"
            rate_tip = "每秒收到的手柄状态数 · 只读 XInput"
        if (rate, rate_tip, badges) != getattr(self, "_shown", None):  # 每帧都调：只在变了时重排
            self._shown = (rate, rate_tip, badges)
            self.rate.setText(rate)
            set_tip(self.rate, rate_tip)
            self.badges.set(badges)
        self.diagram.set_state(st, self.extra, self.mode == "raw")
        z = float(self.zoom.value())
        circ_on = self.circ.isChecked()
        for i, sv in enumerate(self.sticks):
            sv.set_state(st["left"] if i == 0 else st["right"], sectors[i], circ_on, errors[i], z)


# ---------------- 飞智手柄 · 板载配置编辑（2026-12-07，用户从效果图选方案 A「分栏标签」） ----------------
PAD_CFG_SAVE_TIP = "改动已在手柄上生效 · 没保存的话，手柄关机后回到原来的"
PAD_CFG_TABS = (("vib", "震动"), ("trig", "扳机"), ("stick", "摇杆"), ("motion", "体感"), ("key", "按键"),
                ("led", "灯光"))
PAD_CFG_TIPS = {
    "center": "推到这么远以内不算推动 · 负数 = 补偿（一推就有输出，适合游戏自带死区大的）",
    "edge": "推到这么远就算推满 · 负数 = 边缘补偿（推满时输出更小，适合小范围精瞄）",
    "circ": "矩形：多数游戏更快更准（飞智默认）· 圆形：指向性更好，适合球类和 FPS",
    "trig_range": "扳机的有效按压区间 · 不影响游戏里扳机的上下限",
    "trig_level": "扳机震动的强度 · 两个扳机同步",
    "trig_block": "握把震动小于这个值时扳机不震 · 两个扳机同步",
    "trig_width": "把游戏的握把震动换算到扳机震幅：高于最大按最大、低于最小按最小",
    "turbo": "按住连发：按着就连发 · 按一下开始：再按一下停",
    "sync": "握把震动时灯光跟着变",
    "rate": "手柄的回报率 · 整台手柄的设置，不分配置",
    "sleep": "没操作这么久后手柄休眠 · 按 Home 键唤醒",
    "stick_map": "摇杆：原样输出 · 键盘：推向哪边按哪个键 · 鼠标：推摇杆移动鼠标",
    "stick_dir": "4 向：只按上下左右 · 8 向：斜着推同时按两个键",
    "stick_dead": "推过这么远才算推动",
    "motion_map": "把手柄的转动变成摇杆或鼠标输出 · 开着时手柄回报率会降低",
    "motion_key": "按这个键开 / 关体感",
    "motion_key2": "两个键一起按住才开",
    "motion_sens": "转同样角度，输出多大",
    "motion_dead": "抵消游戏里的摇杆死区 · 小幅转动也有反应",
    "key_mode": "单击：映射成另一个键 · 连发 · 宏：一串动作 · 多功能：原键照常 + 同时按一个键盘键",
    "kb_rec": "点一下再按键盘上的键 · Esc 取消",
    "macro": "按这个键执行一串动作 · 写进手柄就存好了，不用再点保存",
    "macro_delay": "和上一步隔多久",
    "macro_hold": "按住多久",
    "macro_interval": "循环时每轮之间隔多久",
}


class PadCfgTile(QAbstractButton):
    """配置编辑顶部的一套配置：编号 / 名字 / 用于哪些场景；选中 = 黄边 + 底下黄条。"""

    H = 66

    def __init__(self, n: int, parent=None) -> None:
        super().__init__(parent)
        self.n = n
        self.name = ""
        self.line = ""
        self.setCheckable(True)
        self.setFixedHeight(self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_text(self, name: str, line: str) -> None:
        self.name, self.line = name, line
        self.setAccessibleName(f"配置 {self.n} {name}")
        self.update()

    def label(self) -> str:
        return f"配置 {self.n} · {self.name or '未命名'}"

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        on = self.isChecked()
        paint_panel(p, r, tk.R_CARD, tk.color("card"))
        if on:
            p.setPen(QPen(QColor(tk.BRAND), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), tk.R_CARD, tk.R_CARD)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(tk.BRAND))
            p.drawRoundedRect(QRectF(r.x() + 12, r.bottom() - 4, r.width() - 24, 3), 1.5, 1.5)
        elif self.underMouse() and self.isEnabled():
            p.setPen(QPen(tk.color("stroke2"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)
        x, w = 14, self.width() - 28
        p.setFont(tk.numeric_font(tk.F_CAPTION))
        p.setPen(tk.color("text3"))
        p.drawText(QRectF(x, 8, w, 16), Qt.AlignLeft | Qt.AlignVCenter, f"配置 {self.n}")
        p.setFont(tk.font(tk.F_BODY, QFont.DemiBold))
        p.setPen(tk.color("text") if self.isEnabled() else tk.color("text3"))
        p.drawText(QRectF(x, 24, w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(p.font()).elidedText(self.name or "未命名", Qt.ElideRight, w))
        if self.line:
            p.setFont(tk.font(tk.F_CAPTION))
            p.setPen(tk.color("accent_text"))
            p.drawText(QRectF(x, 44, w, 16), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(p.font()).elidedText(self.line, Qt.ElideRight, w))


class CurveView(QWidget):
    """摇杆灵敏度曲线（只看）：横轴推的距离、纵轴输出，9 个采样点（50 = 0，150 = 100%）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.points: list[int] = []
        self.setFixedHeight(96)

    def set_curve(self, points: list[int]) -> None:
        self.points = list(points)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("card2"))
        p.drawRoundedRect(r, tk.R_CARD, tk.R_CARD)
        a = r.adjusted(10, 8, -10, -8)
        p.setPen(QPen(tk.color("stroke"), 1, Qt.DashLine))
        p.drawLine(a.bottomLeft(), a.topRight())
        if len(self.points) < 2:
            return
        n = len(self.points)
        pts = [QPointF(a.left() + a.width() * i / (n - 1),
                       a.bottom() - a.height() * max(0, min(100, v - 50)) / 100) for i, v in enumerate(self.points)]
        p.setPen(QPen(tk.color("text"), 2))
        p.drawPolyline(QPolygonF(pts))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tk.BRAND))
        for q in pts[1:-1]:
            p.drawEllipse(q, 2.5, 2.5)


class PadSwatch(QAbstractButton):
    """灯光颜色的一格：点它换颜色。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.col = QColor(0, 0, 0)  # token-ok: 灯光颜色的初始值，读到配置后换成手柄里的颜色
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("灯光颜色")

    def set_color(self, c: QColor) -> None:
        self.col = c
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(tk.color("stroke2"), 1))
        p.setBrush(self.col)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)


class PadRenameDialog(MessageBoxBase):
    def __init__(self, current: str, n: int, parent) -> None:
        import flydigi_config as fc
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(f"配置 {n} 的名字", self))
        self.edit = LineEdit(self)
        self.edit.setText(current)
        self.edit.setMaxLength(fc.TITLE_MAX)
        self.edit.setMinimumWidth(300)
        self.viewLayout.addWidget(self.edit)
        self.viewLayout.addWidget(caption(f"1~{fc.TITLE_MAX} 个字 · 存在手柄里", self))
        self.yesButton.setText("改名")
        self.cancelButton.setText("取消")
        self.edit.textChanged.connect(lambda t: self.yesButton.setEnabled(bool(t.strip())))


class KbPicker(QWidget):
    """选一个键盘 / 鼠标键：下拉，或点「录键」再按键盘。"""

    picked = Signal(int)

    def __init__(self, parent=None) -> None:
        import flydigi_config as fc
        super().__init__(parent)
        self.fc = fc
        self._rec = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(tk.S2)
        self.box = ComboBox(self)
        self.box.setMinimumWidth(150)
        self.box.addItem("选一个键", userData=0)
        for _, items in fc.KB_GROUPS:
            for vk, name in items:
                self.box.addItem(name, userData=vk)
        self.box.currentIndexChanged.connect(self._box_changed)
        lay.addWidget(self.box)
        self.rec = PushButton("录键", self)
        set_tip(self.rec, PAD_CFG_TIPS["kb_rec"])
        self.rec.clicked.connect(self._start)
        lay.addWidget(self.rec)
        lay.addStretch(1)
        self.setFocusPolicy(Qt.ClickFocus)

    def vk(self) -> int:
        return self.box.currentData() or 0

    def set_vk(self, vk: int | None) -> None:
        self.box.blockSignals(True)
        i = self.box.findData(vk or 0)
        if i < 0:
            self.box.addItem(self.fc.kb_name(vk), userData=vk)
            i = self.box.count() - 1
        self.box.setCurrentIndex(i)
        self.box.blockSignals(False)

    def _box_changed(self, i: int) -> None:
        vk = self.box.itemData(i)
        if vk:
            self.picked.emit(vk)

    def _start(self) -> None:
        self._rec = True
        self.rec.setText("按一个键…")
        self.setFocus()
        self.grabKeyboard()

    def _stop(self) -> None:
        if self._rec:
            self._rec = False
            self.releaseKeyboard()
            self.rec.setText("录键")

    def keyPressEvent(self, e) -> None:
        if not self._rec:
            return super().keyPressEvent(e)
        vk = self.fc.vk_normal(e.nativeVirtualKey())
        self._stop()
        if e.key() != Qt.Key_Escape and vk:
            self.set_vk(vk)
            self.picked.emit(vk)

    def focusOutEvent(self, e) -> None:
        self._stop()
        super().focusOutEvent(e)


class MacroStepRow(QWidget):
    """宏的一步：动作 · 键（摇杆动作 = 方向）· 等多久 · 按住多久 · 上移 / 下移 / 删掉。"""

    changed = Signal()
    action = Signal(object, str)  # 这一行, "up" / "down" / "del"

    def __init__(self, step: dict, step_ms: int, parent=None) -> None:
        import flydigi_config as fc
        super().__init__(parent)
        self.fc = fc
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(tk.S2)
        self.num = CaptionLabel("", self)
        self.num.setFont(tk.numeric_font(tk.F_CAPTION))
        self.num.setFixedWidth(18)
        lay.addWidget(self.num)
        self.mode = ComboBox(self)
        for ev in (fc.EV_HOLD, fc.EV_PRESS, fc.EV_RELEASE, fc.EV_LJOY, fc.EV_RJOY):
            self.mode.addItem(fc.STEP_NAMES[ev], userData=ev)
        self.mode.setFixedWidth(96)
        lay.addWidget(self.mode)
        self.key = ComboBox(self)
        self.key.setFixedWidth(108)
        lay.addWidget(self.key)
        self.delay = CompactSpinBox(self)
        self.delay.setRange(0, 10000)
        self.delay.setSingleStep(step_ms * 5 if step_ms > 1 else 10)
        self.delay.setPrefix("等 ")
        self.delay.setSuffix(" ms")
        self.delay.setMinimumWidth(128)
        sp = self.delay.sizePolicy()
        sp.setRetainSizeWhenHidden(True)  # 第一步不等：藏起来但占位，各行对齐
        self.delay.setSizePolicy(sp)
        set_tip(self.delay, PAD_CFG_TIPS["macro_delay"])
        lay.addWidget(self.delay)
        self.hold = CompactSpinBox(self)
        self.hold.setRange(max(10, step_ms), 10000)
        self.hold.setSingleStep(step_ms * 5 if step_ms > 1 else 10)
        self.hold.setPrefix("按住 ")
        self.hold.setSuffix(" ms")
        self.hold.setMinimumWidth(140)
        set_tip(self.hold, PAD_CFG_TIPS["macro_hold"])
        lay.addWidget(self.hold)
        lay.addStretch(1)
        self.btns = {}
        for name, icon, tip in (("up", FIF.UP, "上移"), ("down", FIF.DOWN, "下移"), ("del", FIF.DELETE, "删掉这一步")):
            b = TransparentToolButton(icon, self)
            b.setFixedSize(28, 28)
            set_tip(b, tip)
            b.clicked.connect(lambda _=False, n=name: self.action.emit(self, n))
            lay.addWidget(b)
            self.btns[name] = b
        self._set(step)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.key.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.delay.valueChanged.connect(lambda _v: self.changed.emit())
        self.hold.valueChanged.connect(lambda _v: self.changed.emit())

    def _keys_for(self, mode: int) -> list[tuple[int, str]]:
        fc = self.fc
        if mode in (fc.EV_LJOY, fc.EV_RJOY):
            return list(fc.JOY_DIRS.items())
        return [(k, fc.key_name(k)) for k in fc.MACRO_KEYS]

    def _fill_keys(self, mode: int, key: int | None) -> None:
        self.key.blockSignals(True)
        self.key.clear()
        for k, name in self._keys_for(mode):
            self.key.addItem(name, userData=k)
        i = self.key.findData(key)
        self.key.setCurrentIndex(i if i >= 0 else 0)
        self.key.blockSignals(False)
        self.hold.setVisible(mode == self.fc.EV_HOLD)

    def _set(self, s: dict) -> None:
        self.mode.setCurrentIndex(max(0, self.mode.findData(s["mode"])))
        self._fill_keys(s["mode"], s["key"])
        self.delay.setValue(int(s.get("delay", 0)))
        self.hold.setValue(int(s.get("hold") or 100))

    def _mode_changed(self, _i: int) -> None:
        fc = self.fc
        mode = self.mode.currentData()
        old = self.key.currentData()
        joy = mode in (fc.EV_LJOY, fc.EV_RJOY)
        keep = old if (old in fc.JOY_DIRS) == joy else (161 if joy else fc.MACRO_KEYS[0])
        self._fill_keys(mode, keep)
        self.changed.emit()

    def set_index(self, n: int, total: int, first_delay: bool) -> None:
        self.num.setText(str(n + 1))
        self.btns["up"].setEnabled(n > 0)
        self.btns["down"].setEnabled(n < total - 1)
        self.delay.setVisible(not first_delay)

    def step(self) -> dict:
        return {"key": self.key.currentData(), "mode": self.mode.currentData(), "delay": self.delay.value(),
                "hold": self.hold.value()}


class MacroEditor(QWidget):
    """宏：触发方式 / 循环间隔 / 一步一步的动作，「写进手柄」= 飞智的 ApplyMacroConfig（直接存进手柄）。"""

    apply = Signal(dict)

    def __init__(self, parent=None) -> None:
        import flydigi_config as fc
        super().__init__(parent)
        self.fc = fc
        self.step_ms = 10
        self.cap = {"max_actions": 0, "macros_left": 0}
        self.has_macro = False
        self.allowed, self.block_tip = True, ""
        self.rows: list[MacroStepRow] = []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(tk.S2 + 2)
        head = QHBoxLayout()
        head.setSpacing(tk.S3)
        lbl = BodyLabel("触发方式", self)
        lbl.setFixedWidth(72)
        head.addWidget(lbl)
        self.type = ComboBox(self)
        for t, name in fc.MACRO_TYPES.items():
            self.type.addItem(name, userData=t)
        self.type.setMinimumWidth(170)
        head.addWidget(self.type)
        self.interval = CompactSpinBox(self)
        self.interval.setRange(0, 10000)
        self.interval.setSingleStep(50)
        self.interval.setPrefix("每轮隔 ")
        self.interval.setSuffix(" ms")
        self.interval.setMinimumWidth(150)
        set_tip(self.interval, PAD_CFG_TIPS["macro_interval"])
        head.addWidget(self.interval)
        head.addStretch(1)
        v.addLayout(head)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(tk.S1 + 2)
        v.addLayout(self.rows_box)
        foot = QHBoxLayout()
        foot.setSpacing(tk.S3)
        self.add_btn = PushButton(FIF.ADD, "加一步", self)
        self.add_btn.clicked.connect(self._add)
        foot.addWidget(self.add_btn)
        self.problem = caption("", self)
        foot.addWidget(self.problem)
        foot.addStretch(1)
        self.apply_btn = PrimaryPushButton("写进手柄", self)
        self.apply_btn.clicked.connect(lambda: self.apply.emit(self.item()))
        foot.addWidget(self.apply_btn)
        v.addLayout(foot)
        self.cap_lbl = caption("", self)
        v.addWidget(self.cap_lbl)
        self.type.currentIndexChanged.connect(lambda _i: self._check())
        self.interval.valueChanged.connect(lambda _v: self._check())

    def set_macro(self, item: dict | None, cap: dict, step_ms: int) -> None:
        fc = self.fc
        self.cap, self.step_ms = cap, max(1, step_ms or 1)
        self.has_macro = item is not None
        item = item or {"type": fc.MACRO_ONCE, "interval": 0,
                        "actions": fc.macro_actions([{"key": 4, "mode": fc.EV_HOLD, "delay": 0, "hold": 100}])}
        self.type.blockSignals(True)
        self.type.setCurrentIndex(max(0, self.type.findData(item["type"])))
        self.type.blockSignals(False)
        self.interval.blockSignals(True)
        self.interval.setValue(int(item.get("interval", 0)))
        self.interval.blockSignals(False)
        for r in self.rows:
            r.setParent(None)
            r.deleteLater()
        self.rows = []
        for s in fc.macro_steps(item["actions"]):
            self._add_row(s)
        self._renumber()

    def set_allowed(self, on: bool, tip: str = "") -> None:
        self.allowed, self.block_tip = on, tip
        self._check()

    def _add_row(self, s: dict) -> MacroStepRow:
        r = MacroStepRow(s, self.step_ms, self)
        r.changed.connect(self._check)
        r.action.connect(self._row_action)
        self.rows_box.addWidget(r)
        self.rows.append(r)
        return r

    def _add(self) -> None:
        last = self.rows[-1].step() if self.rows else None
        self._add_row({"key": last["key"] if last and last["mode"] == self.fc.EV_HOLD else 4,
                       "mode": self.fc.EV_HOLD, "delay": 100, "hold": 100})
        self._renumber()

    def _row_action(self, row: MacroStepRow, what: str) -> None:
        i = self.rows.index(row)
        if what == "del":
            self.rows.pop(i)
            row.setParent(None)
            row.deleteLater()
        else:
            j = i - 1 if what == "up" else i + 1
            if not 0 <= j < len(self.rows):
                return
            self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
            for r in self.rows:
                self.rows_box.removeWidget(r)
            for r in self.rows:
                self.rows_box.addWidget(r)
        self._renumber()

    def _renumber(self) -> None:
        for n, r in enumerate(self.rows):
            r.set_index(n, len(self.rows), n == 0)
        self._check()

    def item(self) -> dict:
        fc, q = self.fc, self.step_ms
        steps = []
        for r in self.rows:
            s = r.step()
            s["delay"] = int(round(s["delay"] / q) * q)
            s["hold"] = max(q, int(round(s["hold"] / q) * q))
            steps.append(s)
        t = self.type.currentData()
        return {"type": t, "interval": self.interval.value() if t != fc.MACRO_ONCE else 0,
                "actions": fc.macro_actions(steps)}

    def _check(self) -> None:
        fc = self.fc
        self.interval.setVisible(self.type.currentData() != fc.MACRO_ONCE)
        acts = self.item()["actions"]
        prob = fc.macro_problem(acts, self.cap.get("max_actions", 0), self.step_ms)
        if not prob and not self.has_macro and self.cap.get("max_macros") and not self.cap.get("macros_left"):
            prob = "宏位置用完了 · 先把别的宏键改回去"
        self.problem.setText(prob)
        self.apply_btn.setEnabled(not prob and self.allowed)
        set_tip(self.apply_btn, self.block_tip if not self.allowed else "写进手柄 · 马上存好")
        self.add_btn.setEnabled(len(acts) < (self.cap.get("max_actions") or 64))
        left = self.cap.get("macros_left")
        self.cap_lbl.setText(f"{len(acts)} 个动作 · 还能放 {left} 个宏" if left is not None and self.cap.get("max_macros")
                             else f"{len(acts)} 个动作")


class PadConfigEditor(PlainCard):
    """飞智手柄的板载配置编辑（方案 A：上面四套配置，中间「震动 / 扳机 / 摇杆 / 按键 / 灯光」标签，右边官方线框图）。
    和飞智空间站一样：改一项马上发 UpdateConfig（手柄上生效、没保存），底部「保存到手柄」发 SaveConfig；
    「改回原来的」把改过的部分按读到的原值再发一次。回报率 / 休眠是整机设置，改了直接生效。
    读写都在后台线程里排队做（`flydigi_config.Backend`，演示模式 `DemoBackend`），界面只等结果。"""

    result = Signal(str, object, object)   # 操作, 结果, 错误（FlydigiError 或 None）
    SEND_DELAY = 250                       # 拖滑块时停手多久再发

    def __init__(self, ctl, parent=None) -> None:
        super().__init__(parent, spacing=tk.S3)
        import queue
        import flydigi_config as fc
        self.fc = fc
        self.ctl = ctl
        self.backend = None
        self.pad: dict = {}
        self.orig: dict | None = None   # 读到的（= 手柄里存的）
        self.cur: dict | None = None    # 现在手柄上的（发出去的）
        self.cfg = None
        self.hw = {"rate": None, "sleep": None}
        self.sel_key: int | None = None
        self.key_ui: tuple | None = None  # (键, 方式, 输出)：选了还没发出去的方式（宏 / 多功能 / 键盘键要先选内容）
        self.macro_cap: dict = {}
        self.loading = False
        self.err = ""
        self._configs: list[dict] = []
        self._pending: dict = {}
        self._queue = queue.Queue()
        self._worker = None
        self._filling = False
        self.result.connect(self._on_result)
        self._send_timer = QTimer(self)
        self._send_timer.setSingleShot(True)
        self._send_timer.setInterval(self.SEND_DELAY)
        self._send_timer.timeout.connect(self._flush)

        head = QHBoxLayout()
        head.setSpacing(tk.S3)
        head.addWidget(StrongBodyLabel("板载配置", self))
        self.badges = BadgeRow(self)
        head.addWidget(self.badges, 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.rate_box = ComboBox(self)
        for hz in (1000, 500, 250, 125):
            self.rate_box.addItem(f"{hz} Hz", userData=hz)
        self.sleep_box = ComboBox(self)
        for m, label in fc.SLEEP_CHOICES:
            self.sleep_box.addItem(label, userData=m)
        for cap, box, tip in (("回报率", self.rate_box, PAD_CFG_TIPS["rate"]),
                              ("休眠", self.sleep_box, PAD_CFG_TIPS["sleep"])):
            c = caption(cap, self)
            set_tip(c, tip)
            box.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            box.setMinimumWidth(120)
            head.addSpacing(tk.S2)
            head.addWidget(c, 0, Qt.AlignVCenter)
            head.addWidget(box, 0, Qt.AlignVCenter)
        self.rate_box.currentIndexChanged.connect(self._rate_changed)
        self.sleep_box.currentIndexChanged.connect(self._sleep_changed)
        self.box.addLayout(head)

        tiles = QHBoxLayout()
        tiles.setSpacing(tk.S2 + 2)
        self.tiles: list[PadCfgTile] = []
        for n in range(4):
            t = PadCfgTile(n + 1, self)
            t.clicked.connect(lambda _=False, i=n: self._tile_clicked(i))
            tiles.addWidget(t, 1)
            self.tiles.append(t)
        self.box.addLayout(tiles)

        bar = QHBoxLayout()
        bar.setSpacing(tk.S3)
        self.tabs = SegmentedWidget(self)
        for k, label in PAD_CFG_TABS:
            self.tabs.addItem(k, label)
        self.tabs.setCurrentItem("vib")
        self.tab = "vib"
        self.tabs.currentItemChanged.connect(self._tab_changed)
        bar.addWidget(self.tabs, 0, Qt.AlignVCenter)
        bar.addStretch(1)
        self.rename_btn = PushButton(FIF.EDIT, "重命名", self)
        self.rename_btn.clicked.connect(self._rename)
        bar.addWidget(self.rename_btn)
        self.box.addLayout(bar)

        self.body_row = FlipRow(self)
        body = self.body_row.box
        from PySide6.QtWidgets import QStackedWidget
        self.stack = QStackedWidget(self)
        self.pages: dict[str, QWidget] = {}
        self.ctrl: dict = {}
        for k, _ in PAD_CFG_TABS:
            w = QWidget(self.stack)
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, tk.S1, 0, 0)
            lay.setSpacing(tk.S3)
            getattr(self, f"_build_{k}")(w, lay)
            lay.addStretch(1)
            self.stack.addWidget(w)
            self.pages[k] = w
        # 标签页叠在一起时高度只按当前这页算：别的页（摇杆页很高）不把短的页撑出一大块空白
        self.stack.currentChanged.connect(self._fit_stack)
        self._fit_stack()
        body.addWidget(self.stack, 3)
        self.diagram = PadDiagram(self)
        self.diagram.extra_live = True
        self.diagram.pickable = True
        self.diagram.show_depth = False
        self.diagram.key_clicked.connect(self._diagram_key)
        body.addWidget(self.diagram, 2)
        self.box.addWidget(self.body_row, 1)

        foot = QHBoxLayout()
        foot.setSpacing(tk.S3)
        self.dot = QWidget(self)
        self.dot.setFixedSize(8, 8)
        foot.addWidget(self.dot, 0, Qt.AlignVCenter)
        self.status = BodyLabel("", self)
        foot.addWidget(self.status)
        self.status_note = caption("", self)
        foot.addWidget(self.status_note)
        foot.addStretch(1)
        self.revert_btn = PushButton("改回原来的", self)
        self.revert_btn.clicked.connect(self.revert)
        foot.addWidget(self.revert_btn)
        self.save_btn = PrimaryPushButton("保存到手柄", self)
        self.save_btn.clicked.connect(self.save)
        foot.addWidget(self.save_btn)
        self.box.addLayout(foot)
        self._update_status()

    # ---- 控件 ----
    def _slider(self, parent, lay, key: str, label: str, lo: int, hi: int, unit: str = "", tip: str = ""):
        row = QHBoxLayout()
        row.setSpacing(tk.S3)
        lbl = BodyLabel(label, parent)
        lbl.setFixedWidth(72)
        if tip:
            set_tip(lbl, tip)
        row.addWidget(lbl)
        sl = SettingSlider(Qt.Horizontal, parent)
        sl.setRange(lo, hi)
        row.addWidget(sl, 1)
        val = BodyLabel("", parent)
        val.setFont(tk.numeric_font(tk.F_BODY))
        val.setFixedWidth(44)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(val)
        lay.addLayout(row)
        sl.valueChanged.connect(lambda v, k=key, u=unit, vl=val: (vl.setText(f"{v}{u}"), self._changed(k, v)))
        self.ctrl[key] = (sl, val, lbl, unit)
        return sl

    def _switch_row(self, parent, lay, key: str, label: str, tip: str = "") -> SwitchButton:
        row = QHBoxLayout()
        lbl = BodyLabel(label, parent)
        if tip:
            set_tip(lbl, tip)
        row.addWidget(lbl)
        row.addStretch(1)
        sw = switch(parent, False)
        sw.checkedChanged.connect(lambda on, k=key: self._changed(k, on))
        row.addWidget(sw)
        lay.addLayout(row)
        self.ctrl[key] = (sw, None, lbl, "")
        return sw

    def _combo_row(self, parent, lay, key: str, label: str, items=(), tip: str = "") -> ComboBox:
        row = QHBoxLayout()
        row.setSpacing(tk.S3)
        lbl = BodyLabel(label, parent)
        lbl.setFixedWidth(72)
        if tip:
            set_tip(lbl, tip)
        row.addWidget(lbl)
        cb = ComboBox(parent)
        cb.setMinimumWidth(200)
        for text, data in items:
            cb.addItem(text, userData=data)
        row.addWidget(cb)
        row.addStretch(1)
        lay.addLayout(row)
        self.ctrl[key] = (cb, None, lbl, "")
        return cb

    def _build_vib(self, w, lay) -> None:
        self._switch_row(w, lay, "vib.enable", "握把震动")
        self._slider(w, lay, "vib.scale", "强度", 1, 100, "%")
        lay.addWidget(caption("试震在下面「手柄测试」· 按扳机", w))

    def _build_trig(self, w, lay) -> None:
        cols = QHBoxLayout()
        cols.setSpacing(tk.S6)
        for side, name in (("left", "左扳机 LT"), ("right", "右扳机 RT")):
            c = QVBoxLayout()
            c.setSpacing(tk.S2 + 2)
            c.addWidget(StrongBodyLabel(name, w))
            self._slider(w, c, f"trig.{side}.start", "行程起点", 0, 254, "", PAD_CFG_TIPS["trig_range"])
            self._slider(w, c, f"trig.{side}.end", "行程终点", 1, 255, "", PAD_CFG_TIPS["trig_range"])
            self._switch_row(w, c, f"trig.{side}.vib", "扳机震动")
            self._slider(w, c, f"trig.{side}.level", "震动强度", 1, 100, "", PAD_CFG_TIPS["trig_level"])
            self._slider(w, c, f"trig.{side}.block", "屏蔽值", 1, 255, "", PAD_CFG_TIPS["trig_block"])
            self._slider(w, c, f"trig.{side}.min", "最小震幅", 1, 100, "", PAD_CFG_TIPS["trig_width"])
            self._slider(w, c, f"trig.{side}.max", "最大震幅", 1, 100, "", PAD_CFG_TIPS["trig_width"])
            note = caption("自适应扳机 · 在飞智空间站里改", w)
            note.hide()
            c.addWidget(note)
            self.ctrl[f"trig.{side}.note"] = (note, None, None, "")
            cols.addLayout(c, 1)
        lay.addLayout(cols)

    def _seg_row(self, parent, lay, key: str, label: str, items, tip: str = "") -> SegmentedWidget:
        row = QHBoxLayout()
        row.setSpacing(tk.S3)
        lbl = BodyLabel(label, parent)
        lbl.setFixedWidth(72)
        if tip:
            set_tip(lbl, tip)
        row.addWidget(lbl)
        seg = SegmentedWidget(parent)
        for k, text in items:
            seg.addItem(str(k), text)
        seg.currentItemChanged.connect(lambda k, key_=key: self._changed(key_, int(k)))
        row.addWidget(seg)
        row.addStretch(1)
        lay.addLayout(row)
        self.ctrl[key] = (seg, None, lbl, "")
        return seg

    def _kb_row(self, parent, lay, key: str, label: str, tip: str = "") -> KbPicker:
        row = QHBoxLayout()
        row.setSpacing(tk.S3)
        lbl = BodyLabel(label, parent)
        lbl.setFixedWidth(72)
        if tip:
            set_tip(lbl, tip)
        row.addWidget(lbl)
        kp = KbPicker(parent)
        kp.picked.connect(lambda vk, key_=key: self._changed(key_, vk))
        row.addWidget(kp, 1)
        lay.addLayout(row)
        self.ctrl[key] = (kp, None, lbl, "")
        return kp

    def _fit_stack(self, *_a) -> None:
        cur = self.stack.currentWidget()
        for pg in self.pages.values():
            pol = QSizePolicy.Preferred if pg is cur else QSizePolicy.Ignored
            pg.setSizePolicy(pol, pol)
        self.stack.updateGeometry()

    def _build_stick(self, w, lay) -> None:
        fc = self.fc
        self.stick_cols = FlipRow(w)  # 窄窗口下左右摇杆上下排
        cols = self.stick_cols.box
        for side, name in (("left", "左摇杆"), ("right", "右摇杆")):
            c = QVBoxLayout()
            c.setSpacing(tk.S2 + 2)
            c.addWidget(StrongBodyLabel(name, w))
            self._seg_row(w, c, f"stick.{side}.map", "映射为", list(fc.JOY_MAP_NAMES.items()), PAD_CFG_TIPS["stick_map"])
            cv = CurveView(w)
            set_tip(cv, "灵敏度曲线 · 横轴推的距离、纵轴输出")
            c.addWidget(cv)
            self.ctrl[f"stick.{side}.curve"] = (cv, None, None, "")
            self._slider(w, c, f"stick.{side}.center", "中心死区", -100, 100, "", PAD_CFG_TIPS["center"])
            self._slider(w, c, f"stick.{side}.edge", "边缘", -100, 100, "", PAD_CFG_TIPS["edge"])
            self._seg_row(w, c, f"stick.{side}.circ", "圆率算法", [(0, "矩形"), (1, "圆形")], PAD_CFG_TIPS["circ"])
            # 映射成键盘
            self._seg_row(w, c, f"stick.{side}.kdir", "方向", [(0, "4 向"), (1, "8 向")], PAD_CFG_TIPS["stick_dir"])
            self._slider(w, c, f"stick.{side}.kdead", "死区", 1, 100, "", PAD_CFG_TIPS["stick_dead"])
            for d, dn in zip(fc.STICK_KB_DIRS, ("上", "左", "下", "右")):
                self._kb_row(w, c, f"stick.{side}.kkey.{d}", f"推向{dn}")
            # 映射成鼠标
            self._slider(w, c, f"stick.{side}.mdead", "死区", 1, 100, "", PAD_CFG_TIPS["stick_dead"])
            self._slider(w, c, f"stick.{side}.msx", "X 灵敏度", 0, 100)
            self._slider(w, c, f"stick.{side}.msy", "Y 灵敏度", 0, 100)
            c.addStretch(1)  # 两列从顶上对齐，不被拉开
            cols.addLayout(c, 1)
        lay.addWidget(self.stick_cols)

    def _build_motion(self, w, lay) -> None:
        fc = self.fc
        self.motion_none = caption("这台手柄没有体感", w)
        lay.addWidget(self.motion_none)
        self.motion_warn = BadgeRow(w)
        lay.addWidget(self.motion_warn)
        self._combo_row(w, lay, "motion.map", "映射为", [(fc.MOTION_NAMES[m], m) for m in
                                                       (fc.MOTION_OFF, fc.MOTION_LEFT, fc.MOTION_RIGHT, fc.MOTION_MOUSE)],
                        PAD_CFG_TIPS["motion_map"])
        self._combo_row(w, lay, "motion.enable", "开启方式", [(v, k) for k, v in fc.MOTION_ENABLE_NAMES.items()])
        self._combo_row(w, lay, "motion.key1", "开启键", tip=PAD_CFG_TIPS["motion_key"])
        self._combo_row(w, lay, "motion.key2", "再加一个键", tip=PAD_CFG_TIPS["motion_key2"])
        for k in ("motion.map", "motion.enable", "motion.key1", "motion.key2"):
            cb = self.ctrl[k][0]
            cb.currentIndexChanged.connect(lambda i, k_=k, cb_=cb: self._changed(k_, cb_.itemData(i)))
        self._slider(w, lay, "motion.sens", "灵敏度", 0, 100, "", PAD_CFG_TIPS["motion_sens"])
        self._slider(w, lay, "motion.dead", "死区补偿", 0, 100, "", PAD_CFG_TIPS["motion_dead"])
        self._slider(w, lay, "motion.sx", "X 灵敏度", 1, 100)
        self._slider(w, lay, "motion.sy", "Y 灵敏度", 1, 100)

    def _build_key(self, w, lay) -> None:
        fc = self.fc
        self.key_pick = self._combo_row(w, lay, "key.pick", "按键")
        self.key_pick.currentIndexChanged.connect(lambda i: self._select_key(self.key_pick.itemData(i)))
        self.key_mode = self._seg_row(w, lay, "key.mode", "方式",
                                      [(0, "单击"), (1, "连发"), (2, "宏"), (3, "多功能")], PAD_CFG_TIPS["key_mode"])
        self.key_out = self._seg_row(w, lay, "key.out", "输出", [(0, "手柄键"), (1, "键盘键")])
        self.key_to = self._combo_row(w, lay, "key.to", "映射为")
        self.key_to.currentIndexChanged.connect(lambda i: self._changed("key.to", self.key_to.itemData(i)))
        self.key_kb = self._kb_row(w, lay, "key.kb", "键盘键")
        self.key_turbo = self._combo_row(w, lay, "key.turbo", "连发方式",
                                         [(v, k) for k, v in fc.TURBO_NAMES.items()], PAD_CFG_TIPS["turbo"])
        self.key_turbo.currentIndexChanged.connect(lambda i: self._changed("key.turbo", self.key_turbo.itemData(i)))
        self._slider(w, lay, "key.freq", "每秒次数", 1, fc.TURBO_MAX)
        self.key_multi = self._kb_row(w, lay, "key.multi", "同时按", "原键照常输出，同时按这个键盘键")
        self.macro = MacroEditor(w)
        set_tip(self.macro, PAD_CFG_TIPS["macro"])
        self.macro.apply.connect(self._apply_macro)
        lay.addWidget(self.macro)
        self.key_note = caption("", w)
        self.key_note.setWordWrap(True)
        lay.addWidget(self.key_note)
        self.key_changed = caption("", w)
        self.key_changed.setWordWrap(True)
        lay.addWidget(self.key_changed)

    def _build_led(self, w, lay) -> None:
        self.led_mode = self._combo_row(w, lay, "led.mode", "灯光模式")
        self.led_mode.setMinimumWidth(160)
        self.led_mode.currentIndexChanged.connect(lambda i: self._changed("led.mode", self.led_mode.itemData(i)))
        self._slider(w, lay, "led.brightness", "亮度", 0, 100, "%")
        self._slider(w, lay, "led.period", "循环时间", 1, 100)
        crow = QHBoxLayout()
        crow.setSpacing(tk.S2)
        self.color_lbl = BodyLabel("颜色", w)
        self.color_lbl.setFixedWidth(72)
        crow.addWidget(self.color_lbl)
        self.swatches: list[PadSwatch] = []
        for i in range(8):
            b = PadSwatch(w)
            b.clicked.connect(lambda _=False, n=i: self._pick_color(n))
            crow.addWidget(b)
            self.swatches.append(b)
        crow.addStretch(1)
        lay.addLayout(crow)
        self._switch_row(w, lay, "led.sync", "震动同步灯效", PAD_CFG_TIPS["sync"])

    # ---- 外部 ----
    def set_pad(self, d: dict) -> None:
        """手柄信息更新（`GamepadCard.on_info`）：认出新手柄 / 当前配置变了 → 重新读。"""
        import flydigi_config as fc
        self.pad = d or {}
        fd = self.pad.get("fd") or {}
        if not fd:
            return
        key = (fd.get("code"), fd.get("uid"))
        if self.backend is None or (self.backend.code, self.backend.uid) != key and not getattr(self.ctl, "demo", False):
            self.backend = (fc.DemoBackend([dict(c) for c in fd.get("configs") or []])
                            if getattr(self.ctl, "demo", False) else fc.Backend(*key))
            self.orig = self.cur = None
            self._set_art(fd.get("code"), fd.get("keys") or [])
        if self.orig is None and not self.loading:
            self.load()
        elif (fd.get("current") is not None and self.cfg is not None and fd["current"] != self.cfg
              and not self.dirty() and not self.loading):
            self.load()  # 场景切换换了配置
        else:
            self._fill_tiles(fd.get("configs") or self._configs)

    def _set_art(self, code, keys) -> None:
        art = None
        if code:
            try:
                import flydigi_art
                art = flydigi_art.load(code, DATA_DIR / "flydigi_art")
            except Exception:  # noqa: BLE001
                art = None
        if art and keys:
            art = dict(art, keys=[k for k in art["keys"] if k["id"] in set(keys)])
        self.diagram.set_art(art)

    def load(self) -> None:
        if self.backend is None:
            return
        self.loading = True
        self._update_status()
        self._run("load", self.backend.load)

    def dirty(self) -> list[str]:
        """和手柄里存的不一样的部分：vib / trig / stick / motion / led / key:<id>。"""
        if not self.orig or not self.cur:
            return []
        out = [p for p in ("vib", "trig", "stick", "motion") if self.cur.get(p) != self.orig.get(p)]
        if self.cur["led"]["current"] != self.orig["led"]["current"]:
            out.append("led")
        out += [f"key:{k}" for k, v in sorted(self.cur["keys"].items()) if v != self.orig["keys"].get(k)]
        return out

    # ---- 后台 ----
    def _run(self, op: str, fn, *args) -> None:
        import threading
        self._queue.put((op, fn, args))
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._work, daemon=True)
            self._worker.start()

    def _work(self) -> None:
        import queue
        import flydigi
        while True:
            try:
                op, fn, args = self._queue.get(timeout=2.0)
            except queue.Empty:
                return
            try:
                res, err = fn(*args), None
            except flydigi.FlydigiError as e:
                res, err = None, e
            except Exception as e:  # noqa: BLE001
                log.warning("飞智配置 %s 失败: %s", op, e)
                res, err = None, flydigi.FlydigiError(str(e))
            if err is not None:
                log.info("飞智配置 %s 没成功: %s", op, err.reason)
            try:
                self.result.emit(op, res, err)
            except RuntimeError:
                return  # 控件已经没了

    def _on_result(self, op: str, res, err) -> None:
        import copy
        import flydigi
        if err is not None:
            self.err = ("飞智空间站开着 · 关掉再改" if isinstance(err, flydigi.ServiceBusy) else
                        "没装飞智空间站" if isinstance(err, flydigi.ServiceMissing) else f"没改成 · {err.reason}")
            if op == "load":
                self.loading = False
            if op == "apply":
                self.load()
            self._update_status()
            return
        self.err = ""
        if op == "load":
            self.loading = False
            self.cfg = res["cfg"]
            self.hw = res["hw"]
            self.orig = {k: res.get(k) for k in ("vib", "trig", "stick", "motion", "led", "keys")}
            self.cur = copy.deepcopy(self.orig)
            self.macro_cap = res.get("macro") or {}
            self._configs = res["configs"]
            self.key_ui = None
            self._fill()
        elif op == "save":
            self.orig = copy.deepcopy(self.cur)
        elif op in ("apply", "title", "macro"):
            if op == "apply" and isinstance(res, int):
                self.ctl.mark_manual("pad_profile", res + 1)
            self.load()
            self.ctl.read_gamepads()
        self._update_status()

    # ---- 改动 ----
    def _changed(self, key: str, v) -> None:
        if self._filling or not self.cur:
            return
        part, *rest = key.split(".")
        c = self.cur
        if part == "vib":
            c["vib"] = dict(c["vib"], **{rest[0]: v})
            self._queue_send("vib", c["vib"])
            self.ctrl["vib.scale"][0].setEnabled(c["vib"]["enable"])
        elif part == "trig":
            side, f = rest
            t = {s: dict(c["trig"][s], vib=dict(c["trig"][s]["vib"]) if c["trig"][s]["vib"] else None)
                 for s in ("left", "right")}
            if f in ("start", "end"):
                t[side][f] = v
                if t[side]["start"] >= t[side]["end"]:  # 起点不能过终点：推着另一头走
                    if f == "start":
                        t[side]["end"] = min(255, v + 1)
                    else:
                        t[side]["start"] = max(0, v - 1)
            elif t[side]["vib"] is not None:
                k = "enable" if f == "vib" else f
                t[side]["vib"][k] = v
                if f in ("level", "block"):  # 官方：两个扳机同步
                    other = "right" if side == "left" else "left"
                    if t[other]["vib"] is not None:
                        t[other]["vib"][k] = v
                if f == "min" and v > t[side]["vib"]["max"]:
                    t[side]["vib"]["max"] = v
                if f == "max" and v < t[side]["vib"]["min"]:
                    t[side]["vib"]["min"] = v
            c["trig"] = t
            self._queue_send("trig", t)
            self._fill_trig()
        elif part == "stick":
            fc = self.fc
            side, f = rest[0], rest[1]
            s = dict(c["stick"])
            one = s[side]
            if f in ("center", "edge", "circ"):
                one = fc.set_stick(one, **{f: v})
            elif f == "map":
                one = fc.set_stick_map(one, map=v)
            elif f.startswith("k"):
                kbd = fc.parse_stick_kbd(one.get("keyboard"))
                if f == "kdir":
                    kbd["eight"] = bool(v)
                elif f == "kdead":
                    kbd["dead"] = v
                else:
                    keys_ = dict(kbd["keys"])
                    keys_[int(rest[2])] = v
                    kbd["keys"] = keys_
                one = fc.set_stick_map(one, kbd=kbd)
            else:
                ms = fc.parse_stick_mouse(one.get("mouse"))
                ms[{"mdead": "dead", "msx": "sx", "msy": "sy"}[f]] = v
                one = fc.set_stick_map(one, mouse=ms)
            s[side] = one
            c["stick"] = s
            self._queue_send("stick", s)
            self._fill_stick()
        elif part == "motion" and c.get("motion") is not None:
            if v is None:
                return
            c["motion"] = self.fc.set_motion(c["motion"], **{rest[0]: v})
            self._queue_send("motion", c["motion"])
            self._fill_motion()
        elif part == "led":
            f = rest[0]
            if f == "mode":
                cur = dict(c["led"]["modes"].get(v) or dict(c["led"]["current"], mode=v))
            else:
                cur = dict(c["led"]["current"], **{f: v})
            modes = dict(c["led"]["modes"])
            modes[cur["mode"]] = cur
            c["led"] = dict(c["led"], current=cur, modes=modes)
            self._queue_send("led", cur)
            self._fill_led()
        elif part == "key" and self.sel_key is not None:
            fc = self.fc
            k = self.sel_key
            old = c["keys"][k]
            kd = dict(old)
            f = rest[0]
            send = True
            to_now = old["to"] if old["type"] in (fc.KEY_MAP_KEY, fc.KEY_MAP_TURBO) and old["to"] is not None else k
            if f == "mode":
                self.key_ui = None
                if v == 0:   # 单击：映射成手柄键（原来就是单击 / 键盘键时不动）
                    send = old["type"] not in (fc.KEY_MAP_KEY, fc.KEY_MAP_KEYBOARD)
                    kd = dict(fc.plain_key(k), to=to_now)
                elif v == 1:  # 连发：按住连发、每秒 15 次（官方默认）
                    send = old["type"] != fc.KEY_MAP_TURBO
                    kd = dict(fc.plain_key(k), type=fc.KEY_MAP_TURBO, to=to_now, turbo=fc.TURBO_HOLD)
                else:        # 宏 / 多功能：先选内容再发
                    send = False
                    if old["type"] != {2: fc.KEY_MAP_MACRO, 3: fc.KEY_MAP_MULTI}[v]:
                        self.key_ui = (k, v, 0)
            elif f == "out":
                self.key_ui = None
                if v == 0:
                    send = old["type"] == fc.KEY_MAP_KEYBOARD
                    kd = fc.plain_key(k)
                else:
                    send = False
                    if old["type"] != fc.KEY_MAP_KEYBOARD:
                        self.key_ui = (k, 0, 1)
            elif f == "to":
                kd["to"] = v
            elif f == "turbo":
                kd["turbo"] = v
            elif f == "freq":
                kd["freq"] = v
            elif f == "kb":
                self.key_ui = None
                kd = dict(fc.plain_key(k), type=fc.KEY_MAP_KEYBOARD, to=None, kb=v)
            elif f == "multi":
                self.key_ui = None
                kd = dict(fc.plain_key(k), type=fc.KEY_MAP_MULTI, kb=v)
            if send and kd != old:
                keys = dict(c["keys"])
                keys[k] = kd
                c["keys"] = keys
                self._queue_send(f"key:{k}", kd)
            self._fill_key()
        self._update_status()

    def _queue_send(self, part: str, value) -> None:
        import copy
        self._pending[part] = copy.deepcopy(value)
        self._send_timer.start()

    def _flush(self) -> None:
        if self.backend is None or self.cfg is None:
            return
        for part, value in list(self._pending.items()):
            self._run("update", self.backend.update, self.cfg, "key" if part.startswith("key:") else part, value)
        self._pending.clear()

    def flush_now(self) -> None:
        self._send_timer.stop()
        self._flush()

    def save(self) -> None:
        if self.backend is None or self.cfg is None:
            return
        self.flush_now()
        self._run("save", self.backend.save, self.cfg)

    def revert(self) -> None:
        """把改过的部分按读到的原值再发一次（手柄里存的本来就是原值，不用保存）。"""
        import copy
        d = self.dirty()
        if not d:
            return
        self._send_timer.stop()
        self._pending.clear()
        for part in d:
            if part.startswith("key:"):
                self._pending[part] = copy.deepcopy(self.orig["keys"][int(part[4:])])
            elif part == "led":
                self._pending["led"] = copy.deepcopy(self.orig["led"]["current"])
            else:
                self._pending[part] = copy.deepcopy(self.orig[part])
        self.cur = copy.deepcopy(self.orig)
        self._flush()
        self._fill()
        self._update_status()

    def _rate_changed(self, i: int) -> None:
        hz = self.rate_box.itemData(i)
        if self._filling or self.backend is None or hz == self.hw.get("rate"):
            return
        self.hw = dict(self.hw, rate=hz)
        self._run("rate", self.backend.set_rate, hz)

    def _sleep_changed(self, i: int) -> None:
        m = self.sleep_box.itemData(i)
        if self._filling or self.backend is None or m == self.hw.get("sleep"):
            return
        self.hw = dict(self.hw, sleep=m)
        self._run("sleep", self.backend.set_sleep, m)

    def _tile_clicked(self, i: int) -> None:
        if self.cfg is None or i == self.cfg or self.backend is None or self.dirty():
            self._fill_tiles()
            return
        self.flush_now()
        self.cfg = None
        self.loading = True
        self._run("apply", lambda i=i: (self.backend.apply(i), i)[1])
        self._fill_tiles(pending=i)
        self._update_status()

    def _rename(self) -> None:
        if self.cfg is None or self.backend is None or self.dirty():
            return
        n = self.cfg
        dlg = PadRenameDialog(self.tiles[n].name, n + 1, self.window())
        if dlg.exec():
            name = dlg.edit.text().strip()[:self.fc.TITLE_MAX]
            if name and name != self.tiles[n].name:
                self._run("title", self.backend.rename, n, name)  # 改名要保存才进手柄

    def _apply_macro(self, item: dict) -> None:
        """把宏写到选中的键上。飞智服务写宏时直接存进手柄（2026-12-07 真机：换配置再换回来宏还在），
        所以有别的没保存的改动时不让写（否则会被一起存进去）；写完重新读一遍，当作已保存。"""
        fc = self.fc
        k = self.sel_key
        if self.backend is None or self.cfg is None or k is None:
            return
        if [d for d in self.dirty() if d != f"key:{k}"]:
            return
        self.flush_now()
        kd = dict(fc.plain_key(k), type=fc.KEY_MAP_MACRO, to=None, macro=item)
        self.key_ui = None
        self.loading = True
        self._run("macro", self.backend.update, self.cfg, "key", kd)
        self._update_status()

    def _diagram_key(self, k: int) -> None:
        if self.cur and k in self.cur["keys"]:
            self.tabs.setCurrentItem("key")
            self._tab_changed("key")
            self._select_key(k)

    def _select_key(self, k) -> None:
        if self._filling or k is None or not self.cur or k not in self.cur["keys"]:
            return
        self.sel_key = k
        self._fill_key()

    def _pick_color(self, n: int) -> None:
        cur = self.cur["led"]["current"] if self.cur else None
        if not cur or n >= len(cur["colors"]):
            return
        from PySide6.QtWidgets import QColorDialog
        col = QColorDialog.getColor(QColor(*cur["colors"][n]), self.window(), "灯光颜色")
        if col.isValid():
            colors = list(cur["colors"])
            colors[n] = (col.red(), col.green(), col.blue())
            self._changed("led.colors", colors)

    def _tab_changed(self, k: str) -> None:
        self.tab = k
        self.stack.setCurrentWidget(self.pages[k])
        self._highlight()

    # ---- 填控件 ----
    def _set(self, key: str, v) -> None:
        w, val, _, unit = self.ctrl[key]
        if isinstance(w, SwitchButton):
            w.setChecked(bool(v))
        elif isinstance(w, SegmentedWidget):
            w.setCurrentItem(str(v))
        elif isinstance(w, KbPicker):
            w.set_vk(v)
        elif isinstance(w, ComboBox):
            i = w.findData(v)
            if i >= 0:
                w.setCurrentIndex(i)
        else:
            w.setValue(int(v))
            if val is not None:
                val.setText(f"{int(v)}{unit}")

    def _show(self, key: str, on: bool) -> None:
        for x in self.ctrl[key][:3]:
            if x is not None:
                x.setVisible(on)

    def _fill(self) -> None:
        self._filling = True
        try:
            if self.cur:
                self._set("vib.enable", self.cur["vib"]["enable"])
                self._set("vib.scale", max(1, self.cur["vib"]["scale"]))
                self.ctrl["vib.scale"][0].setEnabled(self.cur["vib"]["enable"])
                self._fill_trig()
                self._fill_stick()
                self._fill_motion()
                self._fill_keys_list()
                self._fill_led()
            for box, v in ((self.rate_box, self.hw.get("rate")), (self.sleep_box, self.hw.get("sleep"))):
                i = box.findData(v)
                box.setEnabled(i >= 0)
                if i >= 0:
                    box.setCurrentIndex(i)
        finally:
            self._filling = False
        self._highlight()

    def _fill_trig(self) -> None:
        old, self._filling = self._filling, True
        try:
            for side in ("left", "right"):
                t = self.cur["trig"][side]
                self._set(f"trig.{side}.start", t["start"])
                self._set(f"trig.{side}.end", t["end"])
                v = t["vib"]
                for f in ("vib", "level", "block", "min", "max"):
                    self._show(f"trig.{side}.{f}", v is not None)
                self.ctrl[f"trig.{side}.note"][0].setVisible(v is None)
                if v is not None:
                    self._set(f"trig.{side}.vib", v["enable"])
                    for f in ("level", "block", "min", "max"):
                        self._set(f"trig.{side}.{f}", max(1, v[f]))
                        self.ctrl[f"trig.{side}.{f}"][0].setEnabled(v["enable"])
        finally:
            self._filling = old

    def _fill_stick(self) -> None:
        fc = self.fc
        old, self._filling = self._filling, True
        try:
            for side in ("left", "right"):
                s = self.cur["stick"][side]
                mp = s["map"] if s["map"] in fc.JOY_MAP_NAMES else fc.JOY_MAP_JOYSTICK
                self._set(f"stick.{side}.map", mp)
                joy, kb, mouse = mp == fc.JOY_MAP_JOYSTICK, mp == fc.JOY_MAP_KEYBOARD, mp == fc.JOY_MAP_MOUSE
                for f in ("center", "edge", "circ", "curve"):
                    self._show(f"stick.{side}.{f}", joy)
                for f in ["kdir", "kdead"] + [f"kkey.{d}" for d in fc.STICK_KB_DIRS]:
                    self._show(f"stick.{side}.{f}", kb)
                for f in ("mdead", "msx", "msy"):
                    self._show(f"stick.{side}.{f}", mouse)
                if joy:
                    self._set(f"stick.{side}.center", s["center"])
                    self._set(f"stick.{side}.edge", s["edge"])
                    self._set(f"stick.{side}.circ", s["circ"])
                    self.ctrl[f"stick.{side}.curve"][0].set_curve(s["points"])
                if kb:
                    k = fc.parse_stick_kbd(s.get("keyboard"))
                    self._set(f"stick.{side}.kdir", int(k["eight"]))
                    self._set(f"stick.{side}.kdead", k["dead"])
                    for d in fc.STICK_KB_DIRS:
                        self._set(f"stick.{side}.kkey.{d}", k["keys"].get(d))
                if mouse:
                    m = fc.parse_stick_mouse(s.get("mouse"))
                    self._set(f"stick.{side}.mdead", m["dead"])
                    self._set(f"stick.{side}.msx", m["sx"])
                    self._set(f"stick.{side}.msy", m["sy"])
        finally:
            self._filling = old

    def _fill_motion(self) -> None:
        fc = self.fc
        old, self._filling = self._filling, True
        try:
            m = self.cur.get("motion")
            self.motion_none.setVisible(m is None)
            names = [(fc.key_name(k), k) for k in sorted(self.cur["keys"])]
            for key, extra in (("motion.key1", []), ("motion.key2", [("无", fc.KEY_NONE)])):
                cb = self.ctrl[key][0]
                cb.clear()
                for text, data in extra + names:
                    cb.addItem(text, userData=data)
            on = m is not None and m["map"] != fc.MOTION_OFF
            self._show("motion.map", m is not None)
            for k in ("motion.enable", "motion.key1"):
                self._show(k, on)
            if m is None:
                for k in ("motion.key2", "motion.sens", "motion.dead", "motion.sx", "motion.sy"):
                    self._show(k, False)
                self.motion_warn.set([])
                return
            b = fc.motion_branch(m)
            joy, mouse = m["map"] in (fc.MOTION_LEFT, fc.MOTION_RIGHT), m["map"] == fc.MOTION_MOUSE
            self._set("motion.map", m["map"])
            self._set("motion.enable", b["enable"])
            self._set("motion.key1", b["keys"][0])
            self._show("motion.key2", on and b["enable"] == fc.MOTION_HOLD)
            k2 = self.ctrl["motion.key2"][0]
            i = k2.findData(b["keys"][1])
            k2.setCurrentIndex(i if i >= 0 else 0)
            for k in ("motion.sens", "motion.dead"):
                self._show(k, joy)
            for k in ("motion.sx", "motion.sy"):
                self._show(k, mouse)
            self._set("motion.sens", m["joy"]["sens"])
            self._set("motion.dead", m["joy"]["dead"])
            self._set("motion.sx", max(1, m["mouse"]["sx"]))
            self._set("motion.sy", max(1, m["mouse"]["sy"]))
            self.motion_warn.set([("开着时回报率会降低", "warn", PAD_CFG_TIPS["motion_map"])] if on else [])
        finally:
            self._filling = old

    def _fill_keys_list(self) -> None:
        fc = self.fc
        old, self._filling = self._filling, True
        try:
            keys = sorted(self.cur["keys"])
            self.key_pick.clear()
            self.key_to.clear()
            for k in keys:
                self.key_pick.addItem(fc.key_name(k), userData=k)
                self.key_to.addItem(fc.key_name(k), userData=k)
            if self.sel_key not in self.cur["keys"]:
                self.sel_key = next((k for k in keys if self.cur["keys"][k]["to"] != k), keys[0] if keys else None)
        finally:
            self._filling = old
        self._fill_key()

    def key_desc(self, kd: dict) -> str:
        """一个键现在映射成什么（短句）。"""
        fc = self.fc
        t = kd["type"]
        if t == fc.KEY_MAP_KEYBOARD:
            return f"键盘 {fc.kb_name(kd['kb'])}"
        if t == fc.KEY_MAP_MULTI:
            return f"原键 + 键盘 {fc.kb_name(kd['kb'])}"
        if t == fc.KEY_MAP_MACRO:
            n = len((kd.get("macro") or {}).get("actions") or [])
            return f"宏 · {n} 个动作" if n else "宏"
        to = fc.key_name(kd["to"]) if kd["to"] is not None else "?"
        return f"{to} · 连发" if t == fc.KEY_MAP_TURBO else to

    def _fill_key(self) -> None:
        fc = self.fc
        old, self._filling = self._filling, True
        try:
            k = self.sel_key
            kd = self.cur["keys"].get(k) if (self.cur and k is not None) else None
            if kd is not None:
                self.key_pick.setCurrentIndex(self.key_pick.findData(k))
                t = kd["type"]
                mode = {fc.KEY_MAP_TURBO: 1, fc.KEY_MAP_MACRO: 2, fc.KEY_MAP_MULTI: 3}.get(t, 0)
                out = 1 if t == fc.KEY_MAP_KEYBOARD else 0
                ui = self.key_ui if self.key_ui and self.key_ui[0] == k else None
                if ui:
                    mode, out = ui[1], ui[2]
                self._set("key.mode", mode)
                self._set("key.out", out)
                self._show("key.out", mode == 0)
                self._show("key.to", (mode == 0 and out == 0) or mode == 1)
                self._show("key.kb", mode == 0 and out == 1)
                self._show("key.turbo", mode == 1)
                self._show("key.freq", mode == 1)
                self._show("key.multi", mode == 3)
                self.macro.setVisible(mode == 2)
                to = kd["to"] if kd["to"] is not None else k
                i = self.key_to.findData(to)
                if i < 0:
                    self.key_to.addItem(fc.key_name(to), userData=to)
                    i = self.key_to.count() - 1
                self.key_to.setCurrentIndex(i)
                self.key_turbo.setCurrentIndex(max(0, self.key_turbo.findData(kd["turbo"] or fc.TURBO_HOLD)))
                self._set("key.freq", max(1, kd["freq"]))
                self.key_kb.set_vk(kd["kb"] if t == fc.KEY_MAP_KEYBOARD else None)
                self.key_multi.set_vk(kd["kb"] if t == fc.KEY_MAP_MULTI else None)
                if mode == 2:
                    self.macro.set_macro(kd.get("macro") if t == fc.KEY_MAP_MACRO else None,
                                         self.macro_cap, self.macro_cap.get("step_ms", 1))
                    others = [d for d in self.dirty() if d != f"key:{k}"]
                    self.macro.set_allowed(not others, "先保存或改回别的改动 · 写宏会一起存进手柄")
                if ui and mode == 3:
                    note = "选一个键盘键就生效"
                elif ui and mode == 2:
                    note = "写进手柄才生效 · 直接存好"
                elif ui and out == 1:
                    note = "选一个键盘键就生效"
                else:
                    note = f"现在：{self.key_desc(kd)} · 点右边示意图上的键也能选"
                self.key_note.setText(note)
            changed = [f"{fc.key_name(x)} → {self.key_desc(v)}"
                       for x, v in sorted((self.cur or {}).get("keys", {}).items())
                       if v["type"] != fc.KEY_MAP_KEY or v["to"] != x]
            self.key_changed.setText("改过的键：" + "、".join(changed) if changed else "所有键都是原键")
        finally:
            self._filling = old
        self._highlight()

    def _fill_led(self) -> None:
        fc = self.fc
        old, self._filling = self._filling, True
        try:
            led = self.cur["led"]
            cur = led["current"]
            self.led_mode.clear()
            for m in fc.LED_ORDER:
                if m in led["modes"] or m == cur["mode"]:
                    self.led_mode.addItem(fc.LED_NAMES.get(m, f"模式 {m}"), userData=m)
            self.led_mode.setCurrentIndex(self.led_mode.findData(cur["mode"]))
            off = cur["mode"] == 6
            self._set("led.brightness", cur["brightness"])
            self._set("led.period", max(1, cur["period"]))
            self._set("led.sync", cur["sync"])
            for key in ("led.brightness", "led.period"):
                self.ctrl[key][0].setEnabled(not off)
            for i, b in enumerate(self.swatches):
                b.setVisible(i < len(cur["colors"]) and not off)
                if i < len(cur["colors"]):
                    b.set_color(QColor(*cur["colors"][i]))
            self.color_lbl.setVisible(bool(cur["colors"]) and not off)
        finally:
            self._filling = old

    def _usage(self) -> dict:
        w = self.parent()
        while w is not None and not hasattr(w, "usage"):
            w = w.parent()
        return w.usage() if w is not None else {}

    def _fill_tiles(self, configs: list[dict] | None = None, pending: int | None = None) -> None:
        if configs is not None:
            self._configs = configs
        by = {c["id"]: c for c in self._configs}
        use = self._usage()
        dirty = bool(self.dirty())
        last = getattr(self, "_last_cfg", None)
        self._last_cfg = self.cfg
        if isinstance(self.cfg, int) and isinstance(last, int) and self.cfg != last and self.cfg < len(self.tiles):
            flash_widget(self.tiles[self.cfg])  # 手柄换了配置：新的那块亮一下
        for i, t in enumerate(self.tiles):
            c = by.get(i)
            t.setVisible(c is not None)
            if c is None:
                continue
            line = "正在使用" if i == self.cfg else ("切换中…" if i == pending else "")
            scenes = use.get(i + 1, [])
            if scenes:
                line = (line + " · " if line else "") + "、".join(scenes)
            t.set_text(c.get("title") or "", line)
            t.setChecked(i == (self.cfg if pending is None else pending))
            t.setEnabled(not dirty or i == self.cfg)
            set_tip(t, "先保存或改回，再换配置" if dirty and i != self.cfg else
                    ("手柄现在用的这一套" if i == self.cfg else "切到这一套 · 之后场景切换可能又换回去"))

    def _highlight(self) -> None:
        import pad_test as pt
        keys, depth = {}, 0
        if self.tab == "trig":
            depth = 255
        elif self.tab == "stick":
            keys = {pt.KEY_THL: True, pt.KEY_THR: True}
        elif self.tab == "motion" and self.cur and self.cur.get("motion") \
                and self.cur["motion"]["map"] != self.fc.MOTION_OFF:
            b = self.fc.motion_branch(self.cur["motion"])
            keys = {k: True for k in b["keys"][:2 if b["enable"] == self.fc.MOTION_HOLD else 1]
                    if k != self.fc.KEY_NONE}
        elif self.tab == "key" and self.sel_key is not None:
            keys = {self.sel_key: True}
        self.diagram.set_state({"keys": keys, "lt": depth, "rt": depth}, [], True)

    def _update_status(self) -> None:
        d = self.dirty()
        if self.loading:
            text, note = "读取中…", ""
        elif d:
            text, note = f"改了 {len(d)} 项 · 手柄上已生效", "没保存的话，手柄关机后回到原来的"
        else:
            text, note = ("和手柄里存的一样" if self.orig else ""), ""
        self.status.setText(text)
        self.status_note.setText(note)
        set_tip(self.status, PAD_CFG_SAVE_TIP if d else "")
        self.dot.setVisible(bool(d))
        self.dot.setStyleSheet(f"background:{tk.BRAND};border-radius:4px;")
        self.revert_btn.setEnabled(bool(d))
        self.save_btn.setEnabled(bool(d) and not self.loading)
        self.badges.set([(self.err, "warn", "", True) if self.err else None])
        ready = self.orig is not None and not self.loading
        for w in (self.stack, self.tabs):
            w.setEnabled(ready)
        self.rename_btn.setEnabled(ready and not d)  # 改名要保存：有没保存的改动时先保存或改回
        set_tip(self.rename_btn, "先保存或改回，再改名" if d else "改这一套的名字 · 马上存进手柄")
        if self.sel_key is not None:  # 写宏会把别的改动一起存进去：有别的改动时不让写
            others = [x for x in d if x != f"key:{self.sel_key}"]
            self.macro.set_allowed(not others and not self.loading, "先保存或改回别的改动 · 写宏会一起存进手柄")
        self._fill_tiles()


class MiniBar(QWidget):
    """细长进度条：value 0~1。color 为 None 时用品牌黄。"""

    def __init__(self, parent=None, height: int = 8) -> None:
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setMinimumWidth(40)
        self.value, self.color = 0.0, None
        self.tw = Tween(self, 0.0, tk.T_ENTER)  # 长度变化补间（窗口没显示时直接到位）

    def set(self, value: float, color: QColor | None = None, start: float | None = None) -> None:
        """start：从这个长度长过去（重建的条接着旧的长度走）；不给就从现在画的长度走。"""
        self.value, self.color = max(0.0, min(1.0, value)), color
        self.tw.to(self.value, start=start)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r = QRectF(self.rect())
        rad = r.height() / 2
        p.setBrush(tk.color("track"))
        p.drawRoundedRect(r, rad, rad)
        v = self.tw.value
        if v > 0.001:
            p.setBrush(self.color or QColor(tk.BRAND))
            p.drawRoundedRect(QRectF(r.x(), r.y(), max(r.height(), r.width() * v), r.height()), rad, rad)


def card_header(title: str, hint: str, parent) -> tuple[QHBoxLayout, BadgeRow]:
    """卡片标题行：粗体标题 + 灰色小字 + 右边一排徽章。"""
    row = QHBoxLayout()
    row.setSpacing(tk.S2)
    t = StrongBodyLabel(title, parent)
    row.addWidget(t)
    if hint:
        row.addWidget(caption(hint, parent))
    row.addStretch(1)
    badges = BadgeRow(parent)
    row.addWidget(badges, 0, Qt.AlignVCenter)
    return row, badges


def _clear_grid(grid: QGridLayout) -> None:
    while grid.count():
        w = grid.takeAt(0).widget()
        if w is not None:
            discard(w)


def _cell(text: str, parent, *, bold: bool = False, right: bool = False, muted: bool = False, small: bool = False):
    lbl = caption(text, parent) if small else BodyLabel(text, parent)
    f = tk.font(tk.F_CAPTION if small else tk.F_BODY, QFont.DemiBold if bold else QFont.Normal, lbl.font())
    lbl.setFont(f)
    if muted:
        lbl.setTextColor(tk.color("text2", dark=False), tk.color("text2", dark=True))
    if right:
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return lbl


def fmt_rate(rate: int | None) -> str:
    return "混合" if rate == 0 else (f"{rate} Hz" if rate else "—")


class RateCard(PlainCard):
    """按轮询率比较耗电（鼠标）：每档实际使用时每小时掉多少电、满电能用多久、记录了多久。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        head, self.head_badges = card_header("按轮询率比较耗电", "实际使用时每小时掉多少电", self)
        self.box.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(tk.S4)
        self.grid.setVerticalSpacing(tk.S2)
        self.box.addLayout(self.grid)
        self.empty = caption("记录中 · 每档用够半小时、掉电 2% 以上后显示", self)
        self.box.addWidget(self.empty)
        set_tip(self, "只用 Presto 一直读得到电量（鼠标醒着）时掉的电算，休眠、Presto 没开时掉的电不算。\n"
                      "场景切换轮询率后自动按档记录，不改鼠标任何设置。")
        self._bars: dict = {}     # 轮询率 → 条（每次刷新重建，新条从旧长度接着走）
        self._shown = False

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self._shown:  # 第一次看到：条从 0 长出来（数据常在页面显示前就到了，那时直接到位）
            self._shown = True
            QTimer.singleShot(0, lambda: [b.tw.to(b.value, tk.T_ENTER * 2, start=0.0) for b in self._bars.values()])

    def set_rows(self, rows: list[dict]) -> None:
        old = {k: b.tw.value for k, b in self._bars.items()}
        self._bars = {}
        _clear_grid(self.grid)
        self.empty.setVisible(not rows)
        if not rows:
            self.head_badges.set([])
            return
        for col, (t, right) in enumerate((("轮询率", False), ("", False), ("每小时", True), ("满电能用", True),
                                          ("记录了", True))):
            self.grid.addWidget(_cell(t, self, small=True, muted=True, right=right), 0, col)
        top = max(r["per_hour"] for r in rows)
        for i, r in enumerate(rows, 1):
            name = _cell(fmt_rate(r["rate"]), self, bold=True)
            name.setTextColor(tk.rate_color(r["rate"], dark=False), tk.rate_color(r["rate"], dark=True))
            bar = MiniBar(self)
            bar.set(r["per_hour"] / top if top else 0, start=old.get(r["rate"], 0.0))
            self._bars[r["rate"]] = bar
            self.grid.addWidget(name, i, 0)
            self.grid.addWidget(bar, i, 1)
            self.grid.addWidget(_cell(f"{r['per_hour']:.1f}%", self, right=True), i, 2)
            self.grid.addWidget(_cell(mouse_runtime.fmt_remaining(r["full"]), self, right=True), i, 3)
            self.grid.addWidget(_cell(mouse_runtime.fmt_compact(r["used"]), self, right=True, muted=True), i, 4)
        self.grid.setColumnStretch(1, 1)
        if len(rows) >= 2 and rows[-1]["per_hour"] > 0:
            hi, lo = rows[0], rows[-1]
            self.head_badges.set([(f"{fmt_rate(hi['rate'])} 耗电约是 {fmt_rate(lo['rate'])} 的 "
                                   f"{hi['per_hour'] / lo['per_hour']:.1f} 倍", "accent")])
        else:
            self.head_badges.set([])


class CycleCard(PlainCard):
    """充电记录：每充一次电（耳机：每换一次电池）一条，这一轮排第一。"""
    MAX_ROWS = 10

    def __init__(self, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        hint = "每充一次电记一条" if kind == "mouse" else "每充一次电 / 换一次电池记一条"
        head, self.head_badges = card_header("充电记录", hint, self)
        self.box.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(tk.S4)
        self.grid.setVerticalSpacing(tk.S2)
        self.box.addLayout(self.grid)
        self.empty = caption("还没有记录 · 拔线或换电池后每轮记一条", self)
        self.box.addWidget(self.empty)

    def set_cycles(self, cycles: list[dict], full: float | None = None) -> None:
        _clear_grid(self.grid)
        self.empty.setVisible(not cycles)
        self.head_badges.set([(f"满电约能用 {mouse_runtime.fmt_remaining(full).replace('约 ', '')}", "neutral",
                               "按以往几次充电、实际使用时的平均耗电算")] if full else [])
        if not cycles:
            return
        heads = [("日期", False), ("实际用了", True), ("总共经过", True), ("电量", False), ("每小时", True)]
        if self.kind == "mouse":
            heads.append(("主要轮询率", True))
        for col, (t, right) in enumerate(heads):
            self.grid.addWidget(_cell(t, self, small=True, muted=True, right=right), 0, col)
        day = lambda ts: time.strftime("%m-%d", time.localtime(ts))  # noqa: E731
        for i, c in enumerate(cycles[:self.MAX_ROWS], 1):
            cur = c.get("current")
            when = f"这次 · {day(c['start'])} 起" if cur else f"{day(c['start'])} → {day(c['end'])}"
            per = (f"{c['drop'] / c['used'] * 3600:.1f}%"
                   if c.get("used", 0) >= mouse_runtime.MIN_ELAPSED and c.get("drop", 0) >= 2 else "—")
            span = (time.time() if cur else c["end"]) - c["start"]
            pct = f"{c.get('start_pct', '—')}% → {c.get('end_pct', '—')}%" + ("（进行中）" if cur else "")
            cells = [_cell(when, self, bold=cur, muted=not cur),
                     _cell(mouse_runtime.fmt_compact(c.get("used", 0)), self, right=True),
                     _cell(mouse_runtime.fmt_compact(span), self, right=True, muted=True),
                     _cell(pct, self, muted=True),
                     _cell(per, self, right=True)]
            if self.kind == "mouse":
                cells.append(_cell(fmt_rate(c.get("rate")), self, right=True, muted=True))
            for col, w in enumerate(cells):
                self.grid.addWidget(w, i, col)
        self.grid.setColumnStretch(len(heads), 1)  # 列挨着排，多出来的宽度给最后的空列


class RuntimeHistory(QWidget):
    """设备详情里的「续航记录」组：标题 + 去「续航」页的链接 +（鼠标）按轮询率比较耗电 + 充电记录。"""

    def __init__(self, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(tk.S2)
        head = QHBoxLayout()
        title = StrongBodyLabel("续航记录", self)
        setFont(title, tk.F_BODY, QFont.DemiBold)
        head.addWidget(title)
        head.addWidget(caption("只读电量推算 · 记录存在本机", self))
        head.addStretch(1)
        self.link = TransparentPushButton("每日使用和设备对比 ›", self)
        self.link.clicked.connect(lambda: getattr(self.window(), "open_battery", lambda: None)())
        head.addWidget(self.link)
        lay.addLayout(head)
        self.rates = RateCard(self) if kind == "mouse" else None
        if self.rates is not None:
            lay.addWidget(self.rates)
        self.cycles = CycleCard(kind, self)
        lay.addWidget(self.cycles)

    def refresh(self, rt, key: str | None) -> None:
        if rt is None or not key:
            self.hide()
            return
        self.show()
        if self.rates is not None:
            self.rates.set_rows(rt.rate_table(key))
        avg = rt.avg_rate(key)
        self.cycles.set_cycles(rt.cycles(key), 100 / avg if avg else None)


UID_TIPS = {"Pulsar": "鼠标自身的编号（龙鳞是它自己的序列号），换接收器、插数据线都不变，Presto 用它区分多只鼠标",
            "ROG": "读不到龙鳞自己的序列号时用「鼠标型号 + Omni 接收器的序列号」，Presto 用它区分多只鼠标、记续航。\n"
                   "换 USB 口不变；换一个接收器会被当成另一只鼠标（名字、续航记录要重新开始）"}


class MouseCard(ImageMixin, QWidget):
    """一只鼠标的详情：展台大图、关键数值、实测轮询率；外观（换图）；身份信息。"""
    measure_requested = Signal()

    def __init__(self, ctl: Controller, key: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.key = key              # 身份 ID（可能是别名指向的另一只）
        self.device_key = key       # 当前连接方式下的设备 ID
        self.wired = False
        self.model_text = "X2 CrazyLight"
        self.brand = "Pulsar"           # Pulsar / ROG（华硕 Omni 接收器上的龙鳞 ACE mini）
        self.last: dict = {}            # 最近一次读到的信息
        self.battery: dict | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        stem = f"mouse_{key}" if key else "mouse"
        if key and custom_device_image(stem) is None and (legacy := custom_device_image("mouse")) is not None:
            # 2.7 及以前图片不分设备：迁移给第一只识别到的鼠标
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            legacy.replace(DATA_DIR / f"{stem}_image{legacy.suffix}")
        self.art = DeviceArt("mouse", self, stem, w=tk.DETAIL_ART_W, h=tk.DETAIL_ART_H)
        hero, mid = detail_hero(self, self.art, "Pulsar · 我的鼠标", self)
        self.eyebrow = self.hero_panel.info.itemAt(self.hero_panel.info.count() - 1).widget()
        outer.addLayout(hero)

        trow = QHBoxLayout()
        trow.setSpacing(4)
        self.model = SubtitleLabel("Pulsar X2 CrazyLight", self)
        self.model.setWordWrap(True)
        trow.addWidget(self.model)
        self.rename_btn = TransparentToolButton(FIF.EDIT, self)
        self.rename_btn.setToolTip("重命名")
        self.rename_btn.installEventFilter(ToolTipFilter(self.rename_btn))
        self.rename_btn.clicked.connect(self.rename)
        self.rename_btn.setVisible(bool(key))
        trow.addWidget(self.rename_btn)
        trow.addStretch()
        mid.addLayout(trow)
        self.v_conn = caption("—", self)
        mid.addWidget(self.v_conn)
        arow = QHBoxLayout()
        arow.setSpacing(8)
        arow.setContentsMargins(0, 6, 0, 0)
        self.assign_lbl = caption("当前连接", self)
        self.assign_box = ComboBox(self)
        self.assign_box.setMinimumWidth(200)
        self.assign_box.currentIndexChanged.connect(self._assign_changed)
        self.assign_box.setToolTip("多只鼠标轮流插在同一个 USB 口时，换了鼠标在这里选一下；"
                                   "每个接收器固定插一个 USB 口的话会自动识别")
        self.assign_box.installEventFilter(ToolTipFilter(self.assign_box))
        arow.addWidget(self.assign_lbl)
        arow.addWidget(self.assign_box)
        arow.addStretch()
        mid.addLayout(arow)
        self._assign_opts: list[str | None] = []
        self.dongle_key = None
        for w_ in (self.assign_lbl, self.assign_box):
            w_.hide()
        self.note = caption("", self)
        self.note.setWordWrap(True)
        mid.addWidget(self.note)
        mid.addSpacing(10)

        facts = QHBoxLayout()
        facts.setSpacing(0)  # 展台风格：数值块之间靠细竖线分开，不留缝（横线才连得上）
        self.v_rate = FactTile("轮询率（设备当前值）", self)
        bf = FactTile("电量", self)
        self.batt_bar = RingGauge(40, bf)
        bf.side.addWidget(self.batt_bar)
        self.v_batt = bf.cap
        self.v_batt_value = bf
        self.v_dpi = FactTile("DPI（当前档）", self)
        self.v_fw = FactTile("固件", self)
        for w_ in (self.v_rate, self.v_dpi, bf, self.v_fw):
            facts.addWidget(w_, 1)
        mid.addLayout(facts)
        # 续航：拔掉充电线以后连续用了多久 + 预计还能用多久（只读电量推算）
        self.v_runtime = RuntimeTile("mouse", RUNTIME_TIP, self)
        self.runtime_badges = self.v_runtime.badges
        mid.addSpacing(tk.S2)
        mid.addWidget(self.v_runtime)
        mid.addSpacing(12)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.measure_btn = PrimaryPushButton(FIF.SPEED_HIGH, "实测轮询率", self)
        self.measure_btn.clicked.connect(self.measure_requested)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新", self)
        self.refresh_btn.clicked.connect(self.refresh)
        btns.addWidget(self.measure_btn)
        btns.addWidget(self.refresh_btn)
        self.driver_btn = web_driver_button("mouse", self)
        btns.addWidget(self.driver_btn)
        btns.addSpacing(8)
        self.updated = fit_caption(self)
        btns.addWidget(self.updated, 1)
        btns.addStretch()
        mid.addLayout(btns)
        mid.addStretch()

        outer.addSpacing(tk.SECTION_GAP + 8)
        self.history = RuntimeHistory("mouse", self)  # 续航记录：按轮询率比较耗电、充电记录
        self.history.hide()
        outer.addWidget(self.history)
        outer.addSpacing(tk.SECTION_GAP)
        g = group("外观", self)
        self.image_row = image_card(self, "mouse", g)
        g.addSettingCard(self.image_row)
        outer.addWidget(g)
        outer.addSpacing(tk.SECTION_GAP)
        g2 = group("信息", self)
        self.v_uid = BodyLabel("—", self)
        self.uid_card = badge_card([("换接收器、插线都不变", "neutral")], FIF.FINGERPRINT, "鼠标编号",
                                   UID_TIPS["Pulsar"], self.v_uid, g2)
        g2.addSettingCard(self.uid_card)
        outer.addWidget(g2)

        self._manual = False
        self.reset_btn.setVisible(custom_device_image(stem) is not None)

    def _fill_assign(self) -> None:
        # 读到过鼠标编号（包括休眠时沿用上次的）就自动识别，不需要手动选
        known = getattr(self, "uid", None) or str(self.device_key or "").startswith("uid-")
        show = bool(self.dongle_key) and not self.wired and not known
        self.assign_lbl.setVisible(show)
        self.assign_box.setVisible(show)
        if not show:
            return
        names = self.window().ui.get("mouse_names", {})
        opts: list[str | None] = []
        labels: list[str] = []
        if self.dongle_key not in names:
            opts.append(self.dongle_key)
            labels.append("未命名（这个接收器）")
        for ident, name in names.items():
            if ident.startswith(("3414-", "3524-", "x2cl-", "uid-")):
                continue  # 数据线连接的设备 ID / 3.0 遗留的 ID 不作为选项
            opts.append(ident)
            labels.append(name)
        opts.append(None)
        labels.append("＋ 另一只鼠标…")
        self._assign_opts = opts
        self.assign_box.blockSignals(True)
        self.assign_box.clear()
        self.assign_box.addItems(labels)
        self.assign_box.setCurrentIndex(opts.index(self.key) if self.key in opts else 0)
        self.assign_box.blockSignals(False)

    def _assign_changed(self, i: int) -> None:
        if not (0 <= i < len(self._assign_opts)) or not self.dongle_key:
            return
        win = self.window()
        target = self._assign_opts[i]
        if target is None:  # 新建一只
            dlg = RenameDialog("", win)
            if not dlg.exec() or not dlg.edit.text().strip():
                self._fill_assign()
                return
            import uuid
            target = f"m-{uuid.uuid4().hex[:8]}"
            win.set_ui("mouse_names", {**win.ui.get("mouse_names", {}), target: dlg.edit.text().strip()})
        if target != self.key:
            win.assign_dongle(self.dongle_key, target)

    def nickname(self) -> str:
        return self.window().ui.get("mouse_names", {}).get(self.key or "", "") if self.key else ""

    def _update_title(self) -> None:
        nick = self.nickname()
        full = f"{self.brand} {self.model_text}"
        self.model.setText(f"{nick} · {full}" if nick else full)

    def rename(self) -> None:
        win = self.window()
        names = win.ui.get("mouse_names", {})
        # 读得到鼠标编号时会自动识别，不需要「这是」
        known = getattr(self, "uid", None) or str(self.device_key or "").startswith("uid-")
        others = [] if known else [(k, n) for k, n in names.items() if k != self.key]
        dlg = RenameDialog(self.nickname(), win, others, wired=self.wired)
        if not dlg.exec():
            return
        alias = dict(win.ui.get("mouse_alias", {}))
        target = dlg.alias()
        if target:  # 指定为已有的某只鼠标：名字 / 图片 / 款式共用
            alias[self.device_key] = target
            win.set_ui("mouse_alias", alias)
        else:
            if alias.pop(self.device_key, None) is not None:
                win.set_ui("mouse_alias", alias)
            names = dict(names)
            name = dlg.edit.text().strip()
            if name:
                names[self.key] = name
            else:
                names.pop(self.key, None)
            win.set_ui("mouse_names", names)
        last = getattr(win, "_last_mouse_info", {})
        win.home.on_mouse_info(last)   # 重新分配卡片（别名会改变设备对应的卡片）
        win._on_mouse_info(last)       # 托盘提示里的名字也更新

    def refresh(self) -> None:
        self._manual = True
        self.refresh_btn.setEnabled(False)
        self.ctl.read_mouse()

    def on_info(self, info: dict) -> None:
        self.last = info
        self.refresh_btn.setEnabled(True)
        manual, self._manual = self._manual, False
        self.updated.setText(f"更新于 {info.get('time', '')}" + ("（演示数据）" if info.get("demo") else ""))
        if "error" in info:
            self.note.show()
            self.note.setText(info["error"])
            self.v_conn.setText("未连接")
            for w in (self.v_rate, self.v_dpi, self.v_fw):
                w.setText("—")
            self._battery(None)
            if manual:
                InfoBar.warning("读取鼠标失败", info["error"], duration=5000, parent=self.window(),
                                position=InfoBarPosition.TOP_RIGHT)
            return
        self.model_text = info.get("model", "X2 CrazyLight")
        self.set_brand(info.get("brand", "Pulsar"))
        if info.get("brand") == "ROG" and info.get("uid"):
            self._uid_kind(str(info["uid"]).startswith("rog-"))  # rog-<鼠标序列号> 才是鼠标自己的编号
        self.device_key = info.get("raw_id") or info.get("key", self.key)
        self.wired = bool(info.get("wired"))
        self.dongle_key = None if self.wired else info.get("key")
        self.uid = info.get("uid")
        self._fill_assign()
        self._update_title()
        self.model.setToolTip(("型号由设备 ID 推断，可能不准确。" if info.get("model_guess") else "") +
                              (f"鼠标编号：{info['uid']}" if info.get("uid") else
                               f"设备 ID：{self.key}" if self.key else ""))
        self.v_conn.setText(info.get("connection") or "—")
        self.v_uid.setText(info.get("uid") or "读不到（鼠标休眠时）")
        if not info.get("online"):
            self.note.setText("鼠标休眠或不在范围内，动一下再点「刷新」")
            self.note.show()
            self._battery(None)
            return
        self.note.setText("有线连接：只读取信息，不修改轮询率" if info.get("wired") else "")
        self.note.setVisible(bool(self.note.text()))  # 没话说时不留一行空白
        self._battery(info.get("battery"))
        r = info.get("polling_rate")
        self.v_rate.setText(f"{r} Hz" if r else "—")
        self.v_dpi.setText(str(info["dpi"]) if info.get("dpi") else "—")
        self.v_fw.setText(info.get("firmware") or "—")

    def set_brand(self, brand: str) -> None:
        """Pulsar 有官网网页驱动；ROG（奥创中心）、雷蛇（Synapse）只有电脑软件，网页驱动按钮藏起来。"""
        if brand == getattr(self, "_brand_shown", None):
            return
        self.brand = self._brand_shown = brand
        pulsar = brand == "Pulsar"
        self.eyebrow.setText(f"{ {'Pulsar': 'Pulsar', 'Razer': '雷蛇 Razer'}.get(brand, '华硕 ROG')} · 我的鼠标")
        self.driver_btn.setVisible(pulsar)
        # 产品图：Pulsar 从 pulsar.gg、龙鳞从华硕 ROG 官网、雷蛇从 razer.com 挑
        import product_images
        self.img_source = {"Pulsar": "mouse", "Razer": "razer"}.get(brand, "rog")
        site = product_images.site_of(self.img_source)
        self.web_btn.setToolTip(f"从官网（{site}）挑一张：颜色、角度都可以选")
        self.image_row.setToolTip(f"可以从官网（{site}）选一张，也可以用你自己的图片；图片只保存在本机")
        self._uid_kind(brand != "ROG")
        import brand_logos
        self.hero_panel.brand = brand_logos.brand_of("mouse", brand)

    def _uid_kind(self, stable: bool) -> None:
        """编号卡：Pulsar / 读到了鼠标自己序列号的龙鳞 → 换接收器也不变；龙鳞读不到序列号时退回「型号 + 接收器序列号」。"""
        if getattr(self, "_uid_stable", None) == stable:
            return
        self._uid_stable = stable
        self.uid_card.findChild(BadgeRow).set([("换接收器、插线都不变", "neutral") if stable else
                                               ("换 USB 口不变 · 换接收器会变", "neutral")])
        self.uid_card.setToolTip(UID_TIPS["Pulsar" if stable else "ROG"])

    def _battery(self, b: dict | None) -> None:
        self.battery = b
        self._show_runtime()  # 读不到电量（休眠）时计时照走，沿用上次记下的电量
        if not b:
            self.batt_bar.set(None)
            self.v_batt.setText("电量")
            self.v_batt_value.setText("—")
            return
        pct = b["percent"]
        low = pct <= 20 and not b["charging"]
        c = tk.color("bad") if low else (tk.color("ok") if b["charging"] else themeColor())
        self.batt_bar.set(pct, b["charging"], c)
        self.v_batt.setText("充电中" if b["charging"] else ("电量低" if low else "电量"))
        self.v_batt_value.setText(f"{pct}%")
        self.batt_bar.setToolTip(f"电压 {b['mv']} mV" if b.get("mv") else "")

    def runtime_info(self) -> dict | None:
        """续航计时（mouse_runtime）的结果；有线 / 没有鼠标编号 / 没记录时返回 None。"""
        rt = getattr(self.ctl, "runtime", None)
        if rt is None or not str(self.key or "").startswith("uid-"):
            return None
        b = self.battery
        return rt.info(self.key, b["percent"] if b and not b.get("charging") else None)

    def _show_runtime(self) -> None:
        self.v_runtime.show_info(self.runtime_info())
        key = self.key if str(self.key or "").startswith("uid-") else None  # 只有按编号认出的鼠标才有记录
        self.history.refresh(getattr(self.ctl, "runtime", None), key)

# ============================================================
#  实测轮询率：Windows Raw Input 统计鼠标实际上报次数（与 MouseTester 同原理）
# ============================================================
def raw_mouse_handle(hdr: bytes) -> int | None:
    """RAWINPUTHEADER（64 位：dwType 4 + dwSize 4 + hDevice 8 + wParam 8）→ 鼠标设备句柄；不是鼠标返回 None。"""
    if len(hdr) < 16 or int.from_bytes(hdr[0:4], "little") != 0:  # RIM_TYPEMOUSE
        return None
    return int.from_bytes(hdr[8:16], "little")


class MeasureDialog(MessageBoxBase):
    TIERS = [125, 250, 500, 1000, 2000, 4000, 8000]

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.events: dict[int, list[float]] = {}
        self.names: dict[int, str] = {}
        self.samples: list[float] = []
        self.peak = 0.0
        self.raw = IS_WIN and not win.demo

        self.viewLayout.addWidget(SubtitleLabel("实测轮询率", self))
        tip = CaptionLabel("在下面区域快速画圈 3 秒以上，越快越连续越准", self)
        tip.setWordWrap(True)
        tip.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        self.viewLayout.addWidget(tip)

        self.pad = SimpleCardWidget(self)
        self.pad.setMinimumSize(520, 230)
        self.pad.setMouseTracking(True)
        pl = QVBoxLayout(self.pad)
        pl.setContentsMargins(24, 18, 24, 18)
        self.state = CaptionLabel("等待移动鼠标…", self.pad)
        self.state.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        self.big = DisplayLabel("— Hz", self.pad)
        self.big.setAlignment(Qt.AlignCenter)
        self.stats = BodyLabel("", self.pad)
        self.stats.setAlignment(Qt.AlignCenter)
        self.device = CaptionLabel("", self.pad)
        self.device.setAlignment(Qt.AlignCenter)
        self.device.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        pl.addWidget(self.state, 0, Qt.AlignHCenter)
        pl.addStretch()
        pl.addWidget(self.big)
        pl.addWidget(self.stats)
        pl.addStretch()
        pl.addWidget(self.device)
        for w in (self.pad, self.state, self.big, self.stats, self.device):
            w.setMouseTracking(True)
        self.viewLayout.addWidget(self.pad)
        target = win.ctl.current_rate
        foot = CaptionLabel((f"当前设定 {target} Hz · " if target else "") +
                            "8K 时测得 6000–8000 属正常", self)
        foot.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        foot.setWordWrap(True)
        self.viewLayout.addWidget(foot)

        self.yesButton.setText("完成")
        self.cancelButton.setText("重新测量")
        self.cancelButton.clicked.disconnect()
        self.cancelButton.clicked.connect(self.reset)
        self.widget.setMinimumWidth(580)

        self.timer = QTimer(self, interval=100, timeout=self.update_view)
        self.timer.start()
        if self.raw:
            win.start_raw_input(self.on_raw)
        else:
            self.device.setText("演示模式：数值受屏幕刷新率限制，仅供预览")
            self.pad.installEventFilter(self)
            for w in self.pad.findChildren(QWidget):
                w.installEventFilter(self)

    # ---- 数据输入 ----
    def on_raw(self, hdev: int) -> None:
        self.events.setdefault(hdev, []).append(time.perf_counter())

    def eventFilter(self, obj, e) -> bool:
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.MouseMove:
            self.on_raw(0)
        return super().eventFilter(obj, e)

    def reset(self) -> None:
        self.events.clear()
        self.samples.clear()
        self.peak = 0.0
        self.big.setText("— Hz")
        self.stats.setText("")
        self.state.setText("等待移动鼠标…")

    # ---- 计算 ----
    def update_view(self) -> None:
        now = time.perf_counter()
        best, best_dev = None, None
        for dev, ts in self.events.items():
            cut = 0
            while cut < len(ts) and ts[cut] < now - 1.0:
                cut += 1
            del ts[:cut]
            # 固定 0.5 秒窗口内的事件数 ÷ 0.5；要求整个窗口内都在持续移动（无 >80ms 的停顿），
            # 这样消息成批处理时也不会算偏
            win = 0.5
            recent = [t for t in ts if t >= now - win]
            if len(recent) < 30 or now - recent[-1] > 0.08 or recent[0] - (now - win) > 0.08:
                continue
            if max(b - a for a, b in zip(recent, recent[1:])) > 0.08:
                continue
            rate = len(recent) / win
            if best is None or rate > best:
                best, best_dev = rate, dev
        if best is None:
            if self.samples:
                self.state.setText("已暂停 · 继续晃动接着测")
            return
        self.state.setText("测量中…")
        self.samples.append(best)
        self.samples = self.samples[-40:]
        self.peak = max(self.peak, best)
        stable = sorted(self.samples)[len(self.samples) // 2]
        tier = min(self.TIERS, key=lambda t: abs(t - stable))
        self.big.setText(f"{best:,.0f} Hz")
        self.stats.setText(f"稳定值 {stable:,.0f} Hz　·　峰值 {self.peak:,.0f} Hz　·　最接近档位 {rate_label(tier)}")
        if self.raw and best_dev is not None:
            self.device.setText("设备：" + self.device_name(best_dev))

    def device_name(self, hdev: int) -> str:
        if hdev not in self.names:
            name = raw_device_name(hdev).upper()
            brands = {"VID_3710": "Pulsar", "VID_1532": "雷蛇", "VID_0B05": "华硕 ROG", "VID_046D": "罗技"}
            self.names[hdev] = next((f"{b}（VID {v[4:]}）" for v, b in brands.items() if v in name),
                                    "其他鼠标 / 触控板")
        return self.names[hdev]

    def done(self, code) -> None:
        self.timer.stop()
        if self.raw:
            self.win.stop_raw_input()
        super().done(code)


def raw_device_name(hdev: int) -> str:
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    size = wintypes.UINT(0)
    u.GetRawInputDeviceInfoW(wintypes.HANDLE(hdev), 0x20000007, None, ctypes.byref(size))  # RIDI_DEVICENAME
    buf = ctypes.create_unicode_buffer(size.value + 1)
    u.GetRawInputDeviceInfoW(wintypes.HANDLE(hdev), 0x20000007, buf, ctypes.byref(size))
    return buf.value


# ============================================================
#  界面组件（3.6 UI 升级）
# ============================================================
rate_color = tk.rate_color


class SceneGlyph:
    """自己画的线条图形（图标集里没有的）：准星 / 盾牌 / 尖括号，16×16 网格。"""

    def __init__(self, kind: str) -> None:
        self.kind = kind

    def render(self, p: QPainter, rect, color: QColor | None = None) -> None:
        p.save()
        p.translate(rect.x(), rect.y())
        p.scale(rect.width() / 16, rect.height() / 16)
        p.setPen(QPen(color or tk.color("text"), 1.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        q = QPainterPath()
        lines = {"fps": ((8, 1, 8, 5), (8, 11, 8, 15), (1, 8, 5, 8), (11, 8, 15, 8)),
                 "moba": ((8, 1.5, 14, 3.5), (14, 3.5, 14, 8), (8, 1.5, 2, 3.5), (2, 3.5, 2, 8), (8, 5, 8, 11)),
                 "code": ((5, 4, 1, 8), (1, 8, 5, 12), (11, 4, 15, 8), (15, 8, 11, 12), (9.4, 3, 6.6, 13))}[self.kind]
        for x1, y1, x2, y2 in lines:
            q.moveTo(x1, y1)
            q.lineTo(x2, y2)
        if self.kind == "fps":
            q.addEllipse(QRectF(3, 3, 10, 10))
        elif self.kind == "moba":
            q.moveTo(2, 8)
            q.cubicTo(2, 11.5, 5, 13.5, 8, 14.8)
            q.cubicTo(11, 13.5, 14, 11.5, 14, 8)
        p.drawPath(q)
        p.restore()


SCENE_KINDS = (  # 读不到程序图标时用：程序名里有这些字 → 图形
    (("cs2", "valorant", "apex", "cod", "overwatch", "r5apex"), SceneGlyph("fps")),
    (("league", "dota", "starcraft", "aoe"), SceneGlyph("moba")),
    (("photoshop", "illustrator", "blender", "figma", "3dsmax", "maya"), FIF.PALETTE),
    (("code", "devenv", "idea", "pycharm", "word", "excel"), SceneGlyph("code")),
    (("potplayer", "vlc", "mpv", "bilibili", "netflix"), FIF.PLAY))


def scene_glyph(procs: list[str]):
    for n in procs:  # 按程序顺序，第一个认得的说了算；程序名开头要对上（code 不能配成 cod）
        stem = n.lower().removesuffix(".exe")
        for words, icon in SCENE_KINDS:
            if any(stem == w or (len(w) > 3 and stem.startswith(w)) for w in words):
                return icon
    return FIF.APPLICATION


def scene_icon(procs: list[str], rate: int | None, glyph=None) -> QIcon:
    """场景列表用：本场景前两个程序的图标叠放；没有程序（默认场景）时画一个主页图标。
    读不到程序图标时按用途给一个图形。"""
    w, h, s = 44, 28, 24
    pm = QPixmap(w * 2, h * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    icons = [APP_ICONS.icon(n) for n in procs if APP_ICONS] if procs else []
    icons = [i for i in icons if i is not None][:2]
    if not icons:
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("sel"))
        p.drawRoundedRect(QRectF(2, 2, s, s), 5, 5)
        (glyph or (FIF.HOME if not procs else scene_glyph(procs))).render(p, QRectF(7, 7, 14, 14).toRect())
    for k, ic in enumerate(reversed(icons)):
        x = 2 + (len(icons) - 1 - k) * 14
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("card"))
        p.drawRoundedRect(QRectF(x - 1.5, 0.5, s + 3, s + 3), 6, 6)
        ic.paint(p, QRectF(x, 2, s, s).toRect())
    p.end()
    return QIcon(pm)


def scene_tags(eff: dict, kb_names: list[str], rk_names: list[str]) -> list[str]:
    """场景列表里的小标签：轮询率、两把键盘的配置、降噪。只放区分场景最有用的几项。"""
    out = []
    if eff.get("polling_rate"):
        out.append(f"{eff['polling_rate']} Hz")
    if isinstance(eff.get("dpi"), int):
        out.append(f"{eff['dpi']} DPI")
    for prefix, key, names in (("八宝", "keyboard_profile", kb_names), ("Rakka", "rakka_profile", rk_names)):
        n = eff.get(key)
        if isinstance(n, int):
            name = names[n - 1] if 1 <= n <= len(names) and names[n - 1] else f"配置 {n}"
            out.append(f"{prefix} {name}")
    n = eff.get("pad_profile")
    if isinstance(n, int):
        name = PAD_NAMES[n - 1] if 1 <= n <= len(PAD_NAMES) and PAD_NAMES[n - 1] else f"配置 {n}"
        out.append(f"手柄 {name}")
    if eff.get("noise_mode") in NOISE_NAMES:
        out.append("降噪 " + NOISE_NAMES[eff["noise_mode"]])
    if eff.get("ime_mode") in IME_NAMES:
        out.append(IME_NAMES[eff["ime_mode"]])
    return out


def proc_summary(procs: list[str], regex: str) -> str:
    names = [n[:-4] if n.lower().endswith(".exe") else n for n in procs]
    txt = "、".join(names[:2]) + (f" 等 {len(names)} 个" if len(names) > 2 else "")
    if regex:
        txt += (" · " if txt else "") + "按窗口标题"
    return txt or "还没有添加程序"


def _make_scene_delegate():
    class _SceneItemDelegate(ListItemDelegate):
        """场景列表一项：程序图标 · 名称 / 程序 / 设置标签。背景、选中条由 ListItemDelegate 画。"""
        ROLE = Qt.UserRole + 7
        ICON_W, PAD, TAG_H, TAG_GAP = 44, 10, 20, 4

        def __init__(self, parent) -> None:
            super().__init__(parent)
            self.compact = False
            self.slide_running = lambda: False  # SelectionSlide 换成它的 Tween.running

        def _drawBackground(self, painter, option, index):
            if self.slide_running() and not self.parent().busy() and index.row() in self.selectedRows:
                return  # 选中块正在滑：由 SelectionSlide 画
            super()._drawBackground(painter, option, index)

        def _drawIndicator(self, painter, option, index):
            if self.slide_running() and not self.parent().busy():
                return
            super()._drawIndicator(painter, option, index)

        def _tag_font(self) -> QFont:
            return tk.font(tk.F_CAPTION, base=self.parent().font())

        def _rows(self, tags: list[str], width: int) -> list[list[tuple[str, int]]]:
            fm = QFontMetricsF(self._tag_font())
            rows: list[list[tuple[str, int]]] = [[]]
            x = 0
            for t in tags:
                w = int(fm.horizontalAdvance(t)) + 12
                if rows[-1] and x + w > width:
                    rows.append([])
                    x = 0
                rows[-1].append((t, w))
                x += w + self.TAG_GAP
            return [r for r in rows if r]

        def _text_w(self) -> int:
            return tk.SCENE_LIST_W - self.ICON_W - self.PAD * 3 - 6

        def sizeHint(self, option, index):
            d = index.data(self.ROLE) or {}
            if self.compact:
                return QSize(tk.SCENE_LIST_W, 60)
            rows = self._rows(d.get("tags", []), self._text_w())
            return QSize(0, 50 + len(rows) * (self.TAG_H + self.TAG_GAP) + 6)

        def paint(self, painter, option, index):
            super().paint(painter, option, index)
            d = index.data(self.ROLE)
            if not d:
                return
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            r = option.rect.adjusted(0, self.margin, 0, -self.margin)
            x0 = r.x() + self.PAD + 4
            if d.get("icon") is not None:
                d["icon"].paint(painter, QRect(x0, r.y() + 12, self.ICON_W, 28))
            tx = x0 + self.ICON_W + self.PAD
            tw = r.right() - tx - self.PAD
            f = tk.font(tk.F_BODY, base=self.parent().font())
            mark = "正在用" if d.get("active") else "已停用" if d.get("disabled") else ""
            nw = tw
            if mark:  # 名字右边一枚小标签：正在用（黄底）/ 已停用（灰底）
                tf = self._tag_font()
                mw = int(QFontMetricsF(tf).horizontalAdvance(mark)) + 12
                mr = QRectF(r.right() - self.PAD - mw, r.y() + 8, mw, self.TAG_H)
                painter.setFont(tf)
                painter.setPen(Qt.NoPen)
                painter.setBrush(tk.color("accent_bg" if d.get("active") else "sel"))
                painter.drawRoundedRect(mr, self.TAG_H / 2, self.TAG_H / 2)
                painter.setPen(tk.color("accent_text" if d.get("active") else "text2"))
                painter.drawText(mr, Qt.AlignCenter, mark)
                nw = max(20, tw - mw - tk.S2)
            painter.setFont(f)
            painter.setPen(tk.color("text2" if d.get("disabled") else "text"))
            painter.drawText(QRect(tx, r.y() + 8, nw, 20), Qt.AlignLeft | Qt.AlignVCenter,
                             QFontMetricsF(f).elidedText(d["name"], Qt.ElideRight, nw))
            cf = tk.font(tk.F_CAPTION, base=self.parent().font())
            painter.setFont(cf)
            painter.setPen(tk.color("text2"))
            painter.drawText(QRect(tx, r.y() + 28, tw, 18), Qt.AlignLeft | Qt.AlignVCenter,
                             QFontMetricsF(cf).elidedText(d["procs"], Qt.ElideRight, tw))
            if not self.compact:
                tf = self._tag_font()
                painter.setFont(tf)
                y = r.y() + 50
                for row in self._rows(d.get("tags", []), max(40, tw)):
                    x = tx
                    for t, w in row:
                        rect = QRectF(x, y, w, self.TAG_H)
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(tk.color("sel"))
                        painter.drawRoundedRect(rect, self.TAG_H / 2, self.TAG_H / 2)
                        painter.setPen(tk.color("text"))
                        painter.drawText(rect, Qt.AlignCenter, t)
                        x += w + self.TAG_GAP
                    y += self.TAG_H + self.TAG_GAP
            painter.restore()

    return _SceneItemDelegate


class RingGauge(QWidget):
    """圆环电量：中间显示百分比，充电时画闪电。接口兼容 ProgressBar 的 setValue / setCustomBarColor。"""

    def __init__(self, size: int = 76, parent=None, text: bool | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.show_text = size >= 64 if text is None else text
        self.value: int | None = None
        self.color = themeColor()
        self.charging = False

    def setRange(self, *a) -> None:
        pass

    def setFixedWidth(self, w) -> None:  # 兼容旧代码对进度条宽度的设置
        pass

    def setValue(self, v) -> None:
        self.value = v
        self.update()

    def setCustomBarColor(self, light, dark=None) -> None:
        self.color = QColor(light)
        self.update()

    def set(self, pct: int | None, charging: bool = False, color: QColor | None = None) -> None:
        self.value, self.charging = pct, charging
        if color is not None:
            self.color = QColor(color)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        pen_w = max(5.0, w * 0.085)
        r = QRectF(pen_w / 2 + 1, pen_w / 2 + 1, w - pen_w - 2, w - pen_w - 2)
        track = tk.color("track")
        p.setPen(QPen(track, pen_w, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 0, 360 * 16)
        if self.value is not None and self.value > 0:
            p.setPen(QPen(self.color, pen_w, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, 90 * 16, -int(360 * 16 * max(0, min(100, self.value)) / 100))
        if not self.show_text:
            if self.charging:
                self._bolt(p, w / 2, w / 2, w * 0.16)
            return
        p.setPen(tk.color("text"))
        f = tk.numeric_font(tk.F_SUBTITLE if w >= 76 else tk.F_BODY, QFont.DemiBold, self.font())
        p.setFont(f)
        txt = "—" if self.value is None else f"{self.value}%"
        p.drawText(self.rect().adjusted(0, -int(w * 0.04) if self.charging else 0, 0, 0), Qt.AlignCenter, txt)
        if self.charging:  # 小闪电
            self._bolt(p, w / 2, w * 0.70, w * 0.09)

    @staticmethod
    def _bolt(p: QPainter, cx: float, cy: float, s: float) -> None:
        bolt = QPainterPath()
        bolt.moveTo(cx + s * 0.2, cy - s)
        bolt.lineTo(cx - s * 0.6, cy + s * 0.15)
        bolt.lineTo(cx - s * 0.05, cy + s * 0.15)
        bolt.lineTo(cx - s * 0.25, cy + s)
        bolt.lineTo(cx + s * 0.6, cy - s * 0.15)
        bolt.lineTo(cx + s * 0.05, cy - s * 0.15)
        bolt.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("ok"))
        p.drawPath(bolt)


class HistoryRow(QWidget):
    """一行一次切换：时间 · 程序图标 · 场景（加重）· 程序名（灰）· 改了什么（小标签）· 轮询率。完整内容在悬停提示里。
    changes：[文字 或 (文字, 种类, 提示)]；旧代码传一整句字符串也行（当成一个标签）。
    点这一行打开那个场景；assign 为真（程序落到了「默认」）时多一个「加到场景」按钮。"""
    clicked = Signal()

    def __init__(self, when, scene, exe, rate_txt, rate, failed, changes=(), parent=None, assign=False,
                 done: dict | None = None, desc_n: int = 0):
        super().__init__(parent)
        self.setFixedHeight(44)
        self.scene_name, self.exe = scene, exe or ""
        # done：这次设上的值（场景字段 → 值）；changes 的前 desc_n 个标签由它描述而来，配置名晚到时 relabel 重写
        self.done, self.desc_n = dict(done or {}), desc_n
        self._hover = False
        self._hv = Tween(self, 0.0, tk.T_FAST)
        self._tint = Tween(self, 0.0, tk.T_SETTLE, QEasingCurve(QEasingCurve.InQuad))  # 新的 / 刚补上的：淡黄底慢慢褪掉
        self._grow = Tween(self, 1.0, tk.T_ENTER, on_step=self._grow_step)               # 新的一行从 0 高长出来
        self.setCursor(Qt.PointingHandCursor)
        if isinstance(changes, str):
            changes = [changes] if changes else []
        items = [c if isinstance(c, tuple) else (c, "neutral") for c in changes]
        self._full = (scene, exe or "—")
        self.setToolTip("\n".join(t for t in (when, exe, f"切换到「{scene}」", "、".join(i[0] for i in items), rate_txt,
                                              "点击打开这个场景") if t))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(tk.S3)
        clock = caption(when[:5], self)
        clock.setFont(tk.numeric_font(tk.F_CAPTION, base=clock.font()))
        clock.setFixedWidth(40)
        lay.addWidget(clock)
        ic = APP_ICONS.icon(exe) if (APP_ICONS and exe and exe.endswith(".exe")) else None
        lay.addWidget(AppIconWidget(ic, 20, self))
        self.target = StrongBodyLabel(scene, self)   # 场景是这一行的主角
        self.title = caption(self._full[1], self)    # 触发它的程序
        for label, stretch in ((self.target, 2), (self.title, 3)):
            label.setMinimumWidth(tk.S1)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            lay.addWidget(label, stretch)
        self.changes = BadgeRow(self)
        self.changes.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)  # 放不下的标签整块藏起，提示里有全部
        self.changes.set(items)
        self.changes.setVisible(True)
        # 「改了什么」一栏和按钮放在同一个格子里：有没有按钮，场景名 / 程序名两栏的位置都对齐
        cell = QWidget(self)
        cell.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        cl = QHBoxLayout(cell)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(tk.S2)
        self.changes.setParent(cell)
        cl.addWidget(self.changes, 1, Qt.AlignVCenter)
        lay.addWidget(cell, 5)
        self.assign_btn = None
        if assign:  # 这个程序还没有场景：一键新建 / 加到已有场景
            self.assign_btn = TransparentPushButton(FIF.ADD, "加到场景", cell)
            self.assign_btn.setToolTip(f"给 {exe} 新建一个场景，或加到已有场景")
            self.assign_btn.installEventFilter(ToolTipFilter(self.assign_btn, 300))
            self.assign_btn.setCursor(Qt.ArrowCursor)
            cl.addWidget(self.assign_btn, 0, Qt.AlignVCenter)
        value = BodyLabel(rate_txt, self)
        if failed:
            value.setTextColor(ERR, ERR)
        else:
            value.setTextColor(tk.rate_color(rate, dark=False), tk.rate_color(rate, dark=True))
        value.setFont(tk.numeric_font(tk.F_BODY, QFont.DemiBold, value.font()))
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setMinimumWidth(value.fontMetrics().horizontalAdvance("8000 → 8000 Hz"))
        lay.addWidget(value)
        self.value, self.items, self._when, self._rate_txt = value, items, when, rate_txt

    def amend(self, fixed: list, still_failed: list, rate_txt: str | None = None, rate: int | None = None) -> None:
        """后来补上了：去掉「N 项失败」，加上「已补上 · …」；还没补上的仍标失败。轮询率补上了就把右边的「设置失败」换成档位。"""
        keep = [i for i in self.items if i[1] != "bad" and not i[0].startswith("已补上")]
        old_fixed = [i for i in self.items if i[0].startswith("已补上")]
        items = keep + old_fixed + [f for f in fixed if f not in old_fixed]
        if still_failed:
            items.append((f"{len(still_failed)} 项失败", "bad",
                          "\n".join(r.get("error") or r["key"] for r in still_failed)))
        self.items = items
        self.changes.set(items)
        self.changes.setVisible(True)
        self.settle()
        self.desc_n = min(self.desc_n, len(keep))
        if rate_txt:
            self._rate_txt = rate_txt
            self.value.setText(rate_txt)
            self.value.setTextColor(tk.rate_color(rate, dark=False), tk.rate_color(rate, dark=True))
        self.setToolTip("\n".join(t for t in (self._when, self.exe, f"切换到「{self.scene_name}」",
                                              "、".join(i[0] for i in items), self._rate_txt, "点击打开这个场景") if t))

    def relabel(self, desc: list) -> bool:
        """配置名后来才读到：把前面由 done 描述来的标签换成带名字的（不亮底，只是补全）。"""
        desc = [c if isinstance(c, tuple) else (c, "neutral") for c in desc]
        if desc == self.items[:self.desc_n]:
            return False
        self.items = desc + self.items[self.desc_n:]
        self.desc_n = len(desc)
        self.changes.set(self.items)
        self.setToolTip("\n".join(t for t in (self._when, self.exe, f"切换到「{self.scene_name}」",
                                              "、".join(i[0] for i in self.items), self._rate_txt, "点击打开这个场景") if t))
        return True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "title"):
            return
        self.layout().activate()
        for label, text in zip((self.target, self.title), self._full):
            label.setText(label.fontMetrics().elidedText(text, Qt.ElideRight, max(tk.S1, label.width())))

    def settle(self) -> None:
        """淡黄底亮一下再褪掉：这一行刚来 / 刚改过。"""
        self._tint.to(0.0, start=1.0)

    def grow_in(self) -> None:
        self._grow.to(1.0, start=0.0)
        self.settle()

    def _grow_step(self) -> None:
        self.setFixedHeight(max(1, round(44 * self._grow.value)))

    def enterEvent(self, e) -> None:
        self._hover = True
        self._hv.to(1.0, tk.T_FAST)
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self._hv.to(0.0, tk.T_NORMAL)
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def paintEvent(self, e) -> None:
        hv, tint = self._hv.value, self._tint.value
        if hv <= 0 and tint <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r = QRectF(self.rect()).adjusted(0, 3, 0, -3)
        if tint > 0:
            p.setOpacity(tint)
            p.setBrush(tk.color("accent_bg"))
            p.drawRoundedRect(r, tk.R_CONTROL, tk.R_CONTROL)
        if hv > 0:  # 悬停底色：看得出这一行能点
            p.setOpacity(hv)
            p.setBrush(tk.color("hover"))
            p.drawRoundedRect(r, tk.R_CONTROL, tk.R_CONTROL)


class HistoryList(QFrame):
    """最近切换：一张卡片里逐行列出，带程序图标；最新的在最上面。
    窗口按记满 MAX 行留了高度；卡片在有空间时伸展到 MAX 行（最大高度），还没用到的行画成很淡的分隔线，
    底下不会空出一大片。空间不够时先让出这部分——理想高度只按已有的行算，所以不会因此出滚动条。"""
    MAX = 8
    ROW_H = 44  # HistoryRow 的固定高度
    opened = Signal(str)            # 点了一行：场景名
    assign = Signal(str, object)    # 点了「加到场景」：(进程名, 按钮)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 4, 0, 4)
        self.lay.setSpacing(0)
        self.empty = caption("还没有切换记录 · 换前台程序时记在这里", self)
        self.empty.setContentsMargins(10, 14, 10, 14)
        self.empty.setMinimumWidth(tk.S1)
        self.empty.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # 窄窗口时截断，不撑宽卡片
        self.lay.addWidget(self.empty)
        self.lay.addStretch()  # 行从上往下排，下面是留给以后的位置
        self.rows: list[QWidget] = []
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self._fit_empty()

    def _fit_empty(self) -> None:
        """没有记录：只留「还没有切换记录」一行，不占记满 8 行的位置；有了第一条再伸展。"""
        if self.rows:
            self.setMaximumHeight(self.full_height())
        else:
            m = self.lay.contentsMargins()
            self.setMaximumHeight(self.empty.sizeHint().height() + m.top() + m.bottom())

    def full_height(self) -> int:
        m = self.lay.contentsMargins()
        return self.MAX * self.ROW_H + m.top() + m.bottom()

    def add(self, when: str, scene: str, exe: str, rate_txt: str, rate: int | None, failed: bool,
            changes=(), assign: bool = False, done: dict | None = None, desc_n: int = 0) -> None:
        self.empty.hide()
        first = not self.rows
        row = HistoryRow(when, scene, exe, rate_txt, rate, failed, changes, self, assign=assign, done=done, desc_n=desc_n)
        row.clicked.connect(lambda n=scene: self.opened.emit(n))
        if row.assign_btn is not None:
            row.assign_btn.clicked.connect(lambda checked=False, r=row: self.assign.emit(r.exe, r.assign_btn))
        self.lay.insertWidget(0, row)
        self.rows.insert(0, row)
        while len(self.rows) > self.MAX:
            discard(self.rows.pop())
        if len(self.rows) > 1:  # 不是第一条：新行从顶上长出来、其他行往下让，淡黄底褪掉
            row.grow_in()
        if first:
            self._fit_empty()
            win = self.window()
            if hasattr(win, "_refit_if_needed"):  # 窗口补上预留的高度
                QTimer.singleShot(0, win._refit_if_needed)
        self.update()

    def mark_assigned(self, exe: str) -> None:
        """这个程序已经有场景了：收起各行的「加到场景」按钮。"""
        for r in self.rows:
            if r.assign_btn is not None and r.exe.lower() == exe.lower():
                r.assign_btn.hide()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        paint_rule(p, QRectF(self.rect()).adjusted(10, 0, -10, 0))
        p.setPen(QPen(tk.color("full_line"), 1))
        for r in self.rows[:-1]:  # 行之间的分隔线
            y = r.geometry().bottom() + 1
            p.drawLine(QPoint(10, y), QPoint(self.width() - 10, y))
        if not self.rows:
            return
        # 还没用到的行：很淡的分隔线（看得出是留给以后的位置，又不抢眼）
        p.setPen(QPen(QColor(255, 255, 255, 10) if isDarkTheme() else QColor(0, 0, 0, 13), 1))
        m = self.lay.contentsMargins()
        for k in range(max(1, len(self.rows)), self.MAX):
            y = m.top() + k * self.ROW_H
            if y >= self.height() - m.bottom():
                break
            p.drawLine(QPoint(10, y), QPoint(self.width() - 10, y))


class StateDot(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(8, 8)
        self.c = QColor("#8a8a8a")

    def set(self, c: QColor) -> None:
        self.c = QColor(c)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self.c)
        p.drawEllipse(QRectF(0, 0, 8, 8))


class VLine(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedWidth(1)

    def paintEvent(self, e) -> None:
        QPainter(self).fillRect(self.rect().adjusted(0, 6, 0, -6), tk.color("stroke"))


PAD_NAMES: list[str] = []  # 飞智手柄的板载配置名（手柄详情读到时更新），场景标签 / 描述用


def _profile_text(prefix: str, n, names: list[str]) -> str:
    name = names[n - 1] if isinstance(n, int) and 1 <= n <= len(names) else ""
    return f"{prefix} · 配置 {n}" + (f" {name}" if name else "")


def mic_setting_bits(st: dict) -> list[str]:
    """场景里的麦克风设置 → 短句（按重要程度排）。"""
    out = []
    if st.get("mic_auto_level") is True:
        out.append("自动电平")
    elif "mic_gain" in st:
        out.append(f"增益 {st['mic_gain']:g} dB")
    if "mic_denoiser" in st:
        out.append("降噪" + ("开" if st["mic_denoiser"] else "关"))
    manual = st.get("mic_auto_level") is not True  # 自动电平时压缩器 / 限幅器不起作用，不写也不提
    if manual and "mic_compressor" in st:
        out.append("压缩" + {"off": "关", "light": "轻", "medium": "中", "heavy": "重"}.get(st["mic_compressor"], ""))
    if manual and "mic_limiter" in st:
        out.append("限幅" + ("开" if st["mic_limiter"] else "关"))
    if "mic_high_pass" in st:
        out.append("低切" + ("关" if st["mic_high_pass"] == 0 else f" {st['mic_high_pass']} Hz"))
    if "mic_monitor_mix" in st:
        out.append(f"监听 {st['mic_monitor_mix']}%")
    if "mic_playback" in st:
        out.append(f"电脑声音 {st['mic_playback']}%")
    if "mic_popper" in st:
        out.append("防喷" + ("开" if st["mic_popper"] else "关"))
    if "mic_tone" in st:
        out.append("音色 " + tone_text(st["mic_tone"]))
    if "mic_reverb_output" in st or "mic_reverb_monitor" in st:
        where = reverb_where_text(st.get("mic_reverb_output"), st.get("mic_reverb_monitor"))
        if where == "关":
            out.append("混响关")
        else:
            out.append(f"混响 {REVERB_TYPE_NAMES.get(st.get('mic_reverb_type'), '')} "
                       f"{st.get('mic_reverb_intensity', '')}（{where}）".replace("  ", " "))
    return out


MIC_ROWS = (("mic_gain", "mic_auto_level"), ("mic_monitor_mix",), ("mic_playback",), ("mic_denoiser",),
            ("mic_compressor",), ("mic_limiter",), ("mic_high_pass",), ("mic_popper",), ("mic_tone",),
            ("mic_reverb_output", "mic_reverb_monitor"), ("mic_reverb_type", "mic_reverb_intensity"))


def mic_rows_set(st: dict) -> int:
    """设置了几项（按界面上的行算：增益 + 自动电平算一项，混响输出 + 监听算一项）。"""
    return sum(any(k in st for k in row) for row in MIC_ROWS)


DPI_TIP = ("只改鼠标当前档的数值，不切档；离开场景 / 暂停 / 退出时写回。\n"
           "Pulsar 和龙鳞一起改，各取最接近的可设值；没插的跳过。")


def describe_settings(st: dict, kb_names: list[str], rk_names: list[str], *,
                      with_rate: bool = True, with_pointer: bool = True) -> list[str]:
    """把场景的目标设置写成一组短句（概览「本场景改了」和切换记录共用）。"""
    out = []
    if with_rate and "polling_rate" in st:
        out.append(f"轮询率 {st['polling_rate']} Hz")
    if isinstance(st.get("dpi"), int):
        out.append(f"DPI {st['dpi']}")
    if "key_repeat_delay" in st or "key_repeat_speed" in st:
        out.append("按键重复")
    if st.get("block_win_key"):
        out.append("屏蔽 Win 键")
    if "keyboard_profile" in st:
        out.append(_profile_text("八宝", st["keyboard_profile"], kb_names))
    if "rakka_profile" in st:
        out.append(_profile_text("Rakka", st["rakka_profile"], rk_names))
    if "pad_profile" in st:
        out.append(_profile_text("手柄", st["pad_profile"], PAD_NAMES))
    if "noise_mode" in st:
        out.append("降噪 " + NOISE_NAMES.get(st["noise_mode"], str(st["noise_mode"])))
    if "ime_mode" in st:
        out.append("输入法 " + IME_NAMES.get(st["ime_mode"], str(st["ime_mode"])))
    mic = mic_setting_bits(st)
    if mic:
        out.append("麦克风 " + ("、".join(mic) if len(mic) <= 2 else "、".join(mic[:2]) + f" 等 {len(mic)} 项"))
    if st.get("sonar_auto_match"):
        out.append("Sonar 自动匹配游戏")
    elif st.get("sonar_configs") or st.get("sonar_by_process"):
        out.append("Sonar 配置")
    # Windows 指针设置优先级最低：排最后，概览 / 切换记录里不显示
    if not with_pointer:
        return out
    if "mouse_speed" in st:
        out.append(f"指针速度 {st['mouse_speed']}")
    if "enhance_pointer_precision" in st:
        out.append("指针精确度 " + ("开" if st["enhance_pointer_precision"] else "关"))
    return out


class StatusCard(QFrame):
    """概览标题下面的一行「现在是什么状态」：轮询率、降噪、键盘配置、输入法……（不写从什么改成什么）。
    场景名是页面的大标题、为什么是它写在第二行、「切换方式」在第二行右边——都由 HomePage 放到标题区。
    scene 不显示，只记现在的场景名；rate 是第一格的值。"""
    MIN_COL = 168   # 一格至少这么宽，放不下换行

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.state_row = BadgeRow(self)
        self.state_row.setMinimumHeight(20)
        self.dot = StateDot(self)
        self.state = caption("", self)
        self.app_icon = AppIconWidget(None, 20, self)
        self.scene = SwapLabel("—", self)
        self.reason = caption("", self)
        self.mode = ComboBox(self)
        self.mode.setMinimumWidth(170)
        self.mode.setToolTip("切换方式")
        self.mode.setAccessibleName("切换方式")
        self.ladder = RateLadder(self)  # 旧接口：不再显示
        for w in (self.dot, self.state, self.scene, self.ladder):
            w.hide()
        self.now_grid = QGridLayout(self)
        self.now_grid.setContentsMargins(0, 14, 0, 6)
        self.now_grid.setHorizontalSpacing(tk.S6)
        self.now_grid.setVerticalSpacing(2)
        self.rate = SwapLabel("—", self)
        self.rate.setFont(wall_font(tk.F_SUBTITLE, self.font(), True))
        self._cells: list[tuple] = []
        self._cols = 0
        self._flash = Tween(self, 0.0, tk.T_SETTLE, QEasingCurve(QEasingCurve.InQuad))  # 切了场景：这一行亮一下再褪掉
        self.set_now([])

    def flash(self) -> None:
        self._flash.to(0.0, start=1.0)

    def set_now(self, items: list[tuple]) -> None:
        """items = [(说明, 值, 提示)]；第一格固定是鼠标轮询率（值是 self.rate）。"""
        if self._cells and list(items) == getattr(self, "_now_items", None):
            return
        before = {c[0]: c[1] for c in getattr(self, "_now_items", []) if isinstance(c[1], str)}
        self._now_items = list(items)
        for lbl, val in self._cells:
            discard(lbl)
            if val is not self.rate:
                discard(val)
        self._cells = []
        for cap_text, value, tip in [("鼠标轮询率", self.rate, "")] + list(items):
            cap = caption(cap_text, self)
            if isinstance(value, str):
                v = SwapLabel(value, self)  # 这一格的值变了：从旧值换过来
                v.setFont(wall_font(tk.F_SUBTITLE, self.font(), True))
                v.swap_from(before.get(cap_text, ""))
            else:
                v = value
            if tip:
                v.setToolTip(tip)
            self._cells.append((cap, v))
            cap.show()
            v.show()
        self._cols = 0
        self._arrange()
        self.updateGeometry()

    def _arrange(self) -> None:
        n = len(self._cells)
        fit = max(2, min(n, (self.width() + tk.S6) // (self.MIN_COL + tk.S6)))
        cols = -(-n // -(-n // fit))
        if cols == self._cols:
            return
        self._cols = cols
        while self.now_grid.count():
            self.now_grid.takeAt(0)
        for i, (cap, v) in enumerate(self._cells):
            r, c = divmod(i, cols)
            self.now_grid.addWidget(v, r * 3, c)
            self.now_grid.addWidget(cap, r * 3 + 1, c)
        for r in range(1, 12, 3):
            self.now_grid.setRowMinimumHeight(r + 1, 8 if r < 3 * (-(-n // cols) - 1) else 0)
        for c in range(8):
            self.now_grid.setColumnStretch(c, 1 if c < cols else 0)

    def minimumSizeHint(self) -> QSize:
        return QSize(2 * self.MIN_COL + tk.S6, super().minimumSizeHint().height())

    def resizeEvent(self, e) -> None:
        self._arrange()
        super().resizeEvent(e)

    def set_rate_mark(self, rate: int | None) -> None:
        pass  # 档位刻度不再显示（旧接口）

    def set_chips(self, items: list[str]) -> None:
        self._chips = list(items)  # 旧接口：概览改显示「现在的状态」，这里只记下

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        paint_rule(p, QRectF(self.rect()))
        if self._flash.value > 0:  # 刚切了场景：细线变成品牌黄，1 秒褪回去
            p.setOpacity(self._flash.value)
            p.fillRect(QRectF(0, 0, self.width(), 2), QColor(tk.BRAND))


def section(text: str, parent) -> StrongBodyLabel:
    lbl = StrongBodyLabel(text, parent)
    lbl.setContentsMargins(0, tk.SECTION_GAP - 14, 0, 0)
    return lbl


class TileGrid(QWidget):
    """设备瓦片网格（概览和「设备」页共用）。"""
    opened = Signal(str)

    MIN_W = 200

    def __init__(self, cols: int = 4, parent=None, show: bool = False) -> None:
        super().__init__(parent)
        self.tile_cls = ShowTile if show else DeviceTile  # show：概览的展台卡片
        if show:
            self.MIN_W = 150
        self.max_cols = cols
        self.cols = cols
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(tk.S2)
        self.grid.setAlignment(Qt.AlignTop)
        from PySide6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)  # 高度按内容，不被拉伸
        self.tiles: dict[str, DeviceTile] = {}
        self.specs: list[dict] = []

    def _fit_cols(self) -> int:
        n = max(1, len(self.specs))
        fit = max(1, min(n, self.max_cols, (self.width() + tk.S2) // (self.MIN_W + tk.S2)))
        rows = -(-n // fit)
        return -(-n // rows)  # 几行平均分：7 台排 4 + 3，不排 6 + 1 留一张孤零零的

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.specs and self._fit_cols() != self.cols:
            self.set_specs(self.specs)

    def set_specs(self, specs: list[dict]) -> None:
        self.specs = specs
        self.cols = self._fit_cols()
        keys = [s["key"] for s in specs]
        for k in [k for k in self.tiles if k not in keys]:
            discard(self.tiles.pop(k))
        while self.grid.count():
            self.grid.takeAt(0)
        for i, s in enumerate(specs):
            t = self.tiles.get(s["key"])
            if t is None:
                t = self.tile_cls(s["kind"], s["stem"], self)
                t.clicked.connect(lambda k=s["key"]: self.opened.emit(k))
                self.tiles[s["key"]] = t
            elif t.art is not None:
                t.art.set_stem(s["kind"], s["stem"])
            t.set_spec(s)
            self.grid.addWidget(t, i // self.cols, i % self.cols)
        for c in range(self.max_cols):
            self.grid.setColumnStretch(c, 1 if c < self.cols else 0)


class DeviceStrip(QWidget):
    """设备页上面的一排设备，和场景页的竖条同一套：灰底一块一台，选中的是面板色、往下和面板连成一体，换设备时滑过去。
    接口和 TileGrid 一样（tiles / set_specs / opened）。总是占满一行：宽了平分，窄了没选中的只留产品图。"""
    opened = Signal(str)
    TILE_H, GAP = 56, 6

    def __init__(self, cols: int = 0, parent=None) -> None:
        super().__init__(parent)
        self.tiles: dict[str, DeviceTile] = {}
        self.specs: list[dict] = []
        self._from: QRectF | None = None
        self._tw = Tween(self, 1.0, tk.T_PAGE)  # 换设备：选中块从旧的一块滑到新的一块

    def sel_rect(self) -> QRectF | None:
        t = next((t for t in self.tiles.values() if t.selected and t.isVisible()), None)
        return QRectF(t.geometry()) if t is not None else None

    def slide_from(self, rect: QRectF | None) -> None:
        if rect is None or rect == self.sel_rect():
            return
        self._from = QRectF(rect)
        self._tw.to(1.0, start=0.0)

    def set_specs(self, specs: list[dict]) -> None:
        self.specs = specs
        keys = [s["key"] for s in specs]
        for k in [k for k in self.tiles if k not in keys]:
            discard(self.tiles.pop(k))
        for s in specs:
            t = self.tiles.get(s["key"])
            if t is None:
                t = DeviceTile(s["kind"], s["stem"], self, compact=True)
                t.clicked.connect(lambda k=s["key"]: self.opened.emit(k))
                self.tiles[s["key"]] = t
                t.show()
            elif t.art is not None:
                t.art.set_stem(s["kind"], s["stem"])
            t.set_spec(s)
        self.tiles = {k: self.tiles[k] for k in keys}
        self._place()

    def _place(self) -> None:
        tiles = list(self.tiles.values())
        if not tiles:
            return
        room = self.width() - self.GAP * (len(tiles) - 1)
        need = [t.nat_w for t in tiles]
        brief = sum(need) > room  # 放不下：没选中的只留图
        if brief:
            need = [t.nat_w if t.selected else 44 for t in tiles]
        extra = (room - sum(need)) / len(tiles)
        x = 0.0
        for t, w in zip(tiles, need):
            a, x = x, x + w + extra + self.GAP
            t.setGeometry(round(a), 0, round(x - self.GAP) - round(a), self.TILE_H)
            t.set_brief(brief and not t.selected)
        self.update()

    def resizeEvent(self, e) -> None:
        self._place()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("strip_2"))
        to = self.sel_rect()
        moving = self._from is not None and self._tw.value < 1
        for t in self.tiles.values():
            if not t.selected or moving:
                p.drawRoundedRect(QRectF(t.geometry()), tk.R_WALL, tk.R_WALL)
        if to is None:
            return
        r = lerp_rect(self._from, to, self._tw.value) if moving else to
        p.setBrush(tk.color("full_panel"))
        p.drawRoundedRect(r, tk.R_WALL, tk.R_WALL)
        p.drawRect(QRectF(r.x(), r.y() + tk.R_WALL, r.width(), self.height() - tk.R_WALL))


class CrumbLink(TitleLabel):
    """面包屑里的上一级：灰色，悬停变深，点击返回。"""
    clicked = Signal()

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setCursor(Qt.PointingHandCursor)
        self._dim(True)

    def _dim(self, on: bool) -> None:
        a = 140 if on else 230
        self.setTextColor(QColor(0, 0, 0, a), QColor(255, 255, 255, a + 10 if on else 255))

    def enterEvent(self, e) -> None:
        self._dim(False)

    def leaveEvent(self, e) -> None:
        self._dim(True)

    def mouseReleaseEvent(self, e) -> None:
        if self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


OTHER_ICONS = {"mouse": MouseGlyph, "keyboard": FIF.TILES, "audio": FIF.HEADPHONE, "gamepad": FIF.GAME, "other": FIF.IOT}
STATUS_BADGES = {
    "partial": ("部分支持", "ok", "能读这台设备的状态；真机验证过的设置（比如鼠标轮询率）会跟着场景切换"),
    "readonly": ("只读", "accent", "已认出这台设备，能读电量 / 轮询率；按场景切换要等真机验证后开放"),
    "unsupported": ("未支持", "neutral", "认出了品牌，还没有驱动；复制诊断信息发给开发者可以帮助适配"),
    "experimental": ("实验性写入", "warn", "已打开「实验性写入」：场景里的鼠标轮询率也会写到这台设备（照公开资料写的命令，"
                                         "没有真机验证）。写后读回核对，退出 / 暂停时恢复成原来的轮询率"),
}


def experimental_writable(g: dict) -> bool:
    import drivers
    drv = drivers.driver_by_id(g.get("driver", ""))
    return bool(drv and drv.can_write("polling_rate") and not isinstance(drv, drivers.NativeDriver)
                and not drv.verified("polling_rate", g))  # 真机验证过的型号算「部分支持」，不算实验性


def describe_reading(g: dict) -> str:
    """只读驱动读到的状态 → 一行短句。"""
    import drivers
    return drivers.reading_text(g.get("details"))


class OtherDevicesCard(QWidget):
    """「其他外设」：本程序还不能切换的设备 —— 认出品牌，有只读驱动的显示电量 / 轮询率。"""

    def __init__(self, ctl: Controller, parent=None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.info: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(tk.S2)
        head = QHBoxLayout()
        head.setSpacing(tk.S2)
        self.title = SubtitleLabel("其他外设", self)
        self.summary = BadgeRow(self)
        self.refresh_btn = TransparentToolButton(FIF.SYNC, self)
        self.refresh_btn.setToolTip("重新扫描")
        self.refresh_btn.installEventFilter(ToolTipFilter(self.refresh_btn))
        self.refresh_btn.clicked.connect(ctl.scan_devices)
        self.copy_btn = PushButton(FIF.COPY, "复制诊断信息", self)
        self.copy_btn.setToolTip("设备的 VID / PID 和接口信息（不含序列号），发给开发者用来适配新设备")
        self.copy_btn.installEventFilter(ToolTipFilter(self.copy_btn))
        self.copy_btn.clicked.connect(self._copy)
        head.addWidget(self.title)
        head.addWidget(self.summary, 1, Qt.AlignVCenter)
        head.addWidget(self.refresh_btn)
        head.addWidget(self.copy_btn)
        lay.addLayout(head)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(tk.S1)
        lay.addLayout(self.rows_box)
        self.foot = caption("", self)
        self.foot.setWordWrap(True)
        lay.addWidget(self.foot)
        self.rows: list[QWidget] = []
        ctl.other_devices.connect(self.on_info)

    def peripherals(self) -> list[dict]:
        """「其他外设」列表：不含已支持的设备，也不含有自己瓦片的 Shure MV7+、手柄。"""
        return [g for g in self.info.get("groups", []) if g["status"] != "supported"
                and g["category"] not in ("other", "gamepad") and g.get("driver") != "shure_mv7"]

    def on_info(self, info: dict) -> None:
        self.info = info
        for r in self.rows:
            discard(r)
        self.rows = []
        if "error" in info:
            self.summary.set([("扫描失败", "bad", info["error"])])
            self.foot.setText("")
            return
        groups = info.get("groups", [])
        shown = self.peripherals()
        n_pa = sum(g["status"] == "partial" for g in shown)
        n_ro = sum(g["status"] == "readonly" for g in shown)
        n_un = len(shown) - n_ro - n_pa
        n_ex = sum(experimental_writable(g) for g in shown)
        n_ro -= n_ex
        self.summary.set([(f"{n_pa} 台部分支持", "ok", STATUS_BADGES["partial"][2]) if n_pa else None,
                          (f"{n_ex} 台实验性写入", "warn", STATUS_BADGES["experimental"][2]) if n_ex else None,
                          (f"{n_ro} 台只读", "accent", STATUS_BADGES["readonly"][2]) if n_ro else None,
                          (f"{n_un} 台未支持", "neutral", STATUS_BADGES["unsupported"][2]) if n_un else None])
        for g in shown:
            sub = f"{g['brand']} · VID {g['vid']:04X} · PID {g['pid']:04X}"
            reading = describe_reading(g) if g["status"] in ("partial", "readonly") else ""
            name = g.get("product") or "（无产品名）"
            if g["brand"] and not name.lower().startswith(g["brand"].split()[-1].lower()):
                name = f"{g['brand'].split()[0]} {name}"
            st = "experimental" if experimental_writable(g) else g["status"]
            badge = Badge(*STATUS_BADGES[st][:2])
            icon = FIF.MICROPHONE if g.get("driver") == "shure_mv7" else OTHER_ICONS[g["category"]]
            right: QWidget = badge
            if g["status"] in ("unsupported", "readonly", "partial"):  # 参与适配：徽章 + 按钮
                right = QWidget(self)
                rl = QHBoxLayout(right)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(tk.S3)
                rl.addWidget(badge, 0, Qt.AlignVCenter)
                adapt = PushButton("参与适配…", right)
                adapt.setToolTip("整理这台设备的信息、录下官方驱动的命令，导出报告发给开发者，帮助适配"
                                 if g["status"] == "unsupported" else
                                 "已经能读这台设备：在你的设备上测一次还没验证的写入命令，通过了就能按场景切换")
                adapt.installEventFilter(ToolTipFilter(adapt))
                adapt.clicked.connect(lambda _=False, g=g: self.open_adapt(g))
                rl.addWidget(adapt, 0, Qt.AlignVCenter)
                right.adapt_btn = adapt
            row = setting_card(icon, name, reading or sub, right, self)
            row.adapt_btn = getattr(right, "adapt_btn", None)
            self._row_image(row, g)
            badge.set(*STATUS_BADGES[st][:2], tip=STATUS_BADGES[st][2])
            note = {"partial": "部分设置可按场景切换", "readonly": "未经真机验证，只读"}.get(g["status"], "")
            row.setToolTip(sub + (f"\n驱动：{g['driver_label']}（{note}）" if g.get("driver_label") else ""))
            row.installEventFilter(ToolTipFilter(row, 300))
            self.rows_box.addWidget(row)
            self.rows.append(row)
        if not shown:
            empty = setting_card(FIF.INFO, "没有发现其他外设", "插上后自动出现在这里",
                                 QWidget(self), self)
            self.rows_box.addWidget(empty)
            self.rows.append(empty)
        hidden = sum(g["category"] == "other" and g["status"] != "supported" for g in groups)
        plain_rows(self)
        self.foot.setText(f"另有 {hidden} 个非外设 HID 设备（灯控、主板等），见诊断信息" if hidden else "")
        self.foot.setVisible(bool(hidden))

    ROW_ART = {"mouse": "mouse", "keyboard": "keyboard", "audio": "headset"}

    @classmethod
    def _row_image(cls, row: SettingCard, g: dict) -> None:
        """有官网产品图（或用户放的图）就用小图代替行首图标；标题位置和只有图标的行对齐（8 + 32 + 8 = 16 + 16 + 16）。"""
        stem = other_image_stem(g)
        if stem is None:
            return
        art = DeviceArt(cls.ROW_ART.get(g["category"], "keyboard"), row, stem, w=24, h=36, stage=False)
        if not art.has_image():
            art.deleteLater()
            return
        row.hBoxLayout.replaceWidget(row.iconLabel, art)
        row.iconLabel.hide()
        row.hBoxLayout.setContentsMargins(16, 0, 0, 0)  # 图 24 + 间距 8 = 图标 16 + 间距 16：标题对齐
        gap = row.hBoxLayout.itemAt(1)
        if gap is not None and gap.spacerItem() is not None:
            gap.spacerItem().changeSize(8, 0)
            row.hBoxLayout.invalidate()
        row.art = art

    def refresh_images(self) -> None:
        """自动下好了一张图：按现有读数重建列表，行首换成产品图。"""
        if self.info:
            self.on_info(self.info)

    def open_adapt(self, g: dict) -> None:
        AdaptDialog(g, self.window(), demo=bool(self.info.get("demo"))).exec()

    def _copy(self) -> None:
        groups = self.info.get("groups", [])
        if self.info.get("demo") or not groups or not groups[0].get("collections"):
            lines = [f"[{'只读' if g['status'] == 'readonly' else '未支持'}] {g['brand']} · {g['product']}  "
                     f"VID {g['vid']:04X}  PID {g['pid']:04X}" for g in groups]
            text = "\n".join(lines)
        else:
            import drivers
            text = drivers.diagnostics_text(groups)
        QApplication.clipboard().setText(f"{APP_NAME} {VERSION}  {time.strftime('%Y-%m-%d %H:%M')}\n{text}")
        self.copy_btn.setText("已复制")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("复制诊断信息"))


class AdaptSteps(QWidget):
    """参与适配的三步：① 录设置 — ② 测试 — ③ 发送。current 从 1 开始；skipped 里的步骤画虚线圈、划掉。"""
    NAMES = ("录设置", "测试", "发送")
    DOT, LINE, GAP = 22, 28, 6

    def __init__(self, current: int = 1, parent=None) -> None:
        super().__init__(parent)
        self.setFont(tk.font(tk.F_BODY, base=self.font()))
        fm = QFontMetricsF(tk.font(tk.F_BODY, QFont.DemiBold, base=self.font()))
        self._w = [int(fm.horizontalAdvance(n)) + 2 for n in self.NAMES]
        self.setFixedSize(sum(self._w) + 3 * (self.DOT + self.GAP) + 2 * (self.LINE + 2 * self.GAP), 24)
        self.skipped: set[int] = set()
        self.set_current(current)

    def set_current(self, current: int, done=None, skipped=None) -> None:
        """done：做过的步骤（画勾）；不给时当前之前的都算做过。skipped：不用做的步骤。"""
        self.current = current
        self.done = set(range(1, current)) if done is None else set(done)
        if skipped is not None:
            self.skipped = set(skipped)
        self.setAccessibleName(f"第 {current} 步，共 3 步：" + "、".join(self.NAMES))
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        x = 0.0
        for i, name in enumerate(self.NAMES, 1):
            r = QRectF(x, (h - self.DOT) / 2, self.DOT, self.DOT)
            skip = i in self.skipped and i != self.current
            if skip:
                p.setPen(QPen(tk.color("stroke2"), 1.2, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(r.adjusted(.6, .6, -.6, -.6))
                p.setFont(tk.numeric_font(tk.F_CAPTION, base=self.font()))
                p.setPen(tk.color("text3"))
                p.drawText(r, Qt.AlignCenter, str(i))
            elif i != self.current and i in self.done:  # 做完的：墨黑底黄勾（深色主题下墨黑看不见，用 text 色底）
                p.setPen(Qt.NoPen)
                p.setBrush(tk.color("text") if isDarkTheme() else QColor(tk.INK))
                p.drawEllipse(r)
                p.setPen(QPen(QColor(tk.INK) if isDarkTheme() else QColor(tk.BRAND), 1.8, Qt.SolidLine,
                              Qt.RoundCap, Qt.RoundJoin))
                c = r.center()
                p.drawPolyline([QPointF(c.x() - 4.5, c.y() + .5), QPointF(c.x() - 1.5, c.y() + 3.5),
                                QPointF(c.x() + 4.5, c.y() - 3)])
            elif i == self.current:  # 当前：品牌黄底墨黑字
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(tk.BRAND))
                p.drawEllipse(r)
                p.setFont(tk.numeric_font(tk.F_CAPTION, base=self.font()))
                p.setPen(QColor(tk.INK))
                p.drawText(r, Qt.AlignCenter, str(i))
            else:
                p.setPen(QPen(tk.color("stroke2"), 1.2))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(r.adjusted(.6, .6, -.6, -.6))
                p.setFont(tk.numeric_font(tk.F_CAPTION, base=self.font()))
                p.setPen(tk.color("text3"))
                p.drawText(r, Qt.AlignCenter, str(i))
            x += self.DOT + self.GAP
            f = tk.font(tk.F_BODY, QFont.DemiBold if i == self.current else QFont.Normal, base=self.font())
            f.setStrikeOut(skip)
            p.setFont(f)
            p.setPen(tk.color("text3" if skip else "text" if i == self.current else "text2"))
            p.drawText(QRectF(x, 0, self._w[i - 1], h), Qt.AlignLeft | Qt.AlignVCenter, name)
            x += self._w[i - 1]
            if i < len(self.NAMES):
                x += self.GAP
                done = i < self.current
                p.setPen(QPen((tk.color("text") if isDarkTheme() else QColor(tk.INK)) if done else tk.color("stroke2"), 1))
                p.drawLine(QPointF(x, h / 2), QPointF(x + self.LINE, h / 2))
                x += self.LINE + self.GAP


class AdaptDropZone(QFrame):
    """虚线框：把录制文件拖进来，或点「选择文件…」。"""
    dropped = Signal(str)

    def __init__(self, parent=None, title: str = "做完后点网页右下角「结束并下载」，把文件拖到这里",
                 sub: str = "文件名像 presto-capture-20261202-1530.json",
                 pick: tuple[str, str] = ("选择录制文件", "录制文件 (*.json)")) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._hover = False
        self._pick_args = pick
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 12, 10)
        lay.setSpacing(tk.S3)
        icon = IconWidget(FIF.DOWNLOAD, self)
        icon.setFixedSize(20, 20)
        lay.addWidget(icon, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = BodyLabel(title, self)
        self.title.setWordWrap(True)
        self.sub = caption(sub, self)
        self.badges = BadgeRow(self)
        self.badges.hide()
        col.addWidget(self.title)
        col.addWidget(self.sub)
        col.addWidget(self.badges)
        lay.addLayout(col, 1)
        self.pick = PushButton("选择文件…", self)
        self.pick.clicked.connect(self._pick)
        lay.addWidget(self.pick, 0, Qt.AlignVCenter)

    def _pick(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, self._pick_args[0], str(Path.home() / "Downloads"),
                                              self._pick_args[1])
        if path:
            self.dropped.emit(path)

    def dragEnterEvent(self, e) -> None:
        if any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()
            self._hover = True
            self.update()

    def dragLeaveEvent(self, e) -> None:
        self._hover = False
        self.update()

    def dropEvent(self, e) -> None:
        self._hover = False
        self.update()
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            self.dropped.emit(files[0])

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(tk.BRAND) if self._hover else tk.color("stroke2"), 1.5, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(tk.color("accent_bg") if self._hover else Qt.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), tk.R_CARD, tk.R_CARD)


class AdaptChoice(QAbstractButton):
    """选设备类型的大按钮：自画小图 + 名字 + 「N 项 · 约 M 分钟」。选中：品牌黄 2 像素框 + 浅黄底。"""

    def __init__(self, kind: str, name: str, sub: str, parent=None) -> None:
        super().__init__(parent)
        self.kind, self.name, self.sub = kind, name, sub
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(150)
        self.setMinimumWidth(200)
        self.setAccessibleName(f"{name}，{sub}")

    def _glyph(self, p: QPainter, c: QPointF) -> None:
        p.setPen(QPen(tk.color("text"), 2))
        p.setBrush(Qt.NoBrush)
        if self.kind == "mouse":
            p.drawRoundedRect(QRectF(c.x() - 14, c.y() - 22, 28, 44), 14, 14)
            p.drawLine(QPointF(c.x(), c.y() - 22), QPointF(c.x(), c.y() - 8))
        elif self.kind == "keyboard":
            p.drawRoundedRect(QRectF(c.x() - 26, c.y() - 14, 52, 28), 4, 4)
            for k in range(4):
                p.drawLine(QPointF(c.x() - 18 + k * 10, c.y() - 5), QPointF(c.x() - 14 + k * 10, c.y() - 5))
            p.drawLine(QPointF(c.x() - 12, c.y() + 5), QPointF(c.x() + 12, c.y() + 5))
        else:
            path = QPainterPath(QPointF(c.x() - 18, c.y() + 8))
            path.arcTo(QRectF(c.x() - 18, c.y() - 22, 36, 36), 180, -180)
            path.lineTo(c.x() + 18, c.y() + 8)
            p.drawPath(path)
            p.drawRoundedRect(QRectF(c.x() - 21, c.y() + 4, 9, 14), 3, 3)
            p.drawRoundedRect(QRectF(c.x() + 12, c.y() + 4, 9, 14), 3, 3)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(tk.BRAND), 2) if on else QPen(tk.color("stroke2" if self.underMouse() else "stroke"), 1))
        p.setBrush(tk.color("accent_bg") if on else tk.color("card"))
        p.drawRoundedRect(r, tk.R_PANEL, tk.R_PANEL)
        self._glyph(p, QPointF(r.center().x(), r.top() + 46))
        p.setFont(tk.font(tk.F_SUBTITLE, QFont.DemiBold, base=self.font()))
        p.setPen(tk.color("text"))
        p.drawText(QRectF(r.left(), r.top() + 80, r.width(), 26), Qt.AlignCenter, self.name)
        p.setFont(tk.font(tk.F_CAPTION, base=self.font()))
        p.setPen(tk.color("accent_text") if on else tk.color("text2"))
        p.drawText(QRectF(r.left(), r.top() + 108, r.width(), 20), Qt.AlignCenter, self.sub)
        if self.hasFocus() and self.focusPolicy() != Qt.NoFocus and getattr(self, "_kbd", False):
            p.setPen(QPen(tk.color("text"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(3, 3, -3, -3), tk.R_PANEL - 2, tk.R_PANEL - 2)

    def focusInEvent(self, e) -> None:
        self._kbd = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(e)

    def enterEvent(self, e) -> None:
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self.update()
        super().leaveEvent(e)


class AdaptBookmark(QLabel):
    """「Presto 录制」书签：拖到浏览器书签栏（拖出去的是 javascript: 链接）。"""

    def __init__(self, url: str, parent=None) -> None:
        super().__init__("⠿  Presto 录制", parent)
        self.url = url
        self.setCursor(Qt.OpenHandCursor)
        self.setFont(tk.font(tk.F_BODY, base=self.font()))
        self.setStyleSheet(f"QLabel{{background:{tk.INK};color:{tk.BRAND};border-radius:6px;padding:5px 12px}}")
        self.setFixedHeight(30)
        self.setToolTip("拖到浏览器的书签栏（没有书签栏按 Ctrl+Shift+B 打开）")

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()

    def mouseMoveEvent(self, e) -> None:
        if not (e.buttons() & Qt.LeftButton) or getattr(self, "_press", None) is None:
            return
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        from PySide6.QtCore import QMimeData
        from PySide6.QtGui import QDrag
        md = QMimeData()
        md.setUrls([QUrl(self.url, QUrl.TolerantMode)])
        md.setText(self.url)
        md.setData("text/x-moz-url", (self.url + "\nPresto 录制").encode("utf-16-le"))
        md.setData("UniformResourceLocatorW", (self.url + "\0").encode("utf-16-le"))
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.setPixmap(self.grab())
        drag.exec(Qt.CopyAction | Qt.LinkAction)
        self._press = None


class AdaptRow(QWidget):
    """录设置清单的一行：状态圈 · 文字 · 右边小字 / 按钮。当前这一行浅黄底、左边黄条、字大一号。"""

    def __init__(self, a: dict, parent=None) -> None:
        super().__init__(parent)
        self.a = a
        self.state = "todo"   # todo / cur / done / skipped
        lay = QHBoxLayout(self)
        lay.setContentsMargins(36, 0, 10, 0)
        lay.setSpacing(tk.S3)
        self.text = BodyLabel(a["text"], self)
        lay.addWidget(self.text, 1)
        self.note = caption("", self)
        lay.addWidget(self.note)
        self.btn = TransparentPushButton("", self)
        self.btn.hide()
        lay.addWidget(self.btn)
        self.setFixedHeight(38)

    def set_state(self, state: str, note: str = "", btn: str = "") -> None:
        self.state = state
        cur = state == "cur"
        self.setFixedHeight(52 if cur else 38)
        self.text.setFont(tk.font(tk.F_BODY, QFont.DemiBold if cur else QFont.Normal,
                                  base=self.text.font()))
        self.text.setTextColor(tk.color("text" if state in ("cur", "todo") else "text2", dark=False),
                               tk.color("text" if state in ("cur", "todo") else "text2", dark=True))
        self.note.setText(note)
        if cur:
            self.note.setTextColor(tk.color("accent_text", dark=False), tk.color("accent_text", dark=True))
        else:
            self.note.setTextColor(tk.color("text2", dark=False), tk.color("text2", dark=True))
        self.btn.setText(btn)
        self.btn.setVisible(bool(btn))
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        if self.state == "cur":
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("accent_bg"))
            p.drawRoundedRect(r.adjusted(0, 2, 0, -2), 8, 8)
            p.setBrush(QColor(tk.BRAND))
            p.drawRoundedRect(QRectF(0, 2, 3, r.height() - 4), 1.5, 1.5)
        else:
            p.setPen(QPen(tk.color("hair"), 1))
            p.drawLine(QPointF(0, r.bottom() - .5), QPointF(r.right(), r.bottom() - .5))
        c = QPointF(18, r.height() / 2)
        if self.state == "done":
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("ok"))
            p.drawEllipse(c, 9, 9)
            p.setPen(QPen(QColor("#FFFFFF"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(c.x() - 4, c.y()), QPointF(c.x() - 1, c.y() + 3), QPointF(c.x() + 4, c.y() - 3)])
        elif self.state == "skipped":
            p.setPen(QPen(tk.color("text3"), 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(c.x() - 5, c.y()), QPointF(c.x() + 5, c.y()))
        elif self.state == "cur":
            p.setPen(QPen(QColor(tk.BRAND), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, 8, 8)
        else:
            p.setPen(QPen(tk.color("stroke2"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, 8.5, 8.5)


class AdaptStat(QWidget):
    """发送页的一个数：小标题 + 大号细体数字 + 小一号单位。"""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(2)
        lay.addWidget(caption(title, self))
        self.value = QLabel(self)
        self.value.setTextFormat(Qt.RichText)
        lay.addWidget(self.value)

    def set(self, big: str, unit: str = "") -> None:
        f = tk.display_font(tk.F_STAT, base=self.value.font())
        self.value.setFont(f)
        col = tk.color("text").name()
        sub = tk.color("text2").name()
        self.value.setText(f"<span style='color:{col}'>{big}</span>"
                           + (f"<span style='font-size:14px;color:{sub}'>&nbsp;{unit}</span>" if unit else ""))

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("bg"))
        p.drawRoundedRect(QRectF(self.rect()), tk.R_PANEL, tk.R_PANEL)


class AdaptPrivacy(QWidget):
    """发送页的「已脱敏」提示条：盾牌 · 大字 · 小字 · 「查看内容」。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(52, 10, 12, 10)
        lay.setSpacing(tk.S3)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = StrongBodyLabel("已脱敏", self)
        self.sub = caption("序列号、设备路径、用户名、电脑名都已去掉 · 只含设备型号和命令", self)
        for w in (self.title, self.sub):
            w.setTextColor(tk.color("ok_text", dark=False), tk.color("ok_text", dark=True))
            col.addWidget(w)
        lay.addLayout(col, 1)
        self.view_btn = TransparentPushButton("查看内容", self)
        lay.addWidget(self.view_btn, 0, Qt.AlignVCenter)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("ok_bg"))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        ink = tk.color("ok_text")
        p.setPen(QPen(ink, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        cx, cy = 26.0, self.height() / 2
        shield = QPainterPath(QPointF(cx, cy - 11))
        shield.lineTo(cx + 8, cy - 8)
        shield.lineTo(cx + 8, cy - 2)
        shield.cubicTo(cx + 8, cy + 4, cx + 4.5, cy + 8, cx, cy + 10)
        shield.cubicTo(cx - 4.5, cy + 8, cx - 8, cy + 4, cx - 8, cy - 2)
        shield.lineTo(cx - 8, cy - 8)
        shield.closeSubpath()
        p.drawPath(shield)
        p.drawPolyline([QPointF(cx - 4, cy), QPointF(cx - 1, cy + 3), QPointF(cx + 4, cy - 3)])


class ReportPreviewDialog(MessageBoxBase):
    """「查看内容」：要发出去的报告全文（和导出的文件一样，已脱敏）。"""

    def __init__(self, text: str, parent) -> None:
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("报告内容", self))
        self.text = PlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(PlainTextEdit.NoWrap)
        f = QFont("Consolas" if IS_WIN else "monospace")
        f.setPixelSize(12)
        self.text.setFont(f)
        self.text.setMinimumSize(760, 460)
        self.text.setPlainText(text)
        self.viewLayout.addWidget(self.text)
        self.yesButton.setText("关闭")
        self.cancelButton.hide()


class AdaptDialog(MessageBoxBase):
    """参与适配（2026-12-02 简化版）：选设备类型 → ① 录设置 → ② 测试 → ③ 发送。

    - 设备体检（adapt_report）打开就在后台做，不算一步。
    - 录设置：用户在浏览器里打开官方网页驱动，点书签栏「Presto 录制」；录制脚本把命令实时传给本机
      （adapt_capture.LiveServer），Presto 看到新命令、安静 1.5 秒就打勾跳下一项。传不过来时在网页右下角下载文件拖进来。
      只列必做项（场景会切的），其他收进「多做几项（可选）」。
    - 测试：只读设备（内置驱动，如雷蛇）打开就到这一步；开发者发来的签名测试驱动文件也在这里跑。
    - 发送：一键发给开发者（report_send：企业微信，不行再 Telegram），或在 GitHub 提交、导出文件。报告整份脱敏。
    进度和测试结果存在数据目录 adapt 文件夹，关掉再打开能接着做。"""

    class _Bridge(QObject):
        done = Signal(object)
        tested = Signal(object)
        progress = Signal(str)
        sent = Signal(object)  # (编号, 错误短句 | "", 走的哪条路)
        live = Signal(object)  # 录制脚本传来的一批

    BODY_H = 470
    STEP_OF = {"pick": 1, "rec": 1, "test": 2, "send": 3}
    DEMO_COLLECTIONS = [  # 演示模式：一只常见国产无线鼠标的接口
        {"interface": 0, "vid": 0x3554, "pid": 0xF58A, "version": 0x0102, "usage_page": 0x01, "usage": 0x02,
         "in_len": 8, "out_len": 0, "feature_len": 0, "reports": {"input": [1]}},
        {"interface": 1, "vid": 0x3554, "pid": 0xF58A, "version": 0x0102, "usage_page": 0x0C, "usage": 0x01,
         "in_len": 3, "out_len": 0, "feature_len": 0, "reports": {"input": [3]}},
        {"interface": 2, "vid": 0x3554, "pid": 0xF58A, "version": 0x0102, "usage_page": 0xFF02, "usage": 0x02,
         "in_len": 17, "out_len": 17, "feature_len": 0, "reports": {"input": [8], "output": [8]}},
    ]

    def __init__(self, group: dict, parent, demo: bool = False, data_dir: Path | None = None) -> None:
        super().__init__(parent)
        import adapt_capture
        import adapt_report
        import adapt_verify
        import report_send
        self.ar, self.ac, self.av, self.rs = adapt_report, adapt_capture, adapt_verify, report_send
        self.group = dict(group)
        self.demo = demo
        if demo and not self.group.get("collections"):
            self.group["collections"] = [dict(c) for c in self.DEMO_COLLECTIONS]
        g = self.group
        self.data_dir = Path(data_dir or DATA_DIR)
        self.rep: dict | None = None
        self.saved_path = ""
        self.sending = False
        self.sent_ticket = ""
        self.page = ""
        # 演示模式不存进度；正式版存在数据目录（关掉对话框再打开能接着做）
        self.session_file = None if demo else adapt_capture.session_path(self.data_dir, g["vid"], g["pid"])
        old = adapt_capture.load_session(self.session_file) if self.session_file else None
        self.session = old or adapt_capture.new_session(self._guess_category())
        self.resumed = bool(old and old["marks"])
        self.actions = adapt_capture.actions_for(self.session["category"], self.session.get("more", False))
        # 测试：只读设备先用内置驱动验证；开发者发来的测试驱动文件拖进来后换成文件里的项
        self.builtin = adapt_verify.BUILTIN.get(g.get("driver", "")) if g.get("status") != "unsupported" else None
        self.test_driver: dict | None = None
        self.test_kind = "builtin" if self.builtin else ""
        self.verify_results: dict[str, dict] = {r["kind"]: r for r in self.session.get("verify", [])}
        self.testing = False
        self.visited: set[int] = set()
        self.capture: dict | None = None
        self.analysis: dict | None = None
        self.linked = False
        self.server = None
        self.server_failed = False
        self.idle_left = 0
        self._dirty_save = False
        self.idle_timer = QTimer(self, interval=1000, timeout=self._idle_tick)
        self.follow_timer = QTimer(self, interval=300, timeout=self._follow)
        self.save_timer = QTimer(self, interval=3000, timeout=self._flush_save)

        head = QHBoxLayout()
        head.setSpacing(tk.S4)
        head.addWidget(SubtitleLabel("参与适配", self), 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.steps = AdaptSteps(1, self)
        head.addWidget(self.steps, 0, Qt.AlignVCenter)
        self.viewLayout.addLayout(head)
        dev = QHBoxLayout()
        dev.setSpacing(tk.S2)
        name = g.get("product") or "（设备没有报告名字）"
        self.device_lbl = BodyLabel(f"{name} · {g.get('brand', '')} · {g['vid']:04X}:{g['pid']:04X}", self)
        dev.addWidget(self.device_lbl)
        self.known_badge = Badge("已识别", "accent", self)
        self.known_badge.setVisible(bool(self.builtin))
        dev.addWidget(self.known_badge, 0, Qt.AlignVCenter)
        dev.addStretch(1)
        self.viewLayout.addLayout(dev)

        self.pages: dict[str, QWidget] = {}
        for key, build in (("pick", self._build_pick), ("rec", self._build_rec), ("test", self._build_test),
                           ("send", self._build_send)):
            pg = QWidget(self)
            build(pg)
            pg.setMinimumHeight(self.BODY_H)  # 几页一样高：切换时对话框不跳
            pg.hide()
            self.viewLayout.addWidget(pg, 1)
            self.pages[key] = pg

        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._primary)
        self.back_btn = PushButton("上一步", self.buttonGroup)
        self.back_btn.clicked.connect(self.back)
        self.buttonLayout.insertWidget(1, self.back_btn, 1, Qt.AlignVCenter)
        self.cancelButton.setText("关闭")
        self.widget.setMinimumWidth(1000)

        self.bridge = self._Bridge(self)
        self.bridge.done.connect(self._on_built)
        self.bridge.tested.connect(self._on_tested)
        self.bridge.progress.connect(self._on_progress)
        self.bridge.sent.connect(self._on_sent)
        self.bridge.live.connect(self._on_live)
        if self.session.get("capture"):
            self._load_capture_data(self.session["capture"], save=False)
        self._show_tests()
        if self.builtin or (old and old.get("sent")):  # 发过报告再打开：多半是拿着开发者的测试文件回来
            self.show_page("test")
        elif old and (old["marks"] or old.get("picked")):
            self.show_page("rec")
        else:
            self.show_page("pick")

        def work():
            try:
                rep = adapt_report.build(g, software=[] if demo else None)
            except Exception as e:  # noqa: BLE001
                rep = e
            try:
                self.bridge.done.emit(rep)
            except RuntimeError:  # 对话框已经关了
                pass
        threading.Thread(target=work, daemon=True).start()

    def _guess_category(self) -> str:
        c = self.group.get("category", "")
        return c if c in ("mouse", "keyboard", "audio") else "mouse"

    # ---- 选类型 ----
    def _build_pick(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, tk.S6, 0, 0)
        lay.setSpacing(tk.S2)
        lay.addWidget(StrongBodyLabel("这是什么设备？", page))
        lay.addWidget(caption("决定接下来要改哪几项", page))
        lay.addSpacing(tk.S2)
        row = QHBoxLayout()
        row.setSpacing(tk.S4)
        self.choices: dict[str, AdaptChoice] = {}
        for kind, label in self.ac.CATEGORIES:
            n = self.ac.core_count(kind)
            b = AdaptChoice(kind, label, f"{n} 项 · 约 {max(2, round(n * 0.4))} 分钟", page)
            b.clicked.connect(lambda checked=False, k=kind: self.pick(k))
            row.addWidget(b, 1)
            self.choices[kind] = b
        lay.addLayout(row)
        lay.addStretch(1)
        self.choices[self.session["category"]].setChecked(True)

    def pick(self, kind: str) -> None:
        for k, b in self.choices.items():
            b.setChecked(k == kind)
        if kind != self.session["category"]:
            verify = self.session.get("verify")
            self.session = self.ac.new_session(kind)
            if verify:
                self.session["verify"] = verify
            self.capture = self.analysis = None
            self.actions = self.ac.actions_for(kind)
            self._rebuild_rows()
        self.session["picked"] = True
        self._save()

    # ---- 录设置 ----
    def _build_rec(self, page: QWidget) -> None:
        body = QHBoxLayout(page)
        body.setContentsMargins(0, tk.S3, 0, 0)
        body.setSpacing(tk.S6)
        left = QVBoxLayout()
        left.setSpacing(tk.S3)

        def panel():
            w = QFrame(page)
            w.setObjectName("adaptPanel")
            w.setStyleSheet(f"#adaptPanel{{border:1px solid {tk.color('stroke').name()};border-radius:{tk.R_PANEL}px}}")
            v = QVBoxLayout(w)
            v.setContentsMargins(16, 14, 16, 14)
            v.setSpacing(tk.S2)
            return w, v

        p1, v1 = panel()
        v1.addWidget(StrongBodyLabel("① 在浏览器打开官方网页驱动", p1))
        v1.addWidget(caption("已经开着就跳过 · 不用填网址", p1))
        web = self.ac.WEB_DRIVERS.get(self.group["vid"])
        if web:
            ob = PushButton(f"打开{web[0]}", p1)
            ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(web[1])))
            v1.addWidget(ob, 0, Qt.AlignLeft)
            self.open_btn = ob
        left.addWidget(p1)

        p2, v2 = panel()
        v2.addWidget(StrongBodyLabel("② 在网页里点「Presto 录制」", p2))
        v2.addWidget(caption("把下面这个按钮拖到浏览器书签栏 · 只拖一次", p2))
        brow = QHBoxLayout()
        brow.setSpacing(tk.S2)
        self.bookmark = AdaptBookmark(self.ac.bookmarklet(self._token()), p2)
        brow.addWidget(self.bookmark)
        cb = TransparentPushButton("复制", p2)
        cb.setToolTip("拖不过去时：复制后在浏览器新建书签，网址里粘贴")
        cb.clicked.connect(self.copy_bookmark)
        self.copy_bm_btn = cb
        brow.addWidget(cb)
        brow.addStretch(1)
        v2.addLayout(brow)
        left.addWidget(p2)

        self.link_panel = QFrame(page)
        lv = QVBoxLayout(self.link_panel)
        lv.setContentsMargins(16, 12, 16, 12)
        lv.setSpacing(0)
        self.link_title = StrongBodyLabel("", self.link_panel)
        self.link_sub = caption("", self.link_panel)
        self.link_sub.setWordWrap(True)
        lv.addWidget(self.link_title)
        lv.addWidget(self.link_sub)
        left.addWidget(self.link_panel)
        left.addStretch(1)
        self.file_btn = TransparentPushButton("传不过来？选择下载的录制文件…", page)
        self.file_btn.clicked.connect(self._pick_capture)
        left.addWidget(self.file_btn, 0, Qt.AlignLeft)
        if self.demo:
            demo = TransparentPushButton("演示：模拟网页改设置", page)
            demo.clicked.connect(self.demo_step)
            left.addWidget(demo, 0, Qt.AlignLeft)
            self.demo_btn = demo
        lw = QWidget(page)
        lw.setLayout(left)
        lw.setFixedWidth(320)
        body.addWidget(lw)

        right = QVBoxLayout()
        right.setSpacing(tk.S2)
        rh = QHBoxLayout()
        rh.addWidget(StrongBodyLabel("在网页里依次改 · 自动打勾", page))
        rh.addStretch(1)
        self.count_lbl = QLabel(page)
        self.count_lbl.setFont(tk.numeric_font(tk.F_BODY, base=self.count_lbl.font()))
        rh.addWidget(self.count_lbl)
        right.addLayout(rh)
        sa = ScrollArea(page)
        sa.setWidgetResizable(True)
        sa.setStyleSheet("QScrollArea{background:transparent;border:none}#adaptList{background:transparent}")
        holder = QWidget()
        holder.setObjectName("adaptList")
        self.list_box = QVBoxLayout(holder)
        self.list_box.setContentsMargins(0, 0, 8, 0)
        self.list_box.setSpacing(0)
        sa.setWidget(holder)
        self.list_area = sa
        right.addWidget(sa, 1)
        foot = QHBoxLayout()
        foot.setSpacing(tk.S2)
        self.more_btn = TransparentPushButton("", page)
        self.more_btn.clicked.connect(self.toggle_more)
        foot.addWidget(self.more_btn)
        foot.addStretch(1)
        self.undo_btn = TransparentPushButton("重做上一项", page)
        self.undo_btn.clicked.connect(self.undo)
        foot.addWidget(self.undo_btn)
        self.restart_btn = TransparentPushButton("重新开始", page)
        self.restart_btn.clicked.connect(self.restart)
        foot.addWidget(self.restart_btn)
        right.addLayout(foot)
        body.addLayout(right, 1)
        self.rows: list[AdaptRow] = []
        self._rebuild_rows()

    def _token(self) -> str:
        """书签里的口令：每台电脑一份，存在数据目录（书签只拖一次，所以不能每次变）。"""
        if self.demo:
            return "demo"
        f = self.data_dir / "adapt" / "token.txt"
        try:
            t = f.read_text("utf-8").strip()
            if len(t) >= 8:
                return t
        except OSError:
            pass
        t = self.ac.new_token()
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(t, "utf-8")
        except OSError:
            pass
        return t

    def copy_bookmark(self) -> None:
        QApplication.clipboard().setText(self.bookmark.url)
        self.copy_bm_btn.setText("已复制")
        QTimer.singleShot(1500, self.copy_bm_btn, lambda: self.copy_bm_btn.setText("复制"))

    def _rebuild_rows(self) -> None:
        if not hasattr(self, "list_box"):
            return
        for r in self.rows:
            discard(r)
        while self.list_box.count():
            self.list_box.takeAt(0)
        self.rows = []
        holder = self.list_box.parentWidget()
        for a in self.actions:
            r = AdaptRow(a, holder)
            r.btn.clicked.connect(lambda checked=False, row=r: self._row_button(row))
            self.list_box.addWidget(r)
            self.rows.append(r)
        self.list_box.addStretch(1)
        more = self.session.get("more", False)
        extra = [a["group"] for a in self.ac.BODIES[self.session["category"]][1]]
        names = "、".join(dict.fromkeys(extra))
        self.more_btn.setText("收起可选项" if more else f"多做几项（可选）· {names}")
        self.more_btn.setToolTip(names)
        self._update_actions()

    def toggle_more(self) -> None:
        more = not self.session.get("more", False)
        done = {m["id"] for m in self.session["marks"]}
        if not more and any(a["more"] and a["id"] in done for a in self.actions):
            return  # 做过可选项就不收起（收起会把记录藏起来）
        self.session["more"] = more
        self.actions = self.ac.actions_for(self.session["category"], more)
        self._save()
        self._rebuild_rows()

    def _start_server(self) -> None:
        if self.server is not None or self.demo or self.server_failed:
            return
        srv = self.ac.LiveServer(self._token(), lambda b: self._emit_live(b))
        if srv.start():
            self.server = srv
        else:
            self.server_failed = True
            log.info("参与适配：本机端口 %d 用不了，录制只能下载文件", self.ac.LIVE_PORT)

    def _emit_live(self, batch: dict) -> None:
        try:
            self.bridge.live.emit(batch)
        except RuntimeError:
            pass

    def _stop_server(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None

    def _on_live(self, batch: dict) -> None:
        self.capture = self.ac.merge_live(self.capture, batch)
        self.session["capture"] = self.capture
        if not self.linked:
            self.linked = True
            log.info("参与适配：网页已连上（%s）", self.capture.get("page", ""))
        self._dirty_save = True
        self._follow()

    def _flush_save(self) -> None:
        if self._dirty_save:
            self._dirty_save = False
            self._save()

    def demo_step(self) -> None:
        """演示：假装网页连上 / 改了当前这一项（不碰真设备、不联网）。"""
        i = self.ac.current_index(self.session, self.actions)
        if i >= len(self.actions):
            return
        a = self.actions[i]
        now = time.time() * 1000
        dev = {"vendorId": self.group["vid"], "productId": self.group["pid"], "productName": self.group.get("product", ""),
               "collections": []}
        evs = []
        if a["kind"] in ("change", "restore"):
            evs = [{"t": now, "d": 0, "dir": "out", "id": 8, "x": f"07{i:02x}0000{(i * 37) & 0xFF:02x}"}]
        self._on_live({"started": 1, "from": len((self.capture or {}).get("events", [])), "page": "https://demo.example",
                       "devices": [dev], "events": evs})
        if a["kind"] in ("change",):
            QTimer.singleShot(int(self.ac.QUIET * 1000) + 350, self, self._follow)

    def _follow(self) -> None:
        """看录到的命令推进清单：连上了 → 「连接」打勾；改设置的一项收到新命令、安静 QUIET 秒 → 打勾跳下一项。"""
        if self.page != "rec":
            return
        i = self.ac.current_index(self.session, self.actions)
        if i < len(self.actions):
            a = self.actions[i]
            vid, pid = self.group["vid"], self.group["pid"]
            if a["kind"] == "connect" and self.ac.connected(self.capture, vid, pid):
                self.mark("done")
                return
            if a["kind"] == "change" and self.linked:
                sends = self.ac.new_sends(self.session, self.capture, vid, pid, self.session.get("cur_start") or 0)
                if sends and time.time() - max(e["t"] for e in sends) / 1000 >= self.ac.QUIET:
                    self.mark("done")
                    return
        self._update_actions()

    # ---- 测试 ----
    def _build_test(self, page: QWidget) -> None:
        body = QVBoxLayout(page)
        body.setContentsMargins(0, tk.S3, 0, 0)
        body.setSpacing(tk.S2)
        rh = QHBoxLayout()
        self.test_title = StrongBodyLabel("测试", page)
        rh.addWidget(self.test_title)
        self.test_src = caption("", page)
        rh.addWidget(self.test_src)
        rh.addStretch(1)
        self.test_summary = BadgeRow(page)
        rh.addWidget(self.test_summary, 0, Qt.AlignVCenter)
        body.addLayout(rh)
        sa = ScrollArea(page)
        sa.setWidgetResizable(True)
        sa.setStyleSheet("QScrollArea{background:transparent;border:none}#adaptTests{background:transparent}")
        holder = QWidget()
        holder.setObjectName("adaptTests")
        self.test_box = QVBoxLayout(holder)
        self.test_box.setContentsMargins(0, 0, 8, 0)
        self.test_box.setSpacing(tk.S1)
        sa.setWidget(holder)
        body.addWidget(sa, 1)
        self.test_status = caption("", page)
        self.test_status.setWordWrap(True)
        body.addWidget(self.test_status)
        self.drv_drop = AdaptDropZone(page, "开发者发来的测试文件拖到这里", "只运行带开发者签名的文件",
                                      ("选择测试文件", "测试文件 (*.json)"))
        self.drv_drop.dropped.connect(self.load_driver_file)
        body.addWidget(self.drv_drop)
        if self.demo:
            demo = TransparentPushButton("载入示例测试文件（演示）", page)
            demo.clicked.connect(lambda: self.load_driver_data(json.dumps(self.av.DEMO_DRIVER)))
            body.addWidget(demo, 0, Qt.AlignRight)
            self.demo_driver_btn = demo

    def _test_plan(self) -> list[dict]:
        """当前要测的项：[{name, detail}]。"""
        if self.test_kind == "file" and self.test_driver:
            return [{"name": d["name"], "detail": f"读 {d['read']}  ·  写 {d['write']}  ·  测试值 "
                                                  + " / ".join(map(str, d["values"]))}
                    for d in self.av.describe(self.test_driver)]
        if self.test_kind == "builtin":
            return [{"name": "轮询率", "detail": "读当前值 → 改成另一档 → 读回 → 改回原来的"}]
        return []

    def _test_pending(self) -> bool:
        return bool(self.test_kind) and self.test_kind not in self.verify_results

    def _show_tests(self, running: int | None = None) -> None:
        while self.test_box.count():
            it = self.test_box.takeAt(0)
            if it.widget():
                discard(it.widget())
        plan = self._test_plan()
        res = self.verify_results.get(self.test_kind)
        self.test_src.setText((self.test_driver or {}).get("name", "") if self.test_kind == "file" else "")
        holder = self.test_box.parentWidget()
        if not plan:
            empty = caption("开发者看过报告后会发一个测试文件给你 · 现在可以直接发送", holder)
            empty.setWordWrap(True)
            self.test_box.addWidget(empty)
        for i, p in enumerate(plan):
            r = res["items"][i] if res and i < len(res["items"]) else None
            row = QWidget(holder)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 6, 4, 6)
            rl.setSpacing(tk.S3)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(StrongBodyLabel(p["name"], row))
            det = caption(p["detail"], row)
            det.setWordWrap(True)
            col.addWidget(det)
            if r is not None:
                tests = "，".join(f"{t['value']} → 读回 {t['got']}" for t in r["tests"])
                bits = [f"原来 {r['original']}" if r["original"] is not None else "",
                        tests, {True: "已改回", False: "没能改回"}.get(r["restored"], ""), r.get("error", "")]
                got = caption("  ·  ".join(b for b in bits if b), row)
                got.setWordWrap(True)
                col.addWidget(got)
            rl.addLayout(col, 1)
            if r is not None:
                st = {"pass": ("读回一致", "ok"), "mismatch": ("读回对不上", "bad"), "error": ("出错", "bad"),
                      "skipped": ("没测", "neutral")}[r["verdict"]]
            elif running is not None:
                st = ("正在测", "accent") if i == running else ("等待", "neutral")
            else:
                st = None
            if st:
                rl.addWidget(Badge(*st, row), 0, Qt.AlignVCenter)
            self.test_box.addWidget(row)
        self.test_box.addStretch(1)
        if res:
            self.test_summary.set([(f"通过 {res['pass']} 项", "ok") if res["pass"] else None,
                                   (f"失败 {res['fail']} 项", "bad") if res["fail"] else None,
                                   ("已改回原样", "ok") if res["restored"] else ("有项没改回", "bad",
                                                                              "去官方软件里把它改回来")])
        else:
            self.test_summary.set([])
        self.drv_drop.setVisible(not self.builtin)
        self._update_primary()

    def load_driver_file(self, path: str) -> bool:
        try:
            text = Path(path).read_text("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            self.drv_drop.title.setText(f"读不了这个文件：{e}")
            return False
        return self.load_driver_data(text)

    def load_driver_data(self, text: str) -> bool:
        if self.testing:
            return False
        try:
            drv = self.av.parse_driver(text, require_signature=not self.demo)
            if not self.av.matches_device(drv, self.group):
                raise self.av.DriverError(f"这个测试文件是给 {drv['_vid']:04X}:{drv['_pid']:04X} 的，不是这台设备")
            if not self.demo and self.av.find_collection(drv, self.group) is None:
                raise self.av.DriverError(f"这台设备上没有用途页 {drv['_page']:04X} 的接口")
        except self.av.DriverError as e:
            self.drv_drop.title.setText(f"不能用：{e}")
            self.drv_drop.sub.setText("请联系开发者重新发一份")
            return False
        self.test_driver, self.test_kind = drv, "file"
        self.verify_results.pop("file", None)
        self.drv_drop.title.setText(f"已载入：{drv.get('name') or '测试文件'}（{len(drv['_items'])} 项）")
        self.drv_drop.sub.setText(f"开发者签名 {drv['signer']}" if drv.get("signer") else "演示：示例文件没有签名")
        self.test_status.setText("点「开始测试」")
        self._show_tests()
        return True

    def start_test(self) -> None:
        if self.testing or not self._test_pending():
            return
        self.testing = True
        kind, g, demo = self.test_kind, dict(self.group), self.demo
        drv = self.test_driver
        for b in (self.back_btn, self.cancelButton, self.drv_drop.pick):
            b.setEnabled(False)
        self._show_tests(running=0)
        self.test_status.setText("正在测…")
        av = self.av
        names = [p["name"] for p in self._test_plan()]
        t0 = time.time()

        def progress(msg: str) -> None:
            try:
                self.bridge.progress.emit(msg)
            except RuntimeError:
                pass

        def work():
            try:
                if kind == "file":
                    link = av.SimLink(drv) if demo else None
                    res = av.run_file(drv, g, link=link, progress=progress)
                else:
                    sim = None
                    if demo:
                        rate, rates = av._polling_of(g.get("details") or {})
                        sim = av.SimPolling(self.builtin, rate or 1000, rates or (125, 250, 500, 1000))
                    res = av.run_builtin(g, drv=sim, progress=progress, settle=0.05 if demo else 0.3)
                if demo:
                    time.sleep(0.6)  # 演示：让「正在测」看得见
                if isinstance(res, dict):
                    res["seconds"] = round(time.time() - t0, 1)
            except Exception as e:  # noqa: BLE001
                res = e
            try:
                self.bridge.tested.emit(res)
            except RuntimeError:  # 对话框已经关了
                pass
        self._test_names = names
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, msg: str) -> None:
        self.test_status.setText(msg)
        names = getattr(self, "_test_names", [])
        i = next((k for k, n in enumerate(names) if msg.startswith(n + "：")), None)
        if i is not None:
            self._show_tests(running=i)

    def _on_tested(self, res) -> None:
        self.testing = False
        for b in (self.back_btn, self.cancelButton, self.drv_drop.pick):
            b.setEnabled(True)
        if isinstance(res, Exception):
            self.test_status.setText(f"没能测：{res}")
            log.info("参与适配：测试没跑起来：%s", res)
            self._show_tests()
            return
        self.verify_results[res["kind"]] = res
        self.session["verify"] = list(self.verify_results.values())
        self._save()
        log.info("参与适配：%s 测试完 通过 %d 失败 %d 改回 %s", res["driver"], res["pass"], res["fail"], res["restored"])
        secs = f" · 用时 {res['seconds']:g} 秒" if res.get("seconds") else ""
        self.test_status.setText(("测完了 · 都改回了" + secs) if res["restored"] else "有项没改回 · 请在官方软件里改回")
        self._show_tests()

    # ---- 发送 ----
    def _build_send(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, tk.S4, 0, 0)
        lay.setSpacing(tk.S3)
        stats = QHBoxLayout()
        stats.setSpacing(tk.S4)
        self.stat_rec = AdaptStat("录到的设置", page)
        self.stat_test = AdaptStat("测试", page)
        self.stat_size = AdaptStat("报告大小", page)
        for w in (self.stat_rec, self.stat_test, self.stat_size):
            stats.addWidget(w, 1)
        lay.addLayout(stats)
        lay.addSpacing(tk.S2)
        self.privacy = AdaptPrivacy(page)
        self.privacy.view_btn.clicked.connect(self.preview)
        lay.addWidget(self.privacy)
        lay.addSpacing(tk.S2)
        lay.addWidget(StrongBodyLabel("联系方式（可选）", page))
        self.contact_edit = LineEdit(page)
        self.contact_edit.setPlaceholderText("微信 / QQ / 邮箱 · 方便发测试文件给你")
        self.contact_edit.setFixedWidth(460)
        lay.addWidget(self.contact_edit)
        lay.addSpacing(tk.S3)
        row = QHBoxLayout()
        row.setSpacing(tk.S4)
        self.send_btn = PrimaryPushButton(FIF.SEND, "发送给开发者", page)
        self.send_btn.setFixedHeight(44)
        self.send_btn.setMinimumWidth(220)
        self.send_btn.setEnabled(False)
        self.send_btn.setVisible(self.demo or self.rs.configured())
        self.send_btn.clicked.connect(lambda: self.send())
        row.addWidget(self.send_btn)
        self.gh_btn = TransparentPushButton("在 GitHub 提交", page)
        self.gh_btn.clicked.connect(self.github)
        row.addWidget(self.gh_btn)
        self.export_btn = TransparentPushButton("导出文件", page)
        self.export_btn.clicked.connect(lambda: self.export())
        row.addWidget(self.export_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.foot = caption("", page)
        self.foot.setWordWrap(True)
        lay.addWidget(self.foot)
        lay.addStretch(1)

    def _update_send(self) -> None:
        an = self.analysis
        n = an["matched"] if an else 0
        self.stat_rec.set(str(n), "项")
        vr = list(self.verify_results.values())
        if vr:
            self.stat_test.set(str(sum(r["pass"] for r in vr)), "项通过")
        else:
            self.stat_test.set("—", "开发者会发测试文件")
        if self.rep is not None:
            kb = max(1, round(len(self.ar.file_text(self._full(), APP_NAME).encode("utf-8")) / 1024))
            self.stat_size.set(str(kb), "KB")
        else:
            self.stat_size.set("…")

    def preview(self) -> None:
        if self.rep is not None:
            ReportPreviewDialog(self.ar.file_text(self._full(), APP_NAME), self.window()).exec()

    def github(self) -> None:
        """在 GitHub 提交：报告存到桌面，打开新建问题页（标题已填好），用户把文件拖进去。"""
        import updater
        import urllib.parse
        path = self.export(str(Path.home() / "Desktop" / self.ar.file_name(self._full()))) if self.rep else ""
        g = self.group
        title = f"参与适配：{g.get('product') or '未知设备'} {g['vid']:04X}:{g['pid']:04X}"
        body = (f"报告文件在桌面：{Path(path).name}\n把它拖到这里上传。" if path else "把导出的报告文件拖到这里上传。")
        url = (f"https://github.com/{updater.REPO or 'MAXR1K3/Presto'}/issues/new?"
               + urllib.parse.urlencode({"title": title, "body": body}))
        QDesktopServices.openUrl(QUrl(url))
        if path:
            self.foot.setText(f"报告已存到桌面 · 在打开的网页里把 {Path(path).name} 拖进去")

    # ---- 翻页 ----
    def _flow(self) -> list[str]:
        return ["test", "send"] if self.builtin else ["pick", "rec", "test", "send"]

    def show_page(self, key: str) -> None:
        self.page = key
        for k, pg in self.pages.items():
            pg.setVisible(k == key)
        n = self.STEP_OF[key]
        self.visited.add(n)
        skipped = {1} if self.builtin else ({2} if not self.verify_results and not self.test_kind and n == 3 else set())
        self.steps.set_current(n, {i for i in self.visited if i < n}, skipped)
        self.back_btn.setVisible(self._flow().index(key) > 0)
        if key == "rec":
            self._start_server()
            self.follow_timer.start()
            self.save_timer.start()
            if self.session.get("cur_start") is None and not self.ac.finished(self.session, self.actions):
                self.session["cur_start"] = time.time()
            self._update_actions()
        else:
            self.follow_timer.stop()
            self.idle_timer.stop()
        if key == "send":
            self._update_send()
        self._update_primary()

    def back(self) -> None:
        f = self._flow()
        i = f.index(self.page)
        if i > 0:
            prev = f[i - 1]
            if prev == "test" and not self.builtin and not self.test_kind and not self.verify_results:
                prev = "rec"
            self.show_page(prev)

    def _update_primary(self) -> None:
        y = self.yesButton
        y.setVisible(self.page != "send")
        if self.page == "pick":
            y.setText("下一步：录设置")
            y.setEnabled(True)
        elif self.page == "rec":
            done = self.ac.finished(self.session, self.actions)
            y.setText("下一步：发送" if done else "先跳过，去发送")
            y.setEnabled(True)
        elif self.page == "test":
            if self._test_pending():
                y.setText("开始测试")
                y.setEnabled(not self.testing)
            else:
                y.setText("下一步：发送")
                y.setEnabled(not self.testing)

    def _primary(self) -> None:
        if self.page == "pick":
            self.session["picked"] = True
            self._save()
            self.show_page("rec")
        elif self.page == "rec":
            self.show_page("send")
        elif self.page == "test":
            if self._test_pending():
                self.start_test()
            else:
                self.show_page("send")

    # ---- 动作清单 ----
    def _save(self) -> None:
        if self.session_file is not None:
            try:
                self.ac.save_session(self.session_file, self.session)
            except OSError as e:
                log.info("参与适配：进度没存上：%s", e)

    def mark(self, status: str) -> None:
        self.idle_timer.stop()
        self.ac.mark(self.session, self.actions, status)
        self._after_change()

    def undo(self) -> None:
        self.idle_timer.stop()
        self.ac.undo(self.session)
        self._after_change()

    def restart(self) -> None:
        self.idle_timer.stop()
        verify = self.session.get("verify")
        self.session = self.ac.new_session(self.session["category"])
        self.session["picked"] = True
        self.session["cur_start"] = time.time()
        if verify:  # 重新录不丢测试结果
            self.session["verify"] = verify
        self.actions = self.ac.actions_for(self.session["category"])
        self.capture = self.analysis = None
        self.resumed = False
        self._rebuild_rows()
        self._after_change()

    def _after_change(self) -> None:
        if self.capture is not None:
            self.analysis = self.ac.analyze(self.session, self.capture, self.actions, self.group["vid"], self.group["pid"])
        self._save()
        self._update_actions()

    def _row_button(self, row: AdaptRow) -> None:
        i = self.ac.current_index(self.session, self.actions)
        if i < len(self.actions) and self.rows[i] is row:
            self.mark("skipped" if row.btn.text() == "没有这项" else "done")

    def _idle_tick(self) -> None:
        self.idle_left -= 1
        if self.idle_left <= 0:
            self.mark("done")
        else:
            self._update_actions()

    def _update_actions(self) -> None:
        if not hasattr(self, "rows") or not self.rows:
            return
        cur = self.ac.current_index(self.session, self.actions)
        marks = {m["id"]: m for m in self.session["marks"]}
        vid, pid = self.group["vid"], self.group["pid"]
        user = [a for a in self.actions if a["kind"] in ("change", "restore")]
        n_done = sum(a["id"] in marks for a in user)
        self.count_lbl.setText(f"{n_done} / {len(user)}")
        for i, (a, r) in enumerate(zip(self.actions, self.rows)):
            m = marks.get(a["id"])
            if m:
                if m["status"] == "skipped":
                    r.set_state("skipped", "没有这项")
                    continue
                row = next((x for x in (self.analysis or {}).get("actions", []) if x["id"] == a["id"]), None)
                n = len(row["sends"]) if row else 0
                note = {"connect": "已连上", "idle": "好了"}.get(a["kind"]) or (f"收到 {n} 条" if n else "")
                r.set_state("done", note)
            elif i == cur:
                note, btn = "", ""
                if a["kind"] == "connect":
                    note = "等网页连上…"
                    btn = "" if self.linked or self.server else "连上了"
                elif a["kind"] == "idle":
                    if not self.idle_timer.isActive() and self.page == "rec":
                        self.idle_left = self.ac.IDLE_SECONDS
                        self.idle_timer.start()
                    note = f"还剩 {self.idle_left} 秒"
                elif a["kind"] == "restore":
                    note, btn = "改完点右边", "都改回了"
                else:
                    sends = self.ac.new_sends(self.session, self.capture, vid, pid, self.session.get("cur_start") or 0)
                    note = f"收到 {len(sends)} 条…" if sends else "等你在网页里改…"
                    btn = "没有这项" if self.linked else "做完了"
                    if not self.linked and sends:
                        btn = "做完了"
                r.set_state("cur", note, btn)
                if a["kind"] == "change" and not self.linked:
                    r.btn.setText("做完了")
            else:
                r.set_state("todo")
        self.undo_btn.setEnabled(bool(self.session["marks"]))
        if 0 <= cur < len(self.rows) and self.page == "rec":
            self.list_area.ensureWidgetVisible(self.rows[cur], 0, 60)
        self._update_link()
        self._update_primary()

    def _update_link(self) -> None:
        vid, pid = self.group["vid"], self.group["pid"]
        if self.linked:
            n = len((self.capture or {}).get("events", []))
            on_dev = self.ac.connected(self.capture, vid, pid)
            self.link_title.setText("已连上网页" if on_dev else "已连上网页 · 还没连上设备")
            self.link_sub.setText(f"收到 {n} 条命令")
            kind = "ok"
        elif self.server_failed:
            self.link_title.setText("没法实时接收")
            self.link_sub.setText("做完在网页右下角点「下载」，再选择那个文件")
            kind = "warn"
        else:
            self.link_title.setText("等网页连上…")
            self.link_sub.setText("在驱动页点书签栏的「Presto 录制」")
            kind = "neutral"
        bg = {"ok": "ok_bg", "warn": "warn_bg", "neutral": "bg"}[kind]
        fg = {"ok": "ok_text", "warn": "warn_text", "neutral": "text"}[kind]
        self.link_panel.setStyleSheet(f"QFrame{{background:{tk.color(bg).name()};border-radius:{tk.R_PANEL}px}}")
        for w in (self.link_title, self.link_sub):
            w.setTextColor(tk.color(fg, dark=False), tk.color(fg, dark=True))

    # ---- 录制文件（传不过来时）----
    def _pick_capture(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "选择录制文件", str(Path.home() / "Downloads"), "录制文件 (*.json)")
        if path:
            self.load_capture_file(path)

    def load_capture_file(self, path: str) -> bool:
        try:
            text = Path(path).read_text("utf-8")
            cap = self.ac.parse_capture(text)
        except (OSError, UnicodeDecodeError, self.ac.CaptureError) as e:
            self.file_btn.setText(f"读不了：{e}")
            return False
        self._load_capture_data(cap, save=True)
        self.file_btn.setText(f"已读入 {len(cap['events'])} 条")
        return True

    def _load_capture_data(self, cap: dict, save: bool) -> None:
        self.capture = cap
        self.session["capture"] = cap
        self.analysis = self.ac.analyze(self.session, cap, self.actions, self.group["vid"], self.group["pid"])
        if save:
            self._save()
            self._update_actions()

    # ---- 报告 ----
    def notes(self) -> dict:
        page = (self.capture or {}).get("page", "")
        return {"driver": page} if page else {}

    def _on_built(self, rep) -> None:
        if isinstance(rep, Exception):
            self.foot.setText(f"整理失败：{rep}")
            return
        self.rep = rep
        self.send_btn.setEnabled(True)
        if self.page == "send":
            self._update_send()
        self._update_primary()

    def _full(self) -> dict:
        if self.capture is not None:
            self.analysis = self.ac.analyze(self.session, self.capture, self.actions, self.group["vid"], self.group["pid"])
        return {**self.rep, "notes": self.notes(), "capture": self.analysis,
                "verify": list(self.verify_results.values())}

    def export(self, path: str | None = None) -> str:
        """存成文件。path 为空时弹出「另存为」（默认放在桌面）。返回存好的路径，取消返回空字符串。"""
        if self.rep is None:
            return ""
        rep = self._full()
        if not path:
            from PySide6.QtWidgets import QFileDialog
            start = str(Path.home() / "Desktop" / self.ar.file_name(rep))
            path, _ = QFileDialog.getSaveFileName(self, "导出报告", start, "文本文件 (*.txt)")
            if not path:
                return ""
        try:
            Path(path).write_text(self.ar.file_text(rep, APP_NAME), encoding="utf-8")
        except OSError as e:
            self.foot.setText(f"保存失败：{e}")
            return ""
        self.saved_path = path
        self.foot.setText(f"已保存到 {path}")
        return path

    def send(self, contact: str | None = None) -> None:
        """发给开发者（后台发，结果回到 _on_sent）。contact 不给时取输入框。"""
        if self.rep is None or self.sending:
            return
        g = self.group
        device = f"{g.get('product') or '未知设备'} · {g.get('brand', '')} · {g['vid']:04X}:{g['pid']:04X}"
        if contact is None:
            contact = self.contact_edit.text()
        rep = self._full()
        ticket = self.rs.new_ticket(g["vid"], g["pid"])
        text = self.ar.file_text(rep, APP_NAME)
        done_n = sum(1 for r in (rep.get("verify") or []) for it in r.get("items", []) if it.get("verdict") == "pass")
        extra = " · ".join(x for x in (f"录到 {rep['capture']['matched']} 项" if rep.get("capture") else "",
                                       f"测试通过 {done_n} 项" if rep.get("verify") else "") if x)
        cap = self.rs.caption(ticket, device, VERSION, contact, extra)
        self.sending = True
        self.send_btn.setEnabled(False)
        self.send_btn.setText("发送中…")
        bridge, demo, rs = self.bridge, self.demo, self.rs

        def work():
            err, via = "", ""
            try:
                if demo:
                    time.sleep(0.6)  # 演示模式不联网
                    via = "演示"
                else:
                    via = rs.send(text, f"Presto-{ticket}.txt", cap)
            except rs.SendError as e:
                err = str(e)
            except Exception as e:  # noqa: BLE001
                err = f"发送失败 · {e}"
            try:
                bridge.sent.emit((ticket, err, via))
            except RuntimeError:  # 对话框已经关了
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_sent(self, res) -> None:
        ticket, err, via = res
        self.sending = False
        self.send_btn.setEnabled(True)
        if err:
            self.send_btn.setText("发送给开发者")
            self.foot.setText(f"{err} · 可以改用「在 GitHub 提交」或「导出文件」")
            log.warning("参与适配报告发送失败：%s", err)
            return
        self.send_btn.setText("已发送")
        self.sent_ticket = ticket
        self.foot.setText(f"已发送 · 编号 {ticket} · 做好后出新版，需要再测会发测试文件给你")
        self.session.setdefault("sent", []).append({"ticket": ticket, "time": time.strftime("%Y-%m-%d %H:%M"), "via": via})
        self._save()
        log.info("参与适配报告已发送：%s（%s）", ticket, via)

    def done(self, code: int) -> None:  # noqa: D401  关掉时停掉计时、关掉本机接收
        self.idle_timer.stop()
        self.follow_timer.stop()
        self.save_timer.stop()
        self._flush_save()
        self._stop_server()
        super().done(code)


MIC_COMPRESSOR_NAMES = {"off": "关", "light": "轻", "medium": "中", "heavy": "重"}
MIC_HIGH_PASS_NAMES = {0: "关", 75: "75 Hz", 150: "150 Hz"}


def mic_status(st: dict) -> str:
    """瓦片第二行：增益（自动电平 / 手动多少 dB）。"""
    if "error" in st:
        return "读取失败"
    if st.get("auto_level") == 1:
        return "自动电平"
    return f"增益 {st['gain'] / 100:g} dB" if "gain" in st else "已连接"


def mic_extra(st: dict) -> str:
    bits = []
    if st.get("mute") == 1:
        bits.append("已静音")
    if "monitor_mix" in st:
        bits.append(f"监听 {st['monitor_mix']}%")
    return " · ".join(bits)


MIC_TIPS = {
    "gain": "麦克风增益：把你的声音放大多少（0 ~ 36 dB）。\n"
            "· 自动电平（推荐开黑、会议）：麦克风按你说话的大小自己调，省心；这时压缩器、限幅器不起作用。\n"
            "· 手动（推荐直播、录音）：音量固定、音色更稳定。\n"
            "怎么调最好：嘴离麦克风约一拳（5 ~ 10 厘米），到设备页点「测试麦克风」正常说话，\n"
            "峰值落在绿色区间（-24 ~ -6 dB）就对了。偏小调高，偏大或爆音调低。",
    "monitor": "麦克风监听：耳机插在 MV7+ 的耳机口上时，耳机里「自己的声音」占多少，其余是电脑的声音。\n"
               "只影响你自己听到的，不影响录音和别人听到的声音。\n"
               "怎么调最好：戴封闭式耳机开黑时 30% ~ 50%，能听见自己说话的大小，不会越说越大声；\n"
               "不想听自己就调到 0。耳机不是插在麦克风上（比如 Arctis 接的是基座）时，这项没有效果。",
    "denoiser": "麦克风降噪：压低持续的背景声——风扇、空调、机械键盘、远处的人声。\n"
                "· 开（推荐开黑、会议）：队友听不到你的键盘和风扇。\n"
                "· 关（推荐录音、唱歌、直播）：降噪会让声音略发闷，轻声的句尾可能被吞掉。\n"
                "电脑上的软件降噪（比如 Sonar 的 ClearCast）也开着的话，两个留一个就行，叠加容易过度。",
    "compressor": "压缩器：把太大的声音压一压、太小的声音提一提，让音量更平均，对方不用一直调音量。\n"
                  "· 关：原汁原味，适合唱歌、乐器。\n"
                  "· 轻（推荐开黑、会议）：几乎听不出处理，激动大喊时不刺耳。\n"
                  "· 中（推荐直播）：声音更饱满、更稳。\n"
                  "· 重：广播感最强，但底噪、呼吸声也会被放大，环境安静时再用。\n"
                  "注意：只在手动增益模式下起作用，开着自动电平时不生效（Shure 官方说明）。",
    "limiter": "限幅器：声音快要顶到满刻度（爆音）时把峰值挡住，平时完全不起作用。\n"
               "怎么设最好：一直开着。几乎没有副作用，能防止大笑、喊叫时破音。\n"
               "注意：只在手动增益模式下起作用，自动电平自己会控制音量（Shure 官方说明）。",
    "high_pass": "低切（高通滤波）：滤掉很低的频率——喷麦的气流声、桌面震动、键盘敲击的咚咚声、空调嗡嗡声。\n"
                 "· 75 Hz（推荐）：去掉杂音，保留声音的厚度。\n"
                 "· 150 Hz：更干净但声音变薄，适合环境吵、或者麦克风放在桌上容易收到震动时。\n"
                 "· 关：录音、唱歌想保留全部低频时。",
    "reverb": "混响：模拟房间里的回声，让声音更有空间感。可以加在两个地方：\n"
              "· 输出：别人听到的、录下来的声音带混响。适合唱歌、直播营造氛围；开黑、会议建议关，不然像在浴室说话。\n"
              "· 耳机监听：只有你从 MV7+ 耳机口里听到，不影响录音。唱歌时戴耳机更舒服、更容易找准音。\n"
              "类型：Studio 录音棚（小房间，最自然）、Plate 板式（明亮的复古混响）、Hall 大厅（空间最大，适合抒情慢歌）。\n"
              "强度 0 ~ 100：说话时 20 ~ 40 就够，唱歌可以更高。",
    "popper": "数字防喷罩：减弱说「p」「b」这类字时的气流爆破声。\n"
              "怎么设最好：一直开着。离麦克风很近说话、没装海绵罩时尤其有用，对音质几乎没有影响。",
    "tone": "音色：负数偏暗（更温暖、低沉），正数偏亮（更清晰、通透），范围 -100 ~ +100，步进 10。\n"
            "怎么调最好：先放在 0（中性）。声音发闷、被键盘声盖住就往亮调（+10 ~ +30）；\n"
            "齿音「嘶嘶」刺耳、或者声音偏尖就往暗调（-10 ~ -30）。",
    "playback": "电脑声音（监听）：耳机插在 MV7+ 的耳机口上时，耳机里电脑声音（游戏、音乐、队友）的音量。\n"
                "和「麦克风监听」一起决定耳机里听到什么：那一项是自己的声音占多少，这一项是整体的电脑音量。\n"
                "只影响你自己听到的。耳机不是插在麦克风上（比如 Arctis 接的是基座）时，这项没有效果。",
    "reverb_where": "混响加在哪里：\n"
                    "· 关（推荐开黑、会议）：声音干净，像在安静的小房间说话。\n"
                    "· 输出：别人听到的、录下来的声音带混响，适合唱歌、直播营造氛围。\n"
                    "· 耳机监听：只有你从 MV7+ 耳机口里听到，不影响录音；唱歌时更舒服、更容易找准音。\n"
                    "· 输出 + 耳机：两边都有。",
    "reverb_style": "混响类型和强度：\n"
                    "· Studio 录音棚：小房间，最自然，说话推荐。\n"
                    "· Plate 板式：明亮的复古混响，适合人声、唱歌。\n"
                    "· Hall 大厅：空间最大，适合抒情慢歌。\n"
                    "强度 0 ~ 100：说话 20 ~ 40 就够，唱歌可以更高。混响「关」时这项不起作用。",
}

REVERB_WHERE = (("关", (False, False)), ("输出", (True, False)), ("耳机监听", (False, True)), ("输出 + 耳机", (True, True)))
REVERB_TYPE_NAMES = {"studio": "录音棚", "plate": "板式", "hall": "大厅"}


def tone_text(t) -> str:
    return "中性" if not t else f"{int(t):+d}"


def reverb_where_text(out, mon) -> str:
    return {(bool(a), bool(b)): n for n, (a, b) in REVERB_WHERE}[(bool(out), bool(mon))]


def set_tip(widget: QWidget, text: str, delay: int = 300) -> None:
    """设置卡片的悬停说明（Fluent 风格提示，多行）。"""
    widget.setToolTip(text)
    if not getattr(widget, "_tip_filter", None):
        widget._tip_filter = ToolTipFilter(widget, delay)
        widget.installEventFilter(widget._tip_filter)


def mic_processing_badges(st: dict) -> list:
    """声音处理一排徽章：开着的用强调色，关着的用灰色。"""
    def onoff(key, name, tip):
        v = st.get(key)
        return None if v is None else (f"{name} {'开' if v else '关'}", "accent" if v else "neutral", tip)
    auto = st.get("auto_level") == 1
    auto_note = "现在是自动电平：压缩器、限幅器只在手动模式下起作用，这里显示的是切回手动后的设置。\n\n"
    out = [onoff("denoiser", "降噪", MIC_TIPS["denoiser"])]
    if "compressor" in st:
        name = ["关", "轻", "中", "重"][st["compressor"]] if 0 <= st["compressor"] <= 3 else str(st["compressor"])
        out.append((f"压缩 {name}", "accent" if st["compressor"] and not auto else "neutral",
                    (auto_note if auto else "") + MIC_TIPS["compressor"]))
    lim = onoff("limiter", "限幅", (auto_note if auto else "") + MIC_TIPS["limiter"])
    out.append((lim[0], "neutral", lim[2]) if lim and auto else lim)
    if "high_pass" in st:
        hp = {0: "关", 1: "75 Hz", 2: "150 Hz"}.get(st["high_pass"], str(st["high_pass"]))
        out.append((f"低切 {hp}", "accent" if st["high_pass"] else "neutral", MIC_TIPS["high_pass"]))
    out.append(onoff("popper", "防喷", MIC_TIPS["popper"]))
    if "reverb_output" in st or "reverb_monitor" in st:
        where = [w for k, w in (("reverb_output", "输出"), ("reverb_monitor", "耳机")) if st.get(k) == 1]
        if where:
            kind_name = {0: "板式", 1: "大厅", 2: "录音棚"}.get(st.get("reverb_type"), "")
            out.append((f"混响 {kind_name} {st.get('reverb_intensity', '—')}（{'+'.join(where)}）", "accent", MIC_TIPS["reverb"]))
        else:
            out.append(("混响 关", "neutral", MIC_TIPS["reverb"]))
    if "tone" in st:
        t = st["tone"]
        out.append((f"音色 {t:+d}" if t else "音色 中性", "neutral", MIC_TIPS["tone"]))
    return [x for x in out if x]


class LevelMeter(QWidget):
    """麦克风音量条：-60 ~ 0 dB；浅色底上标出合适区间（-24 ~ -6 dB），填充颜色随音量变（合适绿 / 偏大黄 / 爆音红），带峰值保持刻度。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(180, 12)
        self.db = None
        self.hold = None
        self._hold_t = 0.0

    def set_level(self, db: float | None) -> None:
        import mic_test
        self.db = db
        now = time.monotonic()
        if db is not None and (self.hold is None or db >= self.hold or now - self._hold_t > 1.5):
            self.hold, self._hold_t = db, now
        if db is None:
            self.hold = None
        self.setToolTip("" if db is None else f"当前 {db:.0f} dB · 合适区间 {mic_test.GOOD_LOW:.0f} ~ {mic_test.GOOD_HIGH:.0f} dB")
        self.update()

    def paintEvent(self, e) -> None:
        import mic_test
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 2.5, self.width() - 1, self.height() - 5)
        rad = r.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("stroke"))
        p.drawRoundedRect(r, rad, rad)
        x = lambda db: r.left() + r.width() * mic_test.level_fraction(db)  # noqa: E731
        zone = QColor(tk.color("ok"))
        zone.setAlpha(60)
        p.setBrush(zone)
        p.drawRect(QRectF(x(mic_test.GOOD_LOW), r.top(), x(mic_test.GOOD_HIGH) - x(mic_test.GOOD_LOW), r.height()))
        if self.db is not None and self.db > mic_test.SILENT_DB:
            kind = "bad" if self.db >= mic_test.CLIP else "warn" if self.db > mic_test.GOOD_HIGH else "ok"
            col = themeColor() if self.db < mic_test.GOOD_LOW else tk.color(kind)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(r.left(), r.top(), max(r.height(), x(self.db) - r.left()), r.height()), rad, rad)
        if self.hold is not None and self.hold > mic_test.SILENT_DB:
            p.setBrush(tk.color("text2"))
            p.drawRect(QRectF(x(self.hold) - 1, 0, 2, self.height()))
        p.end()


class _RouteBridge(QObject):
    ready = Signal(object)


class RouteCard(QWidget):
    """「声音通道」：Windows 现在用哪个设备录音 / 放音，是否经过 Sonar，实际接到哪里；给出建议。只读，不改系统设置。"""
    playback_changed = Signal(str)
    DEMO = ({"input": "SteelSeries Sonar - Microphone ", "input_comm": "SteelSeries Sonar - Microphone ",
             "output": "SteelSeries Sonar - Gaming (Ste", "output_comm": "SteelSeries Sonar - Chat (Steel"},
            {"mode": "classic", "mic": "麦克风 (2- Shure MV7+)",
             "outputs": {"game": "耳机 (Arctis Nova Pro Wireless)", "chat": "耳机 (Arctis Nova Pro Wireless)"}})

    def __init__(self, demo: bool, parent=None) -> None:
        super().__init__(parent)
        self.demo = demo
        self._busy = False
        self.bridge = _RouteBridge(self)
        self.bridge.ready.connect(self._on_ready)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        btn = PushButton(FIF.SETTING, "声音设置", self)
        btn.setToolTip("打开 Windows 声音设置（改默认录音 / 播放设备）")
        btn.installEventFilter(ToolTipFilter(btn))
        btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:sound")))
        self.card = setting_card(FIF.CONNECT, "声音通道", None, btn, self)
        set_tip(self.card, "游戏和大多数程序用 Windows 的「默认」设备，Discord / QQ / Teams 这类语音软件用「通信」设备。\n"
                           "最好的设置：录音选 MV7+；如果用 GG Sonar 处理麦克风，就选「Sonar 麦克风」，\n"
                           "并在 Sonar 的麦克风通道里把输入设备选成 MV7+。播放用 Sonar 的游戏 / 聊天通道或你的耳机。\n"
                           "把鼠标停在每个徽章上看具体建议。Presto 只读取，不会改你的系统设置。")
        self.badges = card_badges(self.card)
        self.badges.set([("正在读取…", "neutral")])
        lay.addWidget(self.card)

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        bridge, demo = self.bridge, self.demo

        def work():
            import mic_test
            if demo:
                defaults, route, err = self.DEMO[0], self.DEMO[1], ""
            else:
                defaults, route, err = mic_test.default_devices(), None, ""
                if any("sonar" in (v or "").lower() for v in defaults.values()):
                    try:
                        import sonar
                        route = sonar.routing()
                    except Exception as e:  # noqa: BLE001  GG 没开
                        err = str(e)
            try:
                bridge.ready.emit(mic_test.advise_route(defaults, route, err))
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="audio-route").start()

    def _on_ready(self, advice: dict) -> None:
        self._busy = False
        self.badges.set(advice["badges"])
        self.playback_changed.emit(advice["playback"])

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()


class _MicTestBridge(QObject):
    level = Signal(object)      # 峰值 dB 或 None（出错）
    recorded = Signal(bytes)
    played = Signal(str)        # 放完（出错时带错误信息）


class MicTestCard(QWidget):
    """「测试麦克风」：实时音量条 + 录 5 秒回放。只录音、回放，不改麦克风设置；录音只在内存里。"""
    RECORD_SECONDS = 5

    def __init__(self, demo: bool, parent=None) -> None:
        super().__init__(parent)
        self.demo = demo
        self.tester = None
        self.state = "idle"          # idle / live / recording / playing
        self.peaks: list[tuple[float, float]] = []   # (时间, dB)，算最近 2 秒的最大峰值
        self.rec_peak = None
        self.playback = "系统默认播放设备"
        self._stop_play = threading.Event()
        self.bridge = _MicTestBridge(self)
        self.bridge.level.connect(self._on_level)
        self.bridge.recorded.connect(self._on_recorded)
        self.bridge.played.connect(self._on_played)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        box = QWidget(self)
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        self.db_lbl = caption("—", box)
        self.db_lbl.setFixedWidth(52)
        self.db_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.meter = LevelMeter(box)
        self.live_btn = PushButton(FIF.MICROPHONE, "监听音量", box)
        self.live_btn.setFixedWidth(116)
        self.live_btn.clicked.connect(self.toggle_live)
        self.rec_btn = PushButton(FIF.PLAY, f"录 {self.RECORD_SECONDS} 秒试听", box)
        self.rec_btn.setFixedWidth(128)
        self.rec_btn.clicked.connect(self.toggle_record)
        bl.addWidget(self.db_lbl)
        bl.addWidget(self.meter)
        bl.addSpacing(8)
        bl.addWidget(self.live_btn)
        bl.addWidget(self.rec_btn)
        self.card = setting_card(FIF.SPEAKERS, "测试麦克风", None, box, self)
        set_tip(self.card, "对着麦克风正常说话：音量条落在绿色区间就合适。\n"
                             f"「录 {self.RECORD_SECONDS} 秒试听」录完自动用系统默认播放设备回放，听听增益、降噪、压缩的效果。\n"
                             "录音只在内存里，不保存。")
        self.badges = card_badges(self.card)
        self.badges.set([("没在测试", "neutral")])
        lay.addWidget(self.card)
        self._timer = QTimer(self, interval=250, timeout=self._tick)  # 刷新结论 / 录音倒计时

    def set_playback(self, name: str) -> None:
        self.playback = name or "系统默认播放设备"
        base = self.card.toolTip().split("\n回放从：")[0]
        set_tip(self.card, base + f"\n回放从：{self.playback}")

    # ---- 控制 ----
    def _ensure_tester(self) -> bool:
        if self.tester is not None:
            return True
        if self.demo:
            self.tester = _DemoMicTester(self.bridge)
        else:
            try:
                import mic_test
                self.tester = mic_test.MicTester(on_level=self.bridge.level.emit, on_recorded=self.bridge.recorded.emit)
            except Exception as e:  # noqa: BLE001
                self.badges.set([("打不开麦克风", "bad", str(e))])
                return False
        tip = self.card.toolTip()
        if "\n录音用：" not in tip:
            set_tip(self.card, tip + f"\n录音用：{self.tester.device_name}")
        return True

    def toggle_live(self) -> None:
        if self.state == "live":
            self.stop()
            return
        if self.state != "idle" or not self._ensure_tester():
            return
        self.peaks.clear()
        self.tester.start()
        self._set_state("live")

    def toggle_record(self) -> None:
        if self.state in ("recording", "playing"):
            self.stop()
            return
        if not self._ensure_tester():
            return
        self.peaks.clear()
        self.rec_peak = None
        self.tester.start()
        self.tester.record(self.RECORD_SECONDS)
        self._rec_end = time.monotonic() + self.RECORD_SECONDS
        self._set_state("recording")

    def stop(self) -> None:
        self._stop_play.set()
        if self.tester is not None:
            self.tester.stop()
        self.meter.set_level(None)
        self.db_lbl.setText("—")
        self._set_state("idle")

    def hideEvent(self, e) -> None:  # 离开详情页 / 关窗口：停止录音，不占着麦克风
        super().hideEvent(e)
        if self.state != "idle":
            self.stop()

    def _set_state(self, st: str) -> None:
        self.state = st
        self.live_btn.setText("停止" if st == "live" else "监听音量")
        self.live_btn.setIcon(FIF.PAUSE if st == "live" else FIF.MICROPHONE)
        self.live_btn.setEnabled(st in ("idle", "live"))
        busy = st in ("recording", "playing")
        self.rec_btn.setText("停止" if busy else f"录 {self.RECORD_SECONDS} 秒试听")
        self.rec_btn.setIcon(FIF.PAUSE if busy else FIF.PLAY)
        self.rec_btn.setEnabled(st != "live")
        if st == "idle":
            self._timer.stop()
        else:
            self._timer.start()
        self._tick()

    # ---- 回调（界面线程） ----
    def _on_level(self, db) -> None:
        if db is None:
            err = getattr(self.tester, "error", "") or "录音出错"
            self.stop()
            self.badges.set([("打不开麦克风", "bad", err)])
            return
        if self.state not in ("live", "recording"):
            return
        now = time.monotonic()
        self.peaks.append((now, db))
        self.peaks = [x for x in self.peaks if now - x[0] <= 2.0]
        if self.state == "recording":
            self.rec_peak = db if self.rec_peak is None else max(self.rec_peak, db)
        self.meter.set_level(db)
        self.db_lbl.setText(f"{db:.0f} dB" if db > -60 else "静音")

    def _on_recorded(self, data: bytes) -> None:
        if self.state != "recording":
            return
        if self.tester is not None:
            self.tester.stop()  # 回放时不录，免得把喇叭声录进来
        self.meter.set_level(None)
        self.db_lbl.setText("—")
        self._set_state("playing")
        self._stop_play.clear()
        stop, bridge, demo = self._stop_play, self.bridge, self.demo

        def work():
            err = ""
            try:
                if demo:
                    stop.wait(1.0)
                else:
                    import mic_test
                    mic_test.play(data, stop)
            except Exception as e:  # noqa: BLE001
                err = str(e)
            try:
                bridge.played.emit(err)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="mic-playback").start()

    def _on_played(self, err: str) -> None:
        if self.state != "playing":
            return
        self._set_state("idle")
        if err:
            self.badges.set([("回放失败", "bad", err)])
            return
        self._show_verdict(self.rec_peak, prefix="录音")

    def _tick(self) -> None:
        if self.state == "recording":
            left = max(0, math.ceil(self._rec_end - time.monotonic()))
            self.badges.set([(f"正在录音 · {left} 秒", "accent", "对着麦克风正常说话")])
        elif self.state == "playing":
            self.badges.set([(f"正在回放 · {self.playback}", "accent", "用 Windows 默认播放设备回放刚才的录音")])
        elif self.state == "live":
            peak = max((d for _, d in self.peaks), default=None)
            if peak is None:
                self.badges.set([("正在监听", "accent")])
            else:
                self._show_verdict(peak, prefix="")

    def _show_verdict(self, peak, prefix: str) -> None:
        import mic_test
        if peak is None:
            self.badges.set([("没有录到声音", "warn")])
            return
        text, kind, tip = mic_test.judge(peak)
        self.badges.set([((prefix + "：" if prefix else "") + text, kind, tip),
                         (f"峰值 {peak:.0f} dB", "neutral", f"合适区间 {mic_test.GOOD_LOW:.0f} ~ {mic_test.GOOD_HIGH:.0f} dB")])


class _DemoMicTester:
    """演示模式：不碰真麦克风，按说话的节奏造音量。"""
    device_name = "演示（没有真的录音）"
    error = ""

    def __init__(self, bridge: _MicTestBridge) -> None:
        self.bridge = bridge
        self.timer = QTimer(interval=50, timeout=self._emit)
        self.t0 = time.monotonic()
        self.rec_left = 0.0

    def start(self) -> None:
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()
        self.rec_left = 0

    def record(self, seconds: float) -> None:
        self.rec_left = seconds

    def _emit(self) -> None:
        t = time.monotonic() - self.t0
        db = -14 + 6 * math.sin(t * 7) * math.sin(t * 1.3) - (30 if math.sin(t * 1.3) < -0.6 else 0)
        self.bridge.level.emit(db)
        if self.rec_left > 0:
            self.rec_left -= 0.05
            if self.rec_left <= 0:
                self.bridge.recorded.emit(b"\x00\x00" * 4800)


class _ChainBridge(QObject):
    level = Signal(str, object)   # "raw" / "out"，dB 或 None（出错）
    sonar = Signal(object)        # Sonar 麦克风处理（dict），读不到为 None


class ChainCard(QWidget):
    """「通话链路检测」：同时测 MV7+ 原始声音和游戏 / 语音软件实际拿到的声音（通常经过 Sonar），
    差距大时指出原因（ClearCast 降噪、噪声门），说话音量不合适时给出增益建议（点了才改）。只录音算音量，不存录音。"""
    SECONDS = 10
    suggest_gain = Signal(float)

    def __init__(self, demo: bool, gain_state, parent=None) -> None:
        super().__init__(parent)
        self.demo = demo
        self.gain_state = gain_state    # () → (增益 dB 或 None, 是否自动电平)
        self.tester = None
        self.running = False
        self.sonar_proc = None
        self.suggested = None
        self.bridge = _ChainBridge(self)
        self.bridge.level.connect(self._on_level)
        self.bridge.sonar.connect(self._on_sonar)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        box = QWidget(self)
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.meters, self.db_lbls = {}, {}
        for tag, name in (("raw", "麦克风"), ("out", "游戏")):
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl = caption(name, box)
            lbl.setFixedWidth(40)
            lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            m = LevelMeter(box)
            d = caption("—", box)
            d.setFixedWidth(44)
            d.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(lbl)
            row.addWidget(m)
            row.addWidget(d)
            col.addLayout(row)
            self.meters[tag], self.db_lbls[tag] = m, d
        bl.addLayout(col)
        bl.addSpacing(8)
        self.fix_btn = PushButton(FIF.MICROPHONE, "", box)
        self.fix_btn.setFixedWidth(156)
        self.fix_btn.clicked.connect(self._apply_fix)
        self.fix_btn.hide()
        self.run_btn = PrimaryPushButton(FIF.PLAY, f"检测 {self.SECONDS} 秒", box)
        self.run_btn.setFixedWidth(128)
        self.run_btn.clicked.connect(self.toggle)
        bl.addWidget(self.fix_btn)
        bl.addWidget(self.run_btn)
        self.card = setting_card(FIF.PHONE, "通话链路检测", None, box, self)
        set_tip(self.card, "队友听不清你？点「检测」后正常说几句话。\n"
                             "同时测两路：「麦克风」是 MV7+ 收到的原始声音，「游戏」是游戏 / 语音软件实际拿到的声音\n"
                             "（Windows 的通信录音设备，用 Sonar 时就是 Sonar 麦克风）。\n"
                             "两路差不多就说明链路正常；「游戏」明显更小，通常是 Sonar 的 ClearCast 降噪或噪声门压掉了。\n"
                             "说话音量偏小 / 偏大时给出建议增益，点按钮才会改（存成全局设置）。只算音量，不保存录音。")
        self.badges = card_badges(self.card)
        self.badges.set([("没在检测", "neutral", "点「检测」后对着麦克风正常说几句话")])
        lay.addWidget(self.card)
        self._timer = QTimer(self, interval=250, timeout=self._tick)

    # ---- 控制 ----
    def toggle(self) -> None:
        if self.running:
            self.stop()
            self.badges.set([("已停止", "neutral")])
            return
        self.start()

    manual_started = Signal()  # 手动检测开始：后台的自动检查让出麦克风

    def start(self) -> None:
        self.manual_started.emit()
        self.fix_btn.hide()
        self.suggested = None
        self.sonar_proc = None
        if self.demo:
            self.tester = _DemoChainTester(self.bridge)
        else:
            try:
                import mic_test
                self.tester = mic_test.ChainTester(on_level=self.bridge.level.emit)
            except Exception as e:  # noqa: BLE001
                self.badges.set([("打不开麦克风", "bad", str(e))])
                return
        t = self.tester
        tip = self.card.toolTip().split("\n\n本机：")[0]
        set_tip(self.card, tip + f"\n\n本机：麦克风 = {t.raw_name}；游戏 = {t.out_name}"
                + ("（游戏直接用 MV7+，没有中间处理）" if t.same else ""))
        self._fetch_sonar("sonar" in t.out_name.lower())
        t.start()
        self.running = True
        self._end = time.monotonic() + self.SECONDS
        self.run_btn.setText("停止")
        self.run_btn.setIcon(FIF.PAUSE)
        self._timer.start()
        self._tick()

    def stop(self) -> None:
        self._timer.stop()
        if self.tester is not None:
            self.tester.stop()
        self.running = False
        self.run_btn.setText(f"检测 {self.SECONDS} 秒")
        self.run_btn.setIcon(FIF.PLAY)
        for tag in self.meters:
            self.meters[tag].set_level(None)
            self.db_lbls[tag].setText("—")

    def hideEvent(self, e) -> None:  # 离开详情页：停止，不占着麦克风
        super().hideEvent(e)
        if self.running:
            self.stop()
            self.badges.set([("没在检测", "neutral")])

    def _fetch_sonar(self, uses_sonar: bool) -> None:
        bridge, demo = self.bridge, self.demo

        def work():
            proc = None
            if demo:
                proc = {"name": "Deep Voice", "clearcast": {"enabled": True, "value": 0.9},
                        "noise_gate": {"enabled": False, "value": -60}}
            elif uses_sonar:
                try:
                    import sonar
                    proc = sonar.mic_processing()
                except Exception:  # noqa: BLE001  GG 没开：只比较两路音量
                    proc = None
            try:
                bridge.sonar.emit(proc)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="sonar-mic").start()

    # ---- 回调（界面线程） ----
    def _on_sonar(self, proc) -> None:
        self.sonar_proc = proc

    def _on_level(self, tag: str, db) -> None:
        if not self.running:
            return
        if db is None:
            err = getattr(self.tester, "error", "") or "录音出错"
            self.stop()
            self.badges.set([("打不开录音设备", "bad", err)])
            return
        tags = ("raw", "out") if getattr(self.tester, "same", False) else (tag,)
        for t in tags:
            self.meters[t].set_level(db)
            self.db_lbls[t].setText(f"{db:.0f} dB" if db > -60 else "静音")

    def _tick(self) -> None:
        if not self.running:
            return
        left = self._end - time.monotonic()
        if left > 0:
            self.badges.set([(f"正在检测 · {math.ceil(left)} 秒", "accent", "对着麦克风正常说几句话")])
            return
        t = self.tester
        self.stop()
        self.show_result(t.raw, t.out, t.same)

    def show_result(self, raw: list, out: list, same: bool, prefix: tuple = ()) -> dict:
        import mic_test
        gain, auto = self.gain_state()
        res = mic_test.chain_verdict(raw, out, same_device=same, gain=gain, auto_level=auto, sonar=self.sonar_proc)
        self.badges.set(list(prefix) + res["badges"])
        self.suggested = res["suggest_gain"]
        if self.suggested is not None:
            self.fix_btn.setText(f"增益改 {self.suggested:g} dB")
            set_tip(self.fix_btn, f"把 MV7+ 的增益从 {gain:g} dB 调到 {self.suggested:g} dB（手动增益），存成全局设置，所有场景都用。\n"
                                  "调完再检测一次确认。")
            self.fix_btn.show()
        return res

    def show_auto(self, info: dict) -> dict:
        """进游戏时自动检查的结果：显示在这张卡上（第一枚徽章标明是自动检查），返回 chain_verdict 的结论。"""
        if self.running:
            self.stop()
        self.fix_btn.hide()
        self.suggested = None
        self.sonar_proc = info.get("sonar")
        tip = f"进入「{info['scene']}」后自动检查（{info['exe']}）：后台听了一会儿你说话，只算音量，不保存录音"
        return self.show_result(info["raw"], info["out"], info["same"],
                                prefix=((f"自动检查 {info['when']}", "accent", tip),))

    def _apply_fix(self) -> None:
        if self.suggested is None:
            return
        v = self.suggested
        self.suggest_gain.emit(v)
        self.fix_btn.hide()
        self.suggested = None
        self.badges.set([(f"增益已调到 {v:g} dB", "ok", "已存成全局设置"), ("再检测一次确认", "neutral")])


class _DemoChainTester:
    """演示模式：不碰真麦克风；「游戏」那一路比原始声音小 18 dB（模拟 Sonar ClearCast 压掉声音）。"""
    raw_name = "演示 MV7+"
    out_name = "演示 Sonar 麦克风"
    same = False
    error = ""

    def __init__(self, bridge: _ChainBridge) -> None:
        self.bridge = bridge
        self.raw, self.out = [], []
        self.timer = QTimer(interval=50, timeout=self._emit)
        self.t0 = time.monotonic()

    def start(self) -> None:
        self.raw.clear()
        self.out.clear()
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()

    def _emit(self) -> None:
        t = time.monotonic() - self.t0
        db = -32 + 4 * math.sin(t * 7) - (3 if math.sin(t * 1.3) < -0.6 else 0)  # 一直在说话、音量偏小（-39 ~ -28 dB）
        out = max(-60.0, db - 18)
        self.raw.append(db)
        self.out.append(out)
        self.bridge.level.emit("raw", db)
        self.bridge.level.emit("out", out)


class _AutoCheckBridge(QObject):
    game = Signal(object, str, bool)  # 场景, 进程名, 是不是游戏（后台线程判断）
    sonar = Signal(object)            # Sonar 麦克风处理（dict 或 None）


class MicAutoCheck(QObject):
    """进游戏时自动检查麦克风（设置 ui.mic_autocheck，默认开）：切到游戏场景、等加载完（AUTO_DELAY），
    在后台同时听 MV7+ 原始声音和游戏拿到的声音，攒够几秒说话就用通话链路检测的规则下结论；
    只在有问题（游戏拿到的明显变小 / 偏小 / 爆音）时弹一张不抢焦点的提示。只读：不改麦克风、不改 Sonar，不保存录音。
    同一个游戏 AUTO_COOLDOWN 内只查一次；手动检测、暂停监控、离开那个场景都会让它停下。"""
    finished = Signal(object)  # {"scene", "exe", "when", "raw", "out", "same", "sonar"}

    def __init__(self, app: "MainWindow") -> None:
        super().__init__(app)
        self.app = app
        self.tester = None
        self.scene = None
        self.exe = ""
        self.sonar_proc = None
        self.checked: dict[str, float] = {}  # 进程名 → 上次开始检查的时刻（monotonic）
        self._t0 = 0.0
        self.bridge = _AutoCheckBridge(self)
        self.bridge.game.connect(self._on_game)
        self.bridge.sonar.connect(lambda p: setattr(self, "sonar_proc", p))
        self._wait = QTimer(self, singleShot=True, timeout=self._begin)
        self._poll = QTimer(self, interval=1000, timeout=self._tick)

    @property
    def busy(self) -> bool:
        return self.tester is not None or self._wait.isActive()

    def _enabled(self) -> bool:
        ctl = self.app.ctl
        return bool(self.app.ui.get("mic_autocheck", True)) and not ctl.demo and ctl.running

    def on_switch(self, scene, exe: str) -> None:
        """场景切换后调用（界面线程）。"""
        import mic_test
        if self.busy or not self._enabled() or scene.name == "默认" or not exe or self.app.ctl.pinned_name:
            return
        if time.monotonic() - self.checked.get(exe, -1e12) < mic_test.AUTO_COOLDOWN:
            return
        applier = self.app.ctl.applier
        matched = bool(getattr(applier, "_game_cfg", None))
        bridge = self.bridge

        def work():
            try:
                path = process_paths().get(exe, "")
                game = (scene.name == core.AUTO_GAME_NAME or mic_test.is_game(exe, path, matched)
                        or bool(path and game_detector().detect(exe, path) == "store"))  # Windows 游戏记录
            except Exception:  # noqa: BLE001
                game = False
            try:
                bridge.game.emit(scene, exe, game)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="mic-auto-game").start()

    def _on_game(self, scene, exe: str, game: bool) -> None:
        import mic_test
        if not game or self.busy or self.app.ctl.current_scene is not scene:
            return
        self.scene, self.exe = scene, exe
        self._wait.start(int(mic_test.AUTO_DELAY * 1000))

    def _still_here(self) -> bool:
        return self._enabled() and self.app.ctl.current_scene is self.scene and not self.app.devices.mic_card.chain.running

    def _begin(self) -> None:
        import mic_test
        if not self._still_here():
            return self.cancel()
        self.checked[self.exe] = time.monotonic()  # 打不开麦克风也算查过：别每次切回来都试
        try:
            t = mic_test.ChainTester()
        except Exception as e:  # noqa: BLE001  没插 MV7+ 等：安静跳过
            log.debug("自动检查麦克风跳过：%s", e)
            return self.cancel()
        self.tester, self.sonar_proc = t, None
        if "sonar" in t.out_name.lower():
            bridge = self.bridge

            def work():
                try:
                    import sonar
                    proc = sonar.mic_processing()
                except Exception:  # noqa: BLE001
                    proc = None
                try:
                    bridge.sonar.emit(proc)
                except RuntimeError:
                    pass
            threading.Thread(target=work, daemon=True, name="mic-auto-sonar").start()
        t.start()
        self._t0 = time.monotonic()
        self._poll.start()
        log.info("进入「%s」：后台检查麦克风（等你说几句话，只算音量）", self.scene.name)

    def _tick(self) -> None:
        import mic_test
        t = self.tester
        if t is None:
            return self._poll.stop()
        if t.error or not self._still_here():
            if t.error:
                log.info("自动检查麦克风停止：%s", t.error)
            return self.cancel()
        if mic_test.speech_windows(list(t.raw)) >= mic_test.AUTO_SPEECH:
            info = {"scene": self.scene.name, "exe": self.exe, "when": time.strftime("%H:%M"),
                    "raw": list(t.raw), "out": list(t.out), "same": t.same, "sonar": self.sonar_proc}
            self.cancel()
            self.finished.emit(info)
        elif time.monotonic() - self._t0 > mic_test.AUTO_LISTEN:
            log.info("自动检查麦克风：%d 秒内没听到说话，这次不查了", mic_test.AUTO_LISTEN)
            self.cancel()

    def cancel(self) -> None:
        self._wait.stop()
        self._poll.stop()
        if self.tester is not None:
            try:
                self.tester.stop()
            except Exception:  # noqa: BLE001
                pass
        self.tester = None


def motiv_running() -> str:
    """Shure 自己的 MOTIV 软件（MOTIV Mix.exe / ShurePlus MOTIV.exe）在运行时返回进程名，没运行返回 ""。只读进程列表。"""
    return next((n for n in process_paths() if "motiv" in n), "")


class MicCard(ImageMixin, QWidget):
    """Shure MV7+ 详情：全局麦克风设置（改了立即生效、退出后保留）+ 声音处理读数 + 声音通道 + 测试麦克风 + 外观。
    全局设置存在「默认」场景里（场景默认继承它）；读数来自设备扫描（打开主界面 / 点刷新时读一次）。"""
    edit_global = Signal(str, object)
    _motiv_found = Signal(bool)  # 后台线程 → 界面
    img_source = img_stem = "mic"  # 产品图：舒尔中国官网；显示在顶部瓦片、概览、设备连接卡片

    def __init__(self, ctl: Controller, parent=None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        self.info: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(tk.S1)
        # 顶部和其他设备一样：左边打光的产品图，右边名字 / 状态徽章 / 读数（2026-12-08）
        self.art = DeviceArt("mic", self, "mic", w=tk.DETAIL_ART_W, h=tk.DETAIL_ART_H)
        hero, mid = detail_hero(self, self.art, "Shure · 我的麦克风", self)
        lay.addLayout(hero)
        mid.addWidget(SubtitleLabel("Shure MV7+", self))
        self.head_badges = BadgeRow(self)
        self.head_badges.setContentsMargins(0, 0, 0, 0)
        mid.addSpacing(2)
        mid.addWidget(self.head_badges)
        mid.addSpacing(10)
        facts = QHBoxLayout()
        facts.setSpacing(0)
        self.v_gain = FactTile("增益", self)
        self.v_monitor = FactTile("耳机监听", self)
        self.v_denoise = FactTile("降噪", self)
        self.v_comp = FactTile("压缩器", self)
        for t in (self.v_gain, self.v_monitor, self.v_denoise, self.v_comp):
            t.setText("—")
            facts.addWidget(t, 1)
        mid.addLayout(facts)
        mid.addSpacing(12)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新", self)
        self.refresh_btn.clicked.connect(ctl.scan_devices)
        btns.addWidget(self.refresh_btn)
        btns.addSpacing(8)
        self.updated = fit_caption(self)
        btns.addWidget(self.updated, 1)
        btns.addStretch()
        mid.addLayout(btns)
        mid.addStretch()
        self.default: dict = {}
        self.scenes: list = []
        # MOTIV 开着时才出现：它和 Presto 会互相覆盖麦克风设置
        self.motiv = WarnBar("MOTIV Mix 正在运行", "会和 Presto 互相覆盖麦克风设置，请先退出它", self)
        self.motiv.hide()
        lay.addSpacing(tk.S2)
        lay.addWidget(self.motiv)
        self.motiv_timer = QTimer(self)
        self.motiv_timer.setInterval(5000)  # 页面开着时每 5 秒看一次
        self.motiv_timer.timeout.connect(self.check_motiv)
        self._motiv_busy = False
        self._motiv_found.connect(self._on_motiv)
        # 最常用的放最上面：现在的状态 + 检测工具；调节项在下面按用途分三组
        self._head(lay, "状态与检测")
        self.c_proc = setting_card(FIF.MIX_VOLUMES, "当前声音处理", None, QWidget(self), self)
        set_tip(self.c_proc, "麦克风现在的声音处理（读自设备）。把鼠标停在每个徽章上看它是做什么的、怎么设最好。\n"
                             "下面的全局设置都能改；单个场景想不一样，到「场景」页单独设置。")
        self.b_proc = card_badges(self.c_proc)
        lay.addWidget(self.c_proc)
        self.route = RouteCard(ctl.demo, self)
        lay.addWidget(self.route)
        self.chain = ChainCard(ctl.demo, self._gain_state, self)
        self.chain.suggest_gain.connect(self._apply_gain)
        lay.addWidget(self.chain)
        self.test = MicTestCard(ctl.demo, self)
        lay.addWidget(self.test)
        self.route.playback_changed.connect(self.test.set_playback)
        self.micc = MicControls(self, lay.addWidget, self._edit_global,
                                section=lambda key, title: self._head(lay, title, self.GLOBAL_HINT if key == "basic" else ""))
        self._head(lay, "外观")
        lay.addWidget(image_card(self, "mic", self))
        self.reset_btn.setVisible(custom_device_image("mic") is not None)
        ctl.other_devices.connect(self.on_info)

    GLOBAL_HINT = "所有场景都用，可按场景覆盖"

    def _head(self, lay, title: str, hint: str = "") -> StrongBodyLabel:
        h = StrongBodyLabel(self)
        h.setTextFormat(Qt.RichText)
        h.setText(head_text(title, hint))
        h.setContentsMargins(0, tk.SECTION_GAP - tk.S1, 0, tk.S1)
        lay.addWidget(h)
        return h

    def check_motiv(self) -> None:
        """MOTIV 在运行就显示提醒条（演示模式不查）。查进程列表约 20 毫秒，放后台线程，免得音量条卡一下。"""
        if self.ctl.demo:
            self.motiv.hide()
            return
        if self._motiv_busy:
            return
        self._motiv_busy = True

        def work():
            try:
                found = bool(motiv_running())
            except Exception:  # noqa: BLE001  查不到就当没运行
                found = False
            try:
                self._motiv_found.emit(found)
            except RuntimeError:  # 窗口已经关了
                pass
        threading.Thread(target=work, daemon=True, name="motiv-check").start()

    def _on_motiv(self, found: bool) -> None:
        self._motiv_busy = False
        self.motiv.setVisible(found)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.check_motiv()
        self.motiv_timer.start()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.motiv_timer.stop()

    def load_global(self, default: dict, scenes: list) -> None:
        """全局设置（默认场景）和各场景，用来显示「全局 / 不修改」和「N 个场景单独设置」。"""
        self.default, self.scenes = default, scenes
        self.micc.load(default, default)
        self._refresh_badges()

    def _edit_global(self, key: str, value) -> None:
        self.edit_global.emit(key, value)

    def _gain_state(self) -> tuple:
        """（麦克风现在的增益 dB 或 None，是否自动电平）：读数优先，没读数用全局设置。"""
        st = self.state() or {}
        if "gain" in st:
            return st["gain"] / 100, st.get("auto_level") == 1
        g = self.default.get("mic_gain")
        return (float(g) if g is not None else None), self.default.get("mic_auto_level") is True

    def _apply_gain(self, db: float) -> None:
        """「通话链路检测」的建议增益：手动增益 + 这个值，存成全局设置（立即生效）。"""
        self.edit_global.emit("mic_auto_level", False)
        self.edit_global.emit("mic_gain", int(db) if db == int(db) else db)

    def _origin(self, key: str, fmt) -> tuple | None:
        """全局设置了这一项：「全局」；没设置不放徽章（右边控件已经写着「不修改」）。"""
        if key in self.default:
            return ("全局", "accent", "所有场景都用这个值；场景页里单独设置的场景会覆盖它。退出 Presto 后保留")
        return None

    def _refresh_badges(self) -> None:
        st = self.state() or {}
        live = {} if "error" in st else st
        cur = {}
        if live:
            cur["mic_gain"] = "自动电平" if live.get("auto_level") == 1 else (
                f"{live['gain'] / 100:g} dB" if "gain" in live else None)
            cur["mic_monitor_mix"] = f"{live['monitor_mix']}%" if "monitor_mix" in live else None
            onoff = lambda k: None if k not in live else ("开" if live[k] else "关")  # noqa: E731
            cur["mic_denoiser"], cur["mic_limiter"] = onoff("denoiser"), onoff("limiter")
            cur["mic_compressor"] = {0: "关", 1: "轻", 2: "中", 3: "重"}.get(live.get("compressor"))
            cur["mic_high_pass"] = {0: "关", 1: "75 Hz", 2: "150 Hz"}.get(live.get("high_pass"))
            cur["mic_playback"] = f"{live['playback']}%" if "playback" in live else None
            cur["mic_popper"] = onoff("popper")
            cur["mic_tone"] = tone_text(live["tone"]) if "tone" in live else None
            if "reverb_output" in live and "reverb_monitor" in live:
                cur["mic_reverb_output"] = reverb_where_text(live["reverb_output"], live["reverb_monitor"])
            if "reverb_type" in live:
                rt = core.MIC_REVERB_TYPES[live["reverb_type"]] if 0 <= live["reverb_type"] <= 2 else ""
                cur["mic_reverb_type"] = f"{REVERB_TYPE_NAMES.get(rt, '')} {live.get('reverb_intensity', '')}".strip()
        extra = {}
        groups = {"mic_gain": ("mic_gain", "mic_auto_level"),
                  "mic_reverb_output": ("mic_reverb_output", "mic_reverb_monitor"),
                  "mic_reverb_type": ("mic_reverb_type", "mic_reverb_intensity")}
        for key in ("mic_gain", "mic_monitor_mix", "mic_playback", "mic_denoiser", "mic_compressor", "mic_limiter",
                    "mic_high_pass", "mic_popper", "mic_tone", "mic_reverb_output", "mic_reverb_type"):
            bits = []
            if cur.get(key):
                bits.append((f"现在 {cur[key]}", "neutral", "麦克风现在的设置（读自设备）"))
            keys = groups.get(key, (key,))
            over = [sc.get("name", "") for sc in self.scenes if any(k in sc for k in keys)]
            if over:
                bits.append((f"{len(over)} 个场景单独设置", "neutral", "这些场景用自己的设置：" + "、".join(over)))
            extra[key] = bits
        self.micc.update_badges(self._origin, self.default, extra)

    def state(self) -> dict | None:
        """MV7+ 的读数；没插（扫描里没有）返回 None。"""
        for g in self.info.get("groups", []):
            if g.get("driver") == "shure_mv7":
                return g.get("details") or {"error": "还没读取"}
        return None

    def on_info(self, info: dict) -> None:
        self.info = info
        st = self.state()
        if st is None:
            return
        if "error" in st:
            self.head_badges.set([("读取失败", "bad", st["error"])])
            return
        errs = st.get("errors") or {}
        self.v_gain.setText("自动" if st.get("auto_level") == 1 else
                            f"{st['gain'] / 100:g} dB" if "gain" in st else "—")
        self.v_monitor.setText(f"{st['monitor_mix']}%" if "monitor_mix" in st else "—")
        self.v_denoise.setText("—" if "denoiser" not in st else ("开" if st["denoiser"] else "关"))
        self.v_comp.setText({0: "关", 1: "轻", 2: "中", 3: "重"}.get(st.get("compressor"), "—"))
        if info.get("time"):
            self.updated.setText(f"更新于 {info['time']}")
        self.head_badges.set([("已连接", "ok"),
                              (f"固件 {st['firmware']}", "neutral") if st.get("firmware") else None,
                              ("已静音", "warn", "麦克风上的静音键开着") if st.get("mute") == 1 else None,
                              (f"{len(errs)} 项没读到", "warn", "、".join(errs)) if errs else None])
        self.b_proc.set(mic_processing_badges(st))
        self._refresh_badges()


class DevicesPage(QWidget):
    """「设备」：所有设备的瓦片 + 每台设备的详情页（面包屑返回）。鼠标 / 耳机详情都归它管。"""
    changed = Signal()

    def __init__(self, ctl: Controller, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("devices")
        self.ctl = ctl
        from PySide6.QtWidgets import QStackedWidget
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(self)
        root.addWidget(self.stack)

        self.list_page = Page("devicesList", "设备", "", self)
        self.grid = TileGrid(3, self.list_page.view)
        self.grid.opened.connect(self.open_detail)
        self.list_page.vbox.addWidget(self.grid)
        self.other_mice = caption("", self.list_page.view)
        self.other_mice.setWordWrap(True)
        self.other_mice.hide()
        self.list_page.vbox.addWidget(self.other_mice)
        self.list_page.vbox.addStretch()
        self.stack.addWidget(self.list_page)
        self.other_text = ""

        self.mouse_cards: dict[str | None, MouseCard] = {}
        self.details: dict[str, Page] = {}
        self._mouse_card(None)  # 读到设备前先放一张
        self.headset_card = HeadsetCard(ctl)
        self._add_detail("headset", self.headset_card, "Arctis Nova Pro")
        self.keyboard_card = KeyboardCard(ctl)
        self._add_detail("keyboard", self.keyboard_card, "八宝 60 HE")
        self.rakka_card = KeyboardCard(ctl, stem="rakka", brand="Rakka · 我的键盘", model="Rakka 60 Atlas",
                                       count=6, signal=ctl.rakka_info, reader=ctl.read_rakka, has_rate=False,
                                       profile_key="rakka_profile")
        self._add_detail("rakka", self.rakka_card, "Rakka 60 Atlas")
        self.mic_card = MicCard(ctl)
        self._add_detail("mic", self.mic_card, "Shure MV7+")
        self.gamepad_card = GamepadCard(ctl)
        self._add_detail("gamepad", self.gamepad_card, "手柄")
        self.other_card = OtherDevicesCard(ctl)
        self._add_detail("others", self.other_card, "其他外设")
        ctl.other_devices.connect(lambda _: self.changed.emit())
        ctl.rakka_info.connect(lambda _: self.changed.emit())
        ctl.gamepad_info.connect(lambda _: self.changed.emit())
        ctl.mouse_info.connect(self.on_mouse_info)
        ctl.headset_info.connect(lambda _: self.changed.emit())
        ctl.keyboard_info.connect(lambda _: self.changed.emit())
        self.changed.connect(self._refresh_tiles)

    # ---- 详情页 ----
    def _add_detail(self, key: str, card: QWidget, title: str) -> None:
        page = Page(f"detail-{key}", title, "", self)
        page.setAccessibleDescription(title)
        # 上面一排设备 = 横过来的竖条：选中的那块和下面的面板连成一体
        page.selector = DeviceStrip(0, page)
        page.selector.opened.connect(self.open_detail)
        page.set_rail(page.selector)
        page.extra_mice = caption("", page.view)
        page.extra_mice.setWordWrap(True)
        page.extra_mice.hide()
        page.vbox.addWidget(page.extra_mice)
        card.setParent(page.view)
        page.vbox.addWidget(card)
        page.vbox.addStretch(1)  # 带权重：窗口高时空白都在最下面，不会把头图撑高
        self._lift_head(page, card)
        plain_rows(page.view)
        self.details[key] = page
        self.stack.addWidget(page)

    @staticmethod
    def _lift_head(page: "Page", card: QWidget) -> None:
        """详情里原来的名字、品牌、改名按钮搬到页面标题区：名字是大标题，品牌写第二行。"""
        hero = getattr(card, "hero_panel", None)
        if hero is not None:
            brow = hero.info.itemAt(0).widget()
            page.sub.setText(brow.text())
            page.back.right, page.back.brand = 220, lambda: hero.brand
            brow.hide()
            if hasattr(card, "eyebrow"):
                card.eyebrow = page.sub
        name = card.findChild(SubtitleLabel)
        if name is not None:
            name.hide()
        if hasattr(card, "rename_btn"):
            page.title_row.insertWidget(1, card.rename_btn)
        if isinstance(card, OtherDevicesCard):  # 没有品牌行：几台、刷新、复制放在第二行
            page.title_row.insertWidget(0, card.summary)
            page.title_row.addWidget(card.refresh_btn)
            page.title_row.addWidget(card.copy_btn)

    def _set_crumb_title(self, key: str, title: str) -> None:
        page = self.details.get(key)
        if page is not None:
            page.setAccessibleDescription(title)
            page.set_title(title)

    def open_detail(self, key: str) -> None:
        page = self.details.get(key) or self.details.get("headset")  # Sonar 没有单独详情：打开耳机
        if page is None:
            return
        self._selected_key = key if key in self.details or key == "sonar" else "headset"
        prev = QApplication.focusWidget()
        old = self.stack.currentWidget()
        from_rect = old.selector.sel_rect() if hasattr(old, "selector") else None
        shot = FadeOver.take(old.viewport()) if old is not page and hasattr(old, "selector") else None
        self.stack.setCurrentWidget(page)
        for candidate in self.details.values():
            for item_key, tile in candidate.selector.tiles.items():
                tile.set_selected(item_key == self._selected_key)
        # 每个详情页有自己的一排瓦片：点了旧页上的瓦片，旧页一藏起来 Qt 就把焦点交给新页的第一个瓦片，
        # 看着像选中了两个。焦点原来在瓦片上时，交给新页里选中的那一个。
        if old is not page and from_rect is not None:  # 每页一排标签、位置一样：新页的选中块从旧位置滑过来
            page.selector.slide_from(from_rect)
            order = list(page.selector.tiles)
            keys = [next((k for k, p in self.details.items() if p is x), "") for x in (old, page)]
            turn = (order.index(keys[1]) > order.index(keys[0])) * 2 - 1 if all(k in order for k in keys) else 0
            page.back.old, page.back.turn = old.back.name, turn  # 大标题也从旧名字滑过来
            page.back.flow.to(1.0, start=0.0)
            win = self.window()
            if hasattr(win, "reveal_page") and self.isVisible():
                win.reveal_page(page, delay=tk.T_FAST)  # 换设备：旧的先淡掉一拍，详情里的各块再依次飞入
            if shot is not None:
                FadeOver(page.viewport(), shot, quick=True)
        if isinstance(prev, DeviceTile):
            target = page.selector.tiles.get(self._selected_key)
            if target is not None:
                target.setFocus(Qt.OtherFocusReason)
        page.verticalScrollBar().setValue(0)

    def show_list(self) -> None:
        # 设备总览本身已经有选择器；默认展开当前鼠标，不留下只有入口的空页。
        active = self.active_mouse()
        key = f"mouse:{active.key}" if active is not None else next(iter(self.details), "headset")
        self.open_detail(key)

    def _mouse_card(self, key):
        card = self.mouse_cards.get(key)
        if card is None:
            card = MouseCard(self.ctl, key)
            self.mouse_cards[key] = card
            self._add_detail(f"mouse:{key}", card, "鼠标")
            win = self.window()
            if hasattr(win, "open_measure"):
                card.measure_requested.connect(win.open_measure)
        return card

    def _drop_card(self, key) -> None:
        self.mouse_cards.pop(key)
        page = self.details.pop(f"mouse:{key}")
        if self.stack.currentWidget() is page:
            self.stack.setCurrentWidget(self.list_page)
        self.stack.removeWidget(page)
        page.deleteLater()

    # ---- 数据 ----
    def on_mouse_info(self, info: dict) -> None:
        devices = info.get("devices")
        if not devices:  # 出错 / 没找到：只留一张卡片显示原因
            for k in [k for k in self.mouse_cards if k is not None]:
                self._drop_card(k)
            self._mouse_card(None).on_info(info)
            self.other_text = ""
            self.other_mice.setText("")
            self.other_mice.hide()
            self.changed.emit()
            return
        if None in self.mouse_cards:
            self._drop_card(None)
        win = self.window()
        ident = win.ident if hasattr(win, "ident") else (lambda d: d["key"])
        raw = win.raw_mouse_id if hasattr(win, "raw_mouse_id") else (lambda d: d["key"])
        ui = getattr(win, "ui", {})
        visible, hidden = split_mice(devices)
        self._track_runtime(devices, ident)
        keys = [ident(d) for d in visible]
        for k in [k for k in self.mouse_cards if k not in keys]:
            self._drop_card(k)  # 拔掉 / 不在用的 / 接收器换了配对的鼠标
        for d in visible:
            self._mouse_card(ident(d)).on_info({**d, "raw_id": raw(d), "time": info.get("time"),
                                                "demo": info.get("demo")})
        # 其余已连接但没在用的：底部一行带过（数据线连接的可在设置里隐藏）
        bits = []
        names = ui.get("mouse_names", {})
        for d in hidden:
            if ident(d) in keys:
                continue  # 同一只鼠标的另一种连接方式（例如接收器 + 数据线）
            if d.get("wired") and not ui.get("show_cable_mice", True):
                continue
            name = names.get(ident(d), "") or f"{d.get('brand', 'Pulsar')} {d.get('model', 'X2 CrazyLight')}"
            b = d.get("battery")
            if d.get("wired"):
                state = "数据线连接" + (f"，充电中 {b['percent']}%" if b and b.get("charging") else
                                    f"，{b['percent']}%" if b else "")
            elif "error" in d:
                state = "读取失败"
            else:
                state = "接收器已插，鼠标休眠或未开机"
            bits.append(f"{name}（{state}）")
        self.other_text = "另外连接着：" + "；".join(bits) if bits else ""
        self.other_mice.setText(self.other_text)
        self.other_mice.setVisible(bool(bits))
        self.changed.emit()

    def _track_runtime(self, devices: list[dict], ident) -> None:
        """续航计时：每只鼠标（按鼠标编号）汇总这次的电量读数。同一只鼠标同时经接收器和数据线读到时，
        任一路在充电就算充电。读不到电量的不记（休眠中）。只用编号识别的鼠标才计时。"""
        rt = getattr(self.ctl, "runtime", None)
        if rt is None:
            return
        seen: dict[str, tuple[int, bool, int | None]] = {}
        for d in devices:
            b = d.get("battery")
            if "error" in d or not b or b.get("percent") is None:
                continue
            key = ident(d)
            if not str(key).startswith("uid-"):
                continue
            pct, chg, rate = seen.get(key, (0, False, None))
            if not d.get("wired") and d.get("online") and d.get("polling_rate"):
                rate = d["polling_rate"]  # 无线时的轮询率（各档耗电分开记）
            seen[key] = (max(pct, b["percent"]), chg or bool(b.get("charging")), rate)
        for key, (pct, chg, rate) in seen.items():
            rt.update(key, pct, chg, rate=rate)

    def active_mouse(self) -> "MouseCard | None":
        """正在用的鼠标（第一张在线的无线卡片）。"""
        cards = [c for k, c in self.mouse_cards.items() if k is not None]
        online = [c for c in cards if c.last.get("online") and not c.last.get("wired")]
        return (online or cards or [None])[0]

    @staticmethod
    def mouse_display_name(card: "MouseCard") -> str:
        nick = card.nickname() if card.key else ""
        return nick or f"{card.brand} {card.model_text}"

    def specs(self, include_other: bool = False) -> list[dict]:
        """设备瓦片。include_other：加上「其他外设」合集瓦片（只在设备页显示，概览不放）。"""
        out = []
        for key, c in self.mouse_cards.items():
            d = c.last
            b = c.battery
            if "error" in d:
                status = "未连接"
            elif not d:
                status = "正在读取…"
            elif not d.get("online"):
                status = "休眠中或不在范围内"
            else:
                r = d.get("polling_rate")
                status = ("数据线连接" if d.get("wired") else "无线") + (f" · {r} Hz" if r else "")
            name = self.mouse_display_name(c) if key else "鼠标"
            rt = c.runtime_info() if b else None   # 瓦片上简短带一句续航（读不到电量时不显示）
            extra = ""
            if rt and not rt.get("charging"):  # 瓦片窄：有预计就只写预计，否则写已用多久（完整的在详情和悬停里）
                extra = ("剩" + mouse_runtime.fmt_remaining(rt["remaining"]).replace(" ", "")
                         if rt.get("remaining") is not None else
                         "已用" + mouse_runtime.fmt_short_elapsed(rt["elapsed"]))
            pct = b["percent"] if b else None
            charging = bool(b and b.get("charging"))
            online = bool(d.get("online")) and "error" not in d
            low_at = getattr(self.window(), "ui", {}).get("low_mouse", 15)
            import brand_logos
            out.append({"key": f"mouse:{key}", "kind": "mouse", "stem": c.art.stem, "name": name,
                        "brand": brand_logos.brand_of("mouse", getattr(c, "brand", "Pulsar")),
                        "status": status, "pct": pct, "charging": charging, "extra": extra,
                        # 展台卡片 / 切换条
                        "short": name.replace("Pulsar ", "").replace("ROG ", ""), "big": str(pct) if pct is not None else "—",
                        "unit": "%" if pct is not None else "", "bar": pct / 100 if pct is not None else None,
                        "low": bool(pct is not None and low_at and pct <= low_at and not charging),
                        "sub": "充电中" if charging else (
                            ("剩" + mouse_runtime.fmt_remaining(rt["remaining"])) if rt and rt.get("remaining") is not None
                            else ("已用 " + mouse_runtime.fmt_short_elapsed(rt["elapsed"])) if rt and rt.get("elapsed")
                            else status),
                        "chip": "充电中" if charging else (f"{pct}%" if pct is not None else status),
                        "off": not online and pct is None, "idle": not online})
            self._set_crumb_title(f"mouse:{key}", name)
        h = self.headset_card.info
        if not h:
            hs, pct = "正在读取…", None
        elif "error" in h:
            hs, pct = "未检测到基座", None
        elif not h.get("connected"):
            hs, pct = "耳机未连接", None
        else:
            hs, pct = "降噪：" + NOISE_NAMES.get(h.get("noise_mode"), "—"), h.get("battery")
        spare = h.get("spare_battery")
        # 耳机续航只放在详情里：瓦片太窄，加上预计会把「备用电池」挤掉
        h_on = bool(h) and "error" not in h and bool(h.get("connected"))
        out.append({"key": "headset", "kind": "headset", "stem": "headset", "name": "Arctis Nova Pro", "brand": "steelseries",
                    "status": hs, "pct": pct, "charging": bool(h.get("charging")),
                    "extra": f"备用 {spare}%" if spare is not None else "",
                    "short": "Arctis", "big": str(pct) if pct is not None else "—", "unit": "%" if pct is not None else "",
                    "bar": pct / 100 if pct is not None else None,
                    "sub": (f"备用电池 {spare}%" if spare is not None else NOISE_NAMES.get(h.get("noise_mode"), "—"))
                    if h_on else hs,
                    "chip": f"{pct}%" if pct is not None else hs, "off": not h_on})
        # GG Sonar 是软件不是设备：不放进设备列表，状态显示在概览状态卡的徽章里
        k = self.keyboard_card.info
        if not k:
            ks = "正在读取…"
        elif "error" in k:
            ks = "未连接"
        else:
            cur = k.get("current")
            names = self.keyboard_card.names()
            ks = f"配置 {cur + 1} · {names[cur] or '未命名'}" if isinstance(cur, int) else "已连接"
        rate = k.get("polling_rate") if k and "error" not in k else None
        kconn = "有线" + (f" · {rate} Hz" if rate else "")
        ok_k = bool(k) and "error" not in k
        kcur = k.get("current") if ok_k else None
        knames = self.keyboard_card.names()
        out.append({"key": "keyboard", "kind": "keyboard", "stem": "keyboard", "name": "八宝 60 HE", "brand": "wuque",
                    "status": kconn if ok_k else ks, "extra": ks if ok_k else "", "show_batt": False,
                    "short": "八宝 60 HE", "pre": "配置 " if isinstance(kcur, int) else "",
                    "big": str(kcur + 1) if isinstance(kcur, int) else "—",
                    "steps": (kcur, 4) if isinstance(kcur, int) else None,
                    "sub": " · ".join(t for t in ((knames[kcur] if isinstance(kcur, int) else ""), kconn) if t)
                    if ok_k else ks,
                    "chip": f"配置 {kcur + 1}" if isinstance(kcur, int) else ks, "off": not ok_k})
        r = self.rakka_card.info
        if not r:
            rs = "正在读取…"
        elif "error" in r:
            rs = "未连接"
        else:
            cur = r.get("current")
            names = self.rakka_card.names()
            rs = f"配置 {cur + 1} · {names[cur] or '未命名'}" if isinstance(cur, int) else "已连接"
        ok_r = bool(r) and "error" not in r
        rcur = r.get("current") if ok_r else None
        rnames = self.rakka_card.names()
        out.append({"key": "rakka", "kind": "keyboard", "stem": "rakka", "name": "Rakka 60 Atlas", "brand": "rakka",
                    "status": "有线" if ok_r else rs, "extra": rs if ok_r else "", "show_batt": False,
                    "short": "Rakka", "pre": "配置 " if isinstance(rcur, int) else "",
                    "big": str(rcur + 1) if isinstance(rcur, int) else "—",
                    "steps": (rcur, 6) if isinstance(rcur, int) else None,
                    "sub": " · ".join(t for t in ((rnames[rcur] if isinstance(rcur, int) else ""), "有线") if t)
                    if ok_r else (rs + " · 插上后自动补上" if rs == "未连接" else rs),
                    "chip": f"配置 {rcur + 1}" if isinstance(rcur, int) else rs, "off": not ok_r})
        mic = self.mic_card.state()
        if mic is not None:  # 插着 Shure MV7+ 才显示
            gain = mic["gain"] / 100 if isinstance(mic.get("gain"), (int, float)) else None
            auto = mic.get("auto_level") == 1
            g_txt = f"{gain:g}" if gain is not None else "—"
            out.append({"key": "mic", "kind": "mic", "stem": "mic", "name": "Shure MV7+", "brand": "shure",
                        "status": mic_status(mic), "extra": mic_extra(mic), "show_batt": False,
                        "short": "MV7+", "big": "自动" if auto else g_txt, "unit": "" if auto else "dB",
                        "bar": None if auto or gain is None else gain / 36,
                        "neutral_bar": True, "sub": ("增益 · " if not auto else "") + (mic_extra(mic) or "已连接"),
                        "chip": "自动电平" if auto else f"{g_txt} dB"})
        pad = self.gamepad_card.pad()
        if pad is not None:  # 插着手柄（接收器）才显示
            t = pad_texts(pad)
            name = pad_full_name(pad)
            self._set_crumb_title("gamepad", name)
            prof = f"配置 {t['profile']}" + (f" · {t['profile_name']}" if t["profile_name"] else "")                 if t["profile"] else ""
            if t["on"] and t["pct"] is not None:
                big, unit = str(t["pct"]), "%"
            else:
                big, unit = (t["level"] or "已连接") if t["on"] else "未连接", ""
            out.append({"key": "gamepad", "kind": "gamepad", "stem": "gamepad", "name": name,
                        "brand": pad.get("brand_key", ""), "status": t["status"], "extra": prof, "show_batt": False,
                        "short": pad.get("name") or "手柄", "big": big, "unit": unit,
                        "bar": (gamepad_level_frac(pad) if t["on"] and t["level"] else None),
                        "sub": " · ".join(x for x in (prof, t["conn"]) if x) if t["on"] else t["status"],
                        "chip": t["level"] or t["conn"] if t["on"] else "未连接",
                        "off": not t["on"]})
        out = [s for s in out if s["key"] not in SEEN_FIELDS or self._shown(s["key"])]
        if include_other:
            o = self.other_card.info
            shown = self.other_card.peripherals()
            n_ro = sum(g["status"] == "readonly" for g in shown)
            if not o:
                os_ = "正在扫描…"
            elif "error" in o:
                os_ = "扫描失败"
            else:
                os_ = f"{len(shown)} 台" + (f" · {n_ro} 台只读" if n_ro else "") if shown else "没有发现"
            out.append({"key": "others", "kind": "other", "stem": "", "name": "其他外设",
                        "status": os_, "show_batt": False, "short": "其他外设", "chip": os_})
        return out

    def _shown(self, key: str) -> bool:
        win = self.window()
        return win.device_shown(key) if hasattr(win, "device_shown") else True

    def _refresh_tiles(self) -> None:
        specs = self.specs(include_other=True)
        self.grid.set_specs(specs)
        current = self.stack.currentWidget()
        selected = getattr(self, "_selected_key", None)
        for owner, page in self.details.items():
            page.selector.set_specs(specs)
            extra = self.other_text if owner.startswith("mouse:") else ""  # 说的是鼠标，别的设备页不放
            page.extra_mice.setText(extra)
            page.extra_mice.setVisible(bool(extra))
            for key, tile in page.selector.tiles.items():
                tile.set_selected(key == selected)
        if current is self.list_page:
            self.show_list()


class UsageHeatmap(QWidget):
    """每日使用时长：每台设备一行、每天一格，格子里直接写小时数，颜色越深用得越久；右边日均和比前一周。
    悬停一格看完整时长。"""
    NAME_W, SIDE_W, CELL_H, HEAD_H, GAP = 118, 70, 32, 34, 4
    LEVELS = (3600, 3 * 3600, 5 * 3600)  # <1 / 1~3 / 3~5 / ≥5 小时

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[dict] = []   # {"name", "secs": [...], "avg": 秒, "trend": 文字, "trend_kind"}
        self.days: list[float] = []  # 每列的时间戳（今天在最后）
        self.setMouseTracking(True)
        self.setMinimumWidth(480)

    def set_data(self, rows: list[dict], days: list[float]) -> None:
        self.rows, self.days = rows, days
        fm = QFontMetricsF(tk.font(tk.F_BODY, QFont.DemiBold, self.font()))
        self.name_w = int(min(190, max(90, max((fm.horizontalAdvance(r["name"]) for r in rows), default=0) + 16)))
        self.setFixedHeight(self.HEAD_H + max(1, len(rows)) * (self.CELL_H + self.GAP))
        self.update()

    def _geom(self) -> tuple[float, float]:
        n = max(1, len(self.days))
        x0 = getattr(self, "name_w", self.NAME_W)
        w = (self.width() - x0 - 2 * self.SIDE_W - (n - 1) * self.GAP) / n
        return x0, max(4.0, w)

    @classmethod
    def level(cls, sec: float) -> int:
        if sec < 180:
            return 0
        return 1 + sum(sec >= t for t in cls.LEVELS)

    @staticmethod
    def dot_size(sec: float, biggest: float) -> float:
        """圆点直径：没用是一个小点，6.5 小时以上最大。"""
        if sec < 180:
            return 4.0
        t = min(sec, 6.5 * 3600) / (6.5 * 3600)
        return 8 + t * max(8.0, biggest - 8)

    @staticmethod
    def dot_color(sec: float) -> QColor:
        if sec < 180:
            return tk.color("track")
        t = min(sec, 6.5 * 3600) / (6.5 * 3600)
        c = QColor(tk.BRAND)
        c.setAlphaF(0.35 + 0.65 * t)
        return c

    @staticmethod
    def level_color(lv: int) -> QColor:
        if lv == 0:
            return tk.color("sel")
        if isDarkTheme():
            c = QColor(tk.BRAND)
            c.setAlpha((0, 60, 110, 170, 255)[lv])
            return c
        return QColor(("", "#FFF4D1", "#FFE49A", "#FFD15A", tk.BRAND)[lv])

    def paintEvent(self, e) -> None:
        if not self.days:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x0, cw = self._geom()
        n = len(self.days)
        small = tk.font(tk.F_CAPTION, base=self.font())
        avg = tk.numeric_font(tk.F_BODY, QFont.Normal, self.font())
        bold = tk.font(tk.F_BODY, QFont.DemiBold, self.font())
        text, text2 = tk.color("text"), tk.color("text3")
        wd = "一二三四五六日"
        # 表头：周几 + 日期（30 天时格子窄，只写日期）
        p.setFont(small)
        for i, ts in enumerate(self.days):
            x = x0 + i * (cw + self.GAP)
            lt = time.localtime(ts)
            today = i == n - 1
            p.setPen(text if today else text2)
            if cw >= 34:
                top = "今天" if today else "周" + wd[lt.tm_wday]
                p.drawText(QRectF(x - 4, 0, cw + 8, self.HEAD_H / 2), Qt.AlignCenter, top)
                p.drawText(QRectF(x - 4, self.HEAD_H / 2 - 2, cw + 8, self.HEAD_H / 2), Qt.AlignCenter,
                           time.strftime("%m-%d", lt))
            else:
                p.drawText(QRectF(x - 6, 0, cw + 12, self.HEAD_H), Qt.AlignCenter,
                           "今" if today else str(lt.tm_mday))
        right = self.width() - 2 * self.SIDE_W
        p.setPen(text2)
        p.drawText(QRectF(right, 0, self.SIDE_W - 4, self.HEAD_H), Qt.AlignRight | Qt.AlignVCenter, "日均")
        p.drawText(QRectF(right + self.SIDE_W, 0, self.SIDE_W - 4, self.HEAD_H), Qt.AlignRight | Qt.AlignVCenter, "比前一周")
        for r, row in enumerate(self.rows):
            y = self.HEAD_H + r * (self.CELL_H + self.GAP)
            p.setFont(bold)
            p.setPen(text)
            name = QFontMetricsF(bold).elidedText(row["name"], Qt.ElideRight, x0 - 10)
            p.drawText(QRectF(0, y, x0 - 10, self.CELL_H), Qt.AlignLeft | Qt.AlignVCenter, name)
            for i, sec in enumerate(row["secs"]):
                x = x0 + i * (cw + self.GAP)
                c = QPointF(x + cw / 2, y + self.CELL_H / 2)
                d = self.dot_size(sec, min(cw, self.CELL_H) - 4)
                p.setPen(Qt.NoPen)
                p.setBrush(self.dot_color(sec))
                p.drawEllipse(c, d / 2, d / 2)
                if i == n - 1:  # 今天：外面一圈
                    p.setBrush(Qt.NoBrush)
                    p.setPen(QPen(text2, 1))
                    p.drawEllipse(c, d / 2 + 3, d / 2 + 3)
            p.setFont(avg)
            p.setPen(text)
            p.drawText(QRectF(right, y, self.SIDE_W - 4, self.CELL_H), Qt.AlignRight | Qt.AlignVCenter,
                       mouse_runtime.fmt_hours(row["avg"]) if row["avg"] >= 180 else "—")
            p.setFont(small)
            p.setPen(tk.color("accent_text") if row.get("trend_kind") == "up" else text2)
            p.drawText(QRectF(right + self.SIDE_W, y, self.SIDE_W - 4, self.CELL_H), Qt.AlignRight | Qt.AlignVCenter,
                       row["trend"])

    def mouseMoveEvent(self, e) -> None:
        from PySide6.QtWidgets import QToolTip
        x0, cw = self._geom()
        pos = e.position()
        col = int((pos.x() - x0) // (cw + self.GAP))
        row = int((pos.y() - self.HEAD_H) // (self.CELL_H + self.GAP))
        if pos.x() >= x0 and 0 <= col < len(self.days) and 0 <= row < len(self.rows) and pos.y() >= self.HEAD_H:
            sec = self.rows[row]["secs"][col]
            lt = time.localtime(self.days[col])
            txt = (f"{self.rows[row]['name']} · {time.strftime('%m-%d', lt)} 周{'一二三四五六日'[lt.tm_wday]}\n"
                   + (f"用了 {mouse_runtime.fmt_elapsed(sec)}" if sec >= 60 else "没用"))
            QToolTip.showText(e.globalPosition().toPoint(), txt, self)
        else:
            QToolTip.hideText()


class HeatLegend(QWidget):
    """「少 ■■■■■ 多」图例。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(150, 24)
        self.setToolTip("圆点越大用得越久：没用 / 1 小时 / 3 小时 / 5 小时 / 6.5 小时以上；悬停圆点看小时数")

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(tk.font(tk.F_CAPTION, base=self.font()))
        p.setPen(tk.color("text3"))
        p.drawText(QRectF(0, 0, 18, 24), Qt.AlignCenter, "少")
        x = 26.0
        for h in (0, 1, 3, 5, 6.5):
            d = UsageHeatmap.dot_size(h * 3600, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(UsageHeatmap.dot_color(h * 3600))
            p.drawEllipse(QPointF(x + 9, 12), d / 2, d / 2)
            x += 20
        p.setPen(tk.color("text3"))
        p.drawText(QRectF(x + 2, 0, 18, 24), Qt.AlignCenter, "多")


class RingArt(QWidget):
    """圆环（电量）里放产品图：续航页设备卡片用（2026-12-01 效果图，像苹果的电池小组件）。"""

    def __init__(self, kind: str, stem: str, size: int = 112, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.pct: int | None = None
        self.color = QColor(tk.BRAND)
        inner = size - 24
        self.art = DeviceArt(kind, self, stem, w=inner - 10, h=inner - 18, stage=False)
        self.art.glow = False
        self.art.move((size - self.art.width()) // 2, (size - self.art.height()) // 2)
        self._arc = Tween(self, 0.0, tk.T_PAGE * 2)  # 每次打开页面从 0 画到当前电量；电量变了补间
        self._drawn = False  # 画过了：之后电量变了从旧值补间
        self._held = False   # 页面正被「卡片飞入」盖着：先停在 0，等 play()

    def set(self, pct: int | None, color: QColor) -> None:
        self.pct, self.color = pct, QColor(color)
        if self._drawn and not self._held:
            self._arc.to(float(pct or 0), tk.T_ENTER)
        elif pct and self.isVisible() and not self._held:
            self.play()  # 打开页面时还没读到，现在读到了
        self.update()

    def rewind(self) -> None:
        """回到 0 等着：页面马上要被飞入动画盖住，现在画了也看不见。"""
        self._held = True
        self._arc.jump(0.0)

    def play(self) -> None:
        self._held = False
        if self.pct:
            self._drawn = True
            self._arc.to(float(self.pct), start=0.0)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self._drawn and not self._held:
            self.play()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        inner = r.adjusted(9, 9, -9, -9)
        clip = QPainterPath()
        clip.addEllipse(inner)
        paint_spot(p, inner, clip)
        p.setPen(QPen(tk.color("track"), 3))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(r)
        v = self._arc.value
        if self.pct and v > 0.5:
            pen = QPen(self.color, 3)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(r, 90 * 16, -int(360 * 16 * max(0.0, min(100.0, v)) / 100))


def unnamed_mouse(key: str) -> str:
    """没起名字、现在也没连着的鼠标：写品牌 + 编号后四位（整串编号没人认得，还会被截断）。"""
    uid = key.removeprefix("uid-")
    brand = {"rog": "ROG", "razer": "雷蛇"}.get(uid.split("-")[0], "Pulsar" if "-" not in uid else "")
    return f"{brand} 鼠标 {uid[-4:].upper()}".strip()


class BatteryDeviceCard(PlainCard):
    """「续航」页顶部的一台设备（2026-12-01 效果图）：左边圆环里放产品图，右边名称 / 大号细体电量 / 状态，
    下面一排数值（细线隔开）和徽章。点一下打开设备详情。"""
    clicked = Signal(str)

    def __init__(self, key: str, kind: str, stem: str, parent=None) -> None:
        super().__init__(parent, spacing=tk.S3)
        self.key = key
        self.setCursor(Qt.PointingHandCursor)
        top = QHBoxLayout()
        top.setSpacing(tk.S4)
        self.ring = RingArt(kind, stem, 104, self)
        self.art = self.ring.art
        top.addWidget(self.ring)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addStretch()
        self.name = FitName(self)  # 长名字（鼠标编号）省略，不把这一行三张卡撑出页面
        self.pct = SubtitleLabel("—", self)
        self.pct.setFont(wall_font(tk.F_STAT, self.pct.font(), True))
        self.state = caption("", self)
        col.addWidget(self.name)
        col.addWidget(self.pct)
        col.addWidget(self.state)
        col.addStretch()
        top.addLayout(col, 1)
        self.box.addLayout(top)
        self.bar = MiniBar(self, 6)  # 旧接口：电量改由圆环表示
        self.bar.hide()
        self.sep = QFrame(self)
        self.sep.setFixedHeight(1)
        self.sep.hide()
        self.sep.setStyleSheet("background: transparent;")
        self.box.addWidget(self.sep)
        grid = QGridLayout()
        grid.setHorizontalSpacing(tk.S4)
        grid.setVerticalSpacing(tk.S2)
        self.vals = []
        for i in range(4):
            c = QVBoxLayout()
            c.setSpacing(0)
            cap = caption("", self)
            val = BodyLabel("—", self)
            val.setFont(tk.numeric_font(tk.F_BODY, base=val.font()))
            c.addWidget(cap)
            c.addWidget(val)
            grid.addLayout(c, i // 2, i % 2)
            self.vals.append((cap, val))
        self.box.addLayout(grid)
        self.box.addStretch(1)  # 同一行的卡片一样高：内容靠上，徽章贴底
        self.badges = BadgeRow(self)
        self.box.addWidget(self.badges)

    def set(self, name: str, state: str, pct: int | None, charging: bool, facts: list[tuple[str, str]], badges) -> None:
        self.name.setText(name)
        self.state.setText(state)
        self.pct.setText(f"{pct}%" if pct is not None else "—")
        low = pct is not None and pct <= 20 and not charging
        color = tk.color("bad") if low else (tk.color("ok") if charging else QColor(tk.BRAND))
        self.bar.set((pct or 0) / 100, tk.color("bad") if low else (tk.color("ok") if charging else None))
        self.ring.set(pct, color)
        for (cap, val), (c, v) in zip(self.vals, facts):
            cap.setText(c)
            val.setText(v)
        self.badges.set(badges)
        self.setToolTip(f"打开 {name} 的详情")

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.key)


class BatteryPage(Page):
    """「续航」页：所有带电池的设备放一起——每台的电量和这次的用量、每日使用时长、以往续航对比。只读电量推算。"""

    def __init__(self, win, parent=None) -> None:
        super().__init__("batteryPage", "续航", "只读电量推算 · 记录存在本机", parent)
        self.win = win
        self.cards_box = QGridLayout()
        self.cards_box.setHorizontalSpacing(tk.S8)
        self.cards_box.setVerticalSpacing(tk.S2)
        self.vbox.addLayout(self.cards_box)
        self.cards: dict[str, BatteryDeviceCard] = {}
        self._cols = 3  # 窗口窄时 2 列（resizeEvent），不把页面撑宽
        self.vbox.addSpacing(tk.S3)

        self.usage = PlainCard(self.view)
        head, _ = card_header("每日使用时长", "小时 · 鼠标按醒着、耳机按开机的时间算", self.usage)
        head.addWidget(HeatLegend(self.usage), 0, Qt.AlignVCenter)
        head.addSpacing(tk.S3)
        self.span = SegmentedWidget(self.usage)
        for k, t in (("14", "14 天"), ("30", "30 天")):
            self.span.addItem(k, t)
        self.span.setCurrentItem("14")
        self.days_n = 14
        self.span.currentItemChanged.connect(self._span_changed)
        head.addWidget(self.span, 0, Qt.AlignVCenter)
        self.usage.box.addLayout(head)
        self.heat = UsageHeatmap(self.usage)
        self.usage.box.addWidget(self.heat)
        self.vbox.addWidget(self.usage)
        self.vbox.addSpacing(tk.S2)

        self.compare = PlainCard(self.view)
        head2, _ = card_header("对比", "按以往的充电记录算", self.compare)
        self.compare.box.addLayout(head2)
        self.cmp_grid = QGridLayout()
        self.cmp_grid.setHorizontalSpacing(tk.S4)
        self.cmp_grid.setVerticalSpacing(tk.S2)
        self.compare.box.addLayout(self.cmp_grid)
        self.vbox.addWidget(self.compare)
        self.empty = caption("还没有电量记录 · 读到鼠标、耳机电量后开始记", self.view)
        self.vbox.addWidget(self.empty)
        self.vbox.addStretch(1)
        ctl = win.ctl
        ctl.mouse_info.connect(lambda _i: QTimer.singleShot(0, self.refresh))  # 设备页先处理完读数
        ctl.headset_info.connect(lambda _i: QTimer.singleShot(0, self.refresh))
        ctl.gamepad_info.connect(lambda _i: QTimer.singleShot(0, self.refresh))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()

    # 打开页面时圆环从 0 画起：MainWindow.reveal_page 在卡片飞入前 / 露出真卡片时调
    def before_reveal(self) -> None:
        for c in self.cards.values():
            c.ring.rewind()

    def after_reveal(self) -> None:
        for c in self.cards.values():
            c.ring.play()

    def _span_changed(self, key: str) -> None:
        self.days_n = int(key)
        self.refresh()

    # ---- 有哪些设备 ----
    def entries(self) -> list[dict]:
        ctl, dev = self.win.ctl, self.win.devices
        names = self.win.ui.get("mouse_names", {})
        out = []
        keys = [k for k in dev.mouse_cards if str(k or "").startswith("uid-")]
        rt = ctl.runtime
        for k in list(rt.state) + list(rt.history):
            if k.startswith("uid-") and k not in keys:
                keys.append(k)
        for k in keys:
            card = dev.mouse_cards.get(k)
            name = names.get(k) or (f"{card.brand} {card.model_text}" if card else unnamed_mouse(k))
            short = names.get(k) or (card.model_text if card else unnamed_mouse(k))
            out.append({"key": k, "kind": "mouse", "stem": f"mouse_{k}", "name": name, "short": short,
                        "rt": rt, "card": card})
        h = dev.headset_card
        hrt = ctl.headset_runtime
        if "headset" in hrt.state or hrt.history.get("headset") or (h.info and "error" not in h.info):
            out.append({"key": "headset", "kind": "headset", "stem": "headset", "name": "Arctis Nova Pro", "brand": "steelseries",
                        "short": "Arctis 耳机", "rt": hrt, "card": h})
        g = dev.gamepad_card
        prt = getattr(ctl, "pad_runtime", None)
        pad = g.pad()
        if prt is not None and ("gamepad" in prt.state or prt.history.get("gamepad")
                                or (pad and pad_battery(pad)[0] is not None)):
            name = pad_full_name(pad) if pad else "手柄"
            out.append({"key": "gamepad", "kind": "gamepad", "stem": "gamepad", "name": name,
                        "brand": (pad or {}).get("brand_key", ""), "short": (pad or {}).get("name") or "手柄",
                        "rt": prt, "card": g})
        return out

    def refresh(self) -> None:
        if not self.isVisible():
            return
        ents = self.entries()
        self.empty.setVisible(not ents)
        self.usage.setVisible(bool(ents))
        self.compare.setVisible(bool(ents))
        self._fill_cards(ents)
        self._fill_heat(ents)
        self._fill_compare(ents)

    def _fill_cards(self, ents: list[dict]) -> None:
        keys = [e["key"] for e in ents]
        if keys != list(self.cards):
            for c in self.cards.values():
                discard(c)
            self.cards = {}
            for e in ents:
                c = BatteryDeviceCard(e["key"], e["kind"], e["stem"], self.view)
                c.clicked.connect(self._open)
                self.cards[e["key"]] = c
            self._place_cards()
            self._fit_cols()
        for e in ents:
            self.cards[e["key"]].set(*self._card_values(e))

    COLS_WIDE = 1000  # 内容区宽于这个放 3 列，否则 2 列

    def _place_cards(self) -> None:
        for c in self.cards.values():
            self.cards_box.removeWidget(c)
        for i, c in enumerate(self.cards.values()):
            self.cards_box.addWidget(c, i // self._cols, i % self._cols)
        for col in range(4):
            self.cards_box.setColumnStretch(col, 1 if col < self._cols else 0)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit_cols()

    def _fit_cols(self) -> None:
        w = self.viewport().width()
        cols = 2 if w < self.COLS_WIDE else 4 if len(self.cards) == 4 and w >= 1080 else 3  # 正好 4 台就排一行
        if cols != self._cols:
            self._cols = cols
            self._place_cards()

    def _open(self, key: str) -> None:
        self.win.open_device(key if key in ("headset", "gamepad") else f"mouse:{key}")

    def _card_values(self, e: dict):
        rt, key, card = e["rt"], e["key"], e["card"]
        fm, fr = mouse_runtime.fmt_compact, mouse_runtime.fmt_remaining
        if e["kind"] == "mouse":
            d = card.last if card else {}
            b = card.battery if card else None
            st = rt.state.get(key, {})
            pct = b["percent"] if b else st.get("pct")
            # 记录里的「充电中」只在刚读到过时算数：拔掉接收器 / 关了机的鼠标不能一直写着充电中
            charging = bool(b and b.get("charging")) or bool(
                st.get("charging") and rt.clock() - st.get("seen", 0) < 180)
            if charging:
                state = "充电中"
            elif card is None or not d.get("online"):
                state = "休眠中或没在用"
            else:
                r = d.get("polling_rate")
                state = ("数据线连接" if d.get("wired") else "无线") + (f" · {r} Hz" if r else "")
            info = card.runtime_info() if card else rt.info(key)
        elif e["kind"] == "gamepad":
            d = card.pad() or {}
            # 有电量记录、但这次没连过手柄时 d 是空的：每一项都要有，少一项这一页一打开就闪退
            t = pad_texts(d) if d else {"pct": None, "charging": False, "on": False, "conn": "", "profile": None}
            charging = t["charging"]
            pct = t["pct"] if t["on"] and t["pct"] is not None else rt.state.get(key, {}).get("pct")
            state = ("充电中" if charging else (" · ".join(x for x in (t["conn"], f"配置 {t['profile']}"
                                                                    if t["profile"] else "") if x)))
            if not t["on"]:
                state = "关机或不在范围内"
            info = card.runtime_info()
        else:
            i = card.info or {}
            pct = i.get("battery") if i.get("connected") else rt.state.get(key, {}).get("pct")
            charging = bool(i.get("charging"))
            state = ("充电中" if charging else "降噪：" + NOISE_NAMES.get(i.get("noise_mode"), "—")) if i.get("connected") \
                else "关机或不在范围内"
            info = card.runtime_info()
        info = info or {}
        avg = rt.avg_rate(key)
        full = fr(100 / avg) if avg else "—"
        left = fr(info["remaining"]) if info.get("remaining") is not None else "—"
        if info.get("charging"):
            used = awake = "—"
        else:
            used = fm(info["elapsed"]) if "elapsed" in info else "—"
            awake = fm(info.get("awake", 0)) if "elapsed" in info else "—"
        if e["kind"] == "mouse":
            facts = [("这次已用", used), ("实际使用", awake), ("预计还能用", left), ("满电能用（平均）", full)]
        elif e["kind"] == "gamepad":
            facts = [("已使用（开机）", used), ("预计还能用", left), ("满电能用（平均）", full), ("电量精度", "5 档")]
        else:
            spare = (card.info or {}).get("spare_battery")
            facts = [("已使用（开机）", used), ("预计还能用", left), ("满电能用（平均）", full),
                     ("备用电池", f"{spare}%" if spare is not None else "—")]
        badges = []
        c = info.get("compare")
        if charging:
            badges.append(("充电中", "ok", "", True))
        elif e["kind"] == "headset" and pct is not None and pct <= 25 and (card.info or {}).get("spare_battery", 0) >= 75:
            badges.append(("该换电池了", "bad", "备用电池已经充好"))
        elif pct is not None and pct <= 20:
            badges.append(("电量低", "bad"))
        if c is not None and abs(c) >= 0.1:
            badges.append((f"这次比平时{'快' if c > 0 else '省'} {round(abs(c) * 100)}%", "warn" if c > 0 else "neutral",
                           "这次实际使用时的耗电速度，和以往几次充电的平均比"))
        week = sum(rt.day_usage(key, 7))
        if not badges and week < 1800 and rt.history.get(key):
            badges.append(("最近很少用", "neutral", "最近 7 天实际用了不到半小时"))
        return e["short"], state, pct, charging, facts, badges

    def _fill_heat(self, ents: list[dict]) -> None:
        n = self.days_n
        now = time.time()
        days = [now - i * 86400 for i in range(n - 1, -1, -1)]
        rows = []
        for e in ents:
            rt, key = e["rt"], e["key"]
            secs = rt.day_usage(key, n, now)
            last14 = rt.day_usage(key, 14, now)
            this, prev = sum(last14[7:]), sum(last14[:7])
            if prev < 1800:
                trend, kind = "—", ""
            else:
                ch = this / prev - 1
                trend, kind = (f"{'+' if ch >= 0 else '−'}{round(abs(ch) * 100)}%", "up" if ch >= 0.1 else "")
            rows.append({"name": e["short"], "secs": secs, "trend": trend, "trend_kind": kind,
                         "avg": sum(secs) / len(secs) if secs else 0})
        self.heat.set_data(rows, days)

    def _fill_compare(self, ents: list[dict]) -> None:
        _clear_grid(self.cmp_grid)
        if not ents:
            return
        g = self.cmp_grid
        g.addWidget(_cell("", self.compare, small=True), 0, 0)
        for c, e in enumerate(ents, 1):
            head = _cell(e["name"], self.compare, bold=True)  # 列头是设备名：名字加粗
            head.setWordWrap(True)  # 窄窗口下长名字换行，不把表格撑宽
            head.setAlignment(Qt.AlignLeft | Qt.AlignBottom)  # 换行的和一行的贴着同一条底线
            g.addWidget(head, 0, c)
        def last_full(rt, key):  # noqa: E306
            st = rt.state.get(key, {})
            ts = st.get("start") if st.get("exact") else None
            if ts is None:
                ex = [x for x in rt.history.get(key, []) if x.get("exact")]
                ts = ex[-1]["start"] if ex else None
            return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "—"
        rows = [
            ("满电能用（实际使用）", lambda rt, k: mouse_runtime.fmt_remaining(100 / rt.avg_rate(k)) if rt.avg_rate(k) else "—"),
            ("每小时耗电", lambda rt, k: f"{rt.avg_rate(k) * 3600:.1f}%" if rt.avg_rate(k) else "—"),
            ("多久充一次 / 换一次电池", lambda rt, k: ("约 " + mouse_runtime.fmt_compact(rt.charge_interval(k)))
             if rt.charge_interval(k) else "—"),
            ("最近 7 天日均", lambda rt, k: mouse_runtime.fmt_compact(sum(rt.day_usage(k, 7)) / 7)),
            ("上次充满 / 换电池", last_full),
        ]
        for r, (label, fn) in enumerate(rows, 1):
            row_label = _cell(label, self.compare, muted=True)
            row_label.setWordWrap(True)
            g.addWidget(row_label, r, 0)
            for c, e in enumerate(ents, 1):
                g.addWidget(_cell(fn(e["rt"], e["key"]), self.compare), r, c)
        g.setColumnStretch(0, 2)
        for c in range(1, len(ents) + 1):
            g.setColumnStretch(c, 2)


class TodayPanel(QFrame):
    """概览右下「今天的使用」（2026-12-01 效果图）：每台带电池的设备今天用了多久，细条上一道竖线是 14 天日均。
    数据和「续航」页同一来源（BatteryPage.entries / day_usage），点底部一行去续航页。"""
    open_battery = Signal()
    ROW_H = 46

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[dict] = []   # {"name", "today": 秒, "avg": 秒}
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.setMinimumWidth(240)
        self.setMouseTracking(True)
        self._link = QRectF()
        self._hover_link = False
        # 条的长度补间：第一次显示从 0 长出来，数变了从旧长度过去（日均竖线一起挪）
        self._old: dict[str, tuple[float, float]] = {}
        self._new: dict[str, tuple[float, float]] = {}
        self._k = Tween(self, 1.0, tk.T_ENTER)
        self._grown = False

    @staticmethod
    def _fracs(rows: list[dict]) -> dict[str, tuple[float, float]]:
        top = max([1.0] + [max(rw["today"], rw["avg"]) for rw in rows]) * 1.15
        return {rw["name"]: (min(1.0, rw["today"] / top) if rw["today"] >= 60 else 0.0, min(1.0, rw["avg"] / top))
                for rw in rows}

    def _frac(self, name: str) -> tuple[float, float]:
        new = self._new.get(name, (0.0, 0.0))
        old = self._old.get(name, (0.0, 0.0))
        k = self._k.value
        return lerp(old[0], new[0], k), lerp(old[1], new[1], k)

    def set_rows(self, rows: list[dict]) -> None:
        grew = len(rows) != len(self.rows)
        self.rows = rows
        new = self._fracs(rows)
        if new != self._new:
            self._old = {n: self._frac(n) for n in new}
            self._new = new
            self._k.to(1.0, start=0.0)
        if grew:
            self.updateGeometry()  # 行数变了：理想高度跟着变，告诉布局（否则窗口按旧高度排）
        self.update()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self._grown and self._new:
            self._grown = True
            self._old = {}
            QTimer.singleShot(0, lambda: self._k.to(1.0, tk.T_ENTER * 2, start=0.0))

    def minimumSizeHint(self):
        return QSize(240, 60 + max(1, len(self.rows)) * self.ROW_H + 36)

    def sizeHint(self):
        return self.minimumSizeHint()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect())
        paint_rule(p, r)
        x, w = 0.0, r.width()
        num = tk.numeric_font(tk.F_BODY, base=self.font())
        cap = tk.font(tk.F_CAPTION, base=self.font())
        p.setFont(cap)
        p.setPen(tk.color("text3"))
        p.drawText(QRectF(x, 14, w, 18), Qt.AlignLeft | Qt.AlignVCenter, "竖线是最近 14 天的日均")
        y = 44.0
        if not self.rows:
            p.drawText(QRectF(x, y, w, 20), Qt.AlignLeft | Qt.AlignVCenter, "鼠标、耳机读到电量后开始记")
        for rw in self.rows:
            today_f, avg_f = self._frac(rw["name"])
            p.setFont(cap)
            p.setPen(tk.color("text2"))
            p.drawText(QRectF(x, y, w * 0.65, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(cap).elidedText(rw["name"], Qt.ElideRight, w * 0.65))
            used = rw["today"] >= 60
            p.setFont(num if used else cap)
            p.setPen(tk.color("text" if used else "text3"))
            p.drawText(QRectF(x, y - 1, w, 20), Qt.AlignRight | Qt.AlignVCenter,
                       mouse_runtime.fmt_elapsed(rw["today"]) if used else "今天没用")
            by = y + 25
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("track"))
            p.drawRoundedRect(QRectF(x, by, w, 6), 3, 3)
            if today_f > 0.002:
                p.setBrush(QColor(tk.BRAND))
                p.drawRoundedRect(QRectF(x, by, max(6.0, w * today_f), 6), 3, 3)
            if rw["avg"] >= 180:
                ax = x + w * avg_f
                p.setBrush(tk.color("text"))
                p.drawRect(QRectF(ax - 0.75, by - 3, 1.5, 12))
            y += self.ROW_H
        p.setFont(cap)
        p.setPen(tk.color("text" if self._hover_link else "text3"))
        self._link = QRectF(x, r.height() - 32, 140, 20)
        p.drawText(self._link, Qt.AlignLeft | Qt.AlignVCenter, "看续航和每日使用 ›")

    def mouseMoveEvent(self, e) -> None:
        h = self._link.contains(e.position())
        if h != self._hover_link:
            self._hover_link = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._link.contains(e.position()):
            self.open_battery.emit()


class HomePage(Page):
    """概览：当前状态为首层，设备与最近切换并排；窄窗自动改为单栏。"""
    open_device = Signal(str)
    pin_requested = Signal(object)   # 场景名；None = 自动

    def __init__(self, ctl: Controller, devices: DevicesPage, parent=None) -> None:
        super().__init__("home", "概览", "", parent)
        self.ctl = ctl
        self.devices = devices

        self.status = StatusCard(self.view)
        self.status.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_names: list[str | None] = [None]
        # 标题 = 正在用的场景；第二行：触发它的程序 · 状态 ……… 切换方式 · 暂停监控
        discard(self.status.reason)
        self.status.reason = self.sub
        self.title_row.insertWidget(0, self.status.app_icon)
        self.title_row.insertWidget(2, self.status.state_row)
        self.title_row.addWidget(self.status.mode, 0, Qt.AlignVCenter)
        # 监控中：文字链接「暂停监控」；暂停时换成主色「开始监控」（这时页面上最该点的就是它）
        self.toggle_btn = PillButton("暂停监控", "text", self.head, on_panel=False)
        self.toggle_btn.clicked.connect(ctl.toggle)
        self.title_row.addWidget(self.toggle_btn, 0, Qt.AlignVCenter)
        self.start_btn = PrimaryPushButton(FIF.PLAY, "开始监控", self.head)
        self.start_btn.clicked.connect(ctl.toggle)
        self.title_row.addWidget(self.start_btn, 0, Qt.AlignVCenter)
        self.vbox.setContentsMargins(0, 0, 16 - self.GUTTER, tk.S3)
        self.vbox.addLayout(self._inset(self.status))

        self.vbox.addWidget(self._heading("我的设备"))
        self.tiles = TileGrid(8, self.view, show=True)  # 和场景页一样的格子
        self.tiles.opened.connect(self.open_device)
        self.vbox.addWidget(self.tiles)
        self.other_mice = caption("", self.view)
        self.other_mice.setWordWrap(True)
        self.other_mice.hide()
        self.vbox.addLayout(self._inset(self.other_mice))

        # 下面一行：左「最近切换」，右「今天的使用」
        bottom = QGridLayout()
        bottom.setHorizontalSpacing(tk.S8)
        bottom.setVerticalSpacing(0)
        bottom.addWidget(self._heading("最近切换"), 0, 0)
        today_h = self._heading("今天的使用")
        today_h.setContentsMargins(0, today_h.contentsMargins().top(), 0, 6)
        bottom.addWidget(today_h, 0, 1)
        self.history = HistoryList(self.view)
        bottom.addWidget(self.history, 1, 0, Qt.AlignTop)  # 没有记录时收成一行：贴在标题下面
        self.today = TodayPanel(self.view)
        self.today.setMaximumHeight(self.history.full_height())
        bottom.addLayout(self._inset(self.today, False), 1, 1)
        bottom.setColumnStretch(0, 3)
        bottom.setColumnStretch(1, 2)
        bottom.setRowStretch(1, 1)
        self.vbox.addLayout(bottom, 1)  # 多出来的高度先给它（最多到记满 8 行），剩下的才留空
        self.vbox.addStretch()
        self._scene = None

        self._last_exe = ""
        self._switched_at = ""
        ctl.running_changed.connect(self.on_running)
        ctl.switched.connect(self.on_switch)
        ctl.retried.connect(self.on_retry)
        ctl.manual_changed.connect(self._refresh_chips)
        devices.changed.connect(self._refresh_devices)
        self.today.open_battery.connect(lambda: getattr(self.window(), "open_battery", lambda: None)())
        self.on_running(False)

    def _inset(self, w: QWidget, left: bool = True) -> QVBoxLayout:
        """这一页的布局从 GUTTER 外面开始（格子的悬停底、记录行要往外探），其余的块自己缩回来和标题对齐。"""
        lay = QVBoxLayout()
        lay.setContentsMargins(self.GUTTER if left else 0, 0, self.GUTTER, 0)
        lay.addWidget(w)
        return lay

    def _heading(self, text: str) -> QWidget:
        h = section(text, self.view)
        m = h.contentsMargins()
        h.setContentsMargins(self.GUTTER, m.top(), 0, 6)
        return h

    def _sync_title(self) -> None:
        """大标题 = 正在用的场景（还没开始时写「概览」）。"""
        name = self.status.scene.text()
        name = "概览" if name in ("", "—") else name
        order = [n for n in self._mode_names if n]
        old = self.back.name
        turn = ((order.index(name) > order.index(old)) - (order.index(name) < order.index(old))
                if name in order and old in order else 0)
        self.set_title(name, turn)
        self.status.app_icon.setVisible(self.status.app_icon.ic is not None)

    def _refresh_today(self) -> None:
        """「今天的使用」：和续航页同一来源。"""
        bp = getattr(self.window(), "battery", None)
        if bp is None or not hasattr(self, "today"):
            return
        rows = []
        for e in bp.entries():
            days = e["rt"].day_usage(e["key"], 14)
            rows.append({"name": e["short"], "today": days[-1] if days else 0,
                         "avg": sum(days) / len(days) if days else 0})
        self.today.set_rows(rows[:4])

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._refresh_today()

    def _names(self) -> tuple[list[str], list[str]]:
        return self.devices.keyboard_card.names(), self.devices.rakka_card.names()

    MANUAL_TIP = "手动改的 · 切场景时按场景设置"

    def _manual(self, key: str, value: str) -> tuple[str, str]:
        """手动改过、还没被场景盖回去：值后面加「· 手动」。"""
        if self.ctl.running and key in self.ctl.manual:
            return f"{value} · 手动", self.MANUAL_TIP
        return value, ""

    def now_items(self) -> list[tuple]:
        """概览状态面板「现在的状态」（第一格轮询率另算）：只列连着 / 在用的东西，写现在是什么，不写改了什么。"""
        dev = self.devices
        items = []
        h = dev.headset_card.info or {}
        if h and "error" not in h and h.get("connected"):
            items.append(("耳机降噪", *self._manual("noise_mode", NOISE_NAMES.get(h.get("noise_mode"), "—"))))
        game = (h.get("sonar") or {}).get("game") if h else None
        if game:  # Sonar 是软件：不占设备位，当前游戏通道配置单独一格
            items.append(("Sonar 游戏通道", game, game))  # 放不下时标签自己省略
        for card, label in ((dev.keyboard_card, "八宝 60 HE"), (dev.rakka_card, "Rakka 60 Atlas")):
            k = card.info or {}
            cur = k.get("current") if k and "error" not in k else None
            if isinstance(cur, int):
                nm = card.names()[cur]
                val, tip = self._manual(card.profile_key, f"配置 {cur + 1}" + (f" · {nm}" if nm else ""))
                if tip:
                    items.append((label, val, tip))
        pad = dev.gamepad_card.pad()
        if pad and pad.get("online") is not False:
            n, nm = pad_profile(pad)
            if n:
                val, tip = self._manual("pad_profile", f"配置 {n}" + (f" · {nm}" if nm else ""))
                if tip:
                    items.append(("手柄", val, tip))
        sc = self._scene if self.ctl.running else None
        ime = sc.settings.get("ime_mode") if sc else None
        if ime in IME_NAMES:
            items.append(("输入法", IME_NAMES[ime], "切到这个场景的程序时切一次"))
        return items[:5]

    def _refresh_chips(self) -> None:
        sc = self._scene if self.ctl.running else None
        chips = describe_settings(sc.settings, *self._names(), with_pointer=False) if sc else []
        self.status.set_chips(chips)
        self.status.set_now(self.now_items())
        self._refresh_today()
        win = self.window()
        if hasattr(win, "_refit_if_needed"):  # 状态面板多了一行（设备读数刚到）：窗口补一次高度，不出滚动条
            QTimer.singleShot(0, win._refit_if_needed)
        win = self.window()
        if hasattr(win, "_refit_if_needed"):  # 状态卡变高了（标签换行）：窗口补一次高度，不出滚动条
            QTimer.singleShot(0, win._refit_if_needed)

    # 旧代码通过 home 访问设备卡片，这里转给「设备」页
    @property
    def mouse_cards(self):
        return self.devices.mouse_cards

    @property
    def headset_card(self):
        return self.devices.headset_card

    def on_mouse_info(self, info: dict) -> None:
        self.devices.on_mouse_info(info)

    TILE_OF = {"polling_rate": "mouse:", "dpi": "mouse:", "mouse_speed": None, "enhance_pointer_precision": None,
               "noise_mode": "headset", "sonar_configs": None, "keyboard_profile": "keyboard",
               "rakka_profile": "rakka", "pad_profile": "gamepad", **{k: "mic" for k in core.MIC_KEYS}}

    def _tile_marks(self) -> dict[str, tuple]:
        """设备瓦片上的徽章：本场景这台设备 已切换 / 本场景（已经是目标值）/ 已跳过 / 失败。"""
        sc = self._scene if self.ctl.running else None
        if sc is None:
            return {}
        marks: dict[str, tuple] = {}
        st = sc.settings
        for k, t in self.TILE_OF.items():
            if t and (k in st or (k == "sonar_configs" and st.get("sonar_auto_match"))):
                marks[t] = ("本场景", "accent", "这个场景控制这台设备，当前已经是目标值")
        for r in getattr(self, "_last_results", []) or []:
            t = self.TILE_OF.get(r["key"])
            if t:
                marks[t] = ("已切换", "ok") if r["ok"] else ("失败", "bad", r.get("error") or "")
        ap = self.ctl.applier
        for x in (getattr(ap, "last_skipped", None) or []) if ap is not None else []:
            t = self.TILE_OF.get(x["key"])
            if t:
                marks[t] = ("已跳过", "warn", x["reason"])
        return marks

    NAMED_KEYS = ("keyboard_profile", "rakka_profile", "pad_profile")  # 切换记录里带配置名的项

    def _relabel_history(self) -> None:
        """切换时键盘 / 手柄的配置名还没读到（只显示「配置 2」）：读到后把最近切换里那几行补上名字。"""
        sig = (tuple(self._names()[0]), tuple(self._names()[1]), tuple(PAD_NAMES))
        if sig == getattr(self, "_history_names", None):
            return
        self._history_names = sig
        for row in self.history.rows:
            if row.done and any(k in self.NAMED_KEYS for k in row.done):
                desc = describe_settings(row.done, *self._names(), with_rate=False, with_pointer=False)
                if len(desc) == row.desc_n:  # 只换名字：标签个数对得上才换（防止把别的项挤掉）
                    row.relabel(desc)

    def _refresh_devices(self) -> None:
        self._relabel_history()
        self._state_badges()
        self.tiles.set_specs(self.devices.specs())
        marks = self._tile_marks()
        am = self.devices.active_mouse()
        active = f"mouse:{am.key}" if am is not None else None  # 轮询率只写到正在用的那只鼠标
        m_mouse = marks.get("mouse:")
        if am is not None and am.last.get("wired") and m_mouse and m_mouse[0] == "已跳过" and "休眠" in (m_mouse[2] or ""):
            m_mouse = None  # 在睡的是接收器上的另一只（下面「另外连接着」会写），不是眼前这只插着线的
        for key, tile in self.tiles.tiles.items():
            m = m_mouse if key == active else (None if key.startswith("mouse:") else marks.get(key))
            tile.set_badge(m)
        self._refresh_chips()  # 键盘配置名可能刚读到
        txt = self.devices.other_text
        self.other_mice.setText(txt)
        self.other_mice.setVisible(bool(txt))
        win = self.window()
        if hasattr(win, "update_nav_header"):
            win.update_nav_header()

    # ---- 切换方式 ----
    def set_scene_names(self, names: list[str]) -> None:
        self._mode_names = [None, "默认"] + names
        box = self.status.mode
        box.blockSignals(True)
        box.clear()
        box.addItems(["自动（按前台程序）", "固定：默认"] + [f"固定：{n}" for n in names])
        box.blockSignals(False)
        self.update_mode()

    def _mode_changed(self, i: int) -> None:
        if 0 <= i < len(self._mode_names) and self._mode_names[i] != self.ctl.pinned_name:
            self.pin_requested.emit(self._mode_names[i])

    def update_mode(self) -> None:
        box = self.status.mode
        name = self.ctl.pinned_name
        box.blockSignals(True)
        box.setCurrentIndex(self._mode_names.index(name) if name in self._mode_names else 0)
        box.blockSignals(False)
        self._update_state()

    def _state_badges(self) -> None:
        st = self.status
        if not self.ctl.running:
            items = []  # 大字已经写着「已暂停」，徽章不再重复
        elif self.ctl.pinned_name:
            items = [("监控中", "ok", "", True), ("手动锁定", "warn", "不随前台程序切换")]
        else:
            items = [("监控中", "ok", "按前台程序自动切换", True)]
        res = getattr(self, "_last_results", None)
        if self.ctl.running and res is not None:
            ok = sum(1 for r in res if r["ok"])
            bad = [r for r in res if not r["ok"]]
            ap = self.ctl.applier
            skipped = list(getattr(ap, "last_skipped", []) or []) if ap is not None else []
            if ok:
                items.append((f"已应用 {ok} 项", "ok"))
            if skipped:
                items.append((f"跳过 {len(skipped)} 项", "warn",
                              "\n".join(f"{''.join(describe_settings({x['key']: x['new']}, *self._names())) or x['key']}"
                                         f"：{x['reason']}" for x in skipped)))
            if bad:
                items.append((f"失败 {len(bad)} 项", "bad", "\n".join(r["error"] or r["key"] for r in bad)))
            if not ok and not skipped and not bad:
                items.append(("无需改动", "neutral", "设备已经是这个场景要的状态"))
        h = self.devices.headset_card.info or {}
        son = h.get("sonar")
        if not son and h and h.get("sonar_error"):
            items.append(("Sonar 未运行", "warn", str(h["sonar_error"])))
        st.state_row.set(items)

    def _update_state(self) -> None:
        st = self.status
        self._sync_title()
        self._state_badges()
        if not self.ctl.running:
            st.dot.set(tk.color("text3"))
            st.state.setText("已暂停 · 轮询率回到默认场景")
            st.reason.setText("点右上角「开始监控」恢复切换")
        elif self.ctl.pinned_name:
            st.dot.set(tk.color("warn"))
            st.state.setText("已固定 · 不随前台程序切换")
            st.reason.setText(f"固定在「{self.ctl.pinned_name}」，在右边改回「自动」")
        else:
            st.dot.set(tk.color("ok"))
            st.state.setText("自动切换中")
            # 显示触发当前场景的程序（不是此刻的前台窗口，两者在防抖期间可能不同）
            st.reason.setText(f"由 {self._last_exe} 触发 · {self._switched_at}" if self._last_exe else
                              "没配上程序，用默认场景" if st.scene.text() == "默认" else "等待前台程序…")
        win = self.window()
        if hasattr(win, "update_nav_header"):
            win.update_nav_header()


    def on_running(self, running: bool) -> None:
        self.toggle_btn.setVisible(running)
        self.start_btn.setVisible(not running)
        if not running:
            self.status.scene.setText("已暂停")
            self.status.rate.setText("—")
            self.status.ladder.set_rate(None)
            self.status.set_rate_mark(None)
        if hasattr(self, "_scene"):
            self._refresh_chips()
            QTimer.singleShot(0, self._refresh_devices)  # 暂停后去掉瓦片上的场景徽章
        self.update_mode()

    def on_switch(self, scene, exe: str, results: list) -> None:
        st = self.status
        if st.scene.text() not in ("—", scene.name):
            st.flash()
        st.scene.setText(scene.name)
        self._scene = scene
        self._last_results = list(results)
        QTimer.singleShot(0, self._refresh_devices)
        self._refresh_chips()
        self._switched_at = time.strftime("%H:%M")
        self._last_exe = exe if exe and exe not in SHELL_PROCS and scene.name != "默认" else ""
        st.app_icon.ic = APP_ICONS.icon(exe) if (APP_ICONS and self._last_exe.endswith(".exe")) else None
        st.app_icon.update()
        poll = next((r for r in results if r["key"] == "polling_rate"), None)
        # 这次没改轮询率（鼠标本来就是场景要的档位），也要显示当前生效的值，不能留空
        ap = self.ctl.applier
        now = (poll["new"] if poll and poll["ok"] else
               None if poll else (ap.current.get("polling_rate") if ap is not None else None)
               or scene.settings.get("polling_rate"))
        if now:
            st.rate.setText(f"{now} Hz")
            st.rate.setTextColor(tk.color("text", dark=False), tk.color("text", dark=True))
            st.ladder.set_rate(now)
            st.set_rate_mark(now)
            if poll:
                for c in self.mouse_cards.values():
                    c.v_rate.setText(f"{now} Hz")
        elif poll:
            st.rate.setText("设置失败")
            st.rate.setTextColor(ERR, ERR)
        self._update_state()
        if not results:
            return
        rate = (f"{poll['old']} → {poll['new']} Hz" if poll and poll["old"] else
                f"{poll['new']} Hz" if poll else "—") if not poll or poll["ok"] else "设置失败"
        done = {r["key"]: r["new"] for r in results if r["ok"]}
        changes: list = describe_settings(done, *self._names(), with_rate=False, with_pointer=False)
        desc_n = len(changes)
        failed = [r for r in results if not r["ok"] and r["key"] != "polling_rate"]
        if failed:
            changes.append((f"{len(failed)} 项失败", "bad", "\n".join(r.get("error") or r["key"] for r in failed)))
        self.history.add(time.strftime("%H:%M:%S"), scene.name,
                         exe or ("手动固定" if self.ctl.pinned_name else "启动"), rate,
                         scene.settings.get("polling_rate"), bool(poll and not poll["ok"]), changes,
                         assign=assignable_exe(scene.name, exe, bool(self.ctl.pinned_name)),
                         done=done if any(k in self.NAMED_KEYS for k in done) else None, desc_n=desc_n)
        if any(k in self.NAMED_KEYS for k in done):  # 配置名可能还没读到：先记下，读到后 relabel
            self._history_names = None

    def fixed_items(self, results: list) -> list[tuple]:
        """补上了的项 → 「已补上 · 耳机 主动降噪」标签（轮询率单独显示在右边，不重复）。"""
        done = {r["key"]: r["new"] for r in results if r["ok"] and r["key"] != "polling_rate"}
        out = []
        for c in describe_settings(done, *self._names(), with_rate=False, with_pointer=False):
            text, tip = (c[0], c[2] if len(c) > 2 else "") if isinstance(c, tuple) else (c, "")
            out.append((f"已补上 · {text}", "ok", tip or "切换时没设上（设备没开 / 软件没运行 / 写入失败），稍后自动补上了"))
        return out

    def on_retry(self, scene, results: list) -> None:
        """监控线程补上了之前没设上的项：更新状态徽章、设备瓦片，最近切换里那一行的「失败」改成「已补上」。"""
        if getattr(self, "_scene", None) is not scene:
            return
        merged = {r["key"]: r for r in getattr(self, "_last_results", []) or []}
        merged.update({r["key"]: r for r in results})
        self._last_results = list(merged.values())
        QTimer.singleShot(0, self._refresh_devices)
        self._refresh_chips()
        self._update_state()
        rows = self.history.rows
        if rows and rows[0].scene_name == scene.name:
            poll = next((r for r in results if r["key"] == "polling_rate" and r["ok"]), None)
            still = [r for r in results if not r["ok"] and r["key"] != "polling_rate"]
            rows[0].amend(self.fixed_items(results), still,
                          f"{poll['new']} Hz" if poll else None, poll["new"] if poll else None)


# ============================================================
#  页面：场景
# ============================================================
class PickProcessDialog(MessageBoxBase):
    """从正在运行的程序里选。有窗口的程序排在前面、带上窗口标题（游戏一般就是游戏名），后台进程在后面。
    new_scene：新建场景用（标题 / 按钮换成「新建场景」，场景名取第一个选中程序的窗口标题）。"""

    def __init__(self, procs: dict[str, str], existing: set[str], parent=None,
                 titles: dict[str, str] | None = None, new_scene: bool = False) -> None:
        super().__init__(parent)
        self.procs, self.existing = procs, existing
        self.titles = titles or {}
        self.new_scene = new_scene
        self.viewLayout.addWidget(SubtitleLabel("新建场景：选择程序" if new_scene else "从运行中的程序选择", self))
        tip = CaptionLabel("可多选 · 场景名取第一个程序的窗口标题 · 灰色的已在场景里"
                           if new_scene else "可多选 · 灰色的已添加", self)
        tip.setTextColor(QColor(0, 0, 0, 140), QColor(255, 255, 255, 140))
        self.viewLayout.addWidget(tip)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText("搜索进程名、窗口标题或路径")
        self.list = ListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.list.setIconSize(QSize(24, 24))
        self.list.setMinimumSize(520, 380)
        self.viewLayout.addWidget(self.search)
        self.viewLayout.addWidget(self.list)
        self.yesButton.setText("新建场景" if new_scene else "添加选中")
        self.cancelButton.setText("取消")
        self._picked: list[str] = []  # 选中的程序（按选的先后），搜索过滤掉的也保留
        self._filling = False
        self.list.itemSelectionChanged.connect(self._sync_picked)
        self.search.textChanged.connect(self._fill)
        self._fill("")

    def _sync_picked(self) -> None:
        if self._filling:
            return
        for k in range(self.list.count()):
            it = self.list.item(k)
            n = it.data(Qt.UserRole)
            if it.isSelected() and n not in self._picked:
                self._picked.append(n)
            elif not it.isSelected() and n in self._picked:
                self._picked.remove(n)

    def _fill(self, q: str) -> None:
        q = q.lower()
        self._filling = True
        self.list.clear()
        fallback = FIF.APPLICATION.icon()
        names = set(self.procs) | {n for n in self.titles if n not in SKIP_PROCS}
        order = sorted(names, key=lambda n: (n not in self.titles or n in SHELL_PROCS, n))
        for n in order:
            path, title = self.procs.get(n, ""), self.titles.get(n, "")
            if q and q not in n and q not in path.lower() and q not in title.lower():
                continue
            ic = APP_ICONS.icon(n) if APP_ICONS else None
            shown = title if len(title) <= 48 else title[:47] + "…"
            it = QListWidgetItem(ic or fallback, f"{n}  ·  {shown}" if shown else n)
            it.setData(Qt.UserRole, n)
            it.setToolTip("\n".join(t for t in (title, path or n) if t))
            it.setSizeHint(QSize(0, 40))
            if n in self.existing:
                it.setFlags(it.flags() & ~Qt.ItemIsSelectable & ~Qt.ItemIsEnabled)
                it.setText(f"{n}（{'已在场景里' if self.new_scene else '已添加'}）")
                it.setForeground(tk.color("text3"))
            self.list.addItem(it)
            if n in self._picked:
                it.setSelected(True)
        self._filling = False

    def selected(self) -> list[str]:
        return list(self._picked)


DEMO_LIBRARY = [  # 演示模式的游戏库（不读注册表）
    {"exe": "cs2.exe", "path": r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe",
     "name": "CS2", "last": 134407767910580000},
    {"exe": "valorant-win64-shipping.exe", "path": r"D:\Riot Games\VALORANT\live\ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe",
     "name": "VALORANT", "last": 134405000000000000},
    {"exe": "pioneergame.exe", "path": r"D:\SteamLibrary\steamapps\common\Arc Raiders\PioneerGame\Binaries\Win64\PioneerGame.exe",
     "name": "Arc Raiders", "last": 134400000000000000},
    {"exe": "forzahorizon6.exe", "path": r"D:\SteamLibrary\steamapps\common\ForzaHorizon6\forzahorizon6.exe",
     "name": "Forza Horizon 6", "last": 134390000000000000},
    {"exe": "cyberpunk2077.exe", "path": r"E:\Cyberpunk2077\bin\x64\Cyberpunk2077.exe", "name": "Cyberpunk 2077", "last": 0},
]


def filetime_text(ft: int) -> str:
    """FILETIME → 「12-03」（今年）/「2025-12-03」；0 = 空。"""
    if not ft:
        return ""
    t = time.localtime(ft / 1e7 - 11644473600)
    return time.strftime("%m-%d" if t.tm_year == time.localtime().tm_year else "%Y-%m-%d", t)


class GameLibraryDialog(MessageBoxBase):
    """从游戏库新建场景（2026-12-08）：列出 Windows 游戏记录里装着的游戏（最近玩过的在前），勾几个，一个游戏建一个场景。
    已经在场景里的灰着、写在哪个场景。名字是从安装目录推出来的游戏名。"""

    def __init__(self, games: list[dict], scene_of, parent=None) -> None:
        super().__init__(parent)
        self.games = games
        self.viewLayout.addWidget(SubtitleLabel("从游戏库新建场景", self))
        tip = CaptionLabel("Windows 记下的游戏 · 一个游戏一个场景 · 其他项跟随默认", self)
        tip.setTextColor(tk.color("text2", dark=False), tk.color("text2", dark=True))
        self.viewLayout.addWidget(tip)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText("搜索游戏名或进程名")
        self.list = ListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.NoSelection)  # 用勾选框：多选时一眼看得出选了哪些
        self.list.setIconSize(QSize(24, 24))
        self.list.setMinimumSize(520, 380)
        self.viewLayout.addWidget(self.search)
        self.viewLayout.addWidget(self.list)
        self.empty = caption("没找到 Windows 记下的游戏 · 玩过一次后会出现在这里", self)
        self.viewLayout.addWidget(self.empty)
        self.cancelButton.setText("取消")
        self._picked: list[str] = []
        self._filling = False
        self._in = {g["exe"]: scene_of(g["exe"]) for g in games}
        self._changed_item = None
        self.list.itemChanged.connect(self._on_changed)
        self.list.itemClicked.connect(self._toggle)
        self.search.textChanged.connect(self._fill)
        self._fill("")
        self._sync()

    def _fill(self, q: str) -> None:
        q = q.lower()
        self._filling = True
        self.list.clear()
        fallback = FIF.GAME.icon()
        for g in self.games:
            name = g["name"] or scene_name_for(g["exe"])
            if q and q not in name.lower() and q not in g["exe"]:
                continue
            ic = APP_ICONS.icon(g["exe"]) if APP_ICONS else None
            when = filetime_text(g["last"])
            it = QListWidgetItem(ic or fallback, f"{name}  ·  {g['exe']}" + (f"  ·  {when}" if when else ""))
            it.setData(Qt.UserRole, g["exe"])
            it.setToolTip("\n".join(t for t in (g["path"], f"最近玩 {when}" if when else "") if t))
            it.setSizeHint(QSize(0, 40))
            have = self._in.get(g["exe"])
            if have:
                it.setFlags(it.flags() & ~Qt.ItemIsSelectable & ~Qt.ItemIsEnabled)
                it.setText(f"{name}  ·  已在「{have}」")
                it.setForeground(tk.color("text3"))
                it.setData(Qt.CheckStateRole, Qt.Unchecked)  # 灰的勾选框占位：图标和其他行对齐
            else:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if g["exe"] in self._picked else Qt.Unchecked)
            self.list.addItem(it)
        self.empty.setVisible(not self.games)
        self._filling = False

    def _on_changed(self, it) -> None:
        self._changed_item = it  # 点在勾选框上：列表自己已经切过了，紧接着的 itemClicked 不再切
        self._sync()

    def _toggle(self, it) -> None:
        """点整行也能勾（不用非得点到勾选框）。"""
        if self._changed_item is it:
            self._changed_item = None
            return
        if it.flags() & Qt.ItemIsUserCheckable:
            it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)
            self._changed_item = None

    def set_checked(self, exe: str, on: bool = True) -> None:
        for k in range(self.list.count()):
            it = self.list.item(k)
            if it.data(Qt.UserRole) == exe and it.flags() & Qt.ItemIsUserCheckable:
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _sync(self) -> None:
        if not self._filling:
            for k in range(self.list.count()):
                it = self.list.item(k)
                e = it.data(Qt.UserRole)
                on = bool(it.flags() & Qt.ItemIsUserCheckable) and it.checkState() == Qt.Checked
                if on and e not in self._picked:
                    self._picked.append(e)
                elif not on and e in self._picked:
                    self._picked.remove(e)
        n = len(self._picked)
        self.yesButton.setText(f"新建 {n} 个场景" if n else "新建场景")
        self.yesButton.setEnabled(n > 0)

    def selected(self) -> list[dict]:
        by = {g["exe"]: g for g in self.games}
        return [by[e] for e in self._picked if e in by]


class SonarCard(SimpleCardWidget):
    """场景里每个 Sonar 通道选一个配置（不修改 / 某个配置）。"""
    edited = Signal(object)   # dict 或 None
    auto_edited = Signal(bool)
    configs_loaded = Signal()
    _loaded = Signal(object)  # 后台线程 → UI

    def __init__(self, demo: bool, parent=None) -> None:
        super().__init__(parent)
        self.demo = demo
        self.configs: list[dict] = []
        self.boxes: dict[str, ComboBox] = {}
        self.now_labels: dict[str, CaptionLabel] = {}
        self.current: dict[str, str] = {}
        self.opts: dict[str, list[str | None]] = {}
        self.value: dict[str, str] = {}
        self._loading = False
        self.inherit_text = "不修改"
        # 和设置卡同一套尺寸：左边距 16 + 图标 16 + 间距 16，标题、通道名都从 48 开始，下拉框右边距 16
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(0)
        ic = IconWidget(FIF.MUSIC, self)
        ic.setFixedSize(16, 16)
        head.addWidget(ic)
        head.addSpacing(16)
        head.addWidget(BodyLabel("Sonar 音频配置", self))
        head.addSpacing(12)
        self.head_badges = BadgeRow(self)
        head.addWidget(self.head_badges)
        head.addStretch()
        self._conn: list = [("正在读取…", "neutral")]
        self._origin_badge = None
        self.reload_btn = TransparentToolButton(FIF.SYNC, self)
        self.reload_btn.setToolTip("重新读取 Sonar 里的配置")
        self.reload_btn.installEventFilter(ToolTipFilter(self.reload_btn))
        self.reload_btn.clicked.connect(lambda: self.load(force=True))
        head.addWidget(self.reload_btn)
        lay.addLayout(head)
        self.status = CaptionLabel("", self)
        self.status.setWordWrap(True)
        self.status.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        self.status.setContentsMargins(32, 0, 0, 0)
        lay.addWidget(self.status)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(32, 0, 0, 0)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(8)
        lay.addLayout(self.grid)
        arow = QHBoxLayout()
        self.auto_sw = switch(self, False)
        self.auto_sw.checkedChanged.connect(lambda v: None if self._loading else self.auto_edited.emit(v))
        alab = QVBoxLayout()
        alab.setSpacing(0)
        alab.addWidget(BodyLabel("游戏通道按游戏自动匹配", self))
        cap = CaptionLabel("找 Sonar 里和游戏同名的配置", self)
        self.auto_row_tip = ("按窗口标题在 Sonar 里找名字和游戏相同的配置，例如打开 ARC Raiders 就用名为「ARC Raiders」的配置。"
                             "也可以在上方「匹配程序」里给每个程序单独指定。")
        cap.setWordWrap(True)
        cap.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        alab.addWidget(cap)
        arow.addLayout(alab, 1)
        arow.addWidget(self.auto_sw)
        self.auto_row = QWidget(self)
        self.auto_row.setLayout(arow)
        self.auto_row.setToolTip(self.auto_row_tip)
        arow.setContentsMargins(32, 6, 0, 0)
        lay.addWidget(self.auto_row)
        self.auto_row.hide()
        self._loaded.connect(self._on_loaded)
        self._started = False

    def set_origin(self, item) -> None:
        self._origin_badge = item
        self._render_badges()

    def set_inherit_label(self, text: str) -> None:
        """每个通道下拉框第一项的叫法：默认场景「不修改」，其他场景「跟随默认」（Sonar 按通道继承默认场景）。"""
        self.inherit_text = text
        for box in self.boxes.values():
            box.setItemText(0, text)

    def _render_badges(self) -> None:
        self.head_badges.set(([self._origin_badge] if self._origin_badge else []) + list(self._conn))

    def load(self, force: bool = False) -> None:
        self._started = True
        self._conn = [("正在读取…", "neutral")]
        self._render_badges()
        self.status.setText("正在读取 Sonar 配置…")
        self.status.show()
        self.reload_btn.setEnabled(False)
        demo = self.demo

        def work():
            try:
                if demo or not IS_WIN:
                    data = [{"id": f"d{i}", "name": n, "vad": v, "preset": p}
                            for i, (n, v, p) in enumerate([("Default", "game", True), ("FPS 脚步声", "game", False),
                                                           ("Apex 枪声", "game", False), ("ARC Raiders", "game", False),
                                                           ("Default", "chatRender", True),
                                                           ("人声增强", "chatRender", False), ("Default", "media", True),
                                                           ("音乐 · 低音", "media", False), ("Default", "chatCapture", True),
                                                           ("降噪麦克风", "chatCapture", False)])]
                else:
                    import sonar
                    data = sonar.list_configs(force=force)
                self._loaded.emit(data)
            except Exception as e:  # noqa: BLE001
                self._loaded.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _on_loaded(self, data) -> None:
        self.reload_btn.setEnabled(True)
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                discard(w)
        self.boxes.clear()
        self.now_labels.clear()
        if isinstance(data, Exception):
            self._conn = [("GG 未运行", "warn", str(data), True)]
            self._render_badges()
            self.status.setText("打开 GG 并启用 Sonar 后点右上角刷新；没运行时自动跳过")
            self.status.show()
            return
        import sonar
        self.configs = data
        order = {v: i for i, v in enumerate(sonar.CHANNEL_ORDER)}
        vads = sorted({c["vad"] for c in data if c["vad"]}, key=lambda v: order.get(v, 99))
        self._conn = [("已连接", "ok", "GG 没运行时自动跳过", True), (f"{len(data)} 个配置", "neutral")]
        self._render_badges()
        self.status.hide()
        self.setToolTip("「不修改」= 保持你启动程序时 Sonar 里的选择；「跟随默认」= 用「默认」场景里的选择")
        for row, vad in enumerate(vads):
            # Win11 设置行：通道名在左（正文字号），下拉框靠右对齐，和上面的设置卡片控件对齐
            self.grid.addWidget(BodyLabel(sonar.channel_name(vad), self), row, 0, Qt.AlignVCenter)
            box = ComboBox(self)
            box.setFixedWidth(240)
            items = [c for c in data if c["vad"] == vad]
            items.sort(key=lambda c: (not c["preset"], c["name"].lower()))
            self.opts[vad] = [None] + [c["id"] for c in items]
            box.addItems([self.inherit_text] + [c["name"] + ("（预设）" if c["preset"] else "") for c in items])
            box.currentIndexChanged.connect(lambda i, v=vad: self._changed(v, i))
            self.grid.addWidget(box, row, 2, Qt.AlignRight | Qt.AlignVCenter)
            self.boxes[vad] = box
            now = fit_caption(self)  # Sonar 里现在选的（耳机读数带回来的），挨着下拉框
            now.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            now.setMinimumWidth(tk.S1)
            now.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.grid.addWidget(now, row, 1, Qt.AlignVCenter)
            self.now_labels[vad] = now
        self.grid.setColumnStretch(1, 1)
        self.grid.setColumnStretch(2, 0)
        self.set_current(self.current)
        self.auto_row.setVisible(any(c["vad"] == "game" for c in data))
        self.set_value(self.value)
        self.configs_loaded.emit()

    def set_current(self, current: dict | None) -> None:
        """Sonar 里每个通道现在选的配置名（{通道: 名字}）：写在下拉框左边「现在 X」。GG 没运行时清空。"""
        self.current = dict(current or {})
        for vad, lbl in self.now_labels.items():
            name = self.current.get(vad)
            lbl.setText(f"现在 {name}" if name else "")
            lbl.setToolTip(f"Sonar 现在用的：{name}" if name else "")

    def set_auto(self, on: bool) -> None:
        self._loading = True
        self.auto_sw.setChecked(bool(on))
        self._loading = False

    def set_value(self, value: dict | None) -> None:
        self.value = dict(value or {})
        self._loading = True
        for vad, box in self.boxes.items():
            cid = self.value.get(vad)
            opts = self.opts[vad]
            if cid and cid not in opts:  # 场景里保存的配置在 Sonar 里已被删除
                opts.append(cid)
                box.addItem("（已删除的配置）")
            box.setCurrentIndex(opts.index(cid) if cid in opts else 0)
        self._loading = False

    def _changed(self, vad: str, i: int) -> None:
        if self._loading:
            return
        cid = self.opts[vad][i] if 0 <= i < len(self.opts[vad]) else None
        if cid:
            self.value[vad] = cid
        else:
            self.value.pop(vad, None)
        self.edited.emit(dict(self.value) or None)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self._started:
            self.load()


class MicControls(QObject):
    """麦克风设置卡片组：场景页和设备页共用。分三组：基础（增益 / 监听 / 电脑声音）、
    声音处理（降噪 / 压缩器 / 限幅器 / 低切 / 防喷罩）、音色与混响；section(key, 标题) 在每组前调用，由页面画分组标题。
    edit(key, value) 收到改动（None = 不修改 / 跟随上一级）；loading() 为 True 时不回调。"""
    COMBOS = (
        ("mic_denoiser", "QUIET_HOURS", "麦克风降噪", [("开", True), ("关", False)], "denoiser"),
        ("mic_compressor", "UNIT", "压缩器", [("关", "off"), ("轻", "light"), ("中", "medium"), ("重", "heavy")], "compressor"),
        ("mic_limiter", "SPEED_OFF", "限幅器", [("开", True), ("关", False)], "limiter"),
        ("mic_high_pass", "FILTER", "低切", [("关", 0), ("75 Hz", 75), ("150 Hz", 150)], "high_pass"),
        ("mic_popper", "CLOUD", "防喷罩", [("开", True), ("关", False)], "popper"),
    )
    NAMES = {"mic_compressor": {"off": "关", "light": "轻", "medium": "中", "heavy": "重"},
             "mic_high_pass": {0: "关", 75: "75 Hz", 150: "150 Hz"}}

    SECTIONS = {"basic": "基础", "processing": "声音处理", "tone": "音色与混响"}

    def __init__(self, parent: QWidget, add, edit, loading=lambda: False, section=None) -> None:
        super().__init__(parent)
        self.edit, self.ext_loading = edit, loading
        self._loading = False
        section = section or (lambda key, title: None)
        section("basic", self.SECTIONS["basic"])
        gw = QWidget(parent)
        gl = QHBoxLayout(gw)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(8)
        self.gain_lbl = BodyLabel("14.5 dB", gw)
        self.gain_lbl.setFixedWidth(64)
        self.gain_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.gain = SettingSlider(Qt.Horizontal, gw)
        self.gain.setRange(0, 72)  # 半分贝一格：0 ~ 36 dB
        self.gain.setPageStep(2)
        self.gain.setFixedWidth(180)
        self.gain_mode = ComboBox(gw)
        self.gain_mode.addItems(["不修改", "自动电平", "手动"])
        self.gain_mode.setFixedWidth(120)
        gl.addWidget(self.gain_lbl)
        gl.addWidget(self.gain)
        gl.addSpacing(12)
        gl.addWidget(self.gain_mode)
        self.gain.valueChanged.connect(self._gain_changed)
        self.gain_mode.currentIndexChanged.connect(lambda i: self._gain_changed())
        self.c_gain = setting_card(FIF.MICROPHONE, "麦克风增益", None, gw, parent)
        set_tip(self.c_gain, MIC_TIPS["gain"])
        self.b_gain = card_badges(self.c_gain)
        add(self.c_gain)
        mm = QWidget(parent)
        mml = QHBoxLayout(mm)
        mml.setContentsMargins(0, 0, 0, 0)
        mml.setSpacing(8)
        self.mix_lbl = BodyLabel("85%", mm)
        self.mix_lbl.setFixedWidth(64)
        self.mix_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.mix = SettingSlider(Qt.Horizontal, mm)
        self.mix.setRange(0, 100)
        self.mix.setSingleStep(5)
        self.mix.setPageStep(10)
        self.mix.setFixedWidth(180)
        # 开关在右、文字在左（和系统一样），和下拉框同宽：开关右边缘和上下的下拉框对齐
        self.mix_sw = switch(mm, False, "修改", "不修改")
        self.mix_sw.setFixedWidth(120)
        mml.addWidget(self.mix_lbl)
        mml.addWidget(self.mix)
        mml.addSpacing(12)
        mml.addWidget(self.mix_sw)
        self.mix.valueChanged.connect(self._mix_changed)
        self.mix_sw.checkedChanged.connect(lambda c: self._mix_changed())
        self.c_mix = setting_card(FIF.VOLUME, "麦克风监听", None, mm, parent)
        set_tip(self.c_mix, MIC_TIPS["monitor"])
        self.b_mix = card_badges(self.c_mix)
        add(self.c_mix)
        # 滑块 + 开关的卡：key → (卡片, 滑块, 数值标签, 开关, 徽章, 滑块值→设置值, 设置值→滑块值, 显示, 默认值)
        self.sliders: dict[str, tuple] = {}
        self._slider_card(parent, add, "mic_playback", FIF.MUSIC, "电脑声音（监听）", (0, 100, 5),
                          lambda v: v, lambda v: int(v), lambda v: f"{v}%", 100, "playback")
        self.combos: dict[str, tuple] = {}
        section("processing", self.SECTIONS["processing"])
        for key, icon, title, opts, tip in self.COMBOS:
            cb = ComboBox(parent)
            cb.addItems(["不修改"] + [o[0] for o in opts])
            cb.setFixedWidth(120)
            values = [None] + [o[1] for o in opts]
            cb.currentIndexChanged.connect(lambda i, k=key, v=values: self._emit(k, v[i] if 0 <= i < len(v) else None))
            card = setting_card(getattr(FIF, icon), title, None, cb, parent)
            set_tip(card, MIC_TIPS[tip])
            self.combos[key] = (cb, values, card_badges(card), {o[1]: o[0] for o in opts})
            add(card)
        section("tone", self.SECTIONS["tone"])
        self._slider_card(parent, add, "mic_tone", FIF.BRIGHTNESS, "音色", (-10, 10, 1),
                          lambda v: v * 10, lambda v: int(v) // 10, tone_text, 0, "tone")
        # 混响：加在哪里（一个下拉写两项：输出 / 耳机监听）
        self.rv_where = ComboBox(parent)
        self.rv_where.addItems(["不修改"] + [n for n, _ in REVERB_WHERE])
        self.rv_where.setFixedWidth(120)
        self.rv_where.currentIndexChanged.connect(self._where_changed)
        self.c_where = setting_card(FIF.ALBUM, "混响", None, self.rv_where, parent)
        set_tip(self.c_where, MIC_TIPS["reverb_where"])
        self.b_where = card_badges(self.c_where)
        add(self.c_where)
        # 混响类型 + 强度（选了类型才显示强度滑块）
        rw = QWidget(parent)
        rl = QHBoxLayout(rw)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        self.rv_lbl = BodyLabel("30", rw)
        self.rv_lbl.setFixedWidth(64)
        self.rv_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.rv_amt = SettingSlider(Qt.Horizontal, rw)
        self.rv_amt.setRange(0, 100)
        self.rv_amt.setSingleStep(5)
        self.rv_amt.setPageStep(10)
        self.rv_amt.setFixedWidth(180)
        self.rv_type = ComboBox(rw)
        self.rv_type.addItems(["不修改", "录音棚", "板式", "大厅"])
        self.rv_type.setFixedWidth(120)
        rl.addWidget(self.rv_lbl)
        rl.addWidget(self.rv_amt)
        rl.addSpacing(12)
        rl.addWidget(self.rv_type)
        self.rv_amt.valueChanged.connect(self._style_changed)
        self.rv_type.currentIndexChanged.connect(lambda i: self._style_changed())
        self.c_style = setting_card(FIF.PALETTE, "混响类型与强度", None, rw, parent)
        set_tip(self.c_style, MIC_TIPS["reverb_style"])
        self.b_style = card_badges(self.c_style)
        add(self.c_style)

    RV_TYPES = (None, "studio", "plate", "hall")

    def _slider_card(self, parent, add, key, icon, title, rng, to_val, from_val, fmt, default, tip) -> None:
        w = QWidget(parent)
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lbl = BodyLabel("", w)
        lbl.setFixedWidth(64)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sl = SettingSlider(Qt.Horizontal, w)
        lo, hi, step = rng
        sl.setRange(lo, hi)
        sl.setSingleStep(step)
        sl.setPageStep(step * 2)
        sl.setFixedWidth(180)
        sw = switch(w, False, "修改", "不修改")
        sw.setFixedWidth(120)
        lay.addWidget(lbl)
        lay.addWidget(sl)
        lay.addSpacing(12)
        lay.addWidget(sw)
        card = setting_card(icon, title, None, w, parent)
        set_tip(card, MIC_TIPS[tip])
        self.sliders[key] = (card, sl, lbl, sw, card_badges(card), to_val, from_val, fmt, default)

        def changed():
            lbl.setText(fmt(to_val(sl.value())))
            mute_slider(sl, lbl, sw.isChecked())
            self._emit(key, to_val(sl.value()) if sw.isChecked() else None)
        sl.valueChanged.connect(changed)
        sw.checkedChanged.connect(lambda c: changed())
        add(card)

    def _where_changed(self, i: int) -> None:
        if self._busy():
            return
        v = REVERB_WHERE[i - 1][1] if i >= 1 else (None, None)
        self.edit("mic_reverb_output", v[0])
        self.edit("mic_reverb_monitor", v[1])

    def _style_changed(self) -> None:
        kind = self.RV_TYPES[max(0, self.rv_type.currentIndex())]
        self.rv_lbl.setText(str(self.rv_amt.value()))
        self.rv_amt.setVisible(kind is not None)
        self.rv_lbl.setVisible(kind is not None)
        if self._busy():
            return
        self.edit("mic_reverb_type", kind)
        self.edit("mic_reverb_intensity", self.rv_amt.value() if kind else None)

    def cards(self) -> list:
        return ([self.c_gain, self.c_mix] + [t[0] for t in self.sliders.values()]
                + [cb.parentWidget() for cb, *_ in self.combos.values()] + [self.c_where, self.c_style])

    def set_inherit_label(self, text: str) -> None:
        """第一项的叫法：全局设置里是「不修改」，单个场景里是「跟随全局」（没单独设置就用全局的值）。"""
        self._loading = True
        try:
            self.gain_mode.setItemText(0, text)
            for cb, *_ in self.combos.values():
                cb.setItemText(0, text)
            self.rv_where.setItemText(0, text)
            self.rv_type.setItemText(0, text)
            self.mix_sw.setOffText(text)
            for t in self.sliders.values():
                t[3].setOffText(text)
        finally:
            self._loading = False

    def _busy(self) -> bool:
        return self._loading or self.ext_loading()

    def _emit(self, key: str, value) -> None:
        if not self._busy():
            self.edit(key, value)

    def _gain_changed(self) -> None:
        mode = self.gain_mode.currentIndex()
        db = self.gain.value() / 2
        self.gain_lbl.setText(f"{db:g} dB")
        self._show_slider(mode == 2)
        if self._busy():
            return
        if mode == 1:
            self.edit("mic_gain", None)
            self.edit("mic_auto_level", True)
        elif mode == 2:
            self.edit("mic_auto_level", False)
            self.edit("mic_gain", int(db) if db == int(db) else db)
        else:
            self.edit("mic_gain", None)
            self.edit("mic_auto_level", None)

    def _show_slider(self, manual: bool) -> None:
        """只有手动增益才显示滑块（自动电平 / 不修改时滑块没有意义，容易误会）。"""
        self.gain.setEnabled(manual)
        self.gain_lbl.setEnabled(manual)
        self.gain.setVisible(manual)
        self.gain_lbl.setVisible(manual)

    def _mix_changed(self) -> None:
        self.mix_lbl.setText(f"{self.mix.value()}%")
        mute_slider(self.mix, self.mix_lbl, self.mix_sw.isChecked())
        self._emit("mic_monitor_mix", self.mix.value() if self.mix_sw.isChecked() else None)

    def load(self, own: dict, eff: dict) -> None:
        """own：这一级自己设置的值（决定选中哪项）；eff：生效的值（滑块位置用它）。"""
        self._loading = True
        try:
            if own.get("mic_auto_level") is True:
                self.gain_mode.setCurrentIndex(1)
            elif "mic_gain" in own or own.get("mic_auto_level") is False:
                self.gain_mode.setCurrentIndex(2)
            else:
                self.gain_mode.setCurrentIndex(0)
            self.gain.setValue(round(float(eff.get("mic_gain", 14.5)) * 2))
            self.gain_lbl.setText(f"{self.gain.value() / 2:g} dB")
            self._show_slider(self.gain_mode.currentIndex() == 2)
            for key, (cb, values, _, _) in self.combos.items():
                cb.setCurrentIndex(values.index(own[key]) if key in own and own[key] in values else 0)
            self.mix_sw.setChecked("mic_monitor_mix" in own)
            self.mix.setValue(int(eff.get("mic_monitor_mix", 85)))
            self.mix_lbl.setText(f"{self.mix.value()}%")
            mute_slider(self.mix, self.mix_lbl, self.mix_sw.isChecked())
            for key, (_, sl, lbl, sw, _, to_val, from_val, fmt, default) in self.sliders.items():
                sw.setChecked(key in own)
                sl.setValue(from_val(eff.get(key, default)))
                lbl.setText(fmt(to_val(sl.value())))
                mute_slider(sl, lbl, sw.isChecked())
            if "mic_reverb_output" in own or "mic_reverb_monitor" in own:
                pair = (bool(own.get("mic_reverb_output", eff.get("mic_reverb_output", False))),
                        bool(own.get("mic_reverb_monitor", eff.get("mic_reverb_monitor", False))))
                self.rv_where.setCurrentIndex(1 + [v for _, v in REVERB_WHERE].index(pair))
            else:
                self.rv_where.setCurrentIndex(0)
            if "mic_reverb_type" in own or "mic_reverb_intensity" in own:
                kind = own.get("mic_reverb_type", eff.get("mic_reverb_type", "studio"))
                self.rv_type.setCurrentIndex(self.RV_TYPES.index(kind) if kind in self.RV_TYPES else 1)
            else:
                self.rv_type.setCurrentIndex(0)
            self.rv_amt.setValue(int(eff.get("mic_reverb_intensity", 30)))
            self._style_changed()
        finally:
            self._loading = False

    def update_badges(self, origin, eff: dict, extra: dict | None = None) -> None:
        """origin(key, fmt) → 来源徽章；extra：{key: [额外徽章]}（比如麦克风现在的读数）。"""
        extra = extra or {}
        auto = eff.get("mic_auto_level") is True
        gain_key = "mic_auto_level" if eff.get("mic_auto_level") is not None and "mic_gain" not in eff else "mic_gain"
        if auto:
            gain_key = "mic_auto_level"
        self.b_gain.set([origin(gain_key, lambda v: "自动电平" if eff.get("mic_auto_level") is True
                                else (f"{eff['mic_gain']:g} dB" if "mic_gain" in eff else "手动"))]
                        + list(extra.get("mic_gain", [])))
        self.b_mix.set([origin("mic_monitor_mix", lambda v: f"{v}%")] + list(extra.get("mic_monitor_mix", [])))
        for key, (_, _, _, _, badges, _, _, fmt, _) in self.sliders.items():
            badges.set([origin(key, fmt)] + list(extra.get(key, [])))
        where_off = eff.get("mic_reverb_output") is False and eff.get("mic_reverb_monitor") is False
        self.b_where.set([origin("mic_reverb_output" if "mic_reverb_output" in eff else "mic_reverb_monitor",
                                 lambda v: reverb_where_text(eff.get("mic_reverb_output"), eff.get("mic_reverb_monitor")))]
                         + list(extra.get("mic_reverb_output", [])))
        self.b_style.set([origin("mic_reverb_type" if "mic_reverb_type" in eff else "mic_reverb_intensity",
                                 lambda v: f"{REVERB_TYPE_NAMES.get(eff.get('mic_reverb_type'), '')} "
                                           f"{eff.get('mic_reverb_intensity', '')}".strip()),
                          ("混响关着时不起作用", "neutral", "「混响」选了输出或耳机监听，类型和强度才听得出来")
                          if where_off and ("mic_reverb_type" in eff or "mic_reverb_intensity" in eff) else None]
                         + list(extra.get("mic_reverb_type", [])))
        for key, (cb, _, badges, names) in self.combos.items():
            manual_only = key in core.MIC_MANUAL_ONLY
            cb.setEnabled(not (auto and manual_only))
            badges.set([origin(key, lambda v, n=names: n.get(v, str(v))),
                        ("自动电平时不起作用", "warn", MIC_AUTO_TIP) if auto and manual_only else None]
                       + list(extra.get(key, [])))


MIC_AUTO_TIP = ("用的是自动电平：压缩器和限幅器只在手动模式下起作用（Shure 官方说明），不会写入。\n"
                "想用它们，把「麦克风增益」改成「手动」。")


# ============================================================
#  场景墙（2026-12-24 用户从设计稿里选的 C）：左边固定面板 + 右边可以滑动的竖条
#  面板里直接改常用设置，少见的设置在「全部设置」；竖条宽度固定，放不下就往右滑，不越压越窄。
#  竖条的内容仍来自 ScenesPage.list 的每一项（同一份数据），这里只负责画和操作。
# ============================================================
def wall_font(size: int, base: QFont, bold: bool = False) -> QFont:
    return tk.font(size, QFont.DemiBold if bold else QFont.Normal, base)


def flow_draw(p: QPainter, k: float, dx: float, dy: float, new, old=None) -> None:
    """换内容：旧的顺着 (dx, dy) 的反方向移开并淡出，新的从那边过来淡入。k = 进度（已经缓动过）；new / old 是画图函数。"""
    if k >= 1.0:
        new()
        return
    base, dev = p.opacity(), p.device()
    dpr = (dev.devicePixelRatioF() if dev is not None else 1.0) or 1.0
    snap = lambda v: round(v * dpr) / dpr  # 对齐物理像素，字不会边走边糊
    for draw, a, t in ((old, 1.0 - k * 2.8, -k), (new, (k - 0.34) / 0.5, 1.0 - k)):
        if draw is not None and a > 0:
            p.save()
            p.setOpacity(base * min(1.0, a))
            p.translate(snap(dx * t), snap(dy * t))
            draw()
            p.restore()


def lerp_rect(a: QRectF, b: QRectF, t: float) -> QRectF:
    mix = lambda x, y: x + (y - x) * t
    return QRectF(mix(a.x(), b.x()), mix(a.y(), b.y()), mix(a.width(), b.width()), mix(a.height(), b.height()))


class FadeOver(QWidget):
    """原来的画面盖在上面淡掉，播完删掉自己，不挡鼠标。三种用法：
    - 只给 shot：平滑换成新的（排版没变，只有几处值不同——没变的地方看着完全不动）；
    - quick：旧的快速淡掉（下面的新内容自己会飞入）；
    - plate（颜色）：旧的先淡成一块空底，新的再浮出来；keep 以上（场景名）不盖底，名字一直在。"""

    def __init__(self, host: QWidget, shot: QPixmap, quick: bool = False, plate: QColor | None = None, keep: int = 0) -> None:
        super().__init__(host)
        self.shot, self.quick, self.plate, self.keep = shot, quick, plate, keep
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(QRect(QPoint(0, 0), shot.deviceIndependentSize().toSize()))
        curve = QEasingCurve(QEasingCurve.Linear) if quick or plate is not None else None
        self.tw = Tween(self, 0.0, tk.T_NORMAL if quick else tk.T_PAGE if plate is not None else tk.T_ENTER, curve)
        self.tw.anim.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.tw.to(1.0, start=0.0)
        if not self.tw.running():
            discard(self)

    @staticmethod
    def take(w: QWidget, bg: QColor | None = None) -> QPixmap | None:
        """拍下现在的样子；系统关了动画 / 没显示时不拍。bg：连底色一起拍（真正的交叉淡化：没变的地方一点不闪，
        变了的地方开头也不叠影），不给就是透明底。"""
        if not tk.motion_duration(1) or not w.isVisible() or w.window().isMinimized():
            return None
        dpr = w.devicePixelRatioF()
        pm = QPixmap(math.ceil(w.width() * dpr), math.ceil(w.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(bg or Qt.transparent)
        w.render(pm, QPoint(), renderFlags=QWidget.DrawChildren)
        return pm

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        t = self.tw.value
        if self.plate is not None:
            p.setRenderHint(QPainter.Antialiasing)
            p.setOpacity(1.0 - max(0.0, min(1.0, (t - 0.35) / 0.65)) ** 0.6)
            p.save()
            p.setClipRect(0, self.keep, self.width(), self.height())
            p.setPen(Qt.NoPen)
            p.setBrush(self.plate)
            p.drawRoundedRect(QRectF(self.rect()), tk.R_WALL, tk.R_WALL)
            p.restore()
            t = min(1.0, t / 0.4)
        p.setOpacity((1.0 - t) ** 2 if self.quick else 1.0 - t)
        p.drawPixmap(0, 0, self.shot)


class PillButton(QAbstractButton):
    """场景墙里的按钮。kind：solid 实心 · line 描边 · text 带下划线的文字 · live 黄底「正在用」（不能点）。"""

    def __init__(self, text: str, kind: str = "solid", parent=None, on_panel: bool = True) -> None:
        super().__init__(parent)
        self.kind, self.on_panel = kind, on_panel
        self.shown = True                              # 要不要显示（淡出途中控件还在）
        self.alpha = Tween(self, 1.0, tk.T_NORMAL, on_step=self._faded)
        self.tone = Tween(self, 0.0, tk.T_ENTER)       # 实心黑 0 → 1 正在用的黄
        self.wide = Tween(self, 0.0, tk.T_ENTER, on_step=lambda: self._resized())
        self.on_resize = lambda: None
        self._gone = ""                                # 正在被盖掉的旧文字
        self.setText(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setAccessibleName(text)
        w = QFontMetricsF(wall_font(tk.F_BODY, self.font(), True)).horizontalAdvance(text)
        self.full_w = math.ceil(w) + (4 if self.kind == "text" else 36)
        self.setFixedSize(self.full_w, 36)
        self.wide.jump(self.full_w)

    def become(self, kind: str, text: str) -> None:
        """「切到这个场景」↔「正在用」：同一个按钮变色、变宽、换字，不是一个消失另一个冒出来。"""
        if (kind, text) == (self.kind, self.text()):
            return
        old, w = self.text(), self.width()
        self.kind = kind
        self.setCursor(Qt.ArrowCursor if kind == "live" else Qt.PointingHandCursor)
        self.setText(text)
        self._gone = old
        self.wide.to(self.full_w, start=w)
        self.tone.to(1.0 if kind == "live" else 0.0)
        self.update()

    def _resized(self) -> None:
        if self.wide.value:
            self.setFixedWidth(round(self.wide.value))
            self.on_resize()

    def show_soft(self, on: bool) -> None:
        """淡入 / 淡出；淡出完才真的藏起来。"""
        if on != self.shown or (on and self.isHidden()):
            self.shown = on
            if on:
                self.show()
            self.alpha.to(1.0 if on else 0.0, tk.T_NORMAL if on else tk.T_FAST)
        if not on and not self.alpha.running():
            self.hide()

    def _faded(self) -> None:
        if not self.shown and self.alpha.value <= 0:
            self.hide()
        self.update()

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        ink = tk.color("wall_ink" if self.on_panel else "text")
        rad = r.height() / 2
        hot = self.underMouse() and self.kind != "live"
        p.setOpacity(self.alpha.value * (0.7 if self.isDown() and self.kind != "live" else 1.0))
        fg = ink
        if self.kind in ("solid", "live"):  # 黑和黄两层：换的时候新的一层从右边（竖条那边）盖过来，不经过脏兮兮的中间色
            k = self.tone.value
            solid = (mix_color(ink, tk.color("wall_ink2"), 0.5) if hot else ink, tk.color("wall_panel"))
            live = (QColor(tk.BRAND), QColor(tk.INK))
            now, was = (live, solid) if self.kind == "live" else (solid, live)
            done = k if self.kind == "live" else 1.0 - k
            p.setFont(wall_font(tk.F_BODY, self.font(), self.kind == "live"))
            edge = r.right() - r.width() * done
            for (bg, word), text, box, on in ((was, self._gone, QRectF(0, 0, edge, self.height()), done < 1),
                                              (now, self.text(), QRectF(edge, 0, self.width() - edge, self.height()), done > 0)):
                if on:
                    p.save()
                    if 0 < done < 1:
                        p.setClipRect(box)
                    p.setPen(Qt.NoPen)
                    p.setBrush(bg)
                    p.drawRoundedRect(r, rad, rad)
                    p.setPen(word)
                    p.drawText(r, Qt.AlignCenter, text)
                    p.restore()
        elif self.kind == "line":
            p.setPen(QPen(tk.color("wall_line"), 1))
            p.setBrush(tk.color("hover") if hot else Qt.NoBrush)
            p.drawRoundedRect(r, rad, rad)
        if self.kind not in ("solid", "live"):
            p.setFont(wall_font(tk.F_BODY, self.font()))
            p.setPen(fg)
            p.drawText(r, Qt.AlignCenter, self.text())
        if self.kind == "text":
            w = QFontMetricsF(p.font()).horizontalAdvance(self.text())
            y = r.center().y() + 10
            c = QColor(fg)
            c.setAlpha(255 if hot else 120)
            p.setPen(QPen(c, 1))
            p.drawLine(QPointF(r.center().x() - w / 2, y), QPointF(r.center().x() + w / 2, y))
        if self.hasFocus():
            p.setPen(QPen(ink, 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), rad, rad)


class SettingCell(QAbstractButton):
    """面板里的一格：产品图 + 现在的值 + 名字。没单独设置（跟随默认）时整格变淡。"""

    LIFT = 6  # 图的底边比格子图区的底高一点，给落地阴影和下面的字留空

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.spec: dict = {}
        self.art: DeviceArt | None = None
        self._shot: tuple | None = None
        self.was: dict | None = None    # 换场景时原来那套，正在移开
        self.k = 1.0                    # 换到哪了（面板统一走时钟）
        self.dx = self.dy = 0.0
        self.glow = Tween(self, 0.0, tk.T_NORMAL)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)

    def set_spec(self, s: dict) -> None:
        art = s.get("art")
        if art and self.art is None:
            self.art = DeviceArt(art[0], self, art[1], w=126, h=88, stage=False)
            self.art.glow = False
            self.art.hide()  # 只借它读图和画插画，自己不显示
        elif art:
            self.art.set_stem(*art)
        old, self.spec = self.spec, s
        if old and any(old.get(k) != s.get(k) for k in ("value", "own", "label", "key")):
            self.was = old
        self.setAccessibleName(f"{s['label']}：{s['value']}" + ("，跟随默认" if s["inherits"] and not s["own"] else ""))
        self.setToolTip(s.get("tip", ""))
        self.update()

    def _pixmap(self, w: int, h: int) -> QPixmap:
        """产品图画成一张透明底的图；图、主题、大小没变就用上次的。"""
        dpr = self.devicePixelRatioF()
        pix = self.art.pix
        key = (self.art.stem, pix.cacheKey() if pix is not None else 0, isDarkTheme(), w, h, dpr)
        if self._shot is None or self._shot[0] != key:
            pm = QPixmap(round(w * dpr), round(h * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            if is_photo(pix):  # 带背景的实拍照：裁成圆角图，不然是一块突兀的方底
                q = QPainter(pm)
                q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
                box = QPainterPath()
                box.addRoundedRect(QRectF(0, 0, w, h), tk.R_CARD, tk.R_CARD)
                q.setClipPath(box)
                k = max(w / pix.width(), h / pix.height())
                src = QRectF(0, 0, w / k, h / k)
                src.moveCenter(QPointF(pix.width() / 2, pix.height() / 2))
                q.drawPixmap(QRectF(0, 0, w, h), pix, src)
                q.end()
            else:
                self.art.setFixedSize(w, h)
                self.art.render(pm, QPoint(), renderFlags=QWidget.DrawChildren)
            self._shot = (key, pm)
        return self._shot[1]

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.glow.to(1.0)

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.glow.to(0.0)

    def paintEvent(self, e) -> None:
        s, was, k = self.spec, self.was, self.k
        if not s:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        if self.glow.value > 0 and not self.isChecked():  # 选中的框由面板画（在格子之间滑）
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("wall_well"))
            p.setOpacity(0.6 * self.glow.value)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), tk.R_CARD, tk.R_CARD)
            p.setOpacity(1.0)
        aw = int(min(r.width() - 20, 190))
        ah = max(28, min(int(aw * 0.85), 150, int(r.height()) - 74))  # 格子越大图越大
        shade = lambda x: 1.0 if x["own"] else 0.42
        p.setOpacity(shade(s) if was is None else shade(was) + (shade(s) - shade(was)) * k)
        if self.art is not None and s.get("art"):
            pm = self._pixmap(aw, ah)
            # 插画 / 透明底图在画布里是居中的：靠左对齐到文字，底边对齐到同一条线
            left, low = (0.0, 0.0) if is_photo(self.art.pix) else self._gaps(pm)
            p.drawPixmap(QPointF(10 - left, 10 + low - self.LIFT), pm)
        else:
            side = min(52, ah)
            box = QRectF(10, 10 + ah - side - self.LIFT, side, side)
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("wall_ink"))
            p.drawRoundedRect(box, tk.R_CARD, tk.R_CARD)
            if was is not None and isinstance(s.get("glyph"), str) and was.get("glyph") != s["glyph"]:
                p.save()
                p.setClipRect(box, Qt.IntersectClip)
                flow_draw(p, k, 0, 18, lambda: self._glyph(p, box, s), lambda: self._glyph(p, box, was))
                p.restore()
            else:
                self._glyph(p, box, s)
        p.setOpacity(1.0)
        y = 10 + ah + 8
        if was is None:
            self._words(p, s, y)
        else:
            flow_draw(p, k, self.dx, self.dy, lambda: self._words(p, s, y, "value"), lambda: self._words(p, was, y, "value"))
            if self._label(was) != self._label(s):
                flow_draw(p, k, 0, 0, lambda: self._words(p, s, y, "label"), lambda: self._words(p, was, y, "label"))
            else:
                self._words(p, s, y, "label")
        if self.hasFocus() and not self.isChecked():
            p.setPen(QPen(tk.color("wall_ink"), 2, Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), tk.R_CARD, tk.R_CARD)

    def _glyph(self, p: QPainter, box: QRectF, s: dict) -> None:
        if isinstance(s.get("glyph"), str):
            p.setPen(tk.color("wall_panel"))
            p.setFont(wall_font(tk.F_SUBTITLE, self.font(), True))
            p.drawText(box, Qt.AlignCenter, s["glyph"])
        else:
            s["glyph"].render(p, QRectF(box.center().x() - 12, box.center().y() - 12, 24, 24), color=tk.color("wall_panel"))

    @staticmethod
    def _label(s: dict) -> str:
        return s["label"] + ("，跟随默认" if not s["own"] and s["inherits"] else "")

    def _words(self, p: QPainter, s: dict, y: float, part: str = "") -> None:
        tw = self.width() - 16
        if part != "label":
            big = wall_font(tk.F_SUBTITLE, self.font(), s["own"])
            if QFontMetricsF(big).horizontalAdvance(s["value"]) > tw:  # 长名字换小一号，再放不下才截断
                big = wall_font(tk.F_BODY, self.font(), s["own"])
            p.setFont(big)
            p.setPen(tk.color("wall_ink" if s["own"] else "wall_ink2"))
            p.drawText(QRectF(10, y, tw, 26), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(big).elidedText(s["value"], Qt.ElideRight, tw))
        if part != "value":
            cap = wall_font(tk.F_CAPTION, self.font())
            p.setFont(cap)
            p.setPen(tk.color("wall_ink2"))
            p.drawText(QRectF(10, y + 26, tw, 18), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(cap).elidedText(self._label(s), Qt.ElideRight, tw))

    def _gaps(self, pm: QPixmap) -> tuple[float, float]:
        """图的左边、底边各有多少空白（只算一次）。各家产品图留白不一样，去掉以后左边对齐文字、底边在一条线上。"""
        if len(self._shot) == 2:
            img = pm.toImage().scaledToHeight(min(pm.height(), 200), Qt.SmoothTransformation)
            k = pm.height() / max(1, img.height()) / pm.devicePixelRatio()
            solid = lambda x, y: img.pixelColor(x, y).alpha() > 90  # 落地阴影不算
            ww, hh = img.width(), img.height()
            left = next((x for x in range(ww) if any(solid(x, y) for y in range(0, hh, 2))), 0)
            low = next((n for n in range(hh) if any(solid(x, hh - 1 - n) for x in range(0, ww, 2))), 0)
            self._shot = (*self._shot, (left * k, low * k))
        return self._shot[2]


class OptionBar(QWidget):
    """一排选项，选中的那个黑底；一个都没选 = 跟随默认。"""
    picked = Signal(object)
    H = 40

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: list[tuple[str, object]] = []
        self.current: object = None
        self.hover = -1
        self._from: QRectF | None = None              # 黑块从哪滑过来（None = 直接在位）
        self._old: tuple | None = None                # 换成另一台设备的选项：原来那排淡出
        self.slide = Tween(self, 1.0, tk.T_ENTER)
        self.show_k = Tween(self, 0.0, tk.T_NORMAL)   # 黑块显不显示（跟随默认时没有）
        self.mix = Tween(self, 1.0, tk.T_ENTER)
        self.setFixedHeight(self.H)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_items(self, items: list[tuple[str, object]], current: object) -> None:
        items = list(items)
        same = [t for t, _v in items] == [t for t, _v in self.items]
        old, had = self._spot(), self.index() >= 0
        if self.items and not same:
            self._old = (self.items, self.rects(), old if had else None)
        moved = current != self.current or not same
        self.items, self.current = items, current
        self.setAccessibleName("、".join(t + ("（选中）" if v == current else "") for t, v in items))
        has = self.index() >= 0
        if not same:
            self._from = None
            self.show_k.jump(1.0 if has else 0.0)
            self.mix.to(1.0, start=0.0) if self._old else self.mix.jump(1.0)
        elif moved:
            if has and had and old is not None:
                self._from = old
                self.slide.to(1.0, start=0.0)
            if has:
                self._last = self.index()
            self.show_k.to(1.0 if has else 0.0)
        self._last = self.index() if has else getattr(self, "_last", -1)
        self.update()

    def index(self) -> int:
        return next((i for i, (_t, v) in enumerate(self.items) if v == self.current), -1)

    def _spot(self) -> QRectF | None:
        """黑块现在画在哪（滑动中 = 中间位置）。"""
        i, rs = self.index(), self.rects()
        i = i if i >= 0 else getattr(self, "_last", -1)  # 正在淡出：留在原来那格
        if not 0 <= i < len(rs):
            return None
        return lerp_rect(self._from, rs[i], self.slide.value) if self._from is not None and self.slide.value < 1 else rs[i]

    def rects(self) -> list[QRectF]:
        """按文字长短分宽度：短的不浪费，长的不截断。"""
        if not self.items:
            return []
        fm = QFontMetricsF(wall_font(tk.F_BODY, self.font(), True))
        need = [fm.horizontalAdvance(t) + 16 for t, _v in self.items]
        room = self.width() - 4 * (len(need) - 1)
        extra = (room - sum(need)) / len(need)
        out, x = [], 0.0
        for n in need:
            w = n + extra if extra > 0 else n * room / sum(need)
            out.append(QRectF(x, 0, w, self.H))
            x += w + 4
        return out

    def _at(self, pos: QPointF) -> int:
        return next((i for i, r in enumerate(self.rects()) if r.contains(pos)), -1)

    def mouseMoveEvent(self, e) -> None:
        i = self._at(e.position())
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, e) -> None:
        self.hover = -1
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        i = self._at(e.position())
        if e.button() == Qt.LeftButton and i >= 0:
            self.picked.emit(self.items[i][1])

    def keyPressEvent(self, e) -> None:
        now = self.index()
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(e.key())
        if step and self.items:
            self.picked.emit(self.items[max(0, min(len(self.items) - 1, now + step))][1])
        else:
            super().keyPressEvent(e)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        new = lambda: self._row(p, self.items, self.rects(), self._spot(), self.show_k.value, self.hover)
        old = (lambda: self._row(p, *self._old, 1.0, -1)) if self._old else None
        flow_draw(p, self.mix.value, 0, tk.RISE, new, old)
        if self.mix.value >= 1:
            self._old = None
        self._focus(p)

    def _row(self, p: QPainter, items: list, rects: list[QRectF], spot: QRectF | None, k: float, hover: int) -> None:
        ink, panel = tk.color("wall_ink"), tk.color("wall_panel")
        if hover >= 0 and not (spot is not None and k >= 1 and rects[hover] == spot):
            p.setPen(Qt.NoPen)
            p.setBrush(panel)
            p.drawRoundedRect(rects[hover], 6, 6)

        def words(color: QColor, bold: bool) -> None:
            f = wall_font(tk.F_BODY, self.font(), bold)
            p.setFont(f)
            p.setPen(color)
            for (text, _v), r in zip(items, rects):
                p.drawText(r, Qt.AlignCenter, QFontMetricsF(f).elidedText(text, Qt.ElideRight, r.width() - 6))
        words(ink, False)
        if spot is not None and k > 0:  # 黑块盖在上面，滑到哪、哪里的字变成浅色
            p.save()
            p.setOpacity(p.opacity() * k)
            p.setPen(Qt.NoPen)
            p.setBrush(ink)
            p.drawRoundedRect(spot, 6, 6)
            p.setClipRect(spot, Qt.IntersectClip)
            words(panel, True)
            p.restore()

    def _focus(self, p: QPainter) -> None:
        if self.hasFocus():
            p.setPen(QPen(tk.color("wall_line"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)


class ScenePanel(QWidget):
    """左边固定的大面板：现在选中的场景。设置随点随存；整块自己排版，窗口矮时产品图先变小。"""
    use_scene = Signal()
    open_all = Signal(str)          # 打开「全部设置」并滚到哪一块（"" = 顶部）
    edited = Signal(str, object)    # 哪一项（格子的 key）、新值（None = 跟随默认）
    PAD = 26
    FLOW = tk.T_PAGE + 3 * tk.STAGGER // 2      # 换场景总共多久：名字先走，格子按列错开半拍跟上

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.info: dict = {"name": "", "apps": "", "live": False, "can_use": False, "match": False, "disabled": False}
        self.specs: list[dict] = []
        self.key = "mouse"
        self.cells: list[SettingCell] = []
        self.flow = Tween(self, self.FLOW, self.FLOW, QEasingCurve(QEasingCurve.Linear), on_step=self._flowed)
        self.turn = 0                                 # 往哪边换：1 = 选了右边的场景，-1 = 左边，0 = 同一个场景里改
        self.old: dict | None = None                  # 原来的名字 / 程序，正在移开
        self.frame = Tween(self, 1.0, tk.T_ENTER)     # 选中框在格子之间滑
        self._frame_from: QRectF | None = None
        self.head = Tween(self, 1.0, tk.T_ENTER)      # 下面那块换成另一台设备：标题换字
        self._head_old: dict | None = None
        self._head: tuple | None = None
        self.use_btn = PillButton("切到这个场景", "solid", self)
        self.use_btn.on_resize = self._place_use
        self.use_btn.clicked.connect(lambda: self.use_scene.emit() if self.use_btn.kind != "live" else None)
        self.match_btn = PillButton("增减程序", "text", self)
        self.match_btn.clicked.connect(lambda: self.open_all.emit("match"))
        self.all_btn = PillButton("全部设置", "text", self)
        self.all_btn.clicked.connect(lambda: self.open_all.emit(""))
        self.follow_btn = PillButton("改成跟随默认", "text", self)
        self.follow_btn.clicked.connect(lambda: self.edited.emit(self.key, None))
        self.options = OptionBar(self)
        self.options.picked.connect(lambda v: self.edited.emit(self.key, v))
        self.more_btn = PillButton("逐项设置", "line", self)
        self.more_btn.clicked.connect(lambda: self.open_all.emit(self.key))

    def spec(self) -> dict | None:
        return next((s for s in self.specs if s["key"] == self.key), None)

    def set_scene(self, info: dict, specs: list[dict], turn: int = 0) -> None:
        before, self.info, self.specs = self.info, info, specs
        if self.spec() is None and specs:
            self.key = specs[0]["key"]
        while len(self.cells) < len(specs):
            c = SettingCell(self)
            c.clicked.connect(lambda _on=False, i=len(self.cells): self.pick(self.specs[i]["key"]))
            self.cells.append(c)
        for c, s in zip(self.cells, specs):
            c.set_spec(s)
        self._sync()
        head = any(before[k] != info[k] for k in ("name", "apps", "disabled"))
        if before["name"] and (head or any(c.was for c in self.cells)):
            self.turn, self.old = turn, before if head else None
            cols = self._cols(len(specs))
            for i, c in enumerate(self.cells):
                c.late = (i % cols if turn >= 0 else cols - 1 - i % cols) * tk.STAGGER // 2
                c.dx, c.dy = 24.0 * turn, 0.0 if turn else float(tk.RISE)
            self.flow.to(self.FLOW, start=0.0)
        else:
            self._rest()

    def _rest(self) -> None:
        self.old = None
        for c in self.cells:
            c.was, c.k = None, 1.0

    def _k(self, late: float = 0.0) -> float:
        return tk.ease_out().valueForProgress(max(0.0, min(1.0, (self.flow.value - late) / tk.T_PAGE)))

    def _flowed(self) -> None:
        if self.old is not None:
            self.update(0, 0, self.width(), 122)
        for c in self.cells:
            if c.was is not None:
                c.k = self._k(c.late)
                c.update()
        if self.flow.value >= self.FLOW:
            self._rest()

    def _frame(self) -> QRectF | None:
        """选中框现在画在哪。"""
        c = next((c for c, s in zip(self.cells, self.specs) if s["key"] == self.key), None)
        if c is None:
            return None
        to = QRectF(c.geometry())
        return lerp_rect(self._frame_from, to, self.frame.value) if self._frame_from is not None and self.frame.value < 1 else to

    def pick(self, key: str) -> None:
        if key == self.key:
            return
        was = self._frame()
        self.key = key
        self._sync()
        if was is not None:
            self._frame_from = was
            self.frame.to(1.0, start=0.0)

    def _sync(self) -> None:
        for i, c in enumerate(self.cells):
            c.setVisible(i < len(self.specs))
            if i < len(self.specs):
                c.setChecked(self.specs[i]["key"] == self.key)
        i = self.info
        self.use_btn.become(*(("live", "正在用") if i["live"] else ("solid", "切到这个场景")))
        self.use_btn.show_soft(i["live"] or i["can_use"])
        self.match_btn.show_soft(i["match"])
        s = self.spec()
        if s is not None:
            self.options.set_items(s["options"], s["current"])
            if s["follow"]:
                self.follow_btn.setText(s["follow"])
            idle = "" if s["own"] or not s["follow"] else s["idle"]
            self.follow_btn.show_soft(bool(s["follow"]) and s["own"])
            now = (s["title"], idle)
            if self._head is not None and now != self._head:
                self._head_old = self._head
                self.head.to(1.0, start=0.0)
            self._head = now
            self.more_btn.setVisible(bool(s.get("more")))
            self.more_btn.setText(s.get("more") or "")
        self._place()
        self.update()

    # ---- 排版 ----
    def _place_use(self) -> None:
        self.use_btn.move(self.width() - self.PAD - self.use_btn.width(), 28)

    @staticmethod
    def _cols(n: int) -> int:
        return 4 if n > 6 or n == 4 else 3 if n > 2 else 2

    def _place(self) -> None:
        w, h, pad = self.width(), self.height(), self.PAD
        self._place_use()
        self.all_btn.move(w - pad - self.all_btn.width(), 78)
        self.match_btn.move(self.all_btn.x() - 20 - self.match_btn.width(), 78)
        self.ed = QRectF(pad, h - 22 - 98, w - 2 * pad, 98)
        self.options.setGeometry(int(self.ed.x()) + 12, int(self.ed.y()) + 46,
                                 int(self.ed.width()) - 24 - ((self.more_btn.width() + 8) if self.more_btn.isVisibleTo(self) else 0),
                                 OptionBar.H)
        self.more_btn.move(int(self.ed.right()) - 12 - self.more_btn.width(), int(self.ed.y()) + 48)
        self.follow_btn.move(int(self.ed.right()) - 14 - self.follow_btn.width(), int(self.ed.y()) + 6)
        n = len(self.specs)
        if not n:
            return
        cols = self._cols(n)
        rows = -(-n // cols)
        top, gap, x0 = 126, 6, pad - 10
        room = self.ed.y() - 14 - top
        cw = (w - 2 * x0 - gap * (cols - 1)) / cols
        ch = min(min(cw - 20, 190) * 0.85 + 78, (room - gap * (rows - 1)) / rows)
        top += max(0.0, (room - ch * rows - gap * (rows - 1)) / 2)
        for i, c in enumerate(self.cells[:n]):
            r, k = divmod(i, cols)
            c.setGeometry(round(x0 + k * (cw + gap)), round(top + r * (ch + gap)), int(cw), int(ch))

    def resizeEvent(self, e) -> None:
        self._place()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("wall_panel"))
        p.drawRoundedRect(QRectF(self.rect()), tk.R_WALL, tk.R_WALL)
        ink = tk.color("wall_ink")
        k, old, dx = self._k(), self.old, 40.0 * self.turn
        dy = 0.0 if self.turn else float(tk.RISE)
        for part, keys in ((self._name, ("name",)), (self._apps, ("apps", "disabled"))):
            if old is not None and any(old[x] != self.info[x] for x in keys):
                flow_draw(p, k, dx, dy, lambda: part(p, self.info), lambda: part(p, old))
            else:
                part(p, self.info)
        if self.spec() is None:
            return
        spot = self._frame()
        if spot is not None:
            p.setPen(QPen(ink, 2))
            p.setBrush(tk.color("wall_well"))
            p.drawRoundedRect(spot.adjusted(1, 1, -1, -1), tk.R_CARD, tk.R_CARD)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("wall_well"))
        p.drawRoundedRect(self.ed, tk.R_CARD, tk.R_CARD)
        for i, draw in enumerate((self._title, self._idle)):
            now, was = self._head[i], self._head_old[i] if self._head_old else self._head[i]
            if now != was:
                flow_draw(p, self.head.value, 0, tk.RISE, lambda: draw(p, now), lambda: draw(p, was))
            else:
                draw(p, now)

    def _name(self, p: QPainter, info: dict) -> None:
        pad = self.PAD
        right = self.width() - pad - (self.use_btn.full_w + 16 if self.use_btn.shown else 0)
        f = wall_font(tk.F_WALL, self.font(), True)
        if QFontMetricsF(f).horizontalAdvance(info["name"]) > right - pad:
            f = wall_font(tk.F_TITLE, self.font(), True)
        p.setFont(f)
        p.setPen(tk.color("wall_ink"))
        draw_text_gray(p, QRectF(pad, 18, right - pad, 58), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(f).elidedText(info["name"], Qt.ElideRight, right - pad))

    def _apps(self, p: QPainter, info: dict) -> None:
        pad, body = self.PAD, wall_font(tk.F_BODY, self.font())
        p.setFont(body)
        p.setPen(tk.color("wall_ink2"))
        end = (self.match_btn if info["match"] else self.all_btn).x() - 16
        text = ("已停用，不参与匹配 · " if info["disabled"] else "") + info["apps"]
        p.drawText(QRectF(pad, 78, end - pad, 36), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetricsF(body).elidedText(text, Qt.ElideRight, end - pad))

    def _title(self, p: QPainter, text: str) -> None:
        p.setFont(wall_font(tk.F_BODY, self.font(), True))
        p.setPen(tk.color("wall_ink"))
        p.drawText(QRectF(self.ed.x() + 14, self.ed.y() + 6, self.ed.width() * 0.6, 36), Qt.AlignVCenter | Qt.AlignLeft, text)

    def _idle(self, p: QPainter, text: str) -> None:
        p.setFont(wall_font(tk.F_BODY, self.font()))
        p.setPen(tk.color("wall_ink2"))
        p.drawText(QRectF(self.ed.x(), self.ed.y() + 6, self.ed.width() - 14, 36), Qt.AlignVCenter | Qt.AlignRight, text)


class PanelBack(QWidget):
    """页底：一块面板 + 44 号大标题。换标题时顺着 turn 的方向滑（1 = 从右边来，-1 = 左边，0 = 上下）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.name = self.old = ""
        self.sub = ""
        self.turn = 0
        self.right = 0      # 标题右边留给别的东西的宽度
        self.brand = lambda: ""   # 标题右边的品牌淡水印（设备页）
        self.flow = Tween(self, 1.0, tk.T_PAGE, on_step=lambda: self.update(0, 0, self.width(), 114))

    def enter(self) -> None:
        """从别的页切过来：等旧页淡掉，标题再浮上来（两页标题高度不同，不叠在一起）。"""
        self.old, self.turn = "", 0
        self.flow.to(1.0, start=0.0)

    def set_name(self, name: str, turn: int = 0) -> None:
        if name != self.name:
            self.old, self.name, self.turn = self.name, name, turn
            self.setAccessibleName(name)
            self.flow.to(1.0, start=0.0) if self.old else self.flow.jump(1.0)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(tk.color("full_panel"))
        p.drawRoundedRect(QRectF(self.rect()), tk.R_WALL, tk.R_WALL)
        brand = self.brand()
        if brand and self.width() > 720:
            paint_brand_mark(p, QRectF(self.width() - ScenePanel.PAD - self.right + 24, 24, self.right - 24, 46), brand,
                             Qt.AlignRight | Qt.AlignVCenter)
        flow_draw(p, self.flow.value, 40.0 * self.turn, 0.0 if self.turn else tk.RISE,
                  lambda: self._title(p, self.name), lambda: self._title(p, self.old))
        if self.sub:
            pad = ScenePanel.PAD
            p.setFont(wall_font(tk.F_BODY, self.font()))
            p.setPen(tk.color("text2"))
            sub = lambda: p.drawText(QRectF(pad, 78, self.width() - 2 * pad, 36), Qt.AlignVCenter | Qt.AlignLeft, self.sub)
            flow_draw(p, 1.0 if self.old else self.flow.value, 0.0, tk.RISE, sub)

    def _title(self, p: QPainter, name: str) -> None:
        pad, room = ScenePanel.PAD, self.width() - 2 * ScenePanel.PAD - self.right
        f = wall_font(tk.F_WALL, self.font(), True)
        if QFontMetricsF(f).horizontalAdvance(name) > room:
            f = wall_font(tk.F_TITLE, self.font(), True)
        p.setFont(f)
        p.setPen(tk.color("text"))
        draw_text_gray(p, QRectF(pad, 18, room, 58), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(f).elidedText(name, Qt.ElideRight, room))


class FullPanel(PanelBack):
    """场景页的「全部设置」：和概况同一块面板，场景名的位置、大小不变，右边的链接换成「返回」。
    里面的设置行不再一张张画卡片，只用细线隔开（plain_rows）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.sub = "全部设置"
        self.back_btn = PillButton("返回", "text", self, on_panel=False)

    def resizeEvent(self, e) -> None:
        self.back_btn.move(self.width() - ScenePanel.PAD - self.back_btn.width(), 78)


def plain_rows(root: QWidget) -> None:
    """面板里的设置行：不画卡片底和边框，只在上面画一条细线；图标和文字靠左对齐到分组标题。"""
    for c in root.findChildren(QFrame):
        if isinstance(c, (SettingCard, SimpleCardWidget)) and c.plain is None:
            c.plain = lambda: tk.color("full_line")
            lay = c.layout()
            m = lay.contentsMargins()
            lay.setContentsMargins(max(0, m.left() - 16), m.top(), max(0, m.right() - 16), m.bottom())
            tail = lay.itemAt(lay.count() - 1)
            if isinstance(c, SettingCard) and tail is not None and tail.spacerItem() is not None and not isinstance(c, ExpandCard):
                tail.spacerItem().changeSize(1, 0)  # 右边的控件也贴齐面板的边
                lay.invalidate()


class StripArrow(QAbstractButton):
    """竖条区两边的圆形箭头 / 「回到正在用的场景」黄色标签（text 不空时）。"""

    def __init__(self, right: bool, parent=None, live: bool = False) -> None:
        super().__init__(parent)
        self.right, self.live = right, live
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedSize(40, 40)
        if not live:
            self.setAccessibleName("往右滑" if right else "往左滑")
        self.hide()

    def set_name(self, text: str) -> None:
        if text != self.text():
            self.setText(text)
            self.setAccessibleName("回到" + text)
            self.setToolTip("回到正在用的场景")
            self.want_h = min(200, 28 + math.ceil(vertical_height(text, self._f())))
            self.setFixedSize(40, self.want_h)
            self.update()

    def _f(self) -> QFont:
        return wall_font(tk.F_BODY, self.font(), True)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        p.setPen(QPen(tk.color("strip_edge"), 1))
        p.setBrush(QColor(tk.BRAND) if self.live else tk.color("wall_panel"))
        p.drawRoundedRect(r, 18, 18)
        ink = QColor(tk.INK) if self.live else tk.color("wall_ink")
        if self.live:
            p.setFont(self._f())
            p.setPen(ink)
            draw_vertical(p, r.center().x(), 14, self.text(), self.height() - 24)
            return
        d = 1 if self.right else -1
        c = r.center()
        p.setPen(QPen(ink, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(c.x() - 2.5 * d, c.y() - 5), QPointF(c.x() + 2.5 * d, c.y()), QPointF(c.x() - 2.5 * d, c.y() + 5)]))


def _vertical_runs(text: str) -> list[tuple[str, bool]]:
    """竖排分段：中文一个字一段正着放，英文 / 数字连成一段转 90°。"""
    runs: list[tuple[str, bool]] = []
    for ch in text:
        latin = ord(ch) < 0x2E80
        if latin and runs and runs[-1][1]:
            runs[-1] = (runs[-1][0] + ch, True)
        else:
            runs.append((ch, latin))
    return [(t.strip() if lat else t, lat) for t, lat in runs if t.strip()]


def vertical_height(text: str, f: QFont) -> float:
    fm = QFontMetricsF(f)
    runs = _vertical_runs(text)
    return sum(fm.horizontalAdvance(t) if lat else f.pixelSize() * 1.12 for t, lat in runs) + 6 * max(0, len(runs) and sum(
        a[1] != b[1] for a, b in zip(runs, runs[1:])))


def draw_vertical(p: QPainter, cx: float, y: float, text: str, room: float) -> None:
    """从 y 往下竖着写，横向以 cx 居中；放不下时截断加「…」。"""
    f = p.font()
    while len(text) > 1 and vertical_height(text, f) > room:
        text = text.rstrip("…")[:-1] + "…"
    fm, size, last = QFontMetricsF(f), f.pixelSize(), None
    for t, latin in _vertical_runs(text):
        if last is not None and last != latin:
            y += 6
        last = latin
        if latin:
            w = fm.horizontalAdvance(t)
            p.save()
            p.translate(cx, y)
            p.rotate(90)
            p.drawText(QRectF(0, -size, w + 2, size * 2), Qt.AlignVCenter | Qt.AlignLeft, t)
            p.restore()
            y += w
        else:
            p.drawText(QRectF(cx - size, y, size * 2, size * 1.12), Qt.AlignCenter, t)
            y += size * 1.12


class SceneStrips(QWidget):
    """右边一排竖条，每根一个场景。滚轮一格滑一根、停下时对齐；左右拖排序（Esc 取消）；右键复制 / 停用 / 删除。"""
    moved = Signal(int, int)
    menu_at = Signal(int, QPoint)
    remove = Signal(int)
    W, GAP = 76, 6
    START = 8
    MINI = (("noise_mode", FIF.HEADPHONE), ("pad_profile", FIF.GAME), ("keyboard_profile", FIF.TILES),
            ("rakka_profile", FIF.TILES), ("ime_mode", FIF.LANGUAGE))

    def __init__(self, source: ListWidget, role: int, parent=None) -> None:
        super().__init__(parent)
        self.src, self.role = source, role
        self.movable = lambda row: False
        self.mini = lambda key, value: str(value)     # 一项设置在竖条上怎么写
        self.fields = lambda: [k for k, _i in self.MINI]
        self.live = -1
        self.hover = -1
        self.sx = Tween(self, 0.0, tk.T_ENTER, on_step=self._scrolled)
        self._acc = 0.0
        self._press: tuple[int, QPointF] | None = None
        self.drag = -1                                # 正在拖第几根
        self._at = self._grab = 0.0                   # 拖着的那根左边在哪（内容坐标）、抓在它的哪里
        self.slot = -1
        self._shift: dict[int, Tween] = {}
        # 画面是连着的：每次画之前和上一次比，位置变了的从原来的地方滑过来（_reconcile）
        self._names: list[str] | None = None          # 上次画时每根的名字（None = 还没画过 / 刚重新显示，直接到位）
        self._pos: dict[str, float] = {}              # 上次画时每根在哪（内容坐标）
        self._lift = -1                               # 排序时在动的那根：浮在别的上面
        self._loose = False                           # 刚放手：手里那根要滑回格子里
        self._seat: dict[str, tuple[str, float]] = {}  # 选中块 / 黄块上次在谁身上、画在哪
        self.mark = Tween(self, 0.0, tk.T_PAGE)       # 选中块离它该在的那根还差多远，归零 = 到位
        self.gold = Tween(self, 0.0, tk.T_PAGE)       # 「正在用」的黄块，同上
        self._born: dict[str, Tween] = {}             # 新建的那根淡入
        self._glow: dict[int, Tween] = {}             # 悬停
        self._shots: dict[tuple, QPixmap] = {}        # 滑动时每根只画一次字和图标，之后只挪位置；停下就清掉
        self._cursor = 0.0
        self._edge = QTimer(self, interval=16, timeout=self._edge_scroll)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._kbd_focus = False  # 用键盘移过来 / 按了方向键才画焦点框，鼠标点的不画
        self.setAccessibleName("场景")
        self.btn_l, self.btn_r = StripArrow(False, self), StripArrow(True, self)
        self.live_l, self.live_r = StripArrow(False, self, True), StripArrow(True, self, True)
        self.btn_l.clicked.connect(lambda: self.step(-self.page()))
        self.btn_r.clicked.connect(lambda: self.step(self.page()))
        for b in (self.live_l, self.live_r):
            b.clicked.connect(self.go_live)
        for sig in (source.model().dataChanged, source.model().rowsInserted, source.model().rowsRemoved, source.model().modelReset):
            sig.connect(lambda *_a: self.sync())
        source.currentRowChanged.connect(self._row_changed)

    # ---- 位置 ----
    def count(self) -> int:
        return self.src.count()

    def data(self, i: int) -> dict:
        it = self.src.item(i)
        return (it.data(self.role) if it is not None else None) or {}

    def pitch(self) -> int:
        return self.W + self.GAP

    def limit(self) -> float:
        return max(0.0, self.count() * self.pitch() - self.GAP - self.width())

    def page(self) -> int:
        return max(1, self.width() // self.pitch() - 1)

    def rect_of(self, i: int) -> QRectF:
        return QRectF(i * self.pitch() - self.sx.value, 0, self.W, self.height())

    def row_at(self, pos: QPointF) -> int:
        i = int((pos.x() + self.sx.value) // self.pitch())
        return i if 0 <= i < self.count() and self.rect_of(i).contains(pos) else -1

    def scroll_to(self, x: float, animate: bool = True) -> None:
        x = max(0.0, min(self.limit(), x))
        self.sx.to(x) if animate else self.sx.jump(x)

    def step(self, n: int) -> None:
        """滑 n 根，停在整根对齐的位置（最右端除外：贴着右边）。"""
        at = self.sx.target / self.pitch()
        self.scroll_to((math.floor(at + 1e-6) + n if n > 0 else math.ceil(at - 1e-6) + n) * self.pitch())

    def reveal(self, i: int, animate: bool = True) -> None:
        left, x = i * self.pitch(), self.sx.target
        if left < x:
            self.scroll_to(left, animate)
        elif left + self.W > x + self.width():
            self.scroll_to(math.ceil((left + self.W - self.width()) / self.pitch()) * self.pitch(), animate)

    def go_live(self) -> None:
        if self.live >= 0:
            self.src.setCurrentRow(self.live)
            self.reveal(self.live)

    def _row_changed(self, row: int) -> None:
        if row >= 0:
            self.reveal(row, self.isVisible())
        self.update()

    def sync(self) -> None:
        """列表内容变了：正在用的是哪根、滚动范围重新算。"""
        import shiboken6
        if not shiboken6.isValid(self.src):  # 退出时数据表先拆掉，拆的时候还会发一次信号
            return
        self._shots.clear()
        self.live = next((i for i in range(self.count()) if self.data(i).get("active")), -1)
        if self.sx.target > self.limit():
            self.scroll_to(self.limit(), False)
        self._scrolled()

    def _scrolled(self) -> None:
        x, lim = self.sx.value, self.limit()
        self.btn_l.setVisible(x > 8)
        self.btn_r.setVisible(lim - x > 8)
        off = ""
        if self.live >= 0:
            c = self.live * self.pitch() + self.W / 2
            off = "l" if c < x else "r" if c > x + self.width() else ""
            if off:
                self.live_l.set_name(self.data(self.live).get("name", "") + "正在用")
                self.live_r.set_name(self.live_l.text())
                self._place_arrows()
        self.live_l.setVisible(off == "l")
        self.live_r.setVisible(off == "r")
        self.update()

    def resizeEvent(self, e) -> None:
        self._shots.clear()
        self._place_arrows()
        self.scroll_to(self.sx.target, False)
        if self.src.currentRow() >= 0:
            self.reveal(self.src.currentRow(), False)  # 窗口变窄：选中的那根别跑出去
        self._scrolled()

    def _place_arrows(self) -> None:
        """箭头放在场景名下面、轮询率上面；名字太长、中间没空时才压在名字上。"""
        y = max(120, min(250, int(self.height() * 0.32)))
        f = wall_font(tk.F_STRIP, self.font(), True)
        name = max((vertical_height(self.data(i).get("name", ""), f) for i in range(self.count())), default=0)
        low = self.height() - 16 - 24 * sum(k in self.fields() for k, _g in self.MINI) - 36 - 46
        y = max(y, min(int(64 + name + 10), low))
        for b, side in ((self.btn_l, 0), (self.btn_r, 1)):
            b.move(self.width() - 44 if side else 4, y)
        for b, side in ((self.live_l, 0), (self.live_r, 1)):
            if b.text():  # 下面放不下时缩短，不往上挪去压住箭头
                b.setFixedHeight(max(60, min(b.want_h, self.height() - y - 54)))
            b.move(self.width() - 44 if side else 4, y + 46)

    # ---- 鼠标 / 键盘 ----
    def wheelEvent(self, e) -> None:
        e.accept()
        d = e.angleDelta()
        if abs(d.x()) > abs(d.y()):  # 触控板横着滑：跟手走
            self.scroll_to(self.sx.value - (e.pixelDelta().x() or d.x() / 2), False)
            return
        self._acc -= d.y()
        n = int(self._acc / 120)
        if n:
            self._acc -= n * 120
            self.step(n)

    def mousePressEvent(self, e) -> None:
        self._kbd_focus = False
        i = self.row_at(e.position())
        if e.button() == Qt.LeftButton and i >= 0:
            self._press = (i, e.position())

    def mouseMoveEvent(self, e) -> None:
        if self.drag >= 0:
            self._drag_to(e.position().x())
        elif self._press is not None and e.buttons() & Qt.LeftButton:
            i, start = self._press
            if abs(e.position().x() - start.x()) >= self.START and self.movable(i):
                self._begin(i, start.x())
                self._drag_to(e.position().x())
        else:
            i = self.row_at(e.position())
            if i != self.hover:
                self._hover(i)
                self.setCursor(Qt.PointingHandCursor if i >= 0 else Qt.ArrowCursor)
                self.setToolTip(self.src.item(i).toolTip() if i >= 0 else "")
                self.update()

    def mouseReleaseEvent(self, e) -> None:
        press, self._press = self._press, None
        if self.drag >= 0:
            self.drop()
        elif press is not None and e.button() == Qt.LeftButton and self.row_at(e.position()) == press[0]:
            self.src.setCurrentRow(press[0])
            self.reveal(press[0])

    def contextMenuEvent(self, e) -> None:
        i = self.row_at(QPointF(e.pos())) if e.reason() == e.Reason.Mouse else self.src.currentRow()
        if i >= 0:
            self.src.setCurrentRow(i)
            self.menu_at.emit(i, e.globalPos())

    def leaveEvent(self, e) -> None:
        self._hover(-1)

    def _hover(self, i: int) -> None:
        was, self.hover = self.hover, i
        for k, on in ((was, 0.0), (i, 1.0)):
            if k >= 0:
                self._glow.setdefault(k, Tween(self, 0.0, tk.T_NORMAL)).to(on)
        self.update()

    def hideEvent(self, e) -> None:
        self._names = None  # 再显示时直接到位，不补播看不见的时候发生的变化
        super().hideEvent(e)

    def keyPressEvent(self, e) -> None:
        self._kbd_focus = True
        row, k = self.src.currentRow(), e.key()
        if k == Qt.Key_Escape and self.drag >= 0:
            self.drop(cancel=True)
        elif k in (Qt.Key_Left, Qt.Key_Right):
            to = row + (1 if k == Qt.Key_Right else -1)
            if e.modifiers() & Qt.ControlModifier:
                if self.movable(row) and self.movable(to):
                    self.moved.emit(row, to)
            elif 0 <= to < self.count():
                self.src.setCurrentRow(to)
        elif k in (Qt.Key_Home, Qt.Key_End):
            self.src.setCurrentRow(0 if k == Qt.Key_Home else self.count() - 1)
        elif k == Qt.Key_Delete and self.movable(row):
            self.remove.emit(row)
        else:
            super().keyPressEvent(e)

    def focusInEvent(self, e) -> None:
        self._kbd_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        self.update()

    # ---- 拖动排序 ----
    def _begin(self, i: int, x: float) -> None:
        self.drag = self.slot = i
        self._grab = x - self.rect_of(i).x()
        self.setCursor(Qt.ClosedHandCursor)
        self.setFocus(Qt.MouseFocusReason)
        self._edge.start()

    def _drag_to(self, x: float) -> None:
        self._cursor = x
        rows = [i for i in range(self.count()) if self.movable(i)]
        self._at = max(rows[0] * self.pitch(), min(rows[-1] * self.pitch(), x - self._grab + self.sx.value))
        self.slot = max(rows[0], min(rows[-1], round(self._at / self.pitch())))
        for i in rows:
            if i == self.drag:
                continue
            away = self.pitch() if self.slot <= i < self.drag else -self.pitch() if self.drag < i <= self.slot else 0
            if i not in self._shift:
                self._shift[i] = Tween(self, 0.0, tk.T_NORMAL)
            self._shift[i].to(away)
        self.update()

    def _edge_scroll(self) -> None:
        """拖到两边时自己滑。"""
        near = max(0.0, 1 - self._cursor / 48), max(0.0, 1 - (self.width() - self._cursor) / 48)
        d = (min(1.0, near[1]) - min(1.0, near[0])) * 12
        if d:
            was = self.sx.value
            self.scroll_to(was + d, False)
            if self.sx.value != was:
                self._drag_to(self._cursor)

    def drop(self, cancel: bool = False) -> None:
        a, b = self.drag, self.drag if cancel else self.slot
        self._edge.stop()
        self.drag = self.slot = -1
        self._press = None
        for tw in self._shift.values():
            tw.anim.stop()
        self._shift.clear()
        self._loose = True  # 没换位置（取消 / 放回原处）也要从手里滑回去
        self.setCursor(Qt.PointingHandCursor)
        self.step(0) if self.sx.value < self.limit() else None
        self.update()
        if a != b:
            self.moved.emit(a, b)

    # ---- 画 ----
    def _x(self, i: int) -> float:
        """第 i 根现在画在哪（内容坐标，含拖动 / 归位中的偏移）。"""
        if i == self.drag:
            return self._at
        return i * self.pitch() + (self._shift[i].value if i in self._shift else 0.0)

    def _reconcile(self) -> None:
        """和上一次画的比：排序、增删后每根从原来的位置滑到新位置；选中块、黄块从原来那根滑到新的一根。
        放在画之前做：换场景要先花点时间读设置，那之后才开始计时，不会一上来就跳过前几帧。"""
        n, pitch = self.count(), self.pitch()
        names = [self.data(i).get("name", "") for i in range(n)]
        sel, live = self.src.currentRow(), self.live
        fresh = self._names is None
        if fresh:
            self._shift.clear()
            self._born.clear()
        elif self.drag < 0 and (names != self._names or self._loose):
            for i, name in enumerate(names):
                if name in self._pos:
                    off = self._pos[name] - i * pitch
                    if abs(off) > 0.5 or i in self._shift:
                        self._shift.setdefault(i, Tween(self)).to(0.0, tk.T_ENTER, start=off)
                elif n > len(self._names):  # 数量没变而名字没见过 = 改了名，不用淡入
                    self._born[name] = Tween(self, 0.0, tk.T_ENTER)
                    self._born[name].to(1.0)
            off = {i: abs(tw.value) for i, tw in self._shift.items() if tw.running()}
            self._lift = max(off, key=lambda i: (off[i], i == sel), default=-1) if n == len(self._names) else -1
        self._loose = self._loose and self.drag >= 0
        for key, tw, i in (("sel", self.mark, sel), ("live", self.gold, live)):
            name = names[i] if 0 <= i < n else ""
            was, x = self._seat.get(key, ("", 0.0))
            if fresh or not was or not name:
                if tw.value or tw.running():
                    tw.jump(0.0)
            elif name != was and self.drag < 0:
                tw.to(0.0, start=x - self._x(i))
            self._seat[key] = (name, x)
        if names != self._names:
            QTimer.singleShot(0, self._place_arrows)  # 场景名变了：箭头重新找空处（不在画的过程里挪控件）
        self._names = names

    def paintEvent(self, e) -> None:
        self._reconcile()
        self._fast = self._moving()
        if not self._fast:
            self._shots.clear()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), tk.R_WALL, tk.R_WALL)
        p.setClipPath(clip)
        dpr, sel, live, n = self.devicePixelRatioF() or 1.0, self.src.currentRow(), self.live, self.count()
        box = lambda x: QRectF(round((x - self.sx.value) * dpr) / dpr, 0, self.W, self.height())
        rects = {i: box(self._x(i)) for i in range(n)}
        view = QRectF(self.rect())
        seen = [i for i in rects if rects[i].intersects(view)]
        self._pos = {self._names[i]: self._x(i) for i in range(n)}
        gold = box(self._x(live) + self.gold.value) if 0 <= live < n else None
        mark = box(self._x(sel) + self.mark.value) if 0 <= sel < n else None
        for key, i, tw in (("sel", sel, self.mark), ("live", live, self.gold)):
            if 0 <= i < n:
                self._seat[key] = (self._names[i], self._x(i) + tw.value)
        lift = self._lift if self._lift in self._shift and abs(self._shift[self._lift].value) > 0.5 else -1
        top = self.drag if 0 <= self.drag < n else lift if lift < n else -1  # 拖着的那根（连同它身上的黄块 / 选中块）最后画；拖的时候列表可能重建
        rest = [i for i in seen if i != top]
        for i in rest:
            if rects[i] not in (gold, mark):  # 被整块盖住的不用画，圆角边上也不会透出底色
                self._strip(p, i, rects[i])
        self._plates(p, rects, rest, gold if live != top else None, mark if sel != top else None)
        if top >= 0:
            up = 1.0 if self.drag >= 0 else min(1.0, abs(self._shift[top].value) / self.pitch())
            ui_kit.paint_shadow(p, rects[top], tk.R_WALL, 10, round(60 * up), 0)
            self._strip(p, top, rects[top])
            self._plates(p, rects, [top], gold if live == top else None, mark if sel == top else None)

    def _plates(self, p: QPainter, rects: dict, rows: list[int], gold: QRectF | None, mark: QRectF | None) -> None:
        """两块滑动的底：黄 = 正在用，面板色 = 选中。经过谁，谁的图标和字就用这块底上的颜色画。"""
        def fill(r: QRectF, bg: QColor, ink: QColor, ink2: QColor, inside: QRectF | None = None) -> None:
            p.save()
            if inside is not None:
                p.setClipRect(inside, Qt.IntersectClip)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(r, tk.R_WALL, tk.R_WALL)
            p.setClipRect(r, Qt.IntersectClip)
            for i in rows:
                if rects[i].intersects(r):
                    self._content(p, i, rects[i], ink, ink2, bg)
            p.restore()
        brand, black = QColor(tk.BRAND), QColor(tk.INK)
        if gold is not None and gold != mark:
            fill(gold, brand, black, black)
        if mark is None:
            return
        panel = tk.color("wall_panel")
        fill(mark, panel, tk.color("wall_ink"), tk.color("wall_ink2"))
        if gold is not None and gold.intersects(mark):  # 又是正在用、又是选中：黄底 + 面板色的框，和左边的面板连得上
            fill(gold, brand, black, black, mark)
            p.setPen(QPen(panel, 4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(mark.adjusted(2, 2, -2, -2), tk.R_WALL - 2, tk.R_WALL - 2)
        if self._kbd_focus and self.hasFocus() and not self.mark.running():
            p.setPen(QPen(tk.color("wall_ink") if self.live != self.src.currentRow() else black, 1.5, Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(mark.adjusted(5, 5, -5, -5), tk.R_WALL - 4, tk.R_WALL - 4)

    def _strip(self, p: QPainter, i: int, r: QRectF) -> None:
        """一根平常的样子：底色按轮询率分四档。"""
        rate, born = self.data(i).get("rate") or 0, self._born.get(self._names[i])
        p.save()
        if born is not None:
            p.setOpacity(born.value)
        p.setPen(Qt.NoPen)
        bg = tk.color("strip_1" if rate <= 250 else "strip_2" if rate <= 500 else "strip_3" if rate <= 1000 else "strip_4")
        p.setBrush(bg)
        p.drawRoundedRect(r, tk.R_WALL, tk.R_WALL)
        glow = self._glow[i].value if i in self._glow and self.drag < 0 else 0.0
        if glow > 0:
            a = p.opacity()
            p.setOpacity(a * glow)
            p.setBrush(tk.color("hover"))
            p.drawRoundedRect(r, tk.R_WALL, tk.R_WALL)
            p.setOpacity(a)
        self._content(p, i, r, tk.color("strip_text"), tk.color("strip_text2"), None if glow > 0 or p.opacity() < 1 else bg)
        p.restore()

    def _moving(self) -> bool:
        return self.drag >= 0 or any(t.running() for t in (self.mark, self.gold, self.sx, *self._shift.values(), *self._born.values()))

    def _content(self, p: QPainter, i: int, r: QRectF, ink: QColor, ink2: QColor, bg: QColor | None = None) -> None:
        """图标和字。bg 不空而且正在滑：用拍好的（带不透明底，字的清晰度和停下时一样；圆角那 10 像素没有内容，不拍）。"""
        if bg is None or not self._fast:
            self._draw(p, i, r, ink, ink2)
            return
        dpr, cut = self.devicePixelRatioF() or 1.0, tk.R_WALL
        key = (i, ink.rgba(), bg.rgba())
        pm = self._shots.get(key)
        if pm is None:
            img = QImage(round(r.width() * dpr), round((r.height() - 2 * cut) * dpr), QImage.Format_RGB32)
            img.setDevicePixelRatio(dpr)
            img.fill(bg)
            q = QPainter(img)
            q.setRenderHints(p.renderHints())
            q.translate(-r.x(), -cut)
            self._draw(q, i, r, ink, ink2)
            q.end()
            pm = self._shots[key] = QPixmap.fromImage(img)
        p.drawPixmap(QPointF(r.x(), cut), pm)

    def _draw(self, p: QPainter, i: int, r: QRectF, ink: QColor, ink2: QColor) -> None:
        d = self.data(i)
        if not d:
            return
        rate = d.get("rate") or 0
        p.save()
        if d.get("disabled"):
            p.setOpacity(p.opacity() * 0.5)
        cx = r.center().x()
        # 最上面：程序图标（读不到时按用途画个图形）
        ic = QRectF(cx - 14, r.y() + 20, 28, 28)
        icons = [APP_ICONS.icon(n) for n in d.get("exes", [])[:4]] if APP_ICONS else []
        icon = next((x for x in icons if x is not None), None)
        if icon is not None:
            icon.paint(p, ic.toRect())
        else:
            (d.get("glyph") or FIF.APPLICATION).render(p, ic.adjusted(4, 4, -4, -4), color=ink)
        # 最下面：轮询率 + 每台设备一行（— 表示这个场景没单独设）
        fields = [(k, g) for k, g in self.MINI if k in self.fields()]
        y = r.bottom() - 16 - 24 * len(fields)
        own = d.get("own", {})
        for k, g in fields:
            on = k in own
            c = ink if on else ink2
            g.render(p, QRectF(r.x() + 8, y + 3, 14, 14), color=c)
            f = wall_font(tk.F_CAPTION, self.font())
            p.setFont(f)
            p.setPen(c)
            text = self.mini(k, own[k]) if on else "—"
            room = r.width() - 27  # 正好放得下四个汉字
            if QFontMetricsF(f).horizontalAdvance(text) > room:
                text = re.sub(r"^\d+ ", "", text)  # 「1 日常打字」放不下：名字比编号有用
            p.drawText(QRectF(r.x() + 25, y, room, 20), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(f).elidedText(text, Qt.ElideRight, room))
            y += 24
        top = r.bottom() - 16 - 24 * len(fields) - 36
        off = d.get("disabled")
        p.setFont(wall_font(tk.F_BODY, self.font(), True) if off else tk.numeric_font(tk.F_SUBTITLE, QFont.DemiBold, self.font()))
        p.setPen(ink)
        p.drawText(QRectF(r.x(), top, r.width(), 30), Qt.AlignCenter, "已停用" if off else str(rate) if rate else "—")
        p.setFont(wall_font(tk.F_STRIP, self.font(), True))
        draw_vertical(p, cx, r.y() + 64, d.get("name", ""), top - r.y() - 76)
        p.restore()


# ============================================================
#  顶部导航和底栏（代替原来的左侧栏）
# ============================================================
class TopNav(QWidget):
    """标题栏中间的一排页名。"""

    class Tab(QAbstractButton):
        def __init__(self, text: str, parent) -> None:
            super().__init__(parent)
            self.setText(text)
            self.setAccessibleName(text)
            self.setCheckable(True)
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.TabFocus)
            self.setFixedSize(math.ceil(QFontMetricsF(wall_font(tk.F_BODY, self.font(), True)).horizontalAdvance(text)) + 32, 40)

        def paintEvent(self, e) -> None:
            p = QPainter(self)
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
            on = self.isChecked()
            p.setFont(wall_font(tk.F_BODY, self.font(), on))
            p.setPen(tk.color("text" if on or self.underMouse() else "text2"))
            p.drawText(self.rect(), Qt.AlignCenter, self.text())
            if self.hasFocus():
                p.setPen(QPen(tk.color("text3"), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.tabs: dict[str, TopNav.Tab] = {}
        self.bar = Tween(self, 0.0, tk.T_ENTER)   # 当前页下面那条短线离目标还差多远
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

    def add(self, key: str, text: str, slot) -> None:
        t = self.tabs[key] = TopNav.Tab(text, self)
        t.clicked.connect(lambda _on=False: (self.set_current(key), slot()))
        self.layout().addWidget(t)
        self.adjustSize()

    def _center(self) -> float | None:
        t = next((t for t in self.tabs.values() if t.isChecked()), None)
        return None if t is None else t.x() + t.width() / 2

    def set_current(self, key: str) -> None:
        was = self._center()
        for k, t in self.tabs.items():
            t.setChecked(k == key)
        now = self._center()
        if was is not None and now is not None and was != now:
            self.bar.to(0.0, start=was + self.bar.value - now)
        self.update()

    def paintEvent(self, e) -> None:
        x = self._center()
        if x is not None:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("text"))
            p.drawRoundedRect(QRectF(x + self.bar.value - 9, self.height() - 6, 18, 2.5), 1.2, 1.2)


class TitleMark(QWidget):
    """标题栏左边的 Presto 字标；演示模式后面写明。"""

    def __init__(self, note: str = "", parent=None) -> None:
        super().__init__(parent)
        self.note = note
        self.setAttribute(Qt.WA_TransparentForMouseEvents)  # 按住这里也能拖窗口
        self.setFixedSize(230, 40)
        self.setAccessibleName(APP_NAME)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        w = paint_wordmark(p, 28, 21, 14, tk.color("text"), QColor(tk.BRAND) if isDarkTheme() else QColor(WM_ACCENT_LIGHT))
        nav = next((c for c in self.parentWidget().children() if isinstance(c, TopNav)), None) if self.parentWidget() else None
        if self.note and (nav is None or nav.x() - self.x() > 28 + w + 90):  # 窄窗口里会碰到导航：不写
            p.setFont(wall_font(tk.F_CAPTION, self.font()))
            p.setPen(tk.color("text2"))
            p.drawText(QRectF(28 + w + 12, 0, 120, 42), Qt.AlignVCenter | Qt.AlignLeft, self.note)


class StatusDock(QWidget):
    """底栏：现在用哪个场景、为什么 · 耳机降噪 · 电量 · 固定 / 暂停。每一页都在。
    接口和原来侧栏的 NavDock 一样（set_state、hits、同名信号），整块自己画、自己判断点击。"""
    toggle_run = Signal()
    toggle_pin = Signal()
    pick_noise = Signal(str)
    open_battery = Signal()
    H = 56

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.st: dict = {"running": True, "pinned": False, "can_pin": True, "noise": None, "headset": False,
                         "has_noise": True, "rows": [], "keys": ""}
        self.status = self._was = ""
        self.say = Tween(self, 1.0, tk.T_ENTER)       # 左边那句话换字
        self.noise_x = Tween(self, 0.0, tk.T_ENTER)   # 降噪选中块滑动
        self.hits: list[tuple[QRectF, str]] = []
        self.hover = ""
        self.reserve = 0       # 状态文字右边给「已保存 / 撤销」留的宽度
        self.setMouseTracking(True)
        self.setFixedHeight(self.H)

    NOISE = ("off", "transparency", "anc")

    def set_state(self, st: dict) -> None:
        was, self.st = self.st, {**self.st, **st}
        if self.st["noise"] in self.NOISE:
            i = self.NOISE.index(self.st["noise"])
            self.noise_x.to(i) if was["noise"] in self.NOISE and was["headset"] else self.noise_x.jump(i)
        self.update()

    def set_status(self, text: str) -> None:
        if text != self.status:
            self._was, self.status = self.status, text
            self.say.to(1.0, start=0.0) if self._was else self.say.jump(1.0)
        self.setAccessibleName(text)
        self.update()

    def status_end(self) -> int:
        """状态文字到哪里为止（右边接「已保存 / 撤销」）。"""
        return int(28 + 20 + QFontMetricsF(wall_font(tk.F_BODY, self.font())).horizontalAdvance(self.status)) + 14

    def _button(self, p: QPainter, right: float, text: str, key: str, enabled: bool = True, line: bool = True) -> float:
        """从右往左排的按钮，返回它的左边。"""
        w = QFontMetricsF(p.font()).horizontalAdvance(text) + 32
        r = QRectF(right - w, 10, w, 36)
        p.setOpacity(1.0 if enabled else 0.45)
        p.setPen(QPen(tk.color("bar_line"), 1) if line else Qt.NoPen)
        p.setBrush(tk.color("hover") if self.hover == key and enabled else Qt.NoBrush)
        p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 18, 18)
        p.setPen(tk.color("text"))
        p.drawText(r, Qt.AlignCenter, text)
        p.setOpacity(1.0)
        if enabled:
            self.hits.append((r, key))
        return r.left()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        st, self.hits = self.st, []
        body = wall_font(tk.F_BODY, self.font())
        p.setFont(body)
        x = self._button(p, self.width() - 20, "暂停自动切换" if st["running"] else "恢复自动切换", "run")
        x = self._button(p, x - 8, "取消固定" if st["pinned"] else "固定当前场景", "pin", st["can_pin"] or st["pinned"])
        x -= 22
        fm = QFontMetricsF(body)
        left = self.status_end() + self.reserve
        # 电量：平时和文字同色，低电量变红、充电变绿
        rows = st["rows"][:3]
        widths = [fm.horizontalAdvance(f"{r['pct']}%") + 22 for r in rows]
        need = sum(widths) + 18 * max(0, len(rows) - 1)
        if rows and x - need > left:
            area = QRectF(x - need - 8, 10, need + 16, 36)
            if self.hover == "battery":
                p.setPen(Qt.NoPen)
                p.setBrush(tk.color("hover"))
                p.drawRoundedRect(area, 8, 8)
            bx = x - need
            for r, w in zip(rows, widths):
                c = tk.color("bad" if r.get("low") else "ok" if r.get("charging") else "text")
                if r["icon"] == "mouse":  # 图标集里没有鼠标：画个轮廓
                    p.setPen(QPen(c, 1.4))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(QRectF(bx + 3, 21, 9, 14), 4.5, 4.5)
                    p.drawLine(QPointF(bx + 7.5, 23), QPointF(bx + 7.5, 26))
                else:
                    r["icon"].render(p, QRectF(bx, 20, 16, 16), color=c)
                p.setPen(c)
                p.drawText(QRectF(bx + 21, 10, w, 36), Qt.AlignVCenter | Qt.AlignLeft, f"{r['pct']}%")
                bx += w + 18
            self.hits.append((area, "battery"))
            x = area.left() - 14
        # 耳机降噪：三档
        if st.get("has_noise", True) and x - 170 > left:
            ok = st["headset"]
            seg = QRectF(x - 168, 12, 168, 32)
            p.setOpacity(1.0 if ok else 0.4)
            p.setPen(Qt.NoPen)
            p.setBrush(tk.color("strip_2"))
            p.drawRoundedRect(seg, 8, 8)
            cap = wall_font(tk.F_CAPTION, self.font())
            if ok and st["noise"] in self.NOISE:
                p.setBrush(tk.color("wall_panel"))
                p.drawRoundedRect(QRectF(seg.left() + 2 + self.noise_x.value * 55, seg.top() + 2, 54, 28), 6, 6)
            for i, (mode, label) in enumerate((("off", "关闭"), ("transparency", "通透"), ("anc", "降噪"))):
                b = QRectF(seg.left() + 2 + i * 55, seg.top() + 2, 54, 28)
                on = ok and st["noise"] == mode
                if not on and self.hover == "noise:" + mode:
                    p.setBrush(tk.color("hover"))
                    p.setPen(Qt.NoPen)
                    p.drawRoundedRect(b, 6, 6)
                p.setFont(cap)
                p.setPen(tk.color("wall_ink" if on else "text"))
                p.drawText(b, Qt.AlignCenter, label)
                if ok:
                    self.hits.append((b, "noise:" + mode))
            p.setOpacity(1.0)
            x = seg.left() - 14
        # 左边：状态点 + 一句话
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tk.BRAND) if st["running"] else tk.color("text3"))
        p.drawEllipse(QRectF(28, 24, 9, 9))
        p.setFont(body)
        p.setPen(tk.color("text"))
        room = max(40.0, x - 48 - self.reserve)
        draw = lambda t: p.drawText(QRectF(48, 10, room, 36), Qt.AlignVCenter | Qt.AlignLeft, fm.elidedText(t, Qt.ElideRight, room))
        flow_draw(p, self.say.value, 0, tk.RISE, lambda: draw(self.status), lambda: draw(self._was))

    def _hit(self, pos: QPointF) -> str:
        return next((k for r, k in self.hits if r.contains(pos)), "")

    def mouseMoveEvent(self, e) -> None:
        h = self._hit(e.position())
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.setToolTip("耳机降噪" if h.startswith("noise") else "查看续航" if h == "battery" else "")
            self.update()

    def leaveEvent(self, e) -> None:
        self.hover = ""
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        h = self._hit(e.position())
        if h == "run":
            self.toggle_run.emit()
        elif h == "pin":
            self.toggle_pin.emit()
        elif h.startswith("noise:"):
            self.pick_noise.emit(h[6:])
        elif h == "battery":
            self.open_battery.emit()


class ScenesPage(QWidget):
    changed = Signal()     # 有未保存修改
    save_requested = Signal()
    icons_found = Signal()  # 后台找到了程序图标（线程 → 界面）

    def __init__(self, app: "MainWindow", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("scenes")
        self.app = app
        self.sel = 0
        self._loading = False

        root = QHBoxLayout(self)
        root.setContentsMargins(20, 0, 20, 0)
        root.setSpacing(6)
        # 顶栏右边的「新建」：空白场景 / 从正在运行的程序新建 / 最近没配上场景的程序（主窗口把它放进标题栏）
        self.new_btn = NativeDropDownButton(FIF.ADD, "新建场景", self)
        self.new_btn.build_menu = self.new_menu
        # 改动自动保存并立即生效：保存状态和「撤销」显示在底栏（主窗口放过去），平时不占地方
        self.save_state = Badge("自动保存", "neutral", self)
        self.save_state.hide()
        self.undo_btn = TransparentPushButton(FIF.RETURN, "撤销", self)
        self.undo_btn.clicked.connect(app.undo_scenes)
        self.undo_btn.hide()

        # 场景数据表：不显示，竖条照着它画（匹配顺序 = 从左到右）
        self.list = ListWidget(self)
        self.list_delegate = _make_scene_delegate()(self.list)
        self.list.hide()
        self.list.currentRowChanged.connect(self._on_row)
        qconfig.themeChangedFinished.connect(self._restyle_icons)

        # 左：固定面板。两页：概况（常用设置直接改）/ 全部设置
        self.left = QWidget(self)
        lw = QVBoxLayout(self.left)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.setSpacing(0)
        self.panel = ScenePanel(self.left)
        self.panel.use_scene.connect(lambda: app._pin(self._row_name(self.sel)))
        self.panel.open_all.connect(self.show_all)
        self.panel.edited.connect(self._quick_edit)
        lw.addWidget(self.panel, 1)
        self.full = FullPanel(self.left)
        fl = QVBoxLayout(self.full)
        fl.setContentsMargins(ScenePanel.PAD, 122, 10, 12)
        fl.setSpacing(0)
        self.back_btn = self.full.back_btn
        self.back_btn.clicked.connect(self.show_brief)
        self.full.hide()
        lw.addWidget(self.full, 1)
        root.addWidget(self.left)

        # 右：可以滑动的竖条
        self.strips = SceneStrips(self.list, self.list_delegate.ROLE, self)
        self.strips.movable = self._row_movable
        self.strips.mini = self._mini_text
        self.strips.fields = self._mini_fields
        self.strips.moved.connect(self.reorder_scene)
        self.strips.remove.connect(self.remove_scene)
        self.strips.menu_at.connect(self._strip_menu)
        root.addWidget(self.strips, 1)

        # 全部设置
        sa = ScrollArea(self.full)
        self.editor_scroll = sa
        sa.setWidgetResizable(True)
        sa.setStyleSheet("QScrollArea{background:transparent;border:none}#ed{background:transparent}")
        ed = QWidget()
        ed.setObjectName("ed")
        sa.setWidget(ed)
        el = QVBoxLayout(ed)
        el.setContentsMargins(0, 0, 16, 12)
        el.setSpacing(tk.GROUP_GAP)
        fl.addWidget(sa, 1)
        self._wall_timer = QTimer(self, singleShot=True, interval=0, timeout=self._fill_wall)

        def header(text: str, hint: str = "") -> StrongBodyLabel:
            h = StrongBodyLabel(ed)
            h.setTextFormat(Qt.RichText)
            h.setText(head_text(text, hint))
            h.setContentsMargins(0, tk.SECTION_GAP, 0, 6)
            el.addWidget(h)
            return h

        self._inherit = "不修改"  # 控件第一项的叫法：默认场景「不修改」，其他场景「跟随默认」

        # 场景名称（右侧带「删除场景」，和其他操作分开）
        self.name = LineEdit(ed)
        self.name.setFixedWidth(220)
        self.name.textEdited.connect(lambda t: self._edit("name", t.strip()))
        nw = QWidget(ed)
        nl = QHBoxLayout(nw)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(tk.S2)
        nl.addWidget(self.name)
        # 临时停用：不参与匹配，设置都留着（2026-12-07，交互优化第 3 条）
        self.enable_sw = switch(nw, True, "启用", "停用")
        self.enable_sw.setToolTip("停用 · 暂时不参与匹配，设置保留")
        self.enable_sw.checkedChanged.connect(lambda on: self._edit("disabled", None if on else True))
        nl.addWidget(self.enable_sw)
        self.del_btn = TransparentPushButton(FIF.DELETE, "删除场景", nw)
        self.del_btn.clicked.connect(self.del_scene)
        nl.addWidget(self.del_btn)
        self.c_name = setting_card(FIF.TAG, "名称", None, nw, ed)
        el.addWidget(self.c_name)
        # 默认场景：顶部说明它是做什么的（占「名称」「匹配程序」的位置）
        self.default_tip = SimpleCardWidget(ed)
        dl = QHBoxLayout(self.default_tip)
        dl.setContentsMargins(18, 14, 18, 14)
        di = IconWidget(FIF.INFO, self.default_tip)
        di.setFixedSize(16, 16)
        dl.addWidget(di)
        dl.addSpacing(8)
        dl.addWidget(BodyLabel("没配上任何场景时用它；其他场景没设的项也跟随这里。\n"
                               "暂停 / 退出时轮询率回到这里的值。",
                               self.default_tip), 1)
        el.addWidget(self.default_tip)
        # 「游戏（自动识别）」：说明 + 开关 + 「不是游戏」名单（占「名称」「匹配程序」的位置）
        self.auto_tip = SimpleCardWidget(ed)
        al = QHBoxLayout(self.auto_tip)
        al.setContentsMargins(18, 14, 18, 14)
        ai = IconWidget(FIF.GAME, self.auto_tip)
        ai.setFixedSize(16, 16)
        al.addWidget(ai, 0, Qt.AlignTop)
        al.addSpacing(8)
        acol = QVBoxLayout()
        acol.setSpacing(4)
        acol.addWidget(BodyLabel("没配上场景的游戏用这里 · 没设的跟随「默认」", self.auto_tip))
        self.auto_how = caption("认游戏靠 Windows 游戏记录 · 进程名 · 游戏库目录 · 独占全屏", self.auto_tip)
        acol.addWidget(self.auto_how)
        self.auto_excl = caption("", self.auto_tip)
        acol.addWidget(self.auto_excl)
        al.addLayout(acol, 1)
        self.auto_unexcl = TransparentPushButton(FIF.RETURN, "移出名单…", self.auto_tip)
        self.auto_unexcl.clicked.connect(self._unexclude_menu)
        al.addWidget(self.auto_unexcl, 0, Qt.AlignVCenter)
        self.auto_sw = switch(self.auto_tip, True)
        self.auto_sw.checkedChanged.connect(self._auto_toggled)
        al.addWidget(self.auto_sw, 0, Qt.AlignVCenter)
        el.addWidget(self.auto_tip)
        # 匹配程序：场景最核心的设置，放在最前面（新建场景不用滚到底）
        self.h_match = header("匹配程序")
        self.match = SimpleCardWidget(ed)
        ml = QVBoxLayout(self.match)
        ml.setContentsMargins(18, 14, 18, 16)
        ml.setSpacing(10)
        mh = QHBoxLayout()
        mi = IconWidget(FIF.GAME, self.match)
        mi.setFixedSize(16, 16)
        mh.addWidget(mi)
        mh.addSpacing(8)
        # 分组标题已经是「匹配程序」，卡片里改成说明它的作用，不再重复标题
        mh.addWidget(BodyLabel("前台是这些程序时使用本场景", self.match))
        self.proc_count = CaptionLabel("", self.match)
        self.proc_count.setTextColor(QColor(0, 0, 0, 140), QColor(255, 255, 255, 140))
        mh.addSpacing(6)
        mh.addWidget(self.proc_count)
        mh.addStretch()
        b_pick = PushButton(FIF.SEARCH, "从运行中的程序选择", self.match)
        b_pick.clicked.connect(self.pick_running)
        mh.addWidget(b_pick)
        ml.addLayout(mh)

        self.procs = ListWidget(self.match)
        self.procs.setSelectionMode(QAbstractItemView.NoSelection)
        self.procs.setFocusPolicy(Qt.NoFocus)
        self.procs.setUniformItemSizes(False)
        # 高度随内容增长，只用外层滚动条，避免两层滚动
        self.procs.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.procs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        ml.addWidget(self.procs)
        self.empty_tip = CaptionLabel("还没有程序 · 点「从运行中的程序选择」或在下面输入进程名", self.match)
        self.empty_tip.setTextColor(QColor(0, 0, 0, 140), QColor(255, 255, 255, 140))
        self.empty_tip.setWordWrap(True)
        ml.addWidget(self.empty_tip)

        ar = QHBoxLayout()
        ar.setSpacing(8)
        self.proc_in = LineEdit(self.match)
        self.proc_in.setPlaceholderText("输入进程名，如 cs2.exe")
        self.proc_in.setClearButtonEnabled(True)
        self.proc_in.returnPressed.connect(self.add_proc)
        ar.addWidget(self.proc_in, 1)
        b_add = PrimaryPushButton(FIF.ADD, "添加", self.match)
        b_add.clicked.connect(self.add_proc)
        ar.addWidget(b_add)
        ml.addLayout(ar)

        self.recent_btn = TransparentPushButton(FIF.HISTORY, "", self.match)
        self.recent_btn.clicked.connect(self.add_recent)
        self.recent_btn.hide()
        rr = QHBoxLayout()
        rr.setContentsMargins(0, 0, 0, 0)
        rr.addWidget(self.recent_btn)
        rr.addStretch()
        ml.addLayout(rr)
        el.addWidget(self.match)

        self.regex = LineEdit(ed)
        self.regex.setFixedWidth(260)
        self.regex.setPlaceholderText("例如 (?i)bilibili|youtube")
        self.regex.textEdited.connect(lambda t: self._edit("title_regex", t))
        self.c_regex = setting_card(FIF.FILTER, "窗口标题匹配", None, self.regex, ed)
        self.c_regex.setToolTip("前台窗口标题符合这个正则表达式时也用本场景，适合浏览器里的视频网站等")
        card_badges(self.c_regex).set([("可选", "neutral"), ("正则表达式", "neutral")])
        el.addWidget(self.c_regex)

        self.h_mouse = header("鼠标")

        self.seg = SegmentedWidget(ed)
        for r in RATES:
            self.seg.addItem(str(r), rate_label(r))
        self.seg.currentItemChanged.connect(lambda k: self._edit("polling_rate", int(k)))
        self.c_rate = setting_card(FIF.SPEED_HIGH, "轮询率", None, self.seg, ed)
        self.b_rate = card_badges(self.c_rate)
        el.addWidget(self.c_rate)

        dp = QWidget(ed)
        dpl = QHBoxLayout(dp)
        dpl.setContentsMargins(0, 0, 0, 0)
        dpl.setSpacing(8)
        self.dpi_box = SpinBox(dp)
        self.dpi_box.setRange(core.DPI_MIN, core.DPI_MAX)
        self.dpi_box.setSingleStep(50)
        self.dpi_box.setKeyboardTracking(False)  # 输完再生效：不会边打字边往鼠标里写 1、16、160…
        self.dpi_box.setFixedWidth(150)
        self.dpi_sw = switch(dp, False, "修改", "不修改")
        self.dpi_sw.setFixedWidth(120)
        dpl.addWidget(self.dpi_box)
        dpl.addSpacing(12)
        dpl.addWidget(self.dpi_sw)
        self.dpi_box.valueChanged.connect(lambda _v: self._dpi_changed())
        self.dpi_sw.checkedChanged.connect(lambda _c: self._dpi_changed())
        self.c_dpi = setting_card(FIF.ZOOM, "DPI", None, dp, ed)
        self.c_dpi.setToolTip(DPI_TIP)
        self.b_dpi = card_badges(self.c_dpi)
        el.addWidget(self.c_dpi)

        sp = QWidget(ed)
        spl = QHBoxLayout(sp)
        spl.setContentsMargins(0, 0, 0, 0)
        spl.setSpacing(8)
        self.speed_lbl = BodyLabel("10", sp)
        self.speed_lbl.setFixedWidth(64)
        self.speed_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.speed = SettingSlider(Qt.Horizontal, sp)
        self.speed.setRange(1, 20)
        self.speed.setFixedWidth(180)
        self.speed_sw = switch(sp, False, "修改", "不修改")
        self.speed_sw.setFixedWidth(120)
        spl.addWidget(self.speed_lbl)
        spl.addWidget(self.speed)
        spl.addSpacing(12)
        spl.addWidget(self.speed_sw)
        self.speed.valueChanged.connect(self._speed_changed)
        self.speed_sw.checkedChanged.connect(lambda c: self._speed_changed())
        self.c_speed = setting_card(FIF.SPEED_MEDIUM, "指针速度", None, sp, ed)  # 放到最后的「Windows 指针」组
        self.b_speed = card_badges(self.c_speed)

        self.prec = ComboBox(ed)
        self.prec.addItems(PRECISION)
        self.prec.setFixedWidth(120)
        self.prec.currentIndexChanged.connect(
            lambda i: self._edit("enhance_pointer_precision", [None, True, False][i]))
        self.c_prec = setting_card(FIF.ALIGNMENT, "提高指针精确度", None, self.prec, ed)
        self.c_prec.setToolTip("即鼠标加速；FPS 一般建议关闭")
        self.b_prec = card_badges(self.c_prec)
        self.h_kb = header("键盘", "没插的键盘自动跳过")
        self.kb_prof = ComboBox(ed)
        self.kb_prof.setFixedWidth(200)
        self._kb_names = ["", "", "", ""]
        self._fill_kb_names()
        self.kb_prof.currentIndexChanged.connect(
            lambda i: self._edit("keyboard_profile", [None, 1, 2, 3, 4][i] if 0 <= i <= 4 else None))
        self.c_kb = setting_card(FIF.TILES, "八宝 60 HE", None, self.kb_prof, ed)
        self.b_kb = card_badges(self.c_kb)
        self._kb_dev: list = [("正在读取…", "neutral")]
        el.addWidget(self.c_kb)
        app.ctl.keyboard_info.connect(self._on_keyboard_info)
        self.rk_prof = ComboBox(ed)
        self.rk_prof.setFixedWidth(200)
        self._rk_names = [""] * 6
        self._fill_rk_names()
        self.rk_prof.currentIndexChanged.connect(
            lambda i: self._edit("rakka_profile", i if 1 <= i <= 6 else None))
        self.c_rk = setting_card(FIF.TILES, "Rakka 60 Atlas", None, self.rk_prof, ed)
        self.b_rk = card_badges(self.c_rk)
        self._rk_dev: list = [("正在读取…", "neutral")]
        el.addWidget(self.c_rk)
        app.ctl.rakka_info.connect(self._on_rakka_info)
        self.h_pad = header("手柄", "没开的手柄自动跳过 · 飞智空间站窗口开着时不切")
        self.pad_prof = ComboBox(ed)
        self.pad_prof.setFixedWidth(200)
        self._pad_names = [""] * 4
        self._fill_pad_names()
        self.pad_prof.currentIndexChanged.connect(
            lambda i: self._edit("pad_profile", i if 1 <= i <= len(self._pad_names) else None))
        self.c_pad = setting_card(FIF.GAME, "飞智手柄 · 板载配置", None, self.pad_prof, ed)
        self.b_pad = card_badges(self.c_pad)
        self._pad_dev: list = [("正在读取…", "neutral")]
        el.addWidget(self.c_pad)
        app.ctl.gamepad_info.connect(self._on_pad_info)
        self.h_ime = header("输入法", "切到窗口时切一次，之后手动换的不抢回")
        self.ime = ComboBox(ed)
        self.ime.addItems(["不修改", "中文", "英文", "美式键盘"])
        self.ime.setFixedWidth(120)
        self.ime.currentIndexChanged.connect(lambda i: self._edit("ime_mode", [None, "zh", "en", "us"][i]))
        self.c_ime = setting_card(FIF.LANGUAGE, "进入程序时切到", None, self.ime, ed)
        self.c_ime.setToolTip("中文 / 英文：微信输入法、微软拼音切中英文状态\n"
                              "美式键盘：切成 ENG 布局，打游戏时按键不会冒出候选框；离开场景换回原来的输入法")
        self.b_ime = card_badges(self.c_ime)
        el.addWidget(self.c_ime)
        self.h_audio = header("耳机与音频")

        self.noise = ComboBox(ed)
        self.noise.addItems(["不修改", "关闭", "通透", "主动降噪"])
        self.noise.setFixedWidth(120)
        self.noise.currentIndexChanged.connect(
            lambda i: self._edit("noise_mode", [None, "off", "transparency", "anc"][i]))
        self.c_noise = setting_card(FIF.HEADPHONE, "耳机降噪", None, self.noise, ed)
        self.c_noise.setToolTip("Arctis Nova Pro；耳机关机时自动跳过")
        self.b_noise = card_badges(self.c_noise)
        el.addWidget(self.c_noise)
        self.sonar_card = SonarCard(app.demo, ed)
        self.sonar_card.edited.connect(lambda v: self._edit("sonar_configs", v))
        self.sonar_card.auto_edited.connect(lambda v: self._edit("sonar_auto_match", True if v else None))
        self.sonar_card.configs_loaded.connect(lambda: self._fill_procs() if self.sel else None)
        self.sonar_card.configs_loaded.connect(self._wall_soon)
        app.ctl.headset_info.connect(lambda info: self.sonar_card.set_current(info.get("sonar")))
        self.icons_found.connect(lambda: self._fill_procs() if self.sel else None)
        el.addWidget(self.sonar_card)

        # 麦克风：平时都跟随全局，收成一行（徽章是摘要），点开再逐项改
        self.mic_h = header("麦克风")
        self.mic_body = QWidget(ed)
        mbl = QVBoxLayout(self.mic_body)
        mbl.setContentsMargins(0, 0, 0, 0)
        mbl.setSpacing(tk.GROUP_GAP)

        def mic_section(key: str, title: str) -> None:
            lbl = caption(title, self.mic_body)
            lbl.setContentsMargins(4, tk.S3 if key == "basic" else tk.S4, 0, tk.S1)
            mbl.addWidget(lbl)
        self.micc = MicControls(self.mic_body, mbl.addWidget, self._edit, lambda: self._loading, section=mic_section)
        self.mic_x = ExpandCard(FIF.MICROPHONE, "Shure MV7+", self.mic_body, ed)
        self._mic_dev: list = [("正在读取…", "neutral")]
        el.addWidget(self.mic_x)
        el.addWidget(self.mic_body)
        app.ctl.other_devices.connect(self._on_mic_info)
        mc = self.micc  # 旧名字保留给测试 / 其他代码用
        self.mic_gain, self.mic_gain_mode, self.mic_gain_lbl = mc.gain, mc.gain_mode, mc.gain_lbl
        self.mic_mix, self.mic_mix_sw, self.mic_mix_lbl = mc.mix, mc.mix_sw, mc.mix_lbl
        self.c_mic_gain, self.b_mic_gain, self.c_mic_mix, self.b_mic_mix = mc.c_gain, mc.b_gain, mc.c_mix, mc.b_mix
        self.mic_combos = mc.combos

        # 优先级最低：Windows 自己的指针设置，放在最后、收起来
        header("Windows 指针", "通常不用改")
        self.ptr_body = QWidget(ed)
        pbl = QVBoxLayout(self.ptr_body)
        pbl.setContentsMargins(0, 0, 0, 0)
        pbl.setSpacing(tk.GROUP_GAP)
        pbl.addWidget(self.c_speed)
        pbl.addWidget(self.c_prec)
        self.ptr_x = ExpandCard(FIF.MOVE, "指针速度与精确度", self.ptr_body, ed)
        el.addWidget(self.ptr_x)
        el.addWidget(self.ptr_body)
        el.addStretch()

        plain_rows(ed)

        self.recent_exe = ""
        app.ctl.foreground.connect(self._on_foreground)
        app.devices.changed.connect(self._wall_soon)  # 设备读数 / 产品图到了

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.sonar_card.load()  # 卡片在「全部设置」里、平时不显示：进场景页就读一次配置列表
        self._wall_soon()

    PANEL_W = 660           # 设计稿的宽度：默认窗口右边正好露出 6 根半竖条
    PANEL_MIN = 500

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_width()

    def _fit_width(self) -> None:
        room = self.width() - 46
        pitch = SceneStrips.W + SceneStrips.GAP
        # 右边总是露出半根，一看就知道还有；窄窗口先缩面板，最少留两根半
        w = max(self.PANEL_MIN, min(self.PANEL_W, room - int(2.5 * pitch)))
        n = max(0, (room - w - pitch // 2) // pitch)
        w = min(self.PANEL_W + pitch // 2, max(w, room - n * pitch - pitch // 2))
        all_strips = self.list.count() * pitch - SceneStrips.GAP
        if room - all_strips > w:  # 竖条全放得下：多出来的宽度给面板，右边不留空
            w = room - all_strips
        alone = False
        if not self.full.isHidden():  # 逐项设置比概况宽：窄窗口里放不下就占满整行，竖条先让位（点「返回」又出来）
            need = self.editor_scroll.widget().minimumSizeHint().width() + ScenePanel.PAD + 14
            alone = need > w and room - need < 1.5 * pitch
            w = self.width() - 40 if alone else max(w, need)
        self.strips.setVisible(not alone)
        self.left.setFixedWidth(w)

    # ---- 固定面板和竖条 ----
    def _wall_soon(self) -> None:
        """同一轮里改了好几处只重画一次。"""
        if hasattr(self, "_wall_timer"):
            self._wall_timer.start()

    def _fill_wall(self) -> None:
        if not hasattr(self, "sel") or not self.list.count() or self.sel >= self.list.count():
            return
        i, s, auto = self.sel, self.scene(self.sel), self._is_auto()
        name = self._row_name(i)
        was = getattr(self, "_wall_row", i)  # 选了右边的场景：内容从右边过来；左边的反过来
        turn, self._wall_row = (i > was) - (i < was), i
        self.full.set_name(name, turn)
        self.panel.set_scene({
            "name": name, "live": self.active_name is not None and name == self.active_name,
            "can_use": not auto, "match": bool(i) and not auto, "disabled": bool(i and not auto and s.get("disabled")),
            "apps": "没配上任何场景时用这一套，其他场景没设的也跟着它" if i == 0 else
                    ("自动识别没配上场景的游戏" if s.get("enabled", True) else "自动识别已关闭") if auto else
                    proc_summary(s.get("processes", []), s.get("title_regex", ""))}, self.wall_specs(), turn)

    def _named(self, names: list[str], n) -> str:
        """「4 Game」：配置号 + 名字；没名字时「配置 4」。"""
        nm = names[n - 1] if isinstance(n, int) and 1 <= n <= len(names) else ""
        return f"{n} {nm}" if nm else f"配置 {n}"

    def wall_specs(self) -> list[dict]:
        """面板上的格子：只放这台电脑上有的设备。没单独设置的显示默认场景的值，变淡。"""
        s, d, base = self.scene(self.sel), self.raw["default"], self.sel == 0
        shown = getattr(self.app, "device_shown", lambda _k: True)
        dev = {x["key"].split(":")[0]: x for x in self.app.devices.specs()}
        am = self.app.devices.active_mouse()
        mouse = next((x for x in self.app.devices.specs() if am is not None and x["key"] == f"mouse:{am.key}"), dev.get("mouse"))
        out = []

        def cell(key, field, label, title, art=None, glyph=None, fmt=str, options=(), more="", follow=True) -> None:
            own = field in s
            v = s.get(field, d.get(field))
            out.append({"key": key, "field": field, "label": label, "title": title, "art": art, "glyph": glyph,
                        "own": own, "inherits": not base, "value": fmt(v) if v is not None else "不修改", "options": list(options),
                        "current": s.get(field) if own else None, "more": more,
                        "follow": ("" if not follow else "改成不修改" if base else "改成跟随默认"),
                        "idle": "不修改" if base or v is None else "正在跟随默认"})

        rates = self.app.rate_choices() if hasattr(self.app, "rate_choices") else RATES
        rates = sorted(set(rates) | ({s["polling_rate"]} if s.get("polling_rate") else set()))
        cell("mouse", "polling_rate", mouse["short"] if mouse else "鼠标", "鼠标轮询率", ("mouse", mouse["stem"]) if mouse else ("mouse", "mouse"),
             fmt=lambda v: f"{v} Hz", options=[(str(r), r) for r in rates], follow=not base)
        if shown("headset"):
            cell("headset", "noise_mode", "Arctis", "耳机降噪", ("headset", "headset"), fmt=lambda v: NOISE_NAMES.get(v, str(v)),
                 options=[(t, k) for k, t in NOISE_NAMES.items()])
        if shown("flydigi"):
            cell("pad", "pad_profile", dev["gamepad"]["short"] if "gamepad" in dev else "手柄", "手柄板载配置", ("gamepad", "gamepad"),
                 fmt=lambda v: self._named(self._pad_names, v),
                 options=[(self._named(self._pad_names, n + 1), n + 1) for n in range(len(self._pad_names))])
        mic_own = [k for k in core.MIC_KEYS if k in s]
        if "mic" in dev or mic_own:
            bits = mic_setting_bits(s) if mic_own else mic_setting_bits(d)
            text = (bits[0].removeprefix("增益 ") if bits else "不修改") + (f" 等 {len(bits)} 项" if len(bits) > 1 else "")
            out.append({"key": "mic", "field": "", "label": "MV7+", "title": "麦克风：" + ("、".join(bits) if bits else "不修改"),
                        "art": ("mic", "mic"), "glyph": None, "own": bool(mic_own), "inherits": not base, "value": text, "options": [], "current": None,
                        "more": "逐项设置", "follow": "" if base else "改成跟随全局", "idle": "" if base else "正在跟随全局"})
        if shown("keyboard"):
            cell("kb", "keyboard_profile", "八宝 60 HE", "八宝 60 HE 板载配置", ("keyboard", "keyboard"),
                 fmt=lambda v: self._named(self._kb_names, v), options=[(self._named(self._kb_names, n), n) for n in range(1, 5)])
        if shown("rakka"):
            cell("rk", "rakka_profile", "Rakka 60", "Rakka 60 Atlas 板载配置", ("keyboard", "rakka"),
                 fmt=lambda v: self._named(self._rk_names, v), options=[(self._named(self._rk_names, n), n) for n in range(1, 7)])
        ime = s.get("ime_mode", d.get("ime_mode"))
        cell("ime", "ime_mode", "输入法", "切到这个场景的程序时，输入法换成", glyph={"zh": "中", "en": "英", "us": "A"}.get(ime, FIF.LANGUAGE),
             fmt=lambda v: IME_NAMES.get(v, str(v)), options=[(t, k) for k, t in IME_NAMES.items()])
        sk = ("sonar_auto_match", "sonar_configs", "sonar_by_process")
        if self.sonar_card.configs or any(k in s or k in d for k in sk):
            own = any(k in s for k in sk)
            src = s if own else d
            text = ("自动匹配" if src.get("sonar_auto_match") else f"{len(src['sonar_configs'])} 个通道" if src.get("sonar_configs")
                    else "按程序" if src.get("sonar_by_process") else "不修改")
            out.append({"key": "sonar", "field": "sonar_auto_match", "label": "Sonar", "title": "Sonar 音频配置", "art": None,
                        "glyph": FIF.MUSIC, "own": own, "inherits": not base, "value": text, "options": [("游戏通道按游戏自动匹配", True)],
                        "current": True if s.get("sonar_auto_match") else None, "more": "选择配置",
                        "follow": "改成不修改" if base else "改成跟随默认", "idle": "不修改" if base or text == "不修改" else "正在跟随默认"})
        return out

    def _quick_edit(self, key: str, value) -> None:
        """面板里点了一个选项（None = 跟随默认）。走原来的保存流程：自动保存、能撤销。"""
        s = self.scene(self.sel)
        if value is None and key in ("mic", "sonar"):
            for k in (core.MIC_KEYS if key == "mic" else ("sonar_auto_match", "sonar_configs", "sonar_by_process")):
                s.pop(k, None)
            self._update_item()
            self.changed.emit()
        else:
            spec = next((x for x in self.wall_specs() if x["key"] == key), None)
            if spec is None or (value is not None and spec["own"] and s.get(spec["field"]) == value):
                return
            self._edit(spec["field"], value)
        self.load(self.sel)  # 「全部设置」里的控件跟着变

    def show_brief(self) -> None:
        shot = FadeOver.take(self.left) if self.full.isVisible() else None
        self.full.hide()
        self.panel.show()
        self._fit_width()
        self._wall_soon()
        if shot is not None:
            FadeOver(self.left, shot, plate=tk.color("wall_panel"), keep=78)

    def show_all(self, part: str = "") -> None:
        """打开「全部设置」，滚到 part 那一块。"""
        shot = FadeOver.take(self.left) if self.panel.isVisible() else None
        self.panel.hide()
        self.full.show()
        self._fit_width()
        if part == "mic" and not self.mic_x.expanded:
            self.mic_x.toggle()
        target = {"match": self.h_match, "mic": self.mic_h, "sonar": self.sonar_card}.get(part)

        def go() -> None:
            bar = self.editor_scroll.verticalScrollBar()
            bar.setValue(0 if target is None else target.mapTo(self.editor_scroll.widget(), QPoint(0, 0)).y())
        QTimer.singleShot(0, go)
        if shot is not None and hasattr(self.app, "reveal_page"):  # 概况淡掉，设置行依次飞入；名字在原位不动
            self.app.reveal_page(self, parts=(self.editor_scroll.viewport(), self.editor_scroll.widget().layout()))
            FadeOver(self.left, shot, quick=True)

    def _mini_fields(self) -> list[str]:
        shown = getattr(self.app, "device_shown", lambda _k: True)
        need = {"noise_mode": "headset", "pad_profile": "flydigi", "keyboard_profile": "keyboard", "rakka_profile": "rakka"}
        return [k for k, _i in SceneStrips.MINI if k not in need or shown(need[k])]

    def _mini_text(self, key: str, v) -> str:
        if key == "noise_mode":
            return {"anc": "降噪"}.get(v, NOISE_NAMES.get(v, str(v)))
        if key == "ime_mode":
            return {"us": "美式"}.get(v, IME_NAMES.get(v, str(v)))
        names = {"pad_profile": self._pad_names, "keyboard_profile": self._kb_names, "rakka_profile": self._rk_names}[key]
        return self._named(names, v).replace("配置 ", "")

    def _strip_menu(self, row: int, at: QPoint) -> None:
        menu = TrayMenu("", self)
        name = self._row_name(row)
        if row != self.auto_row():
            a = menu.add(FIF.PLAY, "切到这个场景", lambda: self.app._pin(name))
            a.setEnabled(name != self.active_name)
        if self._row_movable(row):
            off = self.scene(row).get("disabled")
            menu.add(FIF.COPY, "复制", lambda: self.copy_scene(row))
            menu.add(FIF.PLAY if off else FIF.PAUSE, "启用" if off else "停用", lambda: self.set_scene_value(row, "disabled", None if off else True))
            menu.addSeparator()
            for text, icon, to in (("往前移", FIF.UP, row - 1), ("往后移", FIF.DOWN, row + 1)):
                menu.add(icon, text, lambda _c=False, to=to: self.reorder_scene(row, to)).setEnabled(self._row_movable(to))
            menu.addSeparator()
            menu.add(FIF.DELETE, "删除", lambda: self.remove_scene(row))
        menu.exec(at)

    # ---- 数据 ----
    @property
    def raw(self) -> dict:
        return self.app.raw

    def scene(self, i: int) -> dict:
        if i == self.auto_row():
            return self.raw.setdefault("auto_game", {})
        return self.raw["default"] if i == 0 else self.raw.setdefault("scene", [])[i - 1]

    def auto_row(self) -> int:
        """「游戏（自动识别）」在列表里的位置：固定在最后。"""
        return len(self.raw.get("scene", [])) + 1

    def _is_auto(self) -> bool:
        return self.sel == self.auto_row()

    def _auto_toggled(self, on: bool) -> None:
        if self._loading:
            return
        ag = self.raw.setdefault("auto_game", {})
        if on:
            ag.pop("enabled", None)
        else:
            ag["enabled"] = False
        self._update_item()
        self._update_badges()
        self.changed.emit()

    def _fill_auto_tip(self) -> None:
        ag = self.raw.get("auto_game") or {}
        ex = ag.get("exclude") or []
        self.auto_excl.setText("不是游戏：" + "、".join(e.removesuffix(".exe") for e in ex) if ex else
                               "认错了：最近切换 › 加到场景 › 不是游戏")
        self.auto_unexcl.setVisible(bool(ex))
        self.auto_sw.setChecked(ag.get("enabled", True))

    def _unexclude_menu(self) -> None:
        ag = self.raw.setdefault("auto_game", {})
        menu = TrayMenu("", self)
        for e in list(ag.get("exclude") or []):
            menu.add(None, f"{e.removesuffix('.exe')} 又算游戏了", lambda checked=False, e=e: self.unexclude(e))
        menu.exec(self.auto_unexcl.mapToGlobal(QPoint(0, self.auto_unexcl.height() + 2)))

    def unexclude(self, exe: str) -> None:
        ag = self.raw.setdefault("auto_game", {})
        ag["exclude"] = [e for e in ag.get("exclude") or [] if e != exe]
        if not ag["exclude"]:
            ag.pop("exclude")
        self._fill_auto_tip()
        self.changed.emit()

    def refresh(self, keep: int | None = None) -> None:
        self._loading = True
        self.list.clear()
        d = self.raw["default"]
        items = [("默认", d)] + [(s.get("name", ""), s) for s in self.raw.get("scene", [])] \
            + [(core.AUTO_GAME_NAME, self.raw.get("auto_game") or {})]
        for i, (name, s) in enumerate(items):
            it = QListWidgetItem()
            self._fill_item(it, i, name, s)
            self.list.addItem(it)
        self._loading = False
        self.list.setCurrentRow(self.sel if keep is None else keep)
        self.load(self.list.currentRow())
        self._fit_width()

    def _update_item(self) -> None:
        s = self.scene(self.sel)
        name = self._row_name(self.sel)
        it = self.list.item(self.sel)
        if it:
            self._fill_item(it, self.sel, name, s)

    def _row_name(self, i: int) -> str:
        return "默认" if i == 0 else core.AUTO_GAME_NAME if i == self.auto_row() else self.scene(i).get("name", "")

    def _fill_item(self, it: QListWidgetItem, i: int, name: str, s: dict) -> None:
        auto = i == self.auto_row()
        eff = s if i == 0 else {**self.raw["default"], **{k: v for k, v in s.items() if k not in core.AUTO_GAME_META}}
        r = eff.get("polling_rate")
        procs = "都不匹配时使用" if i == 0 else (("没配上场景的游戏" if s.get("enabled", True) else "已关闭") if auto
                                          else proc_summary(s.get("processes", []), s.get("title_regex", "")))
        disabled = bool(i and not auto and s.get("disabled"))
        tags = scene_tags(eff, self._kb_names, self._rk_names)
        it.setText("")
        active = self.active_name is not None and name == self.active_name
        it.setData(Qt.AccessibleTextRole, f"{name}{'，正在用' if active else '，已停用' if disabled else ''}，{procs}，"
                   + "、".join(tags))
        it.setToolTip("\n".join([name, procs] + tags))
        it.setData(self.list_delegate.ROLE, {
            "name": name, "procs": procs, "tags": tags, "selected": i == self.sel,
            "active": active, "disabled": disabled, "rate": r, "own": {k: v for k, v in s.items() if k in core.SETTING_KEYS},
            "exes": [] if i == 0 or auto else s.get("processes", []),
            "glyph": FIF.HOME if i == 0 else FIF.GAME if auto else scene_glyph(s.get("processes", []))})
        self._wall_soon()

    def set_scene_value(self, i: int, key: str, value) -> None:
        """别的页面（键盘详情「用于…」）改某个场景的一项：value 为 None = 去掉（跟随默认 / 不修改）。自动保存、能撤销。"""
        s = self.scene(i)
        if value is None:
            s.pop(key, None)
        else:
            s[key] = value
        self.refresh(self.sel)
        self.changed.emit()

    active_name: str | None = None  # 正在用的场景名（暂停时 None）

    def set_active(self, name: str | None) -> None:
        """列表里标出正在用的场景。"""
        if name == self.active_name:
            return
        self.active_name = name
        for i in range(self.list.count()):
            self._fill_item(self.list.item(i), i, self._row_name(i), self.scene(i))

    def _restyle_icons(self) -> None:
        """场景图标是按当时的主题画好的位图；切换浅色 / 深色后重画，否则占位图标颜色不对、显得发暗。"""
        for i in range(self.list.count()):
            s = self.scene(i)
            self._fill_item(self.list.item(i), i, self._row_name(i), s)

    def _on_row(self, row: int) -> None:
        if not self._loading and row >= 0:
            # 「全部设置」里换场景：行的位置都一样，旧的淡成新的——没变的行看着不动，只有变了的值在换
            if hasattr(self.app, "stop_reveal"):
                self.app.stop_reveal()  # 刚打开、还在飞入就换场景：飞的是上一个场景的截图，直接结束
            shot = FadeOver.take(self.editor_scroll, tk.color("full_panel")) if row != self.sel and self.full.isVisible() else None
            self.load(row)
            if shot is not None:
                FadeOver(self.editor_scroll, shot)

    def load(self, i: int) -> None:
        if i < 0:
            return
        self.sel = i
        s = self.scene(i)
        eff = {**self.raw["default"], **s}
        self._loading = True
        self._set_inherit("不修改" if i == 0 else "跟随默认")
        auto = i == self.auto_row()
        self.c_name.setVisible(i != 0 and not auto)
        self.name.setText(s.get("name", ""))
        self.name.setCursorPosition(0)  # 名字比输入框长时从头显示
        self.enable_sw.setChecked(not s.get("disabled"))
        rate = str(int(eff.get("polling_rate", 1000)))
        if rate != self.seg.currentRouteKey():
            self.seg.setCurrentItem(rate)
            self.seg.slideAni.stop()  # 换场景不滑：入场动画会把滑到一半的画面拍下来，看着像设错了
            self.seg.slideAni.setValue(1.0)
        self.dpi_sw.setChecked("dpi" in s)
        self.dpi_box.setValue(int(eff.get("dpi", 800)))
        self.dpi_box.setEnabled(self.dpi_sw.isChecked())
        self.speed_sw.setChecked("mouse_speed" in s)
        self.speed.setValue(int(eff.get("mouse_speed", 10)))
        self.speed_lbl.setText(str(self.speed.value()))
        mute_slider(self.speed, self.speed_lbl, self.speed_sw.isChecked())
        self.sonar_card.set_value(s.get("sonar_configs"))
        self.sonar_card.set_auto(s.get("sonar_auto_match", False))
        nm = s.get("noise_mode")
        self.noise.setCurrentIndex([None, "off", "transparency", "anc"].index(nm) if nm in NOISE_NAMES else 0)
        im = s.get("ime_mode")
        self.ime.setCurrentIndex([None, "zh", "en", "us"].index(im) if im in IME_NAMES else 0)
        kp = s.get("keyboard_profile")
        self.kb_prof.setCurrentIndex(kp if kp in (1, 2, 3, 4) else 0)
        rp = s.get("rakka_profile")
        self.rk_prof.setCurrentIndex(rp if rp in range(1, 7) else 0)
        pp = s.get("pad_profile")
        if isinstance(pp, int) and pp > len(self._pad_names):  # 场景里设的号比读到的配置多：先补上占位，别把设置藏起来
            self._pad_names += [""] * (pp - len(self._pad_names))
            self._fill_pad_names()
        self.pad_prof.setCurrentIndex(pp if isinstance(pp, int) and 1 <= pp <= len(self._pad_names) else 0)
        self.micc.set_inherit_label("不修改" if i == 0 else "跟随全局")
        self.micc.load(s, eff)
        self.mic_h.setText(head_text("麦克风 · 全局设置", "所有场景都用，可按场景覆盖")
                           if i == 0 else head_text("麦克风", "没单独改的项跟随全局；没插时自动跳过"))
        p = s.get("enhance_pointer_precision")
        self.prec.setCurrentIndex(0 if p is None else (1 if p else 2))
        self._fill_procs()
        self.regex.setText(s.get("title_regex", ""))
        self.match.setVisible(i != 0 and not auto)
        self.h_match.setVisible(i != 0 and not auto)
        self.c_regex.setVisible(i != 0 and not auto)
        self.default_tip.setVisible(i == 0)
        self.auto_tip.setVisible(auto)
        if auto:
            self._fill_auto_tip()
        self._loading = False
        self.refresh_devices()
        self._update_badges()
        self._restyle_icons()  # 选中项名称加粗

    def refresh_devices(self) -> None:
        """只给这台电脑上有的设备留设置卡（`MainWindow.device_shown`）；轮询率只列见过的鼠标能设到的档。
        场景里已经设了的值照常显示，免得设置被藏起来。"""
        shown = getattr(self.app, "device_shown", lambda _k: True)
        kb, rk = shown("keyboard"), shown("rakka")
        self.c_kb.setVisible(kb)
        self.c_rk.setVisible(rk)
        self.h_kb.setVisible(kb or rk)
        pad = shown("flydigi")
        self.c_pad.setVisible(pad)
        self.h_pad.setVisible(pad)
        self.c_noise.setVisible(shown("headset"))
        choices = self.app.rate_choices() if hasattr(self.app, "rate_choices") else RATES
        cur = self.seg.currentItem()
        for key, item in self.seg.items.items():
            item.setVisible(int(key) in choices or item is cur)

    def _edit(self, key: str, value) -> None:
        if self._loading:
            return
        s = self.scene(self.sel)
        if key == "name":
            if self.sel == 0 or not value:
                return
            s["name"] = value
        elif value is None or value == "":
            s.pop(key, None)
        else:
            s[key] = value
        if self.sel == 0 and key == "polling_rate":
            self.refresh(0)      # 其他场景可能继承默认轮询率
        else:
            self._update_item()
        self._update_badges()
        self.changed.emit()

    def _fill_kb_names(self) -> None:
        """下拉框里显示键盘里的配置名；没读到时显示「配置 n」。不改变当前选择。"""
        i = self.kb_prof.currentIndex()
        self.kb_prof.blockSignals(True)
        self.kb_prof.clear()
        self.kb_prof.addItems([self._inherit] + [f"配置 {n + 1}" + (f" · {name}" if name else "")
                                           for n, name in enumerate(self._kb_names)])
        self.kb_prof.setCurrentIndex(max(0, i))
        self.kb_prof.blockSignals(False)

    def _fill_rk_names(self) -> None:
        i = self.rk_prof.currentIndex()
        self.rk_prof.blockSignals(True)
        self.rk_prof.clear()
        self.rk_prof.addItems([self._inherit] + [f"配置 {n + 1}" + (f" · {name}" if name else "")
                                           for n, name in enumerate(self._rk_names)])
        self.rk_prof.setCurrentIndex(max(0, i))
        self.rk_prof.blockSignals(False)

    def _fill_pad_names(self) -> None:
        i = self.pad_prof.currentIndex()
        self.pad_prof.blockSignals(True)
        self.pad_prof.clear()
        self.pad_prof.addItems([self._inherit] + [f"配置 {n + 1}" + (f" · {name}" if name else "")
                                            for n, name in enumerate(self._pad_names)])
        self.pad_prof.setCurrentIndex(max(0, min(i, len(self._pad_names))))
        self.pad_prof.blockSignals(False)

    def _on_pad_info(self, info: dict) -> None:
        if "error" in info:
            return
        pads = [p for p in info.get("pads") or [] if p.get("brand_key") == "flydigi"]
        d = pads[0] if pads else None
        if d is None:
            self._pad_dev = [("未连接", "warn", "场景里设置了也会自动跳过", True)]
        elif d.get("fd_state") in FD_STATE_BADGE:
            self._pad_dev = [FD_STATE_BADGE[d["fd_state"]]]
        elif d.get("online") is False:
            self._pad_dev = [("手柄没开", "warn", "开机后自动补上", True)]
        else:
            self._pad_dev = [("已连接", "ok", "", True)]
            n, nm = pad_profile(d)
            if n:
                self._pad_dev.append((f"现在 配置 {n}" + (f" {nm}" if nm else ""), "neutral"))
        cfgs = (d or {}).get("fd", {}).get("configs") or []
        if cfgs:
            names = [""] * (max(c.get("id", 0) for c in cfgs) + 1)
            for c in cfgs:
                if 0 <= c.get("id", -1) < 8:
                    names[c["id"]] = c.get("title") or ""
            names = names[:8]
            sel = self.scene(self.sel).get("pad_profile") if hasattr(self, "sel") else None
            if isinstance(sel, int) and sel > len(names):
                names += [""] * (sel - len(names))
            if names != self._pad_names:
                self._pad_names = names
                self._fill_pad_names()
                self._restyle_icons()
                self._update_badges()
        self._update_badges()

    def _on_rakka_info(self, info: dict) -> None:
        self._rk_dev = self._kb_state(info)
        self._update_badges()
        names = info.get("names")
        if names and list(names) != self._rk_names:
            self._rk_names = (list(names) + [""] * 6)[:6]
            self._fill_rk_names()
            self._restyle_icons()
            self._update_badges()

    @staticmethod
    def _kb_state(info: dict) -> list:
        if "error" in info:
            return [("未连接", "warn", "场景里设置了也会自动跳过：" + str(info["error"]), True)]
        cur = info.get("current")
        names = info.get("names") or []
        out = [("已连接", "ok", "", True)]
        if isinstance(cur, int):
            name = names[cur] if cur < len(names) and names[cur] else ""
            out.append((f"现在 配置 {cur + 1}" + (f" {name}" if name else ""), "neutral"))
        return out

    def _set_inherit(self, text: str) -> None:
        """控件第一项的叫法：默认场景「不修改」；其他场景「跟随默认」（没单独设置就用默认场景的值）。"""
        self._inherit = text
        for cb in (self.noise, self.ime, self.prec, self.kb_prof, self.rk_prof, self.pad_prof):
            cb.setItemText(0, text)
        self.speed_sw.setOffText(text)
        self.dpi_sw.setOffText(text)
        self.sonar_card.set_inherit_label(text)

    def _origin(self, key: str, fmt) -> tuple | None:
        """来源徽章（和右边控件互补，不重复）：
        本场景设置的 → 不放徽章（2026-12-02 用户说每张卡都标「本场景」没必要；右边控件已经显示了值）；
        默认场景里的麦克风项仍标「全局设置」；跟随默认 →「默认 · 值」（麦克风「全局 · 值」），默认也没设 →「不修改」；
        默认场景里没设置的不放徽章：右边控件已经写着「不修改」。"""
        s = self.scene(self.sel)
        mic = key in core.MIC_KEYS
        if key in s:
            if self.sel == 0 and mic:
                return ("全局设置", "accent", "所有场景都用这个值，单个场景可以单独覆盖")
            return None
        if self.sel == 0:
            return None
        d = self.raw["default"]
        if key in d:
            if mic:
                return (f"全局 · {fmt(d[key])}", "neutral", "全局麦克风设置（设备页 Shure MV7+ 里设的），这里没单独改")
            return (f"默认 · {fmt(d[key])}", "neutral", "「默认」场景里设置的值，这里没单独改")
        return ("不修改", "neutral", ("全局" if mic else "「默认」场景") + "也没设置这一项：保持你启动程序时的设置")

    def _mic_summary(self) -> list:
        """收起时麦克风那一行的徽章：单独改了几项 / 跟随全局 + 连接状态，再列出具体值。"""
        s, d = self.scene(self.sel), self.raw["default"]
        own = {k: v for k, v in s.items() if k in core.MIC_KEYS}
        glob = {k: v for k, v in d.items() if k in core.MIC_KEYS}
        n = mic_rows_set(own)
        if self.sel == 0:
            head = ((f"全局设置 · {n} 项", "accent", "所有场景都用；单个场景可以单独覆盖") if n else
                    ("不修改", "neutral", "全局没有设置麦克风：Presto 不改麦克风"))
            bits = mic_setting_bits(own)
        elif n:
            head, bits = (f"单独改了 {n} 项", "accent", "其余跟随全局"), mic_setting_bits(own)
        elif glob:
            head, bits = ("跟随全局", "neutral", "设备页 Shure MV7+ 里的全局设置"), mic_setting_bits(glob)
        else:
            head, bits = ("不修改", "neutral", "全局和本场景都没有设置麦克风：Presto 不改麦克风"), []
        return [head, *self._mic_dev, *[(b, "neutral") for b in bits]]

    def _pointer_summary(self) -> list:
        s, d = self.scene(self.sel), self.raw["default"]
        out = []
        for key, label, fmt in (("mouse_speed", "速度", str),
                                ("enhance_pointer_precision", "精确度", lambda v: "开" if v else "关")):
            if key in s:
                out.append((f"{label} {fmt(s[key])}", "accent"))
            elif self.sel and key in d:
                out.append((f"默认 · {label} {fmt(d[key])}", "neutral", "「默认」场景里设置的值，这里没单独改"))
        return out or [("不修改", "neutral", "保持你自己的 Windows 设置（推荐）")]

    def _on_mic_info(self, info: dict) -> None:
        if "groups" not in info:
            return
        st = next((g.get("details") or {"error": "还没读取"} for g in info["groups"]
                   if g.get("driver") == "shure_mv7"), None)
        if st is None:
            self._mic_dev = [("未插", "warn", "场景里设置了也会自动跳过", True)]
        elif "error" in st:
            self._mic_dev = [("读取失败", "bad", str(st["error"]), True)]
        else:
            self._mic_dev = [("已连接", "ok", "", True)]
        self._update_badges()

    def _update_badges(self) -> None:
        if not hasattr(self, "b_noise"):
            return
        kb_name = lambda names: (lambda n: f"配置 {n}" + (f" {names[n - 1]}" if 1 <= n <= len(names) and names[n - 1] else ""))
        eff = {**self.raw["default"], **self.scene(self.sel)}
        rate = eff.get("polling_rate")
        self.b_rate.set([self._origin("polling_rate", lambda v: f"{v} Hz"),
                         ("需要 8K 接收器", "warn") if rate == 8000 else None])
        self.b_dpi.set([self._origin("dpi", lambda v: f"{v} DPI"), ("只改当前档", "neutral", DPI_TIP)])
        self.b_speed.set([self._origin("mouse_speed", str), ("Windows 默认 10", "neutral")])
        self.b_prec.set([self._origin("enhance_pointer_precision", lambda v: "开" if v else "关")])
        self.b_kb.set([self._origin("keyboard_profile", kb_name(self._kb_names))] + list(self._kb_dev))
        self.b_rk.set([self._origin("rakka_profile", kb_name(self._rk_names))] + list(self._rk_dev))
        self.b_pad.set([self._origin("pad_profile", kb_name(self._pad_names))] + list(self._pad_dev))
        self.b_noise.set([self._origin("noise_mode", lambda v: NOISE_NAMES.get(v, v))])
        self.b_ime.set([self._origin("ime_mode", lambda v: IME_NAMES.get(v, v))])
        self.micc.update_badges(self._origin, eff)
        if hasattr(self, "ptr_x"):
            self.mic_x.badges.set(self._mic_summary())
            self.ptr_x.badges.set(self._pointer_summary())
        sc, d = self.scene(self.sel), self.raw["default"]
        sk = ("sonar_configs", "sonar_auto_match", "sonar_by_process")
        if any(k in sc for k in sk):
            so = None  # 本场景设置了：不标（同 _origin）
        elif self.sel and any(k in d for k in sk):
            so = ("默认 · 自动匹配游戏" if d.get("sonar_auto_match") else
                  f"默认 · {len(d.get('sonar_configs') or {})} 个通道", "neutral", "「默认」场景里设置的 Sonar 配置，这里没单独改")
        elif self.sel:
            so = ("不修改", "neutral", "「默认」场景也没设置：保持你启动程序时 Sonar 里的选择")
        else:
            so = None  # 默认场景没设置：下拉框已经写着「不修改」
        self.sonar_card.set_origin(so)

    def _on_keyboard_info(self, info: dict) -> None:
        self._kb_dev = self._kb_state(info)
        self._update_badges()
        names = info.get("names")
        if names and list(names) != self._kb_names:
            self._kb_names = list(names)
            self._fill_kb_names()
            self._restyle_icons()
            self._update_badges()

    def _dpi_changed(self) -> None:
        on = self.dpi_sw.isChecked()
        self.dpi_box.setEnabled(on)
        self._edit("dpi", self.dpi_box.value() if on else None)

    def _speed_changed(self) -> None:
        self.speed_lbl.setText(str(self.speed.value()))
        mute_slider(self.speed, self.speed_lbl, self.speed_sw.isChecked())
        self._edit("mouse_speed", self.speed.value() if self.speed_sw.isChecked() else None)

    # ---- 场景增删 ----
    def new_menu(self) -> "TrayMenu":
        """「新建」下拉菜单（每次点开现建：最近没配上场景的程序随时在变）。"""
        menu = TrayMenu("", self)
        menu.add(FIF.ADD, "空白场景", self.add_scene)
        menu.add(FIF.SEARCH, "从正在运行的程序新建…", self.new_from_running)
        menu.add(FIF.GAME, "从游戏库新建…", self.new_from_library)
        recent = [e for e in self.app.unmatched if not self.scene_of(e)]
        if recent:
            menu.addSeparator()
            head = menu.add(None, "最近没配上场景的程序")
            head.setEnabled(False)
            for e in recent:
                title = self.app.ctl.titles.get(e, "")
                name = scene_name_for(e, title)
                a = QAction(f"新建「{name}」" + (f"（{e}）" if name.lower() != e[:-4] else ""), menu)
                ic = APP_ICONS.icon(e) if APP_ICONS else None
                if ic is not None:
                    a.setIcon(ic)
                a.triggered.connect(lambda checked=False, e=e: self.app.assign_exe(e, None))
                menu.addAction(a)
        return menu

    def scene_of(self, exe: str) -> int:
        """exe 在第几个场景的匹配程序里（1 起）；不在任何场景里返回 0。"""
        e = norm_proc(exe)
        for i, sc in enumerate(self.raw.get("scene", []), 1):
            if e in sc.get("processes", []):
                return i
        return 0

    def create_for(self, exes: list[str], title: str = "", name: str = "",
                   select: bool = True) -> tuple[int, bool, str]:
        """给程序新建场景：名字取窗口标题 / 游戏名，匹配程序填好，其他设置先跟随默认。
        Sonar 里有和这个游戏同名的配置、默认场景又没开自动匹配时，顺手打开「游戏通道按游戏自动匹配」。
        返回 (场景序号, 是否新建, 自动匹配到的 Sonar 配置名)；程序已经在某个场景里就不新建，返回那个场景。"""
        procs = list(dict.fromkeys(p for p in (norm_proc(x) for x in exes) if p))
        if not procs:
            return -1, False, ""
        have = self.scene_of(procs[0])
        if have:
            if select:
                self.refresh(have)
            return have, False, ""
        scenes = self.raw.setdefault("scene", [])
        taken = {"默认"} | {s.get("name", "") for s in scenes}
        base = name.strip() or scene_name_for(procs[0], title)
        name, n = base, 2
        while name in taken:
            name, n = f"{base} {n}", n + 1
        sc = {"name": name, "processes": procs}
        sonar_name = ""
        if self.sonar_card.configs and not self.raw["default"].get("sonar_auto_match"):
            cid = core.match_sonar_config(self.sonar_card.configs, title, procs[0])
            if cid:
                sc["sonar_auto_match"] = True
                sonar_name = next((c["name"] for c in self.sonar_card.configs if c["id"] == cid), "")
        scenes.append(sc)
        if select:
            self.refresh(len(scenes))
        self.changed.emit()
        return len(scenes), True, sonar_name

    def scene_name_of(self, exe: str) -> str:
        i = self.scene_of(exe)
        return self.scene(i).get("name", "") if i else ""

    def new_from_library(self) -> None:
        """从 Windows 游戏记录里勾几个游戏，一个建一个场景。"""
        if self.app.ctl.demo or not IS_WIN:
            games = [dict(g) for g in DEMO_LIBRARY]
        else:
            import game_detect
            try:
                games = game_detect.library()
                if APP_ICONS:  # 没在运行的游戏也取得到图标
                    APP_ICONS.remember({g["exe"]: g["path"] for g in games})
            except Exception as e:  # noqa: BLE001
                log.warning("读游戏库失败: %s", e)
                games = []
        dlg = GameLibraryDialog(games, self.scene_name_of, self.window())
        if dlg.exec():
            self.app.create_scenes_for_games(dlg.selected())

    def add_to(self, index: int, exe: str) -> None:
        """把程序加到第 index 个场景（1 起）的匹配程序里，并打开那个场景。"""
        if not 1 <= index <= len(self.raw.get("scene", [])):
            return
        procs = self.scene(index).setdefault("processes", [])
        e = norm_proc(exe)
        if e and e not in procs:
            procs.append(e)
        self.refresh(index)
        self.changed.emit()

    def new_from_running(self) -> None:
        procs = running_processes()
        titles = window_titles()
        if APP_ICONS:
            APP_ICONS.remember(procs)
        existing = {p for sc in self.raw.get("scene", []) for p in sc.get("processes", [])}
        dlg = PickProcessDialog(procs, existing, self.window(), titles=titles, new_scene=True)
        if dlg.exec():
            picked = dlg.selected()
            if picked:
                self.app.assign_exe(picked[0], None, picked[1:], titles.get(picked[0], ""))

    def add_scene(self) -> None:
        scenes = self.raw.setdefault("scene", [])
        scenes.append({"name": f"新场景 {len(scenes) + 1}", "processes": [], "polling_rate": 1000})
        self.refresh(len(scenes))
        self.changed.emit()
        self.show_all()  # 空白场景先起名、加程序
        self.name.setFocus()
        self.name.selectAll()

    def del_scene(self) -> None:
        if self.sel == 0 or self._is_auto():
            InfoBar.info("提示", "默认场景不能删除", duration=2000, parent=self.window(),
                         position=InfoBarPosition.TOP_RIGHT)
            return
        name = self.scene(self.sel).get("name")
        box = MessageBox("删除场景", f"确定删除「{name}」吗？", self.window())
        box.yesButton.setText("删除")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        del self.raw["scene"][self.sel - 1]
        self.refresh(min(self.sel, len(self.raw["scene"])))
        self.changed.emit()

    def _row_movable(self, row: int) -> bool:
        """能拖动排序 / 删除的行：自己建的场景（「默认」和「游戏（自动识别）」不行）。"""
        return 1 <= row <= len(self.raw.get("scene", []))

    def remove_scene(self, row: int) -> None:
        """左滑点「删除」/ 按 Delete：不弹确认框，删错了点「撤销」。"""
        if not self._row_movable(row):
            return
        del self.raw["scene"][row - 1]
        keep = self.sel if self.sel < row else max(0, self.sel - 1) if self.sel > row else min(row, len(self.raw["scene"]))
        self.refresh(keep)
        self.changed.emit()

    def reorder_scene(self, a: int, b: int) -> None:
        scenes = self.raw.get("scene", [])
        if not (self._row_movable(a) and self._row_movable(b)) or a == b:
            return
        sel_scene = self.scene(self.sel) if self.sel else None
        scenes.insert(b - 1, scenes.pop(a - 1))
        keep = next((i + 1 for i, sc in enumerate(scenes) if sc is sel_scene), self.sel)
        self.refresh(keep)
        self.changed.emit()

    def copy_scene(self, row: int) -> None:
        """左滑出来的「复制」：插在原场景下面，名字加「副本」，设置和匹配程序都照抄（排在后面，先命中的还是原场景）。"""
        if not self._row_movable(row):
            return
        import copy
        scenes = self.raw["scene"]
        sc = copy.deepcopy(scenes[row - 1])
        taken = {"默认"} | {s.get("name", "") for s in scenes}
        base = f"{sc.get('name', '场景')} 副本"
        name, n = base, 2
        while name in taken:
            name, n = f"{base} {n}", n + 1
        sc["name"] = name
        scenes.insert(row, sc)
        self.refresh(row + 1)
        self.changed.emit()

    def move_scene(self, d: int) -> None:
        i, scenes = self.sel, self.raw.get("scene", [])
        j = i + d
        if i == 0 or self._is_auto() or not 1 <= j <= len(scenes):
            return
        scenes[i - 1], scenes[j - 1] = scenes[j - 1], scenes[i - 1]
        self.refresh(j)
        self.changed.emit()

    # ---- 进程 ----
    def _fill_procs(self) -> None:
        if APP_ICONS and self.sel != 0:
            APP_ICONS.scan()
            APP_ICONS.locate_installed(self.scene(self.sel).get("processes", []),
                                       lambda found: self.icons_found.emit() if found else None)
        self.procs.clear()
        sc = self.scene(self.sel) if self.sel else {}
        procs = sc.get("processes", []) if self.sel else []
        game_opts = None
        if self.sonar_card.configs:  # 读到了 Sonar 配置：每个程序可以选自己的「游戏」通道配置
            game = [c for c in self.sonar_card.configs if c["vad"] == "game"]
            game.sort(key=lambda c: (not c["preset"], c["name"].lower()))
            game_opts = [(c["id"], c["name"] + ("（预设）" if c["preset"] else "")) for c in game]
        by_proc = sc.get("sonar_by_process", {}) if self.sel else {}
        for n in procs:
            row = ProcRow(n, sonar_opts=game_opts, sonar_value=by_proc.get(n))
            row.removed.connect(self._remove)
            row.sonar_changed.connect(self._proc_sonar)
            it = QListWidgetItem()
            it.setSizeHint(QSize(0, 56 if (APP_ICONS and APP_ICONS.path(n)) else 46))
            self.procs.addItem(it)
            self.procs.setItemWidget(it, row)
        self._fit_procs()
        QTimer.singleShot(0, self._fit_procs)  # 布局完成后再按真实内容高度校准一次
        self.proc_count.setText(f"{len(procs)} 个")
        self.procs.setVisible(bool(procs))
        self.empty_tip.setVisible(not procs)

    def _fit_procs(self) -> None:
        n = self.procs.count()
        if not n:
            return
        self.procs.doItemsLayout()
        last = self.procs.visualItemRect(self.procs.item(n - 1))
        content = last.bottom() + 1 + self.procs.verticalScrollBar().value()
        m = self.procs.viewportMargins()
        self.procs.setFixedHeight(content + m.top() + m.bottom() + 2 * self.procs.frameWidth() + 6)

    def _proc_sonar(self, name: str, cid) -> None:
        sc = self.scene(self.sel)
        m = dict(sc.get("sonar_by_process", {}))
        if cid:
            m[name] = cid
        else:
            m.pop(name, None)
        if m:
            sc["sonar_by_process"] = m
        else:
            sc.pop("sonar_by_process", None)
        self.changed.emit()

    def _add(self, names) -> None:
        if self.sel == 0:
            return
        procs = self.scene(self.sel).setdefault("processes", [])
        added = 0
        for n in names:
            n = norm_proc(n)
            if not n:
                continue
            if n not in procs:
                procs.append(n)
                added += 1
        if added:
            self._fill_procs()
            self._update_item()
            self.changed.emit()

    def _remove(self, name: str) -> None:
        sc = self.scene(self.sel)
        procs = sc.get("processes", [])
        if name in procs:
            procs.remove(name)
            if name in sc.get("sonar_by_process", {}):
                self._proc_sonar(name, None)
            self._fill_procs()
            self._update_item()
            self.changed.emit()

    def add_proc(self) -> None:
        self._add([self.proc_in.text()])
        self.proc_in.clear()

    def _on_foreground(self, exe: str) -> None:
        if not exe or exe in SHELL_PROCS or exe == self.recent_exe:
            return
        self.recent_exe = exe
        self.recent_btn.setText(f"添加最近的前台程序：{exe}")
        self.recent_btn.show()

    def add_recent(self) -> None:
        if self.recent_exe:
            if APP_ICONS:
                APP_ICONS.scan(force=True)
            self._add([self.recent_exe])

    def pick_running(self) -> None:
        procs = running_processes()
        if APP_ICONS:
            APP_ICONS.remember(procs)
        existing = set(self.scene(self.sel).get("processes", []))
        dlg = PickProcessDialog(procs, existing, self.window(), titles=window_titles())
        if dlg.exec():
            self._add(dlg.selected())


# ============================================================
#  页面：设置
# ============================================================
class DiagnosticsDialog(MessageBoxBase):
    """读取设备诊断信息（只读），可一键复制发给开发者。"""

    class _Bridge(QObject):
        done = Signal(str)

    def __init__(self, win) -> None:
        super().__init__(win)
        self.viewLayout.addWidget(SubtitleLabel("设备诊断信息", self))
        tip = CaptionLabel("只读，不改设备 · 多个接收器各插上读一次再对比", self)
        tip.setWordWrap(True)
        tip.setTextColor(QColor(0, 0, 0, 150), QColor(255, 255, 255, 160))
        self.viewLayout.addWidget(tip)
        self.text = PlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setMinimumSize(620, 340)
        f = QFont("Consolas" if IS_WIN else "monospace")
        f.setPixelSize(12)
        self.text.setFont(f)
        self.text.setPlainText("正在读取…")
        self.viewLayout.addWidget(self.text)
        self.yesButton.setText("复制")
        self.cancelButton.setText("关闭")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._copy)
        self.bridge = self._Bridge(self)
        self.bridge.done.connect(self.text.setPlainText)
        demo = win.demo

        def work():
            lines = [f"{APP_NAME} {VERSION}  {time.strftime('%Y-%m-%d %H:%M:%S')}"]
            try:
                if demo or not IS_WIN:
                    rows = [{"pid": "5406", "serial": "''", "key": "5406-p0123456789", "online": True,
                             "firmware": "4.07", "dongle_firmware": "1.12", "identity": {"cid": 87, "mid": 1},
                             "path": r"\\?\hid#vid_3710&pid_5406&mi_01&col05#8&2f1e3c4&0&0004#{...}"}]
                else:
                    import pulsar_x2cl
                    rows = pulsar_x2cl.diagnostics()
                if not rows:
                    lines.append("未找到 Pulsar 设备")
                for n, r in enumerate(rows, 1):
                    lines.append(f"--- 设备 {n} ---")
                    lines += [f"{k:16s} {v}" for k, v in r.items()]
            except Exception as e:  # noqa: BLE001
                lines.append(f"读取失败：{e}")
            self.bridge.done.emit("\n".join(lines))
        threading.Thread(target=work, daemon=True).start()

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())
        self.yesButton.setText("已复制")


class SettingsPage(Page):
    def __init__(self, app: "MainWindow", parent=None) -> None:
        super().__init__("settings", "设置", f"{APP_NAME} {VERSION} · 改了自动保存", parent)
        self.app = app
        ui = app.ui

        self.columns = ResponsiveColumns(tk.SETTINGS_SPLIT_W, self.view)
        self.vbox.addWidget(self.columns)
        g = group("切换提示", self.columns.left, wrap=True)
        self.sw_toast = switch(self.view, ui["toast"])
        self.sw_toast.checkedChanged.connect(lambda v: app.set_ui("toast", v))
        g.addSettingCard(badge_card([("不抢游戏焦点", "neutral")], FIF.MESSAGE, "切换时显示提示", "切换场景时在屏幕角落弹出提示（不会抢走游戏焦点）",
                                      self.sw_toast, g))
        self.pos_box = ComboBox(self.view)
        self.pos_box.addItems(POSITIONS)
        self.pos_box.setCurrentText(ui["toast_position"])
        self.pos_box.currentTextChanged.connect(lambda v: app.set_ui("toast_position", v))
        g.addSettingCard(setting_card(FIF.LAYOUT, "提示位置", None, self.pos_box, g))
        self.secs = DoubleSpinBox(self.view)
        self.secs.setRange(1, 10)
        self.secs.setSingleStep(0.5)
        self.secs.setSuffix(" 秒")
        self.secs.setDecimals(1)
        self.secs.setMinimumWidth(150)
        self.secs.setValue(float(ui["toast_seconds"]))
        self.secs.valueChanged.connect(lambda v: app.set_ui("toast_seconds", v))
        g.addSettingCard(badge_card([("可拖走关闭", "neutral")], FIF.STOP_WATCH, "显示时长",
                                    "到时间自动消失；往屏幕边拖、或点一下可提前关掉", self.secs, g))
        # 提示卡外观：大小 / 材质 / 透明度（改了马上重建并弹一张预览）
        self.toast_size = self._choice_box(TOAST_SIZE_CHOICES, ui.get("toast_size", "标准"), "toast_size")
        g.addSettingCard(badge_card([], FIF.ZOOM, "提示卡大小",
                                    "迷你一行；标准两行；大的带产品图",
                                    self.toast_size, g))
        self.toast_mat = self._choice_box(TOAST_MATERIAL_CHOICES, ui.get("toast_material", "液态玻璃"), "toast_material")
        mat_badges = ([("系统已关闭透明效果", "warn", "Windows「设置 → 个性化 → 颜色 → 透明效果」关着：玻璃材质按不透明显示。打开它就能看到玻璃")]
                      if not transparency_enabled() else [("不透明最清晰", "neutral")])
        g.addSettingCard(badge_card(mat_badges, FIF.TRANSPARENT, "提示卡材质",
                                    "液态玻璃：透出后面的画面，字带柔光。不透明：文字最清晰。\n"
                                    "设备连接卡片也用这个材质。",
                                    self.toast_mat, g))
        op_row = QWidget(self.view)
        orl = QHBoxLayout(op_row)
        orl.setContentsMargins(0, 0, 0, 0)
        orl.setSpacing(tk.S4)
        self.toast_op = SettingSlider(Qt.Horizontal, op_row)
        self.toast_op.setRange(20, 100)
        self.toast_op.setSingleStep(5)
        self.toast_op.setPageStep(10)
        self.toast_op.setFixedWidth(180)
        self.toast_op.setValue(int(round(float(ui.get("toast_opacity", 0.35)) * 100)))
        self.toast_op_lbl = BodyLabel(f"{self.toast_op.value()}%", op_row)
        self.toast_op_lbl.setFixedWidth(40)
        self.toast_op_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        orl.addWidget(self.toast_op)
        orl.addWidget(self.toast_op_lbl)
        self._op_timer = QTimer(self, singleShot=True, interval=450,
                                timeout=lambda: self.app.set_toast_look("toast_opacity", self.toast_op.value() / 100))
        self.toast_op.valueChanged.connect(lambda v: (self.toast_op_lbl.setText(f"{v}%"), self._op_timer.start()))
        g.addSettingCard(badge_card([], FIF.BRIGHTNESS, "提示卡不透明度",
                                    "20% 几乎全透，100% 实心；只对玻璃有效",
                                    op_row, g))
        self.toast_op.setEnabled(ui.get("toast_material", "液态玻璃") != "不透明")
        tb = PushButton(FIF.SEND, "发送测试提示", self.view)
        tb.clicked.connect(app.test_toast)
        g.addSettingCard(badge_card([("游戏需「无边框窗口」", "warn")], FIF.RINGER, "测试", "游戏需使用「无边框窗口」模式才能看到提示", tb, g))
        self.sw_dev = switch(self.view, ui.get("device_toast", True))
        self.sw_dev.checkedChanged.connect(lambda v: app.set_ui("device_toast", v))
        dev_row = QWidget(self.view)
        drl = QHBoxLayout(dev_row)
        drl.setContentsMargins(0, 0, 0, 0)
        drl.setSpacing(tk.S4)
        self.dev_preview = PushButton(FIF.VIEW, "预览", dev_row)  # 预览就放在开关旁边，不单独占一行
        self.dev_preview.clicked.connect(app.test_device_toast)
        drl.addWidget(self.dev_preview)
        drl.addWidget(self.sw_dev)
        g.addSettingCard(badge_card([], FIF.HEADPHONE, "设备连接时显示电量",
                                    "耳机开机、鼠标唤醒、键盘插上时弹一张电量卡片，大小跟「提示卡大小」",
                                    dev_row, g))
        self.sw_ime = switch(self.view, ui.get("ime_toast", True))
        self.sw_ime.checkedChanged.connect(lambda v: app.set_ui("ime_toast", v))
        ime_row = QWidget(self.view)
        irl = QHBoxLayout(ime_row)
        irl.setContentsMargins(0, 0, 0, 0)
        irl.setSpacing(tk.S4)
        self.ime_preview = PushButton(FIF.VIEW, "预览", ime_row)
        self.ime_preview.clicked.connect(app.test_ime_toast)
        irl.addWidget(self.ime_preview)
        irl.addWidget(self.sw_ime)
        g.addSettingCard(badge_card([], FIF.LANGUAGE, "输入法切换时提示",
                                    "同一场景里换窗口时输入法切了，弹 1.5 秒小提示（中 / EN / US）",
                                    ime_row, g))
        self.sw_mic_check = switch(self.view, ui.get("mic_autocheck", True))
        self.sw_mic_check.checkedChanged.connect(self._mic_check_changed)
        mic_row = QWidget(self.view)
        mrl = QHBoxLayout(mic_row)
        mrl.setContentsMargins(0, 0, 0, 0)
        mrl.setSpacing(tk.S4)
        self.mic_check_preview = PushButton(FIF.VIEW, "预览", mic_row)
        self.mic_check_preview.clicked.connect(app.test_mic_check_toast)
        mrl.addWidget(self.mic_check_preview)
        mrl.addWidget(self.sw_mic_check)
        g.addSettingCard(badge_card([("有问题才提醒", "neutral")], FIF.MICROPHONE, "进游戏时检查麦克风",
                                    "进入游戏场景约 20 秒后，在后台听你说几句话（最多 3 分钟），比较 MV7+ 原始声音和游戏实际拿到的声音。\n"
                                    "游戏拿到的明显变小、说话偏小或爆音时弹提示；正常就不打扰。结果也显示在「设备 → Shure MV7+ → 通话链路检测」。\n"
                                    "只算音量、不保存录音，不改任何设置；同一个游戏 2 小时内只查一次。\n"
                                    "检查期间 Windows 任务栏会显示麦克风正在使用。",
                                    mic_row, g))
        self.columns.left_box.addWidget(g)

        gb = group("电量", self.columns.left, wrap=True)
        self.low_mouse = self._choice_box(LOW_MOUSE_CHOICES, ui.get("low_mouse", 15), "low_mouse")
        lm_row = QWidget(self.view)
        lml = QHBoxLayout(lm_row)
        lml.setContentsMargins(0, 0, 0, 0)
        lml.setSpacing(tk.S4)
        self.low_preview = PushButton(FIF.VIEW, "预览", lm_row)
        self.low_preview.clicked.connect(app.test_low_toast)
        lml.addWidget(self.low_preview)
        lml.addWidget(self.low_mouse)
        gb.addSettingCard(badge_card([("带续航预测", "neutral")], FIF.MEGAPHONE, "鼠标低电量提醒",
                                     "正在用的无线鼠标电量低于这个值时，弹一次提示（不抢焦点）。\n"
                                     "有续航记录时顺带说还能用多久、降到低一档轮询率能用多久；充电或电量回升后重新计。",
                                     lm_row, gb))
        self.low_headset = self._choice_box(LOW_HEADSET_CHOICES, ui.get("low_headset", 13), "low_headset")
        gb.addSettingCard(badge_card([("8 档电量", "neutral")], FIF.HEADPHONE, "耳机低电量提醒",
                                     "Arctis 耳机的电量只有 8 档（每档约 12%）。基座里有备用电池时提示可以换上。",
                                     self.low_headset, gb))
        self.low_pad = self._choice_box(LOW_PAD_CHOICES, ui.get("low_pad", 20), "low_pad")
        gb.addSettingCard(badge_card([("5 档电量", "neutral")], FIF.GAME, "手柄低电量提醒",
                                     "飞智手柄的电量只有 5 档（每档 20%），经飞智空间站服务读到。",
                                     self.low_pad, gb))
        self.low_cap = self._choice_box(LOW_CAP_CHOICES, ui.get("low_cap", 0), "low_cap")
        gb.addSettingCard(badge_card([("充电后恢复", "neutral")], FIF.LEAF, "低电量时降低轮询率",
                                     "鼠标电量低于上面的提醒值时，场景设的轮询率高于这里的值就临时降下来，多撑一会儿。\n"
                                     "插线充电或电量回升 5% 以上后恢复成场景的设置；暂停 / 退出时照常恢复原来的设置。\n"
                                     "鼠标低电量提醒选「不提醒」时这项也不起作用。默认不降。",
                                     self.low_cap, gb))
        self.columns.left_box.addWidget(gb)

        g2 = group("常规", self.columns.left, wrap=True)
        self.sw_auto = switch(self.view, ui["start_monitoring"])
        self.sw_auto.checkedChanged.connect(lambda v: app.set_ui("start_monitoring", v))
        g2.addSettingCard(setting_card(FIF.PLAY, "打开后自动开始监控", None, self.sw_auto, g2))
        self.sw_cable = switch(self.view, ui["show_cable_mice"])
        self.sw_cable.checkedChanged.connect(self._cable_changed)
        g2.addSettingCard(badge_card([("影响概览设备列表", "neutral"), ("托盘仍显示电量", "neutral")], FIF.CONNECT, "提示数据线连接的鼠标",
                                       "关闭后，插线充电但没在用的鼠标不再出现在概览页（托盘提示里仍显示电量）",
                                       self.sw_cable, g2))
        self.sw_tray = switch(self.view, ui["close_to_tray"])
        self.sw_tray.checkedChanged.connect(lambda v: app.set_ui("close_to_tray", v))
        g2.addSettingCard(badge_card([("后台继续切换", "ok")], FIF.MINIMIZE, "关闭窗口时最小化到托盘", "关闭后在后台继续切换，从托盘菜单退出",
                                       self.sw_tray, g2))
        if IS_WIN:
            self.sw_boot = switch(self.view, autostart_enabled())
            self.sw_boot.checkedChanged.connect(self._boot)
            g2.addSettingCard(badge_card([("托盘运行", "neutral")], FIF.POWER_BUTTON, "开机启动", "开机后自动在托盘运行", self.sw_boot, g2))
        bk_row = QWidget(self.view)
        bkl = QHBoxLayout(bk_row)
        bkl.setContentsMargins(0, 0, 0, 0)
        bkl.setSpacing(tk.S4)
        self.backup_box = ComboBox(bk_row)
        self.backup_box.setMinimumWidth(170)
        self.restore_btn = PushButton(FIF.HISTORY, "恢复…", bk_row)
        self.restore_btn.clicked.connect(self._restore_clicked)
        bkl.addWidget(self.backup_box)
        bkl.addWidget(self.restore_btn)
        g2.addSettingCard(badge_card([("每天自动 · 留 14 天", "neutral")], FIF.SAVE, "场景备份",
                                     "每天第一次改场景前，自动把配置备份一份（保留最近 14 天）。\n"
                                     "选一天点「恢复…」：场景和全局麦克风设置回到那天改动前的样子，立即生效；界面偏好、鼠标名字不动。\n"
                                     "恢复前会先把现在的另存一份「恢复前」备份，恢复后也可以在场景页点「撤销」回来。",
                                     bk_row, g2))
        self.refresh_backups()
        self.diag_btn = PushButton(FIF.SAVE_AS, "导出…", self.view)
        self.diag_btn.clicked.connect(self._export_diag)
        g2.addSettingCard(badge_card([("已脱敏", "ok")], FIF.FEEDBACK, "导出诊断信息",
                                     "日志、场景配置、设备读数打成一个 zip · 切换不成功时发给开发者。\n"
                                     "用户名、电脑名、用户目录已换掉；不联网、不碰设备。",
                                     self.diag_btn, g2))
        self.sw_exp = switch(self.view, bool(ui.get("experimental_write", False)))
        self.sw_exp.checkedChanged.connect(app.set_experimental_write)
        g2.addSettingCard(badge_card([("未经真机验证", "warn"), ("罗技 · 雷蛇 · ROG", "neutral")], FIF.DEVELOPER_TOOLS,
                                     "实验性写入",
                                     "场景的轮询率也写到罗技、雷蛇、ROG 鼠标（命令照 Solaar / OpenRazer / libratbag，没真机验证）。\n"
                                     "写后读回核对，退出 / 暂停时恢复；只写轮询率。官方软件开着可能被改回去。",
                                     self.sw_exp, g2))
        self.columns.left_box.addWidget(g2)
        self.columns.left_box.addStretch()

        g3 = group("外观", self.columns.right, wrap=True)
        self.theme = ComboBox(self.view)
        self.theme.addItems(list(THEMES))
        self.theme.setCurrentText(ui["theme"])
        self.theme.currentTextChanged.connect(app.set_theme)
        g3.addSettingCard(setting_card(FIF.BRUSH, "主题", None, self.theme, g3))

        installed = set(QFontDatabase.families())
        self.fonts = [(n, f) for n, f in FONT_CHOICES if f in installed or f == UI_DEFAULTS["font"]]
        if ui["font"] not in [f for _, f in self.fonts]:
            self.fonts.append((ui["font"], ui["font"]))
        self.font_box = ComboBox(self.view)
        self.font_box.setMinimumWidth(200)
        for name, fam in self.fonts:
            self.font_box.addItem(name)
        self.font_box.setCurrentIndex([f for _, f in self.fonts].index(ui["font"]))
        self.font_box.currentIndexChanged.connect(
            lambda i: app.set_ui_restart("font", self.fonts[i][1]))
        g3.addSettingCard(badge_card([("重启后生效", "warn"), ("本机已装字体", "neutral")], FIF.FONT, "界面字体", "只列出本机已安装的字体；重启后生效", self.font_box, g3))

        self.render_box = ComboBox(self.view)
        self.render_box.setMinimumWidth(200)
        self.render_box.addItems([n for n, _ in RENDER_CHOICES])
        self.render_box.setCurrentIndex([v for _, v in RENDER_CHOICES].index(ui["font_render"]))
        self.render_box.currentIndexChanged.connect(
            lambda i: app.set_ui_restart("font_render", RENDER_CHOICES[i][1]))
        g3.addSettingCard(badge_card([("重启后生效", "warn"), ("发虚时选「清晰」", "neutral")], FIF.ZOOM, "字体渲染", "文字边缘发虚、有毛边时选「清晰」；重启后生效",
                                       self.render_box, g3))

        self.sw_mica = switch(self.view, ui["mica"])
        self.sw_mica.checkedChanged.connect(app.set_mica)
        g3.addSettingCard(badge_card([("文字可能略发虚", "warn"), ("仅 Windows 11", "neutral")], FIF.TRANSPARENT, "Mica 半透明背景",
                                       "仅 Windows 11；开启后文字无法使用 ClearType，可能略发虚", self.sw_mica, g3))
        self.sw_img = switch(self.view, ui["official_images"])
        self.sw_img.checkedChanged.connect(lambda v: app.set_ui("official_images", v))
        g3.addSettingCard(badge_card([("只保存在本机", "ok"), ("各品牌官网", "neutral", OFFICIAL_IMAGE_SITES)],
                                     FIF.GLOBE, "自动下载官网产品图",
                                     "第一次识别到设备时，从它的品牌官网下载一张产品图，只保存在本机。\n"
                                     "每台设备只自动下一次；自己选过的图不会被覆盖，在设备详情的「外观」里可以重新选或恢复默认。\n"
                                     + OFFICIAL_IMAGE_SITES, self.sw_img, g3))
        self.columns.right_box.addWidget(g3)

        # 全局快捷键：打游戏时不用切出来（默认关着，免得和游戏按键冲突）
        gk = group("快捷键", self.columns.right, wrap=True)
        self.sw_hk = switch(self.view, bool(ui.get("hotkeys_on", False)))
        self.sw_hk.checkedChanged.connect(app.set_hotkeys_on)
        gk.addSettingCard(badge_card([("全屏游戏里也能用", "neutral"), ("不抢焦点", "neutral")], FIF.TILES, "全局快捷键",
                                     "在任何程序里按下都有效（包括全屏游戏），按下时弹一张不抢焦点的提示。\n"
                                     "默认关闭，避免和游戏按键冲突；组合键都要带 Ctrl 或 Alt。", self.sw_hk, gk))
        bindings = app.hotkey_bindings()
        tips = {"toggle": "暂停时设备恢复成启动时的设置；再按一次恢复按前台程序切换",
                "pin": "锁定在正在用的场景，不随前台程序切换；再按一次恢复自动",
                "noise": "关闭 → 通透 → 主动降噪 轮流换（耳机要开着）"}
        icons = {"toggle": FIF.PAUSE, "pin": FIF.PIN, "noise": FIF.HEADPHONE}
        self.hk_edits: dict[str, HotkeyEdit] = {}
        self.hk_badges: dict[str, BadgeRow] = {}
        for action, title, _default in HOTKEY_ACTIONS:
            ed = HotkeyEdit(bindings.get(action, ""), self.view)
            ed.changed.connect(lambda v, a=action: app.set_hotkey(a, v))
            ed.capturing.connect(app.hotkeys.suspend)
            card = badge_card([], icons[action], title, tips[action], ed, gk)
            self.hk_edits[action] = ed
            self.hk_badges[action] = card.findChild(BadgeRow)
            gk.addSettingCard(card)
        self.columns.right_box.addWidget(gk)

        g4 = group("关于", self.columns.right, wrap=True)
        diag_btn = PushButton(FIF.DEVELOPER_TOOLS, "设备诊断", self.view)
        diag_btn.clicked.connect(lambda: DiagnosticsDialog(app).exec())
        g4.addSettingCard(badge_card([("只读", "ok"), ("排查多只鼠标识别", "neutral")], FIF.SEARCH, "设备诊断信息",
                                       "列出接收器 / 鼠标能读到的全部识别信息（只读），用于排查多只鼠标识别问题",
                                       diag_btn, g4))
        cfg_btn = PushButton(FIF.FOLDER, "打开配置文件夹", self.view)
        cfg_btn.clicked.connect(lambda: open_folder(CONFIG_PATH.parent))
        g4.addSettingCard(badge_card([("禁止商用", "neutral")], FIF.INFO, f"{APP_NAME} {VERSION}",
                                       "公开源码，个人和非商业用途免费，禁止商业使用；不提供任何担保。全文见程序目录的 LICENSE\n"
                                       "Pulsar 协议来自开源项目 RazerAutoPollingRate、pulsar-mouse-linux；"
                                       "华硕 ROG 协议参考 G-Helper、libratbag",
                                       cfg_btn, g4))
        import updater
        if updater.configured():
            self.update_btn = PushButton(FIF.SYNC, "检查更新", self.view)
            self.update_btn.clicked.connect(self._update_clicked)
            self.update_card = badge_card([], FIF.UPDATE, "新版本",
                                          "查 GitHub 发布页有没有新版本；只查不下载，下载由你在浏览器里点",
                                          self.update_btn, g4)
            self.update_badges = self.update_card.findChild(BadgeRow)
            g4.addSettingCard(self.update_card)
            self.sw_update = switch(self.view, ui["update_check"])
            self.sw_update.checkedChanged.connect(lambda v: app.set_ui("update_check", v))
            g4.addSettingCard(badge_card([("每天一次", "neutral"), ("只查不下载", "ok")], FIF.HISTORY,
                                         "自动检查新版本", "启动后和之后每天查一次；有新版弹一次提示，托盘菜单里多一项「下载新版」",
                                         self.sw_update, g4))
            self.show_update(app.update_state)
        self.columns.right_box.addWidget(g4)
        self.columns.right_box.addStretch()
        self.vbox.addStretch()
        self.columns.box.setSpacing(tk.S8)
        plain_rows(self.view)

    def _update_clicked(self) -> None:
        st = self.app.update_state
        if st.get("rel"):
            self.app.open_update()
        else:
            self.app.check_update(manual=True)

    def show_update(self, st: dict) -> None:
        """「新版本」那张卡：状态徽章 + 按钮（有新版时变「下载新版」）。"""
        if not hasattr(self, "update_card"):
            return
        rel = st.get("rel")
        if st.get("checking"):
            badges, btn = [("正在检查…", "neutral")], "检查更新"
        elif rel:
            badges = [(f"有新版 {rel['version']}", "accent", rel.get("notes") or "")]
            btn = "下载新版"
        elif st.get("failed"):
            badges, btn = [("查不到", "warn", "连不上 GitHub；国内有时要开代理")], "检查更新"
        elif st.get("time"):
            badges, btn = [(f"已是最新 · {st['time']}", "ok")], "检查更新"
        else:
            badges, btn = [(f"当前 {VERSION}", "neutral")], "检查更新"
        self.update_badges.set(badges)
        self.update_btn.setText(btn)
        self.update_btn.setIcon(FIF.DOWNLOAD if rel else FIF.SYNC)
        self.update_btn.setEnabled(not st.get("checking"))

    HOTKEY_BADGES = {"ok": ("已生效", "ok"), "taken": ("被其他程序占用", "bad", "换一个组合键"),
                     "dup": ("和上面重复", "warn", "两个动作用了同一个组合键，只有前一个有效"),
                     "invalid": ("组合键不对", "warn", "要带 Ctrl 或 Alt")}

    def show_hotkey_state(self, state: dict) -> None:
        on = bool(self.app.ui.get("hotkeys_on", False))
        if self.sw_hk.isChecked() != on:
            self.sw_hk.blockSignals(True)
            self.sw_hk.setChecked(on)
            self.sw_hk.blockSignals(False)
        bindings = self.app.hotkey_bindings()
        for action, ed in self.hk_edits.items():
            ed.setEnabled(on)
            if not ed.capturing_now:
                ed.set_value(bindings.get(action, ""))
            b = self.HOTKEY_BADGES.get(state.get(action))
            self.hk_badges[action].set([b] if b else [])

    @staticmethod
    def backup_label(b: dict) -> str:
        today = time.strftime("%Y-%m-%d")
        day = "今天" if b["date"] == today else b["date"][5:]  # 11-29
        if b["tag"]:
            return f"{day} {b['time']} {b['tag']}"
        return f"{day} 改动前"

    def refresh_backups(self) -> None:
        self._backups = core.list_backups(self.app.backup_folder())
        box = self.backup_box
        box.blockSignals(True)
        box.clear()
        for b in self._backups:
            box.addItem(self.backup_label(b))
        if not self._backups:
            box.addItem("还没有备份")
        box.blockSignals(False)
        box.setEnabled(bool(self._backups))
        self.restore_btn.setEnabled(bool(self._backups))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh_backups()  # 今天第一次保存后才有今天的备份：打开设置页时现读

    def _export_diag(self) -> None:
        import subprocess
        import diag_export
        from PySide6.QtWidgets import QFileDialog
        desk = Path(os.path.expanduser("~")) / "Desktop"
        start = (desk if desk.is_dir() else Path.home()) / diag_export.default_name()
        path, _ = QFileDialog.getSaveFileName(self.window(), "导出诊断信息", str(start), "zip 压缩包 (*.zip)")
        if not path:
            return
        try:
            diag_export.build(Path(path), DATA_DIR, CONFIG_PATH, app=APP_NAME, version=VERSION,
                              devices=self.app.diag_devices())
        except Exception as e:  # noqa: BLE001
            InfoBar.error("没导出成功", str(e), duration=5000, parent=self.window(), position=InfoBarPosition.TOP_RIGHT)
            return
        self.diag_btn.setText("已导出")
        QTimer.singleShot(2000, lambda: self.diag_btn.setText("导出…"))
        if IS_WIN:  # 在资源管理器里选中它，方便拖进聊天窗口
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])

    def _restore_clicked(self) -> None:
        i = self.backup_box.currentIndex()
        if not 0 <= i < len(self._backups):
            return
        b = self._backups[i]
        box = MessageBox("恢复场景设置", f"把场景和全局麦克风设置恢复到「{self.backup_label(b)}」的样子？\n"
                         "会先备份现在的设置，也能在场景页「撤销」。", self.window())
        box.yesButton.setText("恢复")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        if self.app.restore_backup(b["path"]):
            InfoBar.success("已恢复", f"场景设置已恢复到「{self.backup_label(b)}」，并已生效", duration=4000,
                            parent=self.window(), position=InfoBarPosition.TOP_RIGHT)
        self.refresh_backups()

    def _choice_box(self, choices: list, value, key: str) -> ComboBox:
        """(显示文字, 值) 下拉框；选了就存进 ui[key]。"""
        box = ComboBox(self.view)
        for text, _ in choices:
            box.addItem(text)
        vals = [v for _, v in choices]
        box.setCurrentIndex(vals.index(value) if value in vals else 0)
        box.currentIndexChanged.connect(lambda i: self._choice_changed(key, vals[i]))
        return box

    def _choice_changed(self, key: str, value) -> None:
        if key in ("toast_size", "toast_material"):
            self.app.set_toast_look(key, value)
            if key == "toast_material":
                self.toast_op.setEnabled(value != "不透明")
            return
        self.app.set_ui(key, value)
        if key in ("low_cap", "low_mouse"):
            self.app.refresh_polling_cap()

    def _mic_check_changed(self, on: bool) -> None:
        self.app.set_ui("mic_autocheck", on)
        if not on:
            self.app.mic_check.cancel()  # 正在听：马上放开麦克风

    def _cable_changed(self, on: bool) -> None:
        self.app.set_ui("show_cable_mice", on)
        last = getattr(self.app, "_last_mouse_info", None)
        if last and last.get("devices"):
            self.app.home.on_mouse_info(last)

    def _boot(self, on: bool) -> None:
        try:
            set_autostart(on)
        except OSError as e:
            InfoBar.error("设置开机启动失败", str(e), parent=self.window(), position=InfoBarPosition.TOP_RIGHT)


# ============================================================
#  系统相关
# ============================================================
# 系统/后台进程：不出现在「运行中的程序」列表里
SKIP_PROCS = {"svchost.exe", "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
              "lsass.exe", "conhost.exe", "dwm.exe", "fontdrvhost.exe", "runtimebroker.exe", "dllhost.exe",
              "winlogon.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe", "audiodg.exe", "spoolsv.exe",
              "searchindexer.exe", "wmiprvse.exe", "smartscreen.exe", "securityhealthservice.exe",
              "pythonw.exe", "python.exe"}
# 桌面 / 任务栏 / 开始菜单等：不作为「最近的前台程序」
SHELL_PROCS = {"explorer.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
               "shellexperiencehost.exe", "textinputhost.exe", "lockapp.exe", "applicationframehost.exe",
               "systemsettings.exe", "taskmgr.exe", "pythonw.exe", "python.exe", "mousesceneswitcher.exe"}


def process_paths() -> dict[str, str]:
    """正在运行的进程：{进程名(小写): exe 完整路径}。"""
    if not IS_WIN:
        return {}
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    pids = (wintypes.DWORD * 8192)()
    needed = wintypes.DWORD()
    if not k32.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
        return {}
    out: dict[str, str] = {}
    buf = ctypes.create_unicode_buffer(1024)
    for pid in pids[:needed.value // 4]:
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            size = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                out.setdefault(Path(buf.value).name.lower(), buf.value)
        finally:
            k32.CloseHandle(h)
    return out


def running_processes() -> dict[str, str]:
    if not IS_WIN:  # 演示用
        return {n: "" for n in ["cs2.exe", "code.exe", "deadlock.exe", "explorer.exe",
                                "valorant-win64-shipping.exe", "vlc.exe", "steam.exe"]}
    return {n: p for n, p in sorted(process_paths().items()) if n not in SKIP_PROCS}


class AppIcons:
    """程序图标：从 exe 读取后缓存成 PNG，程序没运行时也能显示。"""

    def __init__(self, folder: Path) -> None:
        self.dir = folder / "icons"
        self.mem: dict[str, QIcon | None] = {}
        self.paths: dict[str, str] = {}
        self._searched: set[str] = set()
        self._last_scan = 0.0
        try:
            import json
            self.paths = json.loads((self.dir / "paths.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    def remember(self, mapping: dict[str, str]) -> None:
        changed = False
        for n, path in mapping.items():
            if path and self.paths.get(n) != path:
                self.paths[n] = path
                self.mem.pop(n, None)
                changed = True
        if changed:
            try:
                import json
                self.dir.mkdir(parents=True, exist_ok=True)
                (self.dir / "paths.json").write_text(json.dumps(self.paths, ensure_ascii=False, indent=1),
                                                     encoding="utf-8")
            except OSError:
                pass

    def locate_installed(self, names, done=None) -> None:
        """在 Steam / Epic / Windows 安装记录里找没运行过的程序（后台进行，每个名字每次运行只找一次）。
        找到后调用 done(找到的 dict)（在后台线程里调用，接收方需用信号转回界面线程）。"""
        todo = {n for n in names if n and not self.paths.get(n) and n not in self._searched}
        if not todo or not IS_WIN:
            return
        self._searched |= todo

        def work():
            try:
                import game_locator
                found = game_locator.locate(todo)
            except Exception as e:  # noqa: BLE001
                log.debug("查找已安装程序失败: %s", e)
                found = {}
            if found:
                self.remember(found)
                log.info("在安装目录里找到 %d 个程序的图标", len(found))
            if done:
                done(found)
        threading.Thread(target=work, daemon=True).start()

    def scan(self, force: bool = False) -> None:
        """扫描正在运行的程序，记下路径（最多每 5 秒一次）。"""
        if force or time.time() - self._last_scan > 5:
            self._last_scan = time.time()
            self.remember(process_paths())

    def path(self, name: str) -> str:
        return self.paths.get(name, "")

    def icon(self, name: str) -> QIcon | None:
        if name in self.mem:
            return self.mem[name]
        ic = None
        png = self.dir / f"{name}.png"
        path = self.paths.get(name)
        if path and Path(path).exists():
            from PySide6.QtCore import QFileInfo
            from PySide6.QtWidgets import QFileIconProvider
            got = QFileIconProvider().icon(QFileInfo(path))
            if not got.isNull():
                pm = trim_icon(got.pixmap(64, 64))
                ic = QIcon(pm)
                try:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    pm.save(str(png), "PNG")
                except OSError:
                    pass
        if ic is None and png.exists():
            pm = QPixmap(str(png))
            ic = QIcon(trim_icon(pm)) if not pm.isNull() else None  # 旧缓存里留着大透明边的也一并修正
        self.mem[name] = ic
        return ic


def trim_icon(pm: QPixmap, size: int = 64) -> QPixmap:
    """有的 exe 只带小图标，系统会把它放在大画布左上角（例如 VALORANT：256 的画布里只有 54 像素），
    显示出来特别小。裁掉透明边、居中放回正方形画布。内容已经占满的图标原样返回。"""
    from PySide6.QtGui import QBitmap, QRegion
    img = pm.toImage()
    if img.isNull() or not img.hasAlphaChannel():
        return pm
    img.setDevicePixelRatio(1)  # 高分屏给的图带像素比（256 像素当 64 用 = 4 倍）：不归一的话画回去只剩四分之一、挤在左上角
    box = QRegion(QBitmap.fromImage(img.createAlphaMask())).boundingRect()
    if box.isEmpty() or box.width() * box.height() >= 0.6 * img.width() * img.height():
        return pm
    side = max(box.width(), box.height())
    out = QPixmap(side, side)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawImage(QPoint((side - box.width()) // 2, (side - box.height()) // 2), img.copy(box))
    p.end()
    return out.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


APP_ICONS: AppIcons | None = None


class AppIconWidget(QWidget):
    """画程序图标；没有图标时画一个通用的应用图标。按设备像素比绘制，高分屏清晰。"""

    def __init__(self, icon: QIcon | None, size: int = 24, parent=None) -> None:
        super().__init__(parent)
        self.ic = icon
        self.setFixedSize(size, size)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if self.ic is not None:
            self.ic.paint(p, self.rect())
        else:
            m = self.width() // 6
            FIF.APPLICATION.render(p, self.rect().adjusted(m, m, -m, -m))


class ElidedCaption(CaptionLabel):
    """过长时中间省略（路径用），完整内容放在 tooltip。"""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.full = text
        self.setToolTip(text)
        self.setMinimumWidth(40)
        self.setTextColor(QColor(0, 0, 0, 140), QColor(255, 255, 255, 140))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.setText(self.fontMetrics().elidedText(self.full, Qt.ElideMiddle, self.width()))


class ElidedName(BodyLabel):
    """程序名：放不下时中间省略，完整名字放在 tooltip。"""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(text, parent)
        self.full = text
        self.setMinimumWidth(40)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        t = self.fontMetrics().elidedText(self.full, Qt.ElideMiddle, self.width())
        if t != self.text():
            self.setText(t)
            self.setToolTip("" if t == self.full else self.full)


class ProcRow(QWidget):
    removed = Signal(str)
    sonar_changed = Signal(str, object)   # 进程名, 配置 ID 或 None

    def __init__(self, name: str, parent=None, sonar_opts: list | None = None, sonar_value: str | None = None) -> None:
        super().__init__(parent)
        self.name = name
        icons = APP_ICONS
        path = icons.path(name) if icons else ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 6, 6)
        lay.setSpacing(12)
        lay.addWidget(AppIconWidget(icons.icon(name) if icons else None, 28, self))
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addStretch()
        col.addWidget(ElidedName(name, self))
        if path:
            col.addWidget(ElidedCaption(path, self))
        col.addStretch()
        lay.addLayout(col, 1)
        if sonar_opts is not None:  # 这个程序专用的 Sonar「游戏」通道配置
            ic = IconWidget(FIF.MUSIC, self)
            ic.setFixedSize(14, 14)
            ic.setToolTip("Sonar 游戏通道配置")
            lay.addWidget(ic)
            self.sonar_box = ComboBox(self)
            self.sonar_box.setFixedWidth(190)
            self._sonar_ids = [None] + [cid for cid, _ in sonar_opts]
            self.sonar_box.addItems(["跟随场景设置"] + [n for _, n in sonar_opts])
            if sonar_value and sonar_value not in self._sonar_ids:
                self._sonar_ids.append(sonar_value)
                self.sonar_box.addItem("（已删除的配置）")
            self.sonar_box.setCurrentIndex(self._sonar_ids.index(sonar_value) if sonar_value in self._sonar_ids else 0)
            self.sonar_box.currentIndexChanged.connect(
                lambda i: self.sonar_changed.emit(self.name, self._sonar_ids[i] if 0 <= i < len(self._sonar_ids) else None))
            lay.addWidget(self.sonar_box)
        rm = TransparentToolButton(FIF.CLOSE, self)
        rm.setFixedSize(30, 30)
        rm.setIconSize(QSize(11, 11))
        rm.setToolTip("移除")
        rm.installEventFilter(ToolTipFilter(rm))
        rm.clicked.connect(lambda: self.removed.emit(self.name))
        lay.addWidget(rm)


def open_folder(p: Path) -> None:
    if IS_WIN:
        import os
        os.startfile(p)  # noqa: S606


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_ID)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            launcher = os.environ.get("MSW_LAUNCHER")  # 打包版：指向 exe
            if launcher:
                cmd = f'"{launcher}" --minimized'
            else:
                exe = Path(sys.executable)
                pyw = exe.with_name("pythonw.exe")
                cmd = f'"{pyw if pyw.exists() else exe}" "{Path(__file__).resolve()}" --minimized'
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass


# ============================================================
#  主窗口 + 托盘
# ============================================================
class UpdateBridge(QObject):
    done = Signal(object)  # (查到了没有, 新版信息 | None, 是不是手动)


class MainWindow(FluentWindow):
    TITLE_X = 0  # 没有侧栏：标题栏占满整行
    _raw_cb = None  # 必须是类属性：Windows 在 __init__ 期间就会调用 nativeEvent
    def __init__(self, demo: bool) -> None:
        install_brand_theme()  # 品牌黄主题色，要在建控件之前
        super().__init__()
        self.demo = demo
        self.raw = self._load_raw()
        self.ui = {**UI_DEFAULTS, **self.raw.get("ui", {})}
        import drivers
        drivers.EXPERIMENTAL_WRITE = bool(self.ui.get("experimental_write")) and not demo
        self.dirty = False
        # 撤销：每次自动保存前的场景部分压栈；保存后「撤销」按钮显示一会儿
        self._undo_stack: list[dict] = []
        self._saved_scenes: dict | None = self._scene_state()
        self._undoing = False
        self._undo_hide = QTimer(self, singleShot=True, timeout=lambda: self.scenes.undo_btn.hide())
        self._quitting = False
        self._tray_hint_shown = False
        setTheme(THEMES.get(self.ui["theme"], Theme.AUTO))

        global APP_ICONS
        APP_ICONS = AppIcons(DATA_DIR)
        self.ctl = Controller(self.raw, demo)
        self.toast = self.device_toast = None
        self._make_toasts()
        self.hotkeys = GlobalHotkeys(self)
        self.hotkeys.triggered.connect(self.on_hotkey)
        self._noise_req: tuple[str, float] | None = None
        self.unmatched: list[str] = []   # 最近落到「默认」的程序（新的在前）：「新建」菜单里可以直接给它建场景
        self._conn: dict[str, bool] = {}       # 设备 → 上次是否已连接；第一次看到只记录，不弹
        self._devchange = QTimer(self, singleShot=True, interval=1500, timeout=self._on_devchange)
        # 无线设备（耳机开机、鼠标唤醒）不会有插拔消息：定时轻量读一次状态（只读）
        self.presence_timer = QTimer(self, interval=20 * 1000, timeout=self._read_presence)
        self.presence_timer.start()
        # 新版本：启动 30 秒后查一次，之后每小时看一眼是否满一天（演示模式不联网）
        self.update_state: dict = {}
        self._update_bridge = UpdateBridge(self)
        self._update_bridge.done.connect(self._on_update)
        self.update_timer = QTimer(self, interval=3600 * 1000, timeout=self._auto_update)
        if not demo:
            QTimer.singleShot(30 * 1000, self._auto_update)
            self.update_timer.start()

        self.devices = DevicesPage(self.ctl, self)
        self.home = HomePage(self.ctl, self.devices, self)
        self.scenes = ScenesPage(self, self)
        self.settings = SettingsPage(self, self)
        self.battery = BatteryPage(self, self)  # 续航：所有设备的电量、每日使用、续航对比
        # 导航在标题栏中间，底栏放状态和快捷控制（2026-12-24：左侧栏去掉，宽度全给内容）。
        # 界面库的侧栏对象还在（换页历史、当前页记在它那里），只是不显示。
        self.navigationInterface.hide()
        self.top_nav = TopNav(self.titleBar)
        for page, icon, text in ((self.scenes, FIF.GAME, "场景"), (self.home, FIF.HOME, "概览"), (self.devices, FIF.IOT, "设备"),
                                 (self.battery, FIF.STOP_WATCH, "续航"), (self.settings, FIF.SETTING, "设置")):
            self.addSubInterface(page, icon, text)
            self.top_nav.add(page.objectName(), text, lambda page=page: self.switchTo(page))
        self.titleBar.setFixedHeight(56)
        self.titleBar.iconLabel.hide()
        self.titleBar.titleLabel.hide()
        self.title_mark = TitleMark("演示模式" if demo else "", self.titleBar)
        self.title_mark.move(0, 8)
        self.scenes.new_btn.setParent(self.titleBar)
        self.top_nav.set_current(self.stackedWidget.currentWidget().objectName())
        self.stackedWidget.flat = True
        self.widgetLayout.setDirection(QBoxLayout.TopToBottom)
        self.widgetLayout.setContentsMargins(0, 56, 0, 0)
        self.widgetLayout.setSpacing(0)
        self.nav_dock = StatusDock(self)
        self.widgetLayout.addWidget(self.nav_dock)
        self.nav_dock.toggle_run.connect(self._dock_toggle_run)
        self.nav_dock.toggle_pin.connect(self._dock_toggle_pin)
        self.nav_dock.pick_noise.connect(self._dock_noise)
        self.nav_dock.open_battery.connect(self.open_battery)
        for w in (self.scenes.save_state, self.scenes.undo_btn):  # 改场景后的「已保存 / 撤销」接在状态文字后面
            w.setParent(self.nav_dock)
            w.installEventFilter(self)
            w.hide()
        self._saved_hide = QTimer(self, singleShot=True, timeout=self.scenes.save_state.hide)
        self._dock_timer = QTimer(self, interval=2000, timeout=self.refresh_dock)  # 窗口开着时刷新电量 / 降噪档
        self._dock_timer.start()
        self.ctl.running_changed.connect(lambda _on: self.update_nav_header())
        self.home.open_device.connect(self.open_device)
        self.home.pin_requested.connect(self._pin)
        self.stackedWidget.currentChanged.connect(self._page_changed)
        self.scenes.refresh(0)
        self._autosave = QTimer(self)
        self._autosave.setSingleShot(True)
        self._autosave.setInterval(600)  # 停手 0.6 秒再存：打字时不会每个字都写文件、刷设备
        self._autosave.timeout.connect(self.save)
        self.scenes.changed.connect(self._on_scenes_edited)
        # 全局麦克风设置：设备页改 → 写进「默认」场景；场景页改了默认场景 → 设备页跟着变
        self.devices.mic_card.edit_global.connect(self.set_mic_global)
        self.scenes.changed.connect(self._sync_mic_global)
        self.ctl.mic_applied.connect(lambda res: QTimer.singleShot(300, self.ctl.scan_devices))
        self._mic_saved = {k: v for k, v in self.raw["default"].items() if k in core.MIC_KEYS}
        self._sync_mic_global()
        self.devices.changed.connect(lambda: QTimer.singleShot(0, self._refit_if_needed))
        # 进游戏时自动检查麦克风（只读、只在有问题时提醒）
        self.mic_check = MicAutoCheck(self)
        self.mic_check.finished.connect(self._on_mic_check)
        self.devices.mic_card.chain.manual_started.connect(self.mic_check.cancel)
        self.ctl.running_changed.connect(lambda on: on or self.mic_check.cancel())

        self.setWindowTitle(APP_NAME + ("（演示模式）" if demo else ""))
        self.setWindowIcon(make_icon(themeColor()))
        self.resize(tk.WINDOW_W, tk.WINDOW_H)
        self.setMinimumSize(760, 600)
        geo = QApplication.primaryScreen().availableGeometry()
        self.move(geo.center() - self.rect().center())

        self.setMicaEffectEnabled(bool(self.ui["mica"]) and IS_WIN)
        self.setCustomBackgroundColor(tk.color("bg", dark=False), tk.color("bg", dark=True))
        self._battery_text = ""
        self._low_notified_keys: set[str] = set()
        self._capped_keys: set[str] = set()  # 低电量、正在给轮询率封顶的鼠标
        self._build_tray()
        self.apply_hotkeys()  # 默认关着：不注册任何快捷键
        self.home.history.opened.connect(self.open_scene)
        self.home.history.assign.connect(self._assign_popup)
        self.ctl.foreground.connect(self._note_unmatched)
        self.ctl.switched.connect(self._on_switch)
        self.ctl.retried.connect(self._on_retry)
        self.ctl.ime_switched.connect(self._on_ime)
        self.ctl.mouse_info.connect(self._on_mouse_info)
        # 电量：启动后读一次，之后每 5 分钟一次（查询太频繁会妨碍鼠标休眠、更费电）
        self._headset_text = ""
        self._hs_low_notified = False
        self.ctl.headset_info.connect(self._on_headset_info)
        self.img_bridge = ImageBridge(self)
        self.img_bridge.ready.connect(self._on_auto_image)
        self._auto_img_busy: set[str] = set()
        self._logo_tried: set[str] = set()
        self.img_bridge.logo.connect(self._on_logo)
        global LOGO_FETCHER
        LOGO_FETCHER = self._fetch_logo
        self.ctl.keyboard_info.connect(lambda i: self._on_keyboard_seen("keyboard", "八宝 60 HE", i))
        self.ctl.other_devices.connect(self._on_other_devices)
        self.ctl.gamepad_info.connect(self._on_gamepad_info)
        self.ctl.rakka_info.connect(lambda i: self._on_keyboard_seen("rakka", "Rakka 60 Atlas", i))
        QTimer.singleShot(1500, self._read_devices)
        QTimer.singleShot(4000, lambda: APP_ICONS.locate_installed(
            {p for sc in self.raw.get("scene", []) for p in sc.get("processes", [])}))
        self.info_timer = QTimer(self, interval=5 * 60 * 1000, timeout=self._read_devices)
        self.info_timer.start()
        self.ctl.running_changed.connect(self._on_running)

    # ---------- 配置 ----------
    def _load_raw(self) -> dict:
        try:
            raw = core.load_raw(CONFIG_PATH)
            core.parse_config(raw)
            ui = raw.setdefault("ui", {})
            ui.setdefault("config_version", 1)
            if ui["config_version"] < 2:
                # 旧版默认场景写死了 指针速度 10 / 提高指针精确度 开，会擅自改用户设置 → 去掉
                d = raw["default"]
                if d.get("mouse_speed") == 10:
                    d.pop("mouse_speed")
                if d.get("enhance_pointer_precision") is True:
                    d.pop("enhance_pointer_precision")
                ui["config_version"] = 2
            if ui["config_version"] < 3:
                # 旧版示例场景预设的指针设置（未被用户改过的）也去掉，只保留轮询率
                presets = {"FPS 竞技": {"mouse_speed": 10, "enhance_pointer_precision": False},
                           "MOBA / RTS": {"enhance_pointer_precision": False},
                           "设计 / 3D": {"mouse_speed": 8, "enhance_pointer_precision": False},
                           "写代码 / 办公": {"mouse_speed": 12, "enhance_pointer_precision": True}}
                for sc in raw.get("scene", []):
                    for k, v in presets.get(sc.get("name"), {}).items():
                        if sc.get(k) == v:
                            sc.pop(k)
                ui["config_version"] = 3
                core.save_raw(CONFIG_PATH, raw)
            if ui.get("toast_material") == "亚克力":  # 12-01 去掉了亚克力：按不透明（用户说两者差别不大）
                ui["toast_material"] = "不透明"
            if ui["config_version"] < 4:
                # 液态玻璃的不透明度改成按原值算（以前乘 0.6，滑块拉满也只有 60%）：
                # 程序自己写进去的旧默认 55%（实际约 33%）换成看着差不多透的 35%；用户自己拖过的值不动
                if ui.get("toast_opacity") == 0.55:
                    ui["toast_opacity"] = 0.35
                ui["config_version"] = 4
                core.save_raw(CONFIG_PATH, raw)
            return raw
        except FileNotFoundError:
            return {"poll_interval": 0.5, "stable_ticks": 2,
                    "polling": {"backend": "pulsar_x2cl", "supported_rates": RATES},
                    "default": {"polling_rate": 1000}, "scene": []}

    def _dirty(self, d: bool) -> None:
        self.dirty = d

    def set_mic_global(self, key: str, value) -> None:
        """设备页改了全局麦克风设置：存进「默认」场景（所有场景默认继承），自动保存后立即生效。"""
        d = self.raw["default"]
        if value is None:
            d.pop(key, None)
        else:
            d[key] = value
        self.scenes.refresh(self.scenes.sel)  # 场景页（尤其「默认」场景）跟着更新
        self._on_scenes_edited()
        self._sync_mic_global()

    def _sync_mic_global(self) -> None:
        self.devices.mic_card.load_global(self.raw["default"], self.raw.get("scene", []))

    def _on_scenes_edited(self) -> None:
        self._dirty(True)
        self._note_saved("正在保存…", "neutral")
        self._autosave.start()

    def set_ui(self, key: str, value) -> None:
        self.ui[key] = value
        self._save_quiet()

    # ---- 这台电脑上有哪些设备：界面只给有的设备留位置 ----
    def device_shown(self, key: str) -> bool:
        """八宝 / Rakka / Arctis 这类按固定型号做的卡片：这台电脑上读到过（`ui.seen_devices`），
        或者有场景设了它的项，才在概览、设备页、场景页、侧栏、托盘里出现。演示模式全部显示。"""
        fields = SEEN_FIELDS.get(key)
        ui = getattr(self, "ui", {})
        if not fields or getattr(self, "demo", False) or key in ui.get("seen_devices", []):
            return True
        raw = getattr(self, "raw", {}) or {}
        scenes = [raw.get("default") or {}, raw.get("auto_game") or {}] + list(raw.get("scene") or [])
        return any(f in sc for sc in scenes for f in fields)

    def mark_seen(self, key: str) -> None:
        seen = list(self.ui.get("seen_devices", []))
        if key in seen or self.demo:
            return
        self.set_ui("seen_devices", seen + [key])
        self._devices_known_changed()

    def note_mouse_rates(self, devices: list[dict]) -> None:
        """记下见过的鼠标里最高能设到的轮询率：场景页的轮询率选项只列到这一档。"""
        old = int(self.ui.get("mouse_max_rate", 0) or 0)
        best = old
        for d in devices:
            if "error" in d:
                continue
            if d.get("max_rate"):
                top = d["max_rate"]          # 龙鳞（读到 8K 加速与否）、雷蛇
            elif d.get("brand", "Pulsar") == "Pulsar":
                top = RATES[-1]              # Pulsar 8K 接收器
            elif d.get("online") and d.get("rates"):
                top = max(d["rates"])
            else:
                continue                     # 休眠时报的是型号全集，不算
            best = max(best, int(top))
        if best != old and not self.demo:
            self.set_ui("mouse_max_rate", best)
            self._devices_known_changed()

    def rate_choices(self) -> list[int]:
        cap = int(getattr(self, "ui", {}).get("mouse_max_rate", 0) or 0)
        if getattr(self, "demo", False) or not cap:
            return list(RATES)
        return [r for r in RATES if r <= cap] or list(RATES)

    def _devices_known_changed(self) -> None:
        self.devices.changed.emit()
        self.scenes.refresh_devices()
        self.refresh_dock()

    # ---- 新版本 ----
    def _auto_update(self) -> None:
        import updater
        if (self.ui.get("update_check", True) and updater.configured()
                and time.time() - float(self.ui.get("update_last") or 0) >= updater.EVERY):
            self.check_update()

    def check_update(self, manual: bool = False) -> None:
        import updater
        if self.update_state.get("checking") or not updater.configured():
            return
        self.update_state = {**self.update_state, "checking": True}
        self.settings.show_update(self.update_state)
        bridge, demo = self._update_bridge, self.demo

        def work():
            if demo:  # 演示模式不联网：假装有一个新版
                time.sleep(0.5)
                res = {"version": "9.9", "tag": "v9.9", "notes": "演示：新支持雷蛇 Basilisk Mobile",
                       "url": updater.page_url(), "download": ""}
                ok = True
            else:
                rel = updater.latest()
                ok = rel is not None
                res = rel if rel and updater.newer(rel["version"], VERSION) else None
            try:
                bridge.done.emit((ok, res, manual))
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_update(self, res) -> None:
        ok, rel, manual = res
        self.update_state = {"rel": rel, "failed": not ok, "time": time.strftime("%H:%M")}
        if ok and not self.demo:
            self.set_ui("update_last", time.time())
        self.settings.show_update(self.update_state)
        self.act_update.setVisible(bool(rel))
        if rel:
            self.act_update.setText(f"下载新版 {rel['version']}")
            if manual or self.ui.get("update_told") != rel["version"]:
                if not manual and not self.demo:
                    self.set_ui("update_told", rel["version"])
                self.toast.popup(f"有新版 {rel['version']}", rel["version"], rel.get("notes") or "托盘菜单 · 下载新版",
                                 True, max(5.0, self.ui["toast_seconds"]), self.ui["toast_position"])
            log.info("发现新版本 %s", rel["version"])

    def open_update(self) -> None:
        rel = self.update_state.get("rel")
        import updater
        url = (rel or {}).get("url") or updater.page_url()
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def set_mica(self, on: bool) -> None:
        self.set_ui("mica", on)
        if IS_WIN:
            self.setMicaEffectEnabled(on)

    def set_ui_restart(self, key: str, value) -> None:
        if self.ui.get(key) == value:
            return
        self.set_ui(key, value)
        bar = InfoBar.info("重启后生效", "", duration=8000, parent=self, position=InfoBarPosition.TOP_RIGHT)
        btn = PushButton("立即重启", bar)
        btn.clicked.connect(self.restart)
        bar.addWidget(btn)

    def restart(self) -> None:
        launcher = os.environ.get("MSW_LAUNCHER")
        if launcher:
            QProcess.startDetached(launcher, ["--restart"])
        else:
            QProcess.startDetached(sys.executable, [str(Path(__file__).resolve()), "--restart"]
                                   + (["--demo"] if self.demo else []))
        self.quit_app()

    def set_theme(self, name: str) -> None:
        setTheme(THEMES[name])
        self.set_ui("theme", name)

    # ---------- 撤销 / 配置备份 ----------
    UNDO_MAX = 20        # 最多能撤销几步（每一步 = 一次自动保存）
    UNDO_SHOW_MS = 15000  # 保存后「撤销」按钮显示多久

    def _scene_state(self) -> dict:
        """撤销 / 恢复只管场景部分（默认场景 + 各场景，含全局麦克风），不动界面偏好、鼠标名字这些。"""
        import copy
        return copy.deepcopy({"default": self.raw.get("default", {}), "scene": self.raw.get("scene", []),
                              "auto_game": self.raw.get("auto_game", {})})

    def _set_scene_state(self, state: dict, note: tuple) -> None:
        """把场景部分换成 state（原地改，界面各处拿着的引用不失效），刷新界面、保存并生效。"""
        import copy
        self.raw.setdefault("default", {}).clear()
        self.raw["default"].update(copy.deepcopy(state.get("default", {})))
        self.raw.setdefault("scene", [])[:] = copy.deepcopy(state.get("scene", []))
        self.raw.setdefault("auto_game", {}).clear()
        self.raw["auto_game"].update(copy.deepcopy(state.get("auto_game", {})))
        self.scenes.refresh(min(self.scenes.sel, len(self.raw["scene"])))
        self._sync_mic_global()
        self._dirty(True)
        self._undoing = True
        try:
            self.save()
        finally:
            self._undoing = False
        if not self.dirty:
            self._note_saved(*note)
        self._show_undo()

    def _show_undo(self) -> None:
        btn = self.scenes.undo_btn
        btn.setVisible(bool(self._undo_stack))
        if self._undo_stack:
            set_tip(btn, f"撤销上一次改动（还能撤销 {len(self._undo_stack)} 步）")
            self._undo_hide.start(self.UNDO_SHOW_MS)

    def undo_scenes(self) -> None:
        if self.dirty:
            self.save()  # 还在等自动保存的改动先存下来，撤销的是它
        if self.dirty and self._saved_scenes is not None:
            state = self._saved_scenes  # 存不了（格式有误）的改动：撤销就是丢掉它，回到上次保存的样子
        elif self._undo_stack:
            state = self._undo_stack.pop()
        else:
            return
        self._saved_scenes = None  # 撤销本身不进撤销栈
        self._set_scene_state(state, (f"已撤销 · {time.strftime('%H:%M')}", "ok", "回到了上一次保存前的样子，并已生效"))
        log.info("撤销场景改动")

    def backup_folder(self) -> Path:
        return DATA_DIR / "backups"

    def restore_backup(self, path: Path) -> bool:
        """恢复到某个备份的场景设置：先把现在的另存一份「恢复前」备份，恢复后也能在场景页点「撤销」回来。"""
        try:
            b = core.load_raw(path)
            core.parse_config(b)
        except Exception as e:  # noqa: BLE001
            InfoBar.error("恢复失败", f"备份文件读不了：{e}", parent=self, position=InfoBarPosition.TOP_RIGHT)
            return False
        if self.dirty:
            self.save()
        core.backup_now(CONFIG_PATH, self.backup_folder())
        self._undo_stack.append(self._scene_state())
        del self._undo_stack[:-self.UNDO_MAX]
        self._saved_scenes = None
        self._set_scene_state({"default": b.get("default", {}), "scene": b.get("scene", []),
                               "auto_game": b.get("auto_game", {})},
                              (f"已恢复备份 · {time.strftime('%H:%M')}", "ok", f"恢复自 {path.name}"))
        log.info("已恢复场景设置：%s", path.name)
        return True

    def _save_quiet(self) -> bool:
        self.raw["ui"] = dict(self.ui)
        try:
            try:
                core.backup_daily(CONFIG_PATH, self.backup_folder())  # 每天第一次保存前留一份
            except OSError as e:
                log.info("备份配置失败：%s", e)
            core.save_raw(CONFIG_PATH, self.raw)
            return True
        except Exception as e:  # noqa: BLE001
            InfoBar.error("保存失败", str(e), parent=self, position=InfoBarPosition.TOP_RIGHT)
            return False

    def save(self) -> None:
        """自动保存：先校验，格式不对（比如正则只打了一半）就先不存，等改对了再存。"""
        self._autosave.stop()
        if not self.dirty:
            return
        try:
            core.parse_config(self.raw)
        except Exception as e:  # noqa: BLE001
            self._note_saved("未保存：格式有误", "warn", str(e))
            return
        if self._save_quiet():
            self._dirty(False)
            self.ctl.reload(self.raw)
            mic_now = {k: v for k, v in self.raw["default"].items() if k in core.MIC_KEYS}
            changed = {k: v for k, v in mic_now.items() if self._mic_saved.get(k) != v}
            self._mic_saved = mic_now
            if changed and not self.ctl.running:
                if "mic_gain" in changed or any(k in changed for k in core.MIC_MANUAL_ONLY):
                    if "mic_auto_level" in mic_now:  # 手动 / 自动是前提：一起写，顺序由 apply_mic_settings 排
                        changed["mic_auto_level"] = mic_now["mic_auto_level"]
                self.ctl.apply_mic_now(changed)
            self._rebuild_pin_menu()
            self._note_saved(f"已保存并生效 · {time.strftime('%H:%M')}", "ok",
                                       "自动保存，立即生效")
            now = self._scene_state()
            if self._saved_scenes is not None and now != self._saved_scenes and not self._undoing:
                self._undo_stack.append(self._saved_scenes)  # 这次保存之前的样子
                del self._undo_stack[:-self.UNDO_MAX]
                self._show_undo()
            self._saved_scenes = now
        else:
            self._note_saved("保存失败", "bad")

    # ---------- 托盘 ----------
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_icon(themeColor(), paused=True), self)
        self.tray.setToolTip(APP_NAME)
        menu = TrayMenu()  # 托盘菜单不能有父窗口，否则主窗口隐藏时可能弹不出来
        self.tray_menu = menu
        self.act_status = menu.add(FIF.INFO, "未运行")
        self.act_status.setEnabled(False)
        # 电量（只读，打开菜单时按最近一次读数现写）：正在用的鼠标、耳机各一行，读不到就不显示
        self.act_mouse_batt = menu.add(MouseGlyph, "")
        self.act_hs_batt = menu.add(FIF.HEADPHONE, "")
        self.act_pad_batt = menu.add(FIF.GAME, "")
        for a in (self.act_mouse_batt, self.act_hs_batt, self.act_pad_batt):
            a.setEnabled(False)
            a.setVisible(False)
        menu.addSeparator()
        self.act_toggle = menu.add(FIF.PLAY, "开始监控", self.ctl.toggle)
        self.pin_menu = TrayMenu("固定场景")
        self.pin_group = QActionGroup(self.pin_menu)
        self.pin_group.setExclusive(True)
        menu.add_submenu(FIF.PIN, self.pin_menu)
        # 耳机降噪：打游戏时右键托盘就能换，不用打开主界面（只发已验证的 06 BD 降噪命令）
        self.noise_menu = TrayMenu("耳机降噪")
        self.noise_group = QActionGroup(self.noise_menu)
        self.noise_group.setExclusive(True)
        for key in ("off", "transparency", "anc"):
            a = QAction(NOISE_NAMES[key], self.noise_menu)
            a.setCheckable(True)
            a.setData(key)
            a.triggered.connect(lambda checked=False, k=key: self.set_noise(k))
            self.noise_group.addAction(a)
            self.noise_menu.addAction(a)
        menu.add_submenu(FIF.HEADPHONE, self.noise_menu)
        menu.addSeparator()
        self.act_update = menu.add(FIF.UPDATE, "下载新版", self.open_update)
        self.act_update.setVisible(False)
        menu.add(FIF.HOME, "打开主界面", self.show_window)
        menu.add(FIF.CLOSE, "退出", self.quit_app)
        menu.aboutToShow.connect(self.refresh_tray_menu)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self._rebuild_pin_menu()
        self.tray.show()

    def tray_battery_lines(self) -> tuple[str, str]:
        """托盘菜单里的两行电量：(鼠标, 耳机)，读不到的是空字符串。"""
        mouse = ""
        card = self.devices.active_mouse()
        b = card.battery if card is not None else None
        if card is not None and b and card.last.get("online"):
            mouse = f"{DevicesPage.mouse_display_name(card)}  {b['percent']}%"
            if b.get("charging"):
                mouse += " · 充电中"
            else:
                rt = card.runtime_info()
                if rt and rt.get("remaining") is not None:
                    mouse += " · 剩" + mouse_runtime.fmt_remaining(rt["remaining"])
        hs = ""
        info = self.devices.headset_card.info or {}
        if "error" not in info and info.get("connected") and info.get("battery") is not None:
            hs = f"耳机  {info['battery']}%"
            if info.get("charging"):
                hs += " · 充电中"
            else:
                rt = self.devices.headset_card.runtime_info()
                if rt and rt.get("remaining") is not None:
                    hs += " · 剩" + mouse_runtime.fmt_remaining(rt["remaining"])
            if info.get("spare_battery") is not None:
                hs += f" · 备用 {info['spare_battery']}%"
        return mouse, hs

    def tray_pad_line(self) -> str:
        """托盘菜单里的手柄电量（飞智：5 档约数 + 当前配置）；读不到电量是空字符串。"""
        d = self.devices.gamepad_card.pad()
        if not d or d.get("online") is False:
            return ""
        t = pad_texts(d)
        if t["pct"] is None and not t["charging"]:
            return ""
        line = f"手柄  {t['pct']}%" if t["pct"] is not None else "手柄  充电中"
        if t["pct"] is not None:
            rt = self.devices.gamepad_card.runtime_info()
            if rt and rt.get("remaining") is not None:
                line += " · 剩" + mouse_runtime.fmt_remaining(rt["remaining"])
        if t["profile"]:
            line += f" · 配置 {t['profile']}"
        return line

    def refresh_tray_menu(self) -> None:
        """每次打开托盘菜单时按最新状态填：场景、电量、降噪当前档、快捷键提示。"""
        sc = self.ctl.current_scene if self.ctl.running else None
        if not self.ctl.running:
            status = "已暂停"
        elif sc is None:
            status = "正在监控"
        else:
            rate = sc.settings.get("polling_rate")
            status = f"{sc.name} · {rate} Hz" if rate else sc.name
            if self.ctl.pinned_name:
                status += " · 已固定"
        self.act_status.setText(status)
        for act, text in zip((self.act_mouse_batt, self.act_hs_batt, self.act_pad_batt),
                             (*self.tray_battery_lines(), self.tray_pad_line())):
            act.setText(text)
            act.setVisible(bool(text))
        info = self.devices.headset_card.info or {}
        ok = "error" not in info and bool(info.get("connected"))
        self.noise_menu.setEnabled(ok)
        self.noise_menu.menuAction().setVisible(self.device_shown("headset"))  # 没有这款耳机的电脑不放
        self.noise_menu.setTitle("耳机降噪" if ok else "耳机降噪（耳机未连接）")
        cur = self.noise_now()
        for a in self.noise_group.actions():
            a.setChecked(ok and a.data() == cur)
        keys = {a: hotkey_text(k) for a, k in self.hotkey_bindings().items()
                if self.hotkeys.state.get(a) == "ok"}
        self.act_toggle.setText(("暂停监控" if self.ctl.running else "开始监控")
                                + (f"\t{keys['toggle']}" if "toggle" in keys else ""))
        self.pin_menu.menuAction().setText("固定场景" + (f"\t{keys['pin']}" if "pin" in keys else ""))
        self.noise_menu.menuAction().setText(self.noise_menu.title()
                                             + (f"\t{keys['noise']}" if "noise" in keys and ok else ""))

    # ---------- 耳机降噪（托盘 / 快捷键共用） ----------
    def noise_now(self) -> str | None:
        """当前降噪档：刚发了切换、读数还没回来时以刚发的为准（连按快捷键时一档一档往下走）。"""
        if self._noise_req and time.time() - self._noise_req[1] < 3:
            return self._noise_req[0]
        return (self.devices.headset_card.info or {}).get("noise_mode")

    def set_noise(self, mode: str) -> None:
        self._noise_req = (mode, time.time())
        self.ctl.set_headset_mode(mode)

    # ---------- 全局快捷键 ----------
    def hotkey_bindings(self) -> dict[str, str]:
        return {**HOTKEY_DEFAULTS, **self.ui.get("hotkeys", {})}

    def apply_hotkeys(self) -> None:
        state = self.hotkeys.configure(self.ui.get("hotkeys_on", False), self.hotkey_bindings())
        self.settings.show_hotkey_state(state)

    def set_experimental_write(self, on: bool) -> None:
        import drivers
        drivers.EXPERIMENTAL_WRITE = bool(on) and not self.demo
        self.set_ui("experimental_write", bool(on))
        if not on and hasattr(self, "ctl") and getattr(self.ctl, "applier", None) is not None:
            threading.Thread(target=self.ctl.applier.restore_generic_polling, daemon=True).start()
        card = getattr(getattr(self, "devices", None), "other_card", None)
        if card is not None and card.info:
            card.on_info(card.info)  # 徽章换成「实验性写入」/ 换回「只读」

    def set_hotkeys_on(self, on: bool) -> None:
        self.set_ui("hotkeys_on", bool(on))
        self.apply_hotkeys()

    def set_hotkey(self, action: str, text) -> None:
        self.set_ui("hotkeys", {**self.ui.get("hotkeys", {}), action: text or ""})
        self.apply_hotkeys()

    def on_hotkey(self, action: str) -> None:
        """快捷键按下：执行 + 弹一张不抢焦点的提示（打游戏时看不到主界面，要让人知道按到了）。"""
        def tell(title: str, big: str, detail: str = "", ok: bool = True) -> None:
            self.toast.popup(title, big, detail, ok, max(2.5, self.ui["toast_seconds"]), self.ui["toast_position"])

        if action == "toggle":
            self.ctl.toggle()
            if self.ctl.running:
                tell("自动切换", "已恢复", "按前台程序切换场景")
            else:
                tell("自动切换", "已暂停", "设备已恢复成启动时的设置")
        elif action == "pin":
            if self.ctl.pinned_name:
                self._pin(None)
                tell("固定场景", "已恢复自动", "按前台程序切换场景")
            elif self.ctl.running and self.ctl.current_scene is not None:
                name = self.ctl.current_scene.name
                self._pin(name)
                tell("固定场景", f"固定在「{name}」", "再按一次恢复自动切换")
            else:
                tell("固定场景", "监控已暂停", "先恢复自动切换再固定", ok=False)
        elif action == "noise":
            info = self.devices.headset_card.info or {}
            if "error" in info or not info.get("connected"):
                tell("耳机降噪", "耳机未连接", "", ok=False)
                return
            order = ["off", "transparency", "anc"]
            cur = self.noise_now()
            nxt = order[(order.index(cur) + 1) % 3] if cur in order else "anc"
            self.set_noise(nxt)
            after = order[(order.index(nxt) + 1) % 3]
            tell("耳机降噪", NOISE_NAMES[nxt], f"再按一次：{NOISE_NAMES[after]}")

    def _rebuild_pin_menu(self) -> None:
        """只在场景列表变化（保存配置）时重建；点击菜单项时只改勾选状态，不删除正在触发的菜单项。"""
        for a in self.pin_group.actions():
            self.pin_group.removeAction(a)
            self.pin_menu.removeAction(a)
            a.deleteLater()
        self.pin_menu.clear()
        names = [None, "默认"] + [s.get("name", "") for s in self.raw.get("scene", [])]
        self.home.set_scene_names(names[2:])
        for n in names:
            a = QAction("自动（按前台程序）" if n is None else n, self.pin_menu)
            a.setCheckable(True)
            a.setData(n)
            a.setChecked(self.ctl.pinned_name == n)
            a.triggered.connect(lambda checked=False, n=n: self._pin(n))
            self.pin_group.addAction(a)
            self.pin_menu.addAction(a)
            if n is None:
                self.pin_menu.addSeparator()

    def _sync_pin_checks(self) -> None:
        for a in self.pin_group.actions():
            a.setChecked(a.data() == self.ctl.pinned_name)

    def _pin(self, name) -> None:
        self.ctl.pin(name)
        self._sync_pin_checks()
        self.home.update_mode()
        if not self.ctl.running:
            self.ctl.start()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def open_device(self, key: str) -> None:
        self.devices.open_detail(key)
        self.switchTo(self.devices)

    def open_battery(self) -> None:
        self.switchTo(self.battery)

    # ---------- 从切换记录给程序安排场景 ----------
    def open_scene(self, name: str) -> None:
        """点最近切换的一行：打开那个场景（改过名 / 删掉了就只打开场景页）。"""
        names = ["默认"] + [s.get("name", "") for s in self.raw.get("scene", [])] + [core.AUTO_GAME_NAME]
        self.switchTo(self.scenes)
        if name in names:
            self.scenes.refresh(names.index(name))

    def assign_menu(self, exe: str) -> "TrayMenu":
        """「加到场景」菜单：新建一个场景，或加到已有场景。"""
        title = self.ctl.titles.get(exe, "")
        menu = TrayMenu("", self)
        menu.add(FIF.ADD, f"新建场景「{scene_name_for(exe, title)}」", lambda: self.assign_exe(exe, None))
        scenes = self.raw.get("scene", [])
        if scenes:
            sub = TrayMenu("加到已有场景", menu)
            for i, sc in enumerate(scenes, 1):
                sub.add(None, sc.get("name", ""), lambda checked=False, i=i: self.assign_exe(exe, i))
            menu.add_submenu(FIF.GAME, sub)
        e = exe.lower()
        if e in self.auto_games and e not in (self.raw.get("auto_game") or {}).get("exclude", []):
            menu.add(FIF.REMOVE, "不是游戏（以后用「默认」）", lambda: self.mark_not_game(e))
        return menu

    auto_games: set = set()  # 这次运行里被认成游戏（用了「游戏（自动识别）」）的程序：「加到场景」菜单里多一项「不是游戏」

    def mark_not_game(self, exe: str) -> None:
        """认错了：加进「不是游戏」名单，马上生效（自动保存）。"""
        ag = self.raw.setdefault("auto_game", {})
        ag.setdefault("exclude", [])
        if exe not in ag["exclude"]:
            ag["exclude"].append(exe)
        self.auto_games = self.auto_games - {exe}
        if self.scenes._is_auto():
            self.scenes._fill_auto_tip()
        self.scenes.changed.emit()
        InfoBar.success("已记下", f"{exe.removesuffix('.exe')} 不再算游戏 · 可在 场景 › {core.AUTO_GAME_NAME} 改回",
                        duration=3000, parent=self, position=InfoBarPosition.TOP_RIGHT)

    def _note_unmatched(self, exe: str) -> None:
        """前台程序没配上任何场景（用的「默认」）：记进「新建」菜单的候选（最多 5 个，新的在前）。"""
        e = (exe or "").lower()
        mon = self.ctl.monitor
        if (not e or mon is None or self.ctl.pinned_name or (self.unmatched and self.unmatched[0] == e)
                or not assignable_exe("默认", e, False)):
            return
        if mon.cfg.match(exe, self.ctl.titles.get(exe, "")) is mon.cfg.default:
            self.unmatched = [e] + [x for x in self.unmatched if x != e][:4]

    def _assign_popup(self, exe: str, anchor: QWidget) -> None:
        self.assign_menu(exe).exec(anchor.mapToGlobal(QPoint(0, anchor.height() + 2)))

    def assign_exe(self, exe: str, index: int | None, extra=(), title: str | None = None) -> None:
        """index = None 新建场景（extra：一起放进去的其他程序）；否则加到第 index 个场景（1 起，0 是默认）。
        加完打开那个场景接着设。"""
        e = exe.lower()
        if index is None:
            if title is None:
                title = self.ctl.titles.get(exe, "")
            i, created, sonar_name = self.scenes.create_for([e, *extra], title)
            name = self.scenes.scene(i).get("name", "") if i > 0 else ""
            if not created:
                title, msg = f"{e} 已经在「{name}」里", "打开了那个场景"
            else:
                title = f"已新建场景「{name}」"
                msg = f"以后打开 {e} 就用这个场景；其他项跟随默认"
                if sonar_name:
                    msg += f"；Sonar 游戏通道自动用「{sonar_name}」"
        else:
            self.scenes.add_to(index, e)
            title, msg = f"已把 {e} 加到「{self.scenes.scene(index).get('name', '')}」", ""
        done = {e, *(norm_proc(x) for x in extra)}
        self.unmatched = [x for x in self.unmatched if x not in done]
        for x in done:
            self.home.history.mark_assigned(x)
        self.switchTo(self.scenes)
        InfoBar.success(title, msg, duration=4000, parent=self, position=InfoBarPosition.TOP_RIGHT)

    def create_scenes_for_games(self, games: list[dict]) -> list[int]:
        """游戏库里勾的游戏：一个建一个场景（名字 = 推出来的游戏名，其他项跟随默认），建完打开第一个。"""
        made: list[int] = []
        for g in games:
            i, created, _ = self.scenes.create_for([g["exe"]], name=g.get("name") or "", select=False)
            if created:
                made.append(i)
            self.unmatched = [x for x in self.unmatched if x != g["exe"]]
            self.home.history.mark_assigned(g["exe"])
        if not made:
            return made
        self.scenes.refresh(made[0])
        self.switchTo(self.scenes)
        names = "、".join(self.scenes.scene(i).get("name", "") for i in made[:3]) + ("…" if len(made) > 3 else "")
        InfoBar.success(f"已新建 {len(made)} 个场景", f"{names} · 其他项跟随默认", duration=4000, parent=self,
                        position=InfoBarPosition.TOP_RIGHT)
        return made

    def _page_changed(self, _i: int) -> None:
        self.top_nav.set_current(self.stackedWidget.currentWidget().objectName())
        self._place_chrome()
        if self.stackedWidget.currentWidget() is not self.devices:
            self.devices.show_list()  # 离开「设备」后再进来回到列表

    # ---------- 导航栏底部状态坞 ----------
    def dock_state(self) -> dict:
        """状态坞要显示的东西：监控 / 固定 / 降噪档，连着的无线设备电量，键盘配置。"""
        rows = []
        card = self.devices.active_mouse()
        b = card.battery if card is not None else None
        if card is not None and b and card.last.get("online"):
            extra = "充电中" if b.get("charging") else ""
            if not extra:
                rt = card.runtime_info()
                if rt and rt.get("remaining") is not None:
                    extra = "剩" + mouse_runtime.fmt_remaining(rt["remaining"])
            low_at = self.ui.get("low_mouse", 15)
            rows.append({"icon": "mouse", "name": "鼠标", "extra": extra, "pct": int(b["percent"]),
                         "charging": bool(b.get("charging")),
                         "low": bool(low_at) and not b.get("charging") and b["percent"] <= low_at})
        hc = self.devices.headset_card
        info = hc.info or {}
        headset = "error" not in info and bool(info.get("connected"))
        if headset and info.get("battery") is not None:
            parts = []
            if info.get("charging"):
                parts.append("充电中")
            if info.get("spare_battery") is not None:
                parts.append(f"备用 {info['spare_battery']}%")
            low_at = self.ui.get("low_headset", 25)
            rows.append({"icon": FIF.HEADPHONE, "name": "耳机", "extra": " · ".join(parts), "pct": int(info["battery"]),
                         "charging": bool(info.get("charging")),
                         "low": bool(low_at) and not info.get("charging") and info["battery"] <= low_at})
        pad = self.devices.gamepad_card.pad()
        if pad and pad.get("online") is not False:
            t = pad_texts(pad)
            if t["pct"] is not None or t["charging"]:
                rows.append({"icon": FIF.GAME, "name": "手柄", "extra": "充电中" if t["charging"] else
                             (f"配置 {t['profile']}" if t["profile"] else ""),
                             "pct": t["pct"] if t["pct"] is not None else 100, "charging": t["charging"],
                             "low": not t["charging"] and t["pct"] is not None and t["pct"] <= 20})
        confs = []
        for kc in (self.devices.keyboard_card, self.devices.rakka_card):
            ki = kc.info or {}
            if ki and "error" not in ki:
                cur = ki.get("current")
                confs.append(f"配置 {cur + 1}" if isinstance(cur, int) else "已连接")
        keys = (f"键盘 {len(confs)} 把" if len(confs) > 1 else "键盘", " · ".join(confs)) if confs else ""
        return {"running": self.ctl.running, "pinned": bool(self.ctl.pinned_name),
                "can_pin": self.ctl.running and self.ctl.current_scene is not None,
                "noise": self.noise_now(), "headset": headset, "has_noise": self.device_shown("headset"),
                "rows": rows, "keys": keys}

    def refresh_dock(self) -> None:
        if hasattr(self, "nav_dock") and self.isVisible():
            self.nav_dock.set_state(self.dock_state())

    def _dock_toggle_run(self) -> None:
        self.ctl.toggle()
        self.refresh_dock()

    def _dock_toggle_pin(self) -> None:
        if self.ctl.pinned_name:
            self._pin(None)
        elif self.ctl.running and self.ctl.current_scene is not None:
            self._pin(self.ctl.current_scene.name)
        self.update_nav_header()
        self.refresh_dock()

    def _dock_noise(self, mode: str) -> None:
        self.set_noise(mode)
        self.refresh_dock()

    def update_nav_header(self) -> None:
        """底栏左边那句话：现在用哪个场景、为什么。"""
        if not hasattr(self, "nav_dock"):  # 构造期间页面先于底栏建好
            return
        self.refresh_dock()
        scene, exe = self.home.status.scene.text(), self.home._last_exe
        if not self.ctl.running:
            text = "已暂停，轮询率回到默认场景"
        elif self.ctl.pinned_name:
            text = f"已固定在「{self.ctl.pinned_name}」，不随程序切换"
        elif scene in ("", "—"):
            text = "正在监控"
        elif exe:
            text = f"{exe} 在前台，正在用「{scene}」"
        else:
            text = f"正在用「{scene}」"
        self.nav_dock.set_status(text)
        self._place_chrome()

    def eventFilter(self, obj, e) -> bool:
        if e.type() in (QEvent.ShowToParent, QEvent.HideToParent, QEvent.Resize) and hasattr(self, "scenes") \
                and obj in (self.scenes.save_state, self.scenes.undo_btn):
            self._place_chrome()
        return super().eventFilter(obj, e)

    def _place_chrome(self) -> None:
        """标题栏里的导航（居中）、「新建场景」（只在场景页），底栏里的「已保存 / 撤销」。"""
        if not hasattr(self, "nav_dock"):
            return
        tb, nav, new = self.titleBar, self.top_nav, self.scenes.new_btn
        right = tb.width() - tb.minBtn.width() - tb.maxBtn.width() - tb.closeBtn.width() - 12
        on = self.stackedWidget.currentWidget() is self.scenes
        new.setVisible(on)
        new.setFixedWidth(max(new.sizeHint().width(), new.fontMetrics().horizontalAdvance(new.text()) + 72))
        new.move(right - new.width(), (tb.height() - new.height()) // 2)
        limit = (right - new.width() if on else right) - 8
        mark = 28 + int(wordmark_width(14)) + 16
        self.title_mark.setFixedWidth(max(mark, min(230, (tb.width() - nav.width()) // 2)))
        nav.move(max(mark, min((tb.width() - nav.width()) // 2, limit - nav.width())), 8)
        nav.raise_()
        x, used = self.nav_dock.status_end(), 0
        for w in (self.scenes.save_state, self.scenes.undo_btn):
            if w.isVisibleTo(self.nav_dock):
                w.adjustSize() if w is self.scenes.undo_btn else None
                w.move(x + used, (self.nav_dock.H - w.height()) // 2)
                used += w.width() + 6
        if self.nav_dock.reserve != used:
            self.nav_dock.reserve = used
            self.nav_dock.update()

    def _note_saved(self, *args) -> None:
        """场景改动的保存状态：显示几秒就收起来（出错的一直留着）。"""
        st = self.scenes.save_state
        st.set(*args)
        st.show()
        self._place_chrome()
        self._saved_hide.stop()
        if st.kind not in ("warn", "bad"):
            self._saved_hide.start(self.UNDO_SHOW_MS)

    def show_window(self) -> None:
        self._read_devices()  # 打开主界面时刷新一次电量
        self.present()

    def present(self) -> None:
        """显示窗口：从隐藏 / 最小化打开时按内容和屏幕重新排成最佳尺寸，用户不用自己拖窗口。"""
        fresh = not self.isVisible() or self.isMinimized()
        if fresh:  # 先按上次量到的数据定好尺寸再显示：不会先以旧的窄尺寸出现（那样左侧导航会收起来）
            g = self.best_geometry()
            self.resize(g.size())
            self.move(g.topLeft())
        self.showNormal()
        if fresh:
            self.fit_to_content()
            self._reveal()
        self.raise_()
        self.activateWindow()

    def _reveal(self) -> None:
        """从托盘 / 最小化打开时：等 Windows 自己的开窗动画播完，当前页的卡片依次飞入。"""
        self.reveal_page(self.stackedWidget.currentWidget(), delay=tk.T_OPEN_DELAY)

    def _page_parts(self, page) -> tuple | None:
        """一页里要飞入的地方：(盖哪个视口, 按哪个布局找卡片)。设备页取它里面当前那一页。"""
        if isinstance(page, DevicesPage):
            page = page.stack.currentWidget()
        if isinstance(page, ScenesPage):
            return page, page.layout()
        if hasattr(page, "view") and hasattr(page, "viewport") and page.view.layout() is not None:
            return page.viewport(), page.view.layout()
        return None

    def stop_reveal(self) -> None:
        old = getattr(self, "_reveal_overlay", None)
        if old is not None:
            try:
                old.finish()
            except RuntimeError:
                pass

    def reveal_page(self, page, delay: int = 0, parts: tuple | None = None) -> None:
        """卡片依次飞入（换页 / 换场景 / 打开窗口）。窗口没显示、系统减少动画、开着 Mica（底色对不上）时不播。
        先马上盖一层底色（新页第一次显示时还没排好版），下一轮事件循环排好了再截图开始飞入。"""
        hooks = hasattr(page, "after_reveal")
        if not tk.motion_duration(1) or self.ui.get("mica") or not self.isVisible() or self.isMinimized():
            if hooks:
                page.after_reveal()  # 不播飞入：页面自己的入场动画直接播（减少动画时直接到位）
            return
        parts = parts or self._page_parts(page)
        if parts is None:
            return
        vp, lay = parts
        self.stop_reveal()
        ov = RevealOverlay(vp, [], self._page_bg(vp), delay)
        if hooks:
            page.before_reveal()
            ov.revealed.connect(page.after_reveal)
        self._reveal_overlay = ov
        QTimer.singleShot(0, lambda: self._fill_reveal(ov, vp, lay))

    def _page_bg(self, vp: QWidget) -> QColor:
        """内容区看上去的底色 = 内容区那层半透明底叠在窗口底色上（Mica 时不播，不用管）。取右下角页边距那一点：只有底。
        遮罩从第一帧就要用它：先用窗口底色、截完图再换，换页时会暗一下。"""
        px = self.grab(QRect(vp.mapTo(self, QPoint(vp.width() - 3, vp.height() - 3)), QSize(1, 1))).toImage().pixelColor(0, 0)
        base = tk.color("bg")  # setCustomBackgroundColor 用的同一个
        a = px.alphaF()
        return QColor.fromRgbF(px.redF() * a + base.redF() * (1 - a), px.greenF() * a + base.greenF() * (1 - a),
                               px.blueF() * a + base.blueF() * (1 - a))

    def _fill_reveal(self, ov: "RevealOverlay", vp: QWidget, lay) -> None:
        try:
            if getattr(ov, "_done", False) or not vp.isVisible():
                ov.finish()
                return
        except RuntimeError:
            return
        lay.activate()  # 只排这一页（不碰其他页）
        area = vp.parentWidget()
        if isinstance(area, QScrollArea):  # 页面内容刚建好：滚动区先按新内容撑高，再排一次，否则截到的是压扁的卡片
            QApplication.sendEvent(area, QEvent(QEvent.LayoutRequest))
            lay.activate()
        targets = reveal_targets(lay, vp)
        # 把窗口里这块区域整个截下来，再按每张卡的位置裁：单独截一个控件时透明的地方会被填成白底（深色下是白框）。
        # 窗口截图里没有窗口底色，内容区那层半透明底在；底色 = 那层半透明底叠在窗口底色上。
        ov.hide()
        fades = [f for f in self.findChildren(FadeOver) if f.isVisible()]
        for f in fades:  # 正在淡掉的旧画面别拍进去
            f.hide()
        full = self.grab(QRect(vp.mapTo(self, QPoint(0, 0)), vp.size()))
        bg = self._page_bg(vp)  # 遮罩还藏着：取到的是页面自己的底色
        ov.show()
        for f in fades:
            f.show()
        dpr = full.devicePixelRatio() or 1.0
        items = []
        for w in targets:
            r = QRect(w.mapTo(vp, QPoint(0, 0)), w.size()).intersected(vp.rect())
            if r.isEmpty():
                continue
            # 按物理像素裁、按物理像素放（125% 缩放时逻辑坐标乘出来不是整数，四舍五入会让截图和真控件差零点几像素）
            x0, y0 = math.floor(r.x() * dpr), math.floor(r.y() * dpr)
            x1, y1 = math.ceil((r.x() + r.width()) * dpr), math.ceil((r.y() + r.height()) * dpr)
            pm = full.copy(QRect(x0, y0, x1 - x0, y1 - y0))
            pm.setDevicePixelRatio(dpr)
            items.append((pm, QPointF(x0 / dpr, y0 / dpr)))
        ov.setGeometry(vp.rect())
        ov.set_items(items, bg)

    def diag_devices(self) -> str:
        """导出诊断信息里的「设备.txt」：每台设备状态一行 + 各卡片最近一次读数。"""
        import diag_export
        dev = self.devices
        rows = [" · ".join(x for x in (s.get("name", ""), s.get("status", ""), f"{s.get('big', '')}{s.get('unit', '')}",
                                      s.get("sub", "")) if x and x != "—") for s in dev.specs()]
        infos: dict[str, object] = {f"鼠标 {k or '-'}": c.last for k, c in dev.mouse_cards.items()}
        infos.update({"耳机": dev.headset_card.info, "八宝 60 HE": dev.keyboard_card.info,
                      "Rakka 60 Atlas": dev.rakka_card.info})
        for name, fn in (("Shure MV7+", lambda: dev.mic_card.state()), ("手柄", lambda: dev.gamepad_card.pad())):
            try:
                infos[name] = fn()
            except Exception as e:  # noqa: BLE001
                infos[name] = {"error": str(e)}
        other = ""
        groups = (getattr(dev.other_card, "info", None) or {}).get("groups") or []
        if groups:
            try:
                import drivers
                other = drivers.diagnostics_text(groups)
            except Exception as e:  # noqa: BLE001
                other = f"（读不了：{e}）"
        return diag_export.device_text(rows, infos, other)

    def best_geometry(self, avail: QRect | None = None) -> QRect:
        """概览一屏放得下（「最近切换」按记满算，用久了也不出滚动条），不超出所在屏幕的可用区域，居中。"""
        if avail is None:
            scr = QApplication.screenAt(QCursor.pos()) or self.screen() or QApplication.primaryScreen()
            avail = scr.availableGeometry()
        m = tk.S6
        w = max(min(tk.WINDOW_W, avail.width() - 2 * m), min(self.minimumWidth(), avail.width()))
        home = self.home
        chrome_w = max(0, self.width() - home.viewport().width())
        chrome_h = max(0, self.height() - home.viewport().height())
        lay = home.view.layout()
        vw = max(200, w - chrome_w)
        need = lay.totalHeightForWidth(vw) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        hist = home.history
        if hist.rows:  # 按记满的高度留位置，免得用一会儿就要拖窗口（一条都没有时不留；新行还在长出来时也按记满算）
            if not hasattr(self, "_hist_row_h"):  # 一行的固定高度（HistoryRow 用 setFixedHeight）
                probe = HistoryRow("00:00:00", "场景", "app.exe", "1000 → 8000 Hz", 8000, False, "", hist)
                self._hist_row_h = max(probe.minimumHeight(), probe.sizeHint().height())
                probe.deleteLater()
            mg = hist.lay.contentsMargins()
            full = HistoryList.MAX * self._hist_row_h + mg.top() + mg.bottom()
            now = hist.sizeHint().height()  # 已有行的高度（卡片会伸展去占预留的位置，不能按实际高度算）
            # 「最近切换」和「今天的使用」在同一行：这一行已经按两者里高的那个算进去了
            now = max(now, home.today.sizeHint().height())
            need += max(0, full - now)
        h = max(min(need + chrome_h, avail.height() - 2 * m), min(self.minimumHeight(), avail.height()))
        r = QRect(0, 0, w, h)
        r.moveCenter(avail.center())
        return r

    def fit_to_content(self, avail: QRect | None = None) -> None:
        self._fitting = True
        try:
            for _ in range(2):  # 第一次按旧宽度量；宽度变了瓦片列数会变，再量一次
                QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
                g = self.best_geometry(avail)
                self.resize(g.size())
                self.move(g.topLeft())
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        finally:
            self._fitting = False
        self._auto_sized = True  # 用户自己拖过窗口后不再自动改尺寸，直到下次打开

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if not getattr(self, "_fitting", False) and self.isVisible():
            self._auto_sized = False
        self._place_chrome()

    def _refit_if_needed(self) -> None:
        """打开后设备读数才到（多出一行瓦片）时补一次：只在窗口还是自动尺寸、而且需要更高时（只长不缩，免得跳来跳去）。"""
        if getattr(self, "_auto_sized", False) and self.isVisible() and not self.isMaximized():
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
            if self.best_geometry().height() > self.height() + 2:
                self.fit_to_content()

    # ---------- 官网产品图（首次自动下载） ----------
    AUTO_IMAGE_NAMES = {"mouse": "鼠标", "headset": "耳机", "keyboard": "八宝 60 HE", "rakka": "Rakka 60 Atlas",
                        "mic": "Shure MV7+", "other": "其他外设"}

    def _auto_image(self, target: str, variant: str = "", source: str = "") -> None:
        """设备第一次被识别到时，从官网下一张产品图（受设置开关控制；每个目标只自动下一次；用户自己选过图不覆盖）。
        target：headset / keyboard / rakka / mic / mouse:<设备ID>（每只鼠标各自一张）/ other:<设备标识>（其他外设）。
        variant：鼠标是款式（medium / mini / handle / "model:<型号名>"），其他外设是官网商品页。
        取不到（没联网、官网改版、解不了码）只记日志，界面保持插画 / 图标，下次启动再试。"""
        if self.ctl.demo:  # 演示设备不是真的：不联网、不往数据目录里存图
            return
        stem = image_stem(target)
        if (not self.ui.get("official_images") or target in self.ui.get("auto_image_done", [])
                or target in self._auto_img_busy or custom_device_image(stem) is not None):
            return
        self._auto_img_busy.add(target)
        kind, bridge = source or target.partition(":")[0], self.img_bridge  # source：图片来源和 target 前缀不同时（龙鳞 → rog）

        def work():
            try:
                import product_images
                pick = product_images.auto_pick(product_images.candidates(kind, variant))
                img = product_images.prepare_image(product_images.get_image(pick["full"]))
                bridge.ready.emit(target, img)
            except Exception as e:  # noqa: BLE001
                bridge.ready.emit(target, e)
        threading.Thread(target=work, daemon=True, name="auto-image").start()

    def _fetch_logo(self, brand: str) -> None:
        """后台下一个品牌的官网 logo（每次启动每个品牌只试一次；和产品图同一个开关；演示模式不下）。"""
        if self.ctl.demo or not self.ui.get("official_images") or brand in self._logo_tried:
            return
        self._logo_tried.add(brand)
        bridge = self.img_bridge

        def work():
            import brand_logos
            ok = brand_logos.download(DATA_DIR, brand) is not None
            try:
                bridge.logo.emit(brand, ok)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="brand-logo").start()

    def _on_logo(self, brand: str, ok: bool) -> None:
        if not ok:
            log.info("品牌 logo 没下到：%s（显示品牌名，下次启动再试）", brand)
            return
        for w in self.findChildren(ShowTile) + self.findChildren(HeroPanel):
            w.update()

    def _on_auto_image(self, target: str, img) -> None:
        self._auto_img_busy.discard(target)
        kind, _, key = target.partition(":")
        if isinstance(img, Exception):
            log.info("自动下载%s官网图片失败：%s", self.AUTO_IMAGE_NAMES.get(kind, kind), img)
            return
        stem = image_stem(target)
        if custom_device_image(stem) is None:  # 下载期间用户自己选了图就不覆盖
            save_device_image(stem, img)
            DeviceArt.reload_stem(stem)
            card = {"headset": self.devices.headset_card, "keyboard": self.devices.keyboard_card,
                    "rakka": self.devices.rakka_card, "mic": self.devices.mic_card}.get(kind)
            if kind == "mouse":
                card = self.devices.mouse_cards.get(key or None)
            if card is not None:
                card.reset_btn.show()
            if kind == "other":
                self.devices.other_card.refresh_images()
        self.set_ui("auto_image_done", list(self.ui.get("auto_image_done", [])) + [target])

    def _auto_other_images(self) -> None:
        """「其他外设」里认出型号的（CATALOG 里有官网商品页的）：第一次看到时下一张产品图。"""
        import product_images
        for g in self.devices.other_card.peripherals():
            names = other_device_names(g)
            prod = product_images.catalog_match(g.get("brand", ""), names)
            if prod is not None:
                self._auto_image(other_target(g), product_images.other_variant(prod, names))

    def _on_gamepad_info(self, info: dict) -> None:
        if "error" in info:
            return
        pad = self.devices.gamepad_card.pad()
        if pad and pad.get("fd"):  # 读到过飞智手柄：场景页给它留板载配置卡
            self.mark_seen("flydigi")
        self._connected("gamepad", pad is not None and pad.get("online") is not False,
                        lambda: self._gamepad_spec(self.devices.gamepad_card.pad() or {}))
        self._pad_low(pad)

    def _pad_low(self, pad: dict | None) -> None:
        """手柄电量到提醒值时弹一次（和耳机一样）；充电或电量回升后重新计。读不到电量时不动。"""
        if not pad or pad.get("online") is False:
            return
        pct, charging = pad_battery(pad)
        thr = int(self.ui.get("low_pad", 20) or 0)
        if charging or not thr or (pct is not None and pct > thr):
            self._pad_low_notified = False
        elif pct is not None and pct <= thr and not getattr(self, "_pad_low_notified", False):
            self._pad_low_notified = True
            rt = self.devices.gamepad_card.runtime_info()
            left = (rt or {}).get("remaining")
            detail = f"还能用{mouse_runtime.fmt_remaining(left)}" if left else "请及时充电"
            self.toast.popup(f"{pad_full_name(pad)}电量低", f"{pct}%", detail, False,
                             max(5.0, self.ui["toast_seconds"]), self.ui["toast_position"])

    def _gamepad_spec(self, d: dict) -> dict:
        t = pad_texts(d)
        state = [("已连接", "ok", "", True)]
        if t["profile"]:
            state.append((f"配置 {t['profile']}" + (f" · {t['profile_name']}" if t["profile_name"] else ""), "neutral"))
        state.append((t["mode"] or t["conn"], "neutral"))
        if t["charging"]:
            state.insert(1, ("充电中", "ok"))
        elif t["level"] and t["pct"] is None:
            state.append((f"电量{t['level']}", "neutral"))
        rings = [("电量", t["pct"], False)] if t["pct"] is not None else []
        return {"kind": "gamepad", "stem": "gamepad", "name": pad_full_name(d), "state": state, "rings": rings}

    def _on_other_devices(self, info: dict) -> None:
        st = self.devices.mic_card.state()
        ok = st is not None and "error" not in st
        self._connected("mic", ok, lambda: self._mic_spec(self.devices.mic_card.state() or {}))
        if ok:
            self._auto_image("mic")
        if "error" not in info:
            self._auto_other_images()

    # ---------- 鼠标信息 ----------
    def raw_mouse_id(self, d: dict) -> str:
        """按接收器识别（接收器有序列号用序列号，否则按 USB 口）；
        同一个口轮流插不同接收器时，由卡片上的「当前连接」手动指定是哪只。"""
        key = d.get("key", "")
        if not key:
            return key
        self._undo_fingerprint(key)
        uid = d.get("uid")
        last = self.ui.get("key_last_uid", {})
        if uid:  # 鼠标本身的编号：换接收器 / 插数据线都不变（最可靠）
            new = f"uid-{uid}"
            if d.get("legacy_uid") and d["legacy_uid"] != uid:
                self._adopt_rog_serial(f"uid-{d['legacy_uid']}", new)
            if last.get(key) != uid:
                self.set_ui("key_last_uid", {**last, key: uid})
            self._adopt_legacy(key, d, new)
            return new
        if last.get(key):  # 鼠标休眠读不到编号：沿用这个接收器 / 数据线上次连着的那只
            return f"uid-{last[key]}"
        if d.get("wired"):
            return key
        return self.ui.get("dongle_assign", {}).get(key, key)

    def _adopt_rog_serial(self, old: str, new: str) -> None:
        """龙鳞以前按「型号 + 接收器序列号」认，读得到鼠标自己的序列号后改用它：名字、款式、图片、续航记录挪过去（只挪一次）。"""
        done = set(self.ui.get("rog_migrated", []))
        if old in done:
            return
        for field in ("mouse_names", "mouse_products"):
            m = dict(self.ui.get(field, {}))
            if old in m and new not in m:
                m[new] = m.pop(old)
                self.set_ui(field, m)
        if custom_device_image(f"mouse_{new}") is None and (p := custom_device_image(f"mouse_{old}")) is not None:
            p.replace(DATA_DIR / f"mouse_{new}_image{p.suffix}")
        rt = getattr(self.ctl, "runtime", None)
        if rt is not None:
            rt.rename(old, new)
        self.set_ui("rog_migrated", sorted(done | {old}))
        log.info("龙鳞改用鼠标自己的序列号：%s 的名字 / 图片 / 续航记录已迁到 %s", old, new)

    def _adopt_legacy(self, key: str, d: dict, new: str) -> None:
        """旧版本按接收器 / 手动指定保存的名字、款式、图片 → 迁到鼠标编号上（每份只迁一次）。"""
        old = (self.ui.get("mouse_alias", {}).get(key, key) if d.get("wired")
               else self.ui.get("dongle_assign", {}).get(key, key))
        if old == new:
            return
        names = dict(self.ui.get("mouse_names", {}))
        if old in names and new not in names:
            names[new] = names.pop(old)
            self.set_ui("mouse_names", names)
            prods = dict(self.ui.get("mouse_products", {}))
            if old in prods and new not in prods:
                prods[new] = prods.pop(old)
                self.set_ui("mouse_products", prods)
            if custom_device_image(f"mouse_{new}") is None and (p := custom_device_image(f"mouse_{old}")) is not None:
                p.replace(DATA_DIR / f"mouse_{new}_image{p.suffix}")
            log.info("已把 %s 的名字 / 图片迁移到鼠标编号 %s", old, new)
        for field in ("dongle_assign", "mouse_alias"):  # 有了鼠标编号，手动指定不再需要
            m = dict(self.ui.get(field, {}))
            if m.pop(key, None) is not None:
                self.set_ui(field, m)

    def _undo_fingerprint(self, key: str) -> None:
        """3.0 曾按「型号 + 固件」识别（固件相同时会把两只鼠标当成一只），把那时的设置迁回接收器上。"""
        last = dict(self.ui.get("dongle_last", {}))
        fp = last.pop(key, None)
        if not fp:
            return
        self.set_ui("dongle_last", last)
        for field in ("mouse_names", "mouse_products"):
            m = dict(self.ui.get(field, {}))
            if fp in m:
                v = m.pop(fp)  # 3.0 的记录不再使用，迁移后删除（避免下拉框里出现重复的名字）
                m.setdefault(key, v)
                self.set_ui(field, m)
        if (p := custom_device_image(f"mouse_{fp}")) is not None:
            if custom_device_image(f"mouse_{key}") is None:
                p.replace(DATA_DIR / f"mouse_{key}_image{p.suffix}")
            else:
                p.unlink()

    def assign_dongle(self, dongle_key: str, ident: str | None) -> None:
        """「当前连接」：指定这个接收器现在连的是哪只鼠标。"""
        assign = dict(self.ui.get("dongle_assign", {}))
        if ident and ident != dongle_key:
            assign[dongle_key] = ident
        else:
            assign.pop(dongle_key, None)
        self.set_ui("dongle_assign", assign)
        last = getattr(self, "_last_mouse_info", None)
        if last and last.get("devices"):
            self.home.on_mouse_info(last)
            self._on_mouse_info(last)

    def ident(self, d: dict) -> str:
        """设备信息 → 卡片身份（用户在「这是」里指定过的话用指定的那只）。"""
        raw = self.raw_mouse_id(d)
        return self.ui.get("mouse_alias", {}).get(raw, raw)

    def mouse_name(self, d: dict) -> str:
        return self.ui.get("mouse_names", {}).get(self.ident(d), "") or (
            f"{d['brand']} {d.get('model')}"
            if d.get("brand") in ("ROG", "Razer") and d.get("model") else "鼠标")

    def _on_mouse_info(self, info: dict) -> None:
        self._last_mouse_info = info
        devices = info.get("devices") or []
        self.note_mouse_rates(devices)
        visible, _ = split_mice(devices)
        lines = []
        capped: set[str] = set()   # 这次读到电量、低于提醒值的鼠标
        seen: set[str] = set()     # 这次读到电量的鼠标
        for d in devices:
            if "error" in d or d.get("online") is None:
                continue
            key = self.ident(d)
            if d not in visible:  # 没在用的只在托盘提示里列电量，不自动下图 / 不提醒
                b = d.get("battery")
                if b:
                    lines.append(f"{self.mouse_name(d)}：{b['percent']}%" + ("（充电中）" if b["charging"] else ""))
                continue
            remembered = self.ui.get("mouse_products", {}).get(key)
            # 没选过款式：按鼠标读出来的型号名在 Pulsar 官网找（X2H、限定款等也能配上）；ROG 还没有官网图来源
            if d.get("brand", "Pulsar") == "Pulsar":
                self._auto_image(f"mouse:{key}", remembered or "model:" + str(d.get("model") or "X2 CrazyLight"))
            elif d.get("brand") == "ROG" and str(key).startswith("uid-"):  # 龙鳞：华硕 ROG 官网（认出鼠标编号后才下，图跟着编号走）
                self._auto_image(f"mouse:{key}", "model:" + str(d.get("model") or ""), source="rog")
            elif d.get("brand") == "Razer" and str(key).startswith("uid-"):  # 雷蛇：razer.com 商品页
                self._auto_image(f"mouse:{key}", "model:" + str(d.get("model") or ""), source="razer")
            b = d.get("battery") if d.get("online") else None
            if not b:
                continue
            name = self.mouse_name(d)
            lines.append(f"{name}：{b['percent']}%" + ("（充电中）" if b["charging"] else ""))
            seen.add(key)
            if self._mouse_low(d, key, name, b):
                capped.add(key)
        # 这次没读到电量的（休眠、读数出错）沿用上次的判断，免得封顶反复开关；换去用别的鼠标了就不再算
        idle = {self.ident(d) for d in devices if "error" not in d and d.get("online") is not None and d not in visible}
        self._capped_keys = capped | (self._capped_keys - seen - idle)
        cap = int(self.ui.get("low_cap") or 0)
        self.ctl.set_polling_cap(cap if cap and self._capped_keys else None, quiet=True)
        self._battery_text = "\n".join(lines)
        self._update_tray_tip()
        for d in devices:
            if "error" in d or d.get("online") is None or d.get("wired") or d not in visible:
                continue
            key = self.ident(d)
            self._connected(f"mouse:{key}", bool(d.get("online")), lambda d=d, key=key: self._mouse_spec(d, key))

    def _mouse_low(self, d: dict, key: str, name: str, b: dict) -> bool:
        """正在用的无线鼠标读到电量：低于提醒值时提醒一次（带续航预测）。
        返回这只鼠标现在算不算「低电量」（给轮询率封顶用）：提醒值 ~ 提醒值 + 5 之间沿用上次的判断，免得来回跳。"""
        thr = int(self.ui.get("low_mouse", 15) or 0)
        pct = b["percent"]
        if b["charging"] or not thr or pct > thr + 5:
            self._low_notified_keys.discard(key)
            return False
        if pct > thr:
            return key in self._capped_keys
        if key not in self._low_notified_keys:
            self._low_notified_keys.add(key)
            self.toast.popup(f"{name}电量低", f"{pct}%", self._mouse_low_detail(d, key, pct), False,
                             max(5.0, self.ui["toast_seconds"]), self.ui["toast_position"])
        return True

    def _mouse_low_detail(self, d: dict, key: str, pct: int) -> str:
        """低电量提示的小字：会封顶就说降到多少、还能用多久；否则「按 8K 还能用约 2 小时 · 降到 1K 约 6 小时」。"""
        cap = int(self.ui.get("low_cap") or 0)
        rate = d.get("polling_rate") or self.ctl.current_rate
        table = self.ctl.runtime.rate_table(key)
        scene = self.ctl.current_scene
        managed = self.ctl.running and scene is not None and scene.settings.get("polling_rate")
        if cap and managed and int(scene.settings["polling_rate"]) > cap:
            hint = mouse_runtime.low_battery_hint(pct, cap, table, alt=0)
            # 提示卡窄：按意思分两行，不让「约 5 小时」被折断
            return f"轮询率临时降到 {rate_label(cap)}，充电后恢复" + (f"\n{hint}" if hint else "")
        card = self.devices.mouse_cards.get(key)
        rt = card.runtime_info() if card is not None else None
        hint = mouse_runtime.low_battery_hint(pct, rate, table, (rt or {}).get("remaining"))
        return hint or "请及时充电"

    def _mouse_spec(self, d: dict, key: str) -> dict:
        b = d.get("battery") or {}
        card = self.devices.mouse_cards.get(key)
        r = d.get("polling_rate")
        return {"kind": "mouse", "stem": card.art.stem if card else "mouse", "name": self.mouse_name(d),
                "state": [("已连接", "ok", "", True)] + ([(f"{r} Hz", "neutral")] if r else []),
                "rings": [("电量", b.get("percent"), bool(b.get("charging")))]}

    def switchTo(self, interface):
        # 换页：页面里的卡片依次飞入（Win11「设置」的感觉）
        old = self.stackedWidget.currentWidget()
        changed = old is not interface
        for f in self.findChildren(FadeOver):  # 连着换页：上一次还没淡完的不要了
            discard(f)
        shot = FadeOver.take(old) if changed and old is not None else None
        self.stackedWidget.setCurrentWidget(interface)
        if changed:  # 旧页先淡掉一拍，新内容再进来，不叠在一起
            self.reveal_page(interface, delay=tk.T_FAST if shot is not None else 0)
            page = getattr(interface, "stack", None)
            back = getattr(page.currentWidget() if page is not None else interface, "back", None)
            if shot is not None and isinstance(back, PanelBack):
                back.enter()
        if shot is not None:  # 旧页快速淡掉，不是一下子变空白
            FadeOver(self.stackedWidget, shot, quick=True)

    def _read_presence(self) -> None:
        self.ctl.read_mouse()
        QTimer.singleShot(400, self.ctl.read_headset)
        if self.devices.mic_card.state() is not None and self.isVisible():
            QTimer.singleShot(800, self.ctl.scan_devices)  # 只在窗口开着时：瓦片 / 详情显示麦克风的最新读数
        if self.devices.gamepad_card.pad() is not None:
            QTimer.singleShot(1000, self.ctl.read_gamepads)  # 接收器插着时手柄开机 / 关机没有插拔消息

    def _connected(self, key: str, now: bool, spec_fn) -> None:
        """设备从「没连上」变成「连上」时弹设备提示。第一次看到（刚启动）只记录。"""
        before = self._conn.get(key)
        self._conn[key] = now
        if now and before is False:
            self.ctl.hotplug()  # 无线设备开机 / 唤醒没有插拔消息：当成插上，之前没设上的项马上补
        if now and before is False and self.ui.get("device_toast", True):
            spec = spec_fn()
            if spec:
                self.device_toast.show_device(spec, max(4.0, self.ui["toast_seconds"]),
                                              self.ui["toast_position"], avoid=self.toast)

    def _on_devchange(self) -> None:
        self.ctl.hotplug()
        self._read_devices()

    def _read_devices(self) -> None:
        self.ctl.read_mouse()
        QTimer.singleShot(300, self.ctl.read_headset)
        QTimer.singleShot(600, self.ctl.read_keyboard)
        QTimer.singleShot(900, self.ctl.read_rakka)
        QTimer.singleShot(1200, self.ctl.scan_devices)
        QTimer.singleShot(1400, self.ctl.read_gamepads)

    def _on_headset_info(self, info: dict) -> None:
        if "error" not in info:
            self.mark_seen("headset")  # 基座插着就算（耳机关着也一样）
            self._auto_image("headset")
        self._connected("headset", bool(info.get("connected")) and "error" not in info,
                        lambda: self._headset_spec(info))
        pct = info.get("battery") if info.get("connected") else None
        self._headset_text = (f"耳机：{pct}%" + ("（充电中）" if info.get("charging") else "")) if pct is not None else ""
        self._update_tray_tip()
        if pct is None:
            return
        thr = int(self.ui.get("low_headset", 13) or 0)  # 耳机电量是 8 档：13 = 最后一档
        if info.get("charging") or not thr or pct > thr + 12:
            self._hs_low_notified = False
        elif pct <= thr and not self._hs_low_notified:
            self._hs_low_notified = True
            spare = info.get("spare_battery")
            rt = self.devices.headset_card.runtime_info()
            left = (rt or {}).get("remaining")
            bits = ([f"还能用{mouse_runtime.fmt_remaining(left)}"] if left else []) + \
                   ([f"备用电池 {spare}%，可以换上"] if spare else [] if left else ["请及时充电或更换电池"])
            self.toast.popup("耳机电量低", f"{pct}%", " · ".join(bits), False,
                             max(5.0, self.ui["toast_seconds"]), self.ui["toast_position"])

    def _on_keyboard_seen(self, stem: str, name: str, info: dict) -> None:
        ok = "error" not in info
        if ok:
            self.mark_seen(stem)
        self._connected(stem, ok, lambda: self._keyboard_spec(info, name, stem))
        if ok:
            self._auto_image(stem)

    def _headset_spec(self, info: dict) -> dict:
        rings = [("耳机", info.get("battery"), bool(info.get("charging")))]
        if info.get("spare_battery") is not None:
            rings.append(("备用电池", info.get("spare_battery"), False))
        state = [("已连接", "ok", "", True)]
        if info.get("noise_mode") in NOISE_NAMES:
            state.append(("降噪 " + NOISE_NAMES[info["noise_mode"]], "neutral"))
        return {"kind": "headset", "stem": "headset", "name": "Arctis Nova Pro", "state": state, "rings": rings}

    def _mic_spec(self, st: dict) -> dict:
        state = [("已连接", "ok", "", True), (mic_status(st), "neutral")]
        if st.get("mute") == 1:
            state.append(("已静音", "warn"))
        elif st.get("denoiser") == 1:
            state.append(("降噪开", "accent"))
        return {"kind": "mic", "stem": "mic", "name": "Shure MV7+", "state": state, "rings": []}

    def _keyboard_spec(self, info: dict, name: str, stem: str) -> dict:
        cur, names = info.get("current"), info.get("names") or []
        state = [("已连接", "ok", "", True), ("有线", "neutral")]
        if isinstance(cur, int):
            nm = names[cur] if cur < len(names) and names[cur] else ""
            state.append((f"配置 {cur + 1}" + (f" {nm}" if nm else ""), "accent"))
        return {"kind": "keyboard", "stem": stem, "name": name, "state": state, "rings": []}

    def test_device_toast(self) -> None:
        info = self.devices.headset_card.info or {}
        if not info.get("connected"):
            info = {"connected": True, "battery": 75, "spare_battery": 100, "noise_mode": "anc"}
        self.device_toast.show_device(self._headset_spec(info), max(4.0, self.ui["toast_seconds"]),
                                      self.ui["toast_position"], avoid=self.toast)

    def _update_tray_tip(self, scene_line: str | None = None) -> None:
        if scene_line is not None:
            self._scene_line = scene_line
        lines = [APP_NAME, getattr(self, "_scene_line", "")]
        if self._battery_text:
            lines.append(self._battery_text)
        if getattr(self, "_headset_text", ""):
            lines.append(self._headset_text)
        self.tray.setToolTip("\n".join(x for x in lines if x))

    def open_measure(self) -> None:
        MeasureDialog(self).exec()

    def start_raw_input(self, cb) -> None:
        import ctypes
        from ctypes import wintypes

        class RAWINPUTDEVICE(ctypes.Structure):
            _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                        ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]
        dev = RAWINPUTDEVICE(0x01, 0x02, 0x00000100, wintypes.HWND(int(self.winId())))  # 鼠标, RIDEV_INPUTSINK
        if not ctypes.windll.user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev)):
            log.error("注册 Raw Input 失败")
            return
        self._raw_dev_type = RAWINPUTDEVICE
        self._raw_cb = cb

    def stop_raw_input(self) -> None:
        if self._raw_cb is None:
            return
        import ctypes
        dev = self._raw_dev_type(0x01, 0x02, 0x00000001, None)  # RIDEV_REMOVE
        ctypes.windll.user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev))
        self._raw_cb = None

    def nativeEvent(self, eventType, message):
        if IS_WIN and hasattr(self, "_devchange"):  # Windows 在 __init__ 期间就会调这里
            from ctypes import wintypes
            if wintypes.MSG.from_address(int(message)).message == 0x0219:  # WM_DEVICECHANGE：插拔了设备
                self._devchange.start()  # 等驱动就绪再读（只读），连上了就弹设备提示
        if self._raw_cb is not None:
            import ctypes
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x00FF:  # WM_INPUT
                # 无符号字节：设备句柄里有 ≥0x80 的字节（如雷蛇鼠标），c_byte 会变负数、bytes() 报错
                hdr = (ctypes.c_ubyte * 24)()
                size = wintypes.UINT(24)
                try:
                    if ctypes.windll.user32.GetRawInputData(wintypes.HANDLE(msg.lParam), 0x10000005, hdr,
                                                            ctypes.byref(size), 24) > 0:  # RID_HEADER
                        hdev = raw_mouse_handle(bytes(hdr))
                        if hdev is not None:
                            self._raw_cb(hdev)
                except Exception:  # 每个鼠标事件都会进来，出错只记一次日志，不能每次弹错误框
                    if not getattr(self, "_raw_err_logged", False):
                        self._raw_err_logged = True
                        log.exception("Raw Input 解析失败")
        return super().nativeEvent(eventType, message)

    def _on_running(self, running: bool) -> None:
        self.act_toggle.setText("暂停监控" if running else "开始监控")
        self.tray_menu.set_icon(self.act_toggle, FIF.PAUSE if running else FIF.PLAY)
        self.tray.setIcon(make_icon(themeColor(), paused=not running))
        if not running:
            self.act_status.setText("已暂停")
            self._update_tray_tip("已暂停")
            self.scenes.set_active(None)

    # ---------- 切换提示 ----------
    def _on_switch(self, scene, exe: str, results: list) -> None:
        if scene.name == core.AUTO_GAME_NAME and exe:
            self.auto_games = self.auto_games | {exe.lower()}
        self.mic_check.on_switch(scene, exe)
        self.scenes.set_active(scene.name)
        poll = next((r for r in results if r["key"] == "polling_rate"), None)
        rate = scene.settings.get("polling_rate")
        self.act_status.setText(f"{scene.name} · {rate} Hz" if rate else scene.name)
        self._update_tray_tip(f"场景：{scene.name}\n轮询率：{rate} Hz")
        if any(r["key"] == "polling_rate" and r["ok"] for r in results):
            QTimer.singleShot(1500, self.ctl.read_mouse)  # 接收器上换了鼠标时，卡片跟着更新
        if any(r["key"] in ("noise_mode", "sonar_configs") and r["ok"] for r in results):
            QTimer.singleShot(500, self.ctl.read_headset)  # 刷新卡片上的降噪模式 / Sonar 配置
        if any(r["key"] == "keyboard_profile" and r["ok"] for r in results):
            QTimer.singleShot(400, self.ctl.read_keyboard)  # 刷新键盘当前配置
        if any(r["key"] == "rakka_profile" and r["ok"] for r in results):
            QTimer.singleShot(500, self.ctl.read_rakka)
        if any(r["key"] == "pad_profile" and r["ok"] for r in results):
            QTimer.singleShot(500, self.ctl.read_gamepads)
        if any(r["key"] in core.MIC_KEYS and r["ok"] for r in results):
            QTimer.singleShot(600, self.ctl.scan_devices)  # 刷新 MV7+ 瓦片 / 详情
        if self.ctl.quiet_switch:  # 低电量封顶引起的重新应用：低电量提示已经说明了，不再弹「已切换」
            self.ctl.quiet_switch = False
            if all(r["ok"] for r in results):
                return
        if not results or not self.ui["toast"]:
            return
        failed = [r for r in results if not r["ok"]]
        # 指针速度 / 指针精确度优先级最低：提示卡上不显示（12-01 用户要求，和概览、切换记录一致）
        names = {"noise_mode": "耳机", "ime_mode": "输入法",
                 "keyboard_profile": "八宝", "rakka_profile": "Rakka", "pad_profile": "手柄",
                 "mic_monitor_mix": "麦克风监听",
                 "mic_auto_level": "麦克风自动电平", "mic_gain": "麦克风增益", "mic_denoiser": "麦克风降噪",
                 "mic_compressor": "压缩器", "mic_limiter": "限幅器", "mic_high_pass": "低切",
                 "mic_playback": "电脑声音", "mic_tone": "音色", "mic_popper": "防喷罩",
                 "mic_reverb_output": "混响输出", "mic_reverb_monitor": "耳机混响",
                 "mic_reverb_type": "混响类型", "mic_reverb_intensity": "混响强度"}
        rows: list[tuple[str, str]] = []
        for r in results:
            if r["key"] in names and r["ok"]:
                v = r["new"]
                if r["key"] == "noise_mode":
                    v = NOISE_NAMES.get(v, v)
                elif r["key"] == "ime_mode":
                    v = IME_NAMES.get(v, v)
                if r["key"] == "keyboard_profile":
                    kn = self.devices.keyboard_card.names()
                    v = (kn[v - 1] if 1 <= v <= 4 and kn[v - 1] else f"配置 {v}")
                elif r["key"] == "rakka_profile":
                    kn = self.devices.rakka_card.names()
                    v = (kn[v - 1] if 1 <= v <= 6 and kn[v - 1] else f"配置 {v}")
                elif r["key"] == "pad_profile":
                    v = (PAD_NAMES[v - 1] if 1 <= v <= len(PAD_NAMES) and PAD_NAMES[v - 1] else f"配置 {v}")
                elif r["key"] == "mic_monitor_mix":
                    v = f"{v}%"
                elif r["key"] == "mic_gain":
                    v = f"{v:g} dB"
                elif r["key"] == "mic_compressor":
                    v = {"off": "关", "light": "轻", "medium": "中", "heavy": "重"}.get(v, v)
                elif r["key"] == "mic_high_pass":
                    v = "关" if v == 0 else f"{v} Hz"
                elif r["key"] == "mic_playback":
                    v = f"{v}%"
                elif r["key"] == "mic_tone":
                    v = tone_text(v)
                elif r["key"] == "mic_reverb_type":
                    v = REVERB_TYPE_NAMES.get(v, v)
                label, v = names[r["key"]], ('开' if v else '关') if isinstance(v, bool) else str(v)
                if r["key"].startswith("mic_"):  # 类别列只写「麦克风」，具体哪项放右边
                    item = label.removeprefix("麦克风") or label
                    label, v = "麦克风", f"{item} {v}"
                rows.append((label, v))
        if any(r["key"] == "sonar_configs" and r["ok"] for r in results) and self.ctl.applier is not None:
            import sonar as _s
            changed = self.ctl.applier.last_sonar_changed or {}
            if changed:
                rows.extend((f"{_s.channel_name(v)}音效", n) for v, n in changed.items())

        dpi = next((r for r in results if r["key"] == "dpi" and r["ok"]), None)
        dpi_old, dpi_new = (self.ctl.applier.last_dpi if self.ctl.applier is not None else None) or (None, None)
        if poll and poll["ok"] and poll["old"]:
            rate_txt = f"{poll['old']} → {poll['new']} Hz"
        elif dpi and dpi_new and dpi_old and dpi_old != dpi_new:  # 轮询率没变、DPI 变了：大字放 DPI（速度模糊换数）
            rate_txt, dpi = f"{dpi_old} → {dpi_new} DPI", None
        else:
            rate_txt = f"{rate} Hz" if rate else scene.name
        if dpi and dpi_new:
            rows.append(("DPI", f"{dpi_new}" + ("（恢复原值）" if dpi["new"] == core.DPI_ORIGINAL else "")))
        if exe:
            rows.append(("程序", exe))
        elif self.ctl.pinned_name:
            rows.append(("来源", "手动固定"))
        if failed:
            self.toast.popup(f"切换到「{scene.name}」", "轮询率设置失败" if poll and not poll["ok"] else rate_txt,
                             "；".join(r["error"] or "" for r in failed)[:140], False,
                             max(4.0, self.ui["toast_seconds"]), self.ui["toast_position"])
        else:
            self.toast.popup(f"已切换到「{scene.name}」", rate_txt, rows, True,
                             self.ui["toast_seconds"], self.ui["toast_position"], self._active_stem())

    def _on_retry(self, scene, results: list) -> None:
        """之前没设上的项后来补上了（耳机后开机、GG 后启动、写入失败重试成功）：刷新读数，弹一张小提示。"""
        if any(r["key"] in ("noise_mode", "sonar_configs") and r["ok"] for r in results):
            QTimer.singleShot(500, self.ctl.read_headset)
        if any(r["key"] == "keyboard_profile" and r["ok"] for r in results):
            QTimer.singleShot(400, self.ctl.read_keyboard)
        if any(r["key"] == "rakka_profile" and r["ok"] for r in results):
            QTimer.singleShot(500, self.ctl.read_rakka)
        if any(r["key"] == "pad_profile" and r["ok"] for r in results):
            QTimer.singleShot(500, self.ctl.read_gamepads)
        if any(r["key"] in core.MIC_KEYS and r["ok"] for r in results):
            QTimer.singleShot(600, self.ctl.scan_devices)
        if not self.ui["toast"]:
            return
        poll = next((r for r in results if r["key"] == "polling_rate" and r["ok"]), None)
        bits = [t[0].removeprefix("已补上 · ") for t in self.home.fixed_items(results)]
        n = len(bits) + (1 if poll else 0)
        if not n:
            return
        # 大字用数字字体：只放轮询率；没补轮询率时不放大字，项数写进标题
        title = f"已补上「{scene.name}」的设置" if poll else f"已补上「{scene.name}」的 {n} 项设置"
        show = lambda: self.toast.popup(title, f"{poll['new']} Hz" if poll else "",  # noqa: E731
                                        " · ".join(bits), True, self.ui["toast_seconds"], self.ui["toast_position"])
        if self.device_toast.isVisible():  # 设备刚开机时设备卡片正显示着：等它收起再弹，不叠在一起
            QTimer.singleShot(int(max(4.0, self.ui["toast_seconds"]) * 1000) + 400, show)
        else:
            show()

    def _active_stem(self) -> str | None:
        card = self.devices.active_mouse()
        return card.art.stem if card else None

    def _make_toasts(self) -> None:
        """按设置建提示卡 / 设备连接卡片。材质（半透明窗口）只能在建窗口前定，所以改了设置就整个重建。"""
        for old in (self.toast, self.device_toast):
            if old is not None:
                old.timer.stop()
                old.anim.stop()
                old.close()
                old.deleteLater()
        mat, op = self.ui.get("toast_material", "液态玻璃"), self.ui.get("toast_opacity", 0.35)
        if mat != "不透明" and not transparency_enabled():
            mat = "不透明"  # Windows 关了「透明效果」：尊重系统的降低透明度，玻璃变实心
        size = self.ui.get("toast_size", "标准")
        self.toast = Toast(size, mat, op)
        self.device_toast = DeviceToast(size, mat, op)  # 设备连接卡片也跟着尺寸走

    def set_toast_look(self, key: str, value, preview: bool = True) -> None:
        """设置页改了提示卡大小 / 材质 / 透明度：存下来、重建，再弹一张预览。"""
        self.set_ui(key, value)
        self._make_toasts()
        if preview:
            self.test_toast()

    def _on_ime(self, exe: str, mode: str) -> None:
        """同一场景里换了窗口、输入法跟着切了：弹一张短提示，大字「中 / EN / US」（FlowIME 的浮层）。
        切场景时不走这里：「已切换」提示里已经写着输入法。"""
        if not (self.ui["toast"] and self.ui.get("ime_toast", True)):
            return
        self.toast.popup(f"输入法：{IME_NAMES.get(mode, mode)}", IME_SHORT.get(mode, mode),
                         (exe or "").removesuffix(".exe"), True, min(1.5, self.ui["toast_seconds"]),
                         self.ui["toast_position"])

    def test_ime_toast(self) -> None:
        self.toast.popup("输入法：英文", "EN", "Code", True, min(1.5, self.ui["toast_seconds"]),
                         self.ui["toast_position"])

    def test_toast(self) -> None:
        self.toast.popup("已切换到「FPS 竞技」", "1000 → 4000 Hz",
                         [("耳机", "主动降噪"), ("输入法", "美式键盘"), ("程序", "cs2.exe")], True,
                         self.ui["toast_seconds"], self.ui["toast_position"], self._active_stem())

    def _on_mic_check(self, info: dict) -> None:
        """进游戏自动检查麦克风有结论了：结果放进 MV7+ 详情的「通话链路检测」，有问题才弹提示。"""
        import mic_test
        res = self.devices.mic_card.chain.show_auto(info)
        alert = mic_test.auto_alert(res, info["same"])
        log.info("自动检查麦克风（%s）：%s", info["scene"], " · ".join(b[0] for b in res["badges"]))
        if alert:
            self.toast.popup(*alert, False, max(6.0, self.ui["toast_seconds"]), self.ui["toast_position"])

    def test_low_toast(self) -> None:
        cap = int(self.ui.get("low_cap") or 0)
        detail = (f"轮询率临时降到 {rate_label(cap)}，充电后恢复\n按 {rate_label(cap)} 还能用约 5 小时" if cap
                  else "按 8K 还能用约 1 小时 · 降到 1K 约 5 小时")
        self.toast.popup("鼠标电量低", f"{self.ui.get('low_mouse') or 15}%", detail, False,
                         max(5.0, self.ui["toast_seconds"]), self.ui["toast_position"])

    def refresh_polling_cap(self) -> None:
        """设置里改了低电量提醒值 / 封顶值：马上按现在的判断设上或取消，再读一次鼠标按新阈值重新判断。"""
        if not self.ui.get("low_mouse"):
            self._capped_keys = set()
        cap = int(self.ui.get("low_cap") or 0)
        self.ctl.set_polling_cap(cap if cap and self._capped_keys else None)
        self.ctl.read_mouse()

    def test_mic_check_toast(self) -> None:
        self.toast.popup("麦克风：游戏拿到的声音变小了", "−18 dB",
                         "ClearCast 开 90% · 详情见 设备 → MV7+", False,
                         max(6.0, self.ui["toast_seconds"]), self.ui["toast_position"])

    # ---------- 关闭 / 退出 ----------
    def closeEvent(self, e) -> None:
        if not self._quitting and self.ui["close_to_tray"] and QSystemTrayIcon.isSystemTrayAvailable():
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(APP_NAME, "已最小化到托盘，后台继续切换；右键托盘图标可退出",
                                      make_icon(themeColor()), 3000)
            return
        if self.dirty:
            self.save()  # 还在等自动保存的改动：退出前直接存掉（格式有误的不存）
        self.hotkeys.configure(False, {})  # 放开全局快捷键
        self.mic_check.cancel()
        self.ctl.stop()
        self.tray.hide()
        self.toast.close()
        e.accept()
        QApplication.quit()

    def quit_app(self, external: bool = False) -> None:
        self._quitting = True
        self._external_quit = external  # 安装程序要求退出：不弹「是否保存」之类的对话框
        self.ctl.runtime._save()  # 累计的使用时间 / 每日使用平时每 5 分钟才存一次，退出时补存
        self.ctl.headset_runtime._save()
        self.ctl.pad_runtime._save()
        self.devices.gamepad_card.test.stop()  # 停震、关飞智原始数据
        self.close()


# ============================================================
#  入口：单实例（再次打开时唤出已有窗口）
# ============================================================
LOG_DIR = DATA_DIR / "logs"


def setup_file_log(demo: bool = False) -> Path | None:
    """把切换记录写进 <数据目录>/logs/presto.log（1 MB 一个，留 3 个）：切换没成功时能查原因。
    2026-12-01 之前日志只发给一个没人接的信号，出了问题什么记录都没有。"""
    import logging.handlers
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / ("presto-demo.log" if demo else "presto.log")
        h = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return None
    h.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(name)-5s %(levelname)-7s %(message)s", "%m-%d %H:%M:%S"))
    for name in ("scene", "ime", "game"):
        lg = logging.getLogger(name)
        lg.addHandler(h)
        lg.setLevel(logging.INFO)
    logging.getLogger("scene").info("===== Presto %s 启动%s =====", VERSION, "（演示模式）" if demo else "")
    return path


_crash_file = None  # 一直开着：faulthandler 崩溃时直接往里写


def setup_crash_log() -> None:
    """闪退（解释器 / Qt 里崩掉，error.log 记不到）时把当时每个线程执行到哪一行写进 logs/crash.log。
    faulthandler 也会记一些没造成退出的 Windows 异常：只有停在最后、后面没有新的「启动」的才是真闪退。"""
    global _crash_file
    import faulthandler
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / "crash.log"
        if path.exists() and path.stat().st_size > 500_000:
            path.replace(path.with_name("crash.log.1"))
        _crash_file = open(path, "a", encoding="utf-8")  # noqa: SIM115
        _crash_file.write(f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} Presto {VERSION} 启动 =====\n")
        _crash_file.flush()
        faulthandler.enable(_crash_file)
    except (OSError, ValueError, RuntimeError):
        _crash_file = None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--minimized", action="store_true")
    ap.add_argument("--restart", action="store_true")
    a = ap.parse_args()

    # 必须在创建 QApplication 之前决定字体渲染方式
    try:
        ui_cfg = {**UI_DEFAULTS, **core.load_raw(CONFIG_PATH).get("ui", {})}
    except Exception:  # noqa: BLE001
        ui_cfg = dict(UI_DEFAULTS)
    if IS_WIN and ui_cfg["font_render"] == "cleartype" and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "windows:fontengine=gdi"  # GDI + ClearType，和原生程序一样清晰

    if IS_WIN:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)
    install_system_appearance_watcher(app)

    if a.restart:  # 等旧实例退出
        for _ in range(40):
            probe = QLocalSocket()
            probe.connectToServer(APP_ID)
            if not probe.waitForConnected(100):
                break
            probe.abort()
            time.sleep(0.15)
    apply_font(ui_cfg["font"])

    sock = QLocalSocket()
    sock.connectToServer(APP_ID)
    if sock.waitForConnected(300):  # 已在运行 → 通知它显示窗口
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return
    QLocalServer.removeServer(APP_ID)
    server = QLocalServer()
    server.listen(APP_ID)
    setup_file_log(demo=a.demo or not IS_WIN)
    setup_crash_log()

    w = MainWindow(demo=a.demo or not IS_WIN)
    def on_conn():
        # 另一个实例发来 show（再次打开程序）或 quit（安装程序要求退出以便升级）
        conn = server.nextPendingConnection()
        if conn is None:
            return
        conn.setParent(server)

        state = {"done": False}

        def handle():
            # readyRead 可能在 waitForReadyRead 里同步触发，每个连接只处理一次
            if state["done"]:
                return
            data = bytes(conn.readAll()).strip().lower()
            if not data:
                return
            state["done"] = True
            if data.startswith(b"quit"):
                log.info("收到退出请求（安装程序升级），正常退出")
                QTimer.singleShot(0, lambda: w.quit_app(external=True))
            else:
                QTimer.singleShot(0, w.show_window)

        def on_disconnect():
            if not state["done"]:  # 对方没发内容就断开：按「再次打开程序」处理
                state["done"] = True
                QTimer.singleShot(0, w.show_window)
        conn.readyRead.connect(handle)
        conn.disconnected.connect(on_disconnect)
        if conn.bytesAvailable() or conn.waitForReadyRead(300):
            handle()
    server.newConnection.connect(on_conn)
    if not a.minimized:
        w.present()
    if w.ui["start_monitoring"] or w.demo:
        QTimer.singleShot(400, w.ctl.start)
    sys.exit(app.exec())


def _crash_handler(exc_type, exc, tb) -> None:
    """pythonw 没有控制台：未处理的异常写到 error.log 并弹窗提示。"""
    import traceback
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        with open(DATA_DIR / "error.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("\n[%Y-%m-%d %H:%M:%S]\n") + text)
    except OSError:
        pass
    if IS_WIN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"程序出错，详细信息已写入：\n{DATA_DIR / 'error.log'}\n\n{exc}",
                                         APP_NAME, 0x10)


if __name__ == "__main__":
    sys.excepthook = _crash_handler
    try:
        main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        _crash_handler(*sys.exc_info())
        sys.exit(1)
