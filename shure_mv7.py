"""
Shure MV7+ 麦克风（VID 0x14ED PID 0x1019）HID 协议：读增益 / 自动电平 / 监听混音 / 各种处理开关，写入（受白名单和验证开关管）。

协议来源（社区逆向的公开资料，代码是自己写的）：Humblemonk/shurectl（GPL-3.0）、awlx/mv7-linux-support（GPL-3.0）、
jacoblbagent/mv7plus-dashboard（MIT，里面有请求报文样本，tests/test_shure_mv7.py 拿来校验打包和校验和）。

报文（64 字节输出报告，WriteFile 发；回复是输入报告）：
  [0] 01 报告 ID
  [1] L = 从 [2] 到校验和结尾的字节数（也是校验和在报文里的起始位置）
  [2..3] 11 22  [4] 序号（每发一包加一）  [5] 03 = 读 / 确认，00 = 写  [6] 08
  [7] DL  [8] 70  [9] DL      DL = 3 + 负载长度 + 2
  [10..12] 命令：01 02 02 读功能 / 02 02 02 写功能 / 01 02 01 读锁定页 / 02 02 01 写锁定页 / 01 00 00 确认
  [13] 前缀（功能）或页（锁定页 0C / 00）  [14..15] 地址  [16..] 值
  [L..L+1] CRC-16/ARC（多项式 0x8005 反射、初值 0），大端，覆盖 [2] 到最后一个值字节
  回复命令：03 02 02 / 03 02 01 读回复，04 02 0x 写回显，09 00 00 确认应答；按「命令类 + 前缀 + 地址」配对，不看序号。
  写入必须紧跟一条「确认」包，设备才会生效；之后设备会主动发确认应答和写回显（值没变时没有回显），要读掉。

**绝对不发**：恢复出厂（写锁定页 00 00 22）、改设备名（00 00 12）、写固件号 / 序列号（00 00 09 / 00 00 02）、
固件升级（资料里没有，也不要猜）、读 0C 00 A6（和配置锁地址冲突）。本模块只认识下面 FEATURES 里的地址，
写入只允许 WRITABLE 里、并且真机验证过（WRITE_VERIFIED）的项。
"""
from __future__ import annotations

import time

import hidio

VID, PID = 0x14ED, 0x1019
REPORT_ID = 0x01
FRAME_LEN = 64
MAGIC = b"\x11\x22"

CMD_GET, CMD_SET = b"\x01\x02\x02", b"\x02\x02\x02"
CMD_LOCK_GET = b"\x01\x02\x01"
CMD_CONFIRM = b"\x01\x00\x00"
R_GET, R_LOCK_GET = b"\x03\x02\x02", b"\x03\x02\x01"
R_SET_ECHO, R_LOCK_SET_ECHO, R_CONFIRM = b"\x04\x02\x02", b"\x04\x02\x01", b"\x09\x00\x00"

READ_TIMEOUT_MS = 250
ACK_DRAIN_MS = 60

# 名字 → (前缀, 地址, 字节数, 有符号, 取值范围)。gain 单位 0.01 dB，tone 单位 %。
FEATURES = {
    "gain":        (0x00, b"\x01\x02", 2, False, (0, 3600)),
    "mute":        (0x00, b"\x01\x04", 1, False, (0, 1)),
    "auto_level":  (0x00, b"\x01\x85", 1, False, (0, 1)),
    "monitor_mix": (0x00, b"\x01\x86", 1, False, (0, 100)),   # 监听里自己声音的比例
    "playback":    (0x03, b"\x01\x86", 1, False, (0, 100)),   # 监听里电脑声音的音量
    "high_pass":   (0x00, b"\x01\x06", 1, False, (0, 2)),     # 0 关 / 1 75 Hz / 2 150 Hz
    "limiter":     (0x00, b"\x01\x51", 1, False, (0, 1)),
    "compressor":  (0x00, b"\x01\x5C", 1, False, (0, 3)),     # 0 关 / 1 轻 / 2 中 / 3 重
    "denoiser":    (0x00, b"\x01\x58", 1, False, (0, 1)),
    "popper":      (0x00, b"\x03\x81", 1, False, (0, 1)),
    "tone":        (0x00, b"\x02\x04", 2, True, (-100, 100)),  # 暗 -100 … 亮 +100，步进 10
    # 混响（官方：studio / plate / hall，可以加到输出、耳机监听或两者，强度用滑块调）
    "reverb_output":    (0x00, b"\x03\x82", 1, False, (0, 1)),    # 加到 USB 输出（别人听到的）
    "reverb_type":      (0x00, b"\x03\x83", 1, False, (0, 2)),    # 0 Plate / 1 Hall / 2 Studio
    "reverb_intensity": (0x00, b"\x03\x84", 1, False, (0, 100)),
    "reverb_monitor":   (0x00, b"\x03\x85", 1, False, (0, 1)),    # 加到耳机监听（只有自己听到）
}
REVERB_TYPES = {0: "Plate 板式", 1: "Hall 大厅", 2: "Studio 录音棚"}
# 识别信息（锁定页 00 00 xx，只读）
IDENTITY = {"name": 0x12, "firmware": 0x09}

# 按场景切换时允许写的项（不含静音 / 灯光 / 改名 / 锁）
WRITABLE = frozenset({"gain", "auto_level", "monitor_mix", "high_pass", "limiter", "compressor", "denoiser",
                      "playback", "tone", "popper", "reverb_output", "reverb_type", "reverb_intensity",
                      "reverb_monitor"})
# 真机验证过写入（写 → 读回一致 → 改回）的项；其余可写项在验证之前 set() 一律拒绝
# （规矩：写硬件的命令第一次发之前先告诉用户）。用户的 MV7+（固件 1.6.0.1）真机记录：
#   2026-11-13 monitor_mix 85→80→85
#   2026-11-14 gain 14.5→15.0→14.5 dB（半分贝能写入、读回一致）、auto_level 0→1→0、high_pass 1→2→1、
#              limiter 1→0→1、compressor 2→1→2、denoiser 1→0→1，全部读回一致，其他项不受影响
#   2026-11-15 playback 100→90→100、tone +30→+20→+30、popper 1→0→1、reverb_monitor 1→0→1、
#              reverb_type 0→2→0、reverb_intensity 100→90→100、reverb_output 0→1→0，全部读回一致，其他项不受影响
WRITE_VERIFIED = frozenset({"monitor_mix", "gain", "auto_level", "high_pass", "limiter", "compressor", "denoiser",
                            "playback", "tone", "popper", "reverb_output", "reverb_type", "reverb_intensity",
                            "reverb_monitor"})

HIGH_PASS_NAMES = {0: "关", 1: "75 Hz", 2: "150 Hz"}
COMPRESSOR_NAMES = {0: "关", 1: "轻", 2: "中", 3: "重"}


class Mv7Error(Exception):
    pass


def crc16(data: bytes) -> int:
    """CRC-16/ARC。"""
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def build_frame(seq: int, cmd: bytes, payload: bytes = b"") -> bytes:
    hdr = 0x00 if cmd[0] == 0x02 else 0x03
    dl = 3 + len(payload) + 2
    body = MAGIC + bytes([seq & 0xFF, hdr, 0x08, dl, 0x70, dl]) + cmd + payload
    c = crc16(body)
    frame = bytes([REPORT_ID, len(body) + 2]) + body + bytes([c >> 8, c & 0xFF])
    return frame.ljust(FRAME_LEN, b"\x00")


def parse_frame(r: bytes | None) -> dict | None:
    """校验通过的回复 → {cmd, prefix, addr, value}；不是 MV7+ 报文 / 校验和不对返回 None。"""
    if not r or len(r) < 13 or r[0] != REPORT_ID or r[2:4] != MAGIC:
        return None
    end = r[1]
    if end < 13 or end + 2 > len(r):
        return None
    if crc16(r[2:end]) != (r[end] << 8 | r[end + 1]):
        return None
    return {"cmd": bytes(r[10:13]), "prefix": r[13] if end > 13 else None,
            "addr": bytes(r[14:16]) if end >= 16 else b"", "value": bytes(r[16:end])}


def encode_value(name: str, v: int) -> bytes:
    _, _, size, signed, (lo, hi) = FEATURES[name]
    if not lo <= v <= hi:
        raise ValueError(f"{name} 超出范围 {lo}~{hi}：{v}")
    return int(v).to_bytes(size, "big", signed=signed)


def decode_value(name: str, raw: bytes) -> int:
    _, _, size, signed, _ = FEATURES[name]
    if len(raw) < size:
        raise Mv7Error(f"{name} 回复太短")
    return int.from_bytes(raw[:size], "big", signed=signed)


def decode_string(raw: bytes) -> str:
    """[总长高, 总长低, ASCII…]，总长含这两个字节。"""
    if len(raw) < 2:
        return ""
    n = raw[0] << 8 | raw[1]
    return raw[2:max(2, n)].decode("ascii", "replace").strip("\x00 ")


def control_collection(cols: list[dict]) -> dict | None:
    """厂商页上 64 字节收发的那个集合（资料写 0xFF09，本机枚举到的是 0xFF01，按长度认，不写死用途页）。"""
    for c in sorted(cols, key=lambda c: c["usage_page"]):
        if c["vid"] == VID and c["pid"] == PID and c["usage_page"] >= 0xFF00 \
                and c["in_len"] == FRAME_LEN and c["out_len"] == FRAME_LEN:
            return c
    return None


def find() -> dict | None:
    return control_collection(hidio.enumerate_hid(VID))


class Mv7:
    """dev 要有 write(data) / read(size, timeout_ms)（hidio.HidDevice 或测试用的模拟设备）。"""

    def __init__(self, dev) -> None:
        self.dev = dev
        self.seq = 0x10

    def __enter__(self) -> "Mv7":
        self.dev.open()
        return self

    def __exit__(self, *a) -> None:
        self.dev.close()

    def _send(self, cmd: bytes, payload: bytes = b"") -> None:
        self.seq = (self.seq + 1) & 0xFF
        self.dev.write(build_frame(self.seq, cmd, payload))

    def _drain(self, ms: int) -> list[dict]:
        out, end = [], time.monotonic() + ms / 1000
        while (left := int((end - time.monotonic()) * 1000)) > 0:
            f = parse_frame(self.dev.read(FRAME_LEN, left))
            if f:
                out.append(f)
        return out

    def _request(self, cmd: bytes, payload: bytes, want_cmd: bytes, prefix: int, addr: bytes) -> bytes:
        with hidio.DEVICE_LOCK:
            self._send(cmd, payload)
            end = time.monotonic() + READ_TIMEOUT_MS / 1000
            while (left := int((end - time.monotonic()) * 1000)) > 0:
                f = parse_frame(self.dev.read(FRAME_LEN, left))
                if f and f["cmd"] == want_cmd and f["prefix"] == prefix and f["addr"] == addr:
                    return f["value"]
        raise Mv7Error("麦克风没有回复")

    def get(self, name: str) -> int:
        prefix, addr, *_ = FEATURES[name]
        return decode_value(name, self._request(CMD_GET, bytes([prefix]) + addr, R_GET, prefix, addr))

    def identity(self, name: str) -> str:
        sub = IDENTITY[name]
        raw = self._request(CMD_LOCK_GET, bytes([0x00, 0x00, sub]), R_LOCK_GET, 0x00, bytes([0x00, sub]))
        return decode_string(raw)

    def read_all(self) -> dict:
        """所有已知项读一遍；读不到的项不放进结果（记在 errors）。"""
        out: dict = {"errors": {}}
        for k in IDENTITY:
            try:
                out[k] = self.identity(k)
            except Mv7Error as e:
                out["errors"][k] = str(e)
        for k in FEATURES:
            try:
                out[k] = self.get(k)
            except Mv7Error as e:
                out["errors"][k] = str(e)
        return out

    def set(self, name: str, value: int) -> bool:
        """写一项并读回确认。值没变不写，返回 False；写了返回 True；读回不一致抛 Mv7Error。"""
        if name not in WRITABLE:
            raise Mv7Error(f"「{name}」不在可写白名单里")
        if name not in WRITE_VERIFIED:
            raise Mv7Error(f"MV7+ 的「{name}」还没在真机验证写入，不会写入设备")
        raw = encode_value(name, value)
        if self.get(name) == value:
            return False
        prefix, addr, *_ = FEATURES[name]
        with hidio.DEVICE_LOCK:
            self._send(CMD_SET, bytes([prefix]) + addr + raw)
            self._send(CMD_CONFIRM)
            self._drain(ACK_DRAIN_MS)  # 确认应答 + 写回显，读掉免得后面的读取拿错回复
        got = self.get(name)
        if got != value:
            raise Mv7Error(f"写入后读回不一致：{name} 想要 {value}，读到 {got}")
        return True


def read_state() -> dict:
    """插着就读一遍；没插返回 {"present": False}。"""
    c = find()
    if c is None:
        return {"present": False}
    with Mv7(hidio.HidDevice(c["path"], READ_TIMEOUT_MS)) as m:
        st = m.read_all()
    st["present"] = True
    return st


def read_feature(name: str) -> int | None:
    """读一项；麦克风没插返回 None。"""
    c = find()
    if c is None:
        return None
    with Mv7(hidio.HidDevice(c["path"], READ_TIMEOUT_MS)) as m:
        return m.get(name)


def set_feature(name: str, value: int) -> bool:
    """写一项并读回确认（值相同不写）。没插抛 Mv7Error("未找到…")。"""
    c = find()
    if c is None:
        raise Mv7Error("未找到 Shure MV7+")
    with Mv7(hidio.HidDevice(c["path"], READ_TIMEOUT_MS)) as m:
        return m.set(name, value)


def describe(st: dict) -> str:
    """状态 → 一行短句。"""
    if not st.get("present"):
        return "未连接"
    bits = []
    if st.get("auto_level") == 1:
        bits.append("自动电平")
    elif "gain" in st:
        bits.append(f"增益 {st['gain'] / 100:g} dB")
    if st.get("mute") == 1:
        bits.append("已静音")
    if "monitor_mix" in st:
        bits.append(f"监听 {st['monitor_mix']}%")
    return " · ".join(bits)


if __name__ == "__main__":
    import json
    print(json.dumps(read_state(), ensure_ascii=False, indent=1))
