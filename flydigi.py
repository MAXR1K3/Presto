"""飞智手柄：经「飞智空间站」后台服务读电量 / 板载配置、切换板载配置。

**不直接和手柄通信。** 飞智手柄在 Xbox 360 模式下要经飞智自己的内核过滤驱动（Xbox360Filter64.sys）
才能收发私有命令，这个驱动由飞智空间站的后台服务 SpaceStationService.exe 独占；Presto 再去加载 / 卸载它
会和服务冲突。所以 Presto 和飞智空间站界面一样，通过服务的命名管道 `\\\\.\\pipe\\fcs.sock` 说话。

管道协议（2026-12-04 从飞智空间站 36.9.5 的服务程序读出）：
- 每条消息 = `b"FDG_PROTOCOL\\n"` + 4 字节小端长度 + protobuf（发 `IpcCommand`，收 `IpcResult`）；
  ≥1 MB 的结果头换成 FDG_CHUNK / FDG_COMPRESSED（Presto 用到的结果都很小，遇到就放弃这条）。
- 服务**同一时间只接一个客户端**：上一个断开后才开下一个管道实例。飞智空间站界面开着时它一直连着，
  Presto 连不上（ERROR_PIPE_BUSY）→ 这时不读也不切，界面关了再说。Presto 每次只连一下、用完马上断开，
  不挡界面启动。
- 结果是异步推回来的（命令进队列，结果按 cmdId 回来，中间可能夹着设备插拔通知），按 cmdId 等。

用到的命令（和飞智空间站界面日志里发的一模一样）：
- 4097 GetConnectedDevices → DeviceInfo 列表（productName、deviceCode 如 "f4"、uid、isConnected、battery、connectType）
- 4099 GetDeviceDetailInfo {category 1, deviceCode, uid} → 板载配置列表（id / 名字 / 哪个在用）
- 4115 ApplyOnboardConfig {category 1, deviceCode, uid, cfgId} → 切板载配置（服务发手柄命令 0x50 05 cfgId）

电量 battery：0 = 还没读到，1~5 档（飞智空间站图标 Power1~Power5，约 20%~100%），6 = 充电中。
"""
from __future__ import annotations

import ctypes
import struct
import sys
import threading
import time
from ctypes import wintypes

PIPE = r"\\.\pipe\fcs.sock"
HEADER = b"FDG_PROTOCOL\n"

CMD_OPERATOR = 10        # 服务推送：按键 / 摇杆 / 扳机原始数据（开了原始数据才有）
CMD_RAW_DATA = 12        # 开 / 关原始数据（飞智空间站「手柄测试」页的「原始」）
RAW_SCENE_TEST = 2
CMD_GET_DEVICES = 4097
CMD_CONNECTION_CHANGED = 4098
CMD_DETAIL = 4099
CMD_APPLY_ONBOARD = 4115
CATEGORY_CONTROLLER = 1

CONNECT_NAMES = {1: "有线", 2: "接收器", 3: "蓝牙"}
RAW_ACTIVE = False  # 手柄测试开着原始数据（Presto 自己占着管道）
BATTERY_CHARGING = 6
BATTERY_STEPS = 5


class FlydigiError(Exception):
    """读写失败；`reason` 是给界面看的短原因。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ServiceMissing(FlydigiError):
    pass


class ServiceBusy(FlydigiError):
    pass


class NoController(FlydigiError):
    pass


# ---------------- protobuf（只实现用到的：varint / 长度定界） ----------------
def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def enc_int(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value) if value else b""


def enc_str(field: int, value: str | bytes) -> bytes:
    data = value.encode() if isinstance(value, str) else value
    return _varint((field << 3) | 2) + _varint(len(data)) + data if data else b""


def enc_msg(field: int, data: bytes) -> bytes:
    return _varint((field << 3) | 2) + _varint(len(data)) + data  # 空消息也要写，表示选中了 oneof


def decode(data: bytes) -> dict[int, list]:
    """解成 {字段号: [值…]}：varint 是 int，长度定界是 bytes（嵌套消息再 decode）。"""
    out: dict[int, list] = {}
    i, n = 0, len(data)

    def rd():
        nonlocal i
        shift = val = 0
        while True:
            if i >= n:
                raise ValueError("截断")
            b = data[i]
            i += 1
            val |= (b & 0x7F) << shift
            if not b & 0x80:
                return val
            shift += 7

    while i < n:
        key = rd()
        f, wt = key >> 3, key & 7
        if wt == 0:
            v = rd()
        elif wt == 2:
            ln = rd()
            v = data[i:i + ln]
            i += ln
        elif wt == 1:
            v = data[i:i + 8]
            i += 8
        elif wt == 5:
            v = data[i:i + 4]
            i += 4
        else:
            raise ValueError(f"不认识的类型 {wt}")
        out.setdefault(f, []).append(v)
    return out


def _s(m: dict, f: int) -> str:
    v = m.get(f)
    return v[-1].decode("utf-8", "replace") if v else ""


def _i(m: dict, f: int) -> int:
    v = m.get(f)
    if not v:
        return 0
    x = v[-1]
    return x - (1 << 64) if x >= 1 << 63 else x


def _m(m: dict, f: int) -> dict:
    v = m.get(f)
    return decode(v[-1]) if v else {}


# ---------------- 命令 / 结果 ----------------
def command(cmd: int, *, detail: tuple[str, str] | None = None, apply: tuple[str, str, int] | None = None) -> bytes:
    body = enc_int(1, cmd)
    if detail is not None:
        body += enc_int(2, CATEGORY_CONTROLLER) + enc_msg(4, enc_str(1, detail[0]) + enc_str(2, detail[1]))
    elif apply is not None:
        code, uid, cfg = apply
        body += enc_int(2, CATEGORY_CONTROLLER) + enc_msg(8, enc_str(1, code) + enc_str(2, uid) + enc_int(3, cfg))
    return body


def raw_command(uid: str, enable: bool) -> bytes:
    """开 / 关原始数据：{cmdId 12, category 手柄, enableRawDataParam {uid, enable, scene 测试}}（和官方测试页一样）。
    **必须带 category**：不带时服务收下了但不交给手柄模块，不回结果也不推送（2026-12-04 真机）。"""
    return enc_int(1, CMD_RAW_DATA) + enc_int(2, CATEGORY_CONTROLLER) + enc_msg(13, enc_str(1, uid) + enc_int(2, int(enable)) + enc_int(3, RAW_SCENE_TEST))


def _packed(vals: list) -> list[int]:
    """repeated 枚举：可能是一个个 varint，也可能打包成一段 bytes。"""
    out = []
    for v in vals:
        if isinstance(v, int):
            out.append(v)
            continue
        i = 0
        while i < len(v):
            shift = val = 0
            while True:
                b = v[i]
                i += 1
                val |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            out.append(val)
    return out


def _joy(m: dict) -> tuple[float, float]:
    """官方：centerValue 为 0 时 x / 32767.5，否则 (x − 128) / 127。y 向下为正（和屏幕一样）。"""
    x, y, c = _i(m, 1), _i(m, 2), _i(m, 4)
    if c == 0:
        return x / 32767.5, y / 32767.5
    return (x - 128) / 127, (y - 128) / 127


def parse_operator(m: dict) -> dict:
    keys = {}
    for raw in m.get(4, []):
        k = decode(raw)
        keys[_i(k, 1)] = bool(_i(k, 2))
    return {"uid": _s(m, 1), "left": _joy(_m(m, 2)), "right": _joy(_m(m, 3)), "keys": keys,
            "lt": _i(m, 5), "rt": _i(m, 6)}


def frame(payload: bytes) -> bytes:
    return HEADER + struct.pack("<i", len(payload)) + payload


def parse_device(m: dict) -> dict:
    return {"name": _s(m, 1), "category": _i(m, 2), "connect": _i(m, 3), "code": _s(m, 4), "type": _i(m, 5),
            "mac": _s(m, 6), "uid": _s(m, 7), "connected": bool(_i(m, 8)), "battery": _i(m, 9),
            "firmware": _s(m, 10), "vid": _i(m, 11), "pid": _i(m, 12)}


def parse_configs(m: dict) -> list[dict]:
    out = []
    for raw in m.get(3, []):
        c = decode(raw)
        out.append({"id": _i(c, 1), "title": _s(c, 2), "active": bool(_i(c, 4))})
    return out


def parse_result(payload: bytes) -> dict:
    r = decode(payload)
    out = {"cmd": _i(r, 1), "ok": bool(_i(r, 2)), "code": _i(r, 3)}
    if 5 in r:
        out["devices"] = [parse_device(decode(d)) for d in _m(r, 5).get(1, [])]
    if 6 in r:
        out["device"] = parse_device(_m(_m(r, 6), 1))
    if 7 in r:
        d = _m(r, 7)
        ctl = _m(d, 1)
        if ctl:
            out["device"] = parse_device(_m(ctl, 1))
            out["keys"] = _packed(ctl.get(8, []))
        out["configs"] = parse_configs(_m(d, 6))
        out["third_party_tag"] = _s(d, 9)
    if 8 in r:
        out["configs"] = parse_configs(_m(r, 8))
    if 50 in r:
        out["operator"] = parse_operator(_m(r, 50))
    return out


# ---------------- 管道 ----------------
GENERIC_READ, GENERIC_WRITE, OPEN_EXISTING = 0x80000000, 0x40000000, 3
ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY, ERROR_SEM_TIMEOUT = 2, 231, 121
INVALID_HANDLE = ctypes.c_void_p(-1).value


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                           ctypes.c_void_p]
    k.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                            ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


class Pipe:
    """连一次服务管道。用 with；离开时马上断开，让飞智空间站界面能连。"""

    def __init__(self, wait_s: float = 1.2):
        """连不上时在 wait_s 秒内重试：服务断开上一个客户端后约 0.2 秒才重新开管道（2026-12-04 真机），
        这期间也报「忙」/「找不到」。一直忙 = 飞智空间站窗口开着；一直找不到 = 服务没运行。"""
        if sys.platform != "win32":
            raise ServiceMissing("飞智空间站没运行")
        self.k = _k32()
        self.buf = b""
        deadline = time.monotonic() + wait_s
        while True:
            h = self.k.CreateFileW(PIPE, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
            if h not in (None, INVALID_HANDLE):
                break
            err = ctypes.get_last_error()
            left = deadline - time.monotonic()
            if left <= 0:
                if err == ERROR_FILE_NOT_FOUND:
                    raise ServiceMissing("飞智空间站没运行")
                if err in (ERROR_PIPE_BUSY, ERROR_SEM_TIMEOUT):
                    raise ServiceBusy("飞智空间站开着")
                raise FlydigiError(f"连不上飞智空间站（{err}）")
            if err == ERROR_PIPE_BUSY:
                self.k.WaitNamedPipeW(PIPE, max(1, int(min(left, 0.3) * 1000)))
            time.sleep(0.05)
        self.h = h

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if getattr(self, "h", None):
            self.k.CloseHandle(self.h)
            self.h = None

    def send(self, payload: bytes):
        data = frame(payload)
        n = wintypes.DWORD()
        if not self.k.WriteFile(self.h, data, len(data), ctypes.byref(n), None) or n.value != len(data):
            raise FlydigiError("发给飞智空间站失败")

    def _fill(self, deadline: float) -> bool:
        avail = wintypes.DWORD()
        while True:
            if not self.k.PeekNamedPipe(self.h, None, 0, None, ctypes.byref(avail), None):
                raise FlydigiError("飞智空间站断开了")
            if avail.value:
                buf = ctypes.create_string_buffer(avail.value)
                n = wintypes.DWORD()
                if not self.k.ReadFile(self.h, buf, avail.value, ctypes.byref(n), None):
                    raise FlydigiError("读飞智空间站失败")
                self.buf += buf.raw[:n.value]
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    def recv(self, deadline: float) -> bytes | None:
        """下一条结果的 protobuf；超时 None。大消息（分块 / 压缩）读完丢掉，返回 b""。"""
        while True:
            nl = self.buf.find(b"\n")
            if nl >= 0 and len(self.buf) >= nl + 5:
                head = self.buf[:nl + 1]
                ln = struct.unpack("<i", self.buf[nl + 1:nl + 5])[0]
                if head != HEADER:
                    raise FlydigiError("飞智空间站回复看不懂")  # 分块消息格式不同，不做
                if not 0 <= ln <= 1 << 20:
                    raise FlydigiError("飞智空间站回复看不懂")
                if len(self.buf) >= nl + 5 + ln:
                    out = self.buf[nl + 5:nl + 5 + ln]
                    self.buf = self.buf[nl + 5 + ln:]
                    return out
            if not self._fill(deadline):
                return None

    def call(self, payload: bytes, want: int, timeout: float = 3.0) -> dict:
        self.send(payload)
        deadline = time.monotonic() + timeout
        while True:
            raw = self.recv(deadline)
            if raw is None:
                raise FlydigiError("飞智空间站没回复")
            r = parse_result(raw)
            if r["cmd"] == want:
                return r


# ---------------- 对外 ----------------
def battery_pct(level: int) -> int | None:
    """0~5 档 → 大概百分比（画条用）；0 = 没读到、6 = 充电中 → None。"""
    return level * 100 // BATTERY_STEPS if 1 <= level <= BATTERY_STEPS else None


def controllers(pipe: Pipe | None = None) -> list[dict]:
    """连着的飞智手柄（服务认得的）。"""
    def run(p):
        r = p.call(command(CMD_GET_DEVICES), CMD_GET_DEVICES)
        return [d for d in r.get("devices", []) if d["category"] == CATEGORY_CONTROLLER]
    if pipe is not None:
        return run(pipe)
    with Pipe() as p:
        return run(p)


def detail(code: str, uid: str, pipe: Pipe | None = None) -> dict:
    """一台手柄的板载配置：{"device": …, "configs": [{id, title, active}], "current": id 或 None}。"""
    def run(p):
        r = p.call(command(CMD_DETAIL, detail=(code, uid)), CMD_DETAIL, timeout=5.0)
        cur = next((c["id"] for c in r.get("configs", []) if c["active"]), None)
        return {"device": r.get("device"), "configs": r.get("configs", []), "current": cur, "ok": r["ok"],
                "keys": r.get("keys", [])}
    if pipe is not None:
        return run(pipe)
    with Pipe() as p:
        return run(p)


def read_all() -> list[dict]:
    """连一次：每台飞智手柄的状态 + 板载配置。"""
    with Pipe() as p:
        out = []
        for d in controllers(p):
            info = dict(d)
            if d["connected"]:
                try:
                    det = detail(d["code"], d["uid"], p)
                    info.update(configs=det["configs"], current=det["current"], keys=det["keys"])
                except FlydigiError as e:
                    info["error"] = e.reason
            out.append(info)
        return out


def apply_onboard(code: str, uid: str, cfg_id: int, timeout: float = 5.0) -> list[dict]:
    """切到板载配置 cfg_id；返回切完后的配置列表（服务读回的）。"""
    with Pipe() as p:
        r = p.call(command(CMD_APPLY_ONBOARD, apply=(code, uid, cfg_id)), CMD_APPLY_ONBOARD, timeout)
        if not r["ok"]:
            raise FlydigiError("手柄没接受")
        return r.get("configs", [])


# 2026-12-04 真机（八爪鱼 4）：换完配置 0.5 秒内再切，手柄不应答（服务重试 3 次后报失败）；2.8 秒后正常
SWITCH_GAP = 2.5
RETRY_AFTER = 1.5
_last_switch: dict[str, float] = {}


class RawSession:
    """原始数据会话（手柄测试「原始」）：一直连着服务、开着原始数据，后台线程收推送。
    **占着管道**：开着时飞智空间站窗口连不上，切场景时手柄配置也切不了——只在测试面板选「原始」时开，
    离开就 `stop()`（先关原始数据再断开）。"""

    def __init__(self, uid: str, pipe_factory=None) -> None:
        self.uid = uid
        self.pipe = (pipe_factory or Pipe)()
        self.lock = threading.Lock()
        self.last: dict | None = None
        self.count = 0
        self.error = ""
        self.started = time.monotonic()
        self._stop = threading.Event()
        self.pipe.send(raw_command(uid, True))
        self._thread = threading.Thread(target=self._run, daemon=True, name="flydigi-raw")
        self._thread.start()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                raw = self.pipe.recv(time.monotonic() + 0.2)
                if not raw:
                    continue
                r = parse_result(raw)
                op = r.get("operator")
                if r["cmd"] == CMD_OPERATOR and op and (not op["uid"] or op["uid"] == self.uid):
                    with self.lock:
                        self.last = op
                        self.count += 1
        except FlydigiError as e:
            self.error = e.reason
        except Exception as e:  # noqa: BLE001
            self.error = str(e)

    def snapshot(self) -> tuple[dict | None, int, str]:
        with self.lock:
            return self.last, self.count, self.error

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)
        try:
            self.pipe.send(raw_command(self.uid, False))
            time.sleep(0.05)  # 让服务读到再断开
        except FlydigiError:
            pass
        finally:
            self.pipe.close()


def _online(p: Pipe) -> list[dict]:
    return [d for d in controllers(p) if d["connected"] and d["uid"]]


def current_profile() -> int | None:
    """第一台开着的飞智手柄当前的板载配置（1 起，= 飞智编号 + 1）；没有开着的手柄 None。"""
    with Pipe() as p:
        for d in _online(p):
            cur = detail(d["code"], d["uid"], p)["current"]
            if cur is not None:
                return cur + 1
    return None


def set_profile(n: int) -> bool:
    """所有开着的飞智手柄切到板载配置 n（1 起）。已经是的不写。返回有没有真的切。
    切完按服务读回的配置列表核对，对不上算失败。"""
    target = n - 1
    changed = False
    with Pipe() as p:
        pads = _online(p)
        if not pads:
            raise NoController("手柄没开")
        todo = []
        for d in pads:
            det = detail(d["code"], d["uid"], p)
            if not any(c["id"] == target for c in det["configs"]):
                raise FlydigiError(f"手柄没有配置 {n}")
            if det["current"] != target:
                todo.append(d)
    for d in todo:  # 每台单独连一次：切换要等手柄回话，别挡着飞智空间站界面太久
        gap = _last_switch.get(d["uid"], 0) + SWITCH_GAP - time.monotonic()
        if gap > 0:  # 手柄刚换过配置：等它缓过来
            time.sleep(gap)
        try:
            configs = apply_onboard(d["code"], d["uid"], target)
        except FlydigiError as e:
            if isinstance(e, (ServiceBusy, ServiceMissing)):
                raise
            time.sleep(RETRY_AFTER)
            configs = apply_onboard(d["code"], d["uid"], target)
        _last_switch[d["uid"]] = time.monotonic()
        now = next((c["id"] for c in configs if c["active"]), None)
        if configs and now != target:
            raise FlydigiError(f"切完读回是配置 {'?' if now is None else now + 1}")
        changed = True
    return changed


# ---------------- 板载配置内容（2026-12-07，和飞智空间站界面同一套命令） ----------------
# 界面改一项就发一次 UpdateConfig（手柄上马上生效，没保存时关机回到原来的），点保存发 SaveConfig 写进手柄。
CMD_GET_CONFIG = 4112
CMD_UPDATE_CONFIG = 4113
CMD_SAVE_CONFIG = 4114
CMD_APPLY_MACRO = 4135  # 把一个宏写到某个键上（ApplyMacroConfig，飞智空间站「应用到手柄」同一条）
CFG_SIMPLE, CFG_LED, CFG_BUTTON, CFG_MACRO, CFG_JOYSTICK, CFG_MOTION, CFG_TRIGGER, CFG_VIBRATION = 1, 2, 3, 4, 5, 6, 7, 8
# UpdateConfigParams 里各部分的字段号（GetConfigResult 里对应的字段号见 _RESULT_FIELD）
UPD_LED, UPD_VIBRATION, UPD_KEY, UPD_JOYSTICK, UPD_MOTION, UPD_TRIGGER, UPD_TITLE = 4, 5, 6, 7, 8, 9, 11
_RESULT_FIELD = {CFG_LED: 3, CFG_VIBRATION: 4, CFG_BUTTON: 5, CFG_JOYSTICK: 6, CFG_MOTION: 7, CFG_TRIGGER: 8,
                 CFG_MACRO: 9, CFG_SIMPLE: 10}


def get_config(code: str, uid: str, cfg_id: int, kind: int, pipe: Pipe | None = None, timeout: float = 5.0,
               key: int | None = None):
    """读一套板载配置的某一部分（kind = CFG_*），返回那部分的 protobuf 原文（GetConfigResult 里的子消息）；
    CFG_SIMPLE 返回列表（每个键一条）；CFG_BUTTON 要给 key（读这一个键的完整映射）。"""
    params = enc_str(1, code) + enc_str(2, uid) + enc_int(3, cfg_id) + enc_int(4, kind)
    if key is not None:
        params += _varint(5 << 3) + _varint(key)  # oneof：键 0（上）也要写
    payload = enc_int(1, CMD_GET_CONFIG) + enc_int(2, CATEGORY_CONTROLLER) + enc_msg(5, params)

    def run(p):
        p.send(payload)
        deadline = time.monotonic() + timeout
        while True:
            raw = p.recv(deadline)
            if raw is None:
                raise FlydigiError("飞智空间站没回复")
            r = decode(raw)
            if _i(r, 1) != CMD_GET_CONFIG:
                continue
            res = _m(r, 9)
            if not res or _i(res, 2) != cfg_id:
                raise FlydigiError("没读到配置")
            f = _RESULT_FIELD[kind]
            if kind == CFG_SIMPLE:
                return list(res.get(f, []))
            return res[f][-1] if f in res else b""
    if pipe is not None:
        return run(pipe)
    with Pipe() as p:
        return run(p)


def _call_ok(p: Pipe, payload: bytes, want: int, timeout: float) -> None:
    r = p.call(payload, want, timeout)
    if not r["ok"]:
        raise FlydigiError("手柄没接受")


def update_config(code: str, uid: str, cfg_id: int, field: int, data: bytes | str,
                  pipe: Pipe | None = None, timeout: float = 5.0) -> None:
    """改一套配置的一部分（field = UPD_*，data = 那部分的 protobuf；UPD_TITLE 是名字）。手柄上马上生效，没保存。"""
    part = enc_str(field, data) if field == UPD_TITLE else enc_msg(field, data)
    payload = (enc_int(1, CMD_UPDATE_CONFIG) + enc_int(2, CATEGORY_CONTROLLER)
               + enc_msg(6, enc_str(1, code) + enc_str(2, uid) + enc_int(3, cfg_id) + part))
    if pipe is not None:
        return _call_ok(pipe, payload, CMD_UPDATE_CONFIG, timeout)
    with Pipe() as p:
        _call_ok(p, payload, CMD_UPDATE_CONFIG, timeout)


def save_config(code: str, uid: str, cfg_id: int, pipe: Pipe | None = None, timeout: float = 8.0) -> None:
    """把手柄上这套配置现在的内容写进板载存储。"""
    payload = (enc_int(1, CMD_SAVE_CONFIG) + enc_int(2, CATEGORY_CONTROLLER)
               + enc_msg(7, enc_str(1, code) + enc_str(2, uid) + enc_int(3, cfg_id)))
    if pipe is not None:
        return _call_ok(pipe, payload, CMD_SAVE_CONFIG, timeout)
    with Pipe() as p:
        _call_ok(p, payload, CMD_SAVE_CONFIG, timeout)


def apply_macro(code: str, uid: str, cfg_id: int, key: int, item: bytes, pipe: Pipe | None = None,
                timeout: float = 8.0) -> None:
    """把宏（MacroItem 的 protobuf）写到 key 上：这个键变成宏键。和 UpdateConfig 一样手柄上马上生效。"""
    payload = (enc_int(1, CMD_APPLY_MACRO) + enc_int(2, CATEGORY_CONTROLLER)
               + enc_msg(51, enc_str(1, code) + enc_str(2, uid) + enc_int(3, cfg_id) + enc_int(4, key)
                         + enc_msg(5, item)))
    if pipe is not None:
        return _call_ok(pipe, payload, CMD_APPLY_MACRO, timeout)
    with Pipe() as p:
        _call_ok(p, payload, CMD_APPLY_MACRO, timeout)


if __name__ == "__main__":  # 真机只读诊断
    try:
        for d in read_all():
            print(d)
        print("完")
    except FlydigiError as e:
        print("失败：", e.reason)
