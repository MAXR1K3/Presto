"""飞智手柄板载配置的内容：震动 / 扳机 / 摇杆 / 按键映射 / 灯光 / 名字，以及整机的回报率 / 休眠（2026-12-07）。

和飞智空间站界面同一套做法（照它的界面代码和日志）：改一项就发一次 UpdateConfig（4113，手柄上马上生效，
没保存的话关机回到原来的），点「保存到手柄」发 SaveConfig（4114）写进板载存储。回报率（4179）/ 休眠（4180）
是整机设置，发了就生效，不分配置、不用保存（改回报率后手柄要重连约 6 秒，这期间读不到）。
读：GetConfig（4112）按部分读，回报率 / 休眠在 ReadHardwareFunction（4188）。
**服务的 UpdateConfig 只改当前在用的那套**（ControllerRepository.UpdateConfig 取 GetCurrentConfigByUid，不看 cfgId）；
改名也是 UpdateConfig 的 title，但要 SaveConfig 才进手柄。

**只编码 / 解析，不碰管道**：管道收发在 `flydigi.py`（get_config / update_config / save_config），
这里的编码保留读到的、界面不改的字段（扳机的自适应参数、摇杆的键盘 / 鼠标映射、灯光的其他颜色），原样发回去。
2026-12-07 真机验证（八爪鱼 4 第 4 套）：震动强度、扳机震动强度、摇杆死区、灯光亮度、M1 映射、回报率 1000↔500、
休眠 5↔15 都改过去读回一致、改回读回一致；改名 + 保存后读到新名字，改回 + 保存后恢复。

第二轮（同日）：体感（UpdateConfig 字段 8，GetConfig 6）、按键映射成键盘键（「单击」带键盘键）/ 多功能（mapType 3）、
摇杆映射成键盘 / 鼠标、宏（ApplyMacroConfig 4135，GetConfig 4 按键读容量和宏）。真机验证（八爪鱼 4 第 1 套）：
体感关 ↔ 右摇杆（含「按住开」+ 第二个键 = 无）、M1 → 键盘 F、M2 多功能 + G、左摇杆 → WASD / 鼠标、M3 宏，
全部读回一致、改回一致。**写宏会直接存进手柄**（换配置再换回来宏还在），所以界面上有别的没保存的改动时不让写宏；
宏容量（八爪鱼 4）：5 个宏、128 个动作、时间精度 10 ms。键盘键就是 Windows 虚拟键码（滚轮 433 / 434）。
"""
from __future__ import annotations

import math

from flydigi import decode, enc_int, enc_msg, enc_str, _i, _m, _varint

CMD_READ_HW = 4188
CMD_REPORT_RATE = 4179
CMD_SLEEP = 4180

# 回报率（ReportRate 枚举）→ Hz；0 = 这台手柄不能改
RATES = {1: 1000, 2: 500, 4: 250, 8: 125}
# 休眠（分钟，0 = 永不）：和飞智空间站设置页同一组选项
SLEEP_CHOICES = [(1, "1 分钟"), (5, "5 分钟"), (15, "15 分钟"), (60, "1 小时"), (180, "3 小时"), (0, "永不")]

# 灯光模式（LedType）：官方名字
LED_NAMES = {7: "默认", 1: "流光", 2: "呼吸", 4: "反馈", 3: "渐变", 5: "常亮", 6: "关闭"}
LED_ORDER = [7, 1, 2, 4, 3, 5, 6]

# 按键（ControllerKey）→ 显示名（官方界面的叫法）
KEY_NAMES = {0: "上", 1: "右", 2: "下", 3: "左", 4: "A", 5: "B", 6: "选择", 7: "X", 8: "Y", 9: "开始",
             10: "LB", 11: "RB", 12: "LT", 13: "RT", 14: "左摇杆按下", 15: "右摇杆按下", 16: "C", 17: "Z",
             18: "M1", 19: "M2", 20: "M3", 21: "M4", 22: "M5", 23: "M6", 24: "菜单", 25: "连发键", 27: "Home",
             28: "返回", 255: "无"}
KEY_MAP_KEY, KEY_MAP_TURBO, KEY_MAP_MACRO, KEY_MAP_MULTI, KEY_MAP_KEYBOARD = 0, 1, 2, 3, 4
TURBO_OFF, TURBO_HOLD, TURBO_TOGGLE = 0, 1, 2
TURBO_NAMES = {TURBO_HOLD: "按住连发", TURBO_TOGGLE: "按一下开始 / 再按停止"}
TURBO_MAX = 30  # 每秒连发次数上限（官方滑块 1~30）


def key_name(k: int) -> str:
    return KEY_NAMES.get(k, f"键 {k}")


def _enc0(field: int, value: int) -> bytes:
    """oneof 里的整数：0 也要写出来（否则等于没选这一项）。"""
    return _varint(field << 3) + _varint(value)


def _ints(m: dict, f: int) -> list[int]:
    out = []
    for v in m.get(f, []):
        if isinstance(v, int):
            out.append(v)
            continue
        i = 0
        while i < len(v):
            shift = val = 0
            while True:
                b = v[i]
                i += 1
                val |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            out.append(val)
    return out


def _packed(field: int, vals: list[int]) -> bytes:
    data = b"".join(_varint(v) for v in vals)
    return enc_str(field, data)


def _signed(v: int) -> int:
    v &= (1 << 64) - 1
    return v - (1 << 64) if v >= 1 << 63 else v


# ---------------- 握把震动 ----------------
def parse_vibration(data: bytes) -> dict:
    m = decode(data) if data else {}
    return {"enable": bool(_i(m, 1)), "min": _i(m, 2), "max": _i(m, 3), "scale": _i(m, 4)}


def enc_vibration(v: dict) -> bytes:
    return (enc_int(1, int(bool(v["enable"]))) + enc_int(2, int(v["min"])) + enc_int(3, int(v["max"]))
            + enc_int(4, int(v["scale"])))


# ---------------- 扳机 ----------------
def _parse_trigger(m: dict) -> dict:
    out = {"start": _i(m, 1), "end": _i(m, 2), "adapter": m[3][-1] if 3 in m else None, "vib": None}
    if 4 in m:
        v = _m(m, 4)
        out["vib"] = {"enable": bool(_i(v, 1)), "level": _i(v, 2), "block": _i(v, 3), "min": _i(v, 4), "max": _i(v, 5)}
    return out


def parse_triggers(data: bytes) -> dict:
    m = decode(data) if data else {}
    return {"left": _parse_trigger(_m(m, 1)), "right": _parse_trigger(_m(m, 2))}


def _enc_trigger(t: dict) -> bytes:
    out = enc_int(1, int(t["start"])) + enc_int(2, int(t["end"]))
    if t.get("vib") is not None:
        v = t["vib"]
        out += enc_msg(4, enc_int(1, int(bool(v["enable"]))) + enc_int(2, int(v["level"])) + enc_int(3, int(v["block"]))
                       + enc_int(4, int(v["min"])) + enc_int(5, int(v["max"])))
    elif t.get("adapter") is not None:
        out += enc_msg(3, t["adapter"])
    return out


def enc_triggers(t: dict) -> bytes:
    return enc_msg(1, _enc_trigger(t["left"])) + enc_msg(2, _enc_trigger(t["right"]))


# ---------------- 摇杆 ----------------
JOY_MAP_JOYSTICK = 0
SENS_DEFAULT, SENS_QUICK, SENS_SLOW, SENS_CUSTOM = 0, 1, 2, 3
CIRC_RECT, CIRC_ROUND = 0, 1


def _point(m: dict) -> tuple[int, int]:
    return (_signed(_i(m, 1)), _signed(_i(m, 2)))


def _parse_stick(m: dict) -> dict:
    j = _m(m, 2)
    s = _m(j, 4)
    return {"map": _i(m, 1), "circ": _i(j, 1), "center": _signed(_i(j, 2)), "edge": _signed(_i(j, 3)),
            "sens": _i(s, 1), "p1": _point(_m(s, 2)), "p2": _point(_m(s, 3)), "points": _ints(s, 4),
            "keyboard": m[3][-1] if 3 in m else None, "mouse": m[4][-1] if 4 in m else None, "end": _i(m, 5)}


def parse_sticks(data: bytes) -> dict:
    m = decode(data) if data else {}
    return {"left": _parse_stick(_m(m, 1)), "right": _parse_stick(_m(m, 2))}


def _enc_point(field: int, pt: tuple[int, int]) -> bytes:
    return enc_msg(field, enc_int(1, pt[0]) + enc_int(2, pt[1]))


def _enc_stick(s: dict) -> bytes:
    sens = enc_int(1, s["sens"]) + _enc_point(2, s["p1"]) + _enc_point(3, s["p2"]) + _packed(4, s["points"])
    joy = enc_int(1, s["circ"]) + enc_int(2, s["center"]) + enc_int(3, s["edge"]) + enc_msg(4, sens)
    out = enc_int(1, s["map"]) + enc_msg(2, joy)
    if s.get("keyboard") is not None:
        out += enc_msg(3, s["keyboard"])
    if s.get("mouse") is not None:
        out += enc_msg(4, s["mouse"])
    return out + enc_int(5, s["end"])


def enc_sticks(s: dict) -> bytes:
    return enc_msg(1, _enc_stick(s["left"])) + enc_msg(2, _enc_stick(s["right"]))


def clamp_dead(v: int, other: int) -> int:
    """官方：中心和边缘同号时加起来不超过 100（死区 + 边缘 ≤ 100，补偿同理）。返回修正后的 v。"""
    if v >= 0 and other >= 0 and v >= 100 - other:
        return 100 - other
    if v <= 0 and other <= 0 and v <= -100 - other:
        return -100 - other
    return v


def _jround(x: float) -> int:  # JS 的 Math.round（.5 往上）
    return math.floor(x + 0.5)


def curve_points(center: int, edge: int, p1: tuple[int, int], p2: tuple[int, int]) -> list[int]:
    """摇杆灵敏度曲线的 9 个采样点（照飞智空间站界面的算法搬来，改死区 / 边缘 / 曲线后跟着重算再发给手柄）。
    center > 0 = 中心死区、< 0 = 中心补偿；edge > 0 = 边缘死区、< 0 = 边缘补偿；p1 / p2 = 曲线两个控制点（0~127）。"""
    PE, IE, ZE, V, CE = 127, 100, 50, 9, -50
    c = (center if center > 0 else 0, -center if center < 0 else 0)
    e = (IE - edge if edge > 0 else IE, IE if edge > 0 else IE + edge)
    dx, dy = e[0] - c[0], e[1] - c[1]

    def xe(pt):
        return (_jround(c[0] + dx * (pt[0] / PE)), _jround(c[1] + dy * (pt[1] / PE)))
    a, b = xe(p1), xe(p2)
    pts = [c, a, b, e]

    def flat(p):
        return p[1] == 0

    def lerp(x0, y0, x1, y1, x):
        return y0 if x0 == x1 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)

    def at(x, w, ve):
        first = w[0]
        if first[0] == ve[0] and flat(first) and x == first[0]:
            return first[1]
        out = w[-1][1]
        for i in range(2 if flat(ve) else 1, len(w)):
            p0, p1_ = w[i - 1], w[i]
            if x <= p1_[0]:
                if x == p1_[0] and i + 1 < len(w):
                    nx = w[i + 1]
                    if p1_[0] == nx[0] and p1_[1] < nx[1]:
                        out = nx[1]
                        break
                if p0[0] == p1_[0]:
                    if flat(p0) and not flat(p1_):
                        out = p0[1] if x < p0[0] else p1_[1]
                    else:
                        out = p0[1]
                else:
                    out = lerp(p0[0], p0[1], p1_[0], p1_[1], x)
                break
        return out

    res = []
    for i in range(V):
        x = IE * i / (V - 1)
        y = max(CE, min(IE, _jround(at(x, pts, a))))
        res.append(y + ZE)
    return res


def set_stick(s: dict, *, center: int | None = None, edge: int | None = None, circ: int | None = None) -> dict:
    """改一边摇杆（只改摇杆模式下的死区 / 边缘 / 圆率），返回新的 dict。改死区 / 边缘时和官方一样变成「自定义」并重算曲线。"""
    s = dict(s)
    if circ is not None:
        s["circ"] = circ
    if center is not None or edge is not None:
        c = s["center"] if center is None else max(-100, min(100, int(center)))
        e = s["edge"] if edge is None else max(-100, min(100, int(edge)))
        if center is not None:  # 官方：改哪个就压哪个，另一个不动
            c = clamp_dead(c, e)
        else:
            e = clamp_dead(e, c)
        s["center"], s["edge"], s["sens"] = c, e, SENS_CUSTOM
        s["points"] = curve_points(c, e, s["p1"], s["p2"])
    return s


# ---------------- 按键映射 ----------------
def parse_simple(data_list: list[bytes]) -> list[dict]:
    """Simple 配置：每个键映射成什么（GetConfigResult 字段 10，重复）。"""
    out = []
    for raw in data_list:
        m = decode(raw)
        out.append({"key": _i(m, 1), "type": _i(m, 2), "to": _i(m, 3) if 3 in m else None,
                    "kb": _i(m, 4) if 4 in m else None})
    return out


def parse_key(data: bytes) -> dict:
    """一个键的完整映射（GetConfig 按 keyId 读 Button）。
    type：KEY_MAP_KEY 手柄键（to）/ KEYBOARD 键盘键（kb，协议里是「单击」带键盘键）/ TURBO 连发 / MULTI 多功能（原键 + kb）/
    MACRO 宏（macro 由 Backend 另外读）。"""
    m = decode(data) if data else {}
    out = {"key": _i(m, 1), "type": _i(m, 2), "to": None, "kb": None, "turbo": TURBO_OFF, "freq": 15,
           "macro": None, "raw": data}
    k = _m(m, 3)
    if 1 in k:
        out["to"] = _i(k, 1)
    if 2 in k and _i(k, 2):
        out["kb"] = _i(k, 2)
        if out["type"] == KEY_MAP_KEY:
            out["type"] = KEY_MAP_KEYBOARD
    if 4 in m:
        c = _m(m, 4)
        out["to"] = _i(c, 1)
        out["turbo"] = _i(c, 2)
        out["freq"] = _i(c, 3) or 15
    if 6 in m:
        out["kb"] = _i(_m(m, 6), 1) or None
    return out


def enc_key(key: int, to: int, turbo: int = TURBO_OFF, freq: int = 15) -> bytes:
    """一个键映射到手柄键 to；turbo 不是关时 = 连发（官方：连发也是映射的一种，目标键同样可换）。"""
    if turbo != TURBO_OFF:
        return (enc_int(1, key) + enc_int(2, KEY_MAP_TURBO)
                + enc_msg(4, _enc0(1, to) + enc_int(2, turbo) + enc_int(3, max(1, min(TURBO_MAX, int(freq))))))
    return enc_int(1, key) + enc_int(2, KEY_MAP_KEY) + enc_msg(3, _enc0(1, to))


def enc_key_cfg(kd: dict) -> bytes:
    """按界面里的一个键（parse_key 的格式）编码 UpdateConfig 的 KeyConfigBean。宏不走这里（`flydigi.apply_macro`）。
    照飞智空间站界面：映射成键盘键 = 「单击」带键盘键（mapType 0）；多功能 = mapType 3 + 键盘键。"""
    key, t = kd["key"], kd["type"]
    if t == KEY_MAP_KEYBOARD:
        return enc_int(1, key) + enc_int(2, KEY_MAP_KEY) + enc_msg(3, enc_int(2, int(kd["kb"])))
    if t == KEY_MAP_MULTI:
        return enc_int(1, key) + enc_int(2, KEY_MAP_MULTI) + enc_msg(6, enc_int(1, int(kd["kb"])))
    if t == KEY_MAP_MACRO:
        raise ValueError("宏要用 apply_macro 写")
    return enc_key(key, kd["to"] if kd["to"] is not None else key, kd.get("turbo", TURBO_OFF), kd.get("freq", 15))


def plain_key(key: int) -> dict:
    """键映射成它自己（= 恢复原键）。"""
    return {"key": key, "type": KEY_MAP_KEY, "to": key, "kb": None, "turbo": TURBO_OFF, "freq": 15, "macro": None}


# ---------------- 键盘 / 鼠标按键（飞智的 KeyboardKey 就是 Windows 虚拟键码；滚轮是 433 / 434） ----------------
KB_GROUPS: list[tuple[str, list[tuple[int, str]]]] = [
    ("鼠标", [(1, "鼠标左键"), (2, "鼠标右键"), (4, "鼠标中键"), (5, "鼠标侧键 1"), (6, "鼠标侧键 2"),
             (433, "滚轮向上"), (434, "滚轮向下")]),
    ("字母", [(c, chr(c)) for c in range(65, 91)]),
    ("数字", [(c, chr(c)) for c in range(48, 58)]),
    ("常用", [(32, "空格"), (13, "回车"), (27, "Esc"), (9, "Tab"), (8, "退格"), (20, "大写锁定"),
             (160, "左 Shift"), (162, "左 Ctrl"), (164, "左 Alt"), (161, "右 Shift"), (163, "右 Ctrl"), (165, "右 Alt"),
             (91, "Win"), (38, "↑"), (40, "↓"), (37, "←"), (39, "→")]),
    ("功能", [(111 + i, f"F{i}") for i in range(1, 13)]),
    ("编辑", [(45, "Insert"), (46, "Delete"), (36, "Home"), (35, "End"), (33, "PageUp"), (34, "PageDown"),
             (44, "PrintScreen")]),
    ("符号", [(192, "`"), (189, "-"), (187, "="), (219, "["), (221, "]"), (220, "\\"), (186, ";"), (222, "'"),
             (188, ","), (190, "."), (191, "/")]),
    ("小键盘", [(96 + i, f"小键盘 {i}") for i in range(10)] + [(106, "小键盘 *"), (107, "小键盘 +"),
                                                            (109, "小键盘 -"), (110, "小键盘 ."), (111, "小键盘 /")]),
]
KB_NAMES = {vk: name for _, items in KB_GROUPS for vk, name in items}
_VK_SIDES = {16: 160, 17: 162, 18: 164}  # 不分左右的 Shift / Ctrl / Alt 按左边算（官方也是）


def kb_name(vk: int | None) -> str:
    return "无" if not vk else KB_NAMES.get(vk, f"键码 {vk}")


def vk_normal(vk: int) -> int:
    """录键盘时 Qt 给的 Windows 虚拟键码 → 飞智认的（Shift / Ctrl / Alt 换成左边那个）。"""
    return _VK_SIDES.get(vk, vk)


# ---------------- 宏 ----------------
MACRO_KEY = 32  # MacroItem 里固定写 ControllerKey_Macro（官方如此）
MACRO_ONCE, MACRO_HOLD, MACRO_TOGGLE = 1, 2, 3
MACRO_TYPES = {MACRO_ONCE: "按下触发一次", MACRO_HOLD: "按住循环 · 松开停", MACRO_TOGGLE: "按下循环 · 再按停"}
EV_RELEASE, EV_PRESS, EV_LJOY, EV_RJOY, EV_HOLD = 0, 1, 2, 3, 5
STEP_NAMES = {EV_HOLD: "按一下", EV_PRESS: "按下", EV_RELEASE: "松开", EV_LJOY: "左摇杆", EV_RJOY: "右摇杆"}
# 摇杆方向（宏里摇杆动作的键 = 方向）；160 = 回中
JOY_DIRS = {160: "回中", 161: "上", 162: "右上", 163: "右", 164: "右下", 165: "下", 166: "左下", 167: "左", 168: "左上"}
MACRO_MAX_MS = 65535  # 官方：一个宏总时长不超过 65 秒
MACRO_KEYS = (4, 5, 7, 8, 0, 1, 2, 3, 10, 11, 12, 13, 14, 15, 6, 9)  # 宏里能按的手柄键（官方录制只认这些）


def parse_macro_item(data: bytes) -> dict:
    m = decode(data) if data else {}
    acts = []
    for raw in m.get(4, []):
        a = decode(raw)
        acts.append((_i(a, 1), _i(a, 2), _i(a, 3)))
    return {"type": _i(m, 3) or MACRO_ONCE, "interval": _i(m, 5), "actions": acts}


def enc_macro_item(item: dict) -> bytes:
    acts = b"".join(enc_msg(4, enc_int(1, k) + enc_int(2, int(d)) + enc_int(3, ev)) for k, d, ev in item["actions"])
    return (enc_int(1, MACRO_KEY) + enc_int(2, len(item["actions"])) + enc_int(3, item["type"]) + acts
            + enc_int(5, int(item.get("interval", 0))))


def parse_macro_config(data: bytes) -> dict:
    """GetConfig 宏（按键读）：容量 + 这个键上的宏（没有 = None）。"""
    m = decode(data) if data else {}
    return {"max_macros": _i(m, 1), "max_actions": _i(m, 2), "macros_left": _i(m, 3), "actions_left": _i(m, 4),
            "item": parse_macro_item(m[6][-1]) if 6 in m else None, "step_ms": _i(m, 7) or 1}


def macro_steps(actions: list) -> list[dict]:
    """宏动作 → 界面上的步骤（官方做法：同一个键「按下」紧跟「松开」合成一步「按一下」，松开前的时间 = 按住多久）。
    步骤：{"key", "mode"（EV_*）, "delay"（和上一步隔多久，毫秒）, "hold"（按一下：按住多久）}"""
    out, i = [], 0
    while i < len(actions):
        k, d, ev = actions[i]
        nxt = actions[i + 1] if i + 1 < len(actions) else None
        if ev == EV_PRESS and nxt and nxt[0] == k and nxt[2] == EV_RELEASE:
            out.append({"key": k, "mode": EV_HOLD, "delay": d, "hold": nxt[1]})
            i += 2
            continue
        out.append({"key": k, "mode": ev, "delay": d, "hold": 0})
        i += 1
    return out


def macro_actions(steps: list[dict]) -> list[tuple[int, int, int]]:
    """步骤 → 宏动作（第一步不等）。"""
    out = []
    for n, s in enumerate(steps):
        delay = 0 if n == 0 else int(s["delay"])
        if s["mode"] == EV_HOLD:
            out.append((s["key"], delay, EV_PRESS))
            out.append((s["key"], int(s["hold"]), EV_RELEASE))
        else:
            out.append((s["key"], delay, s["mode"]))
    return out


def macro_problem(actions: list, max_actions: int, step_ms: int = 1) -> str:
    """宏能不能写进手柄（官方同样的检查）：空 / 动作太多 / 太长 / 有键只按下没松开。返回原因，没问题返回空。"""
    if not actions:
        return "宏是空的"
    if max_actions and len(actions) > max_actions:
        return f"动作太多 · 最多 {max_actions} 个"
    if step_ms == 1 and sum(d for _, d, _ in actions) > MACRO_MAX_MS:
        return "太长 · 最多 65 秒"
    count, last = {}, {}
    for k, _, ev in actions:
        if ev not in (EV_PRESS, EV_RELEASE):
            continue
        if last.get(k) == ev:
            return "有键连按了两次或连松了两次"
        count[k] = count.get(k, 0) + 1
        last[k] = ev
    if any(v % 2 for v in count.values()):
        return "有键按下了没松开"
    return ""


# ---------------- 摇杆映射成键盘 / 鼠标 ----------------
JOY_MAP_KEYBOARD, JOY_MAP_MOUSE = 1, 2
JOY_MAP_NAMES = {JOY_MAP_JOYSTICK: "摇杆", JOY_MAP_KEYBOARD: "键盘", JOY_MAP_MOUSE: "鼠标"}
STICK_KB_DIRS = (0, 3, 2, 1)  # 上 / 左 / 下 / 右（官方顺序；键用手柄十字键的编号）
STICK_KB_DEFAULT = {"eight": False, "dead": 10, "keys": {0: 87, 3: 65, 2: 83, 1: 68}}  # W A S D
STICK_MOUSE_DEFAULT = {"dead": 10, "sx": 50, "sy": 30}


def parse_stick_kbd(raw: bytes | None) -> dict:
    if raw is None:
        return _copy(STICK_KB_DEFAULT)
    m = decode(raw)
    keys = {}
    for c in m.get(3, []):
        d = decode(c)
        keys[_i(d, 1)] = _i(d, 2)
    return {"eight": bool(_i(m, 1)), "dead": max(1, _i(m, 2)), "keys": {k: keys.get(k, 0) for k in STICK_KB_DIRS}}


def enc_stick_kbd(d: dict) -> bytes:
    out = enc_int(1, int(bool(d["eight"]))) + enc_int(2, int(d["dead"]))
    for k in STICK_KB_DIRS:
        out += enc_msg(3, enc_int(1, k) + enc_int(2, int(d["keys"].get(k, 0))))
    return out


def parse_stick_mouse(raw: bytes | None) -> dict:
    if raw is None:
        return dict(STICK_MOUSE_DEFAULT)
    m = decode(raw)
    return {"dead": max(1, _i(m, 1)), "sx": _i(m, 2), "sy": _i(m, 3)}


def enc_stick_mouse(d: dict) -> bytes:
    return enc_int(1, int(d["dead"])) + enc_int(2, int(d["sx"])) + enc_int(3, int(d["sy"]))


def set_stick_map(s: dict, *, map: int | None = None, kbd: dict | None = None, mouse: dict | None = None) -> dict:  # noqa: A002
    """换一边摇杆的映射方式 / 键盘或鼠标的参数（官方：没设过时用 WASD / 死区 10 / 灵敏度 50·30）。"""
    s = dict(s)
    if map is not None:
        s["map"] = map
        if map == JOY_MAP_KEYBOARD and s.get("keyboard") is None:
            s["keyboard"] = enc_stick_kbd(STICK_KB_DEFAULT)
        if map == JOY_MAP_MOUSE and s.get("mouse") is None:
            s["mouse"] = enc_stick_mouse(STICK_MOUSE_DEFAULT)
    if kbd is not None:
        s["keyboard"] = enc_stick_kbd(kbd)
    if mouse is not None:
        s["mouse"] = enc_stick_mouse(mouse)
    return s


# ---------------- 体感（陀螺仪） ----------------
MOTION_OFF, MOTION_LEFT, MOTION_RIGHT, MOTION_MOUSE = 0, 1, 2, 3
MOTION_NAMES = {MOTION_OFF: "关闭", MOTION_LEFT: "左摇杆 · 赛车", MOTION_RIGHT: "右摇杆 · 射击", MOTION_MOUSE: "鼠标"}
MOTION_TOGGLE, MOTION_HOLD = 0, 1
MOTION_ENABLE_NAMES = {MOTION_TOGGLE: "按一下开 · 再按关", MOTION_HOLD: "按住开 · 松开关"}
KEY_NONE = 255
MOTION_MOUSE_DEFAULT = 15  # 没设过鼠标灵敏度时（读到 -1）官方给八爪鱼 4 的默认值


def _parse_motion_branch(m: dict, mouse: bool) -> dict:
    keys = _ints(m, 2) or [12, KEY_NONE]
    out = {"enable": _i(m, 1), "keys": (keys + [KEY_NONE])[:2]}
    if mouse:
        out.update(sx=_i(m, 3), sy=_i(m, 4))
    else:
        out.update(sens=_i(m, 3), dead=_i(m, 4), smooth=m[5][-1] if 5 in m else None)
    return out


def parse_motion(data: bytes) -> dict:
    m = decode(data) if data else {}
    return {"use": _i(m, 1), "map": _i(m, 2), "joy": _parse_motion_branch(_m(m, 3), False),
            "mouse": _parse_motion_branch(_m(m, 4), True)}


def enc_motion(d: dict) -> bytes:
    j, mo = d["joy"], d["mouse"]
    joy = enc_int(1, j["enable"]) + _packed(2, j["keys"]) + enc_int(3, j["sens"]) + enc_int(4, j["dead"])
    if j.get("smooth") is not None:
        joy += enc_msg(5, j["smooth"])
    mouse = enc_int(1, mo["enable"]) + _packed(2, mo["keys"]) + enc_int(3, mo["sx"]) + enc_int(4, mo["sy"])
    return enc_int(1, d["use"]) + enc_int(2, d["map"]) + enc_msg(3, joy) + enc_msg(4, mouse)


def motion_branch(d: dict) -> dict:
    """现在用的那一组开启方式 / 开启键（鼠标一组、摇杆一组）。"""
    return d["mouse"] if d["map"] == MOTION_MOUSE else d["joy"]


def set_motion(d: dict, **kw) -> dict:
    """改体感（照官方：映射到左摇杆 = 赛车模式、右摇杆 / 鼠标 = 射击模式；换映射时开启方式和开启键带过去）。
    kw：map / enable / key1 / key2 / sens / dead / sx / sy。"""
    d = _copy(d)
    if "map" in kw and kw["map"] != d["map"]:
        old = motion_branch(d)
        d["map"] = kw["map"]
        new = motion_branch(d)
        if new is not old:
            new["enable"], new["keys"] = old["enable"], list(old["keys"])
        if d["map"] == MOTION_LEFT:
            d["use"] = 1
        elif d["map"] in (MOTION_RIGHT, MOTION_MOUSE):
            d["use"] = 0
        if d["map"] == MOTION_MOUSE:
            for f in ("sx", "sy"):
                if d["mouse"][f] < 1:
                    d["mouse"][f] = MOTION_MOUSE_DEFAULT
    b = motion_branch(d)
    if "enable" in kw:
        if kw["enable"] == MOTION_HOLD and b["enable"] != MOTION_HOLD and b["keys"][1] == 0:
            b["keys"] = [b["keys"][0], KEY_NONE]  # 读到的第二个键是默认的 0（= 十字键上），不是用户选的
        b["enable"] = kw["enable"]
    if "key1" in kw:
        b["keys"] = [kw["key1"], b["keys"][1]]
    if "key2" in kw:
        b["keys"] = [b["keys"][0], kw["key2"]]
    for f in ("sens", "dead"):
        if f in kw:
            d["joy"][f] = int(kw[f])
    for f in ("sx", "sy"):
        if f in kw:
            d["mouse"][f] = int(kw[f])
    return d


# ---------------- 灯光 ----------------
def _parse_led(m: dict) -> dict:
    colors = []
    for raw in m.get(4, []):
        c = decode(raw) if raw else {}
        colors.append((_i(c, 1), _i(c, 2), _i(c, 3)))
    return {"mode": _i(m, 1), "period": _i(m, 2), "brightness": _i(m, 3), "colors": colors,
            "use": _i(m, 5), "proto": _i(m, 6), "sync": bool(_i(m, 7))}


def parse_leds(data: bytes) -> dict:
    """{"current": 当前灯效, "modes": {模式: 这一模式的预设}}（官方：换模式 = 发那个模式的预设）。"""
    m = decode(data) if data else {}
    cur = _parse_led(_m(m, 1))
    modes = {}
    for raw in m.get(2, []):
        d = _parse_led(decode(raw))
        modes.setdefault(d["mode"], d)
    if cur["mode"]:
        modes[cur["mode"]] = cur
    return {"current": cur, "modes": modes}


def enc_led(d: dict) -> bytes:
    out = enc_int(1, d["mode"]) + enc_int(2, d["period"]) + enc_int(3, d["brightness"])
    for r, g, b in d["colors"]:
        out += enc_msg(4, enc_int(1, r) + enc_int(2, g) + enc_int(3, b))
    return out + enc_int(5, d["use"]) + enc_int(6, d["proto"]) + enc_int(7, int(bool(d["sync"])))


# ---------------- 整机：回报率 / 休眠 ----------------
def read_hw_command(uid: str) -> bytes:
    return enc_int(1, CMD_READ_HW) + enc_int(2, 1) + enc_msg(28, enc_str(1, uid))


def parse_hw(payload: bytes) -> dict:
    """ReadHardwareFunction 的结果：{"rate": Hz 或 None（不能改）, "sleep": 分钟（0 = 永不）}。"""
    r = _m(decode(payload), 10)
    return {"rate": RATES.get(_i(r, 16)), "sleep": _i(r, 15)}


def rate_command(uid: str, hz: int) -> bytes:
    code = next(k for k, v in RATES.items() if v == hz)
    return enc_int(1, CMD_REPORT_RATE) + enc_int(2, 1) + enc_msg(18, enc_str(1, uid) + enc_int(2, code))


def sleep_command(uid: str, minutes: int) -> bytes:
    return enc_int(1, CMD_SLEEP) + enc_int(2, 1) + enc_msg(19, enc_str(1, uid) + enc_int(2, int(minutes)))


TITLE_MAX = 10  # 配置名 1~10 个字（官方重命名框的限制）


# ---------------- 后台：真机 / 演示，界面在后台线程里调 ----------------
def _copy(d):
    import copy
    return copy.deepcopy(d)


class Backend:
    """经飞智空间站服务读写一台手柄的板载配置。每个方法连一次管道、用完断开（服务一次只接一个客户端）。
    出错抛 flydigi.FlydigiError（ServiceBusy = 飞智空间站开着 / 服务正忙）。"""

    WAIT = 3.0  # 服务刚断开上一个客户端时要一会儿才重新开管道（2026-12-07 实测 1.2 秒不够）

    def __init__(self, code: str, uid: str) -> None:
        self.code, self.uid = code, uid

    def _pipe(self):
        import flydigi
        return flydigi.Pipe(wait_s=self.WAIT)

    def _hw(self, p) -> dict:
        import time
        p.send(read_hw_command(self.uid))
        deadline = time.monotonic() + 4.0
        while True:
            raw = p.recv(deadline)
            if raw is None:
                return {"rate": None, "sleep": None}
            if _i(decode(raw), 1) == CMD_READ_HW:
                return parse_hw(raw)

    def load(self) -> dict:
        """当前在用的那套配置的全部内容 + 整机设置 + 配置列表。"""
        import flydigi as fd
        with self._pipe() as p:
            det = fd.detail(self.code, self.uid, p)
            cfg = det["current"]
            if cfg is None:
                raise fd.FlydigiError("读不到当前配置")
            g = lambda k: fd.get_config(self.code, self.uid, cfg, k, p)  # noqa: E731
            out = {"cfg": cfg, "configs": det["configs"],
                   "vib": parse_vibration(g(fd.CFG_VIBRATION)), "trig": parse_triggers(g(fd.CFG_TRIGGER)),
                   "stick": parse_sticks(g(fd.CFG_JOYSTICK)), "led": parse_leds(g(fd.CFG_LED))}
            try:
                out["motion"] = parse_motion(g(fd.CFG_MOTION))
            except fd.FlydigiError:
                out["motion"] = None  # 没有体感的手柄
            keys = {}
            for s in parse_simple(g(fd.CFG_SIMPLE)):
                if s["type"] in (KEY_MAP_KEY,) and s["to"] is not None:
                    keys[s["key"]] = plain_key(s["key"])
                    keys[s["key"]]["to"] = s["to"]
                else:  # 连发 / 键盘 / 宏：读完整的
                    keys[s["key"]] = parse_key(fd.get_config(self.code, self.uid, cfg, fd.CFG_BUTTON, p, key=s["key"]))
                    keys[s["key"]].pop("raw", None)
            out["macro"] = {"max_actions": 0, "max_macros": 0, "macros_left": 0, "actions_left": 0, "step_ms": 1}
            want = [k for k, kd in keys.items() if kd["type"] == KEY_MAP_MACRO] or list(keys)[:1]
            for k in want:  # 宏键读它的宏；顺带读到宏的容量（没有宏键时读第一个键只为容量）
                try:
                    mc = parse_macro_config(fd.get_config(self.code, self.uid, cfg, fd.CFG_MACRO, p, key=k))
                except fd.FlydigiError:
                    break  # 不支持宏
                out["macro"] = {f: mc[f] for f in out["macro"]}
                if keys[k]["type"] == KEY_MAP_MACRO:
                    keys[k]["macro"] = mc["item"]
            out["keys"] = keys
            out["hw"] = self._hw(p)
            return out

    def update(self, cfg: int, part: str, value) -> None:
        import flydigi as fd
        if part == "key" and value["type"] == KEY_MAP_MACRO:
            with self._pipe() as p:
                fd.apply_macro(self.code, self.uid, cfg, value["key"], enc_macro_item(value["macro"]), p)
            return
        field, data = {
            "vib": (fd.UPD_VIBRATION, lambda v: enc_vibration(v)),
            "trig": (fd.UPD_TRIGGER, lambda v: enc_triggers(v)),
            "stick": (fd.UPD_JOYSTICK, lambda v: enc_sticks(v)),
            "motion": (fd.UPD_MOTION, lambda v: enc_motion(v)),
            "led": (fd.UPD_LED, lambda v: enc_led(v)),
            "key": (fd.UPD_KEY, lambda v: enc_key_cfg(v)),
            "title": (fd.UPD_TITLE, lambda v: str(v)[:TITLE_MAX]),
        }[part]
        with self._pipe() as p:
            fd.update_config(self.code, self.uid, cfg, field, data(value), p)

    def save(self, cfg: int) -> None:
        import flydigi as fd
        with self._pipe() as p:
            fd.save_config(self.code, self.uid, cfg, p)

    def rename(self, cfg: int, title: str) -> None:
        """改名要保存才进手柄（2026-12-07 真机：只发 UpdateConfig 名字不变）——所以只在没有其他没保存的改动时用。"""
        import time
        self.update(cfg, "title", title)
        time.sleep(0.3)
        self.save(cfg)

    def set_rate(self, hz: int) -> None:
        self._cmd(rate_command(self.uid, hz), CMD_REPORT_RATE)

    def set_sleep(self, minutes: int) -> None:
        self._cmd(sleep_command(self.uid, minutes), CMD_SLEEP)

    def _cmd(self, payload: bytes, want: int) -> None:
        import flydigi as fd
        with self._pipe() as p:
            r = p.call(payload, want, 5.0)
            if not r["ok"]:
                raise fd.FlydigiError("手柄没接受")

    def apply(self, cfg: int) -> None:
        """切到另一套板载配置（和场景切换同一条命令）。"""
        import flydigi as fd
        fd.apply_onboard(self.code, self.uid, cfg)


class DemoBackend(Backend):
    """演示模式：不碰手柄，内存里的一份假配置。"""

    def __init__(self, configs: list[dict] | None = None) -> None:
        super().__init__("f4", "demo")
        self.configs = [dict(c) for c in (configs or [{"id": i, "title": t, "active": i == 0}
                                                      for i, t in enumerate(["常规", "枪战", "格斗", "赛车"])])]
        stick = {"map": 0, "circ": 0, "center": 0, "edge": 0, "sens": 0, "p1": (63, 63), "p2": (127, 127),
                 "points": [50, 62, 75, 87, 100, 112, 125, 137, 150], "keyboard": None, "mouse": None, "end": 127}
        trig = {"start": 0, "end": 255, "adapter": None,
                "vib": {"enable": True, "level": 50, "block": 5, "min": 12, "max": 32}}
        keys = {k: plain_key(k) for k in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,
                                          21, 24, 27)}
        motion = {"use": 0, "map": MOTION_OFF,
                  "joy": {"enable": MOTION_TOGGLE, "keys": [12, 0], "sens": 25, "dead": 8, "smooth": None},
                  "mouse": {"enable": MOTION_TOGGLE, "keys": [12, 0], "sx": -1, "sy": -1}}
        keys[16]["to"], keys[17]["to"] = 14, 15
        led = {"current": {"mode": 1, "period": 16, "brightness": 50, "colors": [], "use": 0, "proto": 0, "sync": False},
               "modes": {}}
        led["modes"] = {1: dict(led["current"]),
                        2: {"mode": 2, "period": 15, "brightness": 50, "colors": [(0, 0, 255), (255, 0, 0)],
                            "use": 0, "proto": 0, "sync": False},
                        5: {"mode": 5, "period": 1, "brightness": 50, "colors": [(255, 194, 26)],
                            "use": 0, "proto": 0, "sync": False},
                        6: {"mode": 6, "period": 1, "brightness": 50, "colors": [], "use": 0, "proto": 0, "sync": False}}
        one = {"vib": {"enable": True, "min": 94, "max": 255, "scale": 50},
               "trig": {"left": trig, "right": _copy(trig)},
               "stick": {"left": stick, "right": _copy(stick)}, "motion": motion, "led": led, "keys": keys}
        self.macro = {"max_actions": 128, "max_macros": 5, "macros_left": 5, "actions_left": 128, "step_ms": 10}
        self.saved = {c["id"]: _copy(one) for c in self.configs}
        self.live = _copy(self.saved)
        self.hw = {"rate": 1000, "sleep": 5}
        self.sent: list = []  # 测试看发了什么

    def _cur(self) -> int:
        return next((c["id"] for c in self.configs if c["active"]), 0)

    def load(self) -> dict:
        cfg = self._cur()
        out = _copy(self.live[cfg])
        out.update(cfg=cfg, configs=[dict(c) for c in self.configs], hw=dict(self.hw), macro=dict(self.macro))
        return out

    def update(self, cfg: int, part: str, value) -> None:
        self.sent.append(("update", cfg, part, _copy(value)))
        if part == "title":
            for c in self.configs:
                if c["id"] == cfg:
                    c["title"] = str(value)[:TITLE_MAX]
        elif part == "key":
            self.live[cfg]["keys"][value["key"]] = _copy(value)
            if value["type"] == KEY_MAP_MACRO:  # 和真手柄一样：写宏直接存进手柄
                self.saved[cfg]["keys"][value["key"]] = _copy(value)
        elif part == "led":
            self.live[cfg]["led"]["current"] = _copy(value)
            self.live[cfg]["led"]["modes"][value["mode"]] = _copy(value)
        else:
            self.live[cfg][part] = _copy(value)

    def save(self, cfg: int) -> None:
        self.sent.append(("save", cfg))
        self.saved[cfg] = _copy(self.live[cfg])

    def rename(self, cfg: int, title: str) -> None:
        self.update(cfg, "title", title)
        self.save(cfg)

    def set_rate(self, hz: int) -> None:
        self.sent.append(("rate", hz))
        self.hw["rate"] = hz

    def set_sleep(self, minutes: int) -> None:
        self.sent.append(("sleep", minutes))
        self.hw["sleep"] = minutes

    def apply(self, cfg: int) -> None:
        self.sent.append(("apply", cfg))
        self.live = _copy(self.saved)  # 换配置：没保存的改动丢掉（和真手柄一样）
        for c in self.configs:
            c["active"] = c["id"] == cfg
