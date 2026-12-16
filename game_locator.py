"""
在本机找已安装游戏的 exe（用于显示程序图标；游戏不需要运行）。全部只读。

查找范围：
  - Steam：所有游戏库（steamapps/libraryfolders.vdf）下的 steamapps/common
  - Epic：C:\\ProgramData\\Epic\\EpicGamesLauncher\\Data\\Manifests\\*.item
  - Windows 安装记录（应用和功能）：Uninstall 注册表里的 InstallLocation / DisplayIcon
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {"_commonredist", "redist", "directx", "vcredist", "__installer", "content", "paks", "movies",
             "shadercache", "localization", "locales", "logs", "crashreports", "$recycle.bin", "node_modules"}
MAX_DEPTH = 6
MAX_ENTRIES = 400_000


def _reg_values(root, path: str, names: tuple[str, ...]) -> list[dict]:
    import winreg
    out = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(root, path, 0, winreg.KEY_READ | view) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    try:
                        with winreg.OpenKey(k, winreg.EnumKey(k, i)) as sub:
                            row = {}
                            for n in names:
                                try:
                                    row[n] = str(winreg.QueryValueEx(sub, n)[0])
                                except OSError:
                                    pass
                            out.append(row)
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def steam_libraries() -> list[Path]:
    if sys.platform != "win32":
        return []
    import winreg
    steam = None
    for root, path, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            with winreg.OpenKey(root, path) as k:
                steam = Path(winreg.QueryValueEx(k, val)[0])
                break
        except OSError:
            continue
    if steam is None:
        return []
    libs = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    try:
        libs += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text("utf-8", "ignore"))]
    except OSError:
        pass
    return [lib / "steamapps" / "common" for lib in dict.fromkeys(libs)]


def epic_installs() -> tuple[list[Path], list[Path]]:
    """(安装目录, 启动 exe)"""
    d = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    roots, exes = [], []
    for f in d.glob("*.item") if d.exists() else []:
        try:
            m = json.loads(f.read_text("utf-8", "ignore"))
        except (OSError, ValueError):
            continue
        loc = m.get("InstallLocation")
        if loc:
            roots.append(Path(loc))
            if m.get("LaunchExecutable"):
                exes.append(Path(loc) / m["LaunchExecutable"])
    return roots, exes


def uninstall_entries() -> tuple[list[Path], list[Path]]:
    """(安装目录, DisplayIcon 指向的 exe)"""
    if sys.platform != "win32":
        return [], []
    import winreg
    rows = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        rows += _reg_values(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                            ("InstallLocation", "DisplayIcon"))
    roots, exes = [], []
    for r in rows:
        loc = (r.get("InstallLocation") or "").strip().strip('"')
        if loc and len(loc) > 3:  # 跳过 C:\ 之类的根目录
            roots.append(Path(loc))
        icon = (r.get("DisplayIcon") or "").strip().strip('"').split(",")[0].strip('"')
        if icon.lower().endswith(".exe"):
            exes.append(Path(icon))
    return roots, exes


def find_exes(wanted: set[str], roots: list[Path], hints: list[Path] = (),
              max_depth: int = MAX_DEPTH, max_entries: int = MAX_ENTRIES) -> dict[str, str]:
    """在 roots 下按文件名找 exe（不区分大小写）。先看 hints（注册表 / 清单里直接给出的 exe）。"""
    wanted = {w.lower() for w in wanted}
    found: dict[str, str] = {}
    for h in hints:
        n = h.name.lower()
        if n in wanted and n not in found and h.exists():
            found[n] = str(h)
    seen_roots: set[str] = set()
    budget = [max_entries]
    for root in roots:
        if wanted <= found.keys() or budget[0] <= 0:
            break
        key = str(root).lower().rstrip("\\/")
        if key in seen_roots or not root.is_dir():
            continue
        seen_roots.add(key)
        _walk(root, wanted, found, 0, max_depth, budget)
    return found


def _walk(d: Path, wanted: set[str], found: dict, depth: int, max_depth: int, budget: list[int]) -> None:
    if depth > max_depth or budget[0] <= 0 or wanted <= found.keys():
        return
    try:
        it = list(os.scandir(d))
    except OSError:
        return
    budget[0] -= len(it)
    subdirs = []
    for e in it:
        try:
            if e.is_file(follow_symlinks=False):
                n = e.name.lower()
                if n in wanted and n not in found:
                    found[n] = e.path
            elif e.is_dir(follow_symlinks=False) and e.name.lower() not in SKIP_DIRS:
                subdirs.append(e.path)
        except OSError:
            continue
    for sd in subdirs:
        _walk(Path(sd), wanted, found, depth + 1, max_depth, budget)


def locate(wanted: set[str]) -> dict[str, str]:
    """在 Steam / Epic / Windows 安装记录里找这些 exe。返回 {进程名: 路径}。"""
    if not wanted:
        return {}
    e_roots, e_exes = epic_installs()
    u_roots, u_exes = uninstall_entries()
    roots = steam_libraries() + e_roots + u_roots
    return find_exes(wanted, roots, hints=e_exes + u_exes)
