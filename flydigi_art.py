"""飞智手柄线框图 + 按键位置（手柄测试的示意图用，2026-12-04）。

**不随 Presto 分发**：运行时从用户本机装的飞智空间站（`resources\\app.asar`）里读，和官方「手柄测试」页同一份：
- `device_wireframe_<代号>-*.js`：React 写的 SVG（`e.createElement(标签, 属性, 子元素…)`），这里转成 SVG 文本；
- `device_config_<代号>-*.js`：`supported_keys`，每个键的 id（同 `flydigi` ControllerKey）/ 形状 / 位置 / 大小 / 旋转，
  坐标和线框图同一套（八爪鱼 4 = 508×421）。
转好的存在 `<数据目录>\\flydigi_art\\<代号>.svg|.json`，空间站升级（asar 修改时间变了）时重转。只读，不改空间站的文件。
"""
from __future__ import annotations

import json
import os
import re
import struct
import sys
from pathlib import Path

# React 会把这些驼峰属性写成带横线的 SVG 属性；其余（viewBox、stdDeviation、gradientUnits…）SVG 本来就是驼峰
_DASHED = {"fillOpacity", "fillRule", "clipRule", "clipPath", "stopColor", "stopOpacity", "floodColor", "floodOpacity",
           "colorInterpolationFilters", "strokeWidth", "strokeLinecap", "strokeLinejoin", "strokeOpacity",
           "strokeMiterlimit", "strokeDasharray", "strokeDashoffset", "fontSize", "fontFamily", "fontWeight",
           "textAnchor", "dominantBaseline", "maskType", "colorInterpolation", "shapeRendering", "vectorEffect"}


def _dash(k: str) -> str:
    return re.sub(r"[A-Z]", lambda m: "-" + m.group(0).lower(), k) if k in _DASHED else k


# ---------------- 小型 JS 字面量解析（只够读这两种文件） ----------------
class _Parser:
    def __init__(self, s: str, i: int = 0) -> None:
        self.s, self.i = s, i

    def ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n":
            self.i += 1

    def peek(self) -> str:
        self.ws()
        return self.s[self.i] if self.i < len(self.s) else ""

    def eat(self, t: str) -> None:
        self.ws()
        if not self.s.startswith(t, self.i):
            raise ValueError(f"位置 {self.i} 应为 {t!r}：{self.s[self.i:self.i + 40]!r}")
        self.i += len(t)

    def value(self):
        c = self.peek()
        if c in "\"'":
            return self.string()
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c == "!":  # !0 / !1
            self.i += 1
            return not self.value()
        m = re.compile(r"-?(\d+\.?\d*|\.\d+)(e-?\d+)?").match(self.s, self.i)
        if m:
            self.i = m.end()
            v = float(m.group(0))
            return int(v) if v.is_integer() and "." not in m.group(0) else v
        m = re.compile(r"[A-Za-z_$][\w$.]*").match(self.s, self.i)
        if m:
            self.i = m.end()
            word = m.group(0)
            if self.peek() == "(":  # e.createElement(...)
                return self.call(word)
            return {"null": None, "true": True, "false": False}.get(word, ("ident", word))
        raise ValueError(f"位置 {self.i} 读不懂：{self.s[self.i:self.i + 40]!r}")

    def string(self) -> str:
        q = self.s[self.i]
        self.i += 1
        out = []
        while self.s[self.i] != q:
            if self.s[self.i] == "\\":
                self.i += 1
            out.append(self.s[self.i])
            self.i += 1
        self.i += 1
        return "".join(out)

    def obj(self) -> dict:
        self.eat("{")
        out = {}
        while self.peek() != "}":
            if self.s.startswith("...", self.i):  # {...t}：外面传进来的属性，不要
                self.i += 3
                self.value()
            else:
                if self.peek() in "\"'":
                    k = self.string()
                else:
                    m = re.compile(r"[\w$]+").match(self.s, self.i)
                    k = m.group(0)
                    self.i = m.end()
                self.eat(":")
                out[k] = self.value()
            if self.peek() == ",":
                self.i += 1
        self.eat("}")
        return out

    def arr(self) -> list:
        self.eat("[")
        out = []
        while self.peek() != "]":
            out.append(self.value())
            if self.peek() == ",":
                self.i += 1
        self.eat("]")
        return out

    def call(self, fn: str):
        self.eat("(")
        args = []
        while self.peek() != ")":
            args.append(self.value())
            if self.peek() == ",":
                self.i += 1
        self.eat(")")
        if fn.endswith("createElement"):
            return ("el", args[0], args[1] if len(args) > 1 and isinstance(args[1], dict) else {}, args[2:])
        return ("call", fn, args)


def _num(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return repr(v).rstrip("0").rstrip(".") if "e" not in repr(v) else f"{v:.6f}"
    return str(v)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")


def _svg(node) -> str:
    if not (isinstance(node, tuple) and node and node[0] == "el"):
        return ""
    _, tag, props, kids = node
    if tag == "g" and re.match(r"url\(#filter\d+_f_", str(props.get("filter", ""))):
        return ""  # 地面的模糊投影：Qt 的 SVG 不支持滤镜，画出来是一块硬的渐变
    attrs = "".join(f' {_dash(k)}="{_esc(_num(v) if not isinstance(v, str) else v)}"'
                    for k, v in props.items() if not isinstance(v, (dict, list, tuple)) and v is not None)
    inner = "".join(_svg(k) for k in kids)
    return f"<{tag}{attrs}>{inner}</{tag}>" if inner else f"<{tag}{attrs}/>"


def wireframe_svg(js: str) -> str:
    """device_wireframe_*.js → SVG 文本（取第一个 createElement("svg", …)）。"""
    m = re.search(r'[\w$]+\.createElement\("svg"', js)
    if not m:
        raise ValueError("没有 svg")
    p = _Parser(js, m.start())
    name = re.compile(r"[\w$.]+").match(js, p.i)
    p.i = name.end()
    node = p.call(name.group(0))
    out = _svg(node)
    if 'xmlns="' not in out[:200]:
        out = out.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    return out


def keys_config(js: str) -> list[dict]:
    """device_config_*.js → supported_keys 列表。"""
    m = re.search(r"=\s*\[\s*\{", js)
    if not m:
        raise ValueError("没有按键表")
    p = _Parser(js, js.index("[", m.start()))
    return [k for k in p.arr() if isinstance(k, dict) and "id" in k]


# ---------------- 读空间站的 app.asar ----------------
def asar_files(path: str) -> dict[str, tuple[int, int]]:
    """asar 里的文件：路径 → (绝对偏移, 长度)。没解包的才有。"""
    with open(path, "rb") as f:
        head = f.read(16)
        size = struct.unpack("<I", head[12:16])[0]
        hdr = json.loads(f.read(size))
    base = 16 + size
    out = {}

    def walk(node, prefix):
        for k, v in node.get("files", {}).items():
            q = prefix + "/" + k
            if "files" in v:
                walk(v, q)
            elif not v.get("unpacked") and "offset" in v:
                out[q] = (base + int(v["offset"]), int(v.get("size", 0)))
    walk(hdr, "")
    return out


def install_dirs() -> list[Path]:
    """飞智空间站可能装在哪：卸载注册表里的安装目录 + 正在跑的服务所在目录 + 常见位置。"""
    found: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for sub in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
                    try:
                        k = winreg.OpenKey(root, sub)
                    except OSError:
                        continue
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            s = winreg.OpenKey(k, winreg.EnumKey(k, i))
                            name = str(winreg.QueryValueEx(s, "DisplayName")[0])
                            if "Flydigi" in name or "飞智" in name:
                                loc = winreg.QueryValueEx(s, "InstallLocation")[0]
                                if loc:
                                    found.append(Path(loc))
                        except OSError:
                            continue
        except ImportError:
            pass
        for drive in "CDEFGHIJK":
            for rel in (r"Flydigi Space Station", r"Program Files\Flydigi Space Station",
                        r"Program Files (x86)\Flydigi Space Station"):
                found.append(Path(f"{drive}:\\{rel}"))
    seen, out = set(), []
    for d in found:
        key = str(d).lower().rstrip("\\")
        if key not in seen and (d / "resources" / "app.asar").is_file():
            seen.add(key)
            out.append(d)
    return out


def _pick(files: dict, kind: str, code: str) -> tuple[int, int] | None:
    pat = re.compile(rf"/{kind}_{re.escape(code)}-[\w-]+\.js$")
    for q, v in files.items():
        if pat.search(q) and "/renderer/" in q:
            return v
    for q, v in files.items():
        if pat.search(q):
            return v
    return None


def load(code: str, cache_dir: Path, install: Path | None = None) -> dict | None:
    """某型号（飞智设备代号，八爪鱼 4 = f4）的线框图和按键表：{"svg": 文本, "keys": [...], "size": (宽, 高)}。
    先看缓存（空间站没升级就直接用），没有再从 app.asar 转。找不到空间站 / 没有这个型号时 None。"""
    if not code or not re.fullmatch(r"[\w-]+", code):
        return None
    dirs = [install] if install else install_dirs()
    for d in dirs:
        asar = d / "resources" / "app.asar"
        try:
            stamp = f"{asar.stat().st_mtime_ns}:{asar.stat().st_size}"
        except OSError:
            continue
        svg_p, js_p = cache_dir / f"{code}.svg", cache_dir / f"{code}.json"
        try:
            meta = json.loads(js_p.read_text(encoding="utf-8"))
            if meta.get("stamp") == stamp and svg_p.is_file():
                return {"svg": svg_p.read_text(encoding="utf-8"), "keys": meta["keys"], "size": tuple(meta["size"])}
        except (OSError, ValueError, KeyError):
            pass
        try:
            files = asar_files(str(asar))
            w, c = _pick(files, "device_wireframe", code), _pick(files, "device_config", code)
            if not w or not c:
                continue
            with open(asar, "rb") as f:
                f.seek(w[0])
                wjs = f.read(w[1]).decode("utf-8")
                f.seek(c[0])
                cjs = f.read(c[1]).decode("utf-8")
            svg = wireframe_svg(wjs)
            keys = keys_config(cjs)
        except (OSError, ValueError, KeyError, IndexError, UnicodeDecodeError):
            continue
        m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
        size = (float(m.group(1)), float(m.group(2))) if m else (508.0, 421.0)
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            svg_p.write_text(svg, encoding="utf-8")
            js_p.write_text(json.dumps({"stamp": stamp, "keys": keys, "size": size}, ensure_ascii=False),
                            encoding="utf-8")
        except OSError:
            pass
        return {"svg": svg, "keys": keys, "size": size}
    return None


if __name__ == "__main__":  # 只读诊断：python flydigi_art.py f4 输出目录
    code = sys.argv[1] if len(sys.argv) > 1 else "f4"
    out = Path(sys.argv[2] if len(sys.argv) > 2 else os.environ.get("TEMP", ".")) / "flydigi_art"
    print("空间站：", install_dirs())
    art = load(code, out)
    print("结果：", None if art is None else (art["size"], len(art["keys"]), len(art["svg"])), "→", out)
