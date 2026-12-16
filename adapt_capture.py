"""
参与适配 · 「录设置」：动作清单、进度记录、把录到的命令按时间分到每个动作上。

做法（2026-12-02 简化后）：用户在浏览器里打开官方网页驱动，点书签栏上的「Presto 录制」（`bookmarklet()`，
脚本是 adapt_capture.js），脚本记下网页和设备之间的每条报告，**实时传回本机 Presto**（`LiveServer`，127.0.0.1）；
Presto 一项一项提示用户改设置，看到新命令就自动打勾、跳下一项（`Follower`）。传不回来时（网页禁止访问本机）
脚本照旧存在网页里，用户点「结束并下载」后把文件拖进来。
  - 「空闲」那几秒里出现的发送命令当成后台轮询（比如定时读电量），从其他动作里去掉（差 ≤2 字节也算：序号 / 校验）；
  - 同一组改成两个不同的值，开发者看哪个字节在变。

动作清单只留**必做**（场景会切的：鼠标回报率 / DPI / 板载配置，键盘板载配置 / 回报率，耳机降噪），
其他设置收进「多做几项（可选）」；最后统一一项「全部改回原来的」。
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path

SCRIPT_PATH = Path(__file__).with_name("adapt_capture.js")
CAPTURE_TOOL = "presto-webhid-capture"
IDLE_SECONDS = 5
SEND_DIRS = ("out", "fset")
DIR_NAMES = {"out": "发 输出", "fset": "发 特性", "fget": "收 特性", "in": "收 输入"}
NEAR_BYTES = 2  # 只差这么几个字节（序号、校验和）算同一条命令
MAX_REPLIES = 200
LIVE_PORT = 47615   # 录制脚本把命令传回 Presto 的本机端口（书签里写死，所以固定）
QUIET = 1.5         # 一项收到新命令后，安静这么久就算做完、跳下一项


def A(id: str, group: str, text: str, hint: str = "", same_as: str = "", kind: str = "change",
      more: bool = False) -> dict:
    return {"id": id, "group": group, "text": text, "hint": hint, "same_as": same_as, "kind": kind, "more": more}


SAVE_HINT = "网页有「应用 / 保存」的，改完点一下"

COMMON_START = [
    A("connect", "连接", "在网页里连上这台设备", "点网页上的「连接」，在弹出的列表里选它", kind="connect"),
    A("idle", "空闲", f"别动网页，等 {IDLE_SECONDS} 秒", kind="idle"),
]

MOUSE = [
    A("rate_500", "回报率", "回报率改成 500 Hz", SAVE_HINT),
    A("rate_1000", "回报率", "改成 1000 Hz"),
    A("rate_top", "回报率", "改成最高一档", "最高就是 1000 Hz 的点「没有这项」"),
    A("dpi_800", "DPI", "DPI 改成 800"),
    A("dpi_1600", "DPI", "改成 1600"),
    A("profile_2", "板载配置", "板载配置切到 2"),
    A("profile_1", "板载配置", "切回配置 1"),
]
MOUSE_MORE = [
    A("stage_2", "DPI 档位", "DPI 切到第 2 档", more=True),
    A("stage_1", "DPI 档位", "切回第 1 档", more=True),
    A("lod_1", "抬升高度", "抬升高度改成 1 mm", more=True),
    A("lod_2", "抬升高度", "改成 2 mm", more=True),
    A("motion_on", "动作同步", "打开动作同步", more=True),
    A("motion_off", "动作同步", "关掉动作同步", more=True),
    A("angle_on", "直线修正", "打开直线修正", more=True),
    A("angle_off", "直线修正", "关掉直线修正", more=True),
    A("ripple_on", "波纹控制", "打开波纹控制", more=True),
    A("ripple_off", "波纹控制", "关掉波纹控制", more=True),
    A("light_off", "灯光", "关掉灯光", more=True),
    A("light_on", "灯光", "打开灯光", more=True),
    A("sleep_1", "休眠时间", "休眠时间改成 1 分钟", more=True),
    A("sleep_10", "休眠时间", "改成 10 分钟", more=True),
]
KEYBOARD = [
    A("kprofile_2", "板载配置", "板载配置切到 2", SAVE_HINT),
    A("kprofile_1", "板载配置", "切回配置 1"),
    A("krate_1000", "回报率", "回报率改成 1000 Hz"),
    A("krate_top", "回报率", "改成最高一档", "最高就是 1000 Hz 的点「没有这项」"),
]
KEYBOARD_MORE = [
    A("act_15", "触发键程", "全部按键触发键程改成 1.5 mm", more=True),
    A("act_05", "触发键程", "改成 0.5 mm", more=True),
    A("rt_on", "快速触发", "打开快速触发", more=True),
    A("rt_off", "快速触发", "关掉快速触发", more=True),
    A("snap_on", "对向键优先", "打开对向键优先（SOCD）", more=True),
    A("snap_off", "对向键优先", "关掉对向键优先", more=True),
    A("winlock_on", "Win 键锁", "打开 Win 键锁", more=True),
    A("winlock_off", "Win 键锁", "关掉 Win 键锁", more=True),
    A("klight_off", "灯光", "关掉灯光", more=True),
    A("klight_on", "灯光", "打开灯光", more=True),
    A("kbright_20", "灯光亮度", "亮度调到最暗", more=True),
    A("kbright_100", "灯光亮度", "调到最亮", more=True),
]
AUDIO = [
    A("anc_on", "降噪", "打开主动降噪"),
    A("anc_off", "降噪", "关掉降噪"),
    A("anc_trans", "降噪", "切到通透模式"),
]
AUDIO_MORE = [
    A("eq_1", "均衡器", "换一个均衡器预设", more=True),
    A("eq_2", "均衡器", "再换一个", more=True),
    A("side_0", "监听", "麦克风监听调到最小", more=True),
    A("side_max", "监听", "调到最大", more=True),
    A("mic_nr_on", "麦克风降噪", "打开麦克风降噪", more=True),
    A("mic_nr_off", "麦克风降噪", "关掉麦克风降噪", more=True),
    A("alight_off", "灯光", "关掉灯光", more=True),
    A("alight_on", "灯光", "打开灯光", more=True),
]
COMMON_END = [A("restore", "改回", "全部改回原来的", "刚才改过的设置都改回去", kind="restore")]
BODIES = {"mouse": (MOUSE, MOUSE_MORE), "keyboard": (KEYBOARD, KEYBOARD_MORE), "audio": (AUDIO, AUDIO_MORE)}
CATEGORIES = [("mouse", "鼠标"), ("keyboard", "键盘"), ("audio", "耳机 / 麦克风")]


def actions_for(category: str, more: bool = False) -> list[dict]:
    """动作清单：连接 → 空闲 → 必做 →（可选的）→ 全部改回。"""
    core, extra = BODIES.get(category, BODIES["mouse"])
    return COMMON_START + core + (extra if more else []) + COMMON_END


def core_count(category: str) -> int:
    """要用户动手的必做项数（含最后的改回；连接 / 空闲是自动的不算）。"""
    return len(BODIES.get(category, BODIES["mouse"])[0]) + len(COMMON_END)


# 认得的官方网页驱动（厂商号 → (名字, 网址)）。只收实测打得开的；用户报告里录到的网页（capture.page）再加进来
WEB_DRIVERS = {
    0x3710: ("Pulsar 网页驱动", "https://bbb.pulsar.gg/"),
    0x1CA6: ("无缺网页驱动", "https://drives-hid.wuquestudio.cn/hub/performance"),
    0x5249: ("Rakka 网页驱动", "https://kb.rakka.dev/#/"),
}


def script_text(token: str = "", port: int = LIVE_PORT) -> str:
    """录制脚本；带 token 时会把命令实时传回本机 Presto。"""
    js = SCRIPT_PATH.read_text("utf-8")
    return js.replace("__PRESTO_PORT__", str(port)).replace("__PRESTO_TOKEN__", token)


def bookmarklet(token: str, port: int = LIVE_PORT) -> str:
    """书签栏用的 javascript: 链接（整段录制脚本，去掉注释和缩进）。"""
    import re
    import urllib.parse
    js = script_text(token, port)
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    lines = []
    for ln in js.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("//"):
            continue
        lines.append(ln)
    return "javascript:" + urllib.parse.quote(chr(10).join(lines), safe="(){}[];,.=:'+-*/!_$")


def new_token() -> str:
    return secrets.token_hex(8)


# ---- 进度（存在数据目录里，关掉对话框再打开能接着做）----
def new_session(category: str, now: float | None = None) -> dict:
    return {"version": 1, "category": category, "cur_start": None, "marks": [], "capture": None,
            "created": now or time.time()}


def session_path(data_dir: Path, vid: int, pid: int) -> Path:
    return Path(data_dir) / "adapt" / f"{vid:04x}-{pid:04x}.json"


def load_session(path: Path) -> dict | None:
    try:
        s = json.loads(Path(path).read_text("utf-8"))
        return s if isinstance(s, dict) and s.get("version") == 1 else None
    except (OSError, ValueError):
        return None


def save_session(path: Path, s: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False), "utf-8")
    tmp.replace(path)


def current_index(s: dict, actions: list[dict] | None = None) -> int:
    """下一项要做的位置：第一个还没有记录的动作（中途展开「可选」也对得上）。"""
    if actions is None:
        return len(s["marks"])
    done = {m["id"] for m in s["marks"]}
    return next((i for i, a in enumerate(actions) if a["id"] not in done), len(actions))


def begin(s: dict, now: float | None = None) -> None:
    """当前这一项开始计时（显示出来的那一刻）。已经在计时就不动。"""
    if s.get("cur_start") is None:
        s["cur_start"] = now or time.time()


def mark(s: dict, actions: list[dict], status: str, now: float | None = None) -> None:
    """当前这一项做完（done）/ 跳过（skipped），下一项从现在开始计时。"""
    i = current_index(s, actions)
    if i >= len(actions):
        return
    now = now or time.time()
    start = s.get("cur_start") or now
    s["marks"].append({"id": actions[i]["id"], "status": status, "start": start, "end": now})
    s["cur_start"] = now if current_index(s, actions) < len(actions) else None


def undo(s: dict, now: float | None = None) -> None:
    """上一项重做：撤掉它的记录，从现在重新计时（重做前那段时间的命令不算）。"""
    if s["marks"]:
        s["marks"].pop()
        s["cur_start"] = now or time.time()


def finished(s: dict, actions: list[dict]) -> bool:
    return current_index(s, actions) >= len(actions)


# ---- 录制文件 ----
class CaptureError(ValueError):
    pass


def parse_capture(text: str) -> dict:
    try:
        c = json.loads(text)
    except ValueError as e:
        raise CaptureError("不是录制文件（读不出内容）") from e
    if not isinstance(c, dict) or c.get("tool") != CAPTURE_TOOL:
        raise CaptureError("不是 Presto 录制脚本下载的文件")
    if not isinstance(c.get("events"), list) or not isinstance(c.get("devices"), list):
        raise CaptureError("录制文件不完整")
    return c


def _ms(t: float) -> float:
    return t * 1000.0


def _sends(evs: list[dict]) -> list[tuple]:
    return [(e["dir"], e["id"], e["x"]) for e in evs if e["dir"] in SEND_DIRS]


def compare(a: list[tuple], b: list[tuple]) -> str:
    """两次同样的操作发的命令：same 一样 / near 只差几个字节 / diff 不一样 / none 都没录到。"""
    if not a and not b:
        return "none"
    if a == b:
        return "same"
    if len(a) != len(b):
        return "diff"
    for (d1, i1, x1), (d2, i2, x2) in zip(a, b):
        if d1 != d2 or i1 != i2 or len(x1) != len(x2):
            return "diff"
        if sum(x1[k:k + 2] != x2[k:k + 2] for k in range(0, len(x1), 2)) > NEAR_BYTES:
            return "diff"
    return "near"


def analyze(s: dict, capture: dict, actions: list[dict], vid: int, pid: int) -> dict:
    """录制文件 + 进度 → 每个动作录到的命令。"""
    devs = capture.get("devices", [])
    mine = [i for i, d in enumerate(devs) if d.get("vendorId") == vid and d.get("productId") == pid]
    use = set(mine) if mine else set(range(len(devs)))
    events = sorted((e for e in capture["events"] if e.get("d") in use), key=lambda e: e["t"])
    marks = {m["id"]: m for m in s["marks"]}

    def window(m):
        return [e for e in events if _ms(m["start"]) <= e["t"] < _ms(m["end"])]

    idle = marks.get("idle")
    base_evs = [e for e in window(idle) if e["dir"] in SEND_DIRS] if idle and idle["status"] == "done" else []
    baseline = set(_sends(base_evs))
    by_id: dict[str, dict] = {}
    rows = []
    for a in actions:
        m = marks.get(a["id"])
        row = {"id": a["id"], "group": a["group"], "text": a["text"], "kind": a["kind"],
               "status": m["status"] if m else "todo", "sends": [], "replies": [], "background": 0, "check": ""}
        if m and m["status"] == "done":
            evs = window(m)
            if a["kind"] == "idle":
                row["sends"] = [e for e in evs if e["dir"] in SEND_DIRS]
            else:
                # 和后台命令一样或只差几个字节（序号 / 校验）的去掉：和实时打勾用同一个规则
                row["sends"] = [e for e in evs if e["dir"] in SEND_DIRS and not any(_near(e, b) for b in base_evs)]
                row["background"] = sum(e["dir"] in SEND_DIRS for e in evs) - len(row["sends"])
            replies = [e for e in evs if e["dir"] not in SEND_DIRS]
            row["replies"] = replies[:MAX_REPLIES]  # 有的设备一直在发输入报告：只留前面的
            row["replies_total"] = len(replies)
        by_id[a["id"]] = row
        rows.append(row)
    for a in actions:
        row, ref = by_id[a["id"]], by_id.get(a["same_as"]) if a["same_as"] else None
        if ref is not None and row["status"] == "done" and ref["status"] == "done":
            row["check"] = compare(_sends(ref["sends"]), _sends(row["sends"]))
    done = [r for r in rows if r["status"] == "done" and r["kind"] in ("change", "restore")]
    return {
        "page": capture.get("page", ""), "total": len(capture["events"]),
        "devices": [{k: d.get(k) for k in ("vendorId", "productId", "productName", "collections")} for d in devs],
        "device_found": bool(mine), "baseline": len(baseline),
        "matched": sum(bool(r["sends"]) for r in done), "empty": sum(not r["sends"] for r in done),
        "checks": {k: sum(r["check"] == k for r in rows) for k in ("same", "near", "diff", "none")},
        "actions": rows,
    }


# ---- 实时回传（录制书签 → 本机 Presto）----
def _near(a: dict, b: dict) -> bool:
    if a["dir"] != b["dir"] or a["id"] != b["id"] or len(a["x"]) != len(b["x"]):
        return False
    x, y = a["x"], b["x"]
    return sum(x[k:k + 2] != y[k:k + 2] for k in range(0, len(x), 2)) <= NEAR_BYTES


def device_indexes(capture: dict, vid: int, pid: int) -> set[int]:
    devs = capture.get("devices", [])
    mine = {i for i, d in enumerate(devs) if d.get("vendorId") == vid and d.get("productId") == pid}
    return mine or set(range(len(devs)))


def connected(capture: dict | None, vid: int, pid: int) -> bool:
    """网页已经连上这台设备（录制脚本报上来的设备里有它）。"""
    return bool(capture) and any(d.get("vendorId") == vid and d.get("productId") == pid
                                 for d in capture.get("devices", []))


def background(s: dict, capture: dict, vid: int, pid: int) -> list[dict]:
    """「空闲」那几秒里网页自己发的命令（后台轮询）。"""
    m = next((m for m in s["marks"] if m["id"] == "idle" and m["status"] == "done"), None)
    if not m:
        return []
    use = device_indexes(capture, vid, pid)
    return [e for e in capture.get("events", []) if e.get("d") in use and e["dir"] in SEND_DIRS
            and _ms(m["start"]) <= e["t"] < _ms(m["end"])]


def new_sends(s: dict, capture: dict | None, vid: int, pid: int, since: float) -> list[dict]:
    """since（秒）之后这台设备上的新命令，去掉和后台轮询一样（或只差几个字节）的。"""
    if not capture:
        return []
    use = device_indexes(capture, vid, pid)
    bg = background(s, capture, vid, pid)
    return [e for e in capture.get("events", []) if e.get("d") in use and e["dir"] in SEND_DIRS
            and e["t"] >= _ms(since) and not any(_near(e, b) for b in bg)]


def merge_live(capture: dict | None, batch: dict) -> dict:
    """把录制脚本传来的一批合进录到的数据（格式和下载的录制文件一样，后面照样 analyze）。"""
    cap = capture or {"tool": CAPTURE_TOOL, "version": 1, "page": "", "devices": [], "events": [], "live": True}
    if batch.get("page"):
        cap["page"] = str(batch["page"])[:200]
    devs = batch.get("devices")
    if isinstance(devs, list) and len(devs) >= len(cap["devices"]):
        cap["devices"] = devs[:32]
    # 网页刷新后脚本从头再发：按这次录制的开始时间 + 序号去重
    run = str(batch.get("started", ""))
    seen = cap.setdefault("live_n", {})
    have, start = seen.get(run, 0), batch.get("from", 0) if isinstance(batch.get("from"), int) else 0
    evs = batch.get("events") or []
    seen[run] = max(have, start + len(evs))
    for k, e in enumerate(evs):
        if start + k < have:
            continue
        if (isinstance(e, dict) and isinstance(e.get("t"), (int, float)) and e.get("dir") in DIR_NAMES
                and isinstance(e.get("x"), str) and isinstance(e.get("id"), int) and isinstance(e.get("d"), int)
                and len(cap["events"]) < 50000):
            cap["events"].append({"t": e["t"], "d": e["d"], "dir": e["dir"], "id": e["id"], "x": e["x"][:2048]})
    return cap


class LiveServer:
    """本机 127.0.0.1 上的小接收端：录制脚本 POST /presto/<token>，带上新录到的命令。
    只在「录设置」那一页开着；只认书签里的 token；只收 JSON，不执行任何东西。on_batch 在服务线程里调用。"""

    MAX_BODY = 2 * 1024 * 1024

    def __init__(self, token: str, on_batch, port: int = LIVE_PORT) -> None:
        self.token, self.on_batch, self.port = token, on_batch, port
        self.httpd = None

    def start(self) -> bool:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # 不往控制台打
                pass

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")

            def _ok(self, code=200, body=b'{"ok":true}'):
                self.send_response(code)
                self._cors()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self._ok(204, b"")

            def do_GET(self):
                self._ok(200 if self.path == f"/presto/{srv.token}" else 404)

            def do_POST(self):
                if self.path != f"/presto/{srv.token}":
                    return self._ok(404, b'{"ok":false}')
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > srv.MAX_BODY:
                    return self._ok(413, b'{"ok":false}')
                try:
                    batch = json.loads(self.rfile.read(n).decode("utf-8"))
                except ValueError:
                    return self._ok(400, b'{"ok":false}')
                if isinstance(batch, dict):
                    try:
                        srv.on_batch(batch)
                    except Exception:  # noqa: BLE001  界面那边出错也别把连接断掉
                        pass
                self._ok()

        class S(ThreadingHTTPServer):
            allow_reuse_address = False  # Windows 上 SO_REUSEADDR 会让两个程序同时占这个端口

            def server_bind(self):
                import socket
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                super().server_bind()

        try:
            self.httpd = S(("127.0.0.1", self.port), H)
        except OSError:
            self.httpd = None
            return False
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return True

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


CHECK_NAMES = {"same": "两次一样", "near": "两次只差几个字节（多半是序号 / 校验）", "diff": "两次不一样", "none": "两次都没录到"}


def _fmt(e: dict, n: int = 40) -> str:
    x = e["x"]
    b = " ".join(x[i:i + 2] for i in range(0, min(len(x), n * 2), 2))
    return f"{DIR_NAMES.get(e['dir'], e['dir'])} {e['id']:02X}: {b}" + (" …" if len(x) > n * 2 else "")


def text(an: dict) -> list[str]:
    """报告里「录设置」那一节（给人看）。完整命令在机读数据里。"""
    L = ["", f"录设置 · 网页 {an['page'] or '未知'} · 录到 {an['total']} 条",
         f"  对上了 {an['matched']} 项，{an['empty']} 项没录到命令；空闲时的后台命令 {an['baseline']} 种（已从各项里去掉）"]
    if not an["device_found"]:
        L.append("  注意：录制文件里没有这台设备（厂商号 / 型号号对不上），下面是录到的全部设备")
    group = None
    for r in an["actions"]:
        if r["status"] == "todo":
            continue
        if r["group"] != group:
            group = r["group"]
            L.append(f"  [{group}]")
        if r["status"] == "skipped":
            L.append(f"    {r['text']} —— 跳过（设备没有这项）")
            continue
        bits = [f"{len(r['sends'])} 条命令"]
        if r["background"]:
            bits.append(f"去掉后台 {r['background']} 条")
        if r["check"]:
            bits.append(CHECK_NAMES[r["check"]])
        L.append(f"    {r['text']} —— " + "，".join(bits))
        L += [f"      {_fmt(e)}" for e in r["sends"][:4]]
        if len(r["sends"]) > 4:
            L.append(f"      …还有 {len(r['sends']) - 4} 条")
        L += [f"      {_fmt(e)}" for e in r["replies"][:2]]
    return L
