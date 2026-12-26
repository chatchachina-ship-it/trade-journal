"""Проверки «проверки идеи»: python3 -m unittest discover backtest/tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data import Bar  # noqa: E402
from engine import Trade  # noqa: E402
from strategies import Signal  # noqa: E402
import check_idea as c  # noqa: E402

M5 = 300_000
DAY = 86_400_000


class Idea(unittest.TestCase):
    def test_min_distance_moves_stop_only_further(self):
        bars = [Bar(i * M5, 100, 100, 100, 100, 1) for i in range(3)]
        sigs = [Signal(0, 1, 100, 90), Signal(1, -1, 100, 2000)]
        out = c.apply_idea(bars, sigs, {"filter": {"green_light": False}, "stop": {"min_distance": 50}})
        self.assertEqual([s.stop for s in out], [50, 2000])

    def test_sides_filter(self):
        bars = [Bar(i * M5, 100, 100, 100, 100, 1) for i in range(3)]
        sigs = [Signal(0, 1, 100, 90), Signal(1, -1, 100, 110)]
        out = c.apply_idea(bars, sigs, {"filter": {"green_light": False, "sides": "short"}})
        self.assertEqual([s.side for s in out], [-1])


class Verdict(unittest.TestCase):
    def _trades(self, rs, step=DAY * 3):
        bars = [Bar(i * step, 100, 100, 100, 100, 1) for i in range(len(rs) + 1)]
        return bars, [Trade(Signal(i, 1, 100, 90), i + 1, 0, "target" if r > 0 else "stop", r, r) for i, r in enumerate(rs)]

    def test_small_sample(self):
        bars, tr = self._trades([3, -1] * 5)
        self.assertIn("мало", c.evaluate("x", bars, tr)["verdict"])

    def test_clear_edge_holds(self):
        bars, tr = self._trades([3, -1, 3, -1, -1] * 40)
        self.assertEqual(c.evaluate("x", bars, tr)["verdict"], "держится")

    def test_losing(self):
        bars, tr = self._trades([3, -1, -1, -1, -1] * 40)
        self.assertEqual(c.evaluate("x", bars, tr)["verdict"], "не работает")

    def test_bootstrap_ci_contains_mean(self):
        lo, hi = c.bootstrap_ci([3, -1, -1, 3, -1] * 20)
        self.assertLess(lo, 0.6)
        self.assertGreater(hi, 0.6)


if __name__ == "__main__":
    unittest.main()
