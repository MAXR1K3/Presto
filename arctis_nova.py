"""
赛睿 SteelSeries Arctis Nova Pro Wireless 基座：读取状态（电量 / 备用电池 / 降噪模式），设置降噪模式。

协议来源（开源逆向，非官方）：
  - Teknesyum/HeadsetBatteryTray（原名 ArctisPil，Windows）
  - LDCanetti/arctis-omni-linux（在 Xbox 版基座 12E5 上实测过降噪 / 通透）
  - Sapd/HeadsetControl、dvalfrid/rigstats（电量）

要点：
  - 基座 VID 0x1038，PID 0x12E0（PC 版）/ 0x12E5、0x225D（Xbox 版）
  - 接口 4，UsagePage 0xFFC0 的集合发命令（报告 ID 0x06，WriteFile），回复也从这里读
  - 06 B0：查询状态；06 BD m：设置降噪（0 关 / 1 通透 / 2 降噪），无应答，用 06 B0 读回确认
  - 只允许发送上面两条命令；绝不发送 06 FD（恢复出厂）、06 09（写入基座存储）等
"""
from __future__ import annotations

import sys
import threading
import time

VID = 0x1038
PIDS = {0x12E0: "Arctis Nova Pro Wireless", 0x12E5: "Arctis Nova Pro Wireless（Xbox）",
        0x225D: "Arctis Nova Pro Wireless（Xbox）"}
CMD_STATUS = 0xB0
CMD_NOISE = 0xBD
ALLOWED_CMDS = {CMD_STATUS, CMD_NOISE}  # 白名单：其他命令一律不发

NOISE_MODES = {0: "off", 1: "transparency", 2: "anc"}
NOISE_VALUES = {v: k for k, v in NOISE_MODES.items()}
NOISE_NAMES = {"off": "关闭", "transparency": "通透", "anc": "主动降噪"}

DEVICE_LOCK = threading.RLock()


class ArctisError(Exception):
    pass


# ============================================================
#  协议（纯函数，跨平台可测试）
# ============================================================
def build_command(cmd: int, *args: int, length: int = 64) -> bytes:
    if cmd not in ALLOWED_CMDS:
        raise ArctisError(f"不允许发送的命令 0x{cmd:02X}")
    data = bytes([0x06, cmd, *args])
    return data + bytes(max(0, length - len(data)))


def _pct(raw: int) -> int | None:
    return raw * 100 // 8 if 0 <= raw <= 8 else None  # 0-8 档，>8（如启动中的 0xFF）= 未知


def parse_status(b: bytes) -> dict | None:
    if len(b) < 16 or b[0] != 0x06 or b[1] != CMD_STATUS:
        return None
    connected = b[14] == 0x08 and b[15] != 0x01
    return {
        "connected": connected,
        "battery": _pct(b[6]) if connected else None,
        "battery_raw": b[6],
        "spare_battery": _pct(b[7]),          # 基座充电仓里的备用电池
        "charging": b[15] == 0x02,
        "transparency_level": b[8],
        "mic_muted": b[9] != 0,
        "noise_mode": NOISE_MODES.get(b[10]),
        "state_byte": b[15],
    }


# ============================================================
#  Windows 访问
# ============================================================
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    import pulsar_x2cl as _px  # 复用 SetupAPI 枚举与 overlapped 结构
    k32 = _px.k32
    k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_px.OVERLAPPED)]


def find_base() -> dict:
    if sys.platform != "win32":
        raise ArctisError("仅支持 Windows")
    devs = [d for d in _px.list_hid(VID) if d["pid"] in PIDS and "&mi_04" in d["path"].lower()]
    cmd = [d for d in devs if d["usage_page"] == 0xFFC0 and d["out_len"] > 0]
    if not cmd:
        raise ArctisError("未找到 Arctis Nova Pro Wireless 基座")
    c = cmd[0]
    rd = c if c["in_len"] > 0 else next((d for d in devs if d["usage_page"] == 0xFF00 and d["in_len"] > 0), None)
    if rd is None:
        raise ArctisError("基座接口不完整（找不到可读的集合）")
    return {"cmd": c, "read": rd, "pid": c["pid"]}


class ArctisNovaPro:
    def __init__(self, timeout_ms: int = 1500) -> None:
        self.timeout = timeout_ms
        self.h_cmd = self.h_read = None
        self._locked = False

    def open(self) -> "ArctisNovaPro":
        DEVICE_LOCK.acquire()
        self._locked = True
        try:
            info = find_base()
            self.pid = info["pid"]
            self.out_len = info["cmd"]["out_len"]
            self.in_len = info["read"]["in_len"]
            self.h_cmd = self._open(info["cmd"]["path"])
            self.h_read = self.h_cmd if info["read"] is info["cmd"] else self._open(info["read"]["path"])
            self.ev_w = k32.CreateEventW(None, True, False, None)
            self.ev_r = k32.CreateEventW(None, True, False, None)
            return self
        except BaseException:
            self.close()
            raise

    def _open(self, path: str):
        h = k32.CreateFileW(path, _px.GENERIC_RW, _px.SHARE_RW, None, _px.OPEN_EXISTING,
                            _px.FILE_FLAG_OVERLAPPED, None)
        if h == _px.INVALID_HANDLE:
            raise ArctisError(f"打开基座失败: {ctypes.WinError(ctypes.get_last_error())}")
        return h

    def close(self) -> None:
        for name in ("h_read", "h_cmd"):
            h = getattr(self, name, None)
            if h and (name == "h_cmd" or h != self.h_cmd):
                k32.CloseHandle(h)
        self.h_cmd = self.h_read = None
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

    def _io(self, fn, handle, buf, size, ev, timeout) -> int | None:
        ov = _px.OVERLAPPED(hEvent=ev)
        k32.ResetEvent(ev)
        n = wintypes.DWORD()
        if not fn(handle, buf, size, None, ctypes.byref(ov)):
            if ctypes.get_last_error() != _px.ERROR_IO_PENDING:
                raise ArctisError(f"HID 读写失败: {ctypes.WinError(ctypes.get_last_error())}")
            if k32.WaitForSingleObject(ev, timeout) != _px.WAIT_OBJECT_0:
                k32.CancelIo(handle)
                k32.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(n), True)
                return None
        k32.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(n), True)
        return n.value

    def _send(self, cmd: int, *args: int) -> None:
        pkt = build_command(cmd, *args, length=self.out_len)
        buf = ctypes.create_string_buffer(pkt, len(pkt))
        if self._io(k32.WriteFile, self.h_cmd, buf, len(pkt), self.ev_w, 1000) is None:
            raise ArctisError("写入基座超时")

    def status(self) -> dict:
        self._send(CMD_STATUS)
        deadline = time.time() + self.timeout / 1000
        buf = ctypes.create_string_buffer(self.in_len)
        while time.time() < deadline:  # 同一句柄上也会收到 SteelSeries GG 等的报告，按回显过滤
            n = self._io(k32.ReadFile, self.h_read, buf, self.in_len, self.ev_r,
                         max(1, int((deadline - time.time()) * 1000)))
            if not n:
                break
            st = parse_status(buf.raw[:n])
            if st is not None:
                st["pid"] = self.pid
                st["model"] = PIDS.get(self.pid, "Arctis Nova Pro Wireless")
                return st
        raise ArctisError("基座未响应状态查询")

    def set_noise_mode(self, mode: str) -> None:
        if mode not in NOISE_VALUES:
            raise ArctisError(f"未知降噪模式 {mode}")
        st = self.status()
        if not st["connected"]:
            raise ArctisError("耳机未连接（关机或不在基座范围内）")
        if st["noise_mode"] == mode:
            return
        self._send(CMD_NOISE, NOISE_VALUES[mode])
        for _ in range(3):  # 没有应答，读回确认
            time.sleep(0.25)
            if self.status()["noise_mode"] == mode:
                return
        raise ArctisError("已发送降噪设置，但读回的模式没有变化（可能此基座不支持该命令）")


def read_status() -> dict:
    with ArctisNovaPro() as h:
        return h.status()


def set_noise_mode(mode: str) -> None:
    with ArctisNovaPro() as h:
        h.set_noise_mode(mode)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Arctis Nova Pro Wireless 工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    s = sub.add_parser("noise")
    s.add_argument("mode", choices=list(NOISE_VALUES))
    a = ap.parse_args()
    try:
        if a.cmd == "status":
            for k, v in read_status().items():
                print(f"{k:20s} {v}")
        else:
            set_noise_mode(a.mode)
            print(f"降噪模式已设为 {NOISE_NAMES[a.mode]}（已读回确认）")
    except ArctisError as e:
        sys.exit(f"错误: {e}")
