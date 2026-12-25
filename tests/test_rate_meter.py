"""实测轮询率的计算：档位判断、持续移动的要求、只数指定的鼠标。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rate_meter as rm  # noqa: E402


def feed(m, dev, hz, start, seconds):
    for i in range(int(hz * seconds)):
        m.add(dev, start + i / hz)


class RateMeterTest(unittest.TestCase):
    def test_tiers(self):
        for hz, tier in ((118, 125), (490, 500), (980, 1000), (3900, 4000), (6100, 8000), (7900, 8000)):
            self.assertEqual(rm.nearest_tier(hz), tier, hz)
        self.assertEqual([rm.judge(2000, h) for h in (1900, 1000, 4000)], ["ok", "low", "high"])

    def test_rate_needs_continuous_movement(self):
        m = rm.RateMeter()
        feed(m, 1, 1000, 10.0, 0.6)
        self.assertAlmostEqual(m.rate(10.6)[0], 1000, delta=10)
        self.assertIsNone(m.rate(10.8), "停下来了")
        m.clear()
        feed(m, 1, 1000, 20.0, 0.2)
        feed(m, 1, 1000, 20.35, 0.25)
        self.assertIsNone(m.rate(20.6), "中间断过")

    def test_low_tier_still_counts(self):
        m = rm.RateMeter()
        feed(m, 1, 125, 0.0, 0.6)
        self.assertEqual(rm.nearest_tier(m.rate(0.6)[0]), 125)

    def test_only_the_chosen_mouse(self):
        m = rm.RateMeter()
        feed(m, 1, 500, 0.0, 0.6)
        feed(m, 2, 4000, 0.0, 0.6)
        self.assertEqual(m.rate(0.6)[1], 2)
        self.assertEqual(m.rate(0.6, only=lambda d: d == 1)[1], 1)

    def test_gives_up_when_nobody_moves_or_closed(self):
        self.assertIsNone(rm.RateMeter().measure(timeout=0.2, settle=0))
        self.assertIsNone(rm.RateMeter().measure(timeout=30, settle=0, stop=lambda: True))


if __name__ == "__main__":
    unittest.main()
