"""
Pulsar X2 CrazyLight 轮询率读写（Windows，纯 ctypes，无第三方依赖）。

协议来源（开源逆向，非官方）：
  - marcmy/RazerAutoPollingRate  src/lib/mouseBackends/pulsarCrazyLight*.js (ISC)
  - packerlschupfer/pulsar-mouse-linux  drivers/nordic.py (MIT)

要点：
  - 仅支持 8K 无线接收器 VID 0x3710 / PID 0x5406；有线 (0x3414 / 0x3524) 只读不写
  - 厂商 HID 集合：UsagePage 0xFF02，输入/输出报告均为 17 字节，报告 ID 0x08
  - 写入必须用 HidD_SetOutputReport（接口上没有 OUT 端点，WriteFile 会失败）
  - 轮询率在内存地址 0x0000，写 [值, (0x55-值)&0xFF]，无需额外保存命令，写后读回校验
  - DPI（2026-12-01 加，来源 pulsar-mouse-linux docs/protocol-x2-crazylight.md，作者真机双向验证过）：
    0x0004 = 当前 DPI 档（从 0 数，[值, 0x55-值]）；0x000C + 档×4 = 档位记录 [X 低, Y 低, 高, 0x55-三者和]；
    编码见 encode_dpi（三段：10 步进到 10240、50 步进到 25600、100 步进到 32000）。Presto 只改**当前档**的数值
    （不改档数、不切档、不碰颜色 0x002C），写后读回；同样没有保存命令。**不发 0x09（恢复出厂）**
    2026-12-01 真机验证（用户的 Pulsar，第 2 档 800）：800 → 1600 → 800，读回一致，约 16 ms

命令行：
    python pulsar_x2cl.py info          # 列出检测到的设备
    python pulsar_x2cl.py get           # 读取当前轮询率
    python pulsar_x2cl.py set 4000      # 设置轮询率
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading

VID = 0x3710
PID_DONGLE_8K = 0x5406
PID_WIRED = (0x3414, 0x3524)
VENDOR_USAGE_PAGE = 0xFF02
REPORT_LEN = 17
REPORT_ID = 0x08

CMD_IDENTITY = 0x01      # 握手 / 识别（带 4 字节随机挑战）
CMD_STATUS = 0x03        # 无线端是否在线
CMD_BATTERY = 0x04       # 电量：[6]=百分比 [7]=充电中 [8..9]=电压 mV（大端）
CMD_FIRMWARE = 0x12      # 固件版本：[6].[7]（压缩 BCD）
CMD_DONGLE_FW = 0x1D     # 接收器固件版本（PulsarBattery 使用，只读）
CMD_MEM_SET = 0x07
CMD_MEM_GET = 0x08
ADDR_POLLING = 0x0000
ADDR_DPI_ACTIVE = 0x0004
ADDR_DPI_STAGES = 0x000C
DPI_STAGES = 6
DPI_MIN, DPI_MAX = 10, 32000
_DPI_MODES = ((0, 1, 1, 10240), (2, 5, 201, 25600), (3, 10, 201, 32000))  # (模式, 步进×10, 起点, 本段最高)

MODEL_CID = 0x57
MODEL_BY_MID = {1: "X2 CrazyLight", 2: "X2 CrazyLight", 3: "X2 CrazyLight", 4: "X2 CrazyLight",
                5: "X2 CrazyLight", 6: "X2 CrazyLight", 9: "X2 CrazyLight", 10: "X2 CrazyLight",
                27: "X2 CrazyLight Medium", 29: "X2H CrazyLight Medium",
                85: "X2 CrazyLight Pokémon Pikachu (Mini)", 96: "X2 CrazyLight PRX Pacific Gold (Mini)",
                109: "X2 CrazyLight Medium Forest"}
CONNECTION = {0x00: ("无线", 1000), 0x01: ("无线", 4000), 0x02: ("有线", 1000), 0x03: ("有线", 8000),
              0x04: ("无线", 2000), 0x05: ("无线", 8000)}

# 同一时间只允许一个线程和鼠标通信（监控线程改轮询率 / 界面读电量），否则会读到对方的回复
DEVICE_LOCK = threading.RLock()

HZ_TO_VAL = {125: 0x08, 250: 0x04, 500: 0x02, 1000: 0x01,
             2000: 0x10, 4000: 0x20, 8000: 0x40}
VAL_TO_HZ = {v: k for k, v in HZ_TO_VAL.items()}


class PulsarError(Exception):
    pass


class PulsarOffline(PulsarError):
    """接收器在，但鼠标休眠 / 关机 / 不在范围内。"""


# ============================================================
#  协议（纯函数，跨平台可测试）
# ============================================================
def checksum(report: bytes | bytearray) -> int:
    return (0x55 - sum(report[:16])) & 0xFF


def build_packet(cmd: int, addr: int = 0, data: bytes = b"", length: int | None = None) -> bytes:
    if len(data) > 10:
        raise ValueError("单包最多 10 字节数据")
    p = bytearray(REPORT_LEN)
    p[0], p[1] = REPORT_ID, cmd
    p[3], p[4] = (addr >> 8) & 0xFF, addr & 0xFF
    p[5] = len(data) if length is None else length
    p[6:6 + len(data)] = data
    p[16] = checksum(p)
    return bytes(p)


def build_set_polling(hz: int) -> bytes:
    if hz not in HZ_TO_VAL:
        raise ValueError(f"不支持的轮询率 {hz}，可选: {sorted(HZ_TO_VAL)}")
    v = HZ_TO_VAL[hz]
    return build_packet(CMD_MEM_SET, ADDR_POLLING, bytes([v, (0x55 - v) & 0xFF]))


def build_get_polling() -> bytes:
    return build_packet(CMD_MEM_GET, ADDR_POLLING, length=1)


def _rot2(n: int) -> int:
    return ((n << 2) | (n >> 2)) & 0x0F


def snap_dpi(dpi: int) -> int:
    """取设备能设的最接近值（10 / 50 / 100 步进，按段）。"""
    dpi = max(DPI_MIN, min(DPI_MAX, int(dpi)))
    for _mode, mult, _base, top in _DPI_MODES:
        if dpi <= top:
            step = 10 * mult
            return max(step * 1, round(dpi / step) * step)
    return DPI_MAX


def encode_dpi(dpi: int) -> bytes:
    """DPI → 档位记录前 3 字节 [X 低, Y 低, 高]（X = Y）。"""
    dpi = snap_dpi(dpi)
    for mode, mult, base, top in _DPI_MODES:
        if dpi <= top:
            index = round(dpi / (10 * mult)) - base
            if 0 <= index <= 1023:
                page, low = divmod(index, 256)
                nib = _rot2((mode << 2) | page)
                return bytes([low, low, (nib << 4) | nib])
    raise ValueError(f"DPI {dpi} 超出范围")


def decode_dpi(raw: bytes) -> int:
    high = _rot2(raw[2] & 0x0F)
    mode, page = high >> 2, high & 3
    for m, mult, base, _top in _DPI_MODES:
        if m == mode:
            return (raw[0] + base + 256 * page) * 10 * mult
    raise ValueError(f"未知 DPI 编码 {raw.hex(' ')}")


def stage_record(dpi: int) -> bytes:
    r = encode_dpi(dpi)
    return r + bytes([(0x55 - sum(r)) & 0xFF])


def build_mem_get(addr: int, n: int) -> bytes:
    return build_packet(CMD_MEM_GET, addr, length=n)


def build_simple(cmd: int) -> bytes:
    return build_packet(cmd)


def build_identity(challenge: bytes) -> bytes:
    return build_packet(CMD_IDENTITY, 0, challenge + bytes(4), length=8)


def decode_identity(r: bytes, challenge: bytes) -> dict | None:
    dec = [(r[6 + i] - challenge[i] * (i + 1) - challenge[(i + 1) % 4]) & 0xFF for i in range(4)]
    if (dec[0], dec[1]) != (r[10], r[11]):  # 与明文副本对不上：不可信
        return None
    return {"cid": dec[0], "mid": dec[1], "connection": r[12], "dongle_type": r[13]}


def parse_battery(r: bytes) -> dict | None:
    pct, charging = r[6], r[7] != 0
    mv = (r[8] << 8) | r[9]
    if pct > 100 or (pct == 0 and not charging):  # 0% 且未充电 = 鼠标休眠 / 不在范围内
        return None
    return {"percent": pct, "charging": charging, "mv": mv if 2500 <= mv <= 4500 else None}


def parse_mouse_uid(r: bytes) -> str | None:
    """状态回复 [7..9] → 鼠标 ID（全 0 视为没有）。"""
    b = bytes(r[7:10])
    return b.hex() if len(b) == 3 and any(b) else None


def valid_reply(r: bytes, cmd: int) -> bool:
    return len(r) >= REPORT_LEN and r[0] == REPORT_ID and r[1] == cmd and r[16] == checksum(r)


# ============================================================
#  Windows HID 访问
# ============================================================
if sys.platform == "win32":
    from ctypes import wintypes

    hid = ctypes.WinDLL("hid", use_last_error=True)
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", GUID),
                    ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_size_t)]

    class HIDD_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Size", wintypes.ULONG), ("VendorID", wintypes.USHORT),
                    ("ProductID", wintypes.USHORT), ("VersionNumber", wintypes.USHORT)]

    class HIDP_CAPS(ctypes.Structure):
        _fields_ = [("Usage", wintypes.USHORT), ("UsagePage", wintypes.USHORT),
                    ("InputReportByteLength", wintypes.USHORT),
                    ("OutputReportByteLength", wintypes.USHORT),
                    ("FeatureReportByteLength", wintypes.USHORT),
                    ("Reserved", wintypes.USHORT * 17),
                    ("_counts", wintypes.USHORT * 10)]

    class OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                    ("hEvent", wintypes.HANDLE)]

    INVALID_HANDLE = wintypes.HANDLE(-1).value
    GENERIC_RW = 0x80000000 | 0x40000000
    SHARE_RW = 0x1 | 0x2
    OPEN_EXISTING = 3
    FILE_FLAG_OVERLAPPED = 0x40000000
    ERROR_IO_PENDING = 997
    WAIT_OBJECT_0 = 0

    hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
    hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
    hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
    hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
    hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    hid.HidP_GetCaps.restype = ctypes.c_long
    hid.HidD_SetOutputReport.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
    hid.HidD_GetSerialNumberString.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
    hid.HidD_GetSerialNumberString.restype = wintypes.BOOLEAN
    hid.HidD_SetOutputReport.restype = wintypes.BOOLEAN

    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR,
                                              wintypes.HWND, wintypes.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                                     ctypes.POINTER(GUID), wintypes.DWORD,
                                                     ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]

    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateEventW.restype = wintypes.HANDLE
    k32.ResetEvent.argtypes = [wintypes.HANDLE]
    k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                             ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED)]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED),
                                        ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    k32.CancelIo.argtypes = [wintypes.HANDLE]

    def _hid_paths() -> list[str]:
        guid = GUID()
        hid.HidD_GetHidGuid(ctypes.byref(guid))
        info = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x02 | 0x10)
        if info == INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        paths = []
        try:
            i = 0
            while True:
                ifd = SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(SP_DEVICE_INTERFACE_DATA))
                if not setupapi.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(guid), i,
                                                            ctypes.byref(ifd)):
                    break
                i += 1
                need = wintypes.DWORD()
                setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(ifd), None, 0,
                                                          ctypes.byref(need), None)
                buf = ctypes.create_string_buffer(need.value)
                # SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize: x64 = 8, x86 = 6
                ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                if setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(ifd), buf, need,
                                                             None, None):
                    paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(info)
        return paths

    def _probe(path: str, vid: int = VID):
        """返回 (vid, pid, caps) ；打不开返回 None。用 0 访问权限，鼠标/键盘集合也能查询。"""
        h = k32.CreateFileW(path, 0, SHARE_RW, None, OPEN_EXISTING, 0, None)
        if h == INVALID_HANDLE:
            return None
        try:
            attr = HIDD_ATTRIBUTES(Size=ctypes.sizeof(HIDD_ATTRIBUTES))
            if not hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                return None
            if attr.VendorID != vid:
                return attr.VendorID, attr.ProductID, None
            pre = ctypes.c_void_p()
            if not hid.HidD_GetPreparsedData(h, ctypes.byref(pre)):
                return attr.VendorID, attr.ProductID, None
            caps = HIDP_CAPS()
            hid.HidP_GetCaps(pre, ctypes.byref(caps))
            hid.HidD_FreePreparsedData(pre)
            return attr.VendorID, attr.ProductID, caps
        finally:
            k32.CloseHandle(h)


def list_hid(vid: int) -> list[dict]:
    """列出指定厂商的所有 HID 集合（含 caps）。其他设备模块（如赛睿耳机）也用它。"""
    if sys.platform != "win32":
        raise PulsarError("仅支持 Windows")
    out = []
    for p in _hid_paths():
        r = _probe(p, vid)
        if r and r[0] == vid and r[2] is not None:
            c = r[2]
            out.append({"path": p, "pid": r[1], "usage_page": c.UsagePage, "usage": c.Usage,
                        "in_len": c.InputReportByteLength, "out_len": c.OutputReportByteLength})
    return out


def _serial(path: str) -> str:
    if sys.platform != "win32":
        return ""
    h = k32.CreateFileW(path, 0, SHARE_RW, None, OPEN_EXISTING, 0, None)
    if h == INVALID_HANDLE:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(128)
        if hid.HidD_GetSerialNumberString(h, buf, ctypes.sizeof(buf)):
            return buf.value.strip()
        return ""
    finally:
        k32.CloseHandle(h)


def device_key(d: dict) -> str:
    """区分多只鼠标：优先用接收器序列号；没有序列号时用设备实例路径（与 USB 口绑定）。"""
    import hashlib
    serial = d.get("serial", "")
    if serial and serial.strip("0") and len(serial) >= 4:
        return f"{d['pid']:04x}-{serial}".lower()
    # 路径形如 \\?\hid#vid_3710&pid_5406&mi_01&col05#8&2f1e3c4&0&0004#{guid}，去掉集合号再取哈希
    path = d["path"].lower()
    path = "&".join(x for x in path.split("&") if not x.startswith("col"))
    return f"{d['pid']:04x}-p{hashlib.sha1(path.encode()).hexdigest()[:10]}"


def find_devices(allow_wired: bool = True) -> list[dict]:
    """所有可用的 X2 CL：8K 接收器在前，有线在后。每项含 path / pid / serial / key。"""
    devs = list_devices()
    cands = [d for d in devs if d["usage_page"] == VENDOR_USAGE_PAGE
             and d["in_len"] >= REPORT_LEN and d["out_len"] >= REPORT_LEN
             and (d["pid"] == PID_DONGLE_8K or (allow_wired and d["pid"] in PID_WIRED))]
    cands.sort(key=lambda d: (d["pid"] != PID_DONGLE_8K, d["path"]))
    for d in cands:
        d["serial"] = _serial(d["path"])
        d["key"] = device_key(d)
    return cands


def list_devices() -> list[dict]:
    if sys.platform != "win32":
        raise PulsarError("仅支持 Windows")
    out = []
    for p in _hid_paths():
        r = _probe(p)
        if r and r[0] == VID and r[2] is not None:
            c = r[2]
            out.append({"path": p, "pid": r[1], "usage_page": c.UsagePage, "usage": c.Usage,
                        "in_len": c.InputReportByteLength, "out_len": c.OutputReportByteLength})
    return out


class PulsarX2CL:
    """with PulsarX2CL() as m: m.get_polling_rate(); m.set_polling_rate(4000)"""

    def __init__(self, read_timeout_ms: int = 2000, allow_wired: bool = False, device: dict | None = None) -> None:
        self.device = device  # 指定某一只（find_devices 的结果）；None = 第一只
        self.timeout = read_timeout_ms
        self.allow_wired = allow_wired  # 有线连接只用于读取信息（电量、固件），不改轮询率
        self.handle = None
        self.pid = None
        self._locked = False

    # ---- 打开 / 关闭 ----
    def open(self) -> "PulsarX2CL":
        DEVICE_LOCK.acquire()
        self._locked = True
        try:
            return self._open()
        except BaseException:
            self._release()
            raise

    def _release(self) -> None:
        if self._locked:
            self._locked = False
            DEVICE_LOCK.release()

    @property
    def wired(self) -> bool:
        return self.pid in PID_WIRED

    def _open(self) -> "PulsarX2CL":
        if self.device is not None:
            return self._open_path(self.device)
        devs = list_devices()
        # 按 caps 选集合：厂商页 0xFF02 且输入、输出报告都 >= 17 字节
        cands = [d for d in devs if d["usage_page"] == VENDOR_USAGE_PAGE
                 and d["in_len"] >= REPORT_LEN and d["out_len"] >= REPORT_LEN]
        dongle = [d for d in cands if d["pid"] == PID_DONGLE_8K]
        if not dongle and self.allow_wired:
            dongle = [d for d in cands if d["pid"] in PID_WIRED]
        if not dongle:
            if any(d["pid"] in PID_WIRED for d in devs):
                raise PulsarError("检测到 X2 CL 有线连接：有线模式下不修改轮询率（最高 1000Hz），请用 8K 接收器")
            raise PulsarError("未找到 Pulsar X2 CL 8K 接收器 (3710:5406)")
        return self._open_path(dongle[0])

    def _open_path(self, d: dict) -> "PulsarX2CL":
        h = k32.CreateFileW(d["path"], GENERIC_RW, SHARE_RW, None, OPEN_EXISTING,
                            FILE_FLAG_OVERLAPPED, None)
        if h == INVALID_HANDLE:
            raise PulsarError(f"打开设备失败: {ctypes.WinError(ctypes.get_last_error())}"
                              "（若 Pulsar 官方驱动正在运行，请先关闭它）")
        self.handle, self.pid = h, d["pid"]
        self._in_len = d["in_len"]
        self._event = k32.CreateEventW(None, True, False, None)
        return self

    def close(self) -> None:
        if self.handle:
            k32.CloseHandle(self.handle)
            k32.CloseHandle(self._event)
            self.handle = None
        self._release()

    __enter__ = open

    def __exit__(self, *a) -> None:
        self.close()

    # ---- 底层 IO ----
    def _send(self, pkt: bytes) -> None:
        buf = ctypes.create_string_buffer(pkt, len(pkt))
        if not hid.HidD_SetOutputReport(self.handle, buf, len(pkt)):
            raise PulsarError(f"HidD_SetOutputReport 失败: {ctypes.WinError(ctypes.get_last_error())}")

    def _read(self) -> bytes | None:
        buf = ctypes.create_string_buffer(self._in_len)
        ov = OVERLAPPED(hEvent=self._event)
        k32.ResetEvent(self._event)
        n = wintypes.DWORD()
        if not k32.ReadFile(self.handle, buf, self._in_len, None, ctypes.byref(ov)):
            if ctypes.get_last_error() != ERROR_IO_PENDING:
                raise PulsarError(f"ReadFile 失败: {ctypes.WinError(ctypes.get_last_error())}")
            if k32.WaitForSingleObject(self._event, self.timeout) != WAIT_OBJECT_0:
                k32.CancelIo(self.handle)
                k32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(n), True)
                return None
        k32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(n), True)
        return buf.raw[:n.value]

    def _command(self, pkt: bytes) -> bytes:
        self._send(pkt)
        cmd = pkt[1]
        for _ in range(5):  # 跳过鼠标主动上报的事件包 (0x0A) 等无关报告
            r = self._read()
            if r is None:
                break
            if not valid_reply(r, cmd):
                continue
            if cmd == CMD_MEM_GET and (r[3], r[4], r[5]) != (pkt[3], pkt[4], pkt[5]):
                continue
            return r
        raise PulsarError(f"设备未响应命令 0x{cmd:02X}（鼠标是否在休眠？动一下鼠标再试）")

    # ---- 公开接口 ----
    def get_polling_rate(self) -> int:
        r = self._command(build_get_polling())
        if r[6] not in VAL_TO_HZ:
            raise PulsarError(f"未知轮询率编码 0x{r[6]:02X}")
        return VAL_TO_HZ[r[6]]

    def is_online(self) -> bool:
        """无线端（鼠标）是否在线；有线连接总是在线。"""
        if self.wired:
            return True
        r = self._command(build_simple(CMD_STATUS))
        return r[6] == 0x01

    def get_status(self) -> tuple[bool, str | None]:
        """(是否在线, 鼠标 ID)。

        状态回复的第 7~9 字节是鼠标本身的固定编号：同一只鼠标用自己的接收器、别的接收器、
        数据线时都相同（用户实测确认）。接收器 / 数据线报告的 USB 序列号在不同设备上是相同的，不能用来区分。"""
        r = self._command(build_simple(CMD_STATUS))
        online = True if self.wired else r[6] == 0x01
        uid = parse_mouse_uid(r) if online else None
        return online, uid

    def get_battery(self) -> dict | None:
        """{percent, charging, mv}；鼠标休眠 / 不在范围内返回 None。"""
        return parse_battery(self._command(build_simple(CMD_BATTERY)))

    def get_firmware(self) -> str:
        r = self._command(build_simple(CMD_FIRMWARE))
        return f"{r[6]:x}.{r[7]:02x}"

    def get_dongle_firmware(self) -> str:
        r = self._command(build_simple(CMD_DONGLE_FW))
        return f"{r[6]:x}.{r[7]:02x}"

    def raw_reply(self, cmd: int) -> str:
        """诊断用：只读命令的原始回复（十六进制）。"""
        return self._command(build_simple(cmd)).hex(" ")

    def get_identity(self) -> dict | None:
        ch = os.urandom(4)
        return decode_identity(self._command(build_identity(ch)), ch)

    def info(self) -> dict:
        """一次读取所有信息；单项失败不影响其他项。全部只读。"""
        out: dict = {"pid": self.pid, "wired": self.wired, "model": "X2 CrazyLight",
                     "model_guess": False, "online": None, "battery": None, "firmware": None,
                     "polling_rate": None, "connection": "有线" if self.wired else "8K 无线接收器"}
        try:
            out["online"], out["uid"] = self.get_status()
        except PulsarError:
            out["online"] = True if self.wired else False
            out["uid"] = None
        if not out["online"]:
            return out
        for key, fn in (("battery", self.get_battery), ("firmware", self.get_firmware),
                        ("polling_rate", self.get_polling_rate), ("dpi", lambda: self.get_dpi()[1])):
            try:
                out[key] = fn()
            except PulsarError:
                pass
        try:
            ident = self.get_identity()
            if ident and ident["cid"] == MODEL_CID and ident["mid"] in MODEL_BY_MID:
                out["model"] = MODEL_BY_MID[ident["mid"]]
                out["model_guess"] = ident["mid"] != 1
            if ident and ident["connection"] in CONNECTION:
                kind, hz = CONNECTION[ident["connection"]]
                out["connection"] = f"{kind}（{'8K 接收器' if kind == '无线' else 'USB'}，最高 {hz} Hz）"
            out["identity"] = ident
        except PulsarError:
            pass
        return out

    def _mem(self, addr: int, n: int) -> bytes:
        return bytes(self._command(build_mem_get(addr, n))[6:6 + n])

    def get_dpi(self) -> tuple[int, int]:
        """(当前档 从 0 数, 当前档的 DPI)。只读。"""
        a = self._mem(ADDR_DPI_ACTIVE, 2)
        if (a[0] + a[1]) & 0xFF != 0x55 or a[0] >= DPI_STAGES:
            raise PulsarError(f"当前 DPI 档读数不对：{a.hex(' ')}")
        rec = self._mem(ADDR_DPI_STAGES + a[0] * 4, 4)
        if (sum(rec[:3]) + rec[3]) & 0xFF != 0x55:
            raise PulsarError(f"DPI 档位记录校验不对：{rec.hex(' ')}")
        return a[0], decode_dpi(rec)

    def set_dpi(self, dpi: int, stage: int | None = None) -> tuple[int, int]:
        """把**当前档**改成 dpi（取最接近的可设值）。返回 (原来, 现在)；相同不写；写后读回。"""
        if self.wired:
            raise PulsarError("有线连接下不修改 DPI，请用 8K 接收器")
        active, cur = self.get_dpi()
        if stage is not None and stage != active:  # 恢复原值：写回当初改的那一档
            cur = decode_dpi(self._mem(ADDR_DPI_STAGES + stage * 4, 4))
        stage = active if stage is None else stage
        want = snap_dpi(dpi)
        if cur == want:
            return cur, want
        self._command(build_packet(CMD_MEM_SET, ADDR_DPI_STAGES + stage * 4, stage_record(want)))
        got = decode_dpi(self._mem(ADDR_DPI_STAGES + stage * 4, 4))
        if got != want:
            raise PulsarError(f"写入后读回 {got} DPI，与目标 {want} 不符")
        return cur, want

    def set_polling_rate(self, hz: int) -> None:
        if self.wired:
            raise PulsarError("有线连接下不修改轮询率，请用 8K 接收器")
        self._command(build_set_polling(hz))
        now = self.get_polling_rate()
        if now != hz:
            raise PulsarError(f"写入后读回 {now}Hz，与目标 {hz}Hz 不符")


def read_info() -> dict:
    """便捷函数：读取第一只鼠标的信息。"""
    infos = read_all_info()
    return infos[0]


def read_all_info() -> list[dict]:
    """读取所有已连接 X2 CL 的信息（每只一项，含 key / serial）。"""
    devs = find_devices(allow_wired=True)
    if not devs:
        raise PulsarError("未找到 Pulsar X2 CL（8K 接收器或有线）")
    out = []
    for d in devs:
        try:
            with PulsarX2CL(allow_wired=True, device=d) as m:
                info = m.info()
        except PulsarError as e:
            info = {"error": str(e), "pid": d["pid"], "wired": d["pid"] in PID_WIRED}
        info["key"], info["serial"] = d["key"], d["serial"]
        out.append(info)
    return out


def diagnostics() -> list[dict]:
    """设备诊断（全部只读）：用来找出能区分两个接收器的字段。"""
    out = []
    for d in find_devices(allow_wired=True):
        row = {"pid": f"{d['pid']:04X}", "serial": repr(d["serial"]), "key": d["key"],
               "path": d["path"]}
        try:
            with PulsarX2CL(allow_wired=True, device=d) as m:
                row["online"], row["mouse_uid"] = m.get_status()
                for name, fn in (("firmware", m.get_firmware), ("dongle_firmware", m.get_dongle_firmware),
                                 ("identity", m.get_identity),
                                 ("raw_status", lambda: m.raw_reply(CMD_STATUS)),
                                 ("raw_dongle_fw", lambda: m.raw_reply(CMD_DONGLE_FW))):
                    try:
                        row[name] = fn()
                    except PulsarError as e:
                        row[name] = f"(读取失败: {e})"
        except PulsarError as e:
            row["error"] = str(e)
        out.append(row)
    return out


def set_polling_rate(hz: int) -> tuple[int, int]:
    """把所有在线的 X2 CL（8K 接收器）设为 hz。返回 (已设置数, 休眠跳过数)。

    全部休眠 → PulsarOffline；有在线的但全部失败 → PulsarError。
    """
    devs = find_devices(allow_wired=False)
    if not devs:
        if any(d["pid"] in PID_WIRED for d in list_devices()):
            raise PulsarError("检测到 X2 CL 有线连接：有线模式下不修改轮询率（最高 1000Hz），请用 8K 接收器")
        raise PulsarError("未找到 Pulsar X2 CL 8K 接收器 (3710:5406)")
    done, offline, errors = 0, 0, []
    for d in devs:
        try:
            with PulsarX2CL(device=d) as m:
                if not m.is_online():
                    offline += 1
                    continue
                if m.get_polling_rate() != hz:
                    m.set_polling_rate(hz)
                done += 1
        except PulsarError as e:
            errors.append(str(e))
    if done:
        return done, offline
    if errors:
        raise PulsarError("；".join(errors))
    raise PulsarOffline("鼠标休眠或未开机（动一下鼠标会在稍后自动补上）")


def set_dpi_all(dpi: "int | dict") -> list[dict]:
    """所有在线的 X2 CL（8K 接收器）当前档改成 dpi；dpi 是 {key: (档, 值)} 时只写这些（恢复原值用）。
    每只一项 {key, stage, old, new} / {key, offline} / {key, error}。没有接收器返回 []。"""
    out = []
    for d in find_devices(allow_wired=False):
        if isinstance(dpi, dict) and d["key"] not in dpi:
            continue
        stage, value = dpi[d["key"]] if isinstance(dpi, dict) else (None, dpi)
        try:
            with PulsarX2CL(device=d) as m:
                if not m.is_online():
                    out.append({"key": d["key"], "offline": True})
                    continue
                if stage is None:
                    stage = m.get_dpi()[0]
                old, new = m.set_dpi(value, stage)
                out.append({"key": d["key"], "stage": stage, "old": old, "new": new})
        except PulsarError as e:
            out.append({"key": d["key"], "error": str(e)})
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Pulsar X2 CrazyLight 轮询率工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    sub.add_parser("get")
    sub.add_parser("status")
    s = sub.add_parser("set")
    s.add_argument("hz", type=int, choices=sorted(HZ_TO_VAL))
    a = ap.parse_args()
    try:
        if a.cmd == "info":
            for d in list_devices():
                print(f"PID {d['pid']:04X}  page {d['usage_page']:04X}/{d['usage']:04X}  "
                      f"in {d['in_len']} out {d['out_len']}  {d['path']}")
        elif a.cmd == "status":
            for info in read_all_info():
                print("-" * 40)
                for k, v in info.items():
                    print(f"{k:14s} {v}")
        elif a.cmd == "get":
            with PulsarX2CL() as m:
                print(f"{m.get_polling_rate()} Hz")
        else:
            with PulsarX2CL() as m:
                m.set_polling_rate(a.hz)
                print(f"已设置为 {a.hz} Hz（已读回确认）")
    except PulsarError as e:
        sys.exit(f"错误: {e}")
