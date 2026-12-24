"""界面设计 token：间距、圆角、字号、动效、颜色。

以 Windows 11「设置」为参照的项目规格，不等同于逐项官方规范。
颜色分浅色 / 深色两套，调用 color(name) 时按当前主题取。
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QEasingCurve, QPointF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication

# ---------- 间距（4 的倍数） ----------
S1, S2, S3, S4, S6, S8, S12 = 4, 8, 12, 16, 24, 32, 48
PAGE_H = 24          # 工具页面左右边距，不为少量信息预留过宽空栏
PAGE_TOP = 24        # 页面顶部
GROUP_GAP = 2        # 同组卡片之间（连成一组）
SECTION_GAP = 20     # 分组标题上方

# ---------- 圆角 ----------
R_CONTROL = 4
R_CARD = 8
R_WALL = 10          # 场景墙的面板和竖条
R_PANEL = 12         # 「产品展台」面板（概览 / 设备 / 续航，2026-12-01 用户选的效果图）

# ---------- 字号（像素） ----------
# 字体层级（2026-12-01 统一）：只用下面这几档，不再出现 11 / 13 / 15 这类零散字号。
#   F_TITLE 28 粗   页面标题（每页只有一个）
#   F_HERO 24 粗    概览当前场景名：页面里最醒目的内容，但比页面标题小一档，两者不打架
#   F_SUBTITLE 20 粗 大读数（轮询率、电量、固件）、详情页设备名
#   F_BODY 14 粗    分组标题、列表 / 表格里的「名字」（设备名、轮询率档位）
#   F_BODY 14 常规  正文、卡片标题、表格里的数值
#   F_CAPTION 12    说明、标签、徽章、表头（灰）
# 粗体只给「是谁」（名字 / 标题），「是多少」（数值）用常规体；满屏粗体等于没有层级。
# 「产品展台」（2026-12-01 用户看过效果图里选定）另加两档细体大字，
# 只给读数和当前场景名用（display_font）：F_STAT 30 设备卡片读数、F_STAT_L 36 详情 / 续航大读数、F_DISPLAY 40 当前场景名。
# 高级感靠「大细字 + 小灰字」的对比，单位一律小一号灰字。
F_CAPTION, F_BODY, F_SUBTITLE, F_HERO, F_TITLE, F_DISPLAY = 12, 14, 20, 24, 28, 40
F_STAT, F_STAT_L = 30, 36
F_WALL, F_STRIP = 44, 24   # 场景墙（2026-12-24）：面板里的场景名 / 竖条上竖排的场景名
L_CAPTION, L_BODY, L_SUBTITLE, L_HERO, L_TITLE = 16, 20, 28, 32, 36
# F_DISPLAY 保留兼容；40 在本项目是大读数角色，不冒充官方 Display 字号。

# ---------- 字体角色（2026-12-02 用户从效果图里选 B「仪表读数」） ----------
# 只有两个角色，页面里不要自己 setFamilies：
#   文字 font()        界面字体（设置里选的，默认微软雅黑 UI）；名字 / 标题用 DemiBold，不要改成 Bold：
#                       GDI ClearType 下雅黑 UI 的 Bold 笔画更粗、彩边更重，看着发毛（2026-12-02 改过一次被用户指出）
#   数字 numeric_font() / display_font()   Bahnschrift（Windows 10 起自带，DIN 风格，数字等宽）；细 / 常规 / 半粗三档，
#                       半粗只给 NUM_SEMIBOLD_MIN 以上的大字，小字自动用常规；里面的中文退回界面字体。没有 Bahnschrift 时退回 Segoe UI。
# GDI 把每个字重登记成单独的字体族（「Bahnschrift SemiBold」），所以按字重取族名，后面再跟通用族名给 DirectWrite 用。
NUM_FAMILY = "Bahnschrift"
NUM_SEMIBOLD_MIN = 18  # 像素；提示卡标准 / 大尺寸的大字、电量圆环用半粗，表格 / 列表里的小数字用常规
_NUM_NAMES = {"light": ("Bahnschrift Light", "Segoe UI Light"),
              "normal": ("Bahnschrift", "Segoe UI"),
              "semibold": ("Bahnschrift SemiBold", "Segoe UI Semibold")}

# ---------- 尺寸 ----------
ROW_H = 64           # 设置卡片一行
ROW_H_S = 48         # 紧凑行
NAV_EXPAND = 224     # 少量一级目的地使用紧凑的展开导航
SCENE_LIST_W = 248   # 场景选择器，不与编辑器争夺宽度
HOME_SPLIT_W = 720   # 概览内容区达到此宽度时并排显示设备 / 记录
SETTINGS_SPLIT_W = 880
HISTORY_ROW_H = 56
DETAIL_ART_W, DETAIL_ART_H = 200, 148
WINDOW_W, WINDOW_H = 1240, 720  # 默认窗体按工具内容取高，不靠拉高卡片填空

# ---------- 动效（毫秒） ----------
T_FAST, T_NORMAL, T_ENTER = 83, 167, 250
T_EXIT = round(T_ENTER * 0.7)
T_SETTLE = 1000      # 新内容的淡黄底褪掉（最近切换新的一行）
T_PAGE = 350         # 换页 / 换场景：卡片依次飞入（每块的时长）
T_OPEN_DELAY = 160   # 从托盘打开窗口：等 Windows 自己的开窗动画播完再飞入
STAGGER = 40         # 一组卡片错开出场的间隔
RISE = 10            # 文字换数时上下移动的距离（像素）
RISE_PAGE = 24       # 卡片飞入时从下面升上来的距离
HOVER_ZOOM = 1.06    # 展台产品图悬停放大
T_PULSE = 600        # 设备刚连上：状态点外扩散一圈（只播一次）


def ease_out() -> QEasingCurve:
    """标准缓出 easeOutCubic cubic-bezier(0.33, 1, 0.68, 1)（进场、数值变化）。
    别用 (0.23, 1, 0.32, 1) 那种尾巴很长的：前一半就走完 98%，剩下的 1~2 像素一格一格挪，看着像停住又抖一下（2026-12-04 用户反馈）。"""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.33, 1.0), QPointF(0.68, 1.0), QPointF(1.0, 1.0))
    return c


def ease_move() -> QEasingCurve:
    """在画面里从 A 挪到 B（选中指示条 / 指示块）：cubic-bezier(0.65, 0, 0.35, 1)。"""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(0.65, 0.0), QPointF(0.35, 1.0), QPointF(1.0, 1.0))
    return c

# ---------- 颜色 ----------
# 配色方案 A「墨黑侧栏」（2026-11-23 用户选定）：取自像素图标的「黄 + 墨黑」。
#   墨黑 = 导航栏（浅色 / 深色主题都是黑底）；暖灰白 / 深灰 = 内容；黄 = 当前项、能点的、进度。
#   黄色不大面积铺底；浅色主题里黄字看不清，文字类强调一律用 accent_text（深琥珀）。
BRAND = "#FFC21A"   # 品牌黄（主题色、主按钮、选中条、进度）
BRAND_DARK = "#FFCC3F"         # 深色主题里的品牌黄（开关、选中条）
BRAND_BUTTON_DARK = "#E6B738"  # 深色主题主按钮的底：暗一档，不刺眼
INK = "#15161B"     # 墨黑（黄底上的字、导航栏）

_LIGHT = {
    "bg": "#E2E4E9", "card": "#FFFFFF", "card2": "#FAF9F6", "stroke": "#E6E3DC", "stroke2": "#D3CFC6",
    "text": "#1B1A17", "text2": "#4F4E4A", "text3": "#5E5C57",
    "hover": QColor(0, 0, 0, 9), "sel": QColor(0, 0, 0, 14),
    "ok": "#0F7B0F", "warn": "#9D5D00", "bad": "#C42B1C",
    "stage_top": "#F6F4EF", "stage_bottom": "#EAE7E0", "floor": QColor(0, 0, 0, 46),
    # 产品展台：面板细边 / 面板里的分隔线 / 产品图后面的柔光
    "panel_edge": QColor(0, 0, 0, 22), "hair": QColor(0, 0, 0, 16),
    "spot_top": "#F8F7F4", "spot_bottom": "#EEECE6", "spot": QColor(255, 255, 255, 230),
    "track": QColor(40, 30, 0, 30),
    "warn_bg": "#FFF4CE",   # 提醒条底色（WinUI InfoBar「警告」）
    "ok_bg": "#DFF6DD", "ok_text": "#0E5C0E", "warn_text": "#7A4800",   # 成功 / 警告提示条的底色和字（WinUI InfoBar）
    "accent_text": "#8A5D00", "accent_bg": "#FFF1C2",   # 强调文字 / 强调徽章底
    # 场景墙：面板 / 面板里的浅槽 / 面板上的字；竖条按轮询率分四档深浅
    "wall_panel": "#FFFFFF", "wall_well": "#ECEDF1", "wall_ink": "#15161B", "wall_ink2": "#4A4C55", "wall_line": "#A9ACB5",
    "full_panel": "#FFFFFF", "full_line": "#E1E3E8",
    "strip_1": "#D3D6DD", "strip_2": "#C8CCD5", "strip_3": "#BABFCA", "strip_4": "#A9AFBC",
    "strip_text": "#15161B", "strip_text2": "#3F424B", "strip_edge": QColor(0, 0, 0, 30), "bar_line": "#8E919C",
    "nav": "#15161B", "nav_text": "#C9C8C2", "nav_text2": "#8A8983", "nav_sel": "#26272E",
}
_DARK = {
    "bg": "#1C1C1E", "card": "#2A2A2E", "card2": "#26262A", "stroke": "#36363C", "stroke2": "#46464D",
    "text": "#F1F0EC", "text2": "#C3C1BA", "text3": "#9C9A93",
    "hover": QColor(255, 255, 255, 11), "sel": QColor(255, 255, 255, 18),
    "ok": "#6CCB5F", "warn": "#FCE100", "bad": "#FF99A4",
    "stage_top": "#35353A", "stage_bottom": "#29292D", "floor": QColor(0, 0, 0, 120),
    "panel_edge": QColor(255, 255, 255, 16), "hair": QColor(255, 255, 255, 14),
    "spot_top": "#303035", "spot_bottom": "#26262A", "spot": QColor(255, 255, 255, 26),
    "track": QColor(255, 255, 255, 34),
    "warn_bg": "#433519",
    "ok_bg": "#393D1B", "ok_text": "#9FE08F", "warn_text": "#FCE100",
    "accent_text": "#FFD45C", "accent_bg": "#3D3216",
    "wall_panel": "#E9E9E5", "wall_well": "#D9D9D3", "wall_ink": "#15161B", "wall_ink2": "#484950", "wall_line": "#A3A49F",
    "full_panel": "#26272C", "full_line": "#3A3C43",
    "strip_1": "#292A30", "strip_2": "#34363D", "strip_3": "#42444D", "strip_4": "#535661",
    "strip_text": "#F4F4F2", "strip_text2": "#B9BBC2", "strip_edge": QColor(0, 0, 0, 90), "bar_line": "#6B6D77",
    "nav": "#101114", "nav_text": "#BDBCB6", "nav_text2": "#7C7B76", "nav_sel": "#23242A",
}

# 轮询率档位：只用于小色点 / 数字，不做大面积底色。暖色由浅到深：越高越「热」
#   最高档不用红色（红色留给「失败」）。
_RATE_LIGHT = [(500, "#6E6B64"), (1000, "#8A5D00"), (4000, "#B45309"), (8000, "#C2410C")]
_RATE_DARK = [(500, "#A6A49E"), (1000, "#FFD45C"), (4000, "#FFB547"), (8000, "#FF8F4D")]


def _dark() -> bool:
    from ui_kit import isDarkTheme
    return isDarkTheme()


def color(name: str, *, dark: bool | None = None) -> QColor:
    v = (_DARK if (_dark() if dark is None else dark) else _LIGHT)[name]
    return QColor(v)


def css(name: str) -> str:
    """样式表里用的颜色字符串（带透明度）。"""
    c = color(name)
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha() / 255:.3f})"


def rate_color(rate: int | None, *, dark: bool | None = None) -> QColor:
    tiers = _RATE_DARK if (_dark() if dark is None else dark) else _RATE_LIGHT
    for limit, c in tiers:
        if rate is not None and rate <= limit:
            return QColor(c)
    return QColor(tiers[-1][1])


def font(size: int = F_BODY, weight=QFont.Normal, base: QFont | None = None) -> QFont:
    """继承用户的界面字体，仅指定角色字号和字重。"""
    f = QFont(base) if base is not None else QFont(QGuiApplication.font())
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def _weight_value(weight) -> int:
    return int(getattr(weight, "value", weight))


@lru_cache(maxsize=None)
def _has_family(name: str) -> bool:
    """装了哪些字体运行中不会变：查一次记住（每次查要零点几毫秒，动画每帧都会问好几遍）。"""
    return QFontDatabase.hasFamily(name)


def _num_families(weight, base: QFont) -> list[str]:
    """数字字体的族名列表：按字重取 Bahnschrift 的族名，再接界面字体（中文用）。"""
    w = _weight_value(weight)
    key = "light" if w < 400 else ("semibold" if w >= 600 else "normal")
    named, fallback = _NUM_NAMES[key]
    has_num = _has_family(NUM_FAMILY)
    head = [named, NUM_FAMILY] if has_num else [fallback, "Segoe UI"]
    text = [f for f in base.families() if f not in head] or [base.family()]
    if key == "light":  # 中文也要细体：GDI 里细体同样是单独的族名（「Microsoft YaHei UI Light」）
        text = [lf for f in text for lf in (f + " Light", f) if lf == f or _has_family(lf)]
    return list(dict.fromkeys(head + text))


def numeric_font(size: int = F_BODY, weight=QFont.Normal, base: QFont | None = None) -> QFont:
    """数字角色（读数、电量、轮询率、时间）：Bahnschrift，中文退回界面字体。"""
    if _weight_value(weight) >= 600 and size < NUM_SEMIBOLD_MIN:
        weight = QFont.Normal  # 小字号的半粗在 GDI ClearType 下彩边重、发毛（2026-12-02 用户反馈），只给大字用
    f = font(size, weight, base)
    f.setFamilies(_num_families(weight, f))
    f.setKerning(False)
    try:
        # Qt 6.8.1 的 Python Tag 绑定缺少字符串构造；不提高打包依赖版本。
        f.setFeature(QFont.Tag("tnum"), 1)
    except (AttributeError, TypeError):
        pass
    return f


def display_font(size: int = F_STAT, base: QFont | None = None) -> QFont:
    """大号细体（展台读数、当前场景名）：Bahnschrift Light，中文退回界面字体的细体。"""
    return numeric_font(size, QFont.Light, base)


def motion_duration(milliseconds: int) -> int:
    app = QGuiApplication.instance()
    return 0 if app is not None and app.property("reduceMotion") else milliseconds
