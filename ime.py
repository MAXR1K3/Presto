"""输入法切换（从 FlowIME 搬来的核心部分，纯 ctypes）。

场景字段 ime_mode：
  zh  中文
  en  英文（还是同一个中文输入法，只是切到英文状态）
  us  标准美式键盘（ENG 布局，打游戏时 WASD 不会冒出候选框）

支持的中文输入法（FlowIME 真机验证过的两种）：微软拼音、微信输入法。
- 中 / 英：用 TSF 读当前激活的输入法；是上面两种之一就直接切中英文，不是（比如刚切成了美式键盘）
  就把上次用过的那个中文输入法激活回来。再找前台程序里真正有键盘焦点的子窗口（GetGUIThreadInfo），
  对它的默认 IME 窗口发 WM_IME_CONTROL，写后读回：
    微软拼音 → IMC_SETCONVERSIONMODE（0x401 = 中文，0 = 英文）
    微信输入法 → IMC_SETOPENSTATUS（打开 = 中文，关闭 = 英文；它的转换模式两种状态都是 1）
  直接发给顶层窗口会「返回成功但没生效」，所以必须找焦点窗口。
- 美式键盘：在已安装的键盘布局里找 0x04090409，对焦点窗口发 WM_INPUTLANGCHANGEREQUEST，读回该线程的布局。
  没装美式键盘就跳过（不替用户装）。切之前记下原来的输入法，离开场景时换回去（`snapshot` / `restore`）。

不注入目标进程、不模拟按键、不记录输入内容。
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time
import uuid

log = logging.getLogger("ime")

IME_MODES = ("zh", "en", "us")
IME_LABELS = {"zh": "中文", "en": "英文", "us": "美式键盘"}
IME_SHORT = {"zh": "中", "en": "EN", "us": "US"}  # 提示卡上的大字

CMODE_CHINESE = 0x401   # IME_CMODE_NATIVE | IME_CMODE_SYMBOL（微软拼音中文）
CMODE_ENGLISH = 0x000
CMODE_NATIVE = 0x001
US_LAYOUT = 0x04090409
LANG_ZH_CN = 0x0804

PINYIN_CLSID = uuid.UUID("81D4E9C9-1D3B-41BC-9E6C-4B40BF79E35E")
PINYIN_PROFILE = uuid.UUID("FA550B04-5AD7-411F-A5AC-CA038EC515D7")
WECHAT_CLSID = uuid.UUID("86598FB9-66A2-463E-B9C2-AEB906D477AD")
WECHAT_PROFILE = uuid.UUID("607FDF85-FCC8-4DBD-A365-41296F980C9C")
# 已验证的中文输入法：id → (名字, TSF clsid, TSF profile)
PROVIDERS = {
    "wechat": ("微信输入法", WECHAT_CLSID, WECHAT_PROFILE),
    "pinyin": ("微软拼音", PINYIN_CLSID, PINYIN_PROFILE),
}


class ImeError(Exception):
    """切换失败（写了没生效、读不到等）。"""


class ImeSkipped(Exception):
    """这次做不了，不算失败：没装支持的输入法 / 美式键盘、前台没有焦点窗口等。"""


class ImeNoTextBox(ImeSkipped):
    """焦点不在输入框（列表、按钮、Qt / 网页的非输入区域）：输入法没地方切。
    等用户点进输入框（焦点变化）再切一次，不用定时瞎试。"""


class ImeSlow(ImeError):
    """换布局的请求已经发出去了，窗口还没处理（游戏刚启动 / 正在加载时常见）。过一会儿再看，不能就此算完：
    12-12 ~ 12-25 的日志里进游戏切美式键盘 675 次、38 次卡在这里，以前不再试，那一局就一直是中文输入法。"""


class ImeTimeout(ImeError):
    """输入法窗口没在 100 毫秒内回话（游戏、管理员窗口、卡住的程序）。apply 里按焦点再分类。"""


class ImeRefused(ImeSkipped):
    """焦点在输入框里，但这个输入框关掉了输入法（密码框等）：切不了，也不用再试。"""


WRITE_TRIES = 3  # 写这么多次、一次都没读到目标值 → 这个窗口不接受，别再耗着（以前要耗满 0.4 秒再报错）


IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    imm32 = ctypes.WinDLL("imm32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                    ("rcCaret", wintypes.RECT)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        @classmethod
        def of(cls, u: uuid.UUID) -> "GUID":
            g = cls()
            ctypes.memmove(ctypes.byref(g), u.bytes_le, 16)
            return g

        def uuid(self) -> uuid.UUID:
            return uuid.UUID(bytes_le=bytes(ctypes.string_at(ctypes.byref(self), 16)))

    class TF_INPUTPROCESSORPROFILE(ctypes.Structure):
        _fields_ = [("dwProfileType", wintypes.DWORD), ("langid", wintypes.WORD),
                    ("clsid", GUID), ("guidProfile", GUID), ("catid", GUID),
                    ("hklSubstitute", wintypes.HKL), ("dwCaps", wintypes.DWORD),
                    ("hkl", wintypes.HKL), ("dwFlags", wintypes.DWORD)]

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    user32.GetKeyboardLayout.restype = wintypes.HKL
    user32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(wintypes.HKL)]
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                           wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    imm32.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
    imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]

    WM_IME_CONTROL = 0x0283
    IMC_GETCONVERSIONMODE, IMC_SETCONVERSIONMODE = 0x0001, 0x0002
    IMC_GETOPENSTATUS, IMC_SETOPENSTATUS = 0x0005, 0x0006
    WM_INPUTLANGCHANGEREQUEST = 0x0050
    SMTO_ABORTIFHUNG = 0x0002

    CLSID_TF_InputProcessorProfiles = uuid.UUID("33C53A50-F456-4884-B049-85FD643ECFED")
    IID_ITfInputProcessorProfileMgr = uuid.UUID("71C6E74C-0F28-11D8-A82A-00065B84435C")
    GUID_TFCAT_TIP_KEYBOARD = uuid.UUID("34745C63-B2F0-4784-8B67-5E12C8701A31")
    TF_PROFILETYPE_INPUTPROCESSOR = 1
    TF_PROFILETYPE_KEYBOARDLAYOUT = 2
    TF_IPPMF_FORSESSION = 0x20000000


# ------------------------------------------------------------------ 焦点窗口
def focus_window(top: int) -> tuple[int, int]:
    """前台程序里真正有键盘焦点的窗口 → (hwnd, 线程 ID)。找不到焦点 / 光标窗口时 hwnd 为 0。"""
    tid = user32.GetWindowThreadProcessId(top, None)
    if not tid:
        return 0, 0
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return 0, tid
    return int(info.hwndFocus or info.hwndCaret or 0), tid


def has_caret(tid: int) -> bool:
    """这个线程现在有没有输入光标（Win32 输入框有；Qt / 网页的输入框不一定有，所以只用来判断「有」）。"""
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    return bool(tid and user32.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndCaret)


def thread_layout(tid: int) -> int:
    return (user32.GetKeyboardLayout(tid) or 0) & 0xFFFFFFFF


def installed_layouts() -> list[int]:
    n = user32.GetKeyboardLayoutList(0, None)
    if n <= 0:
        return []
    arr = (wintypes.HKL * n)()
    n = user32.GetKeyboardLayoutList(n, arr)
    return [(h or 0) & 0xFFFFFFFF for h in arr[:max(n, 0)]]


def _ime_control(hwnd: int, cmd: int, arg: int = 0) -> int:
    ime = imm32.ImmGetDefaultIMEWnd(hwnd)
    if not ime:
        raise ImeSkipped("这个窗口没有输入法上下文")
    out = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(ime, WM_IME_CONTROL, cmd, arg, SMTO_ABORTIFHUNG, 100, ctypes.byref(out)):
        err = ctypes.get_last_error()
        if err == 5:
            raise ImeSkipped("没有权限（这个程序以管理员身份运行）")
        raise ImeTimeout(f"输入法没有响应（{err}）")
    return out.value


def _is_chinese(provider: str, hwnd: int) -> bool:
    if provider == "wechat":
        return bool(_ime_control(hwnd, IMC_GETOPENSTATUS))
    return bool(_ime_control(hwnd, IMC_GETCONVERSIONMODE) & CMODE_NATIVE)


def _write_chinese(provider: str, hwnd: int, chinese: bool) -> None:
    if provider == "wechat":
        _ime_control(hwnd, IMC_SETOPENSTATUS, 1 if chinese else 0)
    else:
        _ime_control(hwnd, IMC_SETCONVERSIONMODE, CMODE_CHINESE if chinese else CMODE_ENGLISH)


# ------------------------------------------------------------------ TSF：当前输入法
def _profile_mgr():
    """CoCreateInstance(ITfInputProcessorProfileMgr) → (指针, vtable)。"""
    ole32.CoInitializeEx(None, 0)  # 监控线程里初始化成 MTA；界面线程已是 STA 时返回「模式不同」，照样能用
    p = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(GUID.of(CLSID_TF_InputProcessorProfiles)), None, 1,
                                ctypes.byref(GUID.of(IID_ITfInputProcessorProfileMgr)), ctypes.byref(p))
    if hr < 0 or not p:
        raise ImeError(f"打不开 TSF（0x{hr & 0xFFFFFFFF:08X}）")
    vtbl = ctypes.cast(ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return p, vtbl


def _call(p, vtbl, idx: int, restype, argtypes, *args):
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])
    return fn(p, *args)


# ITfInputProcessorProfileMgr 的 vtable 位置
_RELEASE, _ACTIVATE, _GET_ACTIVE = 2, 3, 10


def active_profile() -> dict | None:
    """当前会话激活的键盘输入法：{type, langid, clsid, profile, hkl, provider}。
    provider = wechat / pinyin / None（别的输入法或键盘布局）。读不到返回 None。"""
    try:
        p, vtbl = _profile_mgr()
    except ImeError as e:
        log.debug("%s", e)
        return None
    try:
        prof = TF_INPUTPROCESSORPROFILE()
        hr = _call(p, vtbl, _GET_ACTIVE, ctypes.c_long,
                   [ctypes.POINTER(GUID), ctypes.POINTER(TF_INPUTPROCESSORPROFILE)],
                   ctypes.byref(GUID.of(GUID_TFCAT_TIP_KEYBOARD)), ctypes.byref(prof))
        if hr != 0:
            return None
        out = {"type": prof.dwProfileType, "langid": prof.langid, "clsid": prof.clsid.uuid(),
               "profile": prof.guidProfile.uuid(), "hkl": (prof.hkl or 0) & 0xFFFFFFFF, "provider": None}
        if out["type"] == TF_PROFILETYPE_INPUTPROCESSOR and out["langid"] == LANG_ZH_CN:
            for pid, (_, clsid, guid) in PROVIDERS.items():
                if out["clsid"] == clsid and out["profile"] == guid:
                    out["provider"] = pid
        return out
    finally:
        _call(p, vtbl, _RELEASE, wintypes.ULONG, [])


def _activate(ptype: int, langid: int, clsid: uuid.UUID | None, guid: uuid.UUID | None, hkl: int = 0) -> bool:
    p, vtbl = _profile_mgr()
    zero = uuid.UUID(int=0)
    try:
        hr = _call(p, vtbl, _ACTIVATE, ctypes.c_long,
                   [wintypes.DWORD, wintypes.WORD, ctypes.POINTER(GUID), ctypes.POINTER(GUID), wintypes.HKL,
                    wintypes.DWORD],
                   ptype, langid, ctypes.byref(GUID.of(clsid or zero)), ctypes.byref(GUID.of(guid or zero)),
                   hkl or None, TF_IPPMF_FORSESSION)
    finally:
        _call(p, vtbl, _RELEASE, wintypes.ULONG, [])
    return hr == 0


_last_provider: str | None = None  # 上次看到在用的中文输入法：从美式键盘切回中 / 英时激活它


def _ensure_provider() -> tuple[str, bool]:
    """确保当前是支持的中文输入法 → (provider, 原来就是)。
    当前不是：按「上次用过的 → 微信输入法 → 微软拼音」依次尝试激活。都没装抛 ImeSkipped。"""
    global _last_provider
    cur = active_profile()
    if cur and cur["provider"]:
        _last_provider = cur["provider"]
        return cur["provider"], True
    order = [_last_provider] if _last_provider else []
    order += [p for p in PROVIDERS if p not in order]
    for pid in order:
        _, clsid, guid = PROVIDERS[pid]
        if not _activate(TF_PROFILETYPE_INPUTPROCESSOR, LANG_ZH_CN, clsid, guid):
            continue
        cur = active_profile()
        if cur and cur["provider"] == pid:
            _last_provider = pid
            return pid, False
    raise ImeSkipped("没有装微信输入法或微软拼音")


# ------------------------------------------------------------------ 读当前状态
def read_state(top: int | None = None) -> str | None:
    """前台窗口当前的输入状态：zh / en / us / None（别的输入法或读不到）。"""
    global _last_provider
    top = top or user32.GetForegroundWindow()
    if not top:
        return None
    hwnd, tid = focus_window(top)
    if (thread_layout(tid) if tid else 0) == US_LAYOUT:
        return "us"
    prof = active_profile()
    if not (prof and prof["provider"]) or not hwnd:
        return None
    _last_provider = prof["provider"]
    try:
        return "zh" if _is_chinese(prof["provider"], hwnd) else "en"
    except (ImeError, ImeSkipped):
        return None


def provider_name() -> str | None:
    """当前在用的中文输入法名字（界面显示用），不是支持的两种时返回 None。"""
    prof = active_profile() if IS_WINDOWS else None
    return PROVIDERS[prof["provider"]][0] if prof and prof["provider"] else None


# ------------------------------------------------------------------ 切换
def apply(mode: str, top: int | None = None) -> bool:
    """把前台窗口切到 mode。返回 True = 改了，False = 本来就是。失败抛 ImeError，做不了抛 ImeSkipped。"""
    if mode not in IME_MODES:
        raise ValueError(mode)
    top = top or user32.GetForegroundWindow()
    if not top:
        raise ImeSkipped("没有前台窗口")
    t0 = time.perf_counter()
    before = _describe(top)
    try:
        try:
            changed = _apply_us(top) if mode == "us" else _apply_chinese(top, mode == "zh")
        except ImeTimeout as e:
            raise _classify_timeout(top, e) from e
    except (ImeError, ImeSkipped) as e:
        log.info("切 %s %s：%s（%s）%.0fms", mode, "跳过" if isinstance(e, ImeSkipped) else "失败", e, before,
                 (time.perf_counter() - t0) * 1000)
        raise
    if changed:
        log.info("切 %s 成功（之前 %s；之后 %s）%.0fms", mode, before, _describe(top), (time.perf_counter() - t0) * 1000)
    return changed


def _classify_timeout(top: int, e: ImeTimeout) -> Exception:
    """输入法没响应：焦点不在输入框（游戏画面、列表、没有光标）时不算失败，等焦点变化再切；
    真有输入框还不响应才算失败（日志里多数是游戏窗口 / 任务管理器 / Qt 窗口）。"""
    hwnd, tid = focus_window(top)
    if not hwnd or hwnd == top or not has_caret(tid):
        return ImeNoTextBox(f"焦点不在输入框（{e}）")
    return e


def window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def _describe(top: int) -> str:
    """日志用：顶层 / 焦点窗口类名、线程布局、会话输入法、读到的状态。只读。"""
    try:
        hwnd, tid = focus_window(top)
        prof = active_profile()
        state = None
        if hwnd and prof and prof["provider"]:
            try:
                state = "中" if _is_chinese(prof["provider"], hwnd) else "英"
            except (ImeError, ImeSkipped) as e:
                state = f"读不到:{e}"
        return (f"顶层={window_class(top)} 焦点={window_class(hwnd) if hwnd else '无'} 布局={thread_layout(tid):08X} "
                f"输入法={(prof or {}).get('provider') or (prof and hex(prof['hkl'])) or '?'} 状态={state}")
    except Exception as e:  # noqa: BLE001
        return f"描述失败:{e}"


def _target(top: int) -> tuple[int, int]:
    hwnd, tid = focus_window(top)
    if not hwnd:
        raise ImeNoTextBox("前台程序没有可输入的焦点")
    return hwnd, tid


def _post_failed() -> Exception:
    err = ctypes.get_last_error()
    if err == 5:  # 拒绝访问：窗口所属的程序以管理员身份运行，或者已经卡死（系统的 Ghost 替身窗口）
        return ImeRefused("没有权限（这个程序以管理员身份运行）")
    return ImeError(f"发送切换请求失败（{err}）")


def _request_lang(top: int, lang: int) -> bool:
    """让焦点窗口的线程换到某种语言的键盘布局（WM_INPUTLANGCHANGEREQUEST），等读回。
    返回 True = 本来就是。真机发现：窗口切成美式键盘后，TSF 的会话输入法仍报告「微信输入法」，
    只看 TSF 会以为不用换、只切中英文状态，布局却还是美式（12-01 实测 5 次错 4 次）。所以先看线程实际布局。"""
    hwnd, tid = _target(top)
    if thread_layout(tid) & 0xFFFF == lang:
        return True
    hkl = next((h for h in installed_layouts() if h & 0xFFFF == lang), None)
    if hkl is None:
        raise ImeSkipped("没有安装中文（简体）输入法")
    if not user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, hkl):
        raise _post_failed()
    for _ in range(15):
        time.sleep(0.02)
        if thread_layout(tid) & 0xFFFF == lang:
            return False
    raise ImeSlow("换回中文布局后读回不是中文")


def _apply_chinese(top: int, chinese: bool) -> bool:
    lang_ok = _request_lang(top, LANG_ZH_CN)
    provider, was_active = _ensure_provider()
    was_active = was_active and lang_ok  # 刚换过布局：输入法上下文也在重新绑定，要等稳
    # 刚把输入法切过去时，目标线程的输入法上下文还在重新绑定：每次重新找焦点窗口，
    # 连续读到 4 次才算稳（FlowIME 的做法：否则写进旧上下文、或被输入法初始化盖掉）
    stable, changed, last, writes, matched = 0, not was_active, None, 0, False
    for i in range(16):
        if i or not was_active:
            time.sleep(0.025)
        hwnd, tid = _target(top)
        last = _is_chinese(provider, hwnd)
        if last == chinese:
            stable += 1
            matched = True
            if was_active or stable >= 4:
                return changed
            continue
        stable = 0
        if writes >= WRITE_TRIES and not matched:
            # 写了几次一点反应都没有：不是输入法慢，是这个焦点根本不收（日志里 Qt 程序、Bandizip 密码框每次耗 0.4 秒报错）
            if hwnd == top or not has_caret(tid):
                raise ImeNoTextBox("焦点不在输入框")
            raise ImeRefused("这个输入框关掉了输入法（密码框等）")
        now, already = _ensure_provider()
        if now != provider or not already:  # 中途又被换走了：等下一轮，不往旧上下文里写
            provider = now
            continue
        _write_chinese(provider, hwnd, chinese)
        writes += 1
        changed = True
    raise ImeError("写入后读回不一致")


def _apply_us(top: int) -> bool:
    if US_LAYOUT not in installed_layouts():
        raise ImeSkipped("没有安装美式键盘（设置 › 时间和语言 › 语言 › 添加键盘）")
    hwnd, tid = _target(top)
    if thread_layout(tid) == US_LAYOUT:
        return False
    if not user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, US_LAYOUT):
        raise _post_failed()
    for _ in range(10):
        time.sleep(0.02)
        if thread_layout(tid) == US_LAYOUT:
            return True
    raise ImeSlow("切换后读回不是美式键盘")


def snapshot() -> dict | None:
    """切美式键盘前记下当前输入法（会话级），离开场景时 restore 换回去。"""
    return active_profile() if IS_WINDOWS else None


def restore(snap: dict | None, top: int | None = None) -> bool:
    """换回 snapshot 记下的输入法。返回 True = 换了。"""
    if not snap:
        return False
    cur = active_profile()
    if cur and (cur["type"], cur["clsid"], cur["profile"], cur["hkl"]) == \
            (snap["type"], snap["clsid"], snap["profile"], snap["hkl"]):
        top = top or user32.GetForegroundWindow()
        _, tid = focus_window(top) if top else (0, 0)
        if not tid or thread_layout(tid) != US_LAYOUT:
            return False
    top = top or user32.GetForegroundWindow()
    if top and snap["langid"]:
        try:  # 先把窗口线程的布局换回原来的语言（会话输入法可能根本没变，见 _request_lang）
            _request_lang(top, snap["langid"])
        except ImeSkipped:
            pass
    if snap["type"] == TF_PROFILETYPE_INPUTPROCESSOR:
        ok = _activate(snap["type"], snap["langid"], snap["clsid"], snap["profile"])
    else:
        ok = _activate(snap["type"], snap["langid"], None, None, snap["hkl"])
    if not ok:
        raise ImeError("换回原来的输入法失败")
    return True


if __name__ == "__main__":  # 只读诊断：python ime.py
    prof = active_profile()
    print("当前输入法:", prof, provider_name())
    print("已装布局:", [f"{h:08X}" for h in installed_layouts()])
    top = user32.GetForegroundWindow()
    hwnd, tid = focus_window(top)
    print(f"前台 0x{top or 0:X} 焦点 0x{hwnd:X} 线程布局 {thread_layout(tid):08X}")
    print("状态:", read_state(top))
