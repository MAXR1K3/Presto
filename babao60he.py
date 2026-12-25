"""
无缺 WuqueStudio 八宝 BABAO60 HE 磁轴键盘：读取当前板载配置、配置名称、回报率；切换板载配置。

协议来源：官方网页驱动 drives-hid.wuquestudio.cn 的前端代码（WebHID，未混淆）。
  - VID 0x1CA6，PID 0x1B10；配置接口 UsagePage 0xFFB0，64 字节报告，报告 ID 0（Windows 上前面多 1 字节 0x00）
  - 命令 = [分类, 子命令, 读写, 参数…]，不足 64 字节补零，没有校验和；回复前 3 字节回显命令，第 4 字节起是数据
  - 分类 0x02（Global）：
      03 = 板载配置：00 读列表 / 01 读当前（回复[3] = 0~3）/ 03 n 读第 n 套的名称（回复[4:36] UTF-8）
      05 = 回报率：  00 读支持列表（回复[3] = 个数，[4:] = 档位）/ 01 读当前（回复[3] = 档位）
      回报率档位：0=8K 1=4K 2=2K 3=1K 4=500 5=250 6=125
  - 写入只允许 02 03 02 n（切换到第 n 套配置）。写之前先读，相同就不写；写之后立即读回确认，
    读回不一致就报错，不当成功。回报率写入（02 05 02 v）协议已知，暂不开放。
  - 绝不发送：02 01（恢复出厂）、02 02（保存参数）、02 06（校准）、分类 08（固件升级）

用法：  python babao60he.py          打印设备信息和当前状态
        python babao60he.py --raw    同时打印每条命令收发的原始字节
        python babao60he.py --switch N   切换到第 N 套配置（1~4），并读回确认
"""
from __future__ import annotations

import sys
import threading
import time

VID = 0x1CA6
PID = 0x1B10
USAGE_PAGE = 0xFFB0
REPORT_LEN = 64

RATES = {0: 8000, 1: 4000, 2: 2000, 3: 1000, 4: 500, 5: 250, 6: 125}

# 白名单：只允许这些（只读）命令。其余一律拒绝发送。
READ_COMMANDS = {
    (0x02, 0x03, 0x00),  # 板载配置列表
    (0x02, 0x03, 0x01),  # 当前板载配置
    (0x02, 0x03, 0x03),  # 配置名称（后跟配置号）
    (0x02, 0x05, 0x00),  # 支持的回报率
    (0x02, 0x05, 0x01),  # 当前回报率
}

# 写命令白名单：只有切换板载配置。恢复出厂 / 保存参数 / 校准 / 固件升级一律不在此列。
WRITE_COMMANDS = {
    (0x02, 0x03, 0x02),  # 切换到第 n 套板载配置（后跟 0~3）
}
PROFILE_COUNT = 4

DEVICE_LOCK = threading.RLock()


class BabaoError(Exception):
    pass


# ============================================================
#  协议（纯函数）
# ============================================================
def build_command(*data: int) -> bytes:
    head = tuple(data[:3])
    if head not in READ_COMMANDS and head not in WRITE_COMMANDS:
        raise BabaoError("不允许发送的命令 " + " ".join(f"{b:02X}" for b in data))
    takes_arg = head in ((0x02, 0x03, 0x03), (0x02, 0x03, 0x02))
    if takes_arg != (len(data) == 4):
        raise BabaoError("命令参数个数不对")
    if takes_arg and not 0 <= data[3] < PROFILE_COUNT:
        raise BabaoError(f"配置号超出范围：{data[3]}")
    return bytes(data) + bytes(REPORT_LEN - len(data))


def is_reply(r: bytes, cmd: bytes) -> bool:
    return len(r) >= 4 and r[:3] == cmd[:3]


def parse_name(r: bytes) -> str:
    raw = bytes(b for b in r[4:36] if b != 0)
    return raw.decode("utf-8", errors="replace")


def hexs(b: bytes, n: int = 40) -> str:
    s = " ".join(f"{x:02X}" for x in b[:n])
    return s + (" …" if len(b) > n else "")


# ============================================================
#  Windows 访问（复用 pulsar_x2cl 里的 SetupAPI 枚举和 overlapped 读写）
# ============================================================
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    import pulsar_x2cl as _px
    k32 = _px.k32
    k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_px.OVERLAPPED)]


def find_interface() -> dict:
    if sys.platform != "win32":
        raise BabaoError("仅支持 Windows")
    devs = [d for d in _px.list_hid(VID) if d["pid"] == PID and d["usage_page"] == USAGE_PAGE]
    if not devs:
        raise BabaoError("未找到八宝 60 HE（VID 1CA6 / PID 1B10 / UsagePage FFB0）")
    return devs[0]


class Babao60HE:
    def __init__(self, timeout_ms: int = 800, raw: bool = False) -> None:
        self.timeout = timeout_ms
        self.raw = raw
        self.h = None
        self._locked = False

    def open(self) -> "Babao60HE":
        DEVICE_LOCK.acquire()
        self._locked = True
        try:
            self.info = find_interface()
            self.in_len, self.out_len = self.info["in_len"], self.info["out_len"]
            self.h = k32.CreateFileW(self.info["path"], _px.GENERIC_RW, _px.SHARE_RW, None,
                                     _px.OPEN_EXISTING, _px.FILE_FLAG_OVERLAPPED, None)
            if self.h == _px.INVALID_HANDLE:
                self.h = None
                raise BabaoError(f"打开键盘失败（网页驱动开着的话先关掉）: "
                                 f"{ctypes.WinError(ctypes.get_last_error())}")
            self.ev_w = k32.CreateEventW(None, True, False, None)
            self.ev_r = k32.CreateEventW(None, True, False, None)
            return self
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.h:
            k32.CloseHandle(self.h)
            self.h = None
        for name in ("ev_w", "ev_r"):
            if getattr(self, name, None):
                k32.CloseHandle(getattr(self, name))
                setattr(self, name, None)
        if self._locked:
            self._locked = False
            DEVICE_LOCK.release()

    __enter__ = open

    def __exit__(self, *a) -> None:
        self.close()

    def _io(self, fn, buf, size, ev, timeout) -> int | None:
        ov = _px.OVERLAPPED(hEvent=ev)
        k32.ResetEvent(ev)
        n = wintypes.DWORD()
        if not fn(self.h, buf, size, None, ctypes.byref(ov)):
            if ctypes.get_last_error() != _px.ERROR_IO_PENDING:
                raise BabaoError(f"HID 读写失败: {ctypes.WinError(ctypes.get_last_error())}")
            if k32.WaitForSingleObject(ev, timeout) != _px.WAIT_OBJECT_0:
                k32.CancelIo(self.h)
                k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(n), True)
                return None
        k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(n), True)
        return n.value

    def query(self, *data: int) -> bytes:
        """发一条白名单内的命令，返回回复（去掉报告 ID 后的 64 字节）。"""
        cmd = build_command(*data)
        pkt = bytes([0]) + cmd                       # 报告 ID 0
        pkt += bytes(max(0, self.out_len - len(pkt)))
        buf = ctypes.create_string_buffer(pkt, len(pkt))
        if self.raw:
            print(f"  → {hexs(cmd, 8)}")
        if self._io(k32.WriteFile, buf, len(pkt), self.ev_w, 1000) is None:
            raise BabaoError("写入键盘超时")
        deadline = time.time() + self.timeout / 1000
        rbuf = ctypes.create_string_buffer(self.in_len)
        while time.time() < deadline:
            n = self._io(k32.ReadFile, rbuf, self.in_len, self.ev_r,
                         max(1, int((deadline - time.time()) * 1000)))
            if not n:
                break
            r = rbuf.raw[1:n]                        # 去掉报告 ID
            if self.raw:
                print(f"  ← {hexs(r)}")
            if is_reply(r, cmd):
                return r
        raise BabaoError("键盘没有回复 " + hexs(cmd, 4))

    # ---- 具体读取 ----
    def current_profile(self) -> int:
        return self.query(0x02, 0x03, 0x01)[3]

    def profile_name(self, n: int) -> str:
        return parse_name(self.query(0x02, 0x03, 0x03, n))

    def profile_list(self) -> bytes:
        return self.query(0x02, 0x03, 0x00)

    def polling_rate(self) -> int | None:
        return RATES.get(self.query(0x02, 0x05, 0x01)[3])

    def supported_rates(self) -> list[int]:
        r = self.query(0x02, 0x05, 0x00)
        return [RATES.get(b, b) for b in r[4:4 + r[3]]]

    def set_profile(self, n: int) -> bool:
        """切换到第 n 套配置（0~3）。已经是它就不写，返回 False；切换并读回确认后返回 True。"""
        if not 0 <= n < PROFILE_COUNT:
            raise BabaoError(f"配置号超出范围：{n + 1}")
        if self.current_profile() == n:
            return False
        try:
            self.query(0x02, 0x03, 0x02, n)
        except BabaoError:
            pass  # 有的固件切换后不回显，以读回为准
        for _ in range(3):
            time.sleep(0.15)
            if self.current_profile() == n:
                return True
        raise BabaoError(f"已发送切换到配置 {n + 1}，但读回的配置没有变化")


def read_profiles() -> dict:
    """{"current": 0~3, "names": [4 个名称]}，名称读不到时为空字符串。"""
    with Babao60HE() as kb:
        cur = kb.current_profile()
        names = []
        for n in range(PROFILE_COUNT):
            try:
                names.append(kb.profile_name(n))
            except BabaoError:
                names.append("")
        rate = None
        try:
            rate = kb.polling_rate()
        except BabaoError:
            pass
        return {"current": cur, "names": names, "polling_rate": rate}


def current_profile() -> int:
    """当前配置（0 起），只发一条读命令。"""
    with Babao60HE() as kb:
        return kb.current_profile()


def set_profile(n: int) -> bool:
    with Babao60HE() as kb:
        return kb.set_profile(n)


def read_status(raw: bool = False) -> dict:
    with Babao60HE(raw=raw) as kb:
        out: dict = {"path": kb.info["path"]}
        for key, fn in [("profile", kb.current_profile), ("polling_rate", kb.polling_rate),
                        ("supported_rates", kb.supported_rates)]:
            try:
                out[key] = fn()
            except BabaoError as e:
                out[key] = f"读取失败：{e}"
        names = {}
        for n in range(4):
            try:
                names[n] = kb.profile_name(n)
            except BabaoError as e:
                names[n] = f"读取失败：{e}"
        out["profile_names"] = names
        try:
            out["profile_list_raw"] = hexs(kb.profile_list(), 16)
        except BabaoError as e:
            out["profile_list_raw"] = f"读取失败：{e}"
        return out


if __name__ == "__main__":
    raw = "--raw" in sys.argv
    if "--switch" in sys.argv:
        try:
            n = int(sys.argv[sys.argv.index("--switch") + 1])
            with Babao60HE(raw=raw) as kb:
                before = kb.current_profile()
                changed = kb.set_profile(n - 1)
                print(f"配置 {before + 1} → {kb.current_profile() + 1}" if changed else f"已经是配置 {n}，没有写入")
        except (BabaoError, IndexError, ValueError) as e:
            sys.exit(f"错误: {e}")
        sys.exit(0)
    try:
        st = read_status(raw)
    except BabaoError as e:
        sys.exit(f"错误: {e}")
    print()
    print(f"接口              {st['path']}")
    p = st["profile"]
    print(f"当前板载配置      {p + 1 if isinstance(p, int) else p}"
          + (f"（{st['profile_names'].get(p, '')}）" if isinstance(p, int) else ""))
    for n, name in st["profile_names"].items():
        print(f"  配置 {n + 1} 名称      {name or '（空）'}")
    print(f"当前回报率        {st['polling_rate']}" + (" Hz" if isinstance(st['polling_rate'], int) else ""))
    print(f"支持的回报率      {st['supported_rates']}")
    print(f"配置列表原始回复  {st['profile_list_raw']}")
