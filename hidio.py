"""
通用 Windows HID 访问（纯 ctypes）：列出所有 HID 集合、打开设备、收发输出 / 输入 / 特性报告。

给新接入的品牌驱动用（罗技、雷蛇……）。已经真机验证过的老模块（pulsar_x2cl / babao60he / rakka60atlas /
arctis_nova）仍用它们自己的那套，暂时不迁过来，避免改动已验证的代码。

列设备时用 0 访问权限打开，只查属性，不会和设备通信；鼠标 / 键盘这类系统独占的集合也能查到。
"""
from __future__ import annotations

import ctypes
import hashlib
import sys
import threading

IS_WINDOWS = sys.platform == "win32"

# 新驱动共用一把锁：同一时间只让一个线程和设备通信（监控线程 / 界面读状态），否则会读到对方的回复
DEVICE_LOCK = threading.RLock()


class HidError(Exception):
    pass


if IS_WINDOWS:
    from ctypes import wintypes

    _hid = ctypes.WinDLL("hid", use_last_error=True)
    _setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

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

    _hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
    _hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
    _hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
    _hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    _hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
    _hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    _hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    _hid.HidP_GetCaps.restype = ctypes.c_long
    for _fn in ("HidD_GetSerialNumberString", "HidD_GetProductString", "HidD_GetManufacturerString"):
        getattr(_hid, _fn).argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
        getattr(_hid, _fn).restype = wintypes.BOOLEAN
    for _fn in ("HidD_SetOutputReport", "HidD_SetFeature", "HidD_GetFeature", "HidD_GetInputReport"):
        getattr(_hid, _fn).argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
        getattr(_hid, _fn).restype = wintypes.BOOLEAN

    _setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR,
                                               wintypes.HWND, wintypes.DWORD]
    _setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    _setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                                      ctypes.POINTER(GUID), wintypes.DWORD,
                                                      ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    _setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    _setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]

    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateEventW.restype = wintypes.HANDLE
    _k32.ResetEvent.argtypes = [wintypes.HANDLE]
    _k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED)]
    _k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED)]
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED),
                                         ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    _k32.CancelIo.argtypes = [wintypes.HANDLE]

    def _paths() -> list[str]:
        guid = GUID()
        _hid.HidD_GetHidGuid(ctypes.byref(guid))
        info = _setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x02 | 0x10)
        if info == INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        out = []
        try:
            i = 0
            while True:
                ifd = SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(SP_DEVICE_INTERFACE_DATA))
                if not _setupapi.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(guid), i, ctypes.byref(ifd)):
                    break
                i += 1
                need = wintypes.DWORD()
                _setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
                buf = ctypes.create_string_buffer(need.value)
                ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                if _setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(ifd), buf, need, None, None):
                    out.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
        finally:
            _setupapi.SetupDiDestroyDeviceInfoList(info)
        return out

    def _hid_string(h, fn) -> str:
        buf = ctypes.create_unicode_buffer(128)
        try:
            if getattr(_hid, fn)(h, buf, ctypes.sizeof(buf)):
                return buf.value.strip()
        except OSError:
            pass
        return ""

    for _fn in ("HidP_GetValueCaps", "HidP_GetButtonCaps"):
        getattr(_hid, _fn).argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(wintypes.USHORT), ctypes.c_void_p]
        getattr(_hid, _fn).restype = ctypes.c_long
    HIDP_STATUS_SUCCESS = 0x00110000
    CAPS_SIZE = 72  # HIDP_VALUE_CAPS / HIDP_BUTTON_CAPS 都是 72 字节

    def _caps_ids(fn, rtype: int, count: int, pre) -> set[int]:
        """一种报告（输入 / 输出 / 特性）里用到的报告 ID（每项 caps 第 3 个字节）。
        每个 ID 的长度这里算不准（厂商页多是数组格式，Windows 不给位宽），长度看集合的报告长度。"""
        if not count:
            return set()
        buf = (ctypes.c_ubyte * (CAPS_SIZE * count))()
        n = wintypes.USHORT(count)
        if fn(rtype, buf, ctypes.byref(n), pre) != HIDP_STATUS_SUCCESS:
            return set()
        raw = bytes(buf)
        return {raw[i * CAPS_SIZE + 2] for i in range(n.value)}

    def _layout(path: str) -> dict:
        h = _k32.CreateFileW(path, 0, SHARE_RW, None, OPEN_EXISTING, 0, None)
        if h == INVALID_HANDLE:
            return {}
        try:
            pre = ctypes.c_void_p()
            if not _hid.HidD_GetPreparsedData(h, ctypes.byref(pre)):
                return {}
            try:
                caps = HIDP_CAPS()
                _hid.HidP_GetCaps(pre, ctypes.byref(caps))
                n = list(caps._counts)  # 链接集合数, 输入按键, 输入数值, 输入索引, 输出按键, 输出数值, …
                out = {}
                for rtype, name, nb, nv in ((0, "input", n[1], n[2]), (1, "output", n[4], n[5]),
                                            (2, "feature", n[7], n[8])):
                    ids = _caps_ids(_hid.HidP_GetValueCaps, rtype, nv, pre) | \
                        _caps_ids(_hid.HidP_GetButtonCaps, rtype, nb, pre)
                    if ids:
                        out[name] = sorted(ids)
                return out
            finally:
                _hid.HidD_FreePreparsedData(pre)
        finally:
            _k32.CloseHandle(h)

    def _describe(path: str) -> dict | None:
        h = _k32.CreateFileW(path, 0, SHARE_RW, None, OPEN_EXISTING, 0, None)
        if h == INVALID_HANDLE:
            return None
        try:
            attr = HIDD_ATTRIBUTES(Size=ctypes.sizeof(HIDD_ATTRIBUTES))
            if not _hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                return None
            d = {"path": path, "vid": attr.VendorID, "pid": attr.ProductID, "version": attr.VersionNumber,
                 "usage_page": 0, "usage": 0, "in_len": 0, "out_len": 0, "feature_len": 0,
                 "manufacturer": _hid_string(h, "HidD_GetManufacturerString"),
                 "product": _hid_string(h, "HidD_GetProductString"),
                 "serial": _hid_string(h, "HidD_GetSerialNumberString")}
            pre = ctypes.c_void_p()
            if _hid.HidD_GetPreparsedData(h, ctypes.byref(pre)):
                caps = HIDP_CAPS()
                _hid.HidP_GetCaps(pre, ctypes.byref(caps))
                _hid.HidD_FreePreparsedData(pre)
                d.update(usage_page=caps.UsagePage, usage=caps.Usage, in_len=caps.InputReportByteLength,
                         out_len=caps.OutputReportByteLength, feature_len=caps.FeatureReportByteLength)
            return d
        finally:
            _k32.CloseHandle(h)


def enumerate_hid(vid: int | None = None) -> list[dict]:
    """所有 HID 集合（一个物理设备通常有好几个）。每项：path / vid / pid / usage_page / usage /
    in_len / out_len / feature_len / manufacturer / product / serial。"""
    if not IS_WINDOWS:
        raise HidError("仅支持 Windows")
    out = []
    for p in _paths():
        if vid is not None and f"vid_{vid:04x}" not in p.lower():
            continue  # 路径里带 VID，先按路径筛掉，省得逐个打开
        d = _describe(p)
        if d and (vid is None or d["vid"] == vid):
            out.append(d)
    return out


def report_layout(path: str) -> dict:
    """一个 HID 集合用到的报告 ID：{"input" / "output" / "feature": [报告 ID, ...]}（0 = 不用报告 ID）。
    数据来自 Windows 缓存的报告描述（0 访问权限打开），不和设备通信。"""
    if not IS_WINDOWS:
        raise HidError("仅支持 Windows")
    try:
        return _layout(path)
    except OSError:
        return {}


def interface_number(path: str) -> int | None:
    """路径里的 mi_XX（USB 接口号）；单接口设备没有这一段。"""
    low = path.lower()
    i = low.find("&mi_")
    if i < 0:
        return None
    try:
        return int(low[i + 4:i + 6], 16)
    except ValueError:
        return None


def physical_key(d: dict) -> str:
    """把同一物理设备的多个集合归到一起：VID/PID + 序列号；没有序列号时用去掉接口 / 集合号的实例路径。"""
    if d.get("serial") and d["serial"].strip("0") and len(d["serial"]) >= 4:
        return f"{d['vid']:04x}:{d['pid']:04x}:{d['serial']}".lower()
    parts = d["path"].lower().split("#")
    inst = parts[2] if len(parts) > 2 else d["path"].lower()
    # 实例号形如 8&2f1e3c4&0&0004：最后一段随接口变化，去掉
    inst = "&".join(inst.split("&")[:2])
    return f"{d['vid']:04x}:{d['pid']:04x}:p{hashlib.sha1(inst.encode()).hexdigest()[:8]}"


class HidDevice:
    """打开一个 HID 集合收发报告。with HidDevice(path) as d: d.write(...); d.read(...)"""

    def __init__(self, path: str, timeout_ms: int = 600, feature_only: bool = False) -> None:
        """feature_only：只收发特性报告。Windows 不让程序以读写方式打开鼠标 / 键盘集合，
        这时退回 0 访问权限打开（特性报告仍可收发，ReadFile / WriteFile 不行）。"""
        self.path = path
        self.timeout_ms = timeout_ms
        self.feature_only = feature_only
        self.h = None
        self._ev = None

    def __enter__(self) -> "HidDevice":
        return self.open()

    def __exit__(self, *a) -> None:
        self.close()

    def open(self) -> "HidDevice":
        if not IS_WINDOWS:
            raise HidError("仅支持 Windows")
        h = _k32.CreateFileW(self.path, GENERIC_RW, SHARE_RW, None, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h == INVALID_HANDLE and self.feature_only:
            h = _k32.CreateFileW(self.path, 0, SHARE_RW, None, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h == INVALID_HANDLE:
            raise HidError(f"打开设备失败（错误 {ctypes.get_last_error()}）")
        self.h = h
        self._ev = _k32.CreateEventW(None, True, False, None)
        return self

    def close(self) -> None:
        if self.h is not None:
            _k32.CancelIo(self.h)
            _k32.CloseHandle(self.h)
            self.h = None
        if self._ev:
            _k32.CloseHandle(self._ev)
            self._ev = None

    def _io(self, fn, buf, size: int, timeout_ms: int) -> int | None:
        _k32.ResetEvent(self._ev)
        ov = OVERLAPPED(hEvent=self._ev)
        n = wintypes.DWORD()
        if not fn(self.h, buf, size, ctypes.byref(n), ctypes.byref(ov)):
            if ctypes.get_last_error() != ERROR_IO_PENDING:
                return None
            if _k32.WaitForSingleObject(self._ev, timeout_ms) != WAIT_OBJECT_0:
                _k32.CancelIo(self.h)
                _k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(n), True)
                return None
            if not _k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(n), False):
                return None
        return n.value

    def write(self, data: bytes) -> None:
        """WriteFile 发输出报告（data[0] 是报告 ID）。"""
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        if self._io(_k32.WriteFile, buf, len(data), self.timeout_ms) != len(data):
            raise HidError(f"写入失败（错误 {ctypes.get_last_error()}）")

    def read(self, size: int, timeout_ms: int | None = None) -> bytes | None:
        """读一条输入报告；超时返回 None。"""
        buf = ctypes.create_string_buffer(size)
        n = self._io(_k32.ReadFile, buf, size, self.timeout_ms if timeout_ms is None else timeout_ms)
        return buf.raw[:n] if n else None

    def set_output(self, data: bytes) -> None:
        """HidD_SetOutputReport 发输出报告（接口没有 OUT 端点、WriteFile 失败的设备用，例如 Pulsar）。"""
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        if not _hid.HidD_SetOutputReport(self.h, buf, len(data)):
            raise HidError(f"发送输出报告失败（错误 {ctypes.get_last_error()}）")

    def set_feature(self, data: bytes) -> None:
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        if not _hid.HidD_SetFeature(self.h, buf, len(data)):
            raise HidError(f"发送特性报告失败（错误 {ctypes.get_last_error()}）")

    def get_feature(self, report_id: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        buf[0] = report_id
        if not _hid.HidD_GetFeature(self.h, buf, size):
            raise HidError(f"读取特性报告失败（错误 {ctypes.get_last_error()}）")
        return buf.raw


def hexs(b: bytes | None, n: int = 24) -> str:
    return "—" if not b else " ".join(f"{x:02x}" for x in b[:n])


if __name__ == "__main__":
    for d in enumerate_hid():
        print(f"{d['vid']:04x}:{d['pid']:04x}  page {d['usage_page']:04x}/{d['usage']:04x}  "
              f"in {d['in_len']} out {d['out_len']} feat {d['feature_len']}  "
              f"{d['manufacturer']!r} {d['product']!r}  mi={interface_number(d['path'])}")
