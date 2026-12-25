"""
参与适配 · 第 3 步「测试驱动」：用户的设备上验证开发者写的命令。

两种测试：
  1. 测试驱动文件（未支持的设备）：开发者看了体检报告和抓包后写的 JSON，**必须有开发者签名**（Ed25519，
     公钥在 TRUSTED_KEYS），不认识的、改过的文件一律不跑——防止别人发来一个会发危险命令的「测试驱动」。
     文件里每一项写明读命令、写命令模板和测试值；Presto 只发文件里写的命令。
  2. 内置驱动（只读的罗技 / 雷蛇 / 华硕 ROG / Compx 方案）：验证轮询率写入（照公开资料写的、没有真机验证的那条命令）。

每一项的流程一样：读原来的值 → 改成测试值 → 读回核对 → 改回原来的 → 读回确认。
鼠标的轮询率在读回之后还要**实测**（rate_meter）：读回一致只说明鼠标把值存下了，档位编码猜错时读回照样一致、
实际跑的是另一档。实测对不上不算通过；用户没晃鼠标算「没实测」，也不算通过。
测完整台设备回到原样；
全程拿着 hidio.DEVICE_LOCK，不和监控线程抢设备。结果写进报告发给开发者。

测试驱动文件格式（version 1，字节都写成十六进制，不含开头的报告 ID，Presto 自动加上并补齐长度）：
{
  "format": "presto-test-driver", "version": 1, "name": "…",
  "device": {"vid": 13652, "pid": 62858},
  "transport": {"usage_page": 65282, "report_id": 8, "method": "output" | "output_set" | "feature",
                "settle_ms": 150},
  "checksum": {"type": "sum8" | "xor8" | "minus_sum8", "init": 0, "at": 15, "start": 0, "end": 15},   # 可选
  "items": [{
    "key": "polling_rate", "name": "回报率",
    "read":  {"send": "04 00", "match": "04", "at": 5, "size": 1, "endian": "le", "map": {"1": 1000, "2": 500}},
    "write": {"send": "07 00 {v8}"},          # 占位符 {v8} {v16le} {v16be} {v32le}；map 默认是 read.map 反过来
    "test_values": [500, 1000]
  }],
  "signature": "<Ed25519 签名的十六进制>"
}
签名的内容：去掉 signature 后按 canonical() 排好的 JSON（UTF-8）。开发者用 tools/test_driver_tool.py 生成密钥和签名。
"""
from __future__ import annotations

import hashlib
import json
import re
import time

import hidio
import rate_meter

FORMAT = "presto-test-driver"
VERSION = 1
MAX_ITEMS = 8
MAX_VALUES = 6
MAX_TESTS_PER_ITEM = 2          # 每项最多试两个值（少写几次）
READ_TIMEOUT_MS = 600
METHODS = ("output", "output_set", "feature")
CHECKSUMS = ("sum8", "xor8", "minus_sum8")
PLACEHOLDERS = {"{v8}": (1, "little"), "{v16le}": (2, "little"), "{v16be}": (2, "big"),
                "{v32le}": (4, "little")}

# 认可的开发者公钥（Ed25519，32 字节十六进制）。私钥只在开发者电脑上（tools/test_driver_tool.py keygen）
TRUSTED_KEYS = {
    "presto-dev-1": "ef3e9caa9d5cd6a8464c803915ca117f8ad38cdad3a6e8a5de69e1e35cf2634f",
}

# 能用内置驱动验证的只读设备：驱动 id → 验证的项
BUILTIN = {"logitech_hidpp": "罗技 HID++", "razer": "雷蛇", "rog": "华硕 ROG", "compx": "Compx 方案"}
BUILTIN_RATES = (1000, 500, 125, 250, 2000)  # 选测试值的先后


class DriverError(Exception):
    """测试驱动文件不能用（格式不对 / 没签名 / 签名不对 / 不是这台设备的）。"""


class TestError(Exception):
    """测试时和设备通信出错。"""


# ============================================================
#  Ed25519（RFC 8032 参考实现，纯 Python：只用来验签，速度够用）
# ============================================================
_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


_D = -121665 * _inv(121666) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _hq(b: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b).digest(), "little") % _Q


def _add(P, Q):
    a = (P[1] - P[0]) * (Q[1] - Q[0]) % _P
    b = (P[1] + P[0]) * (Q[1] + Q[0]) % _P
    c = 2 * P[3] * Q[3] * _D % _P
    d = 2 * P[2] * Q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(s: int, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _equal(P, Q) -> bool:
    return (P[0] * Q[2] - Q[0] * P[2]) % _P == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _P == 0


def _recover_x(y: int, sign: int):
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(P) -> bytes:
    zi = _inv(P[2])
    x, y = P[0] * zi % _P, P[1] * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _expand(secret: bytes):
    h = hashlib.sha512(secret).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(secret: bytes) -> bytes:
    return _compress(_mul(_expand(secret)[0], _G))


def sign(secret: bytes, msg: bytes) -> bytes:
    a, prefix = _expand(secret)
    A = _compress(_mul(a, _G))
    r = _hq(prefix + msg)
    Rs = _compress(_mul(r, _G))
    s = (r + _hq(Rs + A + msg) * a) % _Q
    return Rs + s.to_bytes(32, "little")


def verify(public: bytes, msg: bytes, sig: bytes) -> bool:
    if len(public) != 32 or len(sig) != 64:
        return False
    A, R = _decompress(public), _decompress(sig[:32])
    if A is None or R is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _Q:
        return False
    h = _hq(sig[:32] + public + msg)
    return _equal(_mul(s, _G), _add(R, _mul(h, A)))


# ============================================================
#  测试驱动文件
# ============================================================
def canonical(drv: dict) -> bytes:
    """签名的内容：去掉 signature，键排序、无空格的 JSON。"""
    body = {k: v for k, v in drv.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sign_driver(drv: dict, secret: bytes) -> dict:
    return {**{k: v for k, v in drv.items() if k != "signature"}, "signature": sign(secret, canonical(drv)).hex()}


def signer_of(drv: dict, keys: dict | None = None) -> str | None:
    """用哪把认可的公钥签的；没签名 / 签名不对返回 None。"""
    try:
        sig = bytes.fromhex(drv.get("signature") or "")
    except (ValueError, TypeError):
        return None
    msg = canonical(drv)
    for name, pub in (TRUSTED_KEYS if keys is None else keys).items():
        try:
            if verify(bytes.fromhex(pub), msg, sig):
                return name
        except ValueError:
            continue
    return None


def _hex(s, what: str) -> bytes:
    if not isinstance(s, str) or not re.fullmatch(r"\s*([0-9a-fA-F]{2}\s*)*", s):
        raise DriverError(f"{what} 不是十六进制字节：{s!r}")
    return bytes.fromhex(s)


def template_tokens(s: str, what: str) -> list:
    """写命令模板 → [int 字节 | 占位符字符串]。"""
    if not isinstance(s, str):
        raise DriverError(f"{what} 应该是字符串")
    out = []
    for t in s.split():
        if t in PLACEHOLDERS:
            out.append(t)
        elif re.fullmatch(r"[0-9a-fA-F]{2}", t):
            out.append(int(t, 16))
        else:
            raise DriverError(f"{what} 里有看不懂的「{t}」")
    if sum(isinstance(t, str) for t in out) != 1:
        raise DriverError(f"{what} 要有且只有一个占位符（{' / '.join(PLACEHOLDERS)}）")
    return out


def _intmap(m, what: str) -> dict[int, int]:
    if m is None:
        return {}
    if not isinstance(m, dict):
        raise DriverError(f"{what} 应该是对照表")
    try:
        return {int(k, 0) if isinstance(k, str) else int(k): int(v) for k, v in m.items()}
    except (TypeError, ValueError):
        raise DriverError(f"{what} 里要都是整数") from None


def parse_driver(text: str, keys: dict | None = None, require_signature: bool = True) -> dict:
    """读测试驱动文件、检查格式和签名。返回整理好的 dict（多了 signer、_items）。"""
    try:
        drv = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        raise DriverError("不是测试驱动文件（不是 JSON）") from None
    if not isinstance(drv, dict) or drv.get("format") != FORMAT:
        raise DriverError("不是测试驱动文件")
    if drv.get("version") != VERSION:
        raise DriverError(f"测试驱动的版本是 {drv.get('version')}，这个 Presto 只认 {VERSION}，请更新 Presto")
    signer = signer_of(drv, keys)
    if signer is None and require_signature:
        raise DriverError("没有开发者签名，或者文件被改过：为了安全不运行" if drv.get("signature")
                          else "没有开发者签名：为了安全不运行")
    dev, tr = drv.get("device") or {}, drv.get("transport") or {}
    try:
        vid, pid = int(dev["vid"]), int(dev["pid"])
        page, rid = int(tr["usage_page"]), int(tr.get("report_id", 0))
    except (KeyError, TypeError, ValueError):
        raise DriverError("缺少设备（vid / pid）或接口（usage_page）") from None
    if tr.get("method", "output") not in METHODS:
        raise DriverError(f"不认识的发送方式「{tr.get('method')}」")
    cs = drv.get("checksum")
    if cs is not None and (not isinstance(cs, dict) or cs.get("type") not in CHECKSUMS or "at" not in cs):
        raise DriverError("校验和写得不对")
    items = drv.get("items")
    if not isinstance(items, list) or not items:
        raise DriverError("没有要测试的项")
    if len(items) > MAX_ITEMS:
        raise DriverError(f"一次最多测 {MAX_ITEMS} 项")
    parsed = []
    for n, it in enumerate(items, 1):
        name = str(it.get("name") or it.get("key") or f"第 {n} 项")
        rd, wr = it.get("read") or {}, it.get("write") or {}
        size = int(rd.get("size", 1))
        if size not in (1, 2, 4):
            raise DriverError(f"「{name}」读出的值长度只能是 1 / 2 / 4 字节")
        rmap = _intmap(rd.get("map"), f"「{name}」的读对照表")
        wmap = _intmap(wr.get("map"), f"「{name}」的写对照表") or {v: k for k, v in rmap.items()}
        vals = it.get("test_values")
        if not isinstance(vals, list) or not vals or len(vals) > MAX_VALUES:
            raise DriverError(f"「{name}」要有 1~{MAX_VALUES} 个测试值")
        try:
            vals = [int(v) for v in vals]
        except (TypeError, ValueError):
            raise DriverError(f"「{name}」的测试值要是整数") from None
        if wmap and any(v not in wmap for v in vals):
            raise DriverError(f"「{name}」有测试值不在对照表里")
        parsed.append({
            "key": str(it.get("key") or f"item{n}"), "name": name,
            "read_send": _hex(rd.get("send"), f"「{name}」的读命令"),
            "match": _hex(rd.get("match", ""), f"「{name}」的回复开头"),
            "at": int(rd.get("at", 0)), "size": size, "endian": "big" if rd.get("endian") == "be" else "little",
            "rmap": rmap, "wmap": wmap,
            "write": template_tokens(wr.get("send"), f"「{name}」的写命令"),
            "values": vals,
        })
    return {**drv, "signer": signer, "_vid": vid, "_pid": pid, "_page": page, "_rid": rid,
            "_method": tr.get("method", "output"), "_settle": max(0, min(2000, int(tr.get("settle_ms", 150)))),
            "_items": parsed}


def matches_device(drv: dict, group: dict) -> bool:
    return drv["_vid"] == group["vid"] and drv["_pid"] == group["pid"]


def find_collection(drv: dict, group: dict) -> dict | None:
    """测试驱动要用的接口：用途页对上、有对应方向的报告。"""
    need = "feature_len" if drv["_method"] == "feature" else "out_len"
    return next((c for c in group.get("collections", []) if c["usage_page"] == drv["_page"] and c.get(need)), None)


def encode_write(item: dict, value: int) -> bytes:
    raw = item["wmap"].get(value, value) if item["wmap"] else value
    out = bytearray()
    for t in item["write"]:
        if isinstance(t, int):
            out.append(t)
        else:
            n, order = PLACEHOLDERS[t]
            out += int(raw).to_bytes(n, order, signed=raw < 0)
    return bytes(out)


def decode_read(item: dict, payload: bytes) -> int:
    at, n = item["at"], item["size"]
    if len(payload) < at + n:
        raise TestError("回复太短")
    raw = int.from_bytes(payload[at:at + n], item["endian"])
    if item["rmap"]:
        if raw not in item["rmap"]:
            raise TestError(f"读到的原始值 {raw} 不在对照表里")
        return item["rmap"][raw]
    return raw


def with_checksum(drv: dict, payload: bytes, length: int) -> bytes:
    """补零到 length（不含报告 ID），按 checksum 写校验字节。"""
    b = bytearray(payload[:length].ljust(length, b"\0"))
    cs = drv.get("checksum")
    if cs:
        at = int(cs["at"])
        seg = b[int(cs.get("start", 0)):int(cs.get("end", at))]
        init = int(cs.get("init", 0))
        if cs["type"] == "sum8":
            v = (init + sum(seg)) & 0xFF
        elif cs["type"] == "minus_sum8":
            v = (init - sum(seg)) & 0xFF
        else:
            v = init
            for x in seg:
                v ^= x
        if at < len(b):
            b[at] = v
    return bytes(b)


def describe(drv: dict) -> list[dict]:
    """给用户看的「会发什么」：[{name, read, write, values}]。"""
    out = []
    for it in drv["_items"]:
        tpl = " ".join(t if isinstance(t, str) else f"{t:02X}" for t in it["write"])
        out.append({"name": it["name"], "read": it["read_send"].hex(" ").upper(), "write": tpl,
                    "values": it["values"]})
    return out


# ============================================================
#  和设备通信
# ============================================================
class HidLink:
    """按测试驱动的 transport 收发（payload 不含报告 ID）。"""

    def __init__(self, drv: dict, col: dict) -> None:
        self.drv, self.col = drv, col
        self.method, self.rid = drv["_method"], drv["_rid"]
        self.out_len = (col["feature_len"] if self.method == "feature" else col["out_len"]) - 1
        self.in_len = col["feature_len"] if self.method == "feature" else col["in_len"]
        self.dev = hidio.HidDevice(col["path"], READ_TIMEOUT_MS, feature_only=self.method == "feature")
        self.log: list[tuple[str, str]] = []

    def __enter__(self):
        self.dev.open()
        return self

    def __exit__(self, *a) -> None:
        self.dev.close()

    def _frame(self, payload: bytes) -> bytes:
        return bytes([self.rid]) + with_checksum(self.drv, payload, self.out_len)

    def exchange(self, payload: bytes, match: bytes | None) -> bytes | None:
        """发一条；match 不为 None 时等一条以 match 开头的回复（payload 部分）。"""
        frame = self._frame(payload)
        self.log.append(("发", frame.hex(" ")))
        if self.method == "feature":
            self.dev.set_feature(frame)
            if match is None:
                return None
            for _ in range(5):
                time.sleep(0.02)
                r = self.dev.get_feature(self.rid, self.in_len)[1:]
                if r.startswith(match):
                    self.log.append(("收", r.hex(" ")))
                    return r
            raise TestError("设备没有回复")
        if match is not None:
            for _ in range(16):  # 先清掉积压的输入报告
                if not self.dev.read(self.in_len, 1):
                    break
        (self.dev.set_output if self.method == "output_set" else self.dev.write)(frame)
        if match is None:
            return None
        end = time.time() + READ_TIMEOUT_MS / 1000
        while time.time() < end:
            r = self.dev.read(self.in_len, max(1, int((end - time.time()) * 1000)))
            if r and r[1:].startswith(match):
                self.log.append(("收", r[1:].hex(" ")))
                return r[1:]
        raise TestError("设备没有回复")


class SimLink:
    """模拟设备（演示模式 / 测试）：按测试驱动自己的读写命令记住每项的值。"""

    def __init__(self, drv: dict, state: dict | None = None, broken: set | None = None) -> None:
        self.drv = drv
        self.state = dict(state or {it["key"]: it["values"][-1] for it in drv["_items"]})
        self.broken = broken or set()   # 这些项写了不生效（模拟命令不对）
        self.log: list[tuple[str, str]] = []

    def __enter__(self):
        return self

    def __exit__(self, *a) -> None:
        pass

    def exchange(self, payload: bytes, match: bytes | None) -> bytes | None:
        self.log.append(("发", payload.hex(" ")))
        for it in self.drv["_items"]:
            if match is not None and payload == it["read_send"]:
                v = self.state[it["key"]]
                raw = next((k for k, x in it["rmap"].items() if x == v), v) if it["rmap"] else v
                r = bytearray(it["match"].ljust(it["at"] + it["size"], b"\0"))
                r[it["at"]:it["at"] + it["size"]] = int(raw).to_bytes(it["size"], it["endian"])
                self.log.append(("收", bytes(r).hex(" ")))
                return bytes(r)
            if match is None:
                for v in set(it["values"]) | set(it["rmap"].values()) | {self.state[it["key"]]}:
                    if encode_write(it, v) == payload:
                        if it["key"] not in self.broken:
                            self.state[it["key"]] = v
                        return None
        if match is not None:
            raise TestError("设备没有回复")
        return None


def _pick_tests(values: list[int], original, limit: int) -> list[int]:
    out = []
    for v in values:
        if v != original and v not in out:
            out.append(v)
    return out[:limit]


def _measured_wrong(t: dict) -> bool:
    return bool(t.get("measured")) and rate_meter.judge(t["value"], t["measured"]) != "ok"


def _run_item(name: str, key: str, read, write, values: list[int], settle: float, progress=None, measure=None) -> dict:
    """一项的完整流程。read() → 值，write(v) → None，出错抛异常。
    measure(v) → 实测频率 / None（没测成）：只给鼠标的轮询率用，读回一致以后才测。"""
    res = {"key": key, "name": name, "original": None, "tests": [], "restored": None, "verdict": "error"}
    try:
        orig = res["original"] = read()
    except Exception as e:  # noqa: BLE001
        res["error"] = f"读原来的值失败：{e}"
        return res
    tests = _pick_tests(values, orig, MAX_TESTS_PER_ITEM)
    if not tests:
        res["error"] = "测试值都和现在的一样，没有可以试的值"
        res["verdict"] = "skipped"
        return res
    try:
        for v in tests:
            if progress:
                progress(f"{name}：改成 {v}")
            write(v)
            time.sleep(settle)
            got = read()
            t = {"value": v, "got": got, "ok": got == v}
            res["tests"].append(t)
            if measure is not None and t["ok"]:
                if progress:
                    progress(f"{name}：快速画圈晃动鼠标 · 正在实测 {v} Hz")
                hz = measure(v)
                t["measured"] = round(hz) if hz else None
                if t["measured"] is None:
                    break  # 没晃 / 晃的不是这只：后面几档也测不成，别让用户干等
    except Exception as e:  # noqa: BLE001
        res["error"] = f"测试时出错：{e}"
    # 不管上面成没成，都改回原来的
    for attempt in range(2):
        try:
            if progress:
                progress(f"{name}：改回 {orig}")
            write(orig)
            time.sleep(settle)
            res["restored"] = read() == orig
            if res["restored"]:
                break
        except Exception as e:  # noqa: BLE001
            res["restored"] = False
            res["restore_error"] = str(e)
    if "error" not in res:
        res["verdict"] = "pass" if all(t["ok"] for t in res["tests"]) else "mismatch"
        wrong = [t for t in res["tests"] if _measured_wrong(t)]
        if wrong:
            res["verdict"] = "unreal"
            res["error"] = "；".join(f"设成 {t['value']} Hz、读回一致，实测约 {t['measured']} Hz" for t in wrong)
        elif res["verdict"] == "pass" and measure is not None and any(t.get("measured") is None for t in res["tests"]):
            res["verdict"] = "unmeasured"
    return res


def run_file(drv: dict, group: dict, link=None, progress=None, measure=None) -> dict:
    """按测试驱动文件测一遍。link 为空时打开真实设备（会写设备）。measure 见 _run_item，只用在 polling_rate 上。"""
    if not matches_device(drv, group):
        raise TestError("测试驱动不是给这台设备的（厂商号 / 型号号对不上）")
    if link is None:
        col = find_collection(drv, group)
        if col is None:
            raise TestError(f"这台设备上没有用途页 {drv['_page']:04X} 的接口")
        link = HidLink(drv, col)
    settle = drv["_settle"] / 1000
    items = []
    with hidio.DEVICE_LOCK, link as ln:
        for it in drv["_items"]:
            def read(it=it):
                return decode_read(it, ln.exchange(it["read_send"], it["match"]))

            def write(v, it=it):
                ln.exchange(encode_write(it, v), None)
            start = len(ln.log)
            r = _run_item(it["name"], it["key"], read, write, it["values"], settle, progress,
                          measure if it["key"] == "polling_rate" else None)
            r["log"] = [f"{d} {x}" for d, x in ln.log[start:start + 40]]
            items.append(r)
    return _result("file", drv.get("name") or "测试驱动", items, signer=drv.get("signer"))


def builtin_driver(group: dict):
    """能用内置驱动验证的只读设备 → 驱动对象；不能 → None。"""
    if group.get("driver") not in BUILTIN:
        return None
    import drivers
    return drivers.driver_by_id(group["driver"])


def _polling_of(d: dict) -> tuple[int | None, list[int]]:
    if "devices" in d:  # 罗技：接收器下面可能有几台
        dev = next((x for x in d["devices"] if x.get("polling_rate")), None)
        return (dev["polling_rate"], dev.get("rates") or []) if dev else (None, [])
    return d.get("polling_rate"), d.get("rates") or []


def run_builtin(group: dict, drv=None, progress=None, settle: float = 0.3, measure=None) -> dict:
    """用内置驱动验证轮询率写入（绕过「实验性写入」开关：验证就是为了这个）。"""
    drv = drv or builtin_driver(group)
    if drv is None:
        raise TestError("这台设备没有内置驱动")
    rates: list[int] = []

    def read():
        nonlocal rates
        rate, rs = _polling_of(drv.read(group))
        if rate is None:
            raise TestError("没读到轮询率（鼠标可能在休眠：动一下鼠标再试）")
        rates = rs or rates
        return int(rate)

    def write(v):
        for row in drv._write(group, "polling_rate", v):
            if row.get("offline"):
                raise TestError("鼠标在休眠（动一下鼠标再试）")
            if row.get("error"):
                raise TestError(row["error"])
    with hidio.DEVICE_LOCK:
        try:
            orig = read()
        except Exception as e:  # noqa: BLE001
            return _result("builtin", BUILTIN.get(group.get("driver"), drv.label),
                           [{"key": "polling_rate", "name": "轮询率", "original": None, "tests": [],
                             "restored": None, "verdict": "error", "error": f"读原来的值失败：{e}"}])
        cands = [v for v in getattr(drv, "TEST_RATES", BUILTIN_RATES) if not rates or v in rates]
        r = _run_item("轮询率", "polling_rate", read, write, cands, settle, progress, measure)
        r["original"] = orig
    return _result("builtin", BUILTIN.get(group.get("driver"), drv.label), [r])


def _result(kind: str, name: str, items: list[dict], signer: str | None = None) -> dict:
    return {"kind": kind, "driver": name, "signer": signer, "created": time.strftime("%Y-%m-%d %H:%M"),
            "items": items, "pass": sum(i["verdict"] == "pass" for i in items),
            "fail": sum(i["verdict"] in ("mismatch", "unreal", "error") for i in items),
            "unmeasured": sum(i["verdict"] == "unmeasured" for i in items),
            "restored": all(i["restored"] is not False for i in items)}


VERDICT_NAMES = {"pass": "通过", "mismatch": "读回对不上", "unreal": "实测对不上", "unmeasured": "没实测", "error": "出错", "skipped": "没测"}


def text(results: list[dict]) -> list[str]:
    """报告里「测试」那一段。"""
    L = ["", "测试"]
    for res in results:
        head = "内置驱动" if res["kind"] == "builtin" else "测试驱动文件"
        L.append(f"  {head}：{res['driver']} · {res['created']}"
                 + (f" · 签名 {res['signer']}" if res.get("signer") else ""))
        L.append(f"  通过 {res['pass']} 项，失败 {res['fail']} 项，"
                 + (f"没实测 {res['unmeasured']} 项，" if res.get("unmeasured") else "")
                 + ("设备已改回原样" if res["restored"] else "有项没能改回原样"))
        for it in res["items"]:
            tests = "  ".join(f"{t['value']}→{t['got']}{'' if t['ok'] else '✗'}"
                              + (f"（实测 {t['measured']}{'✗' if _measured_wrong(t) else ''}）" if t.get("measured") else "")
                              for t in it["tests"])
            L.append(f"    {it['name']:<8} {VERDICT_NAMES.get(it['verdict'], it['verdict'])}"
                     f"  原来 {it['original'] if it['original'] is not None else '—'}"
                     + (f"  {tests}" if tests else "")
                     + ("" if it["restored"] is not False else "  没改回")
                     + (f"  {it['error']}" if it.get("error") else ""))
            L += [f"        {x}" for x in it.get("log", [])]
    return L


class SimPolling:
    """模拟一个只读驱动（演示模式 / 测试）：轮询率读写都在内存里。broken = 写了不生效。"""

    def __init__(self, label: str, rate: int = 1000, rates=(125, 250, 500, 1000), broken: bool = False) -> None:
        self.label, self.rate, self.rates, self.broken = label, rate, list(rates), broken
        self.writes: list[int] = []

    def read(self, group: dict) -> dict:
        return {"polling_rate": self.rate, "rates": self.rates}

    def _write(self, group: dict, key: str, value) -> list[dict]:
        self.writes.append(int(value))
        old = self.rate
        if not self.broken:
            self.rate = int(value)
        return [{"old": old, "new": self.rate}]


# 演示模式用的示例测试驱动（不签名，只在演示模式里用 SimLink 跑）
DEMO_DRIVER = {
    "format": FORMAT, "version": VERSION, "name": "VXE R1 Pro 测试驱动（示例）",
    "device": {"vid": 0x3554, "pid": 0xF58A},
    "transport": {"usage_page": 0xFF02, "report_id": 8, "method": "output", "settle_ms": 0},
    "checksum": {"type": "minus_sum8", "init": 0x55, "at": 15, "start": 0, "end": 15},
    "items": [
        {"key": "polling_rate", "name": "回报率",
         "read": {"send": "04 00 01", "match": "04 00 01", "at": 4, "map": {"1": 1000, "2": 500, "8": 125}},
         "write": {"send": "07 00 01 {v8}"}, "test_values": [500, 1000]},
        {"key": "dpi", "name": "DPI（当前档）",
         "read": {"send": "04 00 0c", "match": "04 00 0c", "at": 4, "size": 2},
         "write": {"send": "07 00 0c {v16le}"}, "test_values": [800, 1600]},
        {"key": "lod", "name": "抬升高度",
         "read": {"send": "04 00 0a", "match": "04 00 0a", "at": 4, "map": {"1": 1, "2": 2}},
         "write": {"send": "07 00 0a {v8}"}, "test_values": [1, 2]},
    ],
}
