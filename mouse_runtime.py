"""续航计时（鼠标、耳机共用）：从上次充满 / 拔掉充电线 / 换电池以后已经连续用了多久，配合当前电量估算还能用多久；
外加续航记录：实际使用时间（不含休眠）、每次充电一条记录、每天用了多久、不同轮询率下的耗电。

只用已有的只读电量读数（percent / charging，鼠标还有当前轮询率），不发任何硬件命令。
- 充电中 → 计时清零（不计时），上一轮记进充电记录；
- 从充电变成不充电，或电量比上次读到的高出一截（在别处充过电 / 换了电池）→ 从这一刻开始计时；
- 读不到电量（鼠标休眠、不在范围内）→ 什么都不改，计时照走（休眠的时间也算在「已连续使用」里）；
  但这段时间里另一只鼠标在用（换着用两只鼠标）→ 这段时间不算进这只的使用时间（计时暂停，换回来接着算）；
- 实际使用时间（awake）：两次读数间隔不超过 MAX_GAP 才算这段时间开着在用（休眠、关机、Presto 没开都不算）；
  耗电速度只用这些连续读数之间掉的电算，没看着的时候掉的电不算进去，估算才不会偏；
- 每台设备各算各的（鼠标身份 = 鼠标编号，形如 uid-a1b2c3；耳机 = headset）；
- 状态存在 DATA_DIR 下的 mouse_runtime.json / headset_runtime.json，跨程序重启。
- 耳机按 8 档（每档 12.5%）上报电量：跳高 / 估算的门槛要放宽到两档，避免一档的抖动误判。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

JUMP = 10             # 电量比上次高出这么多（百分点）→ 认为期间充过电，重新计时
FULL_AT = 95          # 第一次看到时电量 ≥ 这个值 → 当作刚充满，计时可信
MIN_DROP = 5          # 估算剩余时间至少要掉这么多电量
MIN_ELAPSED = 30 * 60  # …且至少计时这么久（秒）
HEADSET_JUMP = 25      # 耳机 8 档电量：高出两档才算充过电 / 换了电池
HEADSET_MIN_DROP = 25  # 耳机掉两档才估算
PAD_JUMP = 30          # 飞智手柄 5 档电量（每档 20%）：高出两档才算充过电
PAD_MIN_DROP = 40      # 手柄掉两档才估算
MAX_GAP = 90           # 两次读数间隔不超过这么久（秒）才算一直开着在用（平时每 20 秒读一次）
SAVE_EVERY = 300       # 累计的使用时间至少每 5 分钟存一次
PAUSE_GAP = 10 * 60    # 读不到超过这么久、期间另一只设备读到过 → 算作在用另一只，这段时间不计
KEEP_CYCLES = 30       # 每台设备保留最近多少条充电记录
KEEP_DAYS = 60         # 每日使用时长保留多少天
CYCLE_MIN_USED = 10 * 60   # 一轮至少用了这么久（或掉了 CYCLE_MIN_DROP）才记进充电记录
CYCLE_MIN_DROP = 2
HIST_MIN_USED = 3600   # 算「以往平均」只用实际用了 1 小时以上的记录
COMPARE_MIN_USED = 3600  # 「这次比平时快 / 慢」：这次至少实际用了 1 小时


class BatteryRuntime:
    def __init__(self, path: Path | None = None, clock=time.time, jump: int = JUMP, min_drop: int = MIN_DROP,
                 active_only: bool = False) -> None:
        """active_only：「已使用」只算设备开着（读得到电量）的时间（耳机：关机不耗电）；
        鼠标用默认的 False：「已连续使用」从拔线算起，休眠也算，实际使用时间另外记在 awake 里。"""
        self.path = Path(path) if path else None
        self.clock = clock
        self.jump, self.min_drop, self.active_only = jump, min_drop, active_only
        self._saved_at = 0.0
        self.state: dict[str, dict] = {}     # 设备 → 这一轮的状态
        self.history: dict[str, list] = {}   # 设备 → 充电记录（旧的在前）
        self.daily: dict[str, dict] = {}     # 设备 → {"2026-11-27": 秒}
        self.rates: dict[str, dict] = {}     # 设备 → {"8000": [实际使用秒, 掉的电量]}（鼠标）
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and data.get("v") == 2:
                pick = lambda name, typ: {k: v for k, v in (data.get(name) or {}).items() if isinstance(v, typ)}  # noqa: E731
                self.state = pick("state", dict)
                self.history = pick("history", list)
                self.daily = pick("daily", dict)
                self.rates = pick("rates", dict)
            elif isinstance(data, dict):  # 旧格式：整个文件就是 state
                self.state = {k: v for k, v in data.items() if isinstance(v, dict)}

    def rename(self, old: str, new: str) -> bool:
        """设备换了身份 ID（例如龙鳞改用鼠标自己的序列号）：把记录挪过去。新 ID 已经有记录的不覆盖。"""
        moved = False
        for table in (self.state, self.history, self.daily, self.rates):
            if old in table and new not in table:
                table[new] = table.pop(old)
                moved = True
        if moved:
            self._save()
        return moved

    # ---------- 记录 ----------
    def update(self, key: str, percent: int | None, charging: bool, now: float | None = None,
               rate: int | None = None) -> None:
        """一次电量读数。percent 为 None（读不到）时不改任何东西。rate：鼠标当前轮询率（记各档耗电用）。"""
        if not key or percent is None:
            return
        now = self.clock() if now is None else now
        pct = int(percent)
        old = self.state.get(key)
        if charging:
            changed = not (old and old.get("charging") and old.get("pct") == pct)
            self._archive(key, old, "charge")
            self.state[key] = {"charging": True, "seen": now, "pct": pct}
            if changed:
                self._save()
            return
        if old is None or old.get("charging") or "start" not in old:
            # 第一次看到：不知道什么时候拔的线，从现在算；电量接近满才算可信
            after_charge = bool(old and old.get("charging"))
            self.state[key] = self._fresh(now, pct, after_charge or pct >= FULL_AT, "charge" if after_charge else "first")
            self._save()
            return
        if pct >= old.get("pct", pct) + self.jump:  # 没看到充电过程，但电量高了一截：期间充过电 / 换了电池
            self._archive(key, old, "jump")
            self.state[key] = self._fresh(now, pct, pct >= FULL_AT, "jump")
            self._save()
            return
        gap = now - old.get("seen", now)
        if not self.active_only and gap > PAUSE_GAP and self._other_used(key, old.get("seen", now)):
            old["start"] = old["start"] + gap  # 这段时间在用另一只鼠标：不算进这只的使用时间
            self._save()
        low = old.get("low", old.get("pct", pct))
        continuous = 0 < gap <= MAX_GAP
        if continuous:  # 一直读得到 → 这段时间开着在用（休眠 / 关机 / 程序没开时的空档不算）
            old["used"] = old.get("used", 0.0) + gap
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            days = self.daily.setdefault(key, {})
            days[day] = days.get(day, 0.0) + gap
            if rate:
                old.setdefault("rate_s", {})
                old["rate_s"][str(rate)] = old["rate_s"].get(str(rate), 0.0) + gap
                self.rates.setdefault(key, {}).setdefault(str(rate), [0.0, 0])[0] += gap
        if pct < low:
            if continuous:  # 看着的时候掉的电才算进耗电速度
                old["drop"] = old.get("drop", 0) + (low - pct)
                if rate:
                    self.rates.setdefault(key, {}).setdefault(str(rate), [0.0, 0])[1] += low - pct
            old["low"] = pct
        old["seen"] = now
        if pct != old.get("pct"):
            old["pct"] = pct
            self._save()   # 电量变化才马上写文件（每 20 秒读一次，不要每次都写）
        elif now - self._saved_at >= SAVE_EVERY:
            self._save()   # 累计的使用时间：隔一阵存一次，重启不丢太多

    @staticmethod
    def _fresh(now: float, pct: int, exact: bool, why: str) -> dict:
        return {"start": now, "start_pct": pct, "pct": pct, "low": pct, "seen": now, "used": 0.0, "drop": 0,
                "exact": exact, "why": why}

    def _archive(self, key: str, st: dict | None, end: str) -> None:
        """这一轮结束（开始充电 / 换了电池）：用得够多就记一条充电记录。"""
        if not st or st.get("charging") or "start" not in st:
            return
        used = st.get("used", 0.0)
        if used < CYCLE_MIN_USED and st.get("start_pct", 0) - st.get("pct", 0) < CYCLE_MIN_DROP:
            return
        rs = st.get("rate_s") or {}
        rec = {"start": st["start"], "end": st.get("seen", st["start"]), "start_pct": st.get("start_pct"),
               "end_pct": st.get("pct"), "used": used, "drop": st.get("drop", 0), "why": st.get("why"),
               "end_why": end, "exact": bool(st.get("exact"))}
        if rs:
            rec["rate"] = _main_rate(rs)  # 0 = 混合
        cycles = self.history.setdefault(key, [])
        cycles.append(rec)
        del cycles[:-KEEP_CYCLES]

    def _other_used(self, key: str, since: float) -> bool:
        """这只读不到以后（since 之后），有没有另一只设备读到过（= 用户换着用另一只）。"""
        return any(k != key and st.get("seen", 0) > since + PAUSE_GAP for k, st in self.state.items())

    def _save(self) -> None:
        self._saved_at = self.clock()
        if not self.path:
            return
        cutoff = time.strftime("%Y-%m-%d", time.localtime(self.clock() - KEEP_DAYS * 86400))
        for days in self.daily.values():
            for d in [d for d in days if d < cutoff]:
                del days[d]
        data = {"v": 2, "state": self.state, "history": self.history, "daily": self.daily, "rates": self.rates}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    # ---------- 查询 ----------
    def avg_rate(self, key: str | None) -> float | None:
        """以往的平均耗电速度（每秒掉多少百分点，按实际使用时间）；记录不够时返回 None。"""
        cycles = [c for c in self.history.get(key or "", []) if c.get("used", 0) >= HIST_MIN_USED and c.get("drop")]
        used = sum(c["used"] for c in cycles)
        drop = sum(c["drop"] for c in cycles)
        if used < HIST_MIN_USED or drop < self.min_drop:
            return None
        return drop / used

    def info(self, key: str | None, percent: int | None = None, now: float | None = None) -> dict | None:
        """返回 {"charging": True} / {"elapsed": 秒, "awake": 实际使用秒, "exact": bool, "remaining": 秒或 None,
        "basis": 估算依据, "full": 满电能用多少秒, "compare": 这次比平时快多少（0.18 = 快 18%）, "since": 时间戳}；
        没记录时返回 None。percent 给当前电量（读不到时用上次记下的）。"""
        st = self.state.get(key or "")
        if not st:
            return None
        if st.get("charging"):
            return {"charging": True}
        if "start" not in st:
            return None
        now = self.clock() if now is None else now
        if self.active_only:
            elapsed = st.get("used", 0.0)
        elif self._other_used(key or "", st.get("seen", now)):  # 现在在用另一只：这只的计时停在最后一次读到时
            elapsed = max(0.0, st.get("seen", now) - st["start"])
        else:
            elapsed = max(0.0, now - st["start"])
        pct = st.get("pct") if percent is None else percent
        awake, drop = st.get("used", 0.0), st.get("drop", 0)
        hist = self.avg_rate(key)
        cur = drop / awake if drop >= self.min_drop and awake >= MIN_ELAPSED else None
        remaining, basis = None, None
        if pct is not None and pct > 0:
            if cur:
                remaining, basis = pct / cur, "now"        # 这次看着掉的电 / 实际使用时间
            elif hist:
                remaining, basis = pct / hist, "history"   # 这次数据还不够：按以往平均
            elif not self.active_only:
                remaining = estimate_remaining(st.get("start_pct"), pct, elapsed, self.min_drop)
                basis = "wall" if remaining is not None else None  # 旧算法：从拔线到现在的平均
        rate = cur or hist
        compare = (cur / hist - 1) if cur and hist and awake >= COMPARE_MIN_USED else None
        return {"charging": False, "elapsed": elapsed, "awake": awake, "exact": bool(st.get("exact")),
                "since": st["start"], "why": st.get("why", "charge" if st.get("exact") else "first"),
                "remaining": remaining, "basis": basis, "compare": compare,
                "full": 100 / rate if rate else None, "per_hour": rate * 3600 if rate else None}

    def cycles(self, key: str | None, now: float | None = None) -> list[dict]:
        """充电记录，新的在前；这一轮（还在用）排第一，带 "current": True。"""
        out = [dict(c) for c in reversed(self.history.get(key or "", []))]
        st = self.state.get(key or "")
        if st and not st.get("charging") and "start" in st:
            out.insert(0, {"start": st["start"], "end": st.get("seen", st["start"]), "start_pct": st.get("start_pct"),
                           "end_pct": st.get("pct"), "used": st.get("used", 0.0), "drop": st.get("drop", 0),
                           "why": st.get("why"), "exact": bool(st.get("exact")), "current": True,
                           "rate": _main_rate(st.get("rate_s") or {})})
        return out

    def day_usage(self, key: str | None, days: int, now: float | None = None) -> list[float]:
        """最近 days 天（今天在最后）每天的实际使用秒数。"""
        now = self.clock() if now is None else now
        d = self.daily.get(key or "", {})
        return [d.get(time.strftime("%Y-%m-%d", time.localtime(now - i * 86400)), 0.0) for i in range(days - 1, -1, -1)]

    def rate_table(self, key: str | None) -> list[dict]:
        """各轮询率下的耗电：[{"rate": 8000, "used": 秒, "per_hour": 每小时掉多少, "full": 满电能用多少秒}]，高的在前。
        实际用了不到半小时、或掉电不到 2% 的档不列（数字不可信）。"""
        out = []
        for r, (used, drop) in (self.rates.get(key or "") or {}).items():
            if used >= MIN_ELAPSED and drop >= 2:
                per = drop / used
                out.append({"rate": int(r), "used": used, "per_hour": per * 3600, "full": 100 / per})
        return sorted(out, key=lambda x: -x["rate"])

    def charge_interval(self, key: str | None) -> float | None:
        """平均多久充一次电（秒，按充电记录的起止时间）；记录少于 2 条时返回 None。"""
        cycles = self.history.get(key or "", [])
        if len(cycles) < 2:
            return None
        return sum(c["end"] - c["start"] for c in cycles) / len(cycles)


MouseRuntime = BatteryRuntime  # 旧名字


def _main_rate(rs: dict) -> int | None:
    if not rs:
        return None
    main, secs = max(rs.items(), key=lambda kv: kv[1])
    return int(main) if secs >= 0.6 * sum(rs.values()) else 0


def estimate_remaining(start_pct, pct, elapsed: float, min_drop: int = MIN_DROP) -> float | None:
    """按计时以来的平均耗电速度估算还能用多少秒；数据不够时返回 None。"""
    if start_pct is None or pct is None:
        return None
    drop = start_pct - pct
    if drop < min_drop or elapsed < MIN_ELAPSED or pct <= 0:
        return None
    return pct / (drop / elapsed)


def _rate_label(r: int) -> str:
    return f"{r // 1000}K" if r >= 1000 else str(r)


def pick_lower_rate(rate: int | None, table: list[dict]) -> int | None:
    """低电量提示里拿来对比的更低轮询率：有记录的档里优先 1000，否则比当前低的最高一档。"""
    lower = sorted((r["rate"] for r in table if rate and r["rate"] < rate), reverse=True)
    if not lower:
        return None
    return 1000 if 1000 in lower else lower[0]


def low_battery_hint(pct: int, rate: int | None, table: list[dict], remaining: float | None = None,
                     alt: int | None = None) -> str:
    """低电量提示的一句话：「按 8K 还能用约 2 小时 · 降到 1K 约 6 小时」。
    remaining 是这次计时的预计（优先用）；没有时按各轮询率耗电表算。数据不够的部分不写，全没有返回 ""。"""
    per = {r["rate"]: r["per_hour"] for r in table if r.get("per_hour")}
    cur = remaining if remaining else (pct / per[rate] * 3600 if rate in per else None)
    parts = []
    if cur:
        parts.append((f"按 {_rate_label(rate)} " if rate else "") + f"还能用{fmt_remaining(cur)}")
    alt = alt if alt is not None else pick_lower_rate(rate, table)
    if alt and rate and alt < rate and alt in per:
        parts.append(f"降到 {_rate_label(alt)} {fmt_remaining(pct / per[alt] * 3600)}")
    return " · ".join(parts)


def fmt_elapsed(sec: float) -> str:
    """3 小时 25 分 / 12 分钟 / 2 天 4 小时。"""
    m = int(sec // 60)
    if m < 60:
        return f"{m} 分钟"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} 小时 {m} 分"
    d, h = divmod(h, 24)
    return f"{d} 天 {h} 小时"


def fmt_remaining(sec: float) -> str:
    """约 11 小时 / 不到 1 小时 / 约 3 天。"""
    h = sec / 3600
    if h < 1:
        return "不到 1 小时"
    if h >= 48:
        return f"约 {round(h / 24)} 天"
    return f"约 {round(h)} 小时"


def fmt_short_elapsed(sec: float) -> str:
    """瓦片上的短写法：3小时25分 / 12分钟 / 2天4小时。"""
    return fmt_elapsed(sec).replace(" ", "")


def fmt_compact(sec: float) -> str:
    """表格里的时长：12 分 / 11 时 12 分 / 3 天 2 时。"""
    m = int(sec // 60)
    if m < 60:
        return f"{m} 分"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} 时 {m} 分" if m else f"{h} 时"
    d, h = divmod(h, 24)
    return f"{d} 天 {h} 时" if h else f"{d} 天"


def fmt_hours(sec: float) -> str:
    """表格里的小时数：3.8 / 0.4 / —（没用）。"""
    return f"{sec / 3600:.1f}" if sec >= 180 else "—"
