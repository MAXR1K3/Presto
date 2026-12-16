"""手柄：认出插着的手柄，读 Windows 通用手柄接口（XInput）的连接 / 电量。

只读 HID 属性（`drivers.scan` 的结果）和 XInput 状态，**不往手柄发任何命令**。
飞智手柄的真实电量、板载配置走飞智空间站的后台服务（`flydigi.py`），结果用 `merge_flydigi` 并进来。

2026-12-04 真机（飞智八爪鱼 4，接收器 Xbox 360 模式）：HID 产品名「Controller (Flydigi VADER4)」，
VID/PID 是微软的 045E:028E（模拟 Xbox 360 手柄），路径里带 `&ig_`；XInput 电池类型报「有线」、满电——
接收器不把手柄的真实电量交给 Windows，所以飞智这种不显示 XInput 电量。
"""
from __future__ import annotations

import ctypes
import re
import sys

GAMEPAD_USAGES = {(1, 4), (1, 5)}  # Generic Desktop：Joystick / Game Pad

# 飞智系列（英文 → 中文名）
FLYDIGI_SERIES = (("vader", "八爪鱼"), ("apex", "黑武士"), ("direwolf", "冰原狼"), ("wasp", "黄蜂"))
VENDOR_PADS = {0x045E: ("xbox", "微软", "Xbox 手柄"), 0x054C: ("sony", "索尼", "PlayStation 手柄"),
               0x057E: ("nintendo", "任天堂", "Switch Pro 手柄")}

LEVEL_NAMES = {0: "电量空", 1: "电量低", 2: "电量中", 3: "电量满"}
LEVEL_PCT = {0: 5, 1: 30, 2: 65, 3: 100}  # 只有 4 档：画条用的大概位置，不当百分比显示


def is_gamepad(group: dict) -> bool:
    """HID 用途是手柄 / 摇杆，且不带鼠标、键盘接口（Wooting 这类模拟手柄的键盘不算）。名字里写着 gamepad / 飞智也算。"""
    usages = {(c["usage_page"], c["usage"]) for c in group.get("collections", [])}
    p = (group.get("product") or "").lower()
    if any(k in p for k in ("gamepad", "手柄", "flydigi")):  # 不认 controller：灯光控制器也叫这个
        return True
    return bool(usages & GAMEPAD_USAGES) and not usages & {(1, 2), (1, 6)}


def is_xinput(group: dict) -> bool:
    """XInput 手柄的 HID 接口路径里带 `&ig_`（Windows 给 XInput 设备的标记）。"""
    return any("&ig_" in (c.get("path") or "").lower() for c in group.get("collections", []))


def identify(group: dict) -> dict:
    """品牌 / 型号 / 模式。返回 brand（显示名）、brand_key、name（中文型号）、model_en、mode。"""
    product = (group.get("product") or "").strip()
    inner = re.search(r"\(([^)]*)\)", product)
    text = (inner.group(1) if inner else product)
    low = text.lower()
    out = {"brand": "", "brand_key": "", "name": product or "手柄", "model_en": product,
           "mode": "Xbox 360 模式" if is_xinput(group) else "HID 模式"}
    if "flydigi" in product.lower() or "飞智" in product:
        rest = re.sub(r"flydigi", "", low).strip()
        out.update(brand="飞智", brand_key="flydigi", name="飞智手柄", model_en=text)
        for en, zh in FLYDIGI_SERIES:
            m = re.search(en + r"\s*(\d+)?\s*(pro)?", rest)
            if m:
                num = m.group(1) or ""
                pro = " Pro" if m.group(2) else ""
                out["name"] = f"{zh} {num}{pro}".strip() if (num or pro) else zh
                out["model_en"] = f"{en.capitalize()} {num}{pro}".strip()
                break
        return out
    vk = VENDOR_PADS.get(group.get("vid"))
    if vk:
        out.update(brand=vk[1], brand_key=vk[0], name=vk[2] if not product or "controller" in low else product)
    return out


# ---- XInput ----
class _Battery(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ubyte), ("level", ctypes.c_ubyte)]


class _Caps(ctypes.Structure):  # XINPUT_CAPABILITIES（只用前几个字段，后面留足空间）
    _fields_ = [("Type", ctypes.c_ubyte), ("SubType", ctypes.c_ubyte), ("Flags", ctypes.c_ushort),
                ("_rest", ctypes.c_byte * 32)]


_XI = None


def _xinput():
    global _XI
    if _XI is None:
        _XI = False
        if sys.platform == "win32":
            for name in ("xinput1_4", "xinput1_3"):  # 9_1_0 没有读电量的接口
                try:
                    _XI = ctypes.WinDLL(name)
                    break
                except OSError:
                    continue
    return _XI or None


BATTERY_DISCONNECTED, BATTERY_WIRED, BATTERY_ALKALINE, BATTERY_NIMH = 0, 1, 2, 3


def xinput_slots() -> list[dict]:
    """XInput 四个位置里连着的手柄：slot、wired（电池类型报「有线」）、level（0~3，有线 / 读不到为 None）。"""
    xi = _xinput()
    if xi is None:
        return []
    out = []
    for i in range(4):
        caps = _Caps()
        if xi.XInputGetCapabilities(i, 0, ctypes.byref(caps)) != 0:
            continue  # 这个位置没手柄
        b = _Battery()
        bt = None
        try:
            if xi.XInputGetBatteryInformation(i, 0, ctypes.byref(b)) == 0:
                bt = b.type
        except AttributeError:
            pass
        out.append({"slot": i, "subtype": caps.SubType, "wired": bt == BATTERY_WIRED,
                    "level": b.level if bt in (BATTERY_ALKALINE, BATTERY_NIMH) else None})
    return out


def pads(groups: list[dict], slots: list[dict] | None = None) -> list[dict]:
    """从 `drivers.scan()` 的结果里挑出手柄，带上型号和 XInput 状态。

    XInput 的位置号和 HID 设备对不上号：只有一个 XInput 手柄、一个 XInput 位置时才把电量 / 连接算给它。
    online：XInput 手柄看位置里有没有手柄（接收器插着、手柄没开时可能没有）；其他手柄插着就算。"""
    found = [g for g in groups if g.get("category") == "gamepad"]
    slots = xinput_slots() if slots is None else slots
    xi = [g for g in found if is_xinput(g)]
    out = []
    for g in found:
        d = {"key": g["key"], "vid": g["vid"], "pid": g["pid"], "product": g.get("product", ""),
             "xinput": is_xinput(g), **identify(g)}
        if d["xinput"]:
            s = slots[0] if len(xi) == 1 and len(slots) == 1 else None
            d["online"] = bool(slots) if len(xi) == 1 else None
            if s is not None:
                d["slot"] = s["slot"]
                d["level"] = s["level"]
                d["wired_report"] = s["wired"]
        else:
            d["online"] = True
        out.append(d)
    return out


def merge_flydigi(pads_: list[dict], fd: dict | None) -> list[dict]:
    """把飞智空间站服务读到的（`flydigi.read_all`）并进手柄列表。

    fd：{"state": "ok" | "busy" | "missing" | "error", "list": [...], "reason": ...}。每个飞智手柄带上
    `fd_state`；读到时再带 `fd`（电量档、板载配置、当前配置），以服务为准算 online。
    只有一个飞智手柄、服务也只报一台时才对上号；服务报了而 HID 里没认出来的（别的模式 / 名字认不出）单独加一条。"""
    if fd is None:
        return pads_
    out = [dict(p) for p in pads_]
    fly = [p for p in out if p.get("brand_key") == "flydigi"]
    for p in fly:
        p["fd_state"] = fd.get("state")
        if fd.get("reason"):
            p["fd_reason"] = fd["reason"]
    found = fd.get("list") or []
    if fd.get("state") != "ok":
        return out
    if len(fly) == 1 and len(found) == 1:
        fly[0]["fd"] = found[0]
        fly[0]["online"] = bool(found[0].get("connected"))
        return out
    known = {p.get("fd", {}).get("uid") for p in fly}
    for d in found:
        if d.get("uid") in known:
            continue
        info = identify({"product": "Flydigi " + (d.get("name") or ""), "collections": []})
        out.append({"key": "flydigi-" + (d.get("uid") or d.get("code") or "?"), "vid": d.get("vid", 0),
                    "pid": d.get("pid", 0), "product": d.get("name", ""), "xinput": False, **info,
                    "mode": CONNECT_MODE.get(d.get("connect"), ""), "online": bool(d.get("connected")),
                    "fd_state": "ok", "fd": d})
    return out


CONNECT_MODE = {1: "有线", 2: "接收器", 3: "蓝牙"}


if __name__ == "__main__":  # 真机只读诊断
    import drivers
    print("XInput：", xinput_slots())
    for p in pads(drivers.scan()):
        print(p)
