"""手柄测试（设备页「手柄测试」，2026-12-04，照飞智空间站官方「手柄测试」页做）：

- **映射**数据：Windows 通用手柄接口 XInput（官方页用浏览器手柄接口，底层一样）——按键、摇杆、LT / RT（0~255）。
  所有 XInput 手柄都能用，不经飞智服务。
- **回报率**：和飞智服务的 `RollingRateChecker` 一样，只读 XInput、数手柄状态每秒变了多少次（手柄静止时不变，
  所以要动着摇杆看）。不给手柄发命令。
- **握把震动测试**：按扳机 → 对应侧握把震动，扣得越深越强（官方：LT → 左边大马达、RT → 右边小马达）。
  `XInputSetState`，关掉开关 / 离开页面 / 退出时一律停震。
- **摇杆圆率测试**：按角度分 32 个扇区（每个 π/16），每个扇区记推到的最大半径（只算推过 0.2 的），
  画圆平均误差 = √(平均 (1 − 半径)²) × 100%（和官方算法一样）。
- **原始**数据（只有飞智、经飞智空间站服务）：见 `flydigi.RawSession`，能看到 XInput 没有的键（C / Z、背键 M1~M4 等）。
"""
from __future__ import annotations

import ctypes
import math
import sys
import threading
import time

# 飞智 ControllerKey 编号（原始数据用同一套；映射数据把 XInput 按键换成它）
KEY_UP, KEY_RIGHT, KEY_DOWN, KEY_LEFT = 0, 1, 2, 3
KEY_A, KEY_B, KEY_SELECT, KEY_X, KEY_Y, KEY_START = 4, 5, 6, 7, 8, 9
KEY_LB, KEY_RB, KEY_LT, KEY_RT, KEY_THL, KEY_THR = 10, 11, 12, 13, 14, 15
KEY_C, KEY_Z, KEY_M1, KEY_M2, KEY_M3, KEY_M4, KEY_M5, KEY_M6 = 16, 17, 18, 19, 20, 21, 22, 23
KEY_MENU, KEY_TURBO, KEY_HOME, KEY_BACK = 24, 25, 27, 28
EXTRA_KEYS = (KEY_C, KEY_Z, KEY_M1, KEY_M2, KEY_M3, KEY_M4, KEY_M5, KEY_M6, KEY_MENU, KEY_TURBO, KEY_BACK)
KEY_NAMES = {KEY_C: "C", KEY_Z: "Z", KEY_M1: "M1", KEY_M2: "M2", KEY_M3: "M3", KEY_M4: "M4", KEY_M5: "M5",
             KEY_M6: "M6", KEY_MENU: "菜单", KEY_TURBO: "连发", KEY_BACK: "返回"}

XI_BUTTONS = {0x0001: KEY_UP, 0x0002: KEY_DOWN, 0x0004: KEY_LEFT, 0x0008: KEY_RIGHT, 0x0010: KEY_START,
              0x0020: KEY_SELECT, 0x0040: KEY_THL, 0x0080: KEY_THR, 0x0100: KEY_LB, 0x0200: KEY_RB,
              0x0400: KEY_HOME, 0x1000: KEY_A, 0x2000: KEY_B, 0x4000: KEY_X, 0x8000: KEY_Y}

SECTOR = math.pi / 16
MIN_R = 0.2


def keys_from_xinput(buttons: int, lt: int, rt: int) -> dict[int, bool]:
    out = {k: bool(buttons & bit) for bit, k in XI_BUTTONS.items()}
    out[KEY_LT], out[KEY_RT] = lt > 0, rt > 0
    return out


def stick(v: int) -> float:
    """XInput 摇杆值（-32768~32767）→ -1~1。"""
    return max(-1.0, min(1.0, v / 32767.5))


# ---------------- 摇杆圆率 ----------------
class Circularity:
    """一根摇杆的画圆记录：扇区角度 → 推到的最大半径。"""

    def __init__(self) -> None:
        self.sectors: dict[float, float] = {}

    def reset(self) -> None:
        self.sectors.clear()

    def add(self, x: float, y: float) -> None:
        r = math.hypot(x, y)
        if r <= MIN_R:
            return
        a = round(math.atan2(y, x) / SECTOR) * SECTOR
        if a <= -math.pi + 1e-9:
            a = math.pi
        a = round(a, 6)
        if r > self.sectors.get(a, 0.0):
            self.sectors[a] = r

    def error(self) -> float:
        """画圆平均误差（%）。没数据时 0。"""
        if not self.sectors:
            return 0.0
        return math.sqrt(sum((1 - r) ** 2 for r in self.sectors.values()) / len(self.sectors)) * 100

    def coverage(self) -> int:
        """转到了多少个扇区（共 32 个）。"""
        return len(self.sectors)


# ---------------- XInput ----------------
class _Gamepad(ctypes.Structure):
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short),
                ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]


class _State(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_uint32), ("Gamepad", _Gamepad)]


class _Vibration(ctypes.Structure):
    _fields_ = [("wLeftMotorSpeed", ctypes.c_ushort), ("wRightMotorSpeed", ctypes.c_ushort)]


def _xinput():
    """(读状态函数, 震动函数)。优先用带 Home 键的 XInputGetStateEx（xinput1_4 序号 100）。"""
    if sys.platform != "win32":
        return None, None
    for name in ("xinput1_4", "xinput1_3"):
        try:
            dll = ctypes.WinDLL(name)
        except OSError:
            continue
        try:
            get = dll[100]  # XInputGetStateEx：多报 Guide（Home）键
        except (AttributeError, OSError):
            get = dll.XInputGetState
        get.argtypes = [ctypes.c_uint32, ctypes.POINTER(_State)]
        get.restype = ctypes.c_uint32
        dll.XInputSetState.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Vibration)]
        dll.XInputSetState.restype = ctypes.c_uint32
        return get, dll.XInputSetState
    return None, None


class XInputTester:
    """后台线程一直读 XInput（约每 0.3 毫秒一次），界面按帧取 `snapshot()`。只在测试面板看得见时开着。

    slot：XInput 位置（0~3）；None = 自动找第一个有手柄的位置。"""

    POLL = 0.0003

    def __init__(self, slot: int | None = None, get=None, set_=None, clock=time.monotonic) -> None:
        if get is None and set_ is None:
            get, set_ = _xinput()
        self._get, self._set = get, set_
        self.slot = slot
        self.clock = clock
        self.lock = threading.Lock()
        self.state = {"connected": False, "keys": {}, "lt": 0, "rt": 0, "left": (0.0, 0.0), "right": (0.0, 0.0)}
        self.rate = 0
        self.vibrate = False
        self._rumble = (0, 0)
        self.circ = (Circularity(), Circularity())
        self.circ_on = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._changes = 0
        self._last_packet = None
        self._win_start = clock()

    @property
    def available(self) -> bool:
        return self._get is not None

    def start(self) -> None:
        if self._thread is not None or not self.available:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="pad-test")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None:
            t.join(timeout=1.0)
        self._rumble_to(0, 0)

    def set_vibrate(self, on: bool) -> None:
        self.vibrate = bool(on)
        if not on:
            self._rumble_to(0, 0)

    def set_circularity(self, on: bool) -> None:
        with self.lock:
            self.circ_on = bool(on)
            for c in self.circ:
                c.reset()

    def snapshot(self) -> dict:
        with self.lock:
            return {**self.state, "rate": self.rate, "circ": [dict(c.sectors) for c in self.circ],
                    "error": [c.error() for c in self.circ], "slot": self.slot}

    # ---- 线程里 ----
    def _find_slot(self) -> int | None:
        st = _State()
        for i in range(4):
            if self._get(i, ctypes.byref(st)) == 0:
                return i
        return None

    def _run(self) -> None:
        winmm = None
        if sys.platform == "win32":
            try:
                winmm = ctypes.WinDLL("winmm")
                winmm.timeBeginPeriod(1)
            except OSError:
                winmm = None
        try:
            while not self._stop.is_set():
                self.poll_once()
                time.sleep(self.POLL)
        finally:
            if winmm is not None:
                winmm.timeEndPeriod(1)

    def poll_once(self) -> None:
        slot = self.slot
        st = _State()
        ok = slot is not None and self._get(slot, ctypes.byref(st)) == 0
        if not ok:
            found = self._find_slot()
            if found is not None and found != slot:
                self.slot = slot = found
                ok = self._get(slot, ctypes.byref(st)) == 0
        now = self.clock()
        g = st.Gamepad
        with self.lock:
            if not ok:
                self.state = {**self.state, "connected": False}
            else:
                if st.dwPacketNumber != self._last_packet:
                    if self._last_packet is not None:
                        self._changes += 1
                    self._last_packet = st.dwPacketNumber
                left = (stick(g.sThumbLX), stick(g.sThumbLY))
                right = (stick(g.sThumbRX), stick(g.sThumbRY))
                self.state = {"connected": True, "keys": keys_from_xinput(g.wButtons, g.bLeftTrigger, g.bRightTrigger),
                              "lt": g.bLeftTrigger, "rt": g.bRightTrigger, "left": left, "right": right}
                if self.circ_on:
                    self.circ[0].add(*left)
                    self.circ[1].add(*right)
            if now - self._win_start >= 1.0:
                self.rate = round(self._changes / (now - self._win_start))
                self._changes = 0
                self._win_start = now
        if ok and self.vibrate:  # 官方：LT → 左边大马达、RT → 右边小马达，扣得越深越强
            self._rumble_to(g.bLeftTrigger * 257, g.bRightTrigger * 257)

    def _rumble_to(self, left: int, right: int) -> None:
        if self._set is None or self.slot is None or (left, right) == self._rumble:
            return
        self._rumble = (left, right)
        try:
            self._set(self.slot, ctypes.byref(_Vibration(left, right)))
        except Exception:  # noqa: BLE001
            pass


class DemoTester(XInputTester):
    """演示模式：摇杆自己画圆、按键轮流按下，不碰真手柄。"""

    def __init__(self) -> None:
        super().__init__(slot=0, get=lambda *_: 1, set_=None)
        self._t0 = time.monotonic()

    @property
    def available(self) -> bool:
        return True

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def snapshot(self) -> dict:
        t = time.monotonic() - self._t0
        a = t * 1.6
        r = 0.97 + 0.04 * math.sin(a * 4)
        left = (r * math.cos(a), r * math.sin(a))
        right = (0.35 * math.sin(t), -0.2)
        lt = int(127 + 127 * math.sin(t * 1.3))
        keys = {k: False for k in XI_BUTTONS.values()}
        order = [KEY_A, KEY_B, KEY_X, KEY_Y, KEY_LB, KEY_RB, KEY_UP, KEY_RIGHT, KEY_DOWN, KEY_LEFT]
        keys[order[int(t * 2) % len(order)]] = True
        keys[KEY_LT] = lt > 0
        with self.lock:
            if self.circ_on:
                self.circ[0].add(*left)
            self.state = {"connected": True, "keys": keys, "lt": lt, "rt": 0, "left": left, "right": right}
            self.rate = 1000
        return super().snapshot()
