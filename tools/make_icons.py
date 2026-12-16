"""从微软 Fluent UI System Icons（MIT）生成 ui_icons.py。

用法：npm pack @fluentui/svg-icons && tar xzf fluentui-svg-icons-*.tgz && pip install svgelements
      python tools/make_icons.py package/icons ui_icons.py
取 20 网格的那一套（四周各留 2，真正的图形是 16×16），路径全部换成绝对坐标的 M / L / C / Z。
"""
import json
import re
import sys
from pathlib import Path

from svgelements import Arc, Close, CubicBezier, Line, Move, Path as SvgPath, QuadraticBezier

NAMES = {
    "ADD": "add", "ALBUM": "album", "ALIGNMENT": "text_align_left", "APPLICATION": "apps_add_in",
    "BACK": "arrow_left", "BRIGHTNESS": "weather_sunny", "BRUSH": "paint_brush", "CHECK": "checkmark",
    "CHEVRON_DOWN_MED": "chevron_down", "CHEVRON_UP": "chevron_up", "CLOSE": "dismiss", "CONNECT": "plug_connected",
    "COPY": "copy", "DELETE": "delete", "DEVELOPER_TOOLS": "wrench_screwdriver", "DOWN": "arrow_down",
    "DOWNLOAD": "arrow_download", "EDIT": "edit", "FEEDBACK": "person_feedback", "FILTER": "filter",
    "FINGERPRINT": "fingerprint", "FOLDER": "folder", "FONT": "text_font", "GAME": "games", "GLOBE": "globe",
    "HEADPHONE": "headphones", "HISTORY": "history", "HOME": "home", "INFO": "info", "IOT": "iot",
    "LANGUAGE": "local_language", "LAYOUT": "layout_row_two_split_top", "LEAF": "leaf_one", "LINK": "link",
    "MEGAPHONE": "megaphone", "MESSAGE": "chat", "MICROPHONE": "mic", "MINIMIZE": "arrow_minimize",
    "MIX_VOLUMES": "device_eq", "MOVE": "arrow_move", "MUSIC": "music_note_2", "PALETTE": "color", "PAUSE": "pause",
    "PHONE": "phone", "PHOTO": "image", "PIN": "pin", "PLAY": "play", "POWER_BUTTON": "power", "REMOVE": "subtract",
    "RETURN": "arrow_undo", "RINGER": "alert", "SAVE": "save", "SAVE_AS": "save_edit", "SEARCH": "search",
    "SEND": "send", "SETTING": "settings", "SPEAKERS": "speaker_2", "SPEED_HIGH": "top_speed",
    "SPEED_MEDIUM": "gauge", "STOP_WATCH": "timer", "SYNC": "arrow_sync", "TAG": "tag", "TILES": "keyboard",
    "TRANSPARENT": "transparency_square", "UP": "arrow_up", "UPDATE": "arrow_clockwise", "VIEW": "eye",
    "VOLUME": "speaker_2", "ZOOM": "resize",
    "CLOUD": "cloud", "QUIET_HOURS": "mic_sparkle", "SPEED_OFF": "gauge", "UNIT": "arrow_minimize_vertical",
    "STATUS_INFO": "info:filled", "STATUS_OK": "checkmark_circle:filled",
    "STATUS_WARN": "warning:filled", "STATUS_ERROR": "error_circle:filled",
}


def num(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def flat(d: str) -> str:
    out = []

    def cubic(c) -> None:
        out.append("C" + " ".join(num(v) for p in (c.control1, c.control2, c.end) for v in (p.x, p.y)))
    for s in SvgPath(d):
        if isinstance(s, Move):
            out.append(f"M{num(s.end.x)} {num(s.end.y)}")
        elif isinstance(s, Close):
            out.append("Z")
        elif isinstance(s, Line):
            out.append(f"L{num(s.end.x)} {num(s.end.y)}")
        elif isinstance(s, CubicBezier):
            cubic(s)
        elif isinstance(s, QuadraticBezier):
            a, q, b = s.start, s.control, s.end
            cubic(CubicBezier(a, a + (q - a) * (2 / 3), b + (q - b) * (2 / 3), b))
        elif isinstance(s, Arc):
            for c in s.as_cubic_curves():
                cubic(c)
        else:
            raise TypeError(type(s))
    return "".join(out)


def main() -> None:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    rows = []
    for name, ms in NAMES.items():
        base, _, style = ms.partition(":")
        f = src / f"{base}_20_{style or 'regular'}.svg"
        svg = f.read_text(encoding="utf-8")
        assert 'viewBox="0 0 20 20"' in svg and "<circle" not in svg and "<rect" not in svg, f
        rows.append(f"    {name!r}: " + json.dumps("".join(flat(d) for d in re.findall(r'<path[^>]*\bd="([^"]+)"', svg))) + ",")
    dst.write_text('"""图标路径：微软 Fluent UI System Icons（MIT 许可，Copyright (c) 2020 Microsoft Corporation）。\n\n'
                   '由 tools/make_icons.py 生成，不要手改。{名字: 路径}，20×20 的网格、四周各留 2；路径只有绝对坐标的 M / L / C / Z。\n"""\n\n'
                   "ICONS = {\n" + "\n".join(rows) + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
