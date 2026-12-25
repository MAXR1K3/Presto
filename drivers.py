"""
设备驱动注册表：认出插着的外设是哪个品牌 / 什么类型，以及本程序对它支持到什么程度。

支持程度（status）：
  supported   已支持：真机验证过，能按场景切换（Pulsar / Arctis / 八宝 / Rakka，代码在各自模块里）
  partial     部分支持：能读状态，真机验证过写入的那几项能按场景切换（Shure MV7+）
  readonly    只读：有驱动但写命令没在真机验证过 —— 只显示电量 / 当前轮询率等，不切换
              （WRITE_EXPERIMENTAL 里的项：用户在设置里打开「实验性写入」后才会写，写后读回核对）
  unsupported 未支持：只能认出品牌，没有驱动

接入新设备的步骤见 README「接入新设备」。新驱动写成 Driver 子类，加进 DRIVERS 即可被扫描到；
写命令在真机验证之前，WRITE_VERIFIED 保持空，set() 会直接拒绝。
"""
from __future__ import annotations

import hidio

# ---- 品牌识别 ----
# 只收确认过的 VID；国产品牌很多共用芯片厂的 VID，靠设备自报的厂商名 / 产品名关键词识别
VENDORS = {
    0x046D: "罗技 Logitech", 0x1532: "雷蛇 Razer", 0x1038: "赛睿 SteelSeries", 0x1B1C: "海盗船 Corsair",
    0x0951: "HyperX", 0x0B05: "华硕 ASUS", 0x1E7D: "冰豹 ROCCAT", 0x31E3: "Wooting", 0x3434: "Keychron",
    0x2516: "酷冷至尊 Cooler Master", 0x3710: "Pulsar", 0x1CA6: "无缺", 0x5249: "Rakka",
    0x05A7: "Bose", 0x14ED: "舒尔 Shure", 0x045E: "微软 Microsoft",
}
CHIP_VENDORS = {  # 很多国产外设直接用芯片 / 方案厂的 VID：只能说出方案，品牌靠产品名关键词
    0x258A: "中颖 SinoWealth 方案", 0x1915: "Nordic 方案", 0x093A: "原相 PixArt 方案",
    0x04D9: "盛群 Holtek 方案", 0x0C45: "松翰 Sonix 方案", 0x3554: "Compx 方案",
    0x373B: "ATK / VXE", 0x25A7: "Compx 方案", 0x260D: "达尔优 Dareu", 0x391D: "VGN", 0x33E4: "G-Wolves",
}
KEYWORDS = [  # (关键词（小写）, 显示名)；先长后短，避免 "atk" 误配
    ("attack shark", "Attack Shark"), ("darmoshark", "达摩鲨 Darmoshark"), ("mchose", "迈从 MCHOSE"),
    ("lamzu", "Lamzu"), ("vxe", "VXE"), ("vgn", "VGN"), ("scyrox", "Scyrox"), ("g-wolves", "G-Wolves"), ("atk", "ATK"), ("ajazz", "黑爵 AJAZZ"),
    ("aula", "狼蛛 AULA"), ("dareu", "达尔优 Dareu"), ("rapoo", "雷柏 Rapoo"), ("madlions", "MADLIONS"),
    ("wlmouse", "WLMOUSE"), ("monsgeek", "MonsGeek"), ("akko", "Akko"), ("leobog", "LEOBOG"),
    ("zowie", "卓威 ZOWIE"), ("endgame", "Endgame Gear"), ("finalmouse", "Finalmouse"),
    ("flydigi", "飞智 Flydigi"), ("glorious", "Glorious"), ("ninjutso", "Ninjutso"), ("logitech", "罗技 Logitech"), ("razer", "雷蛇 Razer"),
]


def brand_of(vid: int, manufacturer: str = "", product: str = "") -> str:
    text = f"{manufacturer} {product}".lower()
    for kw, name in KEYWORDS:
        if kw in text:
            return name
    if vid in VENDORS:
        return VENDORS[vid]
    if vid in CHIP_VENDORS:
        return CHIP_VENDORS[vid]
    return manufacturer or "未知品牌"


# 名字里不带 mouse 的鼠标系列（这些鼠标常带一个键盘接口，按接口会被认成键盘）
MOUSE_SERIES = ("basilisk", "viper", "deathadder", "naga", "orochi", "cobra", "mamba", "lancehead", "atheris",
                "superlight", "g502", "g305", "g703", "g903", "keris", "gladius", "chakram", "harpe", "spatha")


def category_of(cols: list[dict], product: str = "") -> str:
    """mouse / keyboard / audio / gamepad / other（按产品名关键词，其次按 HID 用途猜）。"""
    p = product.lower()
    import gamepad
    if gamepad.is_gamepad({"collections": cols, "product": product}):
        return "gamepad"
    if any(k in p for k in ("headset", "arctis", "audio", "mic", "speaker", "soundlink", "耳机", "麦")):
        return "audio"
    if any(k in p for k in ("keyboard", "键盘", " kb")):
        return "keyboard"
    if any(k in p for k in ("mouse", "鼠标", "dongle", "receiver") + MOUSE_SERIES):
        return "mouse"
    usages = {(c["usage_page"], c["usage"]) for c in cols}
    if any(c["usage_page"] == 1 and c["usage"] == 6 and c["in_len"] > 9 for c in cols):
        return "keyboard"  # 全键无冲（NKRO）报告：多半是键盘
    if (1, 2) in usages:
        return "mouse"
    if (1, 6) in usages:
        return "keyboard"
    if any(up in (0x0B, 0x0C) for up, _ in usages):
        return "audio"
    return "other"


CATEGORY_NAMES = {"mouse": "鼠标", "keyboard": "键盘", "audio": "音频", "gamepad": "手柄", "other": "其他"}
STATUS_NAMES = {"supported": "已支持", "partial": "部分支持", "readonly": "只读", "unsupported": "未支持"}
READABLE = ("partial", "readonly")  # 有驱动、能读状态（界面显示读数）

# 「实验性写入」：用户在设置页打开后，WRITE_EXPERIMENTAL 里的项（照公开资料写、没有真机验证）才会写入。
# 默认关。界面启动时按 ui.experimental_write 设置
EXPERIMENTAL_WRITE = False


# ---- 驱动 ----
class NotVerified(Exception):
    """写命令还没在真机验证过。"""


class Driver:
    id = ""
    label = ""                       # 驱动名（界面上显示）
    status = "readonly"
    category = ""                    # 型号确定时直接给类型，不用猜
    WRITE_VERIFIED: frozenset = frozenset()  # 真机验证过的可写项，例如 {"polling_rate"}
    WRITE_EXPERIMENTAL: frozenset = frozenset()  # 照公开资料写好、没有真机验证的可写项
    # 只在某些型号上真机验证过的可写项：项 → {(VID, PID)}（用户用「参与适配」第 3 步测过、读回一致）。
    # 这些型号不用打开「实验性写入」就随场景写，列表里显示「部分支持」
    VERIFIED_MODELS: dict = {}

    def verified(self, key: str, group: dict | None) -> bool:
        return bool(group) and (group.get("vid"), group.get("pid")) in self.VERIFIED_MODELS.get(key, ())

    def can_write(self, key: str, group: dict | None = None) -> bool:
        return (key in self.WRITE_VERIFIED or self.verified(key, group)
                or (EXPERIMENTAL_WRITE and key in self.WRITE_EXPERIMENTAL))

    def status_for(self, group: dict) -> str:
        """这台设备的支持程度：有真机验证过的可写项就是「部分支持」。"""
        if self.status == "readonly" and any(self.verified(k, group) for k in self.VERIFIED_MODELS):
            return "partial"
        return self.status

    def match(self, group: dict) -> bool:
        raise NotImplementedError

    def read(self, group: dict) -> dict:
        """只读查询：返回 {name?, battery?, polling_rate?, rates?, firmware?, devices?}。"""
        return {}

    def set(self, group: dict, key: str, value) -> list[dict]:
        """写一项，返回每台设备的结果 [{name?, old, new} / {error} / {offline}]。"""
        if not self.can_write(key, group):
            raise NotVerified(f"{self.label} 的「{key}」还没在真机验证，不会写入设备"
                              + ("（可以在设置里打开「实验性写入」）" if key in self.WRITE_EXPERIMENTAL else ""))
        return self._write(group, key, value)

    def _write(self, group: dict, key: str, value) -> list[dict]:
        raise NotImplementedError


class NativeDriver(Driver):
    """已支持的设备：读写在各自模块里（界面有专门的卡片），这里只负责认出来。"""
    status = "supported"

    def __init__(self, id: str, label: str, vid: int, pids: tuple[int, ...]) -> None:
        self.id, self.label, self.vid, self.pids = id, label, vid, pids

    def match(self, group: dict) -> bool:
        return group["vid"] == self.vid and group["pid"] in self.pids


class LogitechDriver(Driver):
    id = "logitech_hidpp"
    label = "罗技 HID++"
    WRITE_EXPERIMENTAL = frozenset({"polling_rate"})

    def _write(self, group: dict, key: str, value) -> list[dict]:
        import logitech_hidpp
        return logitech_hidpp.write_polling_group(group, int(value))

    def match(self, group: dict) -> bool:
        import logitech_hidpp
        return bool(logitech_hidpp.hidpp_collections(group["collections"]))

    def read(self, group: dict) -> dict:
        import logitech_hidpp
        return logitech_hidpp.read_group(group)


class RazerDriver(Driver):
    id = "razer"
    label = "雷蛇"
    WRITE_EXPERIMENTAL = frozenset({"polling_rate"})

    def _write(self, group: dict, key: str, value) -> list[dict]:
        import razer_hid
        return razer_hid.write_polling_group(group, int(value))

    def match(self, group: dict) -> bool:
        import razer_hid
        return bool(razer_hid.control_collections(group["collections"]))

    def read(self, group: dict) -> dict:
        import razer_hid
        return razer_hid.read_group(group)


class RazerNativeDriver(Driver):
    """正式支持的雷蛇鼠标（razer_hid.NATIVE_MODELS，Basilisk Mobile）：和 Pulsar / 龙鳞一样走鼠标卡片、随场景写
    轮询率和 DPI（读写在 razer_hid 的「正式支持」部分），这里只负责认出来、不放进「其他外设」。
    要排在 RazerDriver 前面。"""
    id = "razer_native"
    label = "雷蛇"
    category = "mouse"
    status = "supported"

    def match(self, group: dict) -> bool:
        import razer_hid
        return razer_hid.is_native(group)

    def read(self, group: dict) -> dict:
        import razer_hid
        return razer_hid.native_mouse_info(group)


class RogDriver(Driver):
    id = "rog"
    label = "华硕 ROG"
    category = "mouse"
    WRITE_EXPERIMENTAL = frozenset({"polling_rate"})

    def match(self, group: dict) -> bool:
        import rog_mouse
        return rog_mouse.model_of(group) is not None and bool(rog_mouse.control_collections(group["collections"]))

    def read(self, group: dict) -> dict:
        import rog_mouse
        return rog_mouse.read_group(group)

    def _write(self, group: dict, key: str, value) -> list[dict]:
        import rog_mouse
        return rog_mouse.write_polling_group(group, int(value))


class RogOmniDriver(Driver):
    """华硕 Omni 接收器（龙鳞 ACE mini 等）：和 Pulsar 一样当正式支持的鼠标（读写在 rog_mouse 的 Omni 部分，
    界面走鼠标卡片），这里只负责认出来、不放进「其他外设」。"""
    id = "rog_omni"
    label = "华硕 ROG Omni 接收器"
    category = "mouse"
    status = "supported"

    def match(self, group: dict) -> bool:
        import rog_mouse
        return rog_mouse.is_omni(group)

    def read(self, group: dict) -> dict:
        import rog_mouse
        return rog_mouse.read_omni(group)


class CompxDriver(Driver):
    """Compx 方案的无线鼠标（VXE / ATK / VGN 等）。场景不写：档位编码各型号不一样，要先实测（见 compx_mouse 开头）。"""
    id = "compx"
    label = "Compx 方案"
    category = "mouse"
    TEST_RATES = (500, 2000, 1000, 125)  # 参与适配时先试的档：要带上 2000，编码不一样的就是 1000 以上的档

    def match(self, group: dict) -> bool:
        import compx_mouse
        return compx_mouse.matches(group)

    def read(self, group: dict) -> dict:
        import compx_mouse
        return compx_mouse.read_group(group)

    def _write(self, group: dict, key: str, value) -> list[dict]:
        import compx_mouse
        return compx_mouse.write_polling_group(group, int(value))


class ShureMv7Driver(Driver):
    id = "shure_mv7"
    label = "Shure MV7+"
    category = "audio"
    status = "partial"  # 能读全部状态；真机验证过的项（shure_mv7.WRITE_VERIFIED）能按场景切换

    def match(self, group: dict) -> bool:
        import shure_mv7
        return group["vid"] == shure_mv7.VID and group["pid"] == shure_mv7.PID

    def read(self, group: dict) -> dict:
        import shure_mv7
        c = shure_mv7.control_collection(group["collections"])
        if c is None:
            raise shure_mv7.Mv7Error("没有找到控制接口")
        with shure_mv7.Mv7(hidio.HidDevice(c["path"], shure_mv7.READ_TIMEOUT_MS)) as m:
            st = m.read_all()
        st["present"] = True
        return st


DRIVERS: list[Driver] = [
    NativeDriver("pulsar_x2cl", "Pulsar X2 CrazyLight", 0x3710, (0x5406, 0x3414, 0x3524)),
    NativeDriver("arctis_nova", "Arctis Nova Pro Wireless", 0x1038, (0x12E0, 0x12E5, 0x225D)),  # PC 版 / Xbox 版
    NativeDriver("babao60he", "八宝 60 HE", 0x1CA6, (0x1B10,)),
    NativeDriver("rakka60atlas", "Rakka 60 Atlas", 0x5249, (0xA203,)),
    LogitechDriver(),
    RazerNativeDriver(),
    RazerDriver(),
    RogDriver(),
    RogOmniDriver(),
    CompxDriver(),
    ShureMv7Driver(),
]


def any_verified_models() -> bool:
    """有没有驱动在某些型号上真机验证过写入（有的话场景切换时要扫一遍设备）。"""
    return any(d.VERIFIED_MODELS for d in DRIVERS)


def driver_by_id(driver_id: str) -> Driver | None:
    return next((d for d in DRIVERS if d.id == driver_id), None)


def writable_groups(key: str, groups: list[dict] | None = None) -> list[tuple[dict, Driver]]:
    """现在插着、而且这一项允许写入的通用驱动设备（已支持的老设备有自己的模块，不在这里）。"""
    if groups is None:
        groups = scan()
    out = []
    for g in groups:
        drv = driver_by_id(g.get("driver", ""))
        if drv is not None and not isinstance(drv, NativeDriver) and drv.can_write(key, g):
            out.append((g, drv))
    return out


def set_all(key: str, value, groups: list[dict] | None = None) -> list[dict]:
    """把一项设置写到所有能写的通用驱动设备。返回每台的结果，带 key（physical key）/ label（品牌 · 型号）。
    某台出错不影响其他台。"""
    out = []
    for g, drv in writable_groups(key, groups):
        label = f"{g.get('brand', drv.label)} · {g.get('product') or drv.label}"
        try:
            rows = drv.set(g, key, value)
        except Exception as e:  # noqa: BLE001  一台设备出错不影响其他
            rows = [{"error": str(e)}]
        for r in rows:
            out.append({"key": f"{g['key']}#{r.get('index', 0)}", "label": r.get("name") or label, **r})
    return out


def set_one(dev_key: str, key: str, value, groups: list[dict] | None = None) -> list[dict]:
    """只写一台（set_all 结果里的 key，「physical key#槽位」）。恢复原值用。设备不在了返回 []。"""
    phys = dev_key.split("#")[0]
    for g, drv in writable_groups(key, groups):
        if g["key"] == phys:
            return drv.set(g, key, value)
    return []


# ---- 扫描 ----
def group_collections(cols: list[dict]) -> list[dict]:
    """把 HID 集合按物理设备归组。"""
    groups: dict[str, dict] = {}
    for c in cols:
        k = hidio.physical_key(c)
        g = groups.setdefault(k, {"key": k, "vid": c["vid"], "pid": c["pid"], "manufacturer": "",
                                  "product": "", "collections": []})
        g["collections"].append(c)
        g["manufacturer"] = g["manufacturer"] or c.get("manufacturer", "")
        g["product"] = g["product"] or c.get("product", "")
    # 同一型号多个接口实例号不同时（没有序列号）会被拆开：按 VID/PID + 产品名再并一次
    merged: dict[tuple, dict] = {}
    for g in groups.values():
        mk = (g["vid"], g["pid"], g["product"])
        if mk in merged and not any(c.get("serial") for c in g["collections"]):
            merged[mk]["collections"] += g["collections"]
        else:
            merged.setdefault(mk, g)
    return list(merged.values())


def classify(group: dict) -> dict:
    drv = next((d for d in DRIVERS if d.match(group)), None)
    group["brand"] = brand_of(group["vid"], group["manufacturer"], group["product"])
    group["category"] = category_of(group["collections"], group["product"])
    group["driver"] = drv.id if drv else ""
    group["driver_label"] = drv.label if drv else ""
    group["status"] = drv.status_for(group) if drv else "unsupported"
    if drv and drv.category:
        group["category"] = drv.category
    elif drv and drv.status == "supported":  # 已知型号：类型不用猜
        group["category"] = {"arctis_nova": "audio", "babao60he": "keyboard",
                             "rakka60atlas": "keyboard"}.get(drv.id, "mouse")
    return group


STATUS_ORDER = {"supported": 0, "partial": 1, "readonly": 2, "unsupported": 3}
CATEGORY_ORDER = {"mouse": 0, "keyboard": 1, "audio": 2, "gamepad": 3, "other": 4}


def scan() -> list[dict]:
    """列出所有插着的 HID 设备（只查属性，不和设备通信）。"""
    groups = [classify(g) for g in group_collections(hidio.enumerate_hid())]
    groups.sort(key=lambda g: (STATUS_ORDER[g["status"]], CATEGORY_ORDER[g["category"]], g["brand"], g["product"]))
    return groups


def read_details(group: dict) -> dict:
    """对只读驱动的设备读一次状态（会和设备通信，只发读取命令）。"""
    drv = driver_by_id(group.get("driver", ""))
    if drv is None or group.get("status", drv.status) not in READABLE:
        return {}
    return drv.read(group)


def _reading_bits(x: dict) -> list[str]:
    bits = []
    b = x.get("battery") or {}
    if b.get("percent") is not None:
        bits.append(f"{b['percent']}%" + (" 充电中" if b.get("charging") else " 已充满" if b.get("full") else ""))
    elif b.get("voltage_mv"):
        bits.append(f"{b['voltage_mv']} mV" + (" 充电中" if b.get("charging") else ""))
    if x.get("polling_rate"):
        bits.append(f"{x['polling_rate']} Hz")
    if x.get("dpi"):
        bits.append(f"{x['dpi']} DPI")
    if x.get("profile"):
        bits.append(f"配置 {x['profile']}")
    if x.get("firmware"):
        bits.append(f"固件 {x['firmware']}")
    return bits


def reading_text(details: dict | None) -> str:
    """只读驱动读到的状态 → 一行短句（界面和诊断信息共用）。"""
    d = details or {}
    if "error" in d:
        return "读取失败：" + d["error"]
    if d.get("asleep"):
        return "休眠或没开机 · 动一下再看"
    if "present" in d:  # Shure MV7+
        import shure_mv7
        return shure_mv7.describe(d)
    if "devices" in d:  # 罗技：直连一台，或接收器上连着几台
        if not d["devices"]:
            return "接收器上没有配对的设备" if d.get("receiver") else "设备没有回复"
        parts = []
        for x in d["devices"]:
            label = x.get("name") or (f"设备 {x['index']}" if d.get("receiver") else "")
            if x.get("offline"):
                parts.append(f"{label} 未连接（休眠或没开机）".strip())
            else:
                parts.append(" · ".join([p for p in [label] + _reading_bits(x) if p]))
        return "；".join(parts)
    return " · ".join(_reading_bits(d))


def _reading_debug(d: dict) -> list[str]:
    """诊断信息里的读数细节：协议版本、事务 ID、每一项的错误。真机验证时发给开发者看。"""
    rows = []
    items = [(f"设备 {x.get('index')}", x) for x in d.get("devices", [])] or [("", d)]
    for label, x in items:
        extra = [f"{k} {x[k]}" for k in ("protocol", "transaction_id", "report_id") if x.get(k)]
        if x.get("rates"):
            extra.append("可选 " + "/".join(map(str, x["rates"])))
        extra += [f"{k[:-6]}：{v}" for k, v in x.items() if k.endswith("_error")]
        extra += [f"{k}：{v}" for k, v in (x.get("errors") or {}).items()]
        if "present" in x:  # MV7+：原始读数全列出来，真机核对用
            extra += [f"{k}={x[k]}" for k in ("firmware", "gain", "auto_level", "mute", "monitor_mix", "playback",
                                              "high_pass", "limiter", "compressor", "denoiser", "popper", "tone")
                      if k in x]
        if extra:
            rows.append(f"    {label + ' ' if label else ''}" + "  ".join(extra))
    return rows


def diagnostics_text(groups: list[dict]) -> str:
    """可复制的诊断信息（不含序列号），用于反馈「我的设备不支持」和只读驱动的真机验证。"""
    lines = []
    for g in groups:
        lines.append(f"[{STATUS_NAMES[g['status']]}] {g['brand']} · {g['product'] or '（无产品名）'}  "
                     f"VID {g['vid']:04X}  PID {g['pid']:04X}  类型 {CATEGORY_NAMES[g['category']]}"
                     + (f"  驱动 {g['driver_label']}" if g.get("driver_label") else ""))
        if g.get("details") is not None:
            lines.append("    读数：" + (reading_text(g["details"]) or "（没有读到内容）"))
            lines += _reading_debug(g["details"])
        for c in sorted(g["collections"], key=lambda c: (c["usage_page"], c["usage"])):
            mi = hidio.interface_number(c["path"])
            lines.append(f"    用途页 {c['usage_page']:04X}/{c['usage']:04X}  输入 {c['in_len']}  输出 {c['out_len']}"
                         f"  特性 {c['feature_len']}" + (f"  接口 {mi}" if mi is not None else ""))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    found = scan()
    if "--read" in sys.argv:  # 对只读驱动的设备读一次（只发读取命令）
        for g in found:
            if g["status"] in READABLE:
                try:
                    g["details"] = read_details(g)
                except Exception as e:  # noqa: BLE001
                    g["details"] = {"error": str(e)}
    print(diagnostics_text(found))
