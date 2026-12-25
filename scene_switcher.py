"""
根据前台程序自动切换鼠标轮询率 / 指针设置 / 键盘设置。

用法:
    python scene_switcher.py                      # 正常运行（Windows）
    python scene_switcher.py -c my.toml           # 指定配置文件
    python scene_switcher.py --dry-run            # 只打印，不改系统设置
    python scene_switcher.py --simulate cs2.exe code.exe   # 模拟前台程序序列，用于测试配置

退出 (Ctrl+C) 时会把系统设置恢复为启动前的状态。
只依赖 Python 3.11+ 标准库。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import device_caps as caps

log = logging.getLogger("scene")

IS_WINDOWS = sys.platform == "win32"
SETTING_KEYS = ("polling_rate", "dpi", "mouse_speed", "enhance_pointer_precision",
                "key_repeat_delay", "key_repeat_speed", "block_win_key", "noise_mode", "sonar_configs",
                "sonar_by_process", "sonar_auto_match", *caps.profile_keys(), "mic_monitor_mix", "mic_auto_level", "mic_gain", "mic_high_pass",
                "mic_limiter", "mic_compressor", "mic_denoiser", "mic_playback", "mic_tone", "mic_popper",
                "mic_reverb_type", "mic_reverb_intensity", "mic_reverb_output", "mic_reverb_monitor",
                "ime_mode")
DPI_MIN, DPI_MAX = 100, 32000
DPI_ORIGINAL = "original"   # apply 内部用：场景没设 DPI 而之前改过 → 恢复每只鼠标原来的值
# 还没写回的原值（鼠标休眠 / 没插时暂停、退出）存在这个文件里，下次启动接着写回；界面启动时设成数据目录里的文件
RESTORE_FILE: Path | None = None
# 场景字段 → Shure MV7+ 的设置项（shure_mv7.FEATURES 的名字）。只放真机验证过写入的项
# 场景字段 → (MV7+ 设置项, 场景值→设备值, 设备值→场景值, 演示时的启动值)。只放真机验证过写入的项
MIC_HIGH_PASS = {0: 0, 75: 1, 150: 2}          # 低切：关 / 75 Hz / 150 Hz
MIC_COMPRESSOR = ("off", "light", "medium", "heavy")
MIC_REVERB_TYPES = ("plate", "hall", "studio")   # 设备值 0 / 1 / 2
_b2i = lambda v: int(bool(v))  # noqa: E731
MIC_KEYS = {
    "mic_monitor_mix": ("monitor_mix", int, int, 85),
    "mic_auto_level": ("auto_level", lambda v: int(bool(v)), bool, False),
    "mic_gain": ("gain", lambda v: round(float(v) * 100), lambda r: r / 100, 14.5),  # dB，0~36，步进 0.5
    "mic_high_pass": ("high_pass", MIC_HIGH_PASS.__getitem__, {b: a for a, b in MIC_HIGH_PASS.items()}.get, 75),
    "mic_limiter": ("limiter", lambda v: int(bool(v)), bool, True),
    "mic_compressor": ("compressor", MIC_COMPRESSOR.index, lambda r: MIC_COMPRESSOR[r], "medium"),
    "mic_denoiser": ("denoiser", lambda v: int(bool(v)), bool, True),
    "mic_playback": ("playback", int, int, 100),            # 监听里电脑声音的音量 0~100
    "mic_tone": ("tone", int, int, 0),                      # 音色 -100（暗）~ +100（亮），步进 10
    "mic_popper": ("popper", _b2i, bool, True),             # 数字防喷罩
    # 混响：类型 / 强度先写，再开到输出 / 耳机监听（按 MIC_KEYS 顺序写）
    "mic_reverb_type": ("reverb_type", MIC_REVERB_TYPES.index, lambda r: MIC_REVERB_TYPES[r], "studio"),
    "mic_reverb_intensity": ("reverb_intensity", int, int, 30),
    "mic_reverb_output": ("reverb_output", _b2i, bool, False),   # 别人听到的 / 录下来的声音带混响
    "mic_reverb_monitor": ("reverb_monitor", _b2i, bool, False),  # 只在 MV7+ 耳机口里听到
}
# 写入顺序：先关 / 开自动电平，再写手动增益（自动电平开着时手动增益不起作用，不写）
MIC_ORDER = ("mic_auto_level", "mic_gain", "mic_compressor", "mic_limiter")
# Shure 官方说明：压缩器、限幅器和手动增益只在手动模式下可用；自动电平开着时这几项不写
MIC_MANUAL_ONLY = ("mic_gain", "mic_compressor", "mic_limiter")


def mic_write_order(values: dict) -> list[str]:
    """要写的麦克风设置项 → 写入顺序。
    最终是手动：先关自动电平，再写增益 / 压缩器 / 限幅器；最终是自动电平：先在手动下写好压缩器 / 限幅器，最后开自动电平（增益不写）。"""
    keys = [k for k in values if k in MIC_KEYS]
    if values.get("mic_auto_level") is True:
        rest = [k for k in keys if k not in ("mic_auto_level", "mic_gain")]
        return rest + (["mic_auto_level"] if "mic_auto_level" in keys else [])
    first = [k for k in MIC_ORDER if k in keys]
    return first + [k for k in keys if k not in MIC_ORDER]


def write_mic(key: str, value) -> None:
    """写一项麦克风设置（场景值 → 设备值，写后读回）。没插抛 Skipped，其他错误抛 OSError。"""
    import shure_mv7
    feature, to_dev, *_ = MIC_KEYS[key]
    try:
        shure_mv7.set_feature(feature, to_dev(value))
    except shure_mv7.Mv7Error as e:
        if "未找到" in str(e):
            raise Skipped(str(e)) from e
        raise OSError(e) from e
    except Skipped:
        raise
    except Exception as e:  # noqa: BLE001  HID 打开失败等
        raise OSError(e) from e


def apply_mic_settings(values: dict) -> list[dict]:
    """（监控暂停时）直接把全局麦克风设置写进麦克风。返回 [{key, new, ok, error}]。"""
    out = []
    for k in mic_write_order(values):
        try:
            write_mic(k, values[k])
            out.append({"key": k, "new": values[k], "ok": True, "error": None})
        except Skipped as e:
            out.append({"key": k, "new": values[k], "ok": False, "error": str(e), "skipped": True})
            break  # 麦克风没插：后面的也不用试了
        except OSError as e:
            out.append({"key": k, "new": values[k], "ok": False, "error": str(e)})
    return out
# 这两项不是直接写入设备的设置，只用来决定 sonar_configs 的「游戏」通道
PER_PROGRAM_KEYS = ("sonar_by_process", "sonar_auto_match")
SONAR_GAME_CHANNEL = "game"
NOISE_MODES = caps.NOISE_MODES
IME_MODES = ("zh", "en", "us")  # 输入法：中文 / 英文 / 美式键盘（ime.py）


class Skipped(Exception):
    """设备不在线等情况：这次跳过，不算失败，下次切换时再试。"""


# ============================================================
#  配置
# ============================================================
@dataclass
class Scene:
    name: str
    processes: set[str] = field(default_factory=set)
    title_regex: re.Pattern | None = None
    settings: dict = field(default_factory=dict)
    disabled: bool = False  # 临时停用：不参与匹配，设置保留

    def matches(self, exe: str, title: str) -> bool:
        if exe.lower() in self.processes:
            return True
        return bool(self.title_regex and self.title_regex.search(title or ""))


@dataclass
class Config:
    poll_interval: float
    stable_ticks: int
    polling_backend: str
    polling_command: str
    supported_rates: list[int]
    default: Scene
    scenes: list[Scene]
    auto_game: Scene | None = None          # 「游戏（自动识别）」：没配上场景、但认出是游戏的程序用它
    game_exclude: set[str] = field(default_factory=set)  # 用户标记「不是游戏」的进程名

    def all_scenes(self) -> list[Scene]:
        """所有可能用到的场景：默认 + 用户的 + 「游戏（自动识别）」。记原始状态要看全，漏了哪个，离开它时就恢复不了。"""
        return [self.default, *self.scenes, *([self.auto_game] if self.auto_game is not None else [])]

    def match(self, exe: str, title: str) -> Scene:
        for s in self.scenes:
            if not s.disabled and s.matches(exe, title):
                return s
        return self.default


def _validate(name: str, d: dict) -> dict:
    out = {}
    for k in SETTING_KEYS:
        if k not in d:
            continue
        v = d[k]
        if k == "mouse_speed" and not 1 <= int(v) <= 20:
            raise ValueError(f"[{name}] mouse_speed 必须在 1-20 之间")
        if k == "key_repeat_delay" and not 0 <= int(v) <= 3:
            raise ValueError(f"[{name}] key_repeat_delay 必须在 0-3 之间")
        if k == "key_repeat_speed" and not 0 <= int(v) <= 31:
            raise ValueError(f"[{name}] key_repeat_speed 必须在 0-31 之间")
        if k == "sonar_configs":
            if not isinstance(v, dict) or not all(isinstance(a, str) and isinstance(b, str) for a, b in v.items()):
                raise ValueError(f"[{name}] sonar_configs 必须是 {{通道 = 配置ID}} 的表")
            v = {a: b for a, b in v.items() if b}
            if not v:
                continue
        if k == "sonar_by_process":
            if not isinstance(v, dict) or not all(isinstance(a, str) and isinstance(b, str) for a, b in v.items()):
                raise ValueError(f"[{name}] sonar_by_process 必须是 {{进程名 = 配置ID}} 的表")
            v = {a.lower(): b for a, b in v.items() if b}
            if not v:
                continue
        if k == "sonar_auto_match":
            v = bool(v)
            if not v:
                continue
        if k == "dpi":  # 鼠标当前档的 DPI（Pulsar / 龙鳞各自取最接近的可设值）
            if isinstance(v, bool) or not isinstance(v, int) or not DPI_MIN <= v <= DPI_MAX:
                raise ValueError(f"[{name}] dpi 必须是 {DPI_MIN}-{DPI_MAX}")
        prof = caps.profile(k)  # 板载配置（键盘 / 手柄），见 device_caps.PROFILES
        if prof is not None and (bad := prof.check(v)):
            raise ValueError(f"[{name}] {bad}")
        if k == "mic_monitor_mix":  # Shure MV7+ 监听里自己声音的比例，0~100
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
                raise ValueError(f"[{name}] mic_monitor_mix 必须是 0-100")
        if k in ("mic_playback", "mic_reverb_intensity"):
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
                raise ValueError(f"[{name}] {k} 必须是 0-100")
        if k == "mic_tone":
            if isinstance(v, bool) or not isinstance(v, int) or not -100 <= v <= 100 or v % 10:
                raise ValueError(f"[{name}] mic_tone 必须是 -100 ~ 100，步进 10")
        if k == "mic_reverb_type" and v not in MIC_REVERB_TYPES:
            raise ValueError(f"[{name}] mic_reverb_type 必须是 {'/'.join(MIC_REVERB_TYPES)} 之一")
        if k in ("mic_auto_level", "mic_limiter", "mic_denoiser", "mic_popper", "mic_reverb_output",
                 "mic_reverb_monitor") and not isinstance(v, bool):
            raise ValueError(f"[{name}] {k} 必须是 true / false")
        if k == "mic_gain":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 36 or v * 2 != int(v * 2):
                raise ValueError(f"[{name}] mic_gain 必须是 0-36 dB，步进 0.5")
        if k == "mic_high_pass" and (isinstance(v, bool) or v not in MIC_HIGH_PASS):
            raise ValueError(f"[{name}] mic_high_pass 必须是 0 / 75 / 150")
        if k == "mic_compressor" and v not in MIC_COMPRESSOR:
            raise ValueError(f"[{name}] mic_compressor 必须是 {'/'.join(MIC_COMPRESSOR)} 之一")
        if k == "ime_mode" and v not in IME_MODES:
            raise ValueError(f"[{name}] ime_mode 必须是 {'/'.join(IME_MODES)} 之一")
        if k == "noise_mode" and v not in NOISE_MODES:
            raise ValueError(f"[{name}] noise_mode 必须是 {'/'.join(NOISE_MODES)} 之一")
        out[k] = v
    unknown = set(d) - set(SETTING_KEYS) - {"name", "processes", "title_regex", "disabled"}
    if unknown:
        log.warning("[%s] 忽略未知字段: %s", name, ", ".join(sorted(unknown)))
    return out


def _norm(t: str) -> str:
    return "".join(ch for ch in (t or "").lower() if ch.isalnum())


# 进程名和游戏名对不上的（开发代号）：进程名（去掉 .exe、只留字母数字）→ 游戏名
EXE_ALIASES = {"pioneergame": "arc raiders", "tslgame": "pubg battlegrounds", "r5apex": "apex legends",
               "r5apexdx12": "apex legends", "gta5": "gta v", "gta5enhanced": "gta v", "eldenring": "elden ring",
               "rainbowsix": "rainbow six siege", "rainbowsixvulkan": "rainbow six siege", "eft": "escape from tarkov",
               "escapefromtarkov": "escape from tarkov", "fortniteclientwin64shipping": "fortnite",
               "marvelwin64shipping": "marvel rivals", "hunt": "hunt showdown", "destiny2": "destiny 2"}
# 引擎 / 平台加在进程名后面的通用后缀（VALORANT-Win64-Shipping → valorant，DeltaForceClient-Win64-Shipping → deltaforce）
EXE_SUFFIXES = ("win64shipping", "shipping", "win64", "x64", "dx12", "dx11", "client", "launcher", "game")


def exe_game_key(exe: str) -> str:
    """进程名 → 用来和 Sonar 配置名比较的游戏名（只留字母数字、小写）。"""
    stem = exe[:-4] if exe.lower().endswith(".exe") else exe
    n = _norm(stem)
    if n in EXE_ALIASES:
        return _norm(EXE_ALIASES[n])
    changed = True
    while changed:
        changed = False
        for suf in EXE_SUFFIXES:
            if n.endswith(suf) and len(n) - len(suf) >= 3:
                n, changed = n[:-len(suf)], True
    return _norm(EXE_ALIASES.get(n, n))


def match_sonar_config(configs: list[dict], title: str, exe: str = "") -> str | None:
    """配置名和窗口标题 / 进程名对上就算匹配，取名字最长的；忽略 Default 等通用预设。按单词边界比较：
    · 配置名整段出现在标题里（「Overwatch」↔「Overwatch 2」）；
    · 标题 / 游戏名是配置名开头的几个词（「VALORANT」↔「Valorant Pro Preset」）——不会把 steam 配到「…Esports Team」。
    进程名先换成游戏名（去掉 -Win64-Shipping 这类后缀、开发代号查 EXE_ALIASES）：游戏刚启动时窗口标题常常还是空的。"""
    tw = _words(title)
    exe_keys = [k for k in dict.fromkeys((exe_game_key(exe), _norm(exe[:-4] if exe.lower().endswith(".exe") else exe)))
                if len(k) >= 3] if exe else []
    t = "".join(tw)
    best = None
    for c in configs:
        if c.get("vad") != SONAR_GAME_CHANNEL:
            continue
        nw = _words(c.get("name", ""))
        n = "".join(nw)
        if len(n) < 3 or n in ("default", "flat", "默认"):
            continue
        heads = {"".join(nw[:i]) for i in range(1, len(nw) + 1)}
        hit = (_covers(tw, n) or (len(t) >= 3 and t in heads)
               or any(k in heads or (len(n) >= 4 and n in k) for k in exe_keys))
        if hit and (best is None or len(n) > len(_norm(best["name"]))):
            best = c
    return best["id"] if best else None


def _words(t: str) -> list[str]:
    return re.findall(r"[^\W_]+", (t or "").lower())


def _covers(words: list[str], n: str) -> bool:
    """n 是不是 words 里连续几个词连起来。"""
    for i in range(len(words)):
        acc = ""
        for w in words[i:]:
            acc += w
            if acc == n:
                return True
            if len(acc) >= len(n):
                break
    return False


def _merge(base: dict, over: dict) -> dict:
    out = {**base, **over}
    if "sonar_configs" in base and "sonar_configs" in over:
        out["sonar_configs"] = {**base["sonar_configs"], **over["sonar_configs"]}
    return out


def load_raw(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_config(path: Path) -> Config:
    return parse_config(load_raw(path))


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        if "'" not in v and "\n" not in v and "\r" not in v:
            return "'" + v + "'"  # 字面量字符串，Windows 路径里的反斜杠不用转义
        return json.dumps(v, ensure_ascii=False)  # JSON 字符串转义与 TOML 基本字符串兼容
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):  # 内联表：{ key = value, ... }（鼠标名字、款式绑定等）
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_value(x)}" for k, x in v.items()) + "}"
    raise TypeError(f"不支持的类型: {type(v)}")


def _toml_key(k) -> str:
    k = str(k)
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def dump_config(raw: dict) -> str:
    """把配置 dict 写成 TOML（只支持本程序用到的结构：顶层键、表、表数组）。"""
    lines = ["# 场景自动切换配置（由程序生成，可手动编辑）", ""]
    tables = {k: v for k, v in raw.items() if isinstance(v, dict)}
    arrays = {k: v for k, v in raw.items() if isinstance(v, list) and v and isinstance(v[0], dict)}
    for k, v in raw.items():
        if k not in tables and k not in arrays:
            lines.append(f"{k} = {_toml_value(v)}")
    for name, t in tables.items():
        lines += ["", f"[{name}]"] + [f"{k} = {_toml_value(v)}" for k, v in t.items()]
    for name, arr in arrays.items():
        for t in arr:
            lines += ["", f"[[{name}]]"] + [f"{k} = {_toml_value(v)}" for k, v in t.items()]
    return "\n".join(lines) + "\n"


def save_raw(path: Path, raw: dict) -> None:
    text = dump_config(raw)
    parse_config(tomllib.loads(text))  # 写之前先校验一遍
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


# ---------- 配置备份：每天第一次保存前留一份，恢复前也留一份 ----------
BACKUP_KEEP_DAYS = 14   # 每日备份保留几份
BACKUP_KEEP_MANUAL = 5  # 「恢复前」备份保留几份


def backup_daily(config: Path, folder: Path, today: str | None = None) -> Path | None:
    """今天还没备份过：把现在的 config.toml 复制成 backups/config-YYYY-MM-DD.toml（是「今天第一次改之前」的样子）。
    返回新备份的路径；已经备份过 / 还没有配置文件时返回 None。顺带删掉超出保留份数的旧备份。"""
    if not config.exists():
        return None
    today = today or time.strftime("%Y-%m-%d")
    dst = folder / f"config-{today}.toml"
    if dst.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(config, dst)
    prune_backups(folder)
    return dst


def backup_now(config: Path, folder: Path, tag: str = "恢复前", stamp: str | None = None) -> Path | None:
    """马上备份一份（恢复到某天之前用）：backups/config-YYYY-MM-DD-HHMMSS-恢复前.toml。"""
    if not config.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / f"config-{stamp or time.strftime('%Y-%m-%d-%H%M%S')}-{tag}.toml"
    shutil.copyfile(config, dst)
    prune_backups(folder)
    return dst


def list_backups(folder: Path) -> list[dict]:
    """备份列表，新的在前：[{"path", "date": "2026-11-30", "time": "21:30" 或 "", "tag": "" / "恢复前"}]。"""
    out = []
    for p in folder.glob("config-*.toml") if folder.is_dir() else []:
        m = re.fullmatch(r"config-(\d{4}-\d{2}-\d{2})(?:-(\d{2})(\d{2})(\d{2})-(.+))?\.toml", p.name)
        if m:
            out.append({"path": p, "date": m[1], "time": f"{m[2]}:{m[3]}" if m[2] else "",
                        "tag": m[5] or "", "key": p.stem})
    # 每日备份是「当天第一次改之前」：同一天里排在「恢复前」备份后面
    return sorted(out, key=lambda b: (b["date"], b["time"] or "00:00"), reverse=True)


def prune_backups(folder: Path) -> None:
    items = list_backups(folder)
    daily = [b for b in items if not b["tag"]]
    manual = [b for b in items if b["tag"]]
    for b in daily[BACKUP_KEEP_DAYS:] + manual[BACKUP_KEEP_MANUAL:]:
        try:
            b["path"].unlink()
        except OSError:
            pass


AUTO_GAME_NAME = "游戏（自动识别）"
AUTO_GAME_META = ("enabled", "exclude")  # auto_game 表里不是设置项的字段


def parse_config(raw: dict) -> Config:
    polling = raw.get("polling", {})
    default = Scene("默认", settings=_validate("default", raw.get("default", {})))
    scenes = []
    for s in raw.get("scene", []):
        name = s.get("name", f"场景{len(scenes) + 1}")
        scenes.append(Scene(
            name=name,
            processes={p.lower() for p in s.get("processes", [])},
            title_regex=re.compile(s["title_regex"]) if s.get("title_regex") else None,
            # 场景里没写的字段继承 default（Sonar 按通道合并）
            settings=_merge(default.settings, _validate(name, s)),
            disabled=bool(s.get("disabled")),
        ))
    ag = raw.get("auto_game") or {}
    auto_game = None
    if ag.get("enabled", True):  # 没写 = 开着；没设置的项跟随默认，所以对没改过的用户没有影响
        own = {k: v for k, v in ag.items() if k not in AUTO_GAME_META}
        auto_game = Scene(AUTO_GAME_NAME, settings=_merge(default.settings, _validate(AUTO_GAME_NAME, own)))
    return Config(
        auto_game=auto_game,
        game_exclude={str(e).lower() for e in ag.get("exclude", [])},
        poll_interval=float(raw.get("poll_interval", 0.5)),
        stable_ticks=max(1, int(raw.get("stable_ticks", 2))),
        polling_backend=polling.get("backend", "none"),
        polling_command=polling.get("command", ""),
        supported_rates=sorted(polling.get("supported_rates", [125, 250, 500, 1000])),
        default=default,
        scenes=scenes,
    )


# ============================================================
#  Windows API
# ============================================================
if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    SPI_GETMOUSE, SPI_SETMOUSE = 0x0003, 0x0004
    SPI_GETKEYBOARDSPEED, SPI_SETKEYBOARDSPEED = 0x000A, 0x000B
    SPI_GETKEYBOARDDELAY, SPI_SETKEYBOARDDELAY = 0x0016, 0x0017
    SPI_GETMOUSESPEED, SPI_SETMOUSESPEED = 0x0070, 0x0071
    SPIF_SENDCHANGE = 0x02  # 不写 SPIF_UPDATEINIFILE：只改当前会话，重启/注销后自动恢复

    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT,
                                             ctypes.c_void_p, wintypes.UINT]
    user32.SystemParametersInfoW.restype = wintypes.BOOL

    LRESULT = ctypes.c_ssize_t
    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                    wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                    ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    def _spi(action: int, ui: int = 0, pv=None) -> None:
        if not user32.SystemParametersInfoW(action, ui, pv, SPIF_SENDCHANGE):
            raise ctypes.WinError(ctypes.get_last_error())

    def _spi_get_uint(action: int) -> int:
        v = wintypes.UINT()
        if not user32.SystemParametersInfoW(action, 0, ctypes.byref(v), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return v.value

    def get_foreground() -> tuple[str, str, int]:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", "", 0
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return "", title, pid.value  # 以管理员权限运行的程序，需要本程序也用管理员运行
        try:
            size = wintypes.DWORD(1024)
            path = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
                return "", title, pid.value
            return Path(path.value).name.lower(), title, pid.value
        finally:
            kernel32.CloseHandle(h)


# ============================================================
#  Win 键屏蔽（低级键盘钩子，需在独立线程跑消息循环）
# ============================================================
class WinKeyBlocker:
    VK_LWIN, VK_RWIN = 0x5B, 0x5C

    def __init__(self) -> None:
        self.enabled = False
        self._thread_id = 0
        self._proc = None  # 保持引用，防止回调被 GC
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="winkey-hook").start()
        self._ready.wait(2)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()

        def proc(n_code, w_param, l_param):
            if n_code == 0 and self.enabled:
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if kb.vkCode in (self.VK_LWIN, self.VK_RWIN):
                    return 1  # 吞掉按键
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        self._proc = HOOKPROC(proc)
        hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        self._ready.set()
        if not hook:
            log.error("安装键盘钩子失败，Win 键屏蔽不可用")
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(hook)

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT


class ForegroundHook:
    """前台窗口一换就通知（EVENT_SYSTEM_FOREGROUND），监控线程不用干等下一次轮询。
    只收通知、不改任何东西；out-of-context 钩子，不注入别的进程。"""
    EVENT_SYSTEM_FOREGROUND = 0x0003
    EVENT_SYSTEM_MINIMIZEEND = 0x0017
    EVENT_OBJECT_FOCUS = 0x8005

    def __init__(self, on_change, on_focus=None) -> None:
        self._thread_id = 0
        self._proc = self._fproc = None
        self._on_change = on_change
        self._on_focus = on_focus  # on_focus(hwnd)：任何窗口里焦点换了（点进输入框）；调用方自己快速过滤
        threading.Thread(target=self._run, daemon=True, name="fg-hook").start()

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        proto = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                   wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

        def proc(*_):
            try:
                self._on_change()
            except Exception:  # noqa: BLE001
                pass

        self._proc = proto(proc)
        user32.SetWinEventHook.restype = wintypes.HANDLE
        user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, proto,
                                           wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        hook = user32.SetWinEventHook(self.EVENT_SYSTEM_FOREGROUND, self.EVENT_SYSTEM_FOREGROUND, None,
                                      self._proc, 0, 0, 0)  # WINEVENT_OUTOFCONTEXT
        hook2 = user32.SetWinEventHook(self.EVENT_SYSTEM_MINIMIZEEND, self.EVENT_SYSTEM_MINIMIZEEND, None,
                                       self._proc, 0, 0, 0)
        hook3 = None
        if self._on_focus is not None:
            def fproc(_h, _e, hwnd, *_):
                try:
                    self._on_focus(hwnd or 0)
                except Exception:  # noqa: BLE001
                    pass
            self._fproc = proto(fproc)
            hook3 = user32.SetWinEventHook(self.EVENT_OBJECT_FOCUS, self.EVENT_OBJECT_FOCUS, None,
                                           self._fproc, 0, 0, 0)
        if not hook:
            log.info("前台窗口通知不可用，只靠轮询")
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWinEvent(hook)
        for h in (hook2, hook3):
            if h:
                user32.UnhookWinEvent(h)

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT


# ============================================================
#  设置应用器
# ============================================================
def _native_razer_key(k: str) -> bool:
    """通用驱动记下的「1532:00d4:…」：这只雷蛇后来成了正式支持（随场景写，暂停时回默认场景），原值不用再恢复。"""
    try:
        import razer_hid
        vid, pid = k.split(":")[:2]
        return int(vid, 16) == razer_hid.VID and int(pid, 16) in razer_hid.NATIVE_MODELS
    except (ValueError, ImportError):
        return False


class Applier:
    def __init__(self, cfg: Config, dry_run: bool) -> None:
        self.cfg = cfg
        self.dry_run = dry_run or not IS_WINDOWS
        self.current: dict = {}
        self._skip_logged: dict = {}
        self.polling_pending: int | None = None  # 有鼠标休眠没设上：等它醒来再补
        self.polling_cap: int | None = None      # 低电量时轮询率上限（None = 不限）
        self.last_sonar_changed: dict = {}
        self.original: dict = {}
        self.blocker = None
        # 场景没写的指针设置 → 用启动前用户自己的设置（不擅自修改）
        self.baseline: dict = {"mouse_speed": 10, "enhance_pointer_precision": True}
        if not self.dry_run:
            self.original = self._snapshot()
            self.baseline = {"mouse_speed": self.original["mouse_speed"],
                             "enhance_pointer_precision": self.original["mouse_accel"][2] != 0}
            if any("block_win_key" in sc.settings for sc in cfg.all_scenes()):
                self.blocker = WinKeyBlocker()  # 只有用到屏蔽 Win 键时才装键盘钩子
            log.info("已记录原始设置: %s", self.original)
        self.current.update(self.baseline)  # 指针设置：当前系统就是这些值
        self._load_restore()
        self.capture_baseline(cfg)
        # 记下麦克风在不在：之后插上时（WM_DEVICECHANGE）才知道是「刚插上」
        self._mic_seen = True if self.dry_run else self._mic_present()

    def capture_baseline(self, cfg: Config) -> None:
        """记下设备「启动时 / 第一次用到时」的状态，离开场景时恢复成它。
        只补还没记过的项：配置改动后（自动保存）新用到的设备项也能恢复，已记过的不覆盖。"""
        scenes = cfg.all_scenes()
        if not self.dry_run and self.blocker is None and any("block_win_key" in sc.settings for sc in scenes):
            self.blocker = WinKeyBlocker()
        new: dict = {}
        tried = self.__dict__.setdefault("_baseline_tried", set())  # 读不到的项只试一次（设备没插 / GG 没开）
        vads = {v for sc in scenes for v in sc.settings.get("sonar_configs", {})}
        if any(sc.settings.get(k) for sc in scenes for k in PER_PROGRAM_KEYS):
            vads.add(SONAR_GAME_CHANNEL)  # 按程序切换的是「游戏」通道，离开时也要恢复它
        vads -= set(self.baseline.get("sonar_configs", {})) | {x[1] for x in tried if x[0] == "sonar"}
        tried |= {("sonar", v) for v in vads}
        if vads:
            base = {v: "id-original" for v in vads} if self.dry_run else self._read_sonar(vads)
            if base:  # 离开场景后恢复成启动时的 Sonar 配置
                merged = {**self.baseline.get("sonar_configs", {}), **base}
                self.baseline["sonar_configs"] = merged
                new["sonar_configs"] = merged
        for key, demo, read in (("noise_mode", "transparency", self._read_noise_mode),
                                *((p.key, 1, lambda p=p: self._read_profile(p)) for p in caps.PROFILES),
                                ("key_repeat_delay", 1, lambda: self.original.get("key_repeat_delay")),
                                ("key_repeat_speed", 31, lambda: self.original.get("key_repeat_speed")),
                                ("block_win_key", False, lambda: False),
                                *((k, spec[3], lambda k=k: self._read_mic(k)) for k, spec in MIC_KEYS.items())):
            if key in self.baseline or key in tried or not any(key in sc.settings for sc in scenes):
                continue
            tried.add(key)
            v = demo if self.dry_run else read()
            if v is not None:  # 麦克风监听可以是 0
                self.baseline[key] = new[key] = v
        for k, v in new.items():  # 设备现在就是这些值，不需要写入
            if k == "sonar_configs":
                self.current[k] = {**v, **(self.current.get(k) or {})}
            else:
                self.current.setdefault(k, v)

    def device_changed(self, cfg: Config) -> bool:
        """插拔了设备（WM_DEVICECHANGE）。返回 True 表示有新东西要应用：
        - 启动时没读到原始状态的设备项（设备当时没插）再读一次，离开场景才能恢复；
        - Shure MV7+ 从没插变成插上：本场景的麦克风设置按设备实际值重写（相同的不写）。"""
        tried = self.__dict__.setdefault("_baseline_tried", set())
        before = set(self.baseline)
        tried -= {k for k in tried if isinstance(k, str) and k not in self.baseline}
        mic_now = True if self.dry_run else self._mic_present()
        mic_back = mic_now and getattr(self, "_mic_seen", None) is False
        self._mic_seen = mic_now
        pad_back = False
        if any("pad_profile" in sc.settings for sc in cfg.all_scenes()):
            pad_now = True if self.dry_run else self._pad_present()
            if pad_now is not None:  # 问不到时不算变化
                pad_back = pad_now and getattr(self, "_pad_seen", None) is False
                self._pad_seen = pad_now
        self.capture_baseline(cfg)
        if mic_back:
            for k in MIC_KEYS:
                if k in before:  # 拔掉期间设备可能变了：忘掉「当前值」，下次应用时以设备实际值为准
                    self.current.pop(k, None)
        if pad_back:  # 手柄关机期间可能在手柄上换过配置：以手柄实际为准（相同的不写）
            self.current.pop("pad_profile", None)
        return mic_back or pad_back or set(self.baseline) != before

    @staticmethod
    def _mic_present() -> bool:
        try:
            import shure_mv7
            return shure_mv7.find() is not None
        except Exception:  # noqa: BLE001
            return False

    _game_cfg: str | None = None

    def _sync_sonar(self, vads: set[str]) -> None:
        """场景要切 Sonar 配置时，先读 Sonar 实际选中的：
        · Presto 启动时 GG 还没开（开机自启常见），没记下原来的配置 → 现在补记，离开场景才能恢复；
        · 用户在 GG 里手动换过配置 → 以实际为准，不会因为「上次切过」就跳过。"""
        real = self._read_sonar(vads)
        if not real:
            return
        base = self.baseline.get("sonar_configs", {})
        missing = {v: i for v, i in real.items() if v not in base}
        if missing:
            self.baseline["sonar_configs"] = {**base, **missing}
            log.info("补记 Sonar 原来的配置（离开场景时恢复）: %s", missing)
        self.current["sonar_configs"] = {**self.current.get("sonar_configs", {}), **real}

    @staticmethod
    def _read_sonar(vads: set[str]) -> dict | None:
        try:
            import sonar
            cur = sonar.selected()
            return {v: cur[v]["id"] for v in vads if cur.get(v, {}).get("id")}
        except Exception as e:  # noqa: BLE001  GG 没开：不影响其他功能
            log.info("未读取到 Sonar 当前配置（%s），离开场景时不恢复", e)
            return None

    # ---- 读取设备现在的状态（离开场景时恢复成它） ----
    @staticmethod
    def _read_noise_mode() -> str | None:
        try:
            return caps.read_noise()
        except Exception as e:  # noqa: BLE001  耳机不在 / 读取失败：不影响鼠标功能
            log.info("未读取到耳机状态（%s），降噪按场景设置但不恢复原模式", e)
            return None

    @staticmethod
    def _read_profile(p: "caps.ProfileDevice") -> int | None:
        try:
            return p.read()
        except Exception as e:  # noqa: BLE001
            log.info("读取 %s 板载配置失败（没插 / 没开机？）: %s", p.name, e)
            return None

    @staticmethod
    def _pad_present() -> bool | None:
        """飞智手柄开着没有；问不到（飞智空间站界面开着 / 服务没运行）是 None。"""
        try:
            import flydigi
            return flydigi.current_profile() is not None
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _read_mic(key: str):
        feature, _, from_dev, _ = MIC_KEYS[key]
        try:
            import shure_mv7
            raw = shure_mv7.read_feature(feature)
            return None if raw is None else from_dev(raw)
        except Exception as e:  # noqa: BLE001
            log.info("读取 MV7+ %s 失败（麦克风没插？）: %s", feature, e)
            return None

    def _snapshot(self) -> dict:
        arr = (ctypes.c_int * 3)()
        user32.SystemParametersInfoW(SPI_GETMOUSE, 0, arr, 0)
        return {
            "mouse_speed": _spi_get_uint(SPI_GETMOUSESPEED),
            "mouse_accel": list(arr),
            "key_repeat_delay": _spi_get_uint(SPI_GETKEYBOARDDELAY),
            "key_repeat_speed": _spi_get_uint(SPI_GETKEYBOARDSPEED),
        }

    def _nearest_rate(self, rate: int) -> int:
        rates = self.cfg.supported_rates or [rate]
        best = min(rates, key=lambda r: abs(r - rate))
        if best != rate:
            log.warning("鼠标不支持 %dHz，改用 %dHz", rate, best)
        return best

    # ---- 单项设置 ----
    def _set(self, key: str, value) -> None:
        if self.dry_run:
            return
        if key == "mouse_speed":
            _spi(SPI_SETMOUSESPEED, 0, ctypes.c_void_p(int(value)))
        elif key == "enhance_pointer_precision":
            if bool(value) == self.baseline["enhance_pointer_precision"]:
                vals = self.original["mouse_accel"]  # 恢复成用户原来的精确值
            else:
                vals = [6, 10, 1] if value else [0, 0, 0]
            _spi(SPI_SETMOUSE, 0, (ctypes.c_int * 3)(*vals))
        elif key == "key_repeat_delay":
            _spi(SPI_SETKEYBOARDDELAY, int(value), None)
        elif key == "key_repeat_speed":
            _spi(SPI_SETKEYBOARDSPEED, int(value), None)
        elif key == "block_win_key":
            if self.blocker:
                self.blocker.enabled = bool(value)
        elif key == "polling_rate":
            self._set_polling(int(value))
        elif key == "dpi":
            self._set_dpi(value)
        elif key == "sonar_configs":
            import sonar
            try:
                self.last_sonar_changed = sonar.apply(value)
            except sonar.SonarUnavailable as e:
                raise Skipped(str(e)) from e
            except (sonar.SonarError, ValueError) as e:
                raise OSError(e) from e
        elif (prof := caps.profile(key)) is not None:
            self._write_cap(prof.write, int(value))
        elif key in MIC_KEYS:
            write_mic(key, value)
        elif key == caps.NOISE_KEY:
            self._write_cap(caps.write_noise, value)

    @staticmethod
    def _write_cap(fn, value) -> None:
        """设备能力的写入：设备不在 → Skipped（之后补），写失败 → OSError。"""
        try:
            fn(value)
        except caps.Absent as e:
            raise Skipped(str(e)) from e
        except caps.DeviceError as e:
            raise OSError(str(e)) from e

    generic_original: dict = {}  # 通用驱动鼠标（罗技 / 雷蛇 / ROG）第一次写之前的轮询率：设备 key → Hz，退出 / 暂停时恢复
    generic_last: list = []      # 上次写通用驱动鼠标的结果（界面 / 日志用）

    def _set_generic_polling(self, rate: int) -> None:
        """把轮询率也写到罗技 / 雷蛇 / ROG 鼠标（各自取最接近的档位）：真机验证过的型号（drivers 的
        VERIFIED_MODELS）一直写，其他的要打开「实验性写入」。出错只记日志，不影响 Pulsar 的结果。"""
        try:
            import drivers
            if not drivers.EXPERIMENTAL_WRITE and not drivers.any_verified_models():
                return
            rows = drivers.set_all("polling_rate", rate)
        except Exception as e:  # noqa: BLE001
            log.warning("  其他鼠标轮询率写入出错: %s", e)
            return
        if "generic_original" not in self.__dict__:
            self.generic_original = {}
        for r in rows:
            if r.get("old") and r["key"] not in self.generic_original:
                self.generic_original[r["key"]] = r["old"]
                self._save_restore()
            if "error" in r:
                log.warning("  %s 轮询率 %s: %s", r["label"], "跳过" if r.get("offline") else "失败", r["error"])
            elif "new" in r:
                log.info("  %s 轮询率 %s -> %s Hz（已读回确认）", r["label"], r.get("old"), r["new"])
        self.generic_last = rows

    def restore_generic_polling(self) -> None:
        """把写过的罗技 / 雷蛇 / ROG 鼠标恢复成第一次写之前的轮询率。"""
        if not self.generic_original:
            return
        import drivers
        try:
            groups = drivers.scan()
        except Exception as e:  # noqa: BLE001
            log.warning("恢复其他鼠标轮询率失败: %s", e)
            return
        for k, hz in list(self.generic_original.items()):
            try:
                rows = drivers.set_one(k, "polling_rate", hz, groups)
                if rows and not any("error" in r for r in rows):
                    del self.generic_original[k]
                    self._save_restore()
            except Exception as e:  # noqa: BLE001
                log.warning("恢复 %s 轮询率失败: %s", k, e)

    last_dpi: tuple | None = None
    dpi_original: dict = {}  # 改过 DPI 的鼠标：设备 key → (档, 第一次改之前的值)，离开场景 / 暂停 / 退出时写回

    def _load_restore(self) -> None:
        """上次没写回的原值（DPI：设备 key → (档, 值)；通用驱动鼠标的轮询率：设备 key → Hz）。"""
        self.dpi_original, self.generic_original = {}, {}
        if self.dry_run or RESTORE_FILE is None or not RESTORE_FILE.exists():
            return
        try:
            data = json.loads(RESTORE_FILE.read_text(encoding="utf-8"))
            self.dpi_original = {k: (int(v[0]), int(v[1])) for k, v in (data.get("dpi") or {}).items()}
            self.generic_original = {k: int(v) for k, v in (data.get("polling") or {}).items()
                                     if not _native_razer_key(k)}
        except (OSError, ValueError, TypeError, IndexError) as e:
            log.warning("读取待恢复的原值失败（忽略）: %s", e)
            return
        if self.dpi_original or self.generic_original:
            log.info("上次没写回的原值，稍后写回: DPI %s；轮询率 %s", self.dpi_original, self.generic_original)

    def _save_restore(self) -> None:
        if RESTORE_FILE is None or getattr(self, "dry_run", False):
            return
        dpi, poll = self.__dict__.get("dpi_original") or {}, self.__dict__.get("generic_original") or {}
        try:
            if not dpi and not poll:
                RESTORE_FILE.unlink(missing_ok=True)
                return
            RESTORE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = RESTORE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"dpi": {k: list(v) for k, v in dpi.items()}, "polling": poll},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(RESTORE_FILE)
        except OSError as e:
            log.warning("保存待恢复的原值失败: %s", e)

    def _set_dpi(self, value) -> None:
        """Pulsar、龙鳞（Omni 接收器）、雷蛇 Basilisk Mobile 当前档的 DPI 一起改（只改当前档的数值，不切档）；
        value = DPI_ORIGINAL 时把改过的鼠标写回原来的值。哪种鼠标没插着就跳过。"""
        if "dpi_original" not in self.__dict__:
            self.dpi_original = {}
        restoring = value == DPI_ORIGINAL
        arg = dict(self.dpi_original) if restoring else int(value)
        if restoring and not arg:
            return
        rows: list[dict] = []
        before = dict(self.dpi_original)
        for b in caps.MICE:
            try:
                rows += [{**r, "brand": b.name} for r in b.set_dpi(arg)]
            except Exception as e:  # noqa: BLE001  一种鼠标出错不影响另一种
                rows.append({"brand": b.name, "key": b.name, "error": str(e)})
        done = [r for r in rows if "new" in r]
        if done:
            self.last_dpi = (done[0]["old"], done[0]["new"])  # 提示卡上的「800 → 1600 DPI」
        for r in done:
            if restoring:
                self.dpi_original.pop(r["key"], None)
            elif r["key"] not in self.dpi_original and r["old"] != r["new"]:
                self.dpi_original[r["key"]] = (r["stage"], r["old"])
            log.info("  %s DPI %s -> %s（第 %d 档，已读回确认）", r["brand"], r["old"], r["new"], r["stage"] + 1)
        if self.dpi_original != before:
            self._save_restore()
        if restoring and not rows:
            return  # 改过的鼠标现在都不在：原值留着，插上 / 下次切场景时再写回
        errors = [f"{r['brand']}：{r['error']}" for r in rows if "error" in r]
        offline = [r for r in rows if r.get("offline")]
        for e in errors:
            log.warning("  DPI 写入失败：%s", e)
        if errors and not done:
            raise OSError("；".join(errors))
        if not done:
            raise Skipped("鼠标休眠或未开机（动一下鼠标会在稍后自动补上）" if offline else "没有找到能改 DPI 的鼠标")
        if offline and not restoring:
            raise Skipped("有鼠标在休眠，醒来后补上")  # 已经设上的不会重写（读到相同就不写）

    _restoring = False  # restore() 里写 Pulsar 时不写通用驱动鼠标（它们单独恢复成原来的值）

    def _set_polling(self, rate: int) -> None:
        if not self._restoring:
            self._set_generic_polling(rate)
        if self.cfg.polling_backend == "pulsar_x2cl":
            # 正式支持的鼠标（caps.MICE）都写；哪种没插着就跳过它。名字 "pulsar_x2cl" 是老配置里的叫法，留着不改
            done = offline = 0
            errors: list[str] = []
            absent: list[str] = []
            for b in caps.MICE:
                try:
                    d, o = b.set_polling(rate)
                except caps.Absent as e:
                    if str(e):
                        absent.append(str(e))
                    continue
                except caps.DeviceError as e:
                    errors.append(str(e) if b.name == "Pulsar" else f"{b.name}：{e}")
                    continue
                done += d
                offline += o
                hz = b.effective(rate)
                if d:
                    log.info("  %s 轮询率已设为 %dHz（%d 只，已读回确认%s）", b.name, hz, d,
                             (f"；{o} 只休眠" if o else "") + (f"；最高 {hz}Hz" if hz < rate else ""))
                elif o:
                    log.debug("  %s 鼠标休眠，%dHz 稍后补设", b.name, hz)  # 每 20 秒试一次，别刷屏；「跳过」那行已经写了
            if errors and not done:
                raise OSError("；".join(errors))
            if not done and offline:
                self.polling_pending = rate
                raise Skipped("鼠标休眠或未开机（动一下鼠标会在稍后自动补上）")
            if not done:
                raise Skipped("；".join(absent) or "没有找到鼠标")
            for e in errors:
                log.warning("  轮询率部分失败：%s", e)
            self.polling_pending = rate if offline else None  # 有休眠的鼠标：稍后补设
            return
        if self.cfg.polling_backend != "command" or not self.cfg.polling_command:
            log.info("  (轮询率后端为 none，未实际修改；见 config.toml 的 [polling])")
            return
        # 失败要抛 OSError：apply 才会记成「没设上」（界面显示失败、稍后补），不能当成已经设好
        try:
            cmd = self.cfg.polling_command.format(rate=rate)
            r = subprocess.run(shlex.split(cmd, posix=not IS_WINDOWS), capture_output=True,
                               text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired, ValueError, LookupError) as e:
            raise OSError(f"轮询率命令执行出错: {e}") from e
        if r.returncode != 0:
            raise OSError(f"轮询率命令失败 ({r.returncode}): {(r.stderr or r.stdout).strip()}")

    # ---- 手动改的项（托盘 / 快捷键 / 侧栏 / 设备页里切降噪、键盘和手柄配置） ----
    scene: Scene | None = None  # 上次应用的场景
    held: dict = {}             # 手动改的项：key → (手动值, 当时场景里设的值；场景没设 = None)。只管到切场景为止

    def note_manual(self, key: str, value) -> None:
        """手动改了一项：当前场景重新应用（补应用 / 插拔设备 / 保存配置 / 固定场景）时不写回去，切到别的场景才按场景设置。
        当前场景没设这一项时，手动值就是用户平时要的状态：记成原始状态，离开别的场景 / 退出后恢复成它。"""
        self.current[key] = value
        self.unapplied = {k: v for k, v in self.unapplied.items() if k != key}
        if self.scene is None:
            return
        was = self.scene.settings.get(key)
        self.held = {**self.held, key: (value, was)}
        if was is None:
            self.baseline[key] = value

    def _keep_manual(self, scene: Scene, target: dict) -> None:
        """同一场景重新应用：手动改的项保持手动值，除非用户刚在场景里改了这一项。换了场景：不再保持。"""
        if self.scene is None or scene.name != self.scene.name:
            self.held = {}
        for key, (value, was) in list(self.held.items()):
            now = scene.settings.get(key)
            if now is not None and now != was:
                self.held = {k: v for k, v in self.held.items() if k != key}
                continue
            if now is None:  # 场景里没设（或刚删掉）：手动值就是平时的状态
                self.baseline[key] = value
            target[key] = value
        self.scene = scene

    # ---- 应用整个场景，只改有变化的项 ----
    def scene_target(self, scene: Scene, exe: str = "", title: str = "") -> dict:
        """场景设置 + 启动前的原始设置 + 按程序的 Sonar 游戏配置。"""
        target = _merge(self.baseline, scene.settings)
        by_proc = target.pop("sonar_by_process", {}) or {}
        auto = target.pop("sonar_auto_match", False)
        game_cfg = by_proc.get(exe.lower()) if exe else None
        if not game_cfg and auto and (title or exe):
            game_cfg = self._sonar_match(title, exe)
        self._game_cfg = game_cfg
        target.pop("ime_mode", None)  # 输入法跟着窗口走，由 apply_ime 每次窗口激活时单独处理
        if game_cfg:
            target["sonar_configs"] = {**target.get("sonar_configs", {}), SONAR_GAME_CHANNEL: game_cfg}
        if target.get("mic_auto_level") is True:
            for k in MIC_MANUAL_ONLY:  # 自动电平开着时手动增益、压缩器、限幅器不起作用（官方说明只在手动模式可用）
                target.pop(k, None)
        return target

    SONAR_MISS_RETRY = 120  # 没匹配到的程序：隔这么久（秒）重新拉一次 Sonar 配置列表再试

    def _sonar_match(self, title: str, exe: str) -> str | None:
        """在 Sonar 的「游戏」通道配置里找和游戏同名的（按窗口标题 / 进程名比较）。
        监控线程每次轮询都会调（标题变了要能重新匹配），所以结果按（标题, 进程名）缓存。"""
        memo = self.__dict__.setdefault("_match_memo", {})
        key, now = (title, exe), time.monotonic()
        if key in memo and (memo[key][0] is not None or now - memo[key][1] < self.SONAR_MISS_RETRY):
            return memo[key][0]
        try:
            import sonar
            if self.dry_run:
                configs = self.demo_sonar_configs
            else:
                stale = key in memo  # 上次没匹配到、过了重试时间：可能在 GG 里新建了配置
                configs = sonar.list_configs(force=stale)
        except Exception as e:  # noqa: BLE001  GG 没开：下次轮询再试
            log.debug("自动匹配 Sonar 配置失败: %s", e)
            return None
        if len(memo) > 200:
            memo.clear()
        cid = match_sonar_config(configs, title, exe)
        memo[key] = (cid, now)
        return cid

    demo_sonar_configs: list = []

    _skip_logged: dict  # 补应用时已经写过日志的跳过原因：key → 原因（__init__ 里建）
    # 晚点降轮询率：切到轮询率更低的场景时先不降，等 drop_delay 秒；这期间切回来就一次都不用写。
    # Pulsar 的轮询率写进鼠标的存储区，没有「只改当前、不保存」的命令；用户 12-12 ~ 12-24 的日志里平均每天写 100 次，
    # 四成在 10 秒内又切了回去。升档照样马上写。默认 0 = 不等，界面按 ui.rate_drop_delay 设
    drop_delay: float = 0
    polling_hold: tuple[int, float] | None = None  # (要降到多少, 到点的 monotonic 时间)
    hold_note: str = ""   # 这次切换：held = 轮询率稍后再降；kept = 还没降就切回来了；没有就是空。界面照样提示、记进最近切换

    def _hold_drop(self, target: dict) -> None:
        """这次是降档、而且要等：把目标改回现在的值，记下稍后要降到多少。
        不知道现在是多少（刚启动 / 刚改了配置）、低电量封顶时不等。"""
        had, self.polling_hold, self.hold_note = self.polling_hold, None, ""
        now, want = self.current.get("polling_rate"), target.get("polling_rate")
        if had and want == now:
            self.hold_note = "kept"
        if self.dry_run or not self.drop_delay or self.polling_cap or not now or not want or want >= now:
            return
        self.polling_hold = (want, time.monotonic() + self.drop_delay)
        self.hold_note = "held"
        target["polling_rate"] = now
        log.info("  轮询率 %s -> %s：%g 秒后再降，切回来就不写", now, want, self.drop_delay)

    def flush_hold(self) -> dict | None:
        """到点了就真的降。返回 {old, new}；没到点 / 没设上返回 None（没设上的由补应用接着试）。"""
        if self.polling_hold is None or time.monotonic() < self.polling_hold[1]:
            return None
        rate, old = self.polling_hold[0], self.current.get("polling_rate")
        self.polling_hold = None
        try:
            self._set("polling_rate", rate)
        except (Skipped, OSError) as e:
            log.info("  轮询率 %s -> %s 没设上，稍后补: %s", old, rate, e)
            if self.polling_pending is None:
                self.unapplied = {**self.unapplied, "polling_rate": rate}
            return None
        self.current["polling_rate"] = rate
        log.info("  %-26s %s -> %s（晚点降）", "polling_rate", old, rate)
        return {"old": old, "new": rate}

    unapplied: dict = {}  # 上次应用时失败 / 跳过（设备没开、软件没运行）的项：key → 目标值；监控线程稍后补

    def apply(self, scene: Scene, exe: str = "", title: str = "", retry: bool = False) -> list[dict]:
        """返回 [{key, old, new, ok, error}]。retry：补应用，只写上次没设上的项。
        不能重新比对整个场景：手动改过的降噪会被当成「有变化」写回去（12-23 用户反馈降噪总被关掉）。"""
        target = self.scene_target(scene, exe, title)
        self._keep_manual(scene, target)
        only = set(self.unapplied) | ({"polling_rate"} if self.polling_pending is not None else set())
        if "polling_rate" in target:
            rate = int(target["polling_rate"])
            if self.polling_cap and rate > self.polling_cap:
                rate = self.polling_cap  # 鼠标低电量：临时封顶（界面设置，默认关；充电 / 电量回来后取消）
            target["polling_rate"] = self._nearest_rate(rate)
            if not retry:
                self._hold_drop(target)
                # 休眠的鼠标还欠着上一个场景的轮询率、这个场景又不用改：别等它醒来再补成上一个场景的
                if (target["polling_rate"] == self.current.get("polling_rate")
                        and self.polling_pending not in (None, target["polling_rate"])):
                    self.polling_pending = None
        if not self.dry_run and "sonar_configs" in target and (not retry or "sonar_configs" in only) and (scene.settings.get("sonar_configs") or self._game_cfg):
            self._sync_sonar(set(target["sonar_configs"]))
        if "dpi" not in target and (isinstance(self.current.get("dpi"), int) or self.dpi_original):
            target["dpi"] = DPI_ORIGINAL  # 这个场景不管 DPI：改过的鼠标恢复原来的值
        changes = {k: v for k, v in target.items() if self.current.get(k) != v and (not retry or k in only)}
        if any(k in changes for k in MIC_ORDER):  # 先切到手动，再写增益 / 压缩器 / 限幅器
            changes = {**{k: changes[k] for k in MIC_ORDER if k in changes},
                       **{k: v for k, v in changes.items() if k not in MIC_ORDER}}
        if "polling_rate" in changes:  # 鼠标最先写：键盘切配置要等 0.15 秒读回，别让轮询率跟着等
            changes = {"polling_rate": changes["polling_rate"], **changes}
        self.last_skipped: list[dict] = []  # 本次因设备没插 / 软件没开而跳过的项（界面显示用）
        # 补应用每 20 秒一次：过程只写调试级，补上了 / 跳过原因变了才写进日志（12-07 日志里同样的「跳过」刷了 170 次）
        lvl = logging.DEBUG if retry else logging.INFO
        log.log(lvl, "%s场景【%s】%s", "补应用" if retry else "切换到", scene.name, " (dry-run)" if self.dry_run else "")
        results = []
        for k, v in changes.items():
            old = self.current.get(k)
            seen = self.__dict__.setdefault("_skip_logged", {})
            again = k in seen  # 上次就没设上（设备一直没插）：同样的话不每次切场景都写一遍，设上了再写
            log.log(logging.DEBUG if again else lvl, "  %-26s %s -> %s", k, "?" if old is None else old, v)
            try:
                self._set(k, v)
                self.current[k] = v
                if k == "mic_auto_level" and v:
                    self.current.pop("mic_gain", None)  # 自动电平会自己调增益：之后要手动值时重新写
                results.append({"key": k, "old": old, "new": v, "ok": True, "error": None})
                seen.pop(k, None)
                if retry:
                    log.info("补应用【%s】%s -> %s", scene.name, k, v)
                elif again:
                    log.info("  %-26s %s -> %s（之前没设上）", k, "?" if old is None else old, v)
            except Skipped as e:
                if seen.get(k) != str(e):
                    log.info("  %s 跳过: %s", k, e)
                seen[k] = str(e)
                self.last_skipped.append({"key": k, "new": v, "reason": str(e)})
            except OSError as e:
                if not retry or seen.get(k) != str(e):
                    log.error("  设置 %s 失败: %s", k, e)
                seen[k] = str(e)
                results.append({"key": k, "old": old, "new": v, "ok": False, "error": str(e)})
        if self.current.get("dpi") == DPI_ORIGINAL:
            self.current.pop("dpi", None)
        if not changes:
            log.log(lvl, "  (无需改动)")
        # 记下没设上的，等设备开机 / 软件启动后补；休眠鼠标的轮询率另有 polling_pending 负责
        self.unapplied = {r["key"]: r["new"] for r in results if not r["ok"]}
        self.unapplied.update({x["key"]: x["new"] for x in self.last_skipped
                               if x["key"] != "polling_rate" or self.polling_pending is None})
        return results

    # ---- 输入法（ime.py）：状态属于每个窗口，不能按「上次设过」跳过 ----
    ime_snap: dict | None = None  # 切美式键盘前的输入法：离开场景时换回
    ime_forced_us = False

    def apply_ime(self, scene: Scene, hwnd: int = 0) -> dict | None:
        """窗口激活时按场景切输入法。场景没设 / 本来就是 → None；否则 {key, old, new, ok, error[, skipped]}。
        离开「美式键盘」场景时先把原来的输入法换回来（场景没设输入法也换）。"""
        mode = scene.settings.get("ime_mode")
        if mode != "us" and self.ime_forced_us:
            self.ime_forced_us = False
            if not self.dry_run:
                try:
                    import ime
                    if ime.restore(self.ime_snap, hwnd or None):
                        log.info("  输入法：换回原来的 %s", (self.ime_snap or {}).get("provider") or "布局")
                except Exception as e:  # noqa: BLE001
                    log.warning("  换回原来的输入法失败: %s", e)
            self.ime_snap = None
        if mode is None:
            return None
        res = {"key": "ime_mode", "old": None, "new": mode, "ok": True, "error": None}
        if self.dry_run:
            changed = self.current.get("ime_mode") != mode
            self.current["ime_mode"] = mode
            self.ime_forced_us = mode == "us"
            return res if changed else None
        if not hwnd:
            return None  # 还不知道前台窗口（刚启动、只有本程序窗口）：不往不确定的窗口写
        import ime
        if mode == "us" and not self.ime_forced_us:
            self.ime_snap = ime.snapshot()
        try:
            changed = ime.apply(mode, hwnd or None)
        except ime.ImeSkipped as e:
            return {**res, "ok": False, "error": str(e), "skipped": True,
                    "wait_text": isinstance(e, ime.ImeNoTextBox), "final": isinstance(e, ime.ImeRefused)}
        except Exception as e:  # noqa: BLE001  ImeError / COM 出错：不影响其他设置
            slow = isinstance(e, ime.ImeSlow)
            if slow:  # 请求已经发出去，窗口迟早会处理：离开场景时照样要换回来
                self.ime_forced_us = mode == "us"
            log.log(logging.INFO if slow else logging.ERROR, "  切换输入法%s: %s", "还没生效，稍后再看" if slow else "失败", e)
            return {**res, "ok": False, "error": str(e), "slow": slow}
        self.ime_forced_us = mode == "us"
        if changed:
            log.info("  输入法 -> %s", mode)
        return res if changed else None

    def retry_pending_polling(self) -> bool:
        """给之前休眠的鼠标补设轮询率。返回 True 表示这次补上了。"""
        rate = self.polling_pending
        if rate is None or self.dry_run:
            return False
        try:
            self._set_polling(rate)
        except Skipped:
            return False
        except OSError as e:
            log.debug("补设轮询率失败: %s", e)
            return False
        self.current["polling_rate"] = rate
        return True

    def restore(self) -> None:
        self.polling_hold = None  # 暂停 / 退出：马上回到默认场景的轮询率，不等
        if self.dry_run or not self.original:
            return
        log.info("恢复原始设置…")
        o = self.original
        try:
            _spi(SPI_SETMOUSESPEED, 0, ctypes.c_void_p(o["mouse_speed"]))
            _spi(SPI_SETMOUSE, 0, (ctypes.c_int * 3)(*o["mouse_accel"]))
            _spi(SPI_SETKEYBOARDDELAY, o["key_repeat_delay"], None)
            _spi(SPI_SETKEYBOARDSPEED, o["key_repeat_speed"], None)
        except OSError as e:
            log.error("恢复失败: %s", e)
        if "polling_rate" in self.cfg.default.settings:
            try:  # 鼠标不在时恢复失败也要继续往下做清理
                self._restoring = True
                self._set_polling(self._nearest_rate(int(self.cfg.default.settings["polling_rate"])))
            except (OSError, Skipped) as e:  # 鼠标休眠时抛 Skipped：不能让它中断后面的恢复
                log.warning("恢复轮询率失败: %s", e)
            finally:
                self._restoring = False
        self.restore_generic_polling()
        if self.__dict__.get("dpi_original"):
            try:
                self._set_dpi(DPI_ORIGINAL)
            except (OSError, Skipped) as e:
                log.warning("恢复 DPI 失败: %s", e)
        sc = self.baseline.get("sonar_configs")
        if sc and self.current.get("sonar_configs") != sc:
            try:
                self._set("sonar_configs", sc)
            except (OSError, Skipped) as e:
                log.warning("恢复 Sonar 配置失败: %s", e)
        for key, what in ((caps.NOISE_KEY, "耳机降噪模式"), *((p.key, f"{p.name}板载配置") for p in caps.PROFILES)):
            v = self.baseline.get(key)
            if v and self.current.get(key) != v:
                try:
                    self._set(key, v)
                except (OSError, Skipped) as e:
                    log.warning("恢复%s失败: %s", what, e)
        # 麦克风：全局设置（默认场景里的值）是用户自己选的，退出后保留；没设全局的项恢复成启动时的状态
        final = {k: self.cfg.default.settings.get(k, self.baseline.get(k)) for k in MIC_KEYS}
        final = {k: v for k, v in final.items() if v is not None}
        for k in mic_write_order(final):
            v = final[k]
            if self.current.get(k) != v:
                try:
                    self._set(k, v)
                except (OSError, Skipped) as e:
                    log.warning("恢复麦克风设置 %s 失败: %s", k, e)
        if self.ime_forced_us:  # 退出 / 暂停时正停在「美式键盘」场景：换回原来的输入法
            try:
                import ime
                ime.restore(self.ime_snap)
            except Exception as e:  # noqa: BLE001
                log.warning("恢复输入法失败: %s", e)
            self.ime_forced_us, self.ime_snap = False, None
        if self.blocker:
            self.blocker.enabled = False
            self.blocker.stop()


# ============================================================
#  主循环
# ============================================================
# Windows 自己的过渡窗口：点任务栏、Alt+Tab、开始菜单、搜索、通知中心、桌面时前台会短暂落到它们上面。
# 当成「没换程序」：保持当前场景、也不算新窗口（不然每次经过任务栏都先切到「默认」再切回来，
# 轮询率来回改、输入法被重设、还弹提示）。普通资源管理器文件夹窗口（CabinetWClass）照常算程序。
SHELL_TRANSIENT_PROCS = {"searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
                         "textinputhost.exe", "lockapp.exe", "shellhost.exe"}
SHELL_TRANSIENT_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "XamlExplorerHostIslandWindow",
                           "MultitaskingViewFrame", "TaskSwitcherWnd", "TopLevelWindowForOverflowXamlIsland",
                           "NotifyIconOverflowWindow", "Progman", "WorkerW", "ForegroundStaging",
                           "Windows.UI.Core.CoreWindow", "#32768"}  # #32768 = 右键菜单


def is_transient(exe: str, cls: str) -> bool:
    if cls == "Ghost":  # 程序没响应时系统盖上去的替身窗口，认不出是谁的：保持当前场景，别把卡了一下的游戏当成已经切走
        return True
    e = (exe or "").lower()
    return e in SHELL_TRANSIENT_PROCS or (e == "explorer.exe" and cls in SHELL_TRANSIENT_CLASSES)


def window_class(hwnd: int) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def window_root(hwnd: int) -> int:
    """控件所在的顶层窗口（GA_ROOT）。"""
    if not IS_WINDOWS or not hwnd:
        return 0
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    return user32.GetAncestor(hwnd, 2) or 0


class Monitor(threading.Thread):
    """后台检测前台窗口并切换场景。

    on_switch(scene, exe, title, results) 在本线程中回调；GUI 需自行转到 UI 线程。
    on_foreground(exe, title) 每次检测都会回调（用于显示当前前台程序）。
    """

    RETRY_EVERY = 20    # 没设上的项：每隔这么久（秒）补一次
    RETRY_FOR = 5 * 60  # …切换后这么久内一直补；之后只在设备插上 / 开机时补（hotplug）

    IME_RETRY_FOR = 3.0  # 窗口刚激活时焦点可能还没落到输入框：没切成的话这么久（秒）内每轮再试
    IME_SLOW_WAITS = (0.5, 1, 2, 4, 8)  # 窗口还没处理换布局的请求：隔这么久（秒）各再试一次，都不行才放弃
    FAST_FOR, FAST_TICK = 1.5, 0.1  # 前台一换（系统通知）：这么久内改成每 0.1 秒看一次，切换更快

    def __init__(self, cfg: Config, applier: Applier, on_switch=None, on_foreground=None,
                 foreground_fn=None, on_retry=None, hwnd_fn=None, game_fn=None, on_ime=None, on_rate=None) -> None:
        super().__init__(daemon=True, name="scene-monitor")
        self.cfg, self.applier = cfg, applier
        self.on_switch, self.on_foreground = on_switch, on_foreground
        self.on_ime = on_ime  # on_ime(exe, result)：没切场景、只是换了窗口时切了输入法（界面弹「中 / EN / US」小提示）
        self.on_rate = on_rate    # on_rate(old, new)：等够时间后真的降了轮询率（没切场景）
        self.on_retry = on_retry  # on_retry(scene, results)：补上了之前没设上的项（只在有补上的时候回调）
        self._fix_until = self._last_fix = 0.0
        self._active_exe = self._active_title = ""
        self.foreground_fn = foreground_fn or (get_foreground if IS_WINDOWS else lambda: ("", "", 0))
        self.class_fn = window_class if hwnd_fn is None else (lambda h: "")
        self.root_fn = window_root if hwnd_fn is None else (lambda h: h)
        self.hwnd_fn = hwnd_fn or ((lambda: int(user32.GetForegroundWindow() or 0)) if IS_WINDOWS else (lambda: 0))
        self._hwnd = 0                     # 这一轮的前台窗口
        self.game_fn = game_fn             # game_fn(exe, pid) → 认出游戏的原因 / None；None 时用 game_detect
        self._games = None
        self.game_reason: str | None = None  # 当前前台认成游戏的原因（界面显示用）
        self._ime_hwnd, self._ime_until = 0, 0.0  # 输入法已处理的窗口 / 没切成的话试到什么时候
        self._ime_slow, self._ime_next = 0, 0.0   # 窗口反应慢：试过几次 / 下次什么时候试
        self._ime_wait = 0          # 焦点不在输入框、等用户点进去的窗口（顶层）
        self._ime_focus_hit = False  # 那个窗口里焦点换了：再切一次
        self._fg_evt = threading.Event()    # 前台窗口换了（ForegroundHook 设置）
        self._fast_until = 0.0
        self.hook_foreground = foreground_fn is None  # 测试里注入了前台函数时不装系统钩子
        self.active: Scene | None = None
        self.pinned: Scene | None = None  # 手动固定的场景；None = 按前台程序自动切换
        self._stop_evt = threading.Event()
        self._force = threading.Event()
        self._hotplug = threading.Event()
        self._own_pid = os.getpid()

    def stop(self) -> None:
        self._stop_evt.set()
        self._fg_evt.set()

    def _sleep(self) -> bool:
        """等下一轮；前台窗口一换就提前醒，之后一小段时间里每 0.1 秒看一次。返回 True = 该退出了。"""
        fast = time.monotonic() < self._fast_until
        self._fg_evt.wait(self.FAST_TICK if fast else self.cfg.poll_interval)
        if self._fg_evt.is_set():
            self._fg_evt.clear()
            self._fast_until = time.monotonic() + self.FAST_FOR
        return self._stop_evt.is_set()

    def _ime_quiet(self, scene: Scene, exe: str) -> None:
        """同一场景里换了窗口（或固定场景时）切输入法：切成了才回调（本来就是不回调）。"""
        r = self._ime(scene)
        if r is not None and r["ok"] and self.on_ime:
            try:
                self.on_ime(exe, r)
            except Exception:  # noqa: BLE001
                log.exception("on_ime 回调出错")

    def _ime_due(self) -> bool:
        now = time.monotonic()
        return (self._hwnd != self._ime_hwnd or (self._ime_next <= now and now < self._ime_until)
                or (self._ime_focus_hit and self._ime_wait == self._hwnd))

    def _on_focus(self, hwnd: int) -> None:
        """焦点变化（钩子线程里调，要快）：只关心正在等输入框的那个窗口。"""
        wait = self._ime_wait
        if not wait or not hwnd:
            return
        if hwnd != wait and self.root_fn(hwnd) != wait:
            return
        self._ime_focus_hit = True
        self._fg_evt.set()

    def pin(self, scene: Scene | None) -> None:
        """固定到某个场景（None 恢复自动），下一轮生效。"""
        self.pinned = scene
        self._force.set()

    def reapply(self) -> None:
        """配置改动后，下一轮重新匹配并应用。"""
        self._force.set()

    def hotplug(self) -> None:
        """插拔了设备：下一轮补读原始状态，有新插上的设备就把当前场景对它的设置补上（只补差异）。"""
        self._hotplug.set()

    def _handle_hotplug(self, exe: str, title: str) -> None:
        self._hotplug.clear()
        try:
            changed = self.applier.device_changed(self.cfg)
        except Exception:  # noqa: BLE001  读设备出错不影响监控
            log.exception("处理设备插拔出错")
            return
        if changed and self.active is not None:
            log.info("有设备插上：补应用当前场景【%s】", self.active.name)
            self._switch(self.active, exe, title, ime=False)  # 插拔设备不该动用户正在用的输入法
        elif self.applier.unapplied and self.active is not None:
            self._retry()  # 设备插上 / 开机了：之前没设上的项马上补

    def _retry(self) -> None:
        """补应用当前场景里之前没设上的项（失败 / 设备没开 / 软件没运行）。已经设好的项不会重写。"""
        self._last_fix = time.monotonic()
        before = dict(self.applier.unapplied)
        try:
            results = self.applier.apply(self.active, self._active_exe, self._active_title, retry=True)
        except Exception:  # noqa: BLE001
            log.exception("补应用出错")
            return
        fixed = [r for r in results if r["ok"] and r["key"] in before]
        if fixed:
            log.info("已补上：%s", "、".join(r["key"] for r in fixed))
            if self.on_retry:
                try:
                    self.on_retry(self.active, results)
                except Exception:  # noqa: BLE001
                    log.exception("on_retry 回调出错")

    def _switch(self, scene: Scene, exe: str, title: str, ime: bool = True) -> None:
        log.info("前台: %s  %s", exe or "?", f"「{title[:40]}」" if title else "")
        results = self.applier.apply(scene, exe, title)
        r = self._ime(scene, new_window=True) if ime else None
        if r is not None and not r.get("skipped"):
            results.append(r)
        self.active = scene
        self.active_sub = self._sub(scene, exe, title)
        self._active_exe, self._active_title = exe, title
        self._last_fix = time.monotonic()
        self._fix_until = self._last_fix + self.RETRY_FOR if self.applier.unapplied else 0.0
        if self.on_switch:
            try:
                self.on_switch(scene, exe, title, results)
            except Exception:  # 回调出错不影响监控
                log.exception("on_switch 回调出错")

    def _sub(self, scene: Scene, exe: str, title: str = "") -> str | None:
        """场景按程序配置了 Sonar 时，同一场景里不同程序也算不同的「状态」。
        自动匹配时还带上匹配结果：游戏刚启动时窗口标题常常是空的 / 加载画面，标题出来后才匹配得上，要能补切。"""
        st = scene.settings
        if st.get("sonar_by_process") and exe.lower() in st["sonar_by_process"]:
            return exe
        if st.get("sonar_auto_match"):
            return f"{exe}|{self.applier._sonar_match(title, exe) or ''}"
        return exe if st.get("sonar_by_process") else None

    active_sub: str | None = None

    def match(self, exe: str, title: str, pid: int = 0) -> Scene:
        """按前台程序找场景：先看用户的场景；都没配上、又认出是游戏 →「游戏（自动识别）」。"""
        scene = self.cfg.match(exe, title)
        self.game_reason = None
        if scene is self.cfg.default and self.cfg.auto_game is not None and exe:
            try:
                self.game_reason = self._is_game(exe, pid, title)
            except Exception:  # noqa: BLE001  识别出错就当不是游戏
                log.exception("识别游戏出错")
            if self.game_reason:
                return self.cfg.auto_game
        return scene

    def _is_game(self, exe: str, pid: int, title: str = "") -> str | None:
        if self.game_fn is not None:
            return self.game_fn(exe, pid)
        if exe.lower() in self.cfg.game_exclude:
            return None
        import game_detect
        if self._games is None:
            self._games = (game_detect.GameDetector(), {})
        det, paths = self._games
        if pid not in paths:  # 进程路径按 pid 缓存，不用每轮都打开进程
            if len(paths) > 200:
                paths.clear()
            paths[pid] = game_detect.process_path(pid)
        return det.detect(exe, paths[pid], title)

    def _ime(self, scene: Scene, new_window: bool = False) -> dict | None:
        """前台换了窗口（或刚切场景）时按场景切一次输入法；没切成（焦点还没落到输入框）后面几轮再试，
        切成了就不再动这个窗口——用户自己按 Shift 换的中英文不会被抢回来。"""
        if new_window or self._hwnd != self._ime_hwnd:
            self._ime_hwnd, self._ime_until = self._hwnd, time.monotonic() + self.IME_RETRY_FOR
            self._ime_skip = None
            self._ime_slow, self._ime_next = 0, 0.0
            self._ime_wait, self._ime_focus_hit = 0, False
        elif self._ime_focus_hit and self._ime_wait == self._hwnd:
            self._ime_focus_hit = False  # 等的窗口里焦点换了（可能点进了输入框）：切一次
            self._ime_until = time.monotonic() + 0.5
            if scene.settings.get("ime_mode") or self.applier.ime_forced_us:
                log.info("输入法：前台 %s（窗口 0x%X）→ 场景【%s】要 %s", self._fg_exe or "?", self._hwnd or 0, scene.name,
                         scene.settings.get("ime_mode") or "换回原输入法")
        if time.monotonic() >= self._ime_until:
            if self._ime_skip:
                log.warning("输入法：%s 试了 %.0f 秒还是没切成，放弃（%s）", self._fg_exe or "?", self.IME_RETRY_FOR,
                            self._ime_skip)
                self._ime_skip = None
            return None
        try:
            r = self.applier.apply_ime(scene, self._hwnd)
        except Exception:  # noqa: BLE001
            log.exception("切换输入法出错")
            r = None
        if r is not None and r.get("slow") and self._ime_slow < len(self.IME_SLOW_WAITS):
            self._ime_next = time.monotonic() + self.IME_SLOW_WAITS[self._ime_slow]
            self._ime_until = self._ime_next + 5  # 到点之后要留出时间让主循环轮到
            self._ime_slow += 1
            self._ime_skip = None
        elif r is None or r["ok"] or not r.get("skipped") or r.get("final"):
            if r is not None and r.get("slow"):
                log.warning("输入法：%s 试了 %d 次还是没切成，放弃（%s）", self._fg_exe or "?", self._ime_slow + 1, r["error"])
            self._ime_until = 0.0  # 切成了 / 本来就是 / 真失败了 / 输入框不收（密码框）：这个窗口不再试
            self._ime_skip = None
            self._ime_wait = 0
        elif r.get("wait_text"):
            # 焦点不在输入框：不定时瞎试（每次都要写几下），等这个窗口里焦点变化再切
            if self._ime_wait != self._hwnd:
                log.info("输入法：%s 焦点不在输入框，等点进输入框再切", self._fg_exe or "?")
            self._ime_until, self._ime_skip, self._ime_wait = 0.0, None, self._hwnd
        else:
            self._ime_skip = r.get("error")
        return r

    _ime_skip: str | None = None
    _fg_exe = ""

    def run(self) -> None:
        pending, pending_count = None, 0
        last_exe, last_title, last_pid = "", "", 0
        last_retry = time.monotonic()
        hook = ForegroundHook(self._fg_evt.set, self._on_focus) if IS_WINDOWS and self.hook_foreground else None
        self._switch(self.cfg.default, "", "")
        while not self._sleep():
            if self._hotplug.is_set():
                self._handle_hotplug(last_exe, last_title)
            elif (self.applier.unapplied and self.active is not None
                  and time.monotonic() < self._fix_until and time.monotonic() - self._last_fix >= self.RETRY_EVERY):
                self._retry()
            dropped = self.applier.flush_hold()
            if dropped and self.on_rate:
                self.on_rate(dropped["old"], dropped["new"])
            if self.applier.polling_pending is not None and time.monotonic() - last_retry > 20:
                last_retry = time.monotonic()
                if self.applier.retry_pending_polling():
                    log.info("休眠的鼠标已唤醒，轮询率已补设为 %dHz", self.applier.current["polling_rate"])
            try:
                exe, title, pid = self.foreground_fn()
                hwnd = self.hwnd_fn()
            except OSError as e:
                log.debug("读取前台窗口失败: %s", e)
                continue
            transient = bool(exe) and is_transient(exe, self.class_fn(hwnd))
            if pid != self._own_pid and (exe or title) and not transient:
                self._hwnd, self._fg_exe = hwnd, exe
            if self.pinned is not None:
                if self._force.is_set() or self.active is not self.pinned:
                    self._force.clear()
                    self.applier.current.pop("polling_rate", None)
                    self._switch(self.pinned, "", "", ime=False)
                # 固定场景只固定设备设置；输入法属于窗口，仍按实际前台程序的场景切（固定成 CS2 时聊天软件不该变美式键盘）
                if pid != self._own_pid and (exe or title) and not transient and self._ime_due():
                    self._ime_quiet(self.match(exe, title, pid), exe)
                continue
            # 本程序自己的窗口（设置界面 / toast）、任务栏 / Alt+Tab / 开始菜单 / 桌面、锁屏：保持当前场景
            if pid == self._own_pid or (not exe and not title) or transient:
                if not self._force.is_set():
                    continue
                exe, title, pid = last_exe, last_title, last_pid  # 刚保存了配置：按上一个前台程序重新匹配
            else:
                last_exe, last_title, last_pid = exe, title, pid
                if self.on_foreground:
                    self.on_foreground(exe, title)
            scene = self.match(exe, title, pid)
            if self._force.is_set():
                self._force.clear()
                self.applier.current.pop("polling_rate", None)
                self._switch(scene, exe, title)
                pending, pending_count = None, 0
                continue
            state = (scene, self._sub(scene, exe, title))
            if scene is self.active and state[1] == self.active_sub:
                pending, pending_count = None, 0
                if self._ime_due():
                    self._ime_quiet(scene, exe)  # 同一场景里换了窗口：输入法跟着窗口走
                continue
            if state == pending:
                pending_count += 1
            else:
                pending, pending_count = state, 1
            if pending_count >= self.cfg.stable_ticks:
                self._switch(scene, exe, title)
                pending, pending_count = None, 0
        if hook is not None:
            hook.stop()


def run_simulation(cfg: Config, applier: Applier, simulate: list[str]) -> None:
    active = None
    for exe in simulate:
        scene = cfg.match(exe.lower(), "")
        if scene is not active:
            log.info("前台: %s", exe)
            applier.apply(scene)
            active = scene


def main() -> None:
    ap = argparse.ArgumentParser(description="按场景自动切换鼠标轮询率与键鼠设置")
    ap.add_argument("-c", "--config", default=Path(__file__).with_name("config.toml"), type=Path)
    ap.add_argument("--dry-run", action="store_true", help="只打印要做的修改，不改系统")
    ap.add_argument("--simulate", nargs="+", metavar="EXE", help="模拟前台进程序列（测试配置用）")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config(args.config)
    log.info("已加载 %d 个场景: %s", len(cfg.scenes), "、".join(s.name for s in cfg.scenes))
    if not IS_WINDOWS and not args.simulate:
        log.warning("非 Windows 系统：无法检测前台窗口，请使用 --simulate 测试")
        return

    applier = Applier(cfg, args.dry_run or bool(args.simulate))
    try:
        if args.simulate:
            run_simulation(cfg, applier, args.simulate)
        else:
            mon = Monitor(cfg, applier)
            mon.start()
            while mon.is_alive():
                mon.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        applier.restore()
        log.info("已退出")


if __name__ == "__main__":
    main()
