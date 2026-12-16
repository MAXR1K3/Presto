"""
参与适配 → 开发简报：把用户提交的材料整理成开发要用的东西（`adapt-device` 技能第 1 步）。

能读三种输入：
  - 用户导出的报告 .txt（`Presto-体检-…txt`，后面附「机读数据」JSON）
  - Presto 数据目录里的进度文件 `adapt\\<vid>-<pid>.json`（含录制文件原文、第 3 步结果）
  - 「vid:pid」（如 1532:00d4）：到 %APPDATA%\\MouseSceneSwitcher\\adapt 找进度文件

输出（Markdown，打在终端；--json 输出机读）：
  设备身份 / 协议家族（仓库里已有的模块）/ 控制接口候选 / 第 2 步每项录到的命令（完整十六进制）/
  同一组里**随设置值变化的字节位置**（推协议用）/ 第 3 步测试结果 / 按类型的开发清单。

只读文件，不和设备通信。用法：
  python tools/adapt_intake.py <报告.txt | 进度.json | vid:pid> [--json]
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 厂商号 → 仓库里已有的协议模块（同一家的设备先看这个模块能不能直接用）
FAMILIES = {
    0x1532: ("雷蛇", "razer_hid.py", "90 字节特性报告（报告 ID 0，91 字节），命令类 / 命令号；NATIVE_MODELS 加一行就能正式支持同协议的鼠标"),
    0x046D: ("罗技", "logitech_hidpp.py", "HID++ 2.0（短 7 / 长 20 字节），按功能号"),
    0x0B05: ("华硕 ROG", "rog_mouse.py", "64 字节输出 / 输入；Omni 接收器 03 xx 命令"),
    0x3710: ("Pulsar", "pulsar_x2cl.py", "17 字节输出报告 ID 0x08，厂商页 0xFF02（Nordic 方案，很多国产鼠标同方案）"),
    0x1038: ("赛睿", "arctis_nova.py", "64 字节 WriteFile，06 xx 命令"),
    0x1CA6: ("无缺", "babao60he.py", "64 字节，厂商页 0xFFB0，02 03 xx"),
    0x5249: ("Rakka", "rakka60atlas.py", "[序号低, 序号高, 命令, 00, 参数]，厂商页 0xFF43"),
    0x14ED: ("舒尔", "shure_mv7.py", "64 字节，CRC-16/ARC，写后确认包"),
}


def load(arg: str) -> dict:
    """→ {device, interfaces, software, notes, capture(分析结果) | None, verify, session?}"""
    p = Path(arg)
    if not p.exists() and ":" in arg and len(arg) <= 9:
        vid, pid = (int(x, 16) for x in arg.split(":"))
        base = Path(os.environ.get("MSW_DATA_DIR") or Path(os.environ.get("APPDATA", "")) / "MouseSceneSwitcher")
        p = base / "adapt" / f"{vid:04x}-{pid:04x}.json"
        if not p.exists():
            raise SystemExit(f"没有进度文件：{p}")
        return from_session(json.loads(p.read_text("utf-8")), vid, pid)
    text = p.read_text("utf-8")
    if "----- 机读数据（JSON，请保留）-----" in text:
        import adapt_report
        return adapt_report.parse_file(text)
    data = json.loads(text)
    if "marks" in data:  # 进度文件：文件名就是 vid-pid
        vid, pid = (int(x, 16) for x in p.stem.split("-"))
        return from_session(data, vid, pid)
    return data


def from_session(s: dict, vid: int, pid: int) -> dict:
    """进度文件 → 和报告同样的结构（设备信息尽量从本机现在插着的设备补上）。"""
    import adapt_capture
    rep = {"device": {"vid": vid, "pid": pid, "brand": "", "product": "", "category": s.get("category", "other")},
           "interfaces": [], "software": [], "notes": {}, "verify": s.get("verify") or [], "capture": None}
    try:
        import adapt_report
        import drivers
        g = next((g for g in drivers.scan() if g["vid"] == vid and g["pid"] == pid), None)
        if g:
            full = adapt_report.build(g, software=[])
            rep.update(device=full["device"], interfaces=full["interfaces"])
    except Exception:  # noqa: BLE001  不在本机 / 不是 Windows：只用进度文件
        pass
    if s.get("capture"):
        acts = adapt_capture.actions_for(rep["device"]["category"])
        rep["capture"] = adapt_capture.analyze(s, s["capture"], acts, vid, pid)
    return rep


def varying_bytes(rows: list[dict]) -> list[dict]:
    """同一组里几个「改设置」动作的第一条命令：长度 / 报告 ID 一样时，列出值不一样的字节位置。"""
    out = []
    groups: dict[str, list[dict]] = {}
    for r in rows:
        if r["status"] == "done" and r["kind"] == "change" and r["sends"]:
            groups.setdefault(r["group"], []).append(r)
    for g, rs in groups.items():
        firsts = [(r["text"], r["sends"][0]) for r in rs]
        shape = {(e["dir"], e["id"], len(e["x"])) for _, e in firsts}
        if len(firsts) < 2 or len(shape) != 1:
            continue
        bs = [bytes.fromhex(e["x"]) for _, e in firsts]
        pos = [i for i in range(len(bs[0])) if len({b[i] for b in bs}) > 1]
        out.append({"group": g, "positions": pos,
                    "values": [(t, " ".join(f"{bytes.fromhex(e['x'])[i]:02X}" for i in pos)) for t, e in firsts]})
    return out


def checklist(cat: str) -> list[str]:
    common = ["drivers.py：加正式支持的 Driver（status = supported，排在同品牌只读驱动前面）",
              "测试：tests/test_<设备>.py 用模拟设备（按真机读数做）；**凡是走 Applier 写设备的测试都 patch 掉真设备枚举**",
              "文档：模块开头写协议 / 真机读数 / 坑；README「支持的设备」加一行",
              "packaging/build.sh 的 cp 列表（新模块）"]
    per = {
        "mouse": ["协议模块：read_all_<x>()（格式同 pulsar_x2cl.read_all_info：brand / model / key / uid（鼠标自己的序列号）/ online / battery / polling_rate / dpi / rates / connection）、"
                  "set_polling_<x>(hz) → (已设, 休眠)、set_dpi_<x>(dpi | {key: (档, 值)}) → [{key, stage, old, new} | {key, offline}]",
                  "scene_switcher.Applier._set_polling / _set_dpi 加一路；mouse_switcher Controller.read_mouse 合进 devices",
                  "MouseCard.set_brand / MainWindow.mouse_name / _on_mouse_info 自动下图：加品牌",
                  "product_images：加来源（官网商品页 JSON-LD 优先，fetch_page 现成）"],
        "keyboard": ["协议模块：读当前板载配置 / 配置名、切换（写后读回）；场景字段（参考 keyboard_profile / rakka_profile）",
                     "scene_switcher：场景字段 + Applier 写 / baseline / 恢复；场景页加卡片；设备页 KeyboardCard"],
        "audio": ["协议模块：读状态、只开放验证过的写入（参考 arctis_nova / shure_mv7 的白名单）",
                  "scene_switcher：场景字段 + Applier；设备页卡片"],
    }
    return per.get(cat, per["mouse"]) + common


def brief(rep: dict) -> str:
    d = rep["device"]
    vid, pid = d["vid"], d["pid"]
    L = [f"# 适配简报：{d.get('brand') or ''} {d.get('product') or ''}  {vid:04X}:{pid:04X}", ""]
    L.append(f"- 类型：{d.get('category')}　现状：{d.get('status', '?')}（驱动 {d.get('driver') or '无'}）")
    fam = FAMILIES.get(vid)
    L.append(f"- 协议家族：{fam[0]} → `{fam[1]}`（{fam[2]}）" if fam else "- 协议家族：仓库里没有同厂商模块，看接口形状 / 抓包推")
    sims = sorted({n for i in rep.get("interfaces", []) for n in i.get("similar", [])})
    if sims:
        L.append(f"- 接口形状像：{'、'.join(sims)}")
    n = rep.get("notes") or {}
    if n.get("driver") or n.get("text"):
        L.append(f"- 用户补充：{n.get('driver', '')} {n.get('text', '')}".rstrip())
    if rep.get("software"):
        L.append(f"- 相关软件：{'、'.join(rep['software'])}")
    L += ["", "## 控制接口候选（厂商自定义页 / 大特性报告）"]
    cands = [i for i in rep.get("interfaces", []) if i["usage_page"] >= 0xFF00 or i["feature_len"] > 9 or i["out_len"] > 9]
    for i in cands or rep.get("interfaces", []):
        L.append(f"- 接口 {i['interface']} 用途页 {i['usage_page']:04X}/{i['usage']:04X} 输入 {i['in_len']} 输出 {i['out_len']}"
                 f" 特性 {i['feature_len']} 报告 ID {i.get('reports') or {}}")
    cap = rep.get("capture")
    L += ["", "## 录设置：录到的命令"]
    if not cap:
        L.append("- 没有（用户没录设置，或只做了测试）")
    else:
        L.append(f"- 网页 {cap.get('page') or '未知'}，对上 {cap['matched']} 项、没录到 {cap['empty']} 项，核对 {cap['checks']}")
        for r in cap["actions"]:
            if r["status"] != "done" or not r["sends"]:
                continue
            L.append(f"- [{r['group']}] {r['text']}" + (f"（核对：{r['check']}）" if r["check"] else ""))
            for e in r["sends"][:6]:
                L.append(f"    `{e['dir']} id={e['id']:02X} {e['x']}`")
            for e in r["replies"][:2]:
                L.append(f"    回复 `{e['dir']} id={e['id']:02X} {e['x'][:96]}`")
        vb = varying_bytes(cap["actions"])
        if vb:
            L += ["", "### 随设置值变化的字节（第一条命令，从 0 数，含报告 ID 之后的数据）"]
            for v in vb:
                L.append(f"- {v['group']}：位置 {v['positions']}　" + "；".join(f"{t} → {x}" for t, x in v["values"]))
    L += ["", "## 测试结果"]
    for res in rep.get("verify") or []:
        L.append(f"- {res['kind']} · {res['driver']} · {res['created']}：通过 {res['pass']} 失败 {res['fail']}"
                 + ("" if res["restored"] else "（有项没改回！）"))
        for it in res["items"]:
            L.append(f"    {it['name']}（{it['key']}）{it['verdict']}  原值 {it['original']}  "
                     + "  ".join(f"{t['value']}→{t['got']}" for t in it["tests"]))
    if not rep.get("verify"):
        L.append("- 没有")
    L += ["", "## 开发清单（照 Basilisk Mobile 2026-12-02 的做法）"] + [f"- [ ] {x}" for x in checklist(d.get("category", "mouse"))]
    return "\n".join(L)


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    rep = load(argv[0])
    if "--json" in argv:
        print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
    else:
        print(brief(rep))


if __name__ == "__main__":
    main(sys.argv[1:])
