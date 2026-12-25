"""
Rakka 60 Atlas 磁轴键盘：只读探测（读配置数量、配置名称、候选的"当前配置"命令）。

协议来源：2026-11-10 在官方网页驱动 kb.rakka.dev 上挂 WebHID 钩子抓到的收发（网页 JS 混淆过）。
  - VID 0x5249，PID 0xA203；配置接口 UsagePage 0xFF43，64 字节报告，报告 ID 0
  - 发送：[序号低, 序号高, 命令, 00, 参数…]，补零到 64 字节；序号是 16 位小端、每条加 1
  - 回复：前 3 字节回显 [序号低, 序号高, 命令]，[3] = 00，[4:] 是数据
  - 键盘主动上报：[00 00 95 00 n] = 当前配置变成了第 n 套（0 起）
  - 已确认：0x10   → 当前配置，回复 [4] = 配置号（0 起；真机：配置 1 时 00、配置 3 时 02）
           0x0A n → 第 n 套配置名（[4] = n，[5:] UTF-8，"@" 开头是网页的多语言占位名）
           0x11 n → 切换到第 n 套，回复 [4] = 切换前的配置号（写命令，本脚本不发）
  - 本脚本只发网页连接时本来就会发的只读命令，且参数和网页一致。

用法：  python rakka60atlas.py          打印配置名和候选命令的回复
        python rakka60atlas.py --raw    同时打印原始收发
"""
from __future__ import annotations

import sys
import time

VID = 0x5249
PID = 0xA203
USAGE_PAGE = 0xFF43
REPORT_LEN = 64

# 只读白名单（命令字节 → 说明）。0x11（切换配置）等写命令不在此列。
READ_COMMANDS = {
    0x01: "协议 / 固件版本",
    0x07: "配置相关信息（猜测含配置数量）",
    0x0A: "配置名称（后跟配置号）",
    0x10: "当前配置（回复[4] = 0 起的配置号，真机已核对）",
    0x1A: "候选：当前配置",
    0x21: "候选",
    0x02: "候选",
}
NAME_CMD = 0x0A
SWITCH_CMD = 0x11          # 唯一允许的写命令：切换到第 n 套板载配置
PROFILE_COUNT = 6


class RakkaError(Exception):
    pass


def build_command(seq: int, cmd: int, *args: int) -> bytes:
    if cmd not in READ_COMMANDS and cmd != SWITCH_CMD:
        raise RakkaError(f"不允许发送的命令 {cmd:02X}")
    if cmd in (NAME_CMD, SWITCH_CMD):
        if len(args) != 1 or not 0 <= args[0] < PROFILE_COUNT:
            raise RakkaError(f"配置号需要 0~{PROFILE_COUNT - 1}")
    elif args:
        raise RakkaError("只读命令不带参数")
    data = bytes([seq & 0xFF, (seq >> 8) & 0xFF, cmd, 0, *args])
    return data + bytes(REPORT_LEN - len(data))


def parse_name(r: bytes) -> str:
    return bytes(b for b in r[5:] if b).decode("utf-8", errors="replace")


def hexs(b: bytes, n: int = 24) -> str:
    return " ".join(f"{x:02X}" for x in b[:n]) + (" …" if len(b) > n else "")


if sys.platform == "win32":
    import ctypes

    import pulsar_x2cl as _px
    from babao60he import Babao60HE as _Base   # 复用打开 / overlapped 读写


class Rakka60Atlas(_Base if sys.platform == "win32" else object):
    seq = 0x1000

    def open(self):
        from babao60he import DEVICE_LOCK
        DEVICE_LOCK.acquire()
        self._locked = True
        try:
            devs = [d for d in _px.list_hid(VID) if d["pid"] == PID and d["usage_page"] == USAGE_PAGE]
            if not devs:
                raise RakkaError("未找到 Rakka 60 Atlas（VID 5249 / PID A203 / UsagePage FF43）")
            self.info = devs[0]
            self.in_len, self.out_len = self.info["in_len"], self.info["out_len"]
            self.h = _px.k32.CreateFileW(self.info["path"], _px.GENERIC_RW, _px.SHARE_RW, None,
                                         _px.OPEN_EXISTING, _px.FILE_FLAG_OVERLAPPED, None)
            if self.h == _px.INVALID_HANDLE:
                self.h = None
                raise RakkaError(f"打开键盘失败（先关掉网页驱动）: {ctypes.WinError(ctypes.get_last_error())}")
            self.ev_w = _px.k32.CreateEventW(None, True, False, None)
            self.ev_r = _px.k32.CreateEventW(None, True, False, None)
            return self
        except BaseException:
            self.close()
            raise

    __enter__ = open

    def query(self, cmd: int, *args: int) -> bytes:
        self.seq = (self.seq + 1) & 0xFFFF
        pkt_cmd = build_command(self.seq, cmd, *args)
        pkt = bytes([0]) + pkt_cmd
        pkt += bytes(max(0, self.out_len - len(pkt)))
        buf = ctypes.create_string_buffer(pkt, len(pkt))
        if self.raw:
            print(f"  → {hexs(pkt_cmd, 8)}")
        if self._io(_px.k32.WriteFile, buf, len(pkt), self.ev_w, 1000) is None:
            raise RakkaError("写入键盘超时")
        deadline = time.time() + self.timeout / 1000
        rbuf = ctypes.create_string_buffer(self.in_len)
        while time.time() < deadline:
            n = self._io(_px.k32.ReadFile, rbuf, self.in_len, self.ev_r,
                         max(1, int((deadline - time.time()) * 1000)))
            if not n:
                break
            r = rbuf.raw[1:n]
            if self.raw:
                print(f"  ← {hexs(r, 40)}")
            if r[:3] == pkt_cmd[:3]:
                return r
        raise RakkaError(f"键盘没有回复命令 {cmd:02X}")

    def current_profile(self) -> int:
        return self.query(0x10)[4]

    def profile_name(self, n: int) -> str:
        return parse_name(self.query(NAME_CMD, n))

    def set_profile(self, n: int) -> bool:
        """切换到第 n 套（0 起）。已经是它就不写，返回 False；切换并读回确认后返回 True。"""
        if not 0 <= n < PROFILE_COUNT:
            raise RakkaError(f"配置号超出范围：{n + 1}")
        if self.current_profile() == n:
            return False
        try:
            self.query(SWITCH_CMD, n)
        except RakkaError:
            pass  # 以读回为准
        for _ in range(5):
            time.sleep(0.1)
            if self.current_profile() == n:
                return True
        raise RakkaError(f"已发送切换到配置 {n + 1}，但读回的配置没有变化")


PLACEHOLDER_NAMES = {"@typing_profile": "打字", "@default_profile": "默认", "@gaming_profile": "游戏"}


def display_name(name: str) -> str:
    """网页把 @xxx 当多语言占位名显示，这里换成中文。"""
    return PLACEHOLDER_NAMES.get(name, name.lstrip("@") if name.startswith("@") else name)


def read_profiles() -> dict:
    """{"current": 0~5, "names": [6 个显示名]}，名称读不到时为空字符串。"""
    with Rakka60Atlas() as kb:
        cur = kb.current_profile()
        names = []
        for n in range(PROFILE_COUNT):
            try:
                names.append(display_name(kb.profile_name(n)))
            except RakkaError:
                names.append("")
        return {"current": cur, "names": names}


def current_profile() -> int:
    """当前配置（0 起），只发一条读命令。"""
    with Rakka60Atlas() as kb:
        return kb.current_profile()


def set_profile(n: int) -> bool:
    with Rakka60Atlas() as kb:
        return kb.set_profile(n)


if __name__ == "__main__":
    raw = "--raw" in sys.argv
    if "--switch" in sys.argv:
        try:
            n = int(sys.argv[sys.argv.index("--switch") + 1])
            with Rakka60Atlas(raw=raw) as kb:
                before = kb.current_profile()
                changed = kb.set_profile(n - 1)
                after = kb.current_profile()
                print(f"配置 {before + 1} → {after + 1}（{kb.profile_name(after)}）" if changed
                      else f"已经是配置 {n}，没有写入")
        except (RakkaError, IndexError, ValueError) as e:
            sys.exit(f"错误: {e}")
        sys.exit(0)
    try:
        with Rakka60Atlas(raw=raw) as kb:
            print(f"接口  {kb.info['path']}")
            cur = kb.current_profile()
            print(f"当前配置  {cur + 1}（{kb.profile_name(cur)}）")
            for cmd in (0x01, 0x07, 0x10, 0x1A, 0x21, 0x02):
                try:
                    print(f"命令 {cmd:02X}（{READ_COMMANDS[cmd]}）  {hexs(kb.query(cmd)[4:], 12)}")
                except RakkaError as e:
                    print(f"命令 {cmd:02X}  {e}")
            for n in range(6):
                try:
                    print(f"  配置 {n + 1} 名称  {parse_name(kb.query(NAME_CMD, n))}")
                except RakkaError as e:
                    print(f"  配置 {n + 1} 名称  {e}")
    except RakkaError as e:
        sys.exit(f"错误: {e}")
