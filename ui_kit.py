"""Presto 自己的界面组件（2026-12-16 起，替换 PySide6-Fluent-Widgets）。

来由：原来的组件库是 GPLv3 / 商业双授权，用了它 Presto 就不能加「禁止商用」这类条款。
写法：只按 Presto 实际用到的接口和微软公开的 Windows 11 设计规范（WinUI 3 的颜色、尺寸）写，没有看、没有抄原库源码。
      以后改这里也一样：不要去翻原库的源码，缺什么按自己的需要写。
依赖：PySide6（LGPL）、PySide6-Frameless-Window（LGPL，只负责无边框窗口的系统消息）、ui_icons.py（微软 Fluent 图标，MIT）。

约定：
- 控件全部自己画，不用样式表决定外观，所以换主题只要重画（_Themed 登记，setTheme 统一通知）。
- 颜色只从 pal() 取；强调色用 setThemeColor / set_accent 定。
- 动画时长都过 _ms()：系统关了动画（app 属性 reduceMotion）就直接到位。
"""
from __future__ import annotations

import sys
import weakref
from enum import Enum

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt,
                            QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QIcon, QIconEngine, QPainter, QPainterPath,
                           QPalette, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractScrollArea, QAbstractSpinBox, QApplication, QDialog,
                               QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QListWidget, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem, QToolButton, QVBoxLayout, QWidget)
from qframelesswindow import FramelessWindow, TitleBar
from shiboken6 import isValid

from ui_icons import ICONS

IS_WIN = sys.platform == "win32"


# ============================================================
#  主题、颜色、字体
# ============================================================
class Theme(Enum):
    LIGHT = "Light"
    DARK = "Dark"
    AUTO = "Auto"


class _Config(QObject):
    themeChanged = Signal(object)
    themeChangedFinished = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.mode = Theme.AUTO     # 用户选的（可能是跟随系统）
        self.dark = False          # 现在实际是不是深色
        self.accent = {"light": QColor("#0067C0"), "dark": QColor("#4CC2FF"),
                       "ink": QColor("#FFFFFF"), "link": QColor("#003E92"), "button_dark": QColor("#4CC2FF")}
        self.families = ["Segoe UI", "Microsoft YaHei UI"]
        self.watching = False


qconfig = _Config()
_themed: "weakref.WeakSet" = weakref.WeakSet()

#  名字: (浅色, 深色)，RGBA。取自 WinUI 3 公开的颜色资源
_PAL = {
    "text": ((0, 0, 0, 255), (255, 255, 255, 255)),
    "text2": ((0, 0, 0, 158), (255, 255, 255, 197)),
    "text3": ((0, 0, 0, 114), (255, 255, 255, 135)),
    "text_off": ((0, 0, 0, 92), (255, 255, 255, 93)),
    "fill": ((255, 255, 255, 179), (255, 255, 255, 15)),
    "fill_hover": ((249, 249, 249, 128), (255, 255, 255, 21)),
    "fill_down": ((249, 249, 249, 77), (255, 255, 255, 8)),
    "fill_off": ((249, 249, 249, 77), (255, 255, 255, 11)),
    "fill_edit": ((255, 255, 255, 255), (30, 30, 30, 179)),
    "edge": ((0, 0, 0, 18), (255, 255, 255, 20)),
    "edge_strong": ((0, 0, 0, 46), (255, 255, 255, 26)),     # 浅色按钮下边那条深一点的线
    "edge_input": ((0, 0, 0, 100), (255, 255, 255, 138)),     # 输入框下边线
    "subtle_hover": ((0, 0, 0, 9), (255, 255, 255, 15)),
    "subtle_down": ((0, 0, 0, 6), (255, 255, 255, 10)),
    "selected": ((0, 0, 0, 17), (255, 255, 255, 17)),
    "selected_hover": ((0, 0, 0, 25), (255, 255, 255, 25)),
    "ring": ((0, 0, 0, 115), (255, 255, 255, 154)),           # 关着的开关、没勾的勾选框的边
    "knob_off": ((0, 0, 0, 155), (255, 255, 255, 201)),
    "track": ((0, 0, 0, 100), (255, 255, 255, 115)),
    "thumb": ((255, 255, 255, 255), (69, 69, 69, 255)),
    "accent_off": ((0, 0, 0, 55), (255, 255, 255, 40)),
    "card": ((255, 255, 255, 170), (255, 255, 255, 13)),
    "card_edge": ((0, 0, 0, 15), (0, 0, 0, 48)),
    "layer": ((255, 255, 255, 128), (255, 255, 255, 8)),      # 窗口里放页面的那一层
    "layer_edge": ((0, 0, 0, 19), (0, 0, 0, 64)),
    "flyout": ((252, 252, 252, 255), (44, 44, 44, 255)),
    "flyout_edge": ((0, 0, 0, 24), (255, 255, 255, 22)),
    "dialog": ((255, 255, 255, 255), (43, 43, 43, 255)),
    "dialog_foot": ((243, 243, 243, 255), (32, 32, 32, 255)),
    "dialog_line": ((229, 229, 229, 255), (29, 29, 29, 255)),
    "mask": ((0, 0, 0, 77), (0, 0, 0, 112)),
    "scroll": ((0, 0, 0, 114), (255, 255, 255, 139)),
    "ok": ((15, 123, 15, 255), (108, 203, 95, 255)),
    "warn": ((157, 93, 0, 255), (252, 225, 0, 255)),
    "bad": ((196, 43, 28, 255), (255, 153, 164, 255)),
    "ok_bg": ((223, 246, 221, 255), (57, 61, 27, 255)),
    "warn_bg": ((255, 244, 206, 255), (67, 53, 25, 255)),
    "bad_bg": ((253, 231, 233, 255), (68, 39, 38, 255)),
    "info_bg": ((246, 246, 246, 255), (39, 39, 39, 255)),
}


def isDarkTheme() -> bool:
    return qconfig.dark


def pal(name: str) -> QColor:
    return QColor(*_PAL[name][1 if qconfig.dark else 0])


def themeColor() -> QColor:
    return QColor(qconfig.accent["dark" if qconfig.dark else "light"])


def set_accent(light, *, dark=None, ink="#FFFFFF", link=None, button_dark=None) -> None:
    """强调色。dark：深色主题里用的亮一点的；ink：强调色底上的字和图标；link：浅色主题里的链接字；
    button_dark：深色主题主按钮的底（比 dark 暗一档，不刺眼）。"""
    light = QColor(light)
    dark = QColor(dark) if dark else light.lighter(112)
    qconfig.accent = {"light": light, "dark": dark, "ink": QColor(ink), "link": QColor(link or light),
                      "button_dark": QColor(button_dark or dark)}
    _refresh_widgets()


def setThemeColor(color) -> None:
    set_accent(color)


def _system_dark() -> bool:
    if IS_WIN:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False
    app = QGuiApplication.instance()
    return bool(app is not None and app.styleHints().colorScheme() == Qt.ColorScheme.Dark)


def _refresh_widgets() -> None:
    for w in list(_themed):
        if isValid(w):
            w._theme_changed()


def _system_changed(*_a) -> None:
    if qconfig.mode == Theme.AUTO and _system_dark() != qconfig.dark:
        setTheme(Theme.AUTO)


def setTheme(theme: Theme) -> None:
    qconfig.mode = theme
    qconfig.dark = _system_dark() if theme == Theme.AUTO else theme == Theme.DARK
    app = QGuiApplication.instance()
    if app is not None and not qconfig.watching:  # 跟随系统时，Windows 换深浅色马上跟着换
        qconfig.watching = True
        app.styleHints().colorSchemeChanged.connect(_system_changed)
    _refresh_widgets()
    qconfig.themeChanged.emit(Theme.DARK if qconfig.dark else Theme.LIGHT)
    qconfig.themeChangedFinished.emit()


class _Themed:
    """换主题时要更新的控件：构造时调 _watch_theme()，换主题时 _theme_changed() 会被调。"""

    def _watch_theme(self) -> None:
        _themed.add(self)

    def _theme_changed(self) -> None:
        self.update()


def set_font_families(families: list[str]) -> None:
    qconfig.families = list(dict.fromkeys(families))


def getFont(size: int = 14, weight=QFont.Normal) -> QFont:
    f = QFont()
    f.setFamilies(qconfig.families)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def setFont(widget: QWidget, size: int = 14, weight=QFont.Normal) -> None:
    widget.setFont(getFont(size, weight))


def _ms(ms: int) -> int:
    app = QGuiApplication.instance()
    return 0 if app is not None and app.property("reduceMotion") else ms


def _ease() -> QEasingCurve:
    """标准缓出 cubic-bezier(0.33, 1, 0.68, 1)。"""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.33, 1.0), QPointF(0.68, 1.0), QPointF(1.0, 1.0))
    return c


class _Glide(QVariantAnimation):
    """一个会滑动的数：value() 随时读；to() 从现在的位置滑过去；setValue() 直接到位。"""
    moved = Signal(float)

    def __init__(self, parent, value: float = 0.0, ms: int = 167) -> None:
        super().__init__(parent)
        self._now = float(value)
        self._len = ms
        self.setEasingCurve(_ease())
        self.valueChanged.connect(self._step)

    def _step(self, v) -> None:
        if v is not None and self.state() == QAbstractAnimation.Running:
            self._now = float(v)
            self.moved.emit(self._now)

    def value(self) -> float:
        return self._now

    def setValue(self, v: float) -> None:
        self._now = float(v)
        self.moved.emit(self._now)

    def to(self, target: float, ms: int | None = None) -> None:
        length = _ms(self._len if ms is None else ms)
        self.stop()
        if length <= 0 or target == self._now:
            self.setValue(target)
            return
        self.setStartValue(float(self._now))
        self.setEndValue(float(target))
        self.setDuration(length)
        self.start()


# ============================================================
#  图标
# ============================================================
_paths: dict[str, QPainterPath] = {}


def _icon_path(name: str) -> QPainterPath:
    if name not in _paths:
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        cmd, buf = "", ""

        def flush() -> None:
            n = [float(v) for v in buf.split()]
            if cmd == "M":
                path.moveTo(n[0], n[1])
            elif cmd == "L":
                path.lineTo(n[0], n[1])
            elif cmd == "C":
                path.cubicTo(*n)
            elif cmd == "Z":
                path.closeSubpath()
        for ch in ICONS[name]:
            if ch in "MLCZ":
                if cmd:
                    flush()
                cmd, buf = ch, ""
            else:
                buf += ch
        if cmd:
            flush()
        _paths[name] = path
    return _paths[name]


class _IconEngine(QIconEngine):
    """矢量图标：要多大画多大，任何缩放比例都清楚。"""

    def __init__(self, icon: "FluentIcon", color: QColor) -> None:
        super().__init__()
        self._icon, self._color = icon, QColor(color)

    def paint(self, painter, rect, mode, state) -> None:
        c = QColor(self._color)
        if mode == QIcon.Disabled:
            c.setAlphaF(c.alphaF() * 0.36)
        self._icon.draw(painter, QRectF(rect), c)

    def pixmap(self, size, mode, state) -> QPixmap:
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        self.paint(p, QRect(QPoint(0, 0), size), mode, state)
        p.end()
        return pm

    def clone(self):
        return _IconEngine(self._icon, self._color)


class FluentIconBase:
    """能按主题给出黑 / 白两色的图标。"""

    def draw(self, painter: QPainter, rect: QRectF, color: QColor) -> None:
        raise NotImplementedError

    def icon(self, theme: Theme = Theme.AUTO, color=None) -> QIcon:
        """theme：图标放在哪种主题上（深色主题 → 白图标）。color 优先。"""
        return QIcon(_IconEngine(self, self._color(theme, color)))

    def render(self, painter: QPainter, rect, theme: Theme = Theme.AUTO, color=None) -> None:
        self.draw(painter, QRectF(rect), self._color(theme, color))

    @staticmethod
    def _color(theme: Theme, color) -> QColor:
        if color is not None:
            return QColor(color)
        dark = qconfig.dark if theme == Theme.AUTO else theme == Theme.DARK
        return QColor("#FFFFFF" if dark else "#000000")


class _PathIcon(FluentIconBase):
    def draw(self, painter: QPainter, rect: QRectF, color: QColor) -> None:
        # 图标的网格是 20，四周各有 2 的空边：让中间真正的 16×16 正好填满 rect，线条在 100% 缩放下压在像素上
        k = min(rect.width(), rect.height()) / 16
        c = rect.center()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(c.x() - 10 * k, c.y() - 10 * k)
        painter.scale(k, k)
        painter.fillPath(_icon_path(self.value), color)
        painter.restore()


FluentIcon = Enum("FluentIcon", {n: n for n in ICONS if not n.startswith("STATUS_")}, type=_PathIcon, module=__name__)
_Status = Enum("_Status", {n[7:]: n for n in ICONS if n.startswith("STATUS_")}, type=_PathIcon, module=__name__)


class InfoBarIcon(Enum):
    INFORMATION = ("INFO", None, "info_bg")
    SUCCESS = ("OK", "ok", "ok_bg")
    WARNING = ("WARN", "warn", "warn_bg")
    ERROR = ("ERROR", "bad", "bad_bg")

    def render(self, painter: QPainter, rect, theme: Theme = Theme.AUTO, color=None) -> None:
        c = QColor(color) if color is not None else pal(self.value[1]) if self.value[1] else themeColor()
        _Status[self.value[0]].draw(painter, QRectF(rect), c)


def drawIcon(icon, painter: QPainter, rect, color=None, enabled: bool = True) -> None:
    """画任意一种图标：FluentIcon / InfoBarIcon / QIcon / 带 icon() 的对象。"""
    if icon is None:
        return
    if isinstance(icon, FluentIconBase):
        c = QColor(color) if color is not None else pal("text")
        if not enabled:
            c = pal("text_off")
        icon.draw(painter, QRectF(rect), c)
    elif isinstance(icon, InfoBarIcon):
        icon.render(painter, rect)
    else:
        ic = icon if isinstance(icon, QIcon) else QIcon(icon) if isinstance(icon, (str, QPixmap)) else icon.icon()
        ic.paint(painter, QRectF(rect).toRect(), Qt.AlignCenter, QIcon.Normal if enabled else QIcon.Disabled)


def _has_icon(icon) -> bool:
    return icon is not None and not (isinstance(icon, QIcon) and icon.isNull())


# ============================================================
#  画法公用
# ============================================================
def _painter(w: QWidget) -> QPainter:
    p = QPainter(w)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    return p


def _box(p: QPainter, rect, fill: QColor | None, edge: QColor | None, radius: float = 5.0) -> None:
    """圆角块 + 1 像素边；边压在半像素上，不发虚。"""
    r = QRectF(rect)
    if fill is not None:
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        inner = r.adjusted(1, 1, -1, -1) if edge is not None and edge.alpha() < 255 else r
        p.drawRoundedRect(inner, max(0.0, radius - (1 if inner is not r else 0)), max(0.0, radius - (1 if inner is not r else 0)))
    if edge is not None:
        p.setPen(QPen(edge, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), radius - .5, radius - .5)


def _bottom_line(p: QPainter, rect, color: QColor, radius: float = 5.0, width: float = 1.0) -> None:
    """沿着圆角块的下边画一条线（两头跟着圆角收进去）。"""
    r = QRectF(rect)
    clip = QPainterPath()
    clip.addRoundedRect(r, radius, radius)
    p.save()
    p.setClipPath(clip)
    p.fillRect(QRectF(r.left(), r.bottom() - width, r.width(), width), color)
    p.restore()


def paint_shadow(p: QPainter, rect, radius: float, spread: int = 10, strength: int = 34, drop: int = 3) -> None:
    """浮层的柔和阴影：一圈圈叠淡的圆角矩形（不用图形效果，里面的文字不会被糊掉）。"""
    r = QRectF(rect)
    p.setPen(Qt.NoPen)
    for i in range(spread, 0, -1):
        k = 1 - i / (spread + 1)
        p.setBrush(QColor(0, 0, 0, max(1, round(strength * k * k * (1.6 if qconfig.dark else 1.0) / 4))))
        p.drawRoundedRect(r.adjusted(-i, -i + drop, i, i + drop), radius + i, radius + i)


def _focus_ring(p: QPainter, rect, radius: float = 5.0) -> None:
    p.setPen(QPen(pal("text"), 2))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(rect).adjusted(1, 1, -1, -1), radius - 1, radius - 1)


def _accent_fill(hover: bool, down: bool) -> QColor:
    """主按钮 / 打开的开关的底：悬停、按下各退一档。"""
    c = QColor(qconfig.accent["button_dark"]) if qconfig.dark else themeColor()
    if down:
        c.setAlphaF(0.8)
    elif hover:
        c.setAlphaF(0.9)
    return c


class _KeyFocus:
    """只有键盘（Tab）来的焦点才画焦点框，鼠标点的不画。"""
    _kbd = False

    def focusInEvent(self, e) -> None:
        self._kbd = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e) -> None:
        self._kbd = False
        super().focusOutEvent(e)
        self.update()

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.update()

    def _hovered(self) -> bool:
        return self.isEnabled() and self.underMouse()


def _split_args(args, parent=None, text: str = "", icon=None):
    """构造参数随意组合：(父控件) / (文字, 父) / (图标, 父) / (图标, 文字, 父)。"""
    for a in args:
        if isinstance(a, QWidget):
            parent = a
        elif isinstance(a, str):
            text = a
        elif a is not None:
            icon = a
    return icon, text, parent


# ============================================================
#  文字标签
# ============================================================
class _Label(_Themed, QLabel):
    SIZE, WEIGHT = 14, QFont.Normal

    def __init__(self, *args, parent=None, text: str = "") -> None:
        _icon, text, parent = _split_args(args, parent, text)
        super().__init__(parent)
        self._light, self._dark = QColor(0, 0, 0), QColor(255, 255, 255)
        self.setFont(getFont(self.SIZE, self.WEIGHT))
        self._watch_theme()
        self._theme_changed()
        if text:
            self.setText(text)

    def setTextColor(self, light=QColor(0, 0, 0), dark=QColor(255, 255, 255)) -> None:
        self._light, self._dark = QColor(light), QColor(dark)
        self._theme_changed()

    def textColor(self) -> QColor:
        return QColor(self._dark if qconfig.dark else self._light)

    def _theme_changed(self) -> None:
        c = self.textColor()
        off = QColor(c)
        off.setAlphaF(c.alphaF() * 0.4)
        pl = self.palette()
        for role in (QPalette.WindowText, QPalette.Text):
            pl.setColor(QPalette.Active, role, c)
            pl.setColor(QPalette.Inactive, role, c)
            pl.setColor(QPalette.Disabled, role, off)
        pl.setColor(QPalette.Link, themeColor() if qconfig.dark else QColor(qconfig.accent["link"]))
        self.setPalette(pl)
        self.update()


class CaptionLabel(_Label):
    SIZE = 12


class BodyLabel(_Label):
    pass


class StrongBodyLabel(_Label):
    WEIGHT = QFont.DemiBold


class SubtitleLabel(_Label):
    SIZE, WEIGHT = 20, QFont.DemiBold


class TitleLabel(_Label):
    SIZE, WEIGHT = 28, QFont.DemiBold


class DisplayLabel(_Label):
    SIZE, WEIGHT = 68, QFont.DemiBold


class IconWidget(_Themed, QWidget):
    def __init__(self, *args, parent=None) -> None:
        self._ic, _t, parent = _split_args(args, parent)
        super().__init__(parent)
        self._watch_theme()

    def getIcon(self):
        return self._ic

    def setIcon(self, icon) -> None:
        self._ic = icon
        self.update()

    def paintEvent(self, e) -> None:
        drawIcon(self._ic, _painter(self), self.rect(), enabled=self.isEnabled())


# ============================================================
#  按钮
# ============================================================
class _Button(_KeyFocus, _Themed, QPushButton):
    HEIGHT, PAD, GAP = 34, 13, 8

    def __init__(self, *args, parent=None, text: str = "", icon=None) -> None:
        self._ic = None
        icon, text, parent = _split_args(args, parent, text, icon)
        super().__init__(parent)
        self.setFont(getFont())
        self.setIconSize(QSize(16, 16))
        if text:
            self.setText(text)
        self._ic = icon
        self._watch_theme()

    def setIcon(self, icon) -> None:
        self._ic = icon
        self.updateGeometry()
        self.update()

    def icon(self) -> QIcon:
        if not _has_icon(self._ic):
            return QIcon()
        return self._ic if isinstance(self._ic, QIcon) else self._ic.icon()

    def _tail(self) -> int:
        """文字右边另外要的宽度（下拉箭头）。"""
        return 0

    def sizeHint(self) -> QSize:
        w = self.fontMetrics().size(Qt.TextShowMnemonic, self.text()).width() + self.PAD * 2 + self._tail()
        if _has_icon(self._ic):
            w += self.iconSize().width() + self.GAP
        return QSize(w, self.HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _look(self) -> tuple[QColor | None, QColor | None, QColor]:
        """(底, 边, 字)。"""
        raise NotImplementedError

    def paintEvent(self, e) -> None:
        p = _painter(self)
        fill, edge, ink = self._look()
        if fill is not None or edge is not None:
            _box(p, self.rect(), fill, edge)
            self._decorate(p)
        text, has = self.text(), _has_icon(self._ic)
        p.setFont(self.font())
        tw = self.fontMetrics().size(Qt.TextShowMnemonic, text).width() if text else 0
        iw = self.iconSize().width() if has else 0
        room = self.width() - self._tail()
        whole = tw + iw + (self.GAP if tw and iw else 0)
        x = max(float(min(self.PAD - 1, room // 2)), (room - whole) / 2)
        if has:
            ih = self.iconSize().height()
            drawIcon(self._ic, p, QRectF(round(x), round((self.height() - ih) / 2), iw, ih), ink, self.isEnabled())
            x += iw + self.GAP
        if text:
            p.setPen(ink)
            width = min(float(tw + 2), room - x - 4)
            if width < tw:
                text = self.fontMetrics().elidedText(text, Qt.ElideRight, int(width))
            p.drawText(QRectF(round(x), 0, width, self.height()), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextShowMnemonic, text)
        self._draw_tail(p, ink)
        if self._kbd:
            _focus_ring(p, self.rect())

    def _decorate(self, p: QPainter) -> None:
        pass

    def _draw_tail(self, p: QPainter, ink: QColor) -> None:
        pass


class PushButton(_Button):
    def _look(self):
        if not self.isEnabled():
            return pal("fill_off"), pal("edge"), pal("text_off")
        if self.isDown():
            return pal("fill_down"), pal("edge"), pal("text2")
        return pal("fill_hover" if self._hovered() else "fill"), pal("edge"), pal("text")

    def _decorate(self, p: QPainter) -> None:
        if self.isEnabled() and not self.isDown() and not qconfig.dark:
            _bottom_line(p, self.rect(), pal("edge_strong"))


class PrimaryPushButton(_Button):
    def _look(self):
        if not self.isEnabled():
            return pal("accent_off"), None, QColor(255, 255, 255, 220 if not qconfig.dark else 110)
        ink = QColor(qconfig.accent["ink"])
        if self.isDown():
            ink.setAlphaF(0.65)
        return _accent_fill(self._hovered(), self.isDown()), None, ink

    def _decorate(self, p: QPainter) -> None:
        if self.isEnabled() and not self.isDown():
            _bottom_line(p, self.rect(), QColor(0, 0, 0, 64) if not qconfig.dark else QColor(0, 0, 0, 36))

    def paintEvent(self, e) -> None:
        super().paintEvent(e)


class TransparentPushButton(_Button):
    HEIGHT, PAD = 32, 12

    def _look(self):
        if not self.isEnabled():
            return None, None, pal("text_off")
        if self.isDown():
            return pal("subtle_down"), None, pal("text2")
        return (pal("subtle_hover") if self._hovered() else None), None, pal("text")


class TransparentDropDownPushButton(TransparentPushButton):
    """右边带下拉箭头；点了调 _showMenu()，子类在里面弹自己的菜单。"""

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.clicked.connect(lambda: self._showMenu())

    def _showMenu(self) -> None:
        pass

    def _tail(self) -> int:
        return 19

    def _draw_tail(self, p: QPainter, ink: QColor) -> None:
        FluentIcon.CHEVRON_DOWN_MED.draw(p, QRectF(self.width() - 23, (self.height() - 12) / 2, 12, 12), ink)


class TransparentToolButton(_KeyFocus, _Themed, QToolButton):
    def __init__(self, *args, parent=None, icon=None) -> None:
        self._ic, _t, parent = _split_args(args, parent, "", icon)
        super().__init__(parent)
        self.setFont(getFont())
        self.setIconSize(QSize(16, 16))
        self._watch_theme()

    def setIcon(self, icon) -> None:
        self._ic = icon
        self.update()

    def icon(self) -> QIcon:
        if not _has_icon(self._ic):
            return QIcon()
        return self._ic if isinstance(self._ic, QIcon) else self._ic.icon()

    def sizeHint(self) -> QSize:
        return QSize(self.iconSize().width() + 20, self.iconSize().height() + 14)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        if self._hovered():
            _box(p, self.rect(), pal("subtle_down" if self.isDown() else "subtle_hover"), None)
        s = self.iconSize()
        r = QRectF((self.width() - s.width()) / 2, (self.height() - s.height()) / 2, s.width(), s.height())
        drawIcon(self._ic, p, QRectF(r.toAlignedRect()) if r.x() % 1 else r, pal("text2") if self.isDown() else None, self.isEnabled())
        if self._kbd:
            _focus_ring(p, self.rect())


class SwitchButton(_Themed, QWidget):
    """开关，「开 / 关」文字在左边。checkedChanged 在用户点和程序设时都会发（值真的变了才发）。"""
    checkedChanged = Signal(bool)

    class _Knob(_KeyFocus, _Themed, QAbstractButton):
        def __init__(self, parent) -> None:
            super().__init__(parent)
            self.setCheckable(True)
            self.setFixedSize(42, 22)
            self.setFocusPolicy(Qt.TabFocus)
            self._pos = _Glide(self, 0.0, 120)
            self._pos.moved.connect(lambda _v: self.update())
            self.toggled.connect(lambda on: self._pos.to(1.0 if on else 0.0, 120 if self.isVisible() else 0))
            self._watch_theme()

        def paintEvent(self, e) -> None:
            p = _painter(self)
            on, t = self.isChecked(), self._pos.value()
            r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
            hover, down = self._hovered(), self.isDown()
            if on:
                fill = _accent_fill(hover, down) if self.isEnabled() else pal("accent_off")
                if self.isEnabled() and qconfig.dark:
                    c = themeColor()
                    c.setAlphaF(fill.alphaF())
                    fill = c
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(QRectF(self.rect()), 11, 11)
                knob = QColor("#FFFFFF") if not qconfig.dark else QColor(0, 0, 0)
                if not self.isEnabled() and qconfig.dark:
                    knob = QColor(255, 255, 255, 135)
            else:
                p.setPen(QPen(pal("ring") if self.isEnabled() else pal("accent_off"), 1))
                p.setBrush(pal("subtle_hover") if hover else Qt.NoBrush)
                p.drawRoundedRect(r, 10.5, 10.5)
                knob = pal("knob_off") if self.isEnabled() else pal("text_off")
            d = 14 if hover and not down else 12
            w = d + (3 if down else 0)
            left, right = 5 + 6, self.width() - 5 - 6
            cx = left + (right - left) * t
            p.setPen(Qt.NoPen)
            p.setBrush(knob)
            p.drawRoundedRect(QRectF(cx - w / 2, (self.height() - d) / 2, w, d), d / 2, d / 2)
            if self._kbd:
                p.setPen(QPen(pal("text"), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 10, 10)

    def __init__(self, parent=None, on: str = "开", off: str = "关") -> None:
        super().__init__(parent)
        self._on, self._off = on, off
        self.setFixedHeight(22)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 0, 0)
        lay.setSpacing(12)
        self.label = BodyLabel(off, self)
        self.indicator = self._Knob(self)
        lay.addWidget(self.label, 1, Qt.AlignRight)
        lay.addWidget(self.indicator)
        self.label.setFixedHeight(22)
        self.label.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
        self.indicator.toggled.connect(self._toggled)

    def _toggled(self, on: bool) -> None:
        self._sync_text()
        self.checkedChanged.emit(on)

    def _sync_text(self) -> None:
        self.label.setText(self._on if self.isChecked() else self._off)
        self.indicator.setAccessibleName(self.label.text())

    def isChecked(self) -> bool:
        return self.indicator.isChecked()

    def setChecked(self, on: bool) -> None:
        self.indicator.setChecked(bool(on))

    def toggle(self) -> None:
        self.indicator.toggle()

    def click(self) -> None:
        self.indicator.click()

    def text(self) -> str:
        return self.label.text()

    def setOnText(self, t: str) -> None:
        self._on = t
        self._sync_text()

    def setOffText(self, t: str) -> None:
        self._off = t
        self._sync_text()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.label.geometry().contains(e.position().toPoint()):
            self.indicator.click()  # 点文字也算点开关
        else:
            super().mouseReleaseEvent(e)

    def mousePressEvent(self, e) -> None:
        e.accept()


# ============================================================
#  分段选择
# ============================================================
class _Segment(_KeyFocus, _Themed, QAbstractButton):
    def __init__(self, text: str, parent) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setFont(getFont())
        self.setFocusPolicy(Qt.TabFocus)
        self.selected = False
        self._watch_theme()

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().size(0, self.text()).width() + 24, 33)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        if self._hovered() and not self.selected:
            _box(p, self.rect().adjusted(2, 2, -2, -2), pal("subtle_down" if self.isDown() else "subtle_hover"), None)
        p.setFont(self.font())
        p.setPen(pal("text" if not self.isDown() else "text2") if self.isEnabled() else pal("text_off"))
        p.drawText(self.rect(), Qt.AlignCenter, self.text())
        if self._kbd:
            _focus_ring(p, self.rect().adjusted(1, 1, -1, -1))


class SegmentedWidget(_Themed, QWidget):
    """几选一。items：键 → 按钮；选中块的位置和宽度一起滑（slideAni 走 0 → 1，从旧块滑到新块）。"""
    currentItemChanged = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: dict[str, _Segment] = {}
        self._cur: str | None = None
        self._from: QRectF | None = None
        self.slideAni = _Glide(self, 1.0, 350)
        c = QEasingCurve(QEasingCurve.BezierSpline)
        c.addCubicBezierSegment(QPointF(0.65, 0.0), QPointF(0.35, 1.0), QPointF(1.0, 1.0))
        self.slideAni.setEasingCurve(c)
        self.slideAni.moved.connect(lambda _v: self.update())
        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.hBoxLayout.setSpacing(0)
        self.hBoxLayout.setSizeConstraint(QLayout.SetMinimumSize)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self._watch_theme()

    def addItem(self, key: str, text: str, onClick=None) -> _Segment:
        b = _Segment(text, self)
        b.clicked.connect(lambda: self.setCurrentItem(key))
        if onClick is not None:
            b.clicked.connect(lambda: onClick())
        b.installEventFilter(self)
        self.items[key] = b
        self.hBoxLayout.addWidget(b, 1)
        self.setFixedHeight(max(i.sizeHint().height() for i in self.items.values()))
        return b

    def currentItem(self) -> _Segment | None:
        return self.items.get(self._cur) if self._cur is not None else None

    def currentRouteKey(self) -> str | None:
        return self._cur

    def selection_rect(self) -> QRectF | None:
        """选中块现在画在哪（滑动时在旧块和新块之间）。"""
        item = self.currentItem()
        if item is None:
            return None
        to, t = QRectF(item.geometry()), self.slideAni.value()
        if self._from is None or t >= 1.0:
            return to
        a = self._from
        return QRectF(a.x() + (to.x() - a.x()) * t, to.y(), a.width() + (to.width() - a.width()) * t, to.height())

    def setCurrentItem(self, key: str) -> None:
        if key not in self.items or key == self._cur:
            return
        start = self.selection_rect()  # 滑到一半又换：从现在的位置接着滑
        self._cur = key
        for k, b in self.items.items():
            b.selected = k == key
            b.update()
        self.slideAni.stop()
        if start is None or not self.isVisible() or not _ms(1):
            self._from = None
            self.slideAni.setValue(1.0)
        else:
            self._from = start
            self.slideAni.setValue(0.0)
            self.slideAni.to(1.0)
        self.currentItemChanged.emit(key)

    def eventFilter(self, obj, e) -> bool:
        if e.type() in (QEvent.Resize, QEvent.Move):
            self.update()
        elif e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Left, Qt.Key_Right):
            row = [b for b in self.items.values() if b.isVisible() and b.isEnabled()]
            if obj in row:
                i = row.index(obj) + (1 if e.key() == Qt.Key_Right else -1)
                if 0 <= i < len(row):
                    row[i].setFocus(Qt.TabFocusReason)
                    row[i].click()
                return True
        return False

    def paintEvent(self, e) -> None:
        p = _painter(self)
        _box(p, self.rect(), None, pal("edge"))
        r = self.selection_rect()
        if r is None:
            return
        _box(p, r.adjusted(.5, .5, -.5, -.5), pal("fill"), pal("edge"))
        p.setPen(Qt.NoPen)
        p.setBrush(themeColor() if self.isEnabled() else pal("accent_off"))
        p.drawRoundedRect(QRectF(r.center().x() - 8, r.bottom() - 3.5, 16, 3), 1.5, 1.5)


# ============================================================
#  滚动
# ============================================================
class _ScrollHandle(_Themed, QWidget):
    """浮在内容上面的细滚动条：平时 3 像素，鼠标移上来变粗；跟着真正的 QScrollBar 走。"""
    WIDTH = 12

    def __init__(self, area: QAbstractScrollArea, orient=Qt.Vertical) -> None:
        super().__init__(area)
        self.area, self.orient = area, orient
        self.bar = area.verticalScrollBar() if orient == Qt.Vertical else area.horizontalScrollBar()
        self.allowed = True
        self._grab: tuple[float, int] | None = None
        self._fat = _Glide(self, 0.0, 120)
        self._fat.moved.connect(lambda _v: self.update())
        self.bar.rangeChanged.connect(self._sync)
        self.bar.valueChanged.connect(lambda _v: self.update())
        area.installEventFilter(self)
        self._watch_theme()
        self._sync()

    def eventFilter(self, obj, e) -> bool:
        if obj is self.area and e.type() in (QEvent.Resize, QEvent.Show):
            self._sync()
        return False

    def set_allowed(self, on: bool) -> None:
        self.allowed = on
        self._sync()

    def _sync(self, *_a) -> None:
        l, t, r, b = getattr(self.area, "view_inset", (0, 0, 0, 0))  # 视口四周留了边的（页面面板）：滚动条在视口里
        a = self.area.rect().adjusted(l, t, -r, -b)
        if self.orient == Qt.Vertical:
            self.setGeometry(a.right() + 1 - self.WIDTH, a.top() + 1, self.WIDTH, max(0, a.height() - 2))
        else:
            self.setGeometry(a.left() + 1, a.bottom() + 1 - self.WIDTH, max(0, a.width() - 2), self.WIDTH)
        self.setVisible(self.allowed and self.bar.maximum() > self.bar.minimum())
        self.raise_()
        self.update()

    def _span(self) -> tuple[float, float]:
        """(滑块起点, 滑块长度)。"""
        whole = (self.height() if self.orient == Qt.Vertical else self.width()) - 8
        rng = self.bar.maximum() - self.bar.minimum()
        page = max(1, self.bar.pageStep())
        size = max(28.0, whole * page / (rng + page))
        return 4 + (whole - size) * ((self.bar.value() - self.bar.minimum()) / rng if rng else 0), size

    def _along(self, e) -> float:
        return e.position().y() if self.orient == Qt.Vertical else e.position().x()

    def enterEvent(self, e) -> None:
        self._fat.to(1.0)

    def leaveEvent(self, e) -> None:
        if self._grab is None:
            self._fat.to(0.0)

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        at, (start, size) = self._along(e), self._span()
        if not start <= at <= start + size:  # 点空白处：翻一页
            self.bar.setValue(self.bar.value() + (self.bar.pageStep() if at > start else -self.bar.pageStep()))
            return
        self._grab = (at, self.bar.value())

    def mouseMoveEvent(self, e) -> None:
        if self._grab is None:
            return
        _s, size = self._span()
        free = (self.height() if self.orient == Qt.Vertical else self.width()) - 8 - size
        if free > 0:
            self.bar.setValue(round(self._grab[1] + (self._along(e) - self._grab[0]) / free
                                    * (self.bar.maximum() - self.bar.minimum())))

    def mouseReleaseEvent(self, e) -> None:
        self._grab = None
        if not self.underMouse():
            self._fat.to(0.0)

    def wheelEvent(self, e) -> None:
        QApplication.sendEvent(self.area.viewport(), e)

    def paintEvent(self, e) -> None:
        p = _painter(self)
        start, size = self._span()
        t = self._fat.value()
        w = 3 + 3 * t
        off = self.WIDTH - 3 - w
        r = QRectF(off, start, w, size) if self.orient == Qt.Vertical else QRectF(start, off, size, w)
        p.setPen(Qt.NoPen)
        p.setBrush(pal("scroll"))
        p.drawRoundedRect(r, w / 2, w / 2)


class _SmoothScroll:
    """QAbstractScrollArea 的混入：浮动细滚动条 + 滚轮平滑滚动。到头了把滚轮交给外面那层。"""
    NOTCH = 96  # 滚轮一格滚多少像素

    def _init_scroll(self, horizontal: bool = False) -> None:
        self._wheel = _Glide(self, 0.0, 220)
        self._wheel.moved.connect(self._wheel_step)
        self._wheel_to: float | None = None
        self._wheel_set: int | None = None
        super().setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        super().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.vScrollBar = _ScrollHandle(self, Qt.Vertical)
        self.hScrollBar = _ScrollHandle(self, Qt.Horizontal)
        self.hScrollBar.set_allowed(horizontal)

    def setVerticalScrollBarPolicy(self, policy) -> None:
        self.vScrollBar.set_allowed(policy != Qt.ScrollBarAlwaysOff)

    def setHorizontalScrollBarPolicy(self, policy) -> None:
        self.hScrollBar.set_allowed(policy != Qt.ScrollBarAlwaysOff)

    def _wheel_step(self, v: float) -> None:
        bar = self.verticalScrollBar()
        if self._wheel_set is not None and bar.value() != self._wheel_set:  # 中途被别处改了位置（程序回到顶部、拖滑块）
            self._wheel.stop()
            self._wheel_to = None
            return
        bar.setValue(round(v))
        self._wheel_set = bar.value()

    def wheelEvent(self, e) -> None:
        d = e.angleDelta()
        bar = self.verticalScrollBar()
        if e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier) or not d.y():
            super().wheelEvent(e)
            return
        running = self._wheel.state() == QAbstractAnimation.Running and self._wheel_to is not None
        base = self._wheel_to if running else bar.value()
        to = min(bar.maximum(), max(bar.minimum(), base - d.y() / 120 * self.NOTCH))
        if to == base and not running:
            e.ignore()
            return
        e.accept()
        if abs(d.y()) < 120:  # 触摸板：本来就是连续的小步，直接跟手
            self._wheel.stop()
            bar.setValue(round(to))
            return
        self._wheel.stop()
        self._wheel_to, self._wheel_set = to, bar.value()
        self._wheel._now = float(bar.value())
        self._wheel.to(to)


class ScrollArea(_SmoothScroll, QScrollArea):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self._init_scroll(horizontal=True)


# ============================================================
#  列表
# ============================================================
class ListItemDelegate(QStyledItemDelegate):
    """列表一行：悬停 / 选中的圆角底、左边的选中条、图标、勾选框、文字。"""
    margin = 2

    def __init__(self, parent: QAbstractItemView) -> None:
        super().__init__(parent)
        self.hoverRow = self.pressedRow = -1

    @property
    def selectedRows(self) -> set[int]:
        return {i.row() for i in self.parent().selectedIndexes()}

    def _inner(self, option) -> QStyleOptionViewItem:
        o = QStyleOptionViewItem(option)
        o.rect = option.rect.adjusted(12, 0, -8, 0)
        return o

    def sizeHint(self, option, index) -> QSize:
        s = super().sizeHint(option, index)
        if index.data(Qt.SizeHintRole) is not None:
            return s
        return QSize(s.width() + 20, max(35, s.height()) + 2 * self.margin)

    def editorEvent(self, event, model, option, index) -> bool:
        return super().editorEvent(event, model, self._inner(option), index)  # 勾选框的点击区域和画的位置一致

    def _drawBackground(self, painter, option, index) -> None:
        row, sel = index.row(), bool(option.state & QStyle.State_Selected)
        hover = row == self.hoverRow
        if not (sel or hover):
            return
        painter.setPen(Qt.NoPen)
        painter.setBrush(pal("selected_hover" if sel and hover else "selected" if sel else "subtle_hover"))
        painter.drawRoundedRect(QRectF(option.rect).adjusted(0, self.margin, 0, -self.margin), 5, 5)

    def _drawIndicator(self, painter, option, index) -> None:
        r = QRectF(option.rect).adjusted(0, self.margin, 0, -self.margin)
        h = r.height() - 2 * round(0.257 * r.height())
        painter.setPen(Qt.NoPen)
        painter.setBrush(themeColor())
        painter.drawRoundedRect(QRectF(r.x(), r.center().y() - h / 2, 3, h), 1.5, 1.5)

    def paint(self, painter, option, index) -> None:
        view = self.parent()
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        self._drawBackground(painter, option, index)
        if option.state & QStyle.State_Selected and view.horizontalScrollBar().value() == 0:
            self._drawIndicator(painter, option, index)
        o = self._inner(option)
        self.initStyleOption(o, index)
        style = view.style()
        enabled = bool(option.state & QStyle.State_Enabled) and bool(index.flags() & Qt.ItemIsEnabled)
        shift = 0
        if o.features & QStyleOptionViewItem.HasCheckIndicator:
            shift = 6  # 勾选框画得比系统的大，后面的往右让一点
            self._check(painter, QRectF(style.subElementRect(QStyle.SE_ItemViewItemCheckIndicator, o, view)),
                        o.checkState, enabled)
        if o.features & QStyleOptionViewItem.HasDecoration and not o.icon.isNull():
            o.icon.paint(painter, style.subElementRect(QStyle.SE_ItemViewItemDecoration, o, view).translated(shift, 0), Qt.AlignCenter,
                         QIcon.Normal if enabled else QIcon.Disabled)
        if o.text:
            r = style.subElementRect(QStyle.SE_ItemViewItemText, o, view).adjusted(4 + shift, 0, -2, 0)
            painter.setFont(o.font)
            brush = index.data(Qt.ForegroundRole)
            painter.setPen(pal("text_off") if not enabled else brush.color() if brush is not None else pal("text"))
            lines = o.text.split("\n")
            fm = QFontMetrics(o.font)
            painter.drawText(r, Qt.AlignLeft | Qt.AlignVCenter,
                             "\n".join(fm.elidedText(t, Qt.ElideRight, r.width()) for t in lines))
        painter.restore()

    @staticmethod
    def _check(p: QPainter, r: QRectF, state, enabled: bool) -> None:
        side = 18.0
        b = QRectF(round(r.center().x() - side / 2), round(r.center().y() - side / 2), side, side)
        if state == Qt.Checked:
            p.setPen(Qt.NoPen)
            p.setBrush(themeColor() if enabled else pal("accent_off"))
            p.drawRoundedRect(b, 4, 4)
            FluentIcon.CHECK.draw(p, b.adjusted(3, 3, -3, -3), QColor(qconfig.accent["ink"]))
        else:
            p.setPen(QPen(pal("ring") if enabled else pal("accent_off"), 1))
            p.setBrush(pal("subtle_down"))
            p.drawRoundedRect(b.adjusted(.5, .5, -.5, -.5), 3.5, 3.5)


class ListWidget(_SmoothScroll, _Themed, QListWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFont(getFont())
        self.setFrameShape(QFrame.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setViewportMargins(4, 0, 4, 0)
        self.setMouseTracking(True)
        self._init_scroll()
        self.setItemDelegate(ListItemDelegate(self))
        self._watch_theme()

    def _theme_changed(self) -> None:
        self.viewport().update()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self.doItemsLayout()  # Qt 只会把行加宽、不会收窄：不重排的话窗口变窄时右边的按钮被切掉

    def _hover(self, row: int) -> None:
        d = self.itemDelegate()
        if getattr(d, "hoverRow", row) != row:
            d.hoverRow = row
            self.viewport().update()

    def viewportEvent(self, e) -> bool:
        if e.type() == QEvent.MouseMove:
            self._hover(self.indexAt(e.position().toPoint()).row())
        elif e.type() in (QEvent.Leave, QEvent.Hide):
            self._hover(-1)
        return super().viewportEvent(e)


# ============================================================
#  输入框
# ============================================================
def _input_palette(w: QWidget) -> None:
    p = w.palette()
    for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        off = group == QPalette.Disabled
        p.setColor(group, QPalette.Text, pal("text_off" if off else "text"))
        p.setColor(group, QPalette.WindowText, pal("text_off" if off else "text"))
        p.setColor(group, QPalette.PlaceholderText, pal("text_off" if off else "text3"))
        p.setColor(group, QPalette.Highlight, themeColor())
        p.setColor(group, QPalette.HighlightedText, QColor(qconfig.accent["ink"]))
        p.setColor(group, QPalette.Base, QColor(0, 0, 0, 0))
    w.setPalette(p)


def _input_box(w: QWidget, focused: bool) -> None:
    """输入框的底：得到焦点时底色变实、下边线换成强调色。"""
    p = _painter(w)
    if not w.isEnabled():
        _box(p, w.rect(), pal("fill_off"), pal("edge"))
        return
    _box(p, w.rect(), pal("fill_edit" if focused else "fill_hover" if w.underMouse() else "fill"), pal("edge"))
    _bottom_line(p, w.rect(), themeColor() if focused else pal("edge_input"), width=2 if focused else 1)


class LineEdit(_Themed, QLineEdit):
    _EXTRA = 0  # 右边另外留的宽度（搜索图标）

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFont(getFont())
        self.setFixedHeight(33)
        self._clear = TransparentToolButton(FluentIcon.CLOSE, self)
        self._clear.setIconSize(QSize(10, 10))
        self._clear.setFixedSize(27, 23)
        self._clear.setCursor(Qt.ArrowCursor)
        self._clear.setFocusPolicy(Qt.NoFocus)
        self._clear.clicked.connect(self._clear_text)
        self._clear.hide()
        self._can_clear = False
        self.textChanged.connect(lambda _t: self._sync_clear())
        self._set_padding()
        self._watch_theme()
        _input_palette(self)

    def _clear_text(self) -> None:
        self.clear()
        self.textEdited.emit("")

    def _set_padding(self) -> None:
        right = 10 + self._EXTRA + (27 if self._can_clear else 0)
        self.setStyleSheet(f"QLineEdit{{background:transparent;border:none;padding:0 {right}px 0 10px}}")

    def setClearButtonEnabled(self, on: bool) -> None:
        self._can_clear = bool(on)
        self._set_padding()
        self._sync_clear()

    def isClearButtonEnabled(self) -> bool:
        return self._can_clear

    def _sync_clear(self) -> None:
        self._clear.setVisible(self._can_clear and self.hasFocus() and bool(self.text()) and self.isEnabled())

    def _theme_changed(self) -> None:
        _input_palette(self)
        self.update()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._clear.move(self.width() - 5 - self._EXTRA - 27, 5)

    def focusInEvent(self, e) -> None:
        super().focusInEvent(e)
        self._sync_clear()
        self.update()

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        self._sync_clear()
        self.update()

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, e) -> None:
        _input_box(self, self.hasFocus())
        super().paintEvent(e)


class SearchLineEdit(LineEdit):
    _EXTRA = 24

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setClearButtonEnabled(True)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        FluentIcon.SEARCH.draw(_painter(self), QRectF(self.width() - 28, (self.height() - 14) / 2, 14, 14), pal("text2"))


class PlainTextEdit(_SmoothScroll, _Themed, QPlainTextEdit):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFont(getFont())
        self.setFrameShape(QFrame.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.setViewportMargins(8, 6, 8, 6)
        self._init_scroll(horizontal=True)
        self._watch_theme()
        _input_palette(self)

    def wheelEvent(self, e) -> None:
        QPlainTextEdit.wheelEvent(self, e)  # 文本框按行滚，不做像素平滑

    def _theme_changed(self) -> None:
        _input_palette(self)
        self.update()

    def event(self, e) -> bool:
        if e.type() == QEvent.Paint:
            _input_box(self, self.hasFocus())
            return True
        if e.type() in (QEvent.FocusIn, QEvent.FocusOut, QEvent.Enter, QEvent.Leave):
            self.update()
        return super().event(e)


class _StepButton(_Themed, QAbstractButton):
    """数字框右边的加 / 减按钮：按住连续变。"""

    def __init__(self, icon, box: QAbstractSpinBox, step: int) -> None:
        super().__init__(box)
        self._ic, self._step, self._box = icon, step, box
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.ArrowCursor)
        self.setAutoRepeat(True)
        self.setAutoRepeatDelay(350)
        self.setAutoRepeatInterval(60)
        self.clicked.connect(lambda: box.stepBy(step))
        self._watch_theme()

    def enterEvent(self, e) -> None:
        self.update()

    def leaveEvent(self, e) -> None:
        self.update()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        if self.isEnabled() and self.underMouse():
            _box(p, self.rect(), pal("subtle_down" if self.isDown() else "subtle_hover"), None, 4)
        side = min(12, self.height() - 2)
        self._ic.draw(p, QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side),
                      pal("text2") if self.isEnabled() else pal("text_off"))


class _SpinMixin(_Themed):
    STACKED = False  # 加减按钮上下叠（窄）还是左右排

    def _init_spin(self) -> None:
        self.setFont(getFont())
        self.setFixedHeight(33)
        self.setFrame(False)
        self.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.setFocusPolicy(Qt.StrongFocus)
        right = 28 if self.STACKED else 80
        kind = "QDoubleSpinBox" if isinstance(self, QDoubleSpinBox) else "QSpinBox"
        self.setStyleSheet(f"{kind}{{background:transparent;border:none;padding:0 {right}px 0 9px}}"
                           "QLineEdit{background:transparent;border:none}")
        self.upButton = _StepButton(FluentIcon.CHEVRON_UP, self, 1)
        self.downButton = _StepButton(FluentIcon.CHEVRON_DOWN_MED, self, -1)
        for b in (self.upButton, self.downButton):
            b.setFixedSize(*((22, 13) if self.STACKED else (31, 23)))
        self.lineEdit().installEventFilter(self)
        self._watch_theme()
        self._theme_changed()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        longest = max(fm.horizontalAdvance(self.prefix() + self.textFromValue(v) + self.suffix())
                      for v in (self.minimum(), self.maximum()))
        return QSize(longest + (28 if self.STACKED else 80) + 16, 33)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _theme_changed(self) -> None:
        _input_palette(self)
        _input_palette(self.lineEdit())
        self.update()

    def eventFilter(self, obj, e) -> bool:
        if e.type() in (QEvent.FocusIn, QEvent.FocusOut, QEvent.Enter, QEvent.Leave):
            self.update()
        return False

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.STACKED:
            self.upButton.move(self.width() - 26, 3)
            self.downButton.move(self.width() - 26, 17)
        else:
            self.upButton.move(self.width() - 71, 5)
            self.downButton.move(self.width() - 35, 5)

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.update()

    def wheelEvent(self, e) -> None:
        if self.hasFocus():  # 滚动页面时光标经过数字框，不会误改
            super().wheelEvent(e)
        else:
            e.ignore()

    def paintEvent(self, e) -> None:
        _input_box(self, self.hasFocus() or self.lineEdit().hasFocus())


class SpinBox(_SpinMixin, QSpinBox):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._init_spin()


class DoubleSpinBox(_SpinMixin, QDoubleSpinBox):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._init_spin()


class CompactSpinBox(_SpinMixin, QSpinBox):
    STACKED = True

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._init_spin()


# ============================================================
#  下拉框
# ============================================================
class _Popup(QWidget):
    """下拉框弹出的列表。点外面 / Esc 关，点一项或回车选中。"""
    MARGIN, MAX_ROWS = 12, 9

    def __init__(self, box: "ComboBox") -> None:
        super().__init__(box, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setAttribute(Qt.WA_NoMouseReplay)  # 点下拉框本身来收起时，不要马上又弹开
        self.box = box
        lay = QVBoxLayout(self)
        m = self.MARGIN
        lay.setContentsMargins(m, m + 4, m, m + 4)
        self.list = ListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        for i in range(box.count()):
            self.list.addItem(box.itemText(i))
            if box._items[i]["icon"] is not None:
                ic = box._items[i]["icon"]
                self.list.item(i).setIcon(ic if isinstance(ic, QIcon) else ic.icon())
        self.list.setCurrentRow(box.currentIndex())
        self.list.itemClicked.connect(lambda it: self._pick(self.list.row(it)))
        self.list.installEventFilter(self)
        lay.addWidget(self.list)
        self.setFocusProxy(self.list)

    def _pick(self, row: int) -> None:
        box = self.box
        self.close()
        if 0 <= row < box.count():
            box._choose(row)

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self._pick(self.list.currentRow())
                return True
            if e.key() in (Qt.Key_Escape, Qt.Key_F4):
                self.close()
                return True
        return False

    def open(self) -> None:
        n, m = self.list.count(), self.MARGIN
        row = max(1, self.list.sizeHintForRow(0))
        w = max(self.box.width(), self.list.sizeHintForColumn(0) + 16)
        want = min(n, self.MAX_ROWS) * row
        top = self.box.mapToGlobal(QPoint(0, 0))
        scr = QGuiApplication.screenAt(top) or self.box.screen()
        room = scr.availableGeometry()
        below = room.bottom() - (top.y() + self.box.height() + 4) - 8
        above = top.y() - room.top() - 12
        up = below < want + 8 and above > below
        h = min(want, max(row, (above if up else below) - 8))
        self.resize(w + 2 * m, h + 2 * m + 8)
        x = min(max(top.x(), room.left()), room.right() - w) - m
        y = top.y() - 4 - h - 8 - m if up else top.y() + self.box.height() + 4 - m
        self.move(x, y)
        self.show()
        self.list.setFocus()
        if self.list.currentItem() is not None:
            self.list.scrollToItem(self.list.currentItem(), QAbstractItemView.PositionAtCenter)

    def closeEvent(self, e) -> None:
        self.box._popup = None
        self.box.update()
        super().closeEvent(e)

    def paintEvent(self, e) -> None:
        p = _painter(self)
        r = QRectF(self.rect()).adjusted(self.MARGIN, self.MARGIN, -self.MARGIN, -self.MARGIN)
        paint_shadow(p, r, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(pal("flyout"))
        p.drawRoundedRect(r, 8, 8)
        _box(p, r, None, pal("flyout_edge"), 8)


class ComboBox(_KeyFocus, _Themed, QPushButton):
    """下拉框。行为：第一项加进来时自动选中它；选中项真的变了才发信号；清空 / 设成 -1 不发。"""
    currentIndexChanged = Signal(int)
    currentTextChanged = Signal(str)
    activated = Signal(int)  # 只在用户选的时候发

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[dict] = []
        self._index = -1
        self._popup: _Popup | None = None
        self.setFont(getFont())
        self.clicked.connect(lambda: self.showPopup())
        self._watch_theme()

    # ---- 数据 ----
    def count(self) -> int:
        return len(self._items)

    def addItem(self, text: str, icon=None, userData=None) -> None:
        self._items.append({"text": str(text), "icon": icon, "data": userData})
        if len(self._items) == 1:
            self.setCurrentIndex(0)

    def addItems(self, texts) -> None:
        for t in texts:
            self.addItem(t)

    def clear(self) -> None:
        self._items.clear()
        self._index = -1
        self._show_text()

    def itemText(self, i: int) -> str:
        return self._items[i]["text"] if 0 <= i < len(self._items) else ""

    def itemData(self, i: int, role=None):
        return self._items[i]["data"] if 0 <= i < len(self._items) else None

    def setItemText(self, i: int, text: str) -> None:
        if 0 <= i < len(self._items):
            self._items[i]["text"] = str(text)
            if i == self._index:
                self._show_text()

    def setItemData(self, i: int, value) -> None:
        if 0 <= i < len(self._items):
            self._items[i]["data"] = value

    def findData(self, data) -> int:
        return next((i for i, it in enumerate(self._items) if it["data"] == data), -1)

    def findText(self, text: str) -> int:
        return next((i for i, it in enumerate(self._items) if it["text"] == text), -1)

    # ---- 选中 ----
    def currentIndex(self) -> int:
        return self._index

    def currentText(self) -> str:
        return self.itemText(self._index)

    def currentData(self):
        return self.itemData(self._index)

    def setCurrentText(self, text: str) -> None:
        i = self.findText(text)
        if i >= 0:
            self.setCurrentIndex(i)

    def setCurrentIndex(self, i: int) -> None:
        if i == self._index or i >= len(self._items):
            return
        if i < 0:
            self._index = -1
            self._show_text()
            return
        self._index = i
        self._show_text()
        self.currentTextChanged.emit(self._items[i]["text"])
        if i == self._index:  # 上一个信号的处理里可能又改了选中项
            self.currentIndexChanged.emit(i)

    def _show_text(self) -> None:
        self.setText(self.currentText())
        self.updateGeometry()

    def _choose(self, i: int) -> None:
        self.setCurrentIndex(i)
        self.activated.emit(i)

    # ---- 弹出 ----
    def showPopup(self) -> None:
        if self._popup is None and self._items:
            self._popup = _Popup(self)
            self._popup.open()

    def hidePopup(self) -> None:
        if self._popup is not None:
            self._popup.close()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Up, Qt.Key_Down) and not e.modifiers() & Qt.AltModifier:
            i = self._index + (1 if e.key() == Qt.Key_Down else -1)
            if 0 <= i < len(self._items):
                self._choose(i)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F4, Qt.Key_Down, Qt.Key_Up):
            self.showPopup()
        else:
            super().keyPressEvent(e)

    # ---- 外观 ----
    def sizeHint(self) -> QSize:
        w = self.fontMetrics().size(Qt.TextShowMnemonic, self.text()).width() + 44
        return QSize(w, 34)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        on = self.isEnabled()
        down = self.isDown() or self._popup is not None
        _box(p, self.rect(), pal("fill_off" if not on else "fill_down" if down else "fill_hover" if self._hovered() else "fill"),
             pal("edge"))
        if on and not down and not qconfig.dark:
            _bottom_line(p, self.rect(), pal("edge_strong"))
        ink = pal("text_off" if not on else "text2" if down else "text")
        room = self.width() - 12 - 31
        x = 12
        ic = self._items[self._index]["icon"] if 0 <= self._index < len(self._items) else None
        if ic is not None:
            drawIcon(ic, p, QRectF(x, (self.height() - 16) / 2, 16, 16), ink, on)
            x, room = x + 24, room - 24
        p.setFont(self.font())
        p.setPen(ink)
        p.drawText(QRectF(x, 0, room + 4, self.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   self.fontMetrics().elidedText(self.text(), Qt.ElideRight, room + 2))
        FluentIcon.CHEVRON_DOWN_MED.draw(p, QRectF(self.width() - 23, (self.height() - 12) / 2 + (1 if down else 0), 12, 12),
                                         pal("text2") if on else ink)
        if self._kbd:
            _focus_ring(p, self.rect())


# ============================================================
#  滑块
# ============================================================
class _SliderHandle(_Themed, QWidget):
    def __init__(self, slider: "Slider") -> None:
        super().__init__(slider)
        self.slider = slider
        self.setFixedSize(22, 22)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._dot = _Glide(self, 5.0, 100)
        self._dot.moved.connect(lambda _v: self.update())
        self._watch_theme()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        c = QPointF(11, 11)
        p.setPen(QPen(pal("edge") if qconfig.dark else QColor(0, 0, 0, 25), 1))
        p.setBrush(pal("thumb"))
        p.drawEllipse(c, 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(themeColor())
        p.drawEllipse(c, self._dot.value(), self._dot.value())
        if self.slider._kbd:
            p.setPen(QPen(pal("text"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, 10, 10)


class Slider(_Themed, QSlider):
    """滑块：点哪儿跳到哪儿，接着能拖。handle 是圆钮（单独一个控件）。"""

    def __init__(self, *args) -> None:
        orient = next((a for a in args if isinstance(a, Qt.Orientation)), Qt.Horizontal)
        _i, _t, parent = _split_args([a for a in args if not isinstance(a, Qt.Orientation)])
        self._kbd = False
        super().__init__(orient, parent)
        self.setFont(getFont())
        (self.setMinimumHeight if orient == Qt.Horizontal else self.setMinimumWidth)(22)
        self.setSizePolicy(QSizePolicy.Expanding if orient == Qt.Horizontal else QSizePolicy.Fixed,
                           QSizePolicy.Fixed if orient == Qt.Horizontal else QSizePolicy.Expanding)
        self.handle = _SliderHandle(self)
        self.valueChanged.connect(lambda _v: self._place())
        self.rangeChanged.connect(lambda _a, _b: self._place())
        self._watch_theme()

    def _length(self) -> int:
        return max(1, (self.width() if self.orientation() == Qt.Horizontal else self.height()) - 22)

    def _ratio(self) -> float:
        span = self.maximum() - self.minimum()
        return (self.value() - self.minimum()) / span if span else 0.0

    def _place(self) -> None:
        at = round(self._ratio() * self._length())
        if self.orientation() == Qt.Horizontal:
            self.handle.move(at, (self.height() - 22) // 2)
        else:
            self.handle.move((self.width() - 22) // 2, self._length() - at)
        self.update()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def _follow(self, e) -> None:
        pos = e.position()
        t = (pos.x() - 11) / self._length() if self.orientation() == Qt.Horizontal else 1 - (pos.y() - 11) / self._length()
        self.setValue(round(self.minimum() + min(1.0, max(0.0, t)) * (self.maximum() - self.minimum())))

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            e.ignore()
            return
        self.setSliderDown(True)
        self.handle._dot.to(4.0)
        self._follow(e)

    def mouseMoveEvent(self, e) -> None:
        if self.isSliderDown():
            self._follow(e)

    def mouseReleaseEvent(self, e) -> None:
        if self.isSliderDown():
            self.setSliderDown(False)
            self.handle._dot.to(6.5 if self.underMouse() else 5.0)

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.handle._dot.to(6.5)

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.handle._dot.to(5.0)

    def focusInEvent(self, e) -> None:
        self._kbd = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(e)
        self.handle.update()

    def focusOutEvent(self, e) -> None:
        self._kbd = False
        super().focusOutEvent(e)
        self.handle.update()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        p.setPen(Qt.NoPen)
        at = self._ratio() * self._length()
        if self.orientation() == Qt.Horizontal:
            y = self.height() / 2 - 2
            whole, part = QRectF(11, y, self._length(), 4), QRectF(11, y, at, 4)
        else:
            x = self.width() / 2 - 2
            whole, part = QRectF(x, 11, 4, self._length()), QRectF(x, 11 + self._length() - at, 4, at)
        p.setBrush(pal("track"))
        p.drawRoundedRect(whole, 2, 2)
        p.setBrush(themeColor())
        p.drawRoundedRect(part, 2, 2)


# ============================================================
#  卡片
# ============================================================
class SimpleCardWidget(_Themed, QFrame):
    RADIUS = 8

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFont(getFont())
        self._watch_theme()

    plain = None  # 返回颜色的函数：不画卡片，只在上边画一条这个颜色的细线

    def paintEvent(self, e) -> None:
        if self.plain is not None:
            _painter(self).fillRect(QRect(0, 0, self.width(), 1), self.plain())
            return
        _box(_painter(self), self.rect(), pal("card"), pal("card_edge"), self.RADIUS)


class SettingCard(_Themed, QFrame):
    """设置的一行：图标 · 标题 / 说明 · 右边放控件。
    hBoxLayout：0 图标，1 间隔，2 文字（vBoxLayout），3 间隔，4 弹性空白，后面由使用者加。"""

    def __init__(self, icon, title: str, content: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setFont(getFont())
        self.iconLabel = IconWidget(icon, self)
        self.iconLabel.setFixedSize(16, 16)
        self.titleLabel = BodyLabel(title, self)
        self.contentLabel = CaptionLabel(content or "", self)
        self.contentLabel.setTextColor(QColor(0, 0, 0, 158), QColor(255, 255, 255, 197))
        self.contentLabel.setVisible(bool(content))
        self.setFixedHeight(70 if content else 50)
        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(16, 0, 0, 0)
        self.hBoxLayout.setSpacing(0)
        self.hBoxLayout.setAlignment(Qt.AlignVCenter)
        self.vBoxLayout = QVBoxLayout()
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.setAlignment(Qt.AlignVCenter)
        self.vBoxLayout.addWidget(self.titleLabel, 0, Qt.AlignLeft)
        self.vBoxLayout.addWidget(self.contentLabel, 0, Qt.AlignLeft)
        self.hBoxLayout.addWidget(self.iconLabel, 0, Qt.AlignLeft)
        self.hBoxLayout.addSpacing(16)
        self.hBoxLayout.addLayout(self.vBoxLayout)
        self.hBoxLayout.addSpacing(16)
        self.hBoxLayout.addStretch(1)
        self._watch_theme()

    def setTitle(self, title: str) -> None:
        self.titleLabel.setText(title)

    def setContent(self, content: str) -> None:
        self.contentLabel.setText(content)
        self.contentLabel.setVisible(bool(content))

    plain = None  # 返回颜色的函数：不画卡片，只在上边画一条这个颜色的细线

    def paintEvent(self, e) -> None:
        if self.plain is not None:
            _painter(self).fillRect(QRect(0, 0, self.width(), 1), self.plain())
            return
        _box(_painter(self), self.rect(), pal("card"), pal("card_edge"), 6)


class SettingCardGroup(QWidget):
    """一组设置卡。vBoxLayout：0 标题，1 间隔，2 卡片（cardLayout）。"""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setFont(getFont())
        self.titleLabel = SubtitleLabel(title, self)
        self.vBoxLayout = QVBoxLayout(self)
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.setAlignment(Qt.AlignTop)
        self.cardLayout = QVBoxLayout()
        self.cardLayout.setContentsMargins(0, 0, 0, 0)
        self.cardLayout.setSpacing(2)
        self.vBoxLayout.addWidget(self.titleLabel)
        self.vBoxLayout.addSpacing(12)
        self.vBoxLayout.addLayout(self.cardLayout)

    def addSettingCard(self, card: QWidget) -> None:
        card.setParent(self)
        self.cardLayout.addWidget(card)

    def adjustSize(self) -> None:
        """只按内容改高度，宽度由外面的布局定。"""
        self.vBoxLayout.activate()
        self.updateGeometry()


class FlowLayout(QLayout):
    """从左往右排，放不下换行；藏起来的不占位置。"""

    def __init__(self, parent=None, needAni: bool = False) -> None:
        super().__init__(parent)
        self._list: list = []
        self._h, self._v = 10, 10

    def setHorizontalSpacing(self, n: int) -> None:
        self._h = n
        self.invalidate()

    def setVerticalSpacing(self, n: int) -> None:
        self._v = n
        self.invalidate()

    def horizontalSpacing(self) -> int:
        return self._h

    def verticalSpacing(self) -> int:
        return self._v

    def addItem(self, item) -> None:
        self._list.append(item)

    def count(self) -> int:
        return len(self._list)

    def itemAt(self, i: int):
        return self._list[i] if 0 <= i < len(self._list) else None

    def takeAt(self, i: int):
        if not 0 <= i < len(self._list):
            return None
        item = self._list.pop(i)
        self.invalidate()
        return item

    def removeAllWidgets(self) -> None:
        """只从布局里拿掉，控件由使用者处理。"""
        while self._list:
            self._list.pop()
        self.invalidate()

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return self._arrange(QRect(0, 0, w, 0), False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        s = QSize()
        for it in self._list:
            if not it.isEmpty():
                s = s.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _arrange(self, rect: QRect, move: bool) -> int:
        m = self.contentsMargins()
        left, right = rect.x() + m.left(), rect.right() - m.right()
        x, y, row = left, rect.y() + m.top(), 0
        for it in self._list:
            if it.isEmpty():
                continue
            s = it.sizeHint()
            if row and x + s.width() - 1 > right:
                x, y, row = left, y + row + self._v, 0
            if move:
                it.setGeometry(QRect(QPoint(x, y), s))
            x += s.width() + self._h
            row = max(row, s.height())
        return y + row + m.bottom() - rect.y()


# ============================================================
#  悬停提示
# ============================================================
class _Tip(QWidget):
    MARGIN = 10

    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(parent, Qt.ToolTip | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        m = self.MARGIN
        lay = QVBoxLayout(self)
        lay.setContentsMargins(m + 9, m + 6, m + 9, m + 6)
        self.label = CaptionLabel(text, self)
        if self.label.sizeHint().width() > 420:
            self.label.setWordWrap(True)
            self.label.setFixedWidth(420)
        lay.addWidget(self.label)
        self.adjustSize()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        m = self.MARGIN
        r = QRectF(self.rect()).adjusted(m, m, -m, -m)
        paint_shadow(p, r, 5, 7, 26, 2)
        p.setPen(Qt.NoPen)
        p.setBrush(pal("flyout"))
        p.drawRoundedRect(r, 5, 5)
        _box(p, r, None, pal("flyout_edge"), 5)


class ToolTipFilter(QObject):
    """装在控件上：用自己画的提示代替系统提示。widget.installEventFilter(ToolTipFilter(widget, 300))"""

    def __init__(self, parent: QWidget, showDelay: int = 300) -> None:
        super().__init__(parent)
        self._tip: _Tip | None = None
        self._timer = QTimer(self, singleShot=True, interval=showDelay)
        self._timer.timeout.connect(self._show)

    def eventFilter(self, obj, e) -> bool:
        t = e.type()
        if t == QEvent.ToolTip:
            return True
        if t == QEvent.Enter:
            if obj.toolTip():
                self._timer.start()
        elif t in (QEvent.Leave, QEvent.MouseButtonPress, QEvent.Hide, QEvent.Wheel, QEvent.WindowDeactivate):
            self._hide()
        elif t == QEvent.ToolTipChange and self._tip is not None:
            self._hide()
            if obj.underMouse():
                self._timer.start()
        return False

    def _hide(self) -> None:
        self._timer.stop()
        if self._tip is not None:
            if isValid(self._tip):
                self._tip.hide()
                self._tip.deleteLater()
            self._tip = None

    def _show(self) -> None:
        w = self.parent()
        if w is None or not w.isVisible() or not w.toolTip():
            return
        self._hide()
        tip = self._tip = _Tip(w.toolTip(), w.window())
        m = tip.MARGIN
        at = w.mapToGlobal(QPoint(0, 0))
        scr = QGuiApplication.screenAt(QCursor.pos()) or w.screen()
        room = scr.availableGeometry().adjusted(4 - m, 4 - m, m - 4, m - 4)
        x = at.x() + (w.width() - tip.width()) // 2
        y = at.y() - tip.height() + m - 6
        if y < room.top():
            y = at.y() + w.height() - m + 6
        tip.move(min(max(x, room.left()), room.right() - tip.width()), y)
        tip.show()


# ============================================================
#  右上角通知条
# ============================================================
class InfoBarPosition(Enum):
    TOP = 0
    TOP_RIGHT = 1


class InfoBar(_Themed, QWidget):
    """一条通知，几秒后自己消失（duration < 0 不消失）。同一个窗口里的几条往下排。"""
    closedSignal = Signal()
    EDGE, GAP, MAX_TEXT = 24, 12, 460

    def __init__(self, icon: InfoBarIcon, title: str, content: str, duration: int = 1000,
                 position: InfoBarPosition = InfoBarPosition.TOP_RIGHT, parent=None, isClosable: bool = True) -> None:
        super().__init__(parent)
        self._kind, self.position = icon, position
        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(16, 7, 7, 7)
        self.hBoxLayout.setSpacing(12)
        ic = IconWidget(icon, self)
        ic.setFixedSize(16, 16)
        self.titleLabel = StrongBodyLabel(title, self)
        self.contentLabel = BodyLabel(content, self)
        self.contentLabel.setVisible(bool(content))
        self.titleLabel.setVisible(bool(title))
        room = min(self.MAX_TEXT, max(120, parent.width() - 260)) if parent is not None else self.MAX_TEXT
        if "\n" in content or self.contentLabel.sizeHint().width() > room:
            self.contentLabel.setWordWrap(True)
            self.contentLabel.setFixedWidth(min(room, self.contentLabel.sizeHint().width()) if "\n" in content else room)
        self.closeButton = TransparentToolButton(FluentIcon.CLOSE, self)
        self.closeButton.setIconSize(QSize(12, 12))
        self.closeButton.setFixedSize(36, 36)
        self.closeButton.setVisible(isClosable)
        self.closeButton.clicked.connect(self.close)
        self.hBoxLayout.addWidget(ic, 0, Qt.AlignVCenter)
        self.hBoxLayout.addWidget(self.titleLabel, 0, Qt.AlignVCenter)
        self.hBoxLayout.addWidget(self.contentLabel, 0, Qt.AlignVCenter)
        self.hBoxLayout.addWidget(self.closeButton, 0, Qt.AlignTop)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self._slide = _Glide(self, 1.0, 200)
        self._slide.moved.connect(lambda _v: self._place())
        self._y = _Glide(self, 0.0, 167)
        self._y.moved.connect(lambda _v: self._place())
        self._watch_theme()
        self._duration = duration

    def addWidget(self, widget: QWidget, stretch: int = 0) -> None:
        self.hBoxLayout.insertWidget(self.hBoxLayout.indexOf(self.closeButton), widget, stretch, Qt.AlignVCenter)
        if self.isVisible():
            widget.show()  # 布局下一轮才会让它显示，没显示的不算进尺寸
            self.hBoxLayout.activate()
            self.adjustSize()
            self._place()
            self._stack(self.parentWidget())

    @classmethod
    def _bars(cls, parent: QWidget) -> list["InfoBar"]:
        return [b for b in parent.__dict__.setdefault("_info_bars", []) if isValid(b)]

    @classmethod
    def _stack(cls, parent: QWidget) -> None:
        bar = getattr(parent, "titleBar", None)
        y = bar.height() + 8 if bar is not None else cls.EDGE  # 放在标题栏下面，不压住右上角的关闭按钮
        for b in cls._bars(parent):
            b._y.to(float(y), 167 if b._shown else 0)
            b._shown = True
            y += b.height() + cls.GAP

    _shown = False

    def _place(self) -> None:
        par = self.parentWidget()
        if par is None:
            return
        x = par.width() - self.width() - self.EDGE if self.position == InfoBarPosition.TOP_RIGHT else (par.width() - self.width()) // 2
        self.move(round(x + (self.width() + self.EDGE) * self._slide.value()
                        if self.position == InfoBarPosition.TOP_RIGHT else x), round(self._y.value()))

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.Resize and obj is self.parentWidget():
            self._place()
        return False

    def open(self) -> "InfoBar":
        par = self.parentWidget()
        bars = self._bars(par)
        par._info_bars = bars + [self]
        par.installEventFilter(self)
        self.adjustSize()
        self.show()
        self.raise_()
        self._stack(par)
        self._slide.to(0.0)
        if self._duration >= 0:
            QTimer.singleShot(self._duration, self, self.close)
        return self

    def closeEvent(self, e) -> None:
        par = self.parentWidget()
        if par is not None:
            par._info_bars = [b for b in self._bars(par) if b is not self]
            self._stack(par)
        self.closedSignal.emit()
        super().closeEvent(e)

    def paintEvent(self, e) -> None:
        p = _painter(self)
        p.setPen(QPen(pal("flyout_edge"), 1))
        p.setBrush(pal(self._kind.value[2]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 6, 6)

    @classmethod
    def _new(cls, icon, title, content, duration, position, parent) -> "InfoBar":
        return cls(icon, title, content, duration, position, parent).open()

    @classmethod
    def info(cls, title, content="", duration: int = 1000, position=InfoBarPosition.TOP_RIGHT, parent=None):
        return cls._new(InfoBarIcon.INFORMATION, title, content, duration, position, parent)

    @classmethod
    def success(cls, title, content="", duration: int = 1000, position=InfoBarPosition.TOP_RIGHT, parent=None):
        return cls._new(InfoBarIcon.SUCCESS, title, content, duration, position, parent)

    @classmethod
    def warning(cls, title, content="", duration: int = 1000, position=InfoBarPosition.TOP_RIGHT, parent=None):
        return cls._new(InfoBarIcon.WARNING, title, content, duration, position, parent)

    @classmethod
    def error(cls, title, content="", duration: int = 1000, position=InfoBarPosition.TOP_RIGHT, parent=None):
        return cls._new(InfoBarIcon.ERROR, title, content, duration, position, parent)


# ============================================================
#  对话框
# ============================================================
class _DialogCard(_Themed, QFrame):
    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.foot: QWidget | None = None
        self._watch_theme()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(pal("dialog"))
        p.drawRoundedRect(r, 8, 8)
        if self.foot is not None and self.foot.isVisible():  # 按钮那一条：底色深一点，上面一条细线
            top = self.foot.y()
            clip = QPainterPath()
            clip.addRoundedRect(r, 8, 8)
            p.save()
            p.setClipPath(clip)
            p.fillRect(QRectF(0, top, r.width(), r.height() - top), pal("dialog_foot"))
            p.fillRect(QRectF(0, top, r.width(), 1), pal("dialog_line"))
            p.restore()
        _box(p, r, None, pal("flyout_edge"), 8)


class MessageBoxBase(QDialog):
    """盖在主窗口上的对话框：viewLayout 放内容；yesButton / cancelButton 在 buttonLayout 里。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFont(getFont())
        self._host = parent.window() if parent is not None else None
        self._mask = _Glide(self, 1.0, 150)
        self._mask.moved.connect(lambda _v: self.update())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.widget = _DialogCard(self)
        outer.addWidget(self.widget, 0, Qt.AlignCenter)
        self.vBoxLayout = QVBoxLayout(self.widget)
        self.vBoxLayout.setContentsMargins(1, 1, 1, 1)
        self.vBoxLayout.setSpacing(0)
        self.viewLayout = QVBoxLayout()
        self.viewLayout.setContentsMargins(24, 24, 24, 24)
        self.viewLayout.setSpacing(12)
        self.vBoxLayout.addLayout(self.viewLayout, 1)
        self.buttonGroup = QWidget(self.widget)
        self.buttonGroup.setFixedHeight(81)
        self.widget.foot = self.buttonGroup
        self.vBoxLayout.addWidget(self.buttonGroup)
        self.buttonLayout = QHBoxLayout(self.buttonGroup)
        self.buttonLayout.setContentsMargins(24, 24, 24, 24)
        self.buttonLayout.setSpacing(12)
        self.yesButton = PrimaryPushButton("确定", self.buttonGroup)
        self.cancelButton = PushButton("取消", self.buttonGroup)
        for b in (self.yesButton, self.cancelButton):
            b.setMinimumWidth(110)
            b.setFixedHeight(32)
            self.buttonLayout.addWidget(b, 1, Qt.AlignVCenter)
        self.cancelButton.setAutoDefault(False)
        self.yesButton.setDefault(True)
        self.yesButton.clicked.connect(self._yes)
        self.cancelButton.clicked.connect(self.reject)
        if self._host is not None:
            self._host.installEventFilter(self)
            self._cover()

    def validate(self) -> bool:
        return True

    def _yes(self) -> None:
        if self.validate():
            self.accept()

    def _cover(self) -> None:
        """盖住主窗口。主窗口比对话框还小时以它为中心往外撑，但不跑出屏幕。"""
        r = QRect(self._host.mapToGlobal(QPoint(0, 0)), self._host.size())
        need = self.layout().minimumSize() if self.layout() is not None else QSize()
        if need.width() > r.width() or need.height() > r.height():
            c = r.center()
            r.setSize(r.size().expandedTo(need))
            r.moveCenter(c)
            scr = self._host.screen()
            if scr is not None:
                a = scr.availableGeometry()
                r.moveLeft(max(a.left(), min(r.left(), a.right() + 1 - r.width())))
                r.moveTop(max(a.top(), min(r.top(), a.bottom() + 1 - r.height())))
        self.setGeometry(r)

    def eventFilter(self, obj, e) -> bool:
        if obj is self._host and e.type() in (QEvent.Resize, QEvent.Move):
            self._cover()
        return False

    def showEvent(self, e) -> None:
        if self._host is not None:
            self._cover()
        self._mask.setValue(0.0 if _ms(1) else 1.0)
        self._mask.to(1.0)
        super().showEvent(e)

    def paintEvent(self, e) -> None:
        p = _painter(self)
        c = pal("mask")
        c.setAlphaF(c.alphaF() * self._mask.value())
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        round_ = 0 if self._host is None or self._host.isMaximized() or self._host.isFullScreen() else 8  # Win11 窗口是圆角
        area = self.rect() if self._host is None else QRect(self.mapFromGlobal(self._host.mapToGlobal(QPoint(0, 0))), self._host.size())
        p.drawRoundedRect(area & self.rect(), round_, round_)  # 只压暗主窗口，撑出去的部分不压
        paint_shadow(p, self.widget.geometry(), 8, 22, 40, 6)


class MessageBox(MessageBoxBase):
    def __init__(self, title: str, content: str, parent=None) -> None:
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(title, self)
        self.contentLabel = BodyLabel(content, self)
        self.contentLabel.setTextInteractionFlags(Qt.TextSelectableByMouse)
        room = min(520, max(240, (self._host.width() if self._host else 800) - 160))
        if self.contentLabel.sizeHint().width() > room or "\n" in content:
            self.contentLabel.setWordWrap(True)
            self.contentLabel.setMinimumWidth(min(room, self.contentLabel.fontMetrics().size(0, content).width() + 4))
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.contentLabel)
        self.widget.setMinimumWidth(320)


# ============================================================
#  左侧导航
# ============================================================
class NavigationDisplayMode(Enum):
    COMPACT = 0   # 只有图标
    EXPAND = 1    # 图标 + 文字


class NavigationItemPosition(Enum):
    TOP = 0
    BOTTOM = 1


class NavigationWidget(_Themed, QWidget):
    """导航里的一块。子类自己画；isCompacted / isSelected / isEnter / isPressed 是现在的状态。"""
    clicked = Signal(bool)
    EXPAND_WIDTH = 214

    def __init__(self, isSelectable: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.isSelectable = isSelectable
        self.isCompacted = True
        self.isSelected = self.isPressed = self.isEnter = False
        self.setFont(getFont())
        self.setFixedSize(40, 36)
        self._watch_theme()

    def setCompacted(self, isCompacted: bool) -> None:
        self.isCompacted = isCompacted
        self.setFixedSize(40 if isCompacted else self.EXPAND_WIDTH, 36)
        self.update()

    def setSelected(self, on: bool) -> None:
        if self.isSelectable and on != self.isSelected:
            self.isSelected = on
            self.update()

    def enterEvent(self, e) -> None:
        self.isEnter = True
        self.update()

    def leaveEvent(self, e) -> None:
        self.isEnter = self.isPressed = False
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.isPressed = True
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        was, self.isPressed = self.isPressed, False
        self.update()
        if was and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(True)


class NavigationPushButton(NavigationWidget):
    """导航按钮：图标 + 文字。colors() 可以整个换掉（深色导航栏），draw_text 可以换画字的方法。"""

    def __init__(self, icon, text: str, isSelectable: bool = True, parent=None) -> None:
        super().__init__(isSelectable, parent)
        self._ic, self._text = icon, text
        self._kbd = False
        self.setFocusPolicy(Qt.TabFocus if isSelectable else Qt.NoFocus)
        self.setAccessibleName(text)

    def text(self) -> str:
        return self._text

    @staticmethod
    def colors() -> dict:
        return {"text": pal("text"), "current": themeColor(), "hover": pal("subtle_hover"), "selected": pal("selected")}

    @staticmethod
    def draw_text(p: QPainter, rect: QRectF, flags, text: str) -> None:
        p.drawText(rect, int(flags), text)

    def setCompacted(self, isCompacted: bool) -> None:
        super().setCompacted(isCompacted)
        self.setToolTip(self._text if isCompacted else "")

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(True)
        else:
            super().keyPressEvent(e)

    def focusInEvent(self, e) -> None:
        self._kbd = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        self.update()

    def focusOutEvent(self, e) -> None:
        self._kbd = False
        self.update()

    def paintEvent(self, e) -> None:
        p = _painter(self)
        look = type(self).colors()
        if not self.isEnabled():
            p.setOpacity(0.4)
        elif self.isPressed:
            p.setOpacity(0.7)
        hover = self.isEnter and self.isEnabled()
        if self.isSelected or hover:
            _box(p, self.rect(), look["selected" if self.isSelected else "hover"], None)
        ink = look["current" if self.isSelected else "text"]
        drawIcon(self._ic, p, QRectF(12, 10, 16, 16), ink)
        if self._text and not self.isCompacted:
            f = QFont(self.font())
            f.setWeight(QFont.DemiBold if self.isSelected else QFont.Normal)
            p.setFont(f)
            p.setPen(ink)
            type(self).draw_text(p, QRectF(44, 0, self.width() - 56, self.height()), Qt.AlignLeft | Qt.AlignVCenter, self._text)
        if self._kbd:
            p.setPen(QPen(look["text"], 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)


class NavigationInterface(QWidget):
    """左侧导航栏：返回键、上面一组、下面一组。宽度够就展开显示文字，窄了只留图标。"""
    displayModeChanged = Signal(object)
    COMPACT_WIDTH = 48

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: dict[str, NavigationWidget] = {}
        self._click: dict[str, object] = {}
        self.current: str | None = None
        self.displayMode = NavigationDisplayMode.COMPACT
        self._wide, self._from = 322, 1008
        self.returnButton = NavigationPushButton(FluentIcon.BACK, "", False, self)
        self.returnButton.setEnabled(False)
        self.returnButton.setToolTip("返回")
        box = QVBoxLayout(self)
        box.setContentsMargins(5, 6, 3, 6)
        box.setSpacing(4)
        box.addWidget(self.returnButton)
        self._top, self._bottom = QVBoxLayout(), QVBoxLayout()
        for lay in (self._top, self._bottom):
            lay.setSpacing(4)
        box.addLayout(self._top)
        box.addStretch(1)
        box.addLayout(self._bottom)
        self.setFixedWidth(self.COMPACT_WIDTH)

    # ---- 内容 ----
    def addWidget(self, routeKey: str, widget: NavigationWidget, onClick=None,
                  position: NavigationItemPosition = NavigationItemPosition.TOP) -> None:
        widget.setParent(self)
        self.items[routeKey] = widget
        (self._top if position == NavigationItemPosition.TOP else self._bottom).addWidget(widget)
        widget.setCompacted(self.displayMode == NavigationDisplayMode.COMPACT)
        widget.clicked.connect(lambda _u=True: self._clicked(routeKey, onClick))

    def addItem(self, routeKey: str, icon, text: str, onClick=None,
                position: NavigationItemPosition = NavigationItemPosition.TOP) -> NavigationPushButton:
        b = NavigationPushButton(icon, text, True, self)
        b.installEventFilter(ToolTipFilter(b, 400))
        self.addWidget(routeKey, b, onClick, position)
        return b

    def _clicked(self, key: str, onClick) -> None:
        if self.items[key].isSelectable:
            self.setCurrentItem(key)
        if onClick is not None:
            onClick()

    def widget(self, routeKey: str) -> NavigationWidget:
        return self.items[routeKey]

    def setCurrentItem(self, key: str) -> None:
        if key not in self.items:
            return
        self.current = key
        for k, w in self.items.items():
            w.setSelected(k == key)

    def currentWidget(self) -> NavigationWidget | None:
        """选中的那一项（没有 / 没显示时 None）。"""
        w = self.items.get(self.current) if self.current else None
        return w if w is not None and w.isVisible() else None

    # ---- 宽窄 ----
    def setExpandWidth(self, w: int) -> None:
        self._wide = w
        NavigationWidget.EXPAND_WIDTH = w - 10
        self._apply()

    def setMinimumExpandWidth(self, w: int) -> None:
        """窗口至少这么宽才展开。"""
        self._from = w
        self.fit(self.window().width())

    def fit(self, window_width: int) -> None:
        mode = NavigationDisplayMode.EXPAND if window_width >= self._from else NavigationDisplayMode.COMPACT
        if mode != self.displayMode:
            self.displayMode = mode
            self._apply()
            self.displayModeChanged.emit(mode)

    def _apply(self) -> None:
        compact = self.displayMode == NavigationDisplayMode.COMPACT
        for w in self.items.values():
            w.setCompacted(compact)
        self.setFixedWidth(self.COMPACT_WIDTH if compact else self._wide)


# ============================================================
#  主窗口
# ============================================================
class _WindowTitle(TitleBar):
    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.setFixedHeight(48)
        lay = self.hBoxLayout
        lay.setAlignment(Qt.Alignment(0))  # 窗口按钮贴着上边
        for b in (self.minBtn, self.maxBtn, self.closeBtn):
            lay.setAlignment(b, Qt.AlignTop | Qt.AlignRight)
        self.iconLabel = QLabel(self)
        self.iconLabel.setFixedSize(18, 18)
        self.titleLabel = QLabel(self)
        self.titleLabel.setFont(getFont(13))
        self.titleLabel.setContentsMargins(6, 0, 4, 0)
        lay.insertWidget(0, self.iconLabel, 0, Qt.AlignLeft | Qt.AlignVCenter)
        lay.insertWidget(1, self.titleLabel, 0, Qt.AlignLeft | Qt.AlignVCenter)
        parent.windowIconChanged.connect(self._icon)
        parent.windowTitleChanged.connect(self._title)

    def _icon(self, icon) -> None:
        self.iconLabel.setPixmap(QIcon(icon).pixmap(QSize(18, 18), self.devicePixelRatioF()))

    def _title(self, text: str) -> None:
        self.titleLabel.setText(text)
        self.titleLabel.adjustSize()

    def recolor(self) -> None:
        ink = QColor("#FFFFFF" if qconfig.dark else "#000000")
        c = ink.red()
        for b in (self.minBtn, self.maxBtn):
            b.setNormalColor(ink)
            b.setHoverColor(ink)
            b.setPressedColor(ink)
            b.setHoverBackgroundColor(QColor(c, c, c, 26))
            b.setPressedBackgroundColor(QColor(c, c, c, 51))
        self.closeBtn.setNormalColor(ink)


class _PageLayer(_Themed, QFrame):
    """放页面的那一层：左上角圆角，比窗口底亮一点。"""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        box = QVBoxLayout(self)
        box.setContentsMargins(1, 1, 0, 0)
        self.stack = QStackedWidget(self)
        box.addWidget(self.stack)
        self._watch_theme()

    flat = False  # 不画这一层的底和边（页面直接铺在窗口底色上）

    def paintEvent(self, e) -> None:
        if self.flat:
            return
        p = _painter(self)
        w, h, r = self.width() + 20.0, self.height() + 20.0, 8.0
        path = QPainterPath()
        path.addRoundedRect(QRectF(.5, .5, w, h), r, r)  # 右边、下边伸出去：只看得到左上角的圆角
        p.setPen(Qt.NoPen)
        p.setBrush(pal("layer"))
        p.drawPath(path)
        p.setPen(QPen(pal("layer_edge"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)


class StackedWidget(_PageLayer):
    currentChanged = Signal(int)

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.stack.currentChanged.connect(self.currentChanged)

    def addWidget(self, w: QWidget) -> int:
        return self.stack.addWidget(w)

    def currentWidget(self) -> QWidget:
        return self.stack.currentWidget()

    def setCurrentWidget(self, w: QWidget) -> None:
        self.stack.setCurrentWidget(w)

    def widget(self, i: int) -> QWidget:
        return self.stack.widget(i)

    def indexOf(self, w: QWidget) -> int:
        return self.stack.indexOf(w)

    def count(self) -> int:
        return self.stack.count()


class FluentWindow(_Themed, FramelessWindow):
    """主窗口：左侧导航 + 右边页面。底色由 setCustomBackgroundColor 定；开 Mica 时底色透明，露出系统材质。"""
    TITLE_X = 46  # 标题栏让开左上角的返回键

    def __init__(self, parent=None) -> None:
        self._bg = (QColor(243, 243, 243), QColor(32, 32, 32))
        self._mica = False
        self._history: list[QWidget] = []
        super().__init__(parent=parent)
        self.setFont(getFont())
        self.setTitleBar(_WindowTitle(self))
        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.hBoxLayout.setSpacing(0)
        self.navigationInterface = NavigationInterface(self)
        self.stackedWidget = StackedWidget(self)
        self.widgetLayout = QHBoxLayout()
        self.widgetLayout.setContentsMargins(0, 48, 0, 0)
        self.widgetLayout.addWidget(self.stackedWidget)
        self.hBoxLayout.addWidget(self.navigationInterface)
        self.hBoxLayout.addLayout(self.widgetLayout, 1)
        self.stackedWidget.currentChanged.connect(self._page_switched)
        self.navigationInterface.returnButton.clicked.connect(lambda _u=True: self.goBack())
        self._watch_theme()
        self._theme_changed()
        self.titleBar.raise_()

    # ---- 页面 ----
    def addSubInterface(self, interface: QWidget, icon, text: str,
                        position: NavigationItemPosition = NavigationItemPosition.TOP) -> NavigationPushButton:
        key = interface.objectName()
        if not key:
            raise ValueError("页面要先 setObjectName")
        self.stackedWidget.addWidget(interface)
        item = self.navigationInterface.addItem(key, icon, text, lambda: self.switchTo(interface), position)
        if self.stackedWidget.currentWidget() is interface:  # 第一页加进来就是当前页，那时导航项还没建好
            self.navigationInterface.setCurrentItem(key)
        return item

    def switchTo(self, interface: QWidget) -> None:
        self.stackedWidget.setCurrentWidget(interface)

    def _page_switched(self, _i: int) -> None:
        w = self.stackedWidget.currentWidget()
        if w is None:
            return
        self.navigationInterface.setCurrentItem(w.objectName())
        if not self._history or self._history[-1] is not w:
            self._history = (self._history + [w])[-50:]
        self.navigationInterface.returnButton.setEnabled(len(self._history) > 1)

    def goBack(self) -> None:
        if len(self._history) > 1:
            self._history.pop()
            self.switchTo(self._history[-1])
            self.navigationInterface.returnButton.setEnabled(len(self._history) > 1)

    # ---- 底色 ----
    @property
    def backgroundColor(self) -> QColor:
        return QColor(0, 0, 0, 0) if self._mica else QColor(self._bg[1 if qconfig.dark else 0])

    def setCustomBackgroundColor(self, light, dark) -> None:
        self._bg = (QColor(light), QColor(dark))
        self.update()

    def isMicaEffectEnabled(self) -> bool:
        return self._mica

    def _set_mica(self, on: bool) -> None:
        self._mica = on
        self.setAttribute(Qt.WA_NoSystemBackground, on)  # 开着时 Qt 不要先铺一层不透明底
        self.update()

    def setMicaEffectEnabled(self, on: bool) -> None:
        """Mica 只有 Windows 11 有；别的系统上不生效，保持实色底。"""
        can = IS_WIN and sys.getwindowsversion().build >= 22000
        on = bool(on) and can
        if can:
            if on:
                self.windowEffect.setMicaEffect(self.winId(), qconfig.dark)
            elif self._mica:
                self.windowEffect.removeBackgroundEffect(self.winId())
        self._set_mica(on)

    def _theme_changed(self) -> None:
        self.titleBar.recolor() if isinstance(self.titleBar, _WindowTitle) else None
        if self._mica:
            self.windowEffect.setMicaEffect(self.winId(), qconfig.dark)
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), self.backgroundColor)

    def resizeEvent(self, e) -> None:
        if not hasattr(self, "navigationInterface"):  # 底层窗口库在构造时就会改一次尺寸
            return
        self.navigationInterface.fit(self.width())
        self.titleBar.move(self.TITLE_X, 0)
        self.titleBar.resize(self.width() - self.TITLE_X, self.titleBar.height())
