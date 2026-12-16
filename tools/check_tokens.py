"""设计 token 门禁：界面代码里不许新增写死的颜色 / 字号。

    python tools/check_tokens.py            检查（有新增就退出码 1）
    python tools/check_tokens.py --update   把现状写进基线（修掉旧值后用，让基线只减不增）

规则
- 颜色、字号一律从 tokens.py 取（tk.color / tk.css / tk.font / tk.numeric_font / tk.F_* …）。
- 老代码里已有的写死值记在 tools/token_baseline.json（按「文件 + 这一行的内容」记，行号变了不算新增）。
  改动了那一行就算新增：顺手换成 token，或者确实该写死时在行尾加 `# token-ok: 理由`。
- 该写死的典型：产品插画（DeviceArt 画鼠标 / 耳机的金属、塑料色）、图标像素调色板、玻璃高光的纯白透明度。
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tools" / "token_baseline.json"
SKIP = {"tokens.py", "ui_kit.py", "ui_icons.py"}  # token 本身；界面组件库（WinUI 的颜色表在那里）；图标数据
MARK = "token-ok"

RULES = [
    ("十六进制颜色", re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?\b|[\"']#[0-9a-fA-F]{3}[\"']")),
    ("QColor 数值", re.compile(r"QColor\(\s*\d")),
    ("写死字号", re.compile(r"set(?:Pixel|Point)Size(?:F)?\(\s*\d|font-size\s*:\s*\d")),
]


def files() -> list[Path]:
    return sorted(p for p in ROOT.iterdir()
                  if p.suffix in (".py", ".pyw") and p.name not in SKIP)


def scan(path: Path) -> list[tuple[int, str, str]]:
    """[(行号, 规则名, 去掉首尾空白的行)]，一行多处只记一次（按第一条命中的规则）。"""
    out = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if MARK in line:
            continue
        for name, rx in RULES:
            if rx.search(line):
                out.append((i, name, line.strip()))
                break
    return out


def current() -> dict[str, Counter]:
    return {p.name: Counter(t for _, _, t in scan(p)) for p in files()}


def load_baseline() -> dict[str, Counter]:
    if not BASELINE.exists():
        return {}
    return {k: Counter(v) for k, v in json.loads(BASELINE.read_text(encoding="utf-8")).items()}


def check() -> tuple[list[str], int]:
    """返回 (新增问题的说明, 基线里已经修掉的条数)。"""
    base = load_baseline()
    problems, fixed = [], 0
    for p in files():
        allowed = Counter(base.get(p.name, {}))
        seen = Counter()
        for no, name, text in scan(p):
            seen[text] += 1
            if seen[text] > allowed[text]:
                problems.append(f"{p.name}:{no}  {name}  {text[:110]}")
        fixed += sum((allowed - seen).values())
    return problems, fixed


def update() -> int:
    data = {k: dict(sorted(v.items())) for k, v in current().items() if v}
    BASELINE.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return sum(sum(v.values()) for v in data.values())


def main(argv: list[str]) -> int:
    if "--update" in argv:
        print(f"基线已更新：{update()} 处旧的写死值")
        return 0
    problems, fixed = check()
    if fixed:
        print(f"已修掉 {fixed} 处旧值，运行 --update 收紧基线")
    if problems:
        print(f"新增 {len(problems)} 处写死的颜色 / 字号（改用 tokens.py，确实要写死就在行尾加 # {MARK}: 理由）：")
        print("\n".join("  " + s for s in problems))
        return 1
    print("token 检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
