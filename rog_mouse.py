"""
华硕 ROG / TUF 鼠标：读当前轮询率 / 板载配置 / 固件；实验性地切换轮询率。

**状态：未在真机验证。** 协议来源：libratbag（MIT）的 asus.c / asus.h / data/devices/asus-*.device，
代码是自己写的。要点：
  - 厂商集合，64 字节输出 / 输入报告；请求 = [命令低字节, 命令高字节, 参数 × 62]（libratbag 按小端结构体发）
  - Windows 上前面多一个报告 ID 字节：libratbag 没写报告 ID（Linux 上不需要），OpenRGB 用 0xEE。
    所以先用读取命令试 0x00、0xEE，哪个有回复就用哪个；用错报告 ID 时 WriteFile 直接失败，不会发到设备
  - 回复 [状态低, 状态高, 结果 × 62]；状态 0xAAFF = 无效请求 / 鼠标休眠 / 没连上
  - 读设置 0x0412：轮询率字段的位置取决于 DPI 档数（2 或 4）和 SETTINGS_V2，不同型号不一样，
    所以**只认 MODELS 里有的型号**（照 libratbag 的设备文件），不在表里的不读也不写
  - 写设置 0x3151：[字段号, 0, 值]；轮询率的字段号 = DPI 档数；值 = RATES 里的序号
  - 不发保存命令 0x0350（会写闪存；场景切换很频繁）。写后读回核对：读回不对就报错
  - 走 Omni 接收器（0B05:1ACE）的鼠标报文格式不同：见文件后半的 Omni 部分（只读）
白名单：读 0x0412 / 0x0012，写只有 0x3151 + 轮询率字段。灯光 / 按键 / DPI / 恢复出厂一律不发。

Omni 接收器（0B05:1ACE，龙鳞 ACE mini 等新款无线鼠标共用）：**只读，2026-12-01 真机验证读取**（龙鳞 ACE mini，
接收器固件 version 1800）。协议来源 G-Helper（app/Peripherals/Mouse/AsusMouse.cs、Models/HarpeAceMini.cs）和
libratbag（src/asus.c 的 Omni 部分），代码自己写。接口 2 有三个 64 字节集合（含报告 ID，WriteFile / ReadFile）：
  - col01 UsagePage 0xFF02：接收器本身，报告 ID 0x01。`01 A0 00 00` → 配对列表：第 5 字节起每 4 字节一格，
    前两字节是设备 PID（小端），0 结束。真机回 `01 a0 00 01 00 65 1b …` → 1B65 = 龙鳞 ACE mini
  - col02 0xFF00：键盘通道（不用）；col03 0xFF01：鼠标通道，报告 ID 0x03，后面是和有线一样的命令
  - 电量 `03 12 07`：[5] 电量 %（0 = 休眠）、[10] > 0 充电中、[7] 低电量提醒 %；真机读到 81%
  - 设置 `03 12 04 00`：[13] 轮询率档位（高 4 位 = 8K 加速时的档位，否则低 3 位），档位 0~6 = 125~8000 Hz；真机 0x03 = 1000 Hz
  - 回复 [1..2] = FF AA：鼠标休眠 / 没连上
Omni 白名单：上面三条读取命令（OMNI_READS）+ 写轮询率 `03 51 31 04 00 档位`（omni_set_packet）。
  **2026-12-01 真机验证写入**：1000 → 500 → 1000 Hz，读回一致，约 20 ms。只验证过 125~1000 内的档位；
  2000~8000 要鼠标支持 8K 加速（G-Helper 用 `03 7D 20 02` 查，没发过），不支持时读回对不上会报错。
  DPI（2026-12-01 真机验证，龙鳞第 3 档 1100）：读 `03 12 00 00`（[12] 当前档，从 1 数）、`03 12 04 02`（4 档，每档 X 小端 2 字节 + Y 2 字节）、
  `03 12 04 03`（颜色）；写 `03 51 31 档 00 低 高 R G B`（颜色原样写回）→ 1100 → 800 → 1100，X、Y 都跟着变、颜色不变，约 35 ms。
  序列号 `03 12 12 02`（2026-12-02 真机读到 B00000000001）→ 鼠标编号 `rog-<序列号>`，换接收器也不变。
  8K 加速 `03 7D 20 02`：用户的龙鳞 + Omni 接收器回 FF AA（紧接着的读取正常，不是休眠）→ **只支持 125~1000 Hz**，
  场景要 2000 以上时写 1000（`omni_max_rate`）；以后插了 8K 加速接收器回 [5]=1 才放开。
  **不发保存 `03 50 03`**（G-Helper 每次都发，大概率写闪存；场景切换很频繁，退出时 Presto 自己恢复）。其他命令一律不发。
"""
from __future__ import annotations

import time

import hidio

VID = 0x0B05
RATES = (125, 250, 500, 1000)
PACKET = 64
CMD_GET_SETTINGS = 0x0412
CMD_GET_PROFILE = 0x0012
CMD_SET_SETTING = 0x3151
STATUS_ERROR = 0xAAFF
READ_COMMANDS = {CMD_GET_SETTINGS, CMD_GET_PROFILE}
REPORT_IDS = (0x00, 0xEE)
TIMEOUT_MS = 400

# PID → (型号, DPI 档数, 板载配置数, quirks)。来自 libratbag data/devices/asus-*.device（2026-12 版）
MODELS: dict[int, tuple[str, int, int, frozenset]] = {}
for _pids, _name, _dpis, _profiles, _q in (
    ((0x1816,), "ROG GX860 Buzzard", 2, 3, ""),
    ((0x1958,), "ROG Chakram Core", 4, 3, "DOUBLE_DPI STRIX_PROFILE"),
    ((0x1A18, 0x1A1A), "ROG Chakram X", 4, 5, "DOUBLE_DPI SEPARATE_XY_DPI"),
    ((0x18E3, 0x18E5), "ROG Chakram", 4, 3, "DOUBLE_DPI STRIX_PROFILE"),
    ((0x18CD,), "ROG Gladius II Origin PNK LTD", 2, 3, "DOUBLE_DPI"),
    ((0x1877,), "ROG Gladius II Origin", 2, 3, "DOUBLE_DPI"),
    ((0x1845,), "ROG Gladius II", 2, 3, ""),
    ((0x1A92,), "ROG Harpe Wireless", 4, 5, ""),
    ((0x1A66, 0x1A68), "ROG Keris Wireless AimPoint", 4, 5, ""),
    ((0x195E, 0x1960), "ROG Keris Wireless", 4, 3, "DOUBLE_DPI"),
    ((0x195C,), "ROG Keris", 4, 3, "DOUBLE_DPI"),
    ((0x1846,), "ROG Pugio", 2, 3, ""),
    ((0x1979, 0x1977), "ROG Spatha X", 4, 5, ""),
    ((0x18B4,), "ROG Strix Carry", 2, 3, "STRIX_PROFILE"),
    ((0x1847,), "ROG Strix Impact", 2, 1, ""),
    ((0x1947, 0x1949), "ROG Strix Impact II Wireless", 4, 3, ""),
    ((0x18E1,), "ROG Strix Impact II", 4, 3, ""),
    ((0x1A88,), "ROG Strix Impact III", 4, 3, "SETTINGS_V2"),
    ((0x1A9B,), "TUF Gaming M3 Gen II", 4, 3, ""),
    ((0x1A03,), "TUF Gaming M4 Air", 4, 3, ""),
    ((0x1C56, 0x1C57), "TUF Gaming Mini WL Miku", 4, 5, "SEPARATE_XY_DPI"),
):
    for _pid in _pids:
        MODELS[_pid] = (_name, _dpis, _profiles, frozenset(_q.split()))


class RogError(Exception):
    pass


class RogAsleep(RogError):
    """鼠标回 0xAAFF：休眠、没连上，或者不认这条命令。"""


def build(cmd: int, params: bytes = b"") -> bytes:
    return (cmd.to_bytes(2, "little") + bytes(params)).ljust(PACKET, b"\x00")[:PACKET]


def model_of(group: dict) -> tuple | None:
    return MODELS.get(group["pid"]) if group["vid"] == VID else None


def control_collections(cols: list[dict]) -> list[dict]:
    """厂商页上能收发 64 字节报告（Windows 报告长度 65 = 报告 ID + 64）的集合。"""
    return [c for c in cols if c["vid"] == VID and c["usage_page"] >= 0xFF00
            and c["out_len"] == PACKET + 1 and c["in_len"] >= PACKET + 1]


def rate_from_settings(raw: bytes, dpis: int, quirks: frozenset) -> int | None:
    """0x0412 的回复（含 2 字节状态）→ Hz。"""
    if "SETTINGS_V2" in quirks:
        i = raw[12] & 0x07
    elif dpis == 4:
        i = raw[12] | raw[13] << 8
    else:
        i = raw[8] | raw[9] << 8
    return RATES[i] if i < len(RATES) else None


def profile_from_reply(raw: bytes, quirks: frozenset) -> int:
    """0x0012 的回复 → 当前板载配置（从 1 数）。"""
    return raw[9 if "STRIX_PROFILE" in quirks else 10] + 1


class Rog:
    """dev 要有 open / close / write(data) / read(size, timeout_ms)（hidio.HidDevice 或测试用的模拟设备）。"""

    def __init__(self, dev, model: tuple) -> None:
        self.dev = dev
        self.name, self.dpis, self.profiles, self.quirks = model
        self.report_id: int | None = None

    def __enter__(self) -> "Rog":
        self.dev.open()
        return self

    def __exit__(self, *a) -> None:
        self.dev.close()

    def _once(self, rid: int, cmd: int, params: bytes) -> bytes | None:
        with hidio.DEVICE_LOCK:
            while self.dev.read(PACKET + 1, 1):  # 丢掉之前没读走的报告
                pass
            self.dev.write(bytes([rid]) + build(cmd, params))
            end = time.monotonic() + TIMEOUT_MS / 1000
            while (left := int((end - time.monotonic()) * 1000)) > 0:
                r = self.dev.read(PACKET + 1, left)
                if r and len(r) >= 3:
                    return bytes(r[1:])
        return None

    def query(self, cmd: int, params: bytes = b"", write: bool = False) -> bytes:
        if cmd not in READ_COMMANDS and not (write and cmd == CMD_SET_SETTING):
            raise RogError("只允许白名单里的命令")
        if write and self.report_id is None:
            raise RogError("还没确认报告格式，不写入")  # 写之前必须先有一条读取成功
        rids = (self.report_id,) if self.report_id is not None else REPORT_IDS
        for rid in rids:
            try:
                raw = self._once(rid, cmd, params)
            except hidio.HidError:
                continue  # 报告 ID 不对时 WriteFile 失败：换下一个
            if raw is None:
                continue
            if (raw[0] | raw[1] << 8) == STATUS_ERROR:
                raise RogAsleep("鼠标没有回应（休眠或没连上）")
            self.report_id = rid
            return raw
        raise RogError("设备没有回复")

    def polling(self) -> int | None:
        return rate_from_settings(self.query(CMD_GET_SETTINGS, b"\x00"), self.dpis, self.quirks)

    def profile(self) -> tuple[int, str]:
        raw = self.query(CMD_GET_PROFILE)
        return profile_from_reply(raw, self.quirks), f"{raw[13]}.{raw[14]:02d}.{raw[15]:02d}"

    def set_polling(self, hz: int) -> tuple[int | None, int]:
        """设成最接近 hz 的档位（125 / 250 / 500 / 1000）。返回 (原来, 现在)；相同不写；写后读回。"""
        cur = self.polling()
        want = min(RATES, key=lambda r: (abs(r - hz), -r))
        if cur == want:
            return cur, want
        self.query(CMD_SET_SETTING, bytes([self.dpis, 0x00, RATES.index(want)]), write=True)
        got = self.polling()
        if got != want:
            raise RogError(f"写入后读回 {got} Hz，不是 {want} Hz")
        return cur, want


def _open(group: dict):
    model = model_of(group)
    if model is None:
        raise RogError("不在已知型号表里")
    cols = control_collections(group["collections"])
    if not cols:
        raise RogError("没有找到控制接口")
    return cols, model


def read_group(group: dict) -> dict:
    cols, model = _open(group)
    errors = []
    for c in cols:
        try:
            with Rog(hidio.HidDevice(c["path"], TIMEOUT_MS), model) as r:
                d: dict = {"name": model[0]}
                d["polling_rate"] = r.polling()
                d["rates"] = list(RATES)
                d["report_id"] = f"0x{r.report_id:02X}"
                try:
                    d["profile"], d["firmware"] = r.profile()
                except RogError as e:
                    d["profile_error"] = str(e)
                return d
        except (RogError, hidio.HidError) as e:
            errors.append(str(e))
    raise RogError("；".join(errors) or "读取失败")


def write_polling_group(group: dict, hz: int) -> list[dict]:
    cols, model = _open(group)
    errors = []
    for c in cols:
        try:
            with Rog(hidio.HidDevice(c["path"], TIMEOUT_MS), model) as r:
                try:
                    old, new = r.set_polling(hz)
                except RogAsleep:
                    raise
                except RogError as e:
                    if r.report_id is None:
                        raise
                    return [{"name": model[0], "error": str(e)}]
                return [{"name": model[0], "old": old, "new": new}]
        except RogAsleep as e:
            return [{"name": model[0], "offline": True, "error": str(e)}]
        except (RogError, hidio.HidError) as e:
            errors.append(str(e))
    raise RogError("；".join(errors) or "写入失败")


# ============================================================
#  Omni 接收器（0B05:1ACE）：只读
# ============================================================
OMNI_PID = 0x1ACE
OMNI_PAGE_RECEIVER = 0xFF02
OMNI_PAGE_MOUSE = 0xFF01
OMNI_RATES = (125, 250, 500, 1000, 2000, 4000, 8000)
OMNI_PAIRING = bytes([0x01, 0xA0, 0x00, 0x00])
OMNI_BATTERY = bytes([0x03, 0x12, 0x07])
OMNI_SETTINGS = bytes([0x03, 0x12, 0x04, 0x00])
OMNI_PROFILE = bytes([0x03, 0x12, 0x00, 0x00])      # [12] = 当前 DPI 档（从 1 数）
OMNI_DPI = bytes([0x03, 0x12, 0x04, 0x02])          # 4 档 DPI：[5 + 档×4] 起小端 2 字节，×50 + 50
OMNI_DPI_COLORS = bytes([0x03, 0x12, 0x04, 0x03])   # 4 档颜色：[5 + 档×3] 起 R G B
OMNI_SERIAL = bytes([0x03, 0x12, 0x12, 0x02])       # 鼠标自己的序列号：[5..16] 12 个 ASCII 字符（libratbag）
OMNI_BOOSTER = bytes([0x03, 0x7D, 0x20, 0x02])      # 8K 加速：[5] == 1 才支持 2000~8000（G-Helper）；不支持时回 FF AA
OMNI_READS = (OMNI_PAIRING, OMNI_BATTERY, OMNI_SETTINGS, OMNI_PROFILE, OMNI_DPI, OMNI_DPI_COLORS,
              OMNI_SERIAL, OMNI_BOOSTER)
# 回复里要对上的命令字节（配对列表回复的第 3 字节是设备数，不是请求里的 00）
OMNI_ECHO = {OMNI_PAIRING: OMNI_PAIRING[1:2], **{p: p[1:] for p in OMNI_READS[1:]}}
OMNI_DPI_MIN, OMNI_DPI_MAX, OMNI_DPI_STEP = 100, 42000, 50   # 龙鳞 ACE mini（G-Helper HarpeAceMini）
# 配对列表里的 PID → 型号（照 G-Helper 的 Omni 识别表）。中文名是国行叫法
OMNI_MICE = {
    0x1B65: "ROG 龙鳞 ACE mini",
    0x1A94: "ROG 龙鳞 ACE Aim Lab 版",
    0x1B68: "ROG 龙鳞 ACE Extreme", 0x1B69: "ROG 龙鳞 ACE Extreme",
    0x1B1A: "ROG Keris II Ace", 0x1B18: "ROG Keris II Ace",
    0x1C0E: "ROG Keris II Origin", 0x1D4E: "ROG Keris II Origin",
    0x1AD7: "ROG Strix Impact III Wireless",
    0x1A72: "ROG Gladius III AimPoint",
    0x1A68: "ROG Keris Wireless AimPoint", 0x1A6A: "ROG Keris Wireless AimPoint",
}
OMNI_KEYBOARDS = {0x1A85, 0x1B42, 0x1CF1, 0x1AB0, 0x1B7A, 0x1B06}


def omni_collection(cols: list[dict], page: int) -> dict | None:
    return next((c for c in cols if c["vid"] == VID and c["pid"] == OMNI_PID and c["usage_page"] == page
                 and c["out_len"] == PACKET and c["in_len"] == PACKET), None)


def is_omni(group: dict) -> bool:
    return group["vid"] == VID and group["pid"] == OMNI_PID and \
        omni_collection(group["collections"], OMNI_PAGE_MOUSE) is not None


def parse_pairing(r: bytes) -> list[int]:
    out = []
    for i in range(5, len(r) - 1, 4):
        pid = r[i] | r[i + 1] << 8
        if not pid:
            break
        out.append(pid)
    return out


def omni_rate(raw: int) -> int | None:
    hi, lo = raw >> 4, raw & 0x07
    i = hi if hi else lo
    return OMNI_RATES[i] if i < len(OMNI_RATES) else None


def omni_asleep(r: bytes) -> bool:
    return (r[1] == 0xFF and r[2] == 0xAA) or not any(r[1:4])


class Omni:
    """dev 同 Rog。ask() 只发 OMNI_READS 里的命令；回复要对上命令字节才算。"""

    def __init__(self, dev) -> None:
        self.dev = dev

    def __enter__(self) -> "Omni":
        self.dev.open()
        return self

    def __exit__(self, *a) -> None:
        self.dev.close()

    def ask(self, pkt: bytes) -> bytes:
        if pkt not in OMNI_READS:
            raise RogError("只允许白名单里的命令")
        with hidio.DEVICE_LOCK:
            while self.dev.read(PACKET, 1):  # 丢掉之前没读走的报告
                pass
            self.dev.write(pkt.ljust(PACKET, b"\x00"))
            end = time.monotonic() + TIMEOUT_MS / 1000
            while (left := int((end - time.monotonic()) * 1000)) > 0:
                r = self.dev.read(PACKET, left)
                if not r or len(r) < 16 or r[0] != pkt[0]:
                    continue
                if omni_asleep(r):
                    raise RogAsleep("鼠标没有回应（休眠或没开机）")
                echo = OMNI_ECHO[pkt]
                if r[1:1 + len(echo)] == echo:
                    return bytes(r)
        raise RogError("接收器没有回复")


def read_omni(group: dict) -> dict:
    """{receiver: True, devices: [{name, pid, battery?, polling_rate?, offline?}]}（和罗技接收器同一格式）。"""
    cols = group["collections"]
    rc, mc = omni_collection(cols, OMNI_PAGE_RECEIVER), omni_collection(cols, OMNI_PAGE_MOUSE)
    if mc is None:
        raise RogError("没有找到鼠标通道")
    pids: list[int] = []
    if rc is not None:
        try:
            with Omni(hidio.HidDevice(rc["path"], TIMEOUT_MS)) as o:
                pids = parse_pairing(o.ask(OMNI_PAIRING))
        except (RogError, hidio.HidError):
            pids = []
    mice = [p for p in pids if p not in OMNI_KEYBOARDS]
    if pids and not mice:
        return {"receiver": True, "devices": []}
    pid = mice[0] if mice else None
    dev: dict = {"name": OMNI_MICE.get(pid, f"ROG 无线鼠标（{pid:04X}）" if pid else "ROG 无线鼠标"),
                 "pid": f"{pid:04X}" if pid else "", "rates": list(OMNI_RATES)}
    try:
        with Omni(hidio.HidDevice(mc["path"], TIMEOUT_MS)) as o:
            b = o.ask(OMNI_BATTERY)
            if b[5] == 0:
                raise RogAsleep("鼠标休眠中")
            dev["battery"] = {"percent": b[5], "charging": b[10] > 0, "low_warning": b[7]}
            try:
                dev["polling_rate"] = omni_rate(o.ask(OMNI_SETTINGS)[13])
            except RogError as e:
                dev["polling_rate_error"] = str(e)
    except RogAsleep:
        dev["offline"] = True
    return {"receiver": True, "devices": [dev]}


# ---- 当成正式支持的鼠标（和 Pulsar 同一套界面 / 场景切换）----
OMNI_SET_FIELD = 0x04   # 轮询率字段号 = DPI 档数（这些鼠标都是 4 档）


def omni_set_packet(hz: int) -> bytes:
    """写轮询率：03 51 31 04 00 档位。不发保存（03 50 03，大概率写闪存；场景切换很频繁）。"""
    return bytes([0x03, 0x51, 0x31, OMNI_SET_FIELD, 0x00, OMNI_RATES.index(hz)])


def _omni_groups() -> list[dict]:
    import drivers
    return [g for g in drivers.group_collections(hidio.enumerate_hid(VID)) if is_omni(g)]


def _serial(group: dict) -> str:
    return next((c.get("serial") for c in group["collections"] if c.get("serial")), "") or "x"


def omni_mouse_info(group: dict) -> dict:
    """一个 Omni 接收器 → 和 pulsar_x2cl.read_all_info() 同样格式的一项。"""
    serial = _serial(group)
    out: dict = {"brand": "ROG", "vendor": "rog_omni", "model": "无线鼠标", "model_guess": False, "wired": False,
                 "online": False, "battery": None, "firmware": None, "polling_rate": None,
                 "connection": "无线（Omni 接收器）", "key": f"1ace-{serial}", "serial": serial,
                 "rates": list(OMNI_RATES)}
    try:
        d = read_omni(group)
    except (RogError, hidio.HidError) as e:
        return {**out, "error": str(e)}
    devs = d.get("devices") or []
    if not devs:
        return {**out, "error": "接收器上没有配对的鼠标"}
    m = devs[0]
    out["model"] = m["name"].removeprefix("ROG ")
    legacy = f"rog{m['pid'].lower()}-{serial.lower()}" if m.get("pid") else None  # 旧编号：型号 + 接收器序列号
    if legacy:
        out["legacy_uid"] = legacy
    if m.get("offline"):
        return out  # 休眠：不给编号，界面沿用这个接收器上次看到的（和 Pulsar 一样），免得卡片来回换身份
    out["online"] = True
    if m.get("battery"):
        out["battery"] = {**m["battery"], "mv": None}
    out["polling_rate"] = m.get("polling_rate")
    mc = omni_collection(group["collections"], OMNI_PAGE_MOUSE)
    try:
        with OmniWriter(hidio.HidDevice(mc["path"], TIMEOUT_MS)) as o:
            ms = o.serial()
            if ms:
                out["uid"] = f"rog-{ms.lower()}"   # 鼠标自己的序列号：换接收器也不变
                out["mouse_serial"] = ms
            out["max_rate"] = o.max_rate()
            out["rates"] = [r for r in OMNI_RATES if r <= out["max_rate"]]
            out["connection"] = f"无线（Omni 接收器，最高 {out['max_rate']} Hz）"
            out["dpi"] = o.get_dpi()[1]
    except (RogError, hidio.HidError):
        pass
    if "uid" not in out and legacy:
        out["uid"] = legacy  # 读不到鼠标自己的序列号：退回旧编号
    return out


def read_all_omni() -> list[dict]:
    return [omni_mouse_info(g) for g in _omni_groups()]


def parse_serial(r: bytes) -> str:
    s = bytes(r[5:17]).split(b"\x00")[0].decode("ascii", "ignore").strip()
    return s if len(s) >= 6 and s.isalnum() else ""


def omni_snap_dpi(dpi: int) -> int:
    return max(OMNI_DPI_MIN, min(OMNI_DPI_MAX, round(int(dpi) / OMNI_DPI_STEP) * OMNI_DPI_STEP))


def omni_dpi_packet(slot: int, dpi: int, rgb: bytes) -> bytes:
    """改第 slot 档（从 0 数）的 DPI：03 51 31 档 00 低 高 R G B（颜色照读到的原样写回）。"""
    enc = (omni_snap_dpi(dpi) - OMNI_DPI_STEP) // OMNI_DPI_STEP
    return bytes([0x03, 0x51, 0x31, slot, 0x00, enc & 0xFF, enc >> 8, *rgb[:3]])


class OmniWriter(Omni):
    def booster(self) -> bool:
        """支不支持 8K 加速（2000~8000 Hz）。要在鼠标醒着时问：FF AA = 不支持。"""
        try:
            return self.ask(OMNI_BOOSTER)[5] == 0x01
        except RogError:  # FF AA / 没回复：当成不支持，最高 1000
            return False

    def max_rate(self) -> int:
        if getattr(self, "_max", None) is None:
            self._max = 8000 if self.booster() else 1000
        return self._max

    def serial(self) -> str:
        return parse_serial(self.ask(OMNI_SERIAL))

    def get_dpi(self) -> tuple[int, int]:
        """(当前档 从 0 数, 当前档的 DPI)。只读。"""
        slot = self.ask(OMNI_PROFILE)[12] - 1
        if not 0 <= slot <= 3:
            raise RogError(f"当前 DPI 档读数不对：{slot + 1}")
        return slot, self.stage_dpi(slot)

    def stage_dpi(self, slot: int) -> int:
        r = self.ask(OMNI_DPI)
        o = 5 + slot * 4
        return (r[o] | r[o + 1] << 8) * OMNI_DPI_STEP + OMNI_DPI_STEP

    def set_dpi(self, dpi: int, stage: int | None = None) -> tuple[int, int]:
        """把**当前档**改成 dpi。返回 (原来, 现在)；相同不写；写后读回。不切档、不改颜色、不保存。"""
        slot = self.get_dpi()[0] if stage is None else stage
        cur = self.stage_dpi(slot)
        want = omni_snap_dpi(dpi)
        if cur == want:
            return cur, want
        c = self.ask(OMNI_DPI_COLORS)
        self._write(omni_dpi_packet(slot, want, bytes(c[5 + slot * 3:8 + slot * 3])))
        got = self.stage_dpi(slot)
        if got != want:
            raise RogError(f"写入后读回 {got} DPI，不是 {want}")
        return cur, want

    def _write(self, pkt: bytes) -> None:
        """只发 03 51 31 开头的设置命令（轮询率 / DPI），等回执（有的话），FF AA = 拒绝。"""
        if pkt[:3] != bytes([0x03, 0x51, 0x31]):
            raise RogError("只允许白名单里的命令")
        with hidio.DEVICE_LOCK:
            while self.dev.read(PACKET, 1):
                pass
            self.dev.write(pkt.ljust(PACKET, bytes(1)))
            end = time.monotonic() + TIMEOUT_MS / 1000
            while (left := int((end - time.monotonic()) * 1000)) > 0:
                r = self.dev.read(PACKET, left)
                if r and len(r) >= 3 and r[0] == 0x03:
                    if r[1] == 0xFF and r[2] == 0xAA:
                        raise RogError("鼠标拒绝了这条命令")
                    if r[1:3] == pkt[1:3]:
                        return

    def set_polling(self, hz: int) -> tuple[int | None, int]:
        """返回 (原来, 现在)；相同不写；写后读回。"""
        cur = omni_rate(self.ask(OMNI_SETTINGS)[13])  # 先读：鼠标休眠时在这里抛 RogAsleep
        if hz > 1000 and hz > self.max_rate():
            hz = self.max_rate()  # 没有 8K 加速：最高 1000
        if cur == hz:
            return cur, hz
        self._write(omni_set_packet(hz))
        got = omni_rate(self.ask(OMNI_SETTINGS)[13])
        if got != hz:
            raise RogError(f"写入后读回 {got} Hz，不是 {hz} Hz")
        return cur, hz


def set_dpi_omni(dpi: "int | dict") -> list[dict]:
    """所有 Omni 接收器上在线的鼠标当前档改成 dpi；dpi 是 {key: (档, 值)} 时只写这些（恢复原值用）。
    每只一项 {key, stage, old, new} / {key, offline} / {key, error}。"""
    out = []
    for g in _omni_groups():
        key = f"1ace-{_serial(g)}"
        if isinstance(dpi, dict) and key not in dpi:
            continue
        stage, value = dpi[key] if isinstance(dpi, dict) else (None, dpi)
        mc = omni_collection(g["collections"], OMNI_PAGE_MOUSE)
        try:
            with OmniWriter(hidio.HidDevice(mc["path"], TIMEOUT_MS)) as o:
                if stage is None:
                    stage = o.get_dpi()[0]
                old, new = o.set_dpi(value, stage)
            out.append({"key": key, "stage": stage, "old": old, "new": new})
        except RogAsleep:
            out.append({"key": key, "offline": True})
        except (RogError, hidio.HidError) as e:
            out.append({"key": key, "error": str(e)})
    return out


def set_polling_omni(hz: int) -> tuple[int, int]:
    """把所有 Omni 接收器上在线的鼠标设为 hz。返回 (已设置数, 休眠跳过数)；没有接收器返回 (0, 0)。
    全部失败 → RogError。"""
    if hz not in OMNI_RATES:
        raise RogError(f"不支持 {hz} Hz")
    done, offline, errors = 0, 0, []
    for g in _omni_groups():
        mc = omni_collection(g["collections"], OMNI_PAGE_MOUSE)
        try:
            with OmniWriter(hidio.HidDevice(mc["path"], TIMEOUT_MS)) as o:
                o.set_polling(hz)
            done += 1
        except RogAsleep:
            offline += 1
        except (RogError, hidio.HidError) as e:
            errors.append(str(e))
    if errors and not done:
        raise RogError("；".join(errors))
    return done, offline


if __name__ == "__main__":  # 真机只读诊断：python rog_mouse.py
    import drivers
    for g in drivers.scan():
        if is_omni(g):
            print(g["product"], read_omni(g))
