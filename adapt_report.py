"""
帮忙适配 · 第 1 步「设备体检报告」：把一台还没有驱动的外设的信息整理成一份报告，用户导出后发给开发者。

只读、不和设备通信：
  - 设备身份、各接口的用途页 / 报告长度 / 报告 ID 都来自 Windows（0 访问权限打开，读系统缓存的报告描述）；
  - 不向设备发任何命令（不明设备上，别家协议的「读取」命令可能被当成别的命令，所以不做探测）；
  - 「形状相近」只按接口特征和已支持设备比对；
  - 「电脑上的相关软件」只看 Windows 安装记录里的软件名。
隐私：不含序列号、设备路径（路径里带实例号 / 序列号）、电脑名、用户名。导出前界面会把全文给用户看。
"""
from __future__ import annotations

import json
import re
import sys
import time

import drivers
import hidio

REPORT_VERSION = 1

USAGE_NAMES = {
    (0x01, 0x01): "指针", (0x01, 0x02): "鼠标", (0x01, 0x04): "手柄", (0x01, 0x05): "手柄",
    (0x01, 0x06): "键盘", (0x01, 0x80): "系统控制（电源键）", (0x0C, 0x01): "多媒体键",
    (0x0B, 0x05): "耳机电话控制",
}

# 已支持设备的控制接口特征（数值和各模块里的常量一致，tests/test_adapt_report.py 核对）。
# 只收够特别的特征：「64 字节厂商页」这种很多设备都有的不算相近
SIGNATURES = [
    ("Pulsar X2 CrazyLight", "厂商页 FF02 · 17 字节 · 报告 ID 08",
     lambda c: c["usage_page"] == 0xFF02 and c["out_len"] == 17 and c["in_len"] == 17),
    ("八宝 60 HE（无缺）", "厂商页 FFB0", lambda c: c["usage_page"] == 0xFFB0 and c["out_len"] > 0),
    ("Rakka 60 Atlas", "厂商页 FF43 · 64 字节",
     lambda c: c["usage_page"] == 0xFF43 and c["out_len"] in (64, 65) and c["vid"] != 0x046D),
    ("赛睿 Arctis Nova Pro", "厂商页 FFC0 · 64 字节", lambda c: c["usage_page"] == 0xFFC0 and c["out_len"] == 64),
    ("罗技 HID++", "厂商页 FF00 / FF43 · 7 或 20 字节",
     lambda c: c["usage_page"] in (0xFF00, 0xFF43) and c["out_len"] in (7, 20)),
    ("雷蛇", "91 字节特性报告", lambda c: c["feature_len"] == 91),
]

# 软件名里很常见、不能用来认品牌的词
_GENERIC = {"usb", "receiver", "dongle", "gaming", "mouse", "keyboard", "wireless", "wired", "device", "hid",
            "driver", "the", "pro", "mini", "max", "ultra", "plus", "air", "lite", "edition", "方案", "2.4g",
            "8k", "4k", "1k", "rgb", "audio", "headset", "and"}

def usage_name(page: int, usage: int) -> str:
    if page >= 0xFF00:
        return "厂商自定义"
    return USAGE_NAMES.get((page, usage), "")


def _ids(ids) -> str:
    return "无报告 ID" if list(ids) == [0] else "报告 ID " + " / ".join(f"{i:02X}" for i in ids)


def similar_to(c: dict) -> list[tuple[str, str]]:
    """这个接口和哪些已支持设备的控制接口形状相同：[(设备, 特征)]。"""
    # 一般只比厂商自定义接口；雷蛇的控制报告挂在标准鼠标 / 键盘接口的 91 字节特性报告上，也要比
    vendor = c.get("usage_page", 0) >= 0xFF00 or c.get("feature_len") == 91
    return [(name, feat) for name, feat, fn in SIGNATURES if vendor and fn(c)]


def brand_tokens(group: dict) -> list[str]:
    """从品牌 / 产品名里取能认软件的词（小写）。芯片方案厂的名字不算品牌。"""
    words = []
    brand = group.get("brand", "")
    if not brand.endswith("方案"):
        words += re.findall(r"[A-Za-z][A-Za-z0-9]+|[一-鿿]{2,}", brand)
    prod = (group.get("product") or "").split()
    words += re.findall(r"[A-Za-z][A-Za-z0-9]+", prod[0]) if prod else []
    out = []
    for w in words:
        w = w.lower()
        if len(w) >= 3 or re.match(r"[一-鿿]", w):
            if w not in _GENERIC and w not in out:
                out.append(w)
    return out


def installed_software() -> list[dict]:
    """Windows 安装记录里的软件：[{name, publisher}]。"""
    if sys.platform != "win32":
        return []
    import winreg
    from game_locator import _reg_values
    rows = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        rows += _reg_values(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", ("DisplayName", "Publisher"))
    out, seen = [], set()
    for r in rows:
        name = (r.get("DisplayName") or "").strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append({"name": name, "publisher": (r.get("Publisher") or "").strip()})
    return out


def related_software(group: dict, software: list[dict]) -> list[str]:
    toks = brand_tokens(group)
    if not toks:
        return []
    out = []
    for s in software:
        text = f"{s['name']} {s['publisher']}".lower()
        # 只要求词头对齐：asus 能配上 ASUSTeK，vxe 不会配上 nvxedit 这类词中间的字母
        if any(re.search(rf"(?<![a-z0-9]){re.escape(t)}", text) for t in toks):
            out.append(s["name"])
    return out[:6]


def build(group: dict, software: list[dict] | None = None, notes: dict | None = None) -> dict:
    """一台设备的体检报告（dict，可存成 JSON）。group 是 drivers.scan() 里的一项；
    接口带 reports（测试 / 演示模式）就不再问 Windows。"""
    interfaces = []
    for c in sorted(group.get("collections", []), key=lambda c: (hidio.interface_number(c.get("path", "")) or 0,
                                                                   c["usage_page"], c["usage"])):
        reports = c.get("reports")
        if reports is None:
            try:
                reports = hidio.report_layout(c["path"]) if c.get("path") else {}
            except hidio.HidError:
                reports = {}
        interfaces.append({
            "interface": hidio.interface_number(c.get("path", "")) if c.get("path") else c.get("interface"),
            "usage_page": c["usage_page"], "usage": c["usage"],
            "in_len": c["in_len"], "out_len": c["out_len"], "feature_len": c["feature_len"],
            "reports": reports,
            "similar": [n for n, _ in similar_to({**c, "vid": group["vid"]})],
        })
    version = next((c["version"] for c in group.get("collections", []) if c.get("version") is not None), None)
    if software is None:
        try:
            software = installed_software()
        except OSError:
            software = []
    return {
        "report": "presto-device-checkup", "report_version": REPORT_VERSION,
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "device": {
            "brand": group.get("brand", ""), "product": group.get("product", ""),
            "manufacturer": group.get("manufacturer", ""),
            "vid": group["vid"], "pid": group["pid"], "version": version,
            "category": group.get("category", "other"), "status": group.get("status", "unsupported"),
            "driver": group.get("driver_label", ""),
        },
        "interfaces": interfaces,
        "software": related_software(group, software),
        "notes": notes or {},
    }


def _hexver(v) -> str:
    return f"{v >> 8:X}.{v & 0xFF:02X}" if isinstance(v, int) else "—"


def text(rep: dict, app: str = "Presto") -> str:
    """给人看的报告全文（界面预览 / 复制 / 文件开头）。"""
    d = rep["device"]
    L = [f"{app} 设备体检报告 · {rep['created']}",
         "已脱敏：没有序列号、设备路径、用户名、电脑名。", "",
         "设备"]
    L.append(f"  名称      {d['product'] or '（设备没有报告名字）'}")
    if d["manufacturer"]:
        L.append(f"  厂商名    {d['manufacturer']}")
    L.append(f"  品牌      {d['brand']}")
    L.append(f"  厂商号    {d['vid']:04X}    型号号 {d['pid']:04X}    版本号 {_hexver(d['version'])}")
    L.append(f"  类型      {drivers.CATEGORY_NAMES.get(d['category'], d['category'])}"
             f"    支持情况 {drivers.STATUS_NAMES.get(d['status'], d['status'])}"
             + (f"（驱动 {d['driver']}）" if d["driver"] else ""))
    L += ["", f"接口（{len(rep['interfaces'])} 个；长度是 Windows 的报告长度，含开头 1 字节报告 ID）"]
    for i in rep["interfaces"]:
        name = usage_name(i["usage_page"], i["usage"])
        head = f"  接口 {i['interface']}" if i["interface"] is not None else "  接口"
        L.append(f"{head:<9} 用途页 {i['usage_page']:04X}/{i['usage']:04X}" + (f"  {name}" if name else ""))
        lens = [f"{k} {i[f]} 字节" for k, f in (("输入", "in_len"), ("输出", "out_len"), ("特性", "feature_len"))
                if i[f]]
        ids = [f"{k}{_ids(i['reports'][r])}" for k, r in (("输入 ", "input"), ("输出 ", "output"), ("特性 ", "feature"))
               if i["reports"].get(r)]
        L.append("            " + "  ".join(lens or ["没有报告"]) + ("  ·  " + "  ".join(ids) if ids else ""))
    sims = [(i, n) for i in rep["interfaces"] for n in i["similar"]]
    L += ["", "形状相近的已支持设备（只看接口格式，命令不一定一样）"]
    if sims:
        feats = {n: f for n, f, _ in SIGNATURES}
        L += [f"  接口 {i['interface'] if i['interface'] is not None else ''} 用途页 {i['usage_page']:04X}"
              f" → {n}（{feats.get(n, '')}）" for i, n in sims]
    else:
        L.append("  没有")
    L += ["", "电脑上的相关软件"]
    L += [f"  {s}" for s in rep["software"]] or ["  没找到"]
    n = rep.get("notes") or {}
    if any(n.get(k) for k in ("driver", "text")):
        L += ["", "用户补充"]
        if n.get("driver"):
            L.append("  官方驱动  " + n["driver"])
        if n.get("text"):
            L += ["  说明"] + [f"    {x}" for x in n["text"].splitlines()]
    if rep.get("capture"):
        import adapt_capture
        L += adapt_capture.text(rep["capture"])
    if rep.get("verify"):
        import adapt_verify
        L += adapt_verify.text(rep["verify"])
    return "\n".join(L)


def _private_words() -> list[str]:
    """本机的用户名、电脑名、用户目录：报告里一律不能出现。"""
    import os
    words = [os.environ.get(k, "") for k in ("USERNAME", "COMPUTERNAME", "USERDOMAIN")]
    words += [os.path.expanduser("~")]
    return sorted({w for w in words if len(w) >= 3}, key=len, reverse=True)


def scrub(s: str, words: list[str] | None = None) -> str:
    """脱敏：把用户名 / 电脑名 / 用户目录换成占位（不分大小写）。序列号、设备路径在 build 时就没收。"""
    for w in (_private_words() if words is None else words):
        b = r"(?<![0-9A-Za-z])", r"(?![0-9A-Za-z])"  # 只换整词：命令的十六进制串里碰巧有同样的字母不动
        s = re.sub(b[0] + re.escape(w) + b[1], "<本机>" if ("\\" in w or "/" in w) else "<名字>", s, flags=re.I)
        s = re.sub(b[0] + re.escape(json.dumps(w)[1:-1]) + b[1], "<本机>", s, flags=re.I)  # JSON 里转义过的路径
    return s


def file_text(rep: dict, app: str = "Presto") -> str:
    """导出 / 发送的文件：前面是给人看的全文，后面附机读数据（开发者用脚本读）。整份脱敏。"""
    return scrub(text(rep, app) + "\n\n----- 机读数据（JSON，请保留）-----\n"
                 + json.dumps(rep, ensure_ascii=False, indent=1) + "\n")


def parse_file(s: str) -> dict:
    """开发者读回导出的文件。"""
    return json.loads(s.split("----- 机读数据（JSON，请保留）-----", 1)[1])


def file_name(rep: dict) -> str:
    d = rep["device"]
    brand = (d["brand"] or "").split()[0] if d["brand"] and not d["brand"].endswith("方案") else ""
    prod = d["product"] or f"{d['vid']:04X}-{d['pid']:04X}"
    if brand and prod.lower().startswith(brand.lower()):
        brand = ""
    stem = re.sub(r'[\\/:*?"<>|\s]+', "-", "-".join(x for x in ("Presto-体检", brand, prod) if x)).strip("-")
    return f"{stem}-{rep['created'][:10].replace('-', '')}.txt"


if __name__ == "__main__":  # 真机只读：列出所有未支持外设的报告
    for g in drivers.scan():
        if g["status"] == "unsupported" and g["category"] != "other":
            print(text(build(g)), "\n")
