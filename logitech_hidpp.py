"""
罗技 HID++ 2.0：识别设备名、电量、当前回报率；实验性地切换回报率。

**状态：未在真机验证。** 读取只发 getFeature / ping / 读名字 / 读电量 / 读回报率 / 读板载配置模式。
唯一的写命令是设置回报率（`set_polling`，照 Solaar：0x8061 函数 3 写档位索引、0x8060 函数 2 写毫秒数），
只在用户打开「实验性写入」时由 drivers 调用；先读当前值，相同不写，写后读回核对。
板载配置模式（0x8100 开着）下设备可能不认主机改的回报率：读回对不上时报错说明，不替用户切到主机模式。

协议来源（公开资料）：Solaar（GPL）、libratbag（MIT）对 HID++ 2.0 的实现与文档。
要点：
  - 厂商集合 UsagePage 0xFF00：短报告 0x10（7 字节，Usage 1）、长报告 0x11（20 字节，Usage 2）
  - **Windows 把短报告和长报告拆成两个 HID 集合**：长报告集合上发请求，但设备 / 接收器回的短报告
    （HID++ 1.0 出错、通知）只出现在短报告集合上，所以两个集合都要打开、都要读（`HidppLink`）
  - 请求 [报告ID, 设备号, 功能索引, 函数号<<4 | 软件ID, 参数…]；设备号：直连 0xFF，接收器上的设备 1~6
  - 功能索引要先用根功能（索引 0，函数 0）按功能 ID 查出来
  - 出错回复：HID++ 2.0 为 [.., 设备号, 0xFF, 功能索引, 函数|软件ID, 错误码]；HID++ 1.0 为功能索引位置是 0x8F
  - ping（根功能函数 1）：HID++ 2.0 设备回协议版本；接收器本身回 1.0 错误「无效子 ID」；
    接收器槽位上没配对设备回「未知设备」，配对了但没开机 / 休眠回「资源错误」
"""
from __future__ import annotations

import time

import hidio

VID = 0x046D
USAGE_PAGES = (0xFF00, 0xFF43)
SHORT, LONG = 0x10, 0x11
SHORT_LEN, LONG_LEN = 7, 20
SW_ID = 0x0B  # 软件 ID（低 4 位，非 0），用来认出自己请求的回复
DIRECT = 0xFF
RECEIVER_SLOTS = range(1, 7)
DIRECT_TIMEOUT_MS, SLOT_TIMEOUT_MS = 600, 300  # 无线设备经接收器转发，回复要慢一些

F_ROOT = 0x0000
F_NAME = 0x0005
F_BATTERY_STATUS = 0x1000
F_BATTERY_VOLTAGE = 0x1001
F_UNIFIED_BATTERY = 0x1004
F_REPORT_RATE = 0x8060
F_EXT_REPORT_RATE = 0x8061
F_ONBOARD_PROFILES = 0x8100

# HID++ 1.0 错误码（接收器回的）
ERR1_INVALID_SUBID = 0x01
ERR1_CONNECT_FAILED = 0x04
ERR1_UNKNOWN_DEVICE = 0x08
ERR1_RESOURCE = 0x09

# 0x8061 回报率索引 → Hz
EXT_RATE_HZ = {0: 125, 1: 250, 2: 500, 3: 1000, 4: 2000, 5: 4000, 6: 8000}


class HidppError(Exception):
    def __init__(self, msg: str, code: int | None = None, v1: bool = False) -> None:
        super().__init__(msg)
        self.code, self.v1 = code, v1


class FeatureMissing(HidppError):
    pass


def build_request(dev: int, feat_idx: int, func: int, params: bytes = b"", long: bool = True) -> bytes:
    """请求报告：长报告 20 字节（参数最多 16 字节），短报告 7 字节（参数最多 3 字节）。"""
    size = LONG_LEN if long else SHORT_LEN
    if len(params) > size - 4:
        raise ValueError("参数太长")
    body = bytes([LONG if long else SHORT, dev & 0xFF, feat_idx & 0xFF, ((func & 0x0F) << 4) | SW_ID]) + bytes(params)
    return body.ljust(size, b"\x00")


def parse_reply(r: bytes | None, dev: int, feat_idx: int, func: int):
    """('ok', 参数) / ('err', 错误码) / ('err1', 错误码)（HID++ 1.0）/ None（不是这条请求的回复）。"""
    if not r or len(r) < 5 or r[0] not in (SHORT, LONG) or r[1] != (dev & 0xFF):
        return None
    fb = ((func & 0x0F) << 4) | SW_ID
    if r[2] == 0xFF and r[3] == feat_idx and r[4] == fb:      # HID++ 2.0 错误
        return ("err", r[5] if len(r) > 5 else -1)
    if r[2] == 0x8F and r[3] == feat_idx and r[4] == fb:      # HID++ 1.0 错误
        return ("err1", r[5] if len(r) > 5 else -1)
    if r[2] == feat_idx and r[3] == fb:
        return ("ok", bytes(r[4:]))
    return None


def rates_from_8060_flags(flags: int) -> list[int]:
    """0x8060 getReportRateList：第 i 位 = (i+1) 毫秒。"""
    return sorted({round(1000 / (i + 1)) for i in range(8) if flags >> i & 1})


def rates_from_8061_flags(flags: int) -> list[int]:
    return sorted(EXT_RATE_HZ[i] for i in EXT_RATE_HZ if flags >> i & 1)


def parse_unified_battery(p: bytes) -> dict:
    """0x1004 get_status：[电量%, 档位, 充电状态, 外接电源]。充电状态 1/2 = 充电中，3 = 已充满。"""
    return {"percent": p[0], "charging": p[2] in (1, 2), "full": p[2] == 3}


def parse_battery_status(p: bytes) -> dict:
    """0x1000：[电量%, 下一档, 状态]。状态 1 / 2 / 4 = 充电中，3 = 已充满。"""
    return {"percent": p[0], "charging": p[2] in (1, 2, 4), "full": p[2] == 3}


def hidpp_collections(cols: list[dict]) -> list[dict]:
    """罗技的 HID++ 集合，长报告优先。"""
    out = [c for c in cols if c["vid"] == VID and c["usage_page"] in USAGE_PAGES
           and c["out_len"] in (SHORT_LEN, LONG_LEN)]
    return sorted(out, key=lambda c: c["out_len"] != LONG_LEN)


def link_collections(cols: list[dict]) -> list[dict]:
    """同一个 USB 接口上的 HID++ 集合（长报告在前，再跟短报告），优先选有长报告的接口。"""
    by_if: dict = {}
    for c in hidpp_collections(cols):
        by_if.setdefault(hidio.interface_number(c["path"]), []).append(c)
    if not by_if:
        return []
    best = max(by_if.values(), key=lambda cs: any(c["out_len"] == LONG_LEN for c in cs))
    return sorted(best, key=lambda c: c["out_len"] != LONG_LEN)


def is_receiver(group: dict) -> bool:
    return "receiver" in (group.get("product") or "").lower()


class HidppLink:
    """一个接口上的 HID++ 通道：在第一个集合（长报告优先）上发，所有集合上收。"""

    def __init__(self, cols: list[dict], timeout_ms: int = 600) -> None:
        if not cols:
            raise HidppError("没有找到 HID++ 接口")
        self.cols = cols
        self.long = cols[0]["out_len"] == LONG_LEN
        self.handles: list[hidio.HidDevice] = []
        self.timeout_ms = timeout_ms

    def __enter__(self) -> "HidppLink":
        for i, c in enumerate(self.cols):
            try:
                self.handles.append(hidio.HidDevice(c["path"], self.timeout_ms).open())
            except hidio.HidError:
                if i == 0:  # 发送用的集合打不开：放弃；只收的集合打不开就少收一路
                    self.close()
                    raise
        return self

    def __exit__(self, *a) -> None:
        self.close()

    def close(self) -> None:
        for h in self.handles:
            h.close()
        self.handles = []

    def write(self, data: bytes) -> None:
        self.handles[0].write(data)

    def read(self, timeout_ms: int) -> bytes | None:
        if len(self.handles) == 1:
            return self.handles[0].read(64, timeout_ms)
        end = time.monotonic() + timeout_ms / 1000
        while True:
            for h in self.handles:  # 每路等一小会儿，轮着收；没读走的报告留在系统缓冲里，不会丢
                r = h.read(64, 8)
                if r:
                    return r
            if time.monotonic() >= end:
                return None


class Hidpp:
    """和一台 HID++ 设备（直连 0xFF 或接收器上的 1~6 号）对话。link 要有 write(data) / read(timeout_ms) / long。"""

    def __init__(self, link, dev: int = DIRECT, timeout_ms: int = 500) -> None:
        self.link = link
        self.dev = dev
        self.timeout_ms = timeout_ms
        self._index: dict[int, int] = {F_ROOT: 0}

    def request(self, feat_idx: int, func: int, params: bytes = b"") -> bytes:
        with hidio.DEVICE_LOCK:
            self.link.write(build_request(self.dev, feat_idx, func, params, self.link.long))
            end = time.monotonic() + self.timeout_ms / 1000
            while True:
                left = int((end - time.monotonic()) * 1000)
                if left <= 0:
                    break
                got = parse_reply(self.link.read(left), self.dev, feat_idx, func)
                if got is None:
                    continue  # 其他通知 / 别的请求的回复
                kind, val = got
                if kind != "ok":
                    raise HidppError(f"设备返回错误 {val}", val, kind == "err1")
                return val
        raise HidppError("设备没有回复")

    def ping(self) -> tuple[int, int] | None:
        """协议版本 (主, 次)；接收器本身返回 (1, 0)；槽位上的设备没开机 / 休眠返回 None。
        槽位上没配对设备抛 HidppError。"""
        try:
            p = self.request(0, 1, bytes([0, 0, 0x5A]))
        except HidppError as e:
            if e.v1 and e.code == ERR1_INVALID_SUBID:
                return (1, 0)
            if e.v1 and e.code in (ERR1_RESOURCE, ERR1_CONNECT_FAILED):
                return None
            raise
        return p[0], p[1]

    def feature_index(self, feature: int) -> int:
        if feature not in self._index:
            p = self.request(0, 0, bytes([feature >> 8, feature & 0xFF]))
            self._index[feature] = p[0]
        idx = self._index[feature]
        if not idx and feature != F_ROOT:
            raise FeatureMissing(f"不支持功能 0x{feature:04X}")
        return idx

    def has(self, feature: int) -> bool:
        try:
            self.feature_index(feature)
            return True
        except FeatureMissing:
            return False

    def name(self) -> str:
        idx = self.feature_index(F_NAME)
        n = self.request(idx, 0)[0]
        chars = b""
        while len(chars) < n:
            chunk = self.request(idx, 1, bytes([len(chars)]))
            if not chunk.strip(b"\x00"):
                break
            chars += chunk[:n - len(chars)]
        return chars.decode("utf-8", "replace").strip("\x00 ")

    def battery(self) -> dict | None:
        if self.has(F_UNIFIED_BATTERY):
            return parse_unified_battery(self.request(self.feature_index(F_UNIFIED_BATTERY), 1))
        if self.has(F_BATTERY_STATUS):
            return parse_battery_status(self.request(self.feature_index(F_BATTERY_STATUS), 0))
        if self.has(F_BATTERY_VOLTAGE):
            p = self.request(self.feature_index(F_BATTERY_VOLTAGE), 0)
            return {"percent": None, "voltage_mv": p[0] << 8 | p[1], "charging": bool(p[2] & 0x80)}
        return None

    def polling(self) -> tuple[int | None, list[int]]:
        """(当前 Hz, 支持的 Hz 列表)。"""
        if self.has(F_EXT_REPORT_RATE):
            idx = self.feature_index(F_EXT_REPORT_RATE)
            flags = self.request(idx, 1)
            cur = self.request(idx, 2)[0]
            return EXT_RATE_HZ.get(cur), rates_from_8061_flags(flags[0] << 8 | flags[1])
        if self.has(F_REPORT_RATE):
            idx = self.feature_index(F_REPORT_RATE)
            flags = self.request(idx, 0)[0]
            ms = self.request(idx, 1)[0]
            return (round(1000 / ms) if ms else None), rates_from_8060_flags(flags)
        return None, []


def nearest(rates: list[int], hz: int) -> int:
    return min(rates, key=lambda r: (abs(r - hz), -r))


def _onboard_on(h: Hidpp) -> bool:
    """板载配置模式开着（0x8100 函数 2 = getOnboardMode，1 = 板载）。只读。"""
    try:
        return h.has(F_ONBOARD_PROFILES) and h.request(h.feature_index(F_ONBOARD_PROFILES), 2)[0] == 1
    except HidppError:
        return False


def set_polling(h: Hidpp, hz: int) -> tuple[int | None, int]:
    """把回报率设成设备支持的、最接近 hz 的档位。返回 (原来的 Hz, 现在的 Hz)；相同不写；写后读回。"""
    cur, rates = h.polling()
    if not rates:
        raise FeatureMissing("这台设备不支持调回报率")
    want = nearest(rates, hz)
    if cur == want:
        return cur, want
    if h.has(F_EXT_REPORT_RATE):
        code = {v: k for k, v in EXT_RATE_HZ.items()}[want]
        h.request(h.feature_index(F_EXT_REPORT_RATE), 3, bytes([code]))
    else:
        h.request(h.feature_index(F_REPORT_RATE), 2, bytes([round(1000 / want)]))
    got, _ = h.polling()
    if got != want:
        hint = "；设备开着板载配置模式，回报率由板载配置决定（在 G HUB 里关掉板载配置后才能由本程序切换）"             if _onboard_on(h) else ""
        raise HidppError(f"写入后读回 {got} Hz，不是 {want} Hz{hint}")
    return cur, want


def write_polling_link(link, hz: int, receiver_hint: bool = False) -> list[dict]:
    """对直连设备或接收器上每台在线设备设置回报率。返回 [{index, name, old, new} 或 {index, error} 或 {index, offline}]。"""
    out = []
    targets = []
    if not receiver_hint:
        try:
            h = Hidpp(link, DIRECT, DIRECT_TIMEOUT_MS)
            ver = h.ping()
            if ver and ver[0] >= 2:
                targets = [h]
        except HidppError:
            pass
    if not targets:
        for i in RECEIVER_SLOTS:
            h = Hidpp(link, i, SLOT_TIMEOUT_MS)
            try:
                ver = h.ping()
            except HidppError:
                continue
            if ver is None:
                out.append({"index": i, "offline": True})
            elif ver[0] >= 2:
                targets.append(h)
    for h in targets:
        d: dict = {"index": h.dev}
        try:
            d["name"] = h.name()
        except HidppError:
            pass
        try:
            d["old"], d["new"] = set_polling(h, hz)
        except HidppError as e:
            d["error"] = str(e)
        out.append(d)
    return out


def write_polling_group(group: dict, hz: int) -> list[dict]:
    with HidppLink(link_collections(group["collections"])) as link:
        return write_polling_link(link, hz, is_receiver(group))


def read_device(h: Hidpp, version: tuple[int, int]) -> dict:
    """读一台 HID++ 2.0 设备：每一项单独容错，读不到的记 *_error。"""
    d = {"index": h.dev, "protocol": f"{version[0]}.{version[1]}"}
    for k, fn in (("name", h.name), ("battery", h.battery)):
        try:
            d[k] = fn()
        except HidppError as e:
            d[k + "_error"] = str(e)
    try:
        d["polling_rate"], d["rates"] = h.polling()
    except HidppError as e:
        d["polling_error"] = str(e)
    return d


def read_link(link, receiver_hint: bool = False) -> dict:
    """先试直连（0xFF）；回的是 HID++ 1.0（接收器本身）或者产品名像接收器时，再扫 1~6 号槽位。
    返回 {receiver, devices: [{index, name, battery, polling_rate, rates} 或 {index, offline: True}]}。"""
    receiver = receiver_hint
    if not receiver_hint:
        try:
            h = Hidpp(link, DIRECT, DIRECT_TIMEOUT_MS)
            ver = h.ping()
            if ver and ver[0] >= 2:
                return {"receiver": False, "devices": [read_device(h, ver)]}
            receiver = ver == (1, 0)
        except HidppError:
            pass
    out = []
    for i in RECEIVER_SLOTS:
        h = Hidpp(link, i, SLOT_TIMEOUT_MS)
        try:
            ver = h.ping()
        except HidppError:
            continue  # 这个槽位没配对设备
        if ver is None:
            out.append({"index": i, "offline": True})
        elif ver[0] >= 2:
            out.append(read_device(h, ver))
    if not out and not receiver:
        raise HidppError("设备没有回复（可能在休眠）")
    return {"receiver": True, "devices": out}


def read_group(group: dict) -> dict:
    """读一个罗技物理设备（直连或接收器）。"""
    with HidppLink(link_collections(group["collections"])) as link:
        return read_link(link, is_receiver(group))
