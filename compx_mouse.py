"""
Compx 方案的无线鼠标（VXE、ATK、VGN、Scyrox、达尔优部分型号等）：读电量、固件、轮询率、DPI。

**状态：未在真机验证。** 协议和 Pulsar X2 CrazyLight 是同一套（17 字节、报告 ID 08、厂商页 FF02），组包 / 校验直接用
pulsar_x2cl 里真机验证过的函数。

协议和型号来源（公开资料）：pulsar-mouse-linux（MIT）、Battery Hub（MIT）、RazerAutoPollingRate（ISC）。

**场景不会写这些鼠标**（WRITE_EXPERIMENTAL 是空的，打开「实验性写入」也不写），原因：
  - 轮询率的档位编码各型号不完全一样：0x10 / 0x20 在新固件上是 2000 / 4000 Hz，在有的老型号上是 1000 / 2000 Hz，
    写错了读回照样「一致」；
  - 写的是鼠标的存储区，没有「只改当前」的命令。
要先由用户在「参与适配」里测：写一档 → 读回 → 晃动鼠标**实测** → 改回。实测通过的型号再加进驱动的 VERIFIED_MODELS。

只发这些命令：01 握手、03 是否在线、04 电量、12 固件、08 读存储；写只有 07 写地址 0（轮询率），只能经 write_polling_group。
**绝不发 09（恢复出厂）。**
"""
from __future__ import annotations

import os
import time

import hidio
import pulsar_x2cl as px

PAGE, USAGE, LEN = px.VENDOR_USAGE_PAGE, 0x02, px.REPORT_LEN
VID_COMPX = 0x3554
# 别家 VID 下用同一颗芯片的：还要有 FF04 这个集合才认（同一个 VID 下也有别的方案）
CHIP_VIDS = (0x373B, 0x25A7, 0x260D, 0x379A)
VID_DAREU = 0x260D
# 其他品牌按型号认（这些 VID 下的其他产品说的是别的协议）
EXACT = {(0x3710, p) for p in (0x3510, 0x3527, 0x5504, 0x7507)} | {
    (0x33E4, 0x3854), (0x35BB, 0xD3FB), (0x046A, 0x0330), (0x046A, 0x0332)} | {
    (0x391D, p) for p in (0x1005, 0x1A05, 0x101D, 0x1A1A, 0x1032, 0x102D, 0x1034, 0x1A2F, 0x1035, 0x1A30,
                          0x1036, 0x1A31, 0x1038, 0x1A32, 0x1039, 0x1A33)}
REPLY_MS, POKES = 350, 4   # 这类固件常常不理第一条请求：没回就再发


class CompxError(Exception):
    pass


def control_collection(cols: list[dict]) -> dict | None:
    """17 字节收发的命令集合。同 VID 的键盘接收器（3554:FA09）是 20 字节，不会被认进来。"""
    return next((c for c in cols if c["usage_page"] == PAGE and c["usage"] == USAGE
                 and c["in_len"] == LEN and c["out_len"] == LEN), None)


def matches(group: dict) -> bool:
    cols = group["collections"]
    if control_collection(cols) is None:
        return False
    vid, pid = group["vid"], group["pid"]
    if vid == VID_COMPX or (vid, pid) in EXACT:
        return True
    return vid in CHIP_VIDS and any(c["usage_page"] == 0xFF04 and c["usage"] == 0x02 for c in cols)


def parse_battery(r: bytes, vid: int = VID_COMPX) -> dict | None:
    """{percent, charging, mv}；0%（没准备好 / 休眠）返回 None。"""
    pct = r[6]
    if pct <= 10 and (r[5] == 0x01 or r[4] == 0x0A):  # 有的固件只报 0~10 档
        pct *= 10
    if not 0 < pct <= 100:
        return None
    mv = (r[8] << 8) | r[9]
    charging = r[7] == 1 or (vid == VID_DAREU and r[7] == 2)
    return {"percent": pct, "charging": charging and pct < 100, "mv": mv if 2500 <= mv <= 4500 else None}


class CompxMouse:
    def __init__(self, dev, vid: int = VID_COMPX) -> None:
        self.dev, self.vid = dev, vid

    def __enter__(self) -> "CompxMouse":
        self.dev.__enter__()
        return self

    def __exit__(self, *a) -> None:
        self.dev.__exit__(*a)

    def _send(self, pkt: bytes) -> None:
        try:
            self.dev.set_output(pkt)       # Pulsar 的接口没有 OUT 端点，只能这样发；这类鼠标多半一样
        except hidio.HidError:
            self.dev.write(pkt)

    def command(self, pkt: bytes, pokes: int = POKES) -> bytes:
        cmd = pkt[1]
        for _ in range(pokes):
            self._send(pkt)
            end = time.monotonic() + REPLY_MS / 1000
            while (left := end - time.monotonic()) > 0:
                r = self.dev.read(LEN, max(1, int(left * 1000)))
                if r is None:
                    break
                if not px.valid_reply(r, cmd):   # 鼠标主动上报的、别的命令的回复
                    continue
                if cmd == px.CMD_MEM_GET and bytes(r[3:6]) != pkt[3:6]:
                    continue
                return r
        raise CompxError("鼠标没有回应")

    def online(self) -> bool:
        return self.command(px.build_simple(px.CMD_STATUS))[6] == 1

    def battery(self) -> dict | None:
        return parse_battery(self.command(px.build_simple(px.CMD_BATTERY)), self.vid)

    def firmware(self) -> str:
        r = self.command(px.build_simple(px.CMD_FIRMWARE))
        return f"{r[6]:x}.{r[7]:02x}"

    def _mem(self, addr: int, n: int) -> bytes:
        return bytes(self.command(px.build_mem_get(addr, n))[6:6 + n])

    def polling(self) -> int:
        raw = self._mem(px.ADDR_POLLING, 1)[0]
        if raw not in px.VAL_TO_HZ:
            raise CompxError(f"不认识的轮询率编码 0x{raw:02X}")
        return px.VAL_TO_HZ[raw]

    def dpi(self) -> int:
        a = self._mem(px.ADDR_DPI_ACTIVE, 2)
        if (a[0] + a[1]) & 0xFF != 0x55 or a[0] >= 8:
            raise CompxError("DPI 档读数不对")
        rec = self._mem(px.ADDR_DPI_STAGES + a[0] * 4, 4)
        if sum(rec) & 0xFF != 0x55:
            raise CompxError("DPI 记录校验不对")
        return px.decode_dpi(rec)

    def max_rate(self) -> int:
        """接收器 / 数据线最高能到多少；问不出来按 1000。"""
        ch = os.urandom(4)
        try:
            ident = px.decode_identity(self.command(px.build_identity(ch), pokes=2), ch)
        except CompxError:
            return 1000
        return px.CONNECTION.get((ident or {}).get("connection"), ("", 1000))[1]

    def set_polling(self, hz: int) -> tuple[int, int]:
        """(原来, 读回)。相同不写。"""
        old = self.polling()
        if old == hz:
            return old, old
        self.command(px.build_set_polling(hz), pokes=1)   # 写命令只发一次，不重复写存储
        now = self.polling()
        if now != hz:
            raise CompxError(f"写入后读回 {now} Hz，与目标 {hz} Hz 不符")
        return old, now


def _open(group: dict) -> CompxMouse:
    c = control_collection(group["collections"])
    if c is None:
        raise CompxError("没有找到控制接口")
    return CompxMouse(hidio.HidDevice(c["path"], REPLY_MS), group["vid"])


def read_group(group: dict) -> dict:
    """{battery, firmware, polling_rate, rates, dpi}；接收器在、鼠标休眠 / 没开机时是 {asleep: True}。"""
    with _open(group) as m:
        if not m.online():
            return {"asleep": True}
        top = m.max_rate()
        out: dict = {"rates": [r for r in sorted(px.HZ_TO_VAL) if r <= top]}
        for k, fn in (("battery", m.battery), ("firmware", m.firmware), ("polling_rate", m.polling), ("dpi", m.dpi)):
            try:
                out[k] = fn()
            except CompxError as e:
                out[k + "_error"] = str(e)
        return out


def write_polling_group(group: dict, hz: int) -> list[dict]:
    """设置轮询率。返回 [{old, new} / {error} / {offline, error}]（格式和雷蛇 / 罗技一样）。"""
    if hz not in px.HZ_TO_VAL:
        return [{"error": f"不支持 {hz} Hz"}]
    try:
        with _open(group) as m:
            if not m.online():
                return [{"offline": True, "error": "鼠标休眠或没开机"}]
            old, new = m.set_polling(hz)
            return [{"old": old, "new": new}]
    except (CompxError, hidio.HidError) as e:
        return [{"error": str(e)}]
