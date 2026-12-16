"""
麦克风测试：实时音量 + 录几秒回放（Windows WinMM，纯 ctypes，不依赖 Qt Multimedia —— 安装版精简掉了它）。

- 只录音、回放，不写麦克风设置；录音只在内存里，不存文件。
- 录音设备按名字找（默认找 Shure MV7+），找不到用系统默认录音设备；回放走系统默认播放设备。
- 音量用峰值 dBFS（满刻度 = 0 dB）。说话时峰值在 -24 ~ -6 dB 比较合适。
"""
from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from array import array

IS_WINDOWS = sys.platform == "win32"

RATE = 48000
CHANNELS = 1
BITS = 16
CHUNK_MS = 50
WAVE_MAPPER = 0xFFFFFFFF  # 系统默认设备
SILENT_DB = -60.0

# 判断说话音量（看一段时间里的最大峰值）
TOO_QUIET, GOOD_LOW, GOOD_HIGH, CLIP = -40.0, -24.0, -6.0, -2.0


class MicTestError(Exception):
    pass


# ---------- 纯计算（测试覆盖） ----------
def peak_db(data: bytes) -> float:
    """16 位单声道 PCM 的峰值 dBFS；静音返回 SILENT_DB。"""
    if len(data) < 2:
        return SILENT_DB
    a = array("h")
    a.frombytes(data[:len(data) // 2 * 2])
    if sys.byteorder != "little":
        a.byteswap()
    peak = max(max(a), -min(a))
    if peak <= 0:
        return SILENT_DB
    return max(SILENT_DB, 20 * math.log10(min(peak, 32767) / 32767))


def judge(peak: float) -> tuple[str, str, str]:
    """一段时间里的最大峰值 → (短句, 徽章种类, 建议)。"""
    if peak <= SILENT_DB + 1:
        return ("没有声音", "warn", "没收到任何声音：检查麦克风是否静音，或 Windows「隐私 → 麦克风」是否允许桌面应用使用")
    if peak < TOO_QUIET:
        return ("没在说话？", "neutral", "只有很小的底噪。对着麦克风正常说几句话")
    if peak < GOOD_LOW:
        return ("偏小", "warn", "说话音量偏小：调高增益，或打开自动电平")
    if peak <= GOOD_HIGH:
        return ("合适", "ok", "说话音量合适")
    if peak < CLIP:
        return ("偏大", "warn", "说话音量偏大：调低一点增益，或打开限幅器")
    return ("爆音", "bad", "已经顶到满刻度，会破音：调低增益，或打开限幅器")


def level_fraction(db: float) -> float:
    """dB → 音量条的填充比例（-60 dB 为空，0 dB 为满）。"""
    return max(0.0, min(1.0, (db - SILENT_DB) / -SILENT_DB))


def pick_device(names: list[str], keyword: str = "MV7") -> int | None:
    """录音设备名里找关键字（不分大小写）；找不到返回 None（用系统默认）。"""
    k = keyword.lower()
    return next((i for i, n in enumerate(names) if k in n.lower()), None)


# ---------- WinMM ----------
if IS_WINDOWS:
    from ctypes import wintypes

    _winmm = ctypes.WinDLL("winmm")

    class WAVEFORMATEX(ctypes.Structure):
        _pack_ = 1  # mmreg.h 里是 1 字节对齐，18 字节
        _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                    ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                    ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]

    class WAVEHDR(ctypes.Structure):
        pass

    WAVEHDR._fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                        ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t),
                        ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
                        ("lpNext", ctypes.POINTER(WAVEHDR)), ("reserved", ctypes.c_size_t)]

    class WAVEOUTCAPSW(ctypes.Structure):
        _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32), ("dwFormats", wintypes.DWORD),
                    ("wChannels", wintypes.WORD), ("wReserved1", wintypes.WORD), ("dwSupport", wintypes.DWORD)]

    class WAVEINCAPSW(ctypes.Structure):
        _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32), ("dwFormats", wintypes.DWORD),
                    ("wChannels", wintypes.WORD), ("wReserved1", wintypes.WORD)]

    WHDR_DONE = 0x1
    HWAVE = ctypes.c_void_p
    for _fn, _args in (
            ("waveInGetNumDevs", []),
            ("waveInGetDevCapsW", [ctypes.c_size_t, ctypes.POINTER(WAVEINCAPSW), wintypes.UINT]),
            ("waveInOpen", [ctypes.POINTER(HWAVE), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX),
                            ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]),
            ("waveInPrepareHeader", [HWAVE, ctypes.POINTER(WAVEHDR), wintypes.UINT]),
            ("waveInUnprepareHeader", [HWAVE, ctypes.POINTER(WAVEHDR), wintypes.UINT]),
            ("waveInAddBuffer", [HWAVE, ctypes.POINTER(WAVEHDR), wintypes.UINT]),
            ("waveInStart", [HWAVE]), ("waveInStop", [HWAVE]), ("waveInReset", [HWAVE]), ("waveInClose", [HWAVE]),
            ("waveOutOpen", [ctypes.POINTER(HWAVE), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX),
                             ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]),
            ("waveOutPrepareHeader", [HWAVE, ctypes.POINTER(WAVEHDR), wintypes.UINT]),
            ("waveOutUnprepareHeader", [HWAVE, ctypes.POINTER(WAVEHDR), wintypes.UINT]),
            ("waveOutWrite", [HWAVE, ctypes.POINTER(WAVEHDR), wintypes.UINT]),
            ("waveOutReset", [HWAVE]), ("waveOutClose", [HWAVE]),
            ("waveOutGetNumDevs", []),
            ("waveOutGetDevCapsW", [ctypes.c_size_t, ctypes.POINTER(WAVEOUTCAPSW), wintypes.UINT]),
            ("waveInMessage", [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]),
            ("waveOutMessage", [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p])):
        getattr(_winmm, _fn).argtypes = _args
        getattr(_winmm, _fn).restype = wintypes.UINT

    def _fmt() -> "WAVEFORMATEX":
        block = CHANNELS * BITS // 8
        return WAVEFORMATEX(1, CHANNELS, RATE, RATE * block, block, BITS, 0)

    def _check(code: int, what: str) -> None:
        if code:
            raise MicTestError(f"{what}失败（错误 {code}）")


def input_devices() -> list[str]:
    """所有录音设备名（WinMM 名字最长 31 字）。"""
    if not IS_WINDOWS:
        return []
    out = []
    for i in range(_winmm.waveInGetNumDevs()):
        caps = WAVEINCAPSW()
        if _winmm.waveInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
            out.append(caps.szPname)
    return out


def output_devices() -> list[str]:
    if not IS_WINDOWS:
        return []
    out = []
    for i in range(_winmm.waveOutGetNumDevs()):
        caps = WAVEOUTCAPSW()
        if _winmm.waveOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
            out.append(caps.szPname)
    return out


DRVM_MAPPER_PREFERRED_GET, DRVM_MAPPER_CONSOLEVOICECOM_GET = 0x2015, 0x2017


def default_devices() -> dict:
    """（只读）Windows 的默认设备：{input, input_comm, output, output_comm}（WinMM 名字，最长 31 字；读不到为空）。
    「默认」给游戏 / 大多数程序用，「通信」给 Discord / QQ / Teams 这类语音软件用。"""
    out = {"input": "", "input_comm": "", "output": "", "output_comm": ""}
    if not IS_WINDOWS:
        return out
    for fn, names, keys in ((_winmm.waveInMessage, input_devices(), ("input", "input_comm")),
                            (_winmm.waveOutMessage, output_devices(), ("output", "output_comm"))):
        for msg, key in zip((DRVM_MAPPER_PREFERRED_GET, DRVM_MAPPER_CONSOLEVOICECOM_GET), keys):
            dev, flags = wintypes.DWORD(), wintypes.DWORD()
            if fn(ctypes.c_void_p(WAVE_MAPPER), msg, ctypes.byref(dev), ctypes.byref(flags)) == 0 \
                    and dev.value < len(names):
                out[key] = names[dev.value]
    return out


SONAR_CHANNELS = {"gaming": ("game", "游戏"), "chat": ("chat", "聊天"), "media": ("media", "媒体"), "aux": ("aux", "辅助")}


def short_device(name: str) -> str:
    """「麦克风 (2- Shure MV7+)」→「Shure MV7+」；「SteelSeries Sonar - Gaming (Ste」→「Sonar 游戏」。"""
    n = (name or "").strip()
    low = n.lower()
    if "sonar" in low:
        for key, (_, cn) in SONAR_CHANNELS.items():
            if f"- {key}" in low:
                return f"Sonar {cn}"
        if "microphone" in low:
            return "Sonar 麦克风"
        return "Sonar"
    if "(" in n:
        inner = n.split("(", 1)[1].rstrip(")").strip()
        head = n.split("(", 1)[0].strip()
        if head in ("麦克风", "耳机", "扬声器", "Microphone", "Headphones", "Speakers", "Headset", "耳机式耳麦"):
            n = inner
        elif inner:
            n = head
    import re
    return re.sub(r"^\d+-\s*", "", n).strip() or name


def _sonar_output(name: str, route: dict | None) -> str:
    """系统播放设备是 Sonar 的某个通道时，查它实际接到哪个设备。"""
    low = (name or "").lower()
    for key, (ch, cn) in SONAR_CHANNELS.items():
        if "sonar" in low and f"- {key}" in low:
            real = (route or {}).get("outputs", {}).get(ch, "")
            return f"Sonar {cn} → {short_device(real)}" if real else f"Sonar {cn}"
    return short_device(name)


def advise_route(defaults: dict, route: dict | None, sonar_error: str = "", keyword: str = "MV7") -> dict:
    """默认设备 + Sonar 路由 → 界面徽章：{"badges": [(文字, 种类, 提示)], "playback": 回放会从哪里出来}。
    route 为 None 表示 Sonar 没开 / 读不到（sonar_error 是原因）。"""
    k = keyword.lower()
    badges = []

    def rec_badge(name: str, label: str) -> tuple:
        low = (name or "").lower()
        if not name:
            return (f"{label}：读不到", "neutral", "没读到 Windows 的默认录音设备")
        if "sonar" in low:
            if route is None:
                return (f"{label}：Sonar 没运行", "bad",
                        f"Windows 用的是 Sonar 麦克风，但 Sonar 现在连不上（{sonar_error or '没运行'}），程序里会没有声音。\n"
                        "打开 SteelSeries GG，或在 Windows 声音设置里把录音设备改成 MV7+")
            mic = route.get("mic", "")
            if k in mic.lower() and "motiv" not in mic.lower():
                return (f"{label}：Sonar → {short_device(mic)}", "ok",
                        "推荐：程序拿到的是经过 Sonar 处理的 MV7+ 声音（可以用 Sonar 的麦克风均衡和 ClearCast 降噪）。\n"
                        "注意：Sonar 和麦克风本身的降噪留一个就行，两个都开声音容易发闷")
            return (f"{label}：Sonar → {short_device(mic) or '没选麦克风'}", "warn",
                    "Sonar 的麦克风通道没用 MV7+。\n在 SteelSeries GG → Sonar → 麦克风 里把输入设备选成 MV7+")
        if "motiv" in low:
            return (f"{label}：MOTIV 虚拟设备", "warn",
                    "这是 Shure MOTIV Mix 的虚拟设备，MOTIV Mix 关掉后会没有声音。\n建议改成 MV7+（或 Sonar 麦克风）")
        if k in low:
            return (f"{label}：{short_device(name)}", "ok", "推荐：程序直接用 MV7+ 录音")
        return (f"{label}：{short_device(name)}", "warn",
                f"现在用的是「{short_device(name)}」，不是 MV7+，游戏和语音软件里听到的不是这支麦克风。\n"
                "在 Windows 声音设置 → 输入 里改成 MV7+（用 Sonar 的话选 Sonar 麦克风）")

    badges.append(rec_badge(defaults.get("input", ""), "录音"))
    comm = defaults.get("input_comm", "")
    if comm and comm != defaults.get("input", ""):
        badges.append(rec_badge(comm, "通话录音"))
    out = defaults.get("output", "")
    playback = _sonar_output(out, route) if out else "系统默认播放设备"
    out_tip = ("测试录音会从这里放出来（Windows 默认播放设备）。" +
               ("\n游戏声音走 Sonar 游戏通道、语音走聊天通道，是 Sonar 推荐的用法" if "sonar" in out.lower() else ""))
    badges.append((f"播放：{playback}", "neutral", out_tip))
    oc = defaults.get("output_comm", "")
    if oc and oc != out:
        badges.append((f"通话播放：{_sonar_output(oc, route)}", "neutral", "Discord / QQ / Teams 这类语音软件的声音从这里出来"))
    return {"badges": badges, "playback": playback}


class MicTester:
    """后台线程持续录音：每 50 毫秒回调一次 on_level(峰值 dB)；record(秒) 期间把数据存下来，结束后回调 on_recorded(数据)。"""

    def __init__(self, on_level=None, on_recorded=None, keyword: str = "MV7") -> None:
        self.on_level, self.on_recorded = on_level, on_recorded
        names = input_devices()
        i = pick_device(names, keyword)
        self.device = WAVE_MAPPER if i is None else i
        self.device_name = "系统默认录音设备" if i is None else names[i]
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._rec_lock = threading.Lock()
        self._rec_left = 0
        self._rec = bytearray()
        self.error: str = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        if not IS_WINDOWS:
            raise MicTestError("仅支持 Windows")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="mic-test")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        self._thread = None

    def record(self, seconds: float) -> None:
        with self._rec_lock:
            self._rec = bytearray()
            self._rec_left = int(seconds * RATE * BITS // 8 * CHANNELS)

    def _run(self) -> None:
        h = HWAVE()
        fmt = _fmt()
        size = RATE * CHUNK_MS // 1000 * fmt.nBlockAlign
        bufs = [ctypes.create_string_buffer(size) for _ in range(4)]
        hdrs = [WAVEHDR(ctypes.cast(b, ctypes.c_void_p), size, 0, 0, 0, 0, None, 0) for b in bufs]
        try:
            _check(_winmm.waveInOpen(ctypes.byref(h), self.device, ctypes.byref(fmt), 0, 0, 0), "打开麦克风")
        except MicTestError as e:
            self.error = str(e)
            if self.on_level:
                self.on_level(None)
            return
        try:
            for hd in hdrs:
                _check(_winmm.waveInPrepareHeader(h, ctypes.byref(hd), ctypes.sizeof(hd)), "准备录音缓冲")
                _check(_winmm.waveInAddBuffer(h, ctypes.byref(hd), ctypes.sizeof(hd)), "添加录音缓冲")
            _check(_winmm.waveInStart(h), "开始录音")
            i = 0
            while not self._stop.is_set():
                hd = hdrs[i]
                if not hd.dwFlags & WHDR_DONE:
                    time.sleep(0.01)
                    continue
                data = ctypes.string_at(hd.lpData, hd.dwBytesRecorded)
                self._feed(data)
                hd.dwFlags &= ~WHDR_DONE
                _winmm.waveInAddBuffer(h, ctypes.byref(hd), ctypes.sizeof(hd))
                i = (i + 1) % len(hdrs)
        except MicTestError as e:
            self.error = str(e)
            if self.on_level:
                self.on_level(None)
        finally:
            _winmm.waveInReset(h)
            for hd in hdrs:
                _winmm.waveInUnprepareHeader(h, ctypes.byref(hd), ctypes.sizeof(hd))
            _winmm.waveInClose(h)

    def _feed(self, data: bytes) -> None:
        """一块录音数据：报音量；正在录的话存下来，录够了回调。（测试里直接调它）"""
        if self.on_level:
            self.on_level(peak_db(data))
        done = None
        with self._rec_lock:
            if self._rec_left > 0:
                take = data[:self._rec_left]
                self._rec += take
                self._rec_left -= len(take)
                if self._rec_left <= 0:
                    done = bytes(self._rec)
                    self._rec = bytearray()
        if done is not None and self.on_recorded:
            self.on_recorded(done)


def play(data: bytes, stop: threading.Event | None = None) -> None:
    """用系统默认播放设备放一段 16 位单声道 PCM（阻塞到放完；stop 置位时提前停）。"""
    if not IS_WINDOWS or not data:
        return
    h = HWAVE()
    fmt = _fmt()
    _check(_winmm.waveOutOpen(ctypes.byref(h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0), "打开播放设备")
    buf = ctypes.create_string_buffer(bytes(data), len(data))
    hd = WAVEHDR(ctypes.cast(buf, ctypes.c_void_p), len(data), 0, 0, 0, 0, None, 0)
    try:
        _check(_winmm.waveOutPrepareHeader(h, ctypes.byref(hd), ctypes.sizeof(hd)), "准备播放缓冲")
        _check(_winmm.waveOutWrite(h, ctypes.byref(hd), ctypes.sizeof(hd)), "播放")
        end = time.monotonic() + len(data) / fmt.nAvgBytesPerSec + 2
        while not hd.dwFlags & WHDR_DONE and time.monotonic() < end:
            if stop is not None and stop.is_set():
                _winmm.waveOutReset(h)
                break
            time.sleep(0.02)
    finally:
        _winmm.waveOutReset(h)
        _winmm.waveOutUnprepareHeader(h, ctypes.byref(hd), ctypes.sizeof(hd))
        _winmm.waveOutClose(h)


if __name__ == "__main__":
    print("录音设备：", input_devices())
    peaks: list[float] = []
    got: list[bytes] = []
    t = MicTester(on_level=lambda db: peaks.append(db if db is not None else SILENT_DB), on_recorded=got.append)
    print("使用：", t.device_name)
    t.start()
    t.record(2)
    time.sleep(2.6)
    t.stop()
    print(f"录到 {sum(map(len, got))} 字节，最大峰值 {max(peaks or [SILENT_DB]):.1f} dB → {judge(max(peaks or [SILENT_DB]))[0]}",
          t.error)


# ---------- 通话链路检测：麦克风原始声音 vs 游戏 / 语音软件实际拿到的声音 ----------
CHAIN_WINDOW = 10        # 10 块 × 50 毫秒 = 0.5 秒一个窗口（Sonar 处理有延迟，按窗口比，不按块比）
CHAIN_SPEECH = TOO_QUIET  # 原始峰值高于它的窗口算「在说话」
CHAIN_WARN, CHAIN_BAD = 6.0, 12.0
CHAIN_TARGET = -15.0      # 建议增益时的目标说话峰值（合适区间 -24 ~ -6 的中间）


def _windows(vals: list) -> list[float]:
    out = []
    for i in range(0, len(vals) - CHAIN_WINDOW + 1, CHAIN_WINDOW):
        w = [v for v in vals[i:i + CHAIN_WINDOW] if v is not None]
        out.append(max(w) if w else SILENT_DB)
    return out


def _pct(vals: list[float], q: float) -> float:
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def game_input_index(names: list[str], defaults: dict) -> int | None:
    """游戏 / 语音软件用的录音设备在 names 里的序号：优先「通信」默认，其次「默认」；找不到返回 None。"""
    for key in ("input_comm", "input"):
        n = (defaults.get(key) or "").strip()
        if n:
            i = next((j for j, x in enumerate(names) if x.strip() == n), None)
            if i is not None:
                return i
    return None


def sonar_mic_badges(proc: dict | None, gap: float | None) -> list[tuple]:
    """Sonar 麦克风通道开着的处理 → 徽章（链路差距大时把罪魁标出来）。"""
    if not proc:
        return []
    out = []
    loud = gap is not None and gap > CHAIN_WARN
    cc = proc.get("clearcast") or {}
    if cc.get("enabled"):
        out.append((f"ClearCast 开 {round(cc.get('value', 0) * 100)}%", "bad" if loud else "neutral",
                    "SteelSeries GG Sonar 的 AI 降噪。强度高时会把声音一起压小，麦克风本身声音偏小时尤其明显。\n"
                    "MV7+ 自己有降噪，两个留一个就够。\n" +
                    ("游戏拿到的声音明显变小：在 GG → Sonar → 麦克风 里关掉 ClearCast，或调到 50% 以下。"
                     if loud else "现在没有明显压小声音。")))
    if (proc.get("noise_gate") or {}).get("enabled"):
        out.append(("Sonar 噪声门开", "warn" if loud else "neutral",
                    "声音低于门限时直接静音。门限设得太高，轻声说话会被切掉。"))
    return out


def chain_verdict(raw: list, out: list, *, same_device: bool = False, gain: float | None = None,
                  auto_level: bool = False, sonar: dict | None = None) -> dict:
    """两路峰值（每 50 毫秒一个 dB，None = 出错）→ 结论。
    返回 {"badges": [(文字, 种类, 提示)], "level": 说话峰值, "gap": 损失 dB, "suggest_gain": 建议增益 dB 或 None}。"""
    rw = _windows(raw)
    ow = _windows(out) if not same_device else rw
    n = min(len(rw), len(ow))
    speech = [(rw[i], ow[i]) for i in range(n) if rw[i] > CHAIN_SPEECH]
    res = {"badges": [], "level": None, "gap": None, "suggest_gain": None}
    if len(speech) < 3:
        res["badges"] = [("没听到说话", "neutral", "检测时对着麦克风正常说几句话（至少两三秒）")]
        return res
    level = _pct([r for r, _ in speech], 0.8)
    clip = max(r for r, _ in speech) >= CLIP
    res["level"] = level
    res["clip"] = clip
    if not same_device:
        gap = statistics_median([r - o for r, o in speech])
        res["gap"] = gap
        if gap > CHAIN_BAD:
            res["badges"].append((f"游戏拿到的小了 {gap:.0f} dB", "bad",
                                  "麦克风本身声音正常，但游戏 / 语音软件拿到的明显变小，对方可能听不清或触发不了语音激活。\n"
                                  "通常是 Sonar 的麦克风处理（ClearCast 降噪、噪声门）压掉了。"))
        elif gap > CHAIN_WARN:
            res["badges"].append((f"游戏拿到的小了 {gap:.0f} dB", "warn",
                                  "比麦克风原始声音小了一些。对方说听不清时，检查 Sonar 的麦克风处理。"))
        elif gap < -CHAIN_WARN:
            res["badges"].append((f"游戏拿到的大了 {-gap:.0f} dB", "neutral", "Sonar 把声音放大了。注意别爆音。"))
        else:
            res["badges"].append(("链路正常", "ok", f"游戏拿到的声音和麦克风原始声音基本一样（相差 {abs(gap):.0f} dB 以内）"))
    res["badges"] += sonar_mic_badges(sonar, res["gap"])  # 原因紧跟在差距后面（徽章放不下时后面的先隐藏）
    text, kind, tip = judge(level)
    res["badges"].append((f"说话 {level:.0f} dB {text}", kind, tip + f"\n（说话时的峰值，合适区间 {GOOD_LOW:.0f} ~ {GOOD_HIGH:.0f} dB）"))
    if gain is not None and not auto_level and (level < GOOD_LOW or level > GOOD_HIGH or clip):
        target = CHAIN_TARGET - (3 if clip and level >= GOOD_LOW else 0)
        new = max(0.0, min(36.0, round((gain + target - level) * 2) / 2))
        if abs(new - gain) >= 1:
            res["suggest_gain"] = new
    return res


# ---------- 进游戏时自动检查（后台静默听一会儿，只在有问题时提醒） ----------
AUTO_DELAY = 20          # 进游戏后等这么久再开始听（秒；加载画面时一般不说话）
AUTO_LISTEN = 180        # 最多听这么久（秒），听不到说话就安静放弃
AUTO_SPEECH = 12         # 攒够这么多个「在说话」的窗口（12 × 0.5 秒 = 6 秒说话）就下结论
AUTO_COOLDOWN = 2 * 3600  # 同一个游戏查过之后，这么久内不再查（切出切回不重复开麦克风）

# 游戏常见的安装位置（小写路径片段）；启动器本身不算
GAME_PATH_MARKS = ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\xboxgames\\",
                   "\\wegameapps\\", "\\battle.net\\", "\\ubisoft game launcher\\games\\", "\\ea games\\",
                   "\\gog galaxy\\games\\")
LAUNCHER_MARKS = ("\\riot client\\", "\\launcher\\", "\\steam.exe", "\\battle.net.exe", "\\battle.net launcher.exe")


def speech_windows(raw: list) -> int:
    """原始声音里「在说话」的 0.5 秒窗口个数。"""
    return sum(1 for w in _windows(raw) if w > CHAIN_SPEECH)


def is_game(exe: str, path: str = "", sonar_matched: bool = False) -> bool:
    """前台程序像不像游戏：Sonar 里有它的游戏配置 / 进程名是引擎打包的游戏（-Win64-Shipping、已知代号）/ 装在游戏库目录里。"""
    if sonar_matched:
        return True
    stem = exe.lower()[:-4] if exe.lower().endswith(".exe") else exe.lower()
    n = "".join(ch for ch in stem if ch.isalnum())
    if n.endswith("shipping"):
        return True
    try:
        from scene_switcher import EXE_ALIASES
        if n in EXE_ALIASES:
            return True
    except Exception:  # noqa: BLE001
        pass
    p = path.lower()
    return bool(p) and any(m in p for m in GAME_PATH_MARKS) and not any(m in p for m in LAUNCHER_MARKS)


def auto_alert(res: dict, same_device: bool = False) -> tuple[str, str, str] | None:
    """自动检查的结论（chain_verdict 的结果）→ 要提醒就返回 (标题, 大字, 小字)，没问题返回 None。
    只提醒真正影响队友听的：游戏拿到的明显变小、说话声音偏小、爆音。"""
    level, gap = res.get("level"), res.get("gap")
    if level is None:
        return None  # 没听到说话
    why = next((b[0] for b in res.get("badges", []) if b[0].startswith(("ClearCast", "Sonar 噪声门"))), "")
    fix = f"建议增益 {res['suggest_gain']:g} dB" if res.get("suggest_gain") is not None else ""
    # 提示卡的大字用数字字体、宽度有限：大字只放数值，说明放标题
    tail = "详情见 设备 → MV7+"
    if not same_device and gap is not None and gap > CHAIN_WARN:
        return ("麦克风：游戏拿到的声音变小了", f"−{gap:.0f} dB",
                " · ".join(x for x in (why or "多半是 Sonar 麦克风处理压的", tail) if x))
    if level < GOOD_LOW:
        return ("麦克风：说话声音偏小", f"{level:.0f} dB", " · ".join(x for x in (fix or "调高增益或打开自动电平", tail) if x))
    if res.get("clip"):
        return ("麦克风：爆音", f"{level:.0f} dB", " · ".join(x for x in (fix or "调低增益或打开限幅器", tail) if x))
    return None


def statistics_median(vals: list[float]) -> float:
    s = sorted(vals)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


class ChainTester:
    """同时录两路：MV7+ 原始声音 + 游戏 / 语音软件用的录音设备（通常是 Sonar 麦克风），只算峰值不存录音。
    on_level(哪一路 "raw" / "out", dB 或 None)。"""

    def __init__(self, on_level=None, keyword: str = "MV7") -> None:
        names = input_devices()
        self.raw_i = pick_device([n if "motiv" not in n.lower() else "" for n in names], keyword)
        if self.raw_i is None:
            raise MicTestError("没找到 Shure MV7+ 录音设备")
        self.out_i = game_input_index(names, default_devices())
        self.raw_name = names[self.raw_i]
        self.out_name = names[self.out_i] if self.out_i is not None else "系统默认录音设备"
        self.same = self.out_i == self.raw_i
        self.raw: list = []
        self.out: list = []
        self.testers = []
        for tag, idx, store in (("raw", self.raw_i, self.raw), ("out", self.out_i, self.out)):
            if tag == "out" and self.same:
                continue
            t = MicTester(on_level=lambda db, s=store, g=tag: (s.append(db), on_level and on_level(g, db)))
            t.device = WAVE_MAPPER if idx is None else idx
            self.testers.append(t)

    @property
    def error(self) -> str:
        return next((t.error for t in self.testers if t.error), "")

    def start(self) -> None:
        self.raw.clear()
        self.out.clear()
        for t in self.testers:
            t.start()

    def stop(self) -> None:
        for t in self.testers:
            t.stop()
