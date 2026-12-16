"""一键导出诊断信息（2026-12-08）：日志 + 配置 + 设备读数打成一个 zip，查「切换不成功」时不用去翻数据目录。

zip 里：
  说明.txt          版本、程序指纹、时间、Windows / Python 版本、里面有什么
  设备.txt          每台设备的状态一行 + 各设备卡片最近一次读数（JSON）+ 其他外设诊断
  config.toml       场景配置
  pending_restore.json（有才放）写不回去、等下次启动写回的原值
  logs/presto.log*  最近的日志（最多 4 份，每份 ≤ 1 MB）
  logs/crash.log    闪退时停在哪一行

整份脱敏（`adapt_report.scrub`：用户名 / 电脑名 / 用户目录按整词换掉）。只写到用户选的位置，不联网、不碰设备。
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
import time
import zipfile
from pathlib import Path

LOG_NAMES = ("presto.log", "presto.log.1", "presto.log.2", "presto.log.3", "crash.log")


def default_name(now: float | None = None) -> str:
    return time.strftime("Presto-诊断-%Y%m%d-%H%M.zip", time.localtime(now))


def fingerprint(folder: Path | None = None) -> str:
    """程序文件的指纹（8 位）：版本号没变、代码改过时，靠它分清是哪一版。换行符不同算同一份。"""
    folder = folder or Path(__file__).resolve().parent
    h = hashlib.sha256()
    for p in sorted(p for p in folder.iterdir() if p.suffix in (".py", ".pyw", ".js")):
        h.update(p.name.encode("utf-8") + b"\0" + p.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:8]


def _read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def build(dest: Path, data_dir: Path, config_path: Path, *, app: str, version: str,
          devices: str = "", words: list[str] | None = None) -> list[str]:
    """写 zip 到 dest，返回放进去的文件名。words：脱敏用的词（None = 本机用户名 / 电脑名 / 用户目录）。"""
    from adapt_report import scrub

    def clean(s: str) -> str:
        return scrub(s, words)

    files: dict[str, str] = {}
    cfg = _read(config_path)
    if cfg is not None:
        files["config.toml"] = cfg
    pr = _read(data_dir / "pending_restore.json")
    if pr is not None:
        files["pending_restore.json"] = pr
    for n in LOG_NAMES:
        s = _read(data_dir / "logs" / n)
        if s is not None:
            files[f"logs/{n}"] = s
    if devices:
        files["设备.txt"] = devices
    try:
        fp = fingerprint()
    except OSError:
        fp = "读不到"
    head = [f"{app} {version} 诊断信息",
            f"程序指纹：{fp}",
            f"导出时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"系统：{platform.platform()}",
            f"Python：{sys.version.split()[0]}",
            "",
            "里面有：" + "、".join(files) if files else "里面有：（没有找到日志和配置）",
            "用户名、电脑名、用户目录已换成 <名字> / <本机>。"]
    files = {"说明.txt": "\n".join(head) + "\n", **files}
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, clean(text))
    tmp.replace(dest)
    return list(files)


def device_text(rows: list[str], infos: dict[str, object], other: str = "") -> str:
    """设备.txt：状态一行一台，再附各卡片最近一次读数（JSON，读不了的值转成字符串）。"""
    out = ["== 设备 ==", *(rows or ["（没有读到设备）"]), "", "== 最近读数 =="]
    for k, v in infos.items():
        if v:
            out.append(f"[{k}]")
            out.append(json.dumps(v, ensure_ascii=False, indent=1, default=str))
    if other:
        out += ["", "== 其他外设 ==", other]
    return "\n".join(out) + "\n"
