"""自动认出游戏（思路来自 FlowIME 的 GameplayEligibilityDetector，只读，不碰游戏进程）。

依据（有一条就算游戏，按可靠程度排）：
1. Windows 游戏记录：HKCU\\System\\GameConfigStore\\Children\\*\\MatchedExeFullPath —— Windows / Xbox Game Bar
   自己认出的游戏，非 Steam 目录的游戏也有。启动器（路径里有 \\launcher\\ 等）除外。
2. 进程名 / 安装位置：-Win64-Shipping 这类引擎打包名、已知代号（EXE_ALIASES）、装在 Steam / Epic / Riot 等
   游戏库目录（`mic_test.is_game`，启动器除外）。
3. 独占全屏的 Direct3D 程序（SHQueryUserNotificationState = QUNS_RUNNING_D3D_FULL_SCREEN）。
   普通全屏（浏览器 F11、看视频、演示）不算。

用户可以把误认的程序加进「不是游戏」名单（配置 auto_game.exclude）。
"""
from __future__ import annotations

import logging
import re
import sys
import time

log = logging.getLogger("game")

IS_WINDOWS = sys.platform == "win32"
STORE_TTL = 60.0      # Windows 游戏记录每隔这么久（秒）重读一次（新装的游戏第一次启动后 Windows 才记下）
NEGATIVE_TTL = 10.0   # 判定「不是游戏」的结果缓存多久：游戏刚启动时可能还没进全屏 / 还没被 Windows 记下

REASONS = {"store": "Windows 游戏记录", "name": "进程名 / 游戏库目录", "fullscreen": "独占全屏",
           "title": "窗口标题带帧率"}
# 窗口标题里带帧率读数的多半是游戏（12-07 日志：独立游戏 larp.exe 标题「… 77 fps 13.0 ms/frame」没被认出来）
FPS_TITLE = re.compile(r"(?<![\w.])\d{1,4}(?:\.\d+)?\s*fps(?!\w)|(?<!\w)ms\s*/\s*frame(?!\w)", re.I)


# 标题里常带「60fps」但不是游戏的程序（浏览器标签、播放器、录屏）
NOT_FPS_GAMES = {"chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "360se.exe", "qqbrowser.exe",
                 "potplayermini64.exe", "potplayermini.exe", "vlc.exe", "mpc-hc64.exe", "mpv.exe", "obs64.exe",
                 "bilibili.exe", "explorer.exe", "code.exe", "devenv.exe"}


def fps_title(title: str, exe: str = "") -> bool:
    return bool(title and (exe or "").lower() not in NOT_FPS_GAMES and FPS_TITLE.search(title))


def _norm(path: str) -> str:
    return path.strip().strip('"').replace("/", "\\").rstrip("\\").lower()


def _read_entries() -> list[tuple[str, int]]:
    """Windows 游戏记录：[(exe 完整路径（原样大小写）, 最近玩的时间 FILETIME，没有为 0)]。"""
    if not IS_WINDOWS:
        return []
    import winreg
    out: list[tuple[str, int]] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"System\GameConfigStore\Children")
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, name) as k:
                    v, _ = winreg.QueryValueEx(k, "MatchedExeFullPath")
                    try:
                        last, _ = winreg.QueryValueEx(k, "LastAccessed")
                    except OSError:
                        last = 0
                if isinstance(v, str) and v:
                    out.append((v.strip().strip('"'), int(last or 0)))
            except (OSError, ValueError, TypeError):
                continue
    return out


def _read_store() -> set[str]:
    return {_norm(p) for p, _ in _read_entries()}


# ---------- 游戏库：给「从游戏库新建场景」用（2026-12-08） ----------
# 文件夹名对不上游戏名的（CS2 还装在 Counter-Strike Global Offensive 目录里）
KNOWN_NAMES = {"cs2.exe": "CS2"}
# 不能当场景匹配程序的通用进程（Minecraft 的 java.exe 等：匹配上会把所有 Java 程序都算进去）
GENERIC_EXES = {"java.exe", "javaw.exe", "python.exe", "pythonw.exe", "node.exe", "cmd.exe", "dotnet.exe",
                "explorer.exe", "rundll32.exe", "electron.exe"}
# 取游戏名时跳过的「放游戏的大目录」
LIB_DIRS = {"steamlibrary", "steam", "steam_sw", "steamapps", "common", "games", "game", "program files",
            "program files (x86)", "riot games", "epic games", "xboxgames", "ea games", "ubisoft", "ubisoft game launcher",
            "gog games", "gog galaxy", "wegame", "battle.net", "content", "游戏", "games2"}
_RELEASE_TAIL = re.compile(r"-[A-Za-z0-9]+$")                       # 名字.v1.2-组名 → 去掉 -组名
_VERSION_TAIL = re.compile(r"[ ._]v?\d+(?:[._]\d+)+.*$|[ ._]v\d{3,}.*$", re.I)  # .v1.0.6.2087 / .v20260901
_EXTRA_TAIL = re.compile(r"\s+(?:early access|complete|deluxe edition|goty)$", re.I)


def clean_name(s: str) -> str:
    """目录名 → 游戏名：DAVE.THE.DIVER.v1.0.6.2087 → DAVE THE DIVER；The.Witcher.3.Wild.Hunt.Remastered-Group → The Witcher 3 Wild Hunt Remastered。"""
    s = s.strip()
    dotted = " " not in s and s.count(".") >= 1
    if dotted:
        s = _RELEASE_TAIL.sub("", s)
    s = _VERSION_TAIL.sub("", s)
    if dotted:
        s = s.replace(".", " ").replace("_", " ")
    s = _EXTRA_TAIL.sub("", " ".join(s.split()))
    if " " not in s:  # ForzaHorizon6 → Forza Horizon 6、StarCitizen → Star Citizen
        s = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)", " ", s)
    return s.strip(" -_.")


def game_name(path: str) -> str:
    """从安装路径推游戏名：Steam 的 steamapps\\common\\<名字>；否则从盘符往下第一个不是游戏库大目录的文件夹；
    装在用户目录里的、推不出来的返回空（调用方再用进程名）。"""
    parts = [x for x in path.replace("/", "\\").split("\\") if x]
    low = [x.lower() for x in parts]
    if "common" in low:
        i = low.index("common")
        if i > 0 and low[i - 1] == "steamapps" and i + 1 < len(parts) - 1:
            return clean_name(parts[i + 1])
    if len(parts) < 3 or "users" in low[:2]:
        return ""
    for x in parts[1:-1]:
        if x.lower() not in LIB_DIRS:
            return clean_name(x)
    return ""


def library(entries=None, exists=None) -> list[dict]:
    """Windows 游戏记录里装着的游戏：[{exe（小写进程名）, path, name, last（FILETIME）}]，最近玩过的在前。
    同一进程名只留最近的一条；启动器、通用进程（java 等）、文件已经不在的不列。"""
    import os
    entries = _read_entries() if entries is None else entries
    exists = os.path.isfile if exists is None else exists
    seen: dict[str, dict] = {}
    for path, last in entries:
        exe = path.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        if not exe.endswith(".exe") or exe in GENERIC_EXES or _launcher(_norm(path)) or not exists(path):
            continue
        if exe in seen and seen[exe]["last"] >= last:
            continue
        seen[exe] = {"exe": exe, "path": path, "name": KNOWN_NAMES.get(exe) or game_name(path), "last": last}
    return sorted(seen.values(), key=lambda g: (-g["last"], g["exe"]))


def d3d_fullscreen() -> bool:
    """有独占全屏的 Direct3D 程序在前台。"""
    if not IS_WINDOWS:
        return False
    import ctypes
    state = ctypes.c_int()
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except (OSError, AttributeError):
        return False
    return state.value == 3  # QUNS_RUNNING_D3D_FULL_SCREEN


def _launcher(path: str) -> bool:
    try:
        from mic_test import LAUNCHER_MARKS
    except Exception:  # noqa: BLE001
        LAUNCHER_MARKS = ("\\launcher\\",)
    return any(m in path for m in LAUNCHER_MARKS)


class GameDetector:
    """detect(exe, path) → 原因（store / name / fullscreen）或 None。结果按（进程名, 路径）缓存。"""

    def __init__(self, store_fn=None, fullscreen_fn=None, clock=time.monotonic) -> None:
        self.store_fn = store_fn or _read_store
        self.fullscreen_fn = fullscreen_fn or d3d_fullscreen
        self.clock = clock
        self._store: set[str] = set()
        self._store_at = -1e9
        self._memo: dict[tuple[str, str], tuple[str | None, float]] = {}
        self.exclude: set[str] = set()

    def store(self) -> set[str]:
        now = self.clock()
        if now - self._store_at > STORE_TTL:
            try:
                self._store = self.store_fn()
            except Exception as e:  # noqa: BLE001
                log.debug("读 Windows 游戏记录失败: %s", e)
            self._store_at = now
        return self._store

    def detect(self, exe: str, path: str = "", title: str = "") -> str | None:
        exe = (exe or "").lower()
        if not exe or exe in self.exclude:
            return None
        key, now = (exe, path or ""), self.clock()
        hit = self._memo.get(key)
        if hit and (hit[0] is not None or now - hit[1] < NEGATIVE_TTL) and not (hit[0] is None and fps_title(title, exe)):
            return hit[0]
        reason = self._detect(exe, _norm(path) if path else "")
        if reason is None and fps_title(title, exe) and not (path and _launcher(_norm(path))):
            reason = "title"
        if len(self._memo) > 300:
            self._memo.clear()
        self._memo[key] = (reason, now)
        if reason:
            log.info("认出游戏：%s（%s）", exe, REASONS[reason])
        return reason

    def _detect(self, exe: str, path: str) -> str | None:
        if path and _launcher(path):
            return None
        if path and path in self.store():
            return "store"
        try:
            import mic_test
            if mic_test.is_game(exe, path):
                return "name"
        except Exception:  # noqa: BLE001
            pass
        if self.fullscreen_fn():
            return "fullscreen"
        return None


def process_path(pid: int) -> str:
    """进程的完整路径（读不到返回空字符串，比如以管理员身份运行的程序）。"""
    if not IS_WINDOWS or not pid:
        return ""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        k32.CloseHandle(h)


if __name__ == "__main__":  # 只读诊断：python game_detect.py [进程名 路径]
    d = GameDetector()
    print("Windows 游戏记录", len(d.store()), "个；独占全屏：", d3d_fullscreen())
    if len(sys.argv) > 2:
        print(sys.argv[1], "→", d.detect(sys.argv[1], sys.argv[2]))
