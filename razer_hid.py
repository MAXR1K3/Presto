"""
雷蛇设备：固件版本、电量、充电状态、当前轮询率；实验性地切换轮询率。

**正式支持的型号**（`NATIVE_MODELS`，2026-12-02 起：Basilisk Mobile 1532:00D4，用户「参与适配」第 3 步
真机验证轮询率 1000 → 500 → 125 → 1000）：和 Pulsar / 龙鳞一样当正式鼠标——`read_all_native()` 返回
和 `pulsar_x2cl.read_all_info()` 同格式的项（鼠标卡片、概览、托盘、续航都照用），场景写轮询率
（`set_polling_native`）和 DPI（`set_dpi_native`：0x04/0x05 不存储，只改当前 DPI，不动档位表）。
真机读数（2026-12-02）：序列号 0x00/0x82、电量 0x07/0x80（0~255）、充电 0x07/0x84、轮询率 0x00/0x85
（不支持 HyperPolling 0x00/0xC0，回 05）、DPI 0x04/0x85（[存储, X高, X低, Y高, Y低]）都能读。
**坑**：设备回「不支持」之后，下一条命令第一次读到的常是上一条的回复（命令号对不上）——要接着读。

其他雷蛇型号**未在真机验证**。读取只发 get 命令（命令号最高位为 1）。唯一的写命令是设置轮询率
（照 OpenRazer：普通 0x00/0x05 写 1 字节档位；HyperPolling 0x00/0x40 写 [子项, 档位]，
官方软件对部分型号子项 0x00、0x01 各发一次），只在用户打开「实验性写入」时由 drivers 调用；
先读当前值，相同不写，写后读回核对。

协议来源（公开资料）：OpenRazer（GPL）razer_common / razerchromacommon 的报告格式。
要点：
  - 90 字节特性报告（前面加报告 ID 0 共 91 字节），HidD_SetFeature 发、HidD_GetFeature 收
  - [状态, 事务ID, 剩余包数(2), 协议类型, 数据长度, 命令类, 命令号, 参数×80, 校验, 保留]
  - 校验 = 第 2~87 字节异或
  - 事务 ID 因型号而异（0x1F / 0x3F / 0xFF），设备不会告诉你：挨个试，第一个回「成功」的就是
  - 回复状态：0x01 忙（无线设备常见，稍后再读）、0x02 成功、0x03 失败、0x04 超时、0x05 不支持
"""
from __future__ import annotations

import time

import hidio

VID = 0x1532
REPORT_LEN = 90
FEATURE_LEN = REPORT_LEN + 1
TRANSACTION_IDS = (0x1F, 0x3F, 0xFF)

ST_BUSY, ST_OK, ST_FAIL, ST_TIMEOUT, ST_UNSUPPORTED = 0x01, 0x02, 0x03, 0x04, 0x05

# 只读命令白名单（命令类, 命令号, 数据长度）。写命令不在这里，request() 也会拒绝
GET_FIRMWARE = (0x00, 0x81, 0x02)
GET_SERIAL = (0x00, 0x82, 0x16)
GET_POLLING = (0x00, 0x85, 0x01)
GET_HYPERPOLLING = (0x00, 0xC0, 0x02)
GET_BATTERY = (0x07, 0x80, 0x02)
GET_CHARGING = (0x07, 0x84, 0x02)
GET_DPI = (0x04, 0x85, 0x07)
READ_COMMANDS = {GET_FIRMWARE, GET_SERIAL, GET_POLLING, GET_HYPERPOLLING, GET_BATTERY, GET_CHARGING, GET_DPI}
# 写命令白名单：设置轮询率、设置当前 DPI（不存储），只能经 set_polling() / set_dpi() 发
SET_POLLING = (0x00, 0x05, 0x01)
SET_HYPERPOLLING = (0x00, 0x40, 0x02)
SET_DPI = (0x04, 0x05, 0x07)
WRITE_COMMANDS = {SET_POLLING, SET_HYPERPOLLING, SET_DPI}
NOSTORE = 0x00

# 正式支持的型号：PID → (型号名, DPI 上限)。只认这些，别的雷蛇仍走 drivers 里的只读 / 实验性驱动
NATIVE_MODELS = {0x00D4: ("Basilisk Mobile", 18000)}
NATIVE_RATES = [125, 500, 1000]
DPI_MIN, DPI_STEP = 100, 50

POLLING_HZ = {0x01: 1000, 0x02: 500, 0x08: 125}
HYPERPOLLING_HZ = {0x01: 8000, 0x02: 4000, 0x04: 2000, 0x08: 1000, 0x10: 500, 0x40: 125}


class RazerError(Exception):
    pass


class RazerAsleep(RazerError):
    """无线鼠标休眠 / 不在范围内（接收器不回话）。"""


def crc(report: bytes) -> int:
    v = 0
    for b in report[2:88]:
        v ^= b
    return v


def build_report(tid: int, cmd: tuple[int, int, int], args: bytes = b"") -> bytes:
    cls, cid, size = cmd
    r = bytearray(REPORT_LEN)
    r[1] = tid
    r[5] = size
    r[6] = cls
    r[7] = cid
    r[8:8 + len(args)] = args
    r[88] = crc(r)
    return bytes(r)


def parse_reply(r: bytes, cmd: tuple[int, int, int]) -> tuple[int, bytes]:
    """(状态, 参数)。命令类 / 命令号对不上时状态返回 -1。"""
    if len(r) < REPORT_LEN or r[6] != cmd[0] or r[7] != cmd[1]:
        return -1, b""
    return r[0], bytes(r[8:88])


def parse_polling(args: bytes) -> int | None:
    return POLLING_HZ.get(args[0])


def parse_hyperpolling(args: bytes) -> int | None:
    # 参数第 0 字节是子项、第 1 字节是档位；个别型号放在第 0 字节，两种都认
    return HYPERPOLLING_HZ.get(args[1]) or HYPERPOLLING_HZ.get(args[0])


def control_collections(cols: list[dict]) -> list[dict]:
    """能收发 90 字节特性报告的集合；厂商页优先。"""
    out = [c for c in cols if c["vid"] == VID and c["feature_len"] == FEATURE_LEN]
    return sorted(out, key=lambda c: c["usage_page"] < 0xFF00)


class Razer:
    """dev 要有 set_feature(data) / get_feature(report_id, size)（hidio.HidDevice 或测试用的模拟设备）。"""

    def __init__(self, dev) -> None:
        self.dev = dev
        self.tid: int | None = None

    def __enter__(self) -> "Razer":
        self.dev.open()
        return self

    def __exit__(self, *a) -> None:
        self.dev.close()

    def _once(self, tid: int, cmd, args: bytes = b"", write: bool = False) -> tuple[int, bytes]:
        if cmd not in READ_COMMANDS and not (write and cmd in WRITE_COMMANDS):
            raise RazerError("只允许读取命令")  # 防止以后误把写命令传进来
        with hidio.DEVICE_LOCK:
            for _ in range(2):  # 一直读到别的命令的回复（上一条剩下的）：重发一次
                self.dev.set_feature(b"\x00" + build_report(tid, cmd, args))
                st = ST_TIMEOUT
                for _ in range(8):
                    time.sleep(0.03)
                    st, a = parse_reply(self.dev.get_feature(0, FEATURE_LEN)[1:], cmd)
                    if st not in (ST_BUSY, -1):
                        return st, a
                if st == ST_BUSY:
                    break
        return ST_TIMEOUT, b""

    def request(self, cmd, args: bytes = b"", write: bool = False) -> bytes:
        tids = (self.tid,) if self.tid is not None else TRANSACTION_IDS
        last = None
        for tid in tids:
            st, a = self._once(tid, cmd, args, write)
            if st == ST_OK:
                self.tid = tid
                return a
            last = st
        if last == ST_UNSUPPORTED:
            raise RazerError("设备不支持这条命令")
        if last == ST_TIMEOUT:
            raise RazerAsleep("鼠标没有回话（休眠或不在范围内）")
        raise RazerError(f"设备没有成功回复（状态 {last}）")

    def firmware(self) -> str:
        a = self.request(GET_FIRMWARE)
        return f"{a[0]}.{a[1]:02d}"

    def battery(self) -> dict:
        pct = round(self.request(GET_BATTERY)[1] * 100 / 255)
        try:
            charging = bool(self.request(GET_CHARGING)[1])
        except (RazerError, hidio.HidError):
            charging = False
        return {"percent": pct, "charging": charging}

    def polling(self) -> int | None:
        return self._hyper() or parse_polling(self.request(GET_POLLING))

    def _hyper(self) -> int | None:
        if getattr(self, "no_hyper", False):
            return None
        try:
            return parse_hyperpolling(self.request(GET_HYPERPOLLING))
        except RazerAsleep:
            raise
        except (RazerError, hidio.HidError):
            self.no_hyper = True
            return None

    def serial(self) -> str:
        s = bytes(self.request(GET_SERIAL)[:22]).split(b"\x00")[0].decode("ascii", "ignore").strip()
        return s if len(s) >= 6 and s.isalnum() else ""

    def get_dpi(self) -> int:
        a = self.request(GET_DPI, bytes([NOSTORE]))
        return a[1] << 8 | a[2]

    def set_dpi(self, dpi: int, dpi_max: int = 18000) -> tuple[int, int]:
        """把当前 DPI（X、Y 一样）改成 dpi。返回 (原来, 现在)；相同不写；写后读回。不存储、不动档位表。"""
        cur = self.get_dpi()
        want = snap_dpi(dpi, dpi_max)
        if cur == want:
            return cur, want
        self.request(SET_DPI, bytes([NOSTORE, want >> 8, want & 0xFF, want >> 8, want & 0xFF, 0, 0]), write=True)
        got = self.get_dpi()
        if got != want:
            raise RazerError(f"写入后读回 {got} DPI，不是 {want}")
        return cur, want

    def set_polling(self, hz: int) -> tuple[int | None, int]:
        """设成最接近 hz 的档位。返回 (原来的 Hz, 现在的 Hz)；相同不写；写后读回。"""
        hyper = self._hyper()
        table = HYPERPOLLING_HZ if hyper else POLLING_HZ
        cur = hyper or parse_polling(self.request(GET_POLLING))
        want = min(table.values(), key=lambda r: (abs(r - hz), -r))
        if cur == want:
            return cur, want
        code = {v: k for k, v in table.items()}[want]
        if hyper:
            self.request(SET_HYPERPOLLING, bytes([0x00, code]), write=True)
            try:  # 部分型号（接收器 + 鼠标）要再发一次子项 0x01；不支持就算了
                self.request(SET_HYPERPOLLING, bytes([0x01, code]), write=True)
            except (RazerError, hidio.HidError):
                pass
        else:
            self.request(SET_POLLING, bytes([code]), write=True)
        got = self.polling()
        if got != want:
            raise RazerError(f"写入后读回 {got} Hz，不是 {want} Hz（这个型号可能不支持这一档）")
        return cur, want


def read_group(group: dict) -> dict:
    cols = control_collections(group["collections"])
    if not cols:
        raise RazerError("没有找到控制接口")
    errors = []
    for c in cols:
        try:
            with Razer(hidio.HidDevice(c["path"], feature_only=True)) as r:
                d = {"firmware": r.firmware(), "transaction_id": f"0x{r.tid:02X}"}
                for k, fn in (("battery", r.battery), ("polling_rate", r.polling)):
                    try:
                        d[k] = fn()
                    except (RazerError, hidio.HidError) as e:
                        d[k + "_error"] = str(e)
                return d
        except (RazerError, hidio.HidError) as e:
            errors.append(str(e))
    raise RazerError("；".join(errors) or "读取失败")


def write_polling_group(group: dict, hz: int) -> list[dict]:
    """设置轮询率。返回 [{old, new} 或 {error}]（和罗技的格式一致，一台设备一项）。"""
    cols = control_collections(group["collections"])
    if not cols:
        raise RazerError("没有找到控制接口")
    errors = []
    for c in cols:
        try:
            with Razer(hidio.HidDevice(c["path"], feature_only=True)) as r:
                try:
                    old, new = r.set_polling(hz)
                except RazerError as e:
                    if r.tid is None:  # 这个集合不回话：换下一个
                        raise
                    return [{"error": str(e)}]
                return [{"old": old, "new": new}]
        except (RazerError, hidio.HidError) as e:
            errors.append(str(e))
    raise RazerError("；".join(errors) or "写入失败")


# ============================================================
#  正式支持的型号（NATIVE_MODELS）：和 Pulsar / 龙鳞同一套鼠标卡片
# ============================================================
def snap_dpi(dpi: int, dpi_max: int = 18000) -> int:
    return max(DPI_MIN, min(dpi_max, round(int(dpi) / DPI_STEP) * DPI_STEP))


def nearest_rate(hz: int) -> int:
    return min(NATIVE_RATES, key=lambda r: (abs(r - hz), -r))


def is_native(group: dict) -> bool:
    return group["vid"] == VID and group["pid"] in NATIVE_MODELS and bool(control_collections(group["collections"]))


def _native_groups() -> list[dict]:
    import drivers
    return [g for g in drivers.group_collections(hidio.enumerate_hid(VID)) if is_native(g)]


def _open(group: dict) -> "Razer":
    return Razer(hidio.HidDevice(control_collections(group["collections"])[0]["path"], feature_only=True))


def native_key(group: dict) -> str:
    return f"{group['pid']:04x}-{group['key'].rsplit(':', 1)[-1]}"


def native_mouse_info(group: dict) -> dict:
    """一只正式支持的雷蛇鼠标 → 和 pulsar_x2cl.read_all_info() 同样格式的一项。"""
    model, dpi_max = NATIVE_MODELS[group["pid"]]
    out: dict = {"brand": "Razer", "vendor": "razer", "model": model, "model_guess": False, "wired": False,
                 "online": False, "battery": None, "firmware": None, "polling_rate": None,
                 "connection": "无线 / 数据线（最高 1000 Hz）", "key": native_key(group),
                 "rates": list(NATIVE_RATES), "max_rate": max(NATIVE_RATES), "dpi_max": dpi_max}
    try:
        with _open(group) as r:
            b = r.battery()
            out["online"] = True
            out["battery"] = {**b, "mv": None}
            out["firmware"] = r.firmware()
            ms = r.serial()
            if ms:
                out["uid"] = f"razer-{ms.lower()}"   # 鼠标自己的序列号：换接收器 / 插线都不变
                out["serial"] = ms
            for k, fn in (("polling_rate", r.polling), ("dpi", r.get_dpi)):
                try:
                    out[k] = fn()
                except RazerAsleep:
                    raise
                except (RazerError, hidio.HidError) as e:
                    out[k + "_error"] = str(e)
    except RazerAsleep:
        out["online"] = False
    except (RazerError, hidio.HidError) as e:
        return {**out, "error": str(e)}
    return out


def read_all_native() -> list[dict]:
    return [native_mouse_info(g) for g in _native_groups()]


def set_polling_native(hz: int) -> tuple[int, int]:
    """所有正式支持的雷蛇鼠标设成最接近 hz 的档位。返回 (已设置数, 休眠跳过数)；全部出错 → RazerError。"""
    done, offline, errors = 0, 0, []
    for g in _native_groups():
        try:
            with _open(g) as r:
                r.no_hyper = True  # 正式支持的型号都不支持 HyperPolling（真机回 05）
                r.set_polling(nearest_rate(hz))
            done += 1
        except RazerAsleep:
            offline += 1
        except (RazerError, hidio.HidError) as e:
            errors.append(str(e))
    if errors and not done:
        raise RazerError("；".join(errors))
    return done, offline


def set_dpi_native(dpi: "int | dict") -> list[dict]:
    """当前 DPI 改成 dpi；dpi 是 {key: (档, 值)} 时只写这些（恢复原值用）。
    每只一项 {key, stage, old, new} / {key, offline} / {key, error}（stage 恒为 0：雷蛇直接改当前 DPI）。"""
    out = []
    for g in _native_groups():
        key = native_key(g)
        if isinstance(dpi, dict) and key not in dpi:
            continue
        value = dpi[key][1] if isinstance(dpi, dict) else dpi
        try:
            with _open(g) as r:
                old, new = r.set_dpi(value, NATIVE_MODELS[g["pid"]][1])
            out.append({"key": key, "stage": 0, "old": old, "new": new})
        except RazerAsleep:
            out.append({"key": key, "offline": True})
        except (RazerError, hidio.HidError) as e:
            out.append({"key": key, "error": str(e)})
    return out


if __name__ == "__main__":  # 真机只读诊断：python razer_hid.py
    for info in read_all_native():
        print(info)
