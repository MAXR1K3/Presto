"""
实测轮询率：数鼠标每秒实际上报多少次（Raw Input 事件，和 MouseTester 同原理）。纯计算，不碰设备。

读回一致只说明鼠标把值存下了，不说明它按这个值在跑：同一套协议在不同型号上，档位编码可能不一样
（同是 Compx 方案，0x20 在有的鼠标上是 4000 Hz、在有的老型号上是 2000 Hz），写错了读回也「一致」。
所以适配新鼠标时，读回之后还要实测一次。

鼠标只在移动时上报，晃得慢就测得低：取最高的一段，不取平均。
"""
from __future__ import annotations

import math
import threading
import time

TIERS = (125, 250, 500, 1000, 2000, 4000, 8000)
WINDOW = 0.5          # 数这么长时间里的事件（秒）
MAX_GAP = 0.08        # 中间停顿超过这么久就不算连续移动
MIN_EVENTS = 30


def nearest_tier(hz: float) -> int:
    """最接近的档位，按倍数比（8K 实际测得 6000~8000，按差值比会误成 4000）。"""
    return min(TIERS, key=lambda t: abs(math.log2(t / max(hz, 1.0))))


class RateMeter:
    """事件从界面线程进来（add），测试线程来取结果，所以加锁。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: dict[int, list[float]] = {}

    def add(self, dev: int, now: float | None = None) -> None:
        with self._lock:
            self.events.setdefault(dev, []).append(time.perf_counter() if now is None else now)

    def clear(self) -> None:
        with self._lock:
            self.events.clear()

    def devices(self) -> list[int]:
        with self._lock:
            return list(self.events)

    def rate(self, now: float | None = None, only=None) -> tuple[float, int] | None:
        """(此刻的频率, 哪只)；没有持续移动的返回 None。only(dev) 为假的不看。
        要求整个窗口都在动（没有 >80 毫秒的停顿），这样消息成批处理时也不会算偏。"""
        now = time.perf_counter() if now is None else now
        best = None
        with self._lock:
            for dev, ts in self.events.items():
                cut = 0
                while cut < len(ts) and ts[cut] < now - 1.0:
                    cut += 1
                del ts[:cut]
                if only is not None and not only(dev):
                    continue
                recent = [t for t in ts if t >= now - WINDOW]
                if len(recent) < MIN_EVENTS or now - recent[-1] > MAX_GAP or recent[0] - (now - WINDOW) > MAX_GAP:
                    continue
                if max(b - a for a, b in zip(recent, recent[1:])) > MAX_GAP:
                    continue
                hz = len(recent) / WINDOW
                if best is None or hz > best[0]:
                    best = (hz, dev)
        return best

    def measure(self, only=None, *, timeout: float = 15.0, need: float = 1.5, settle: float = 0.3,
                target: int | None = None, on_sample=None, stop=None) -> float | None:
        """等用户晃鼠标，返回测到的最高频率；一直没晃 / 晃的不是这只返回 None。
        need：持续移动要累计这么久。target：测得明显偏低时接着等（多半是晃得慢），到 timeout 为止。"""
        time.sleep(settle)          # 刚写完：等鼠标换过来
        self.clear()                # 换档之前的事件不算
        t0 = last = time.perf_counter()
        moved, peak = 0.0, 0.0
        while time.perf_counter() - t0 < timeout and not (stop is not None and stop()):
            time.sleep(0.05)
            now = time.perf_counter()
            got = self.rate(now, only)
            if got is not None:
                moved += now - last
                peak = max(peak, got[0])
                if on_sample:
                    on_sample(peak)
                if moved >= need and (target is None or judge(target, peak) != "low"):
                    return peak
            last = now
        return peak or None


def judge(target: int, hz: float) -> str:
    """设的是 target、测得 hz：ok 对得上 / low 偏低（没生效，或者晃得慢）/ high 偏高（肯定不对，鼠标不会多报）。"""
    if nearest_tier(hz) == target:
        return "ok"
    return "low" if hz < target else "high"
