"""Проверки движка на придуманных свечах: python3 -m unittest discover backtest/tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data import Bar  # noqa: E402
from engine import Costs, simulate, stats, split_by_time  # noqa: E402
from strategies import Signal, trend_4h, placeholder_breakout  # noqa: E402

M5 = 300_000


def bars_from(rows):
    return [Bar(i * M5, o, h, l, c, 1) for i, (o, h, l, c) in enumerate(rows)]


class Engine(unittest.TestCase):
    def test_target_hit(self):
        b = bars_from([(100, 100, 100, 100), (100, 131, 99, 130)])
        t = simulate(b, [Signal(0, 1, 100, 90)], target_r=3)[0]
        self.assertEqual((t.reason, t.exit_price), ("target", 130))
        self.assertAlmostEqual(t.r, 3.0)

    def test_stop_wins_when_both_in_one_bar(self):
        b = bars_from([(100, 100, 100, 100), (100, 135, 85, 100)])
        t = simulate(b, [Signal(0, 1, 100, 90)], target_r=3)[0]
        self.assertEqual(t.reason, "stop")
        self.assertAlmostEqual(t.r, -1.0)

    def test_gap_through_stop_fills_at_open(self):
        b = bars_from([(100, 100, 100, 100), (80, 82, 78, 81)])
        t = simulate(b, [Signal(0, 1, 100, 90)])[0]
        self.assertEqual(t.exit_price, 80)
        self.assertAlmostEqual(t.r, -2.0)

    def test_short_and_time_exit(self):
        b = bars_from([(100, 100, 100, 100)] + [(100, 101, 97, 98)] * 3)
        t = simulate(b, [Signal(0, -1, 100, 110)], target_r=3, max_bars=3)[0]
        self.assertEqual(t.reason, "time")
        self.assertAlmostEqual(t.r, 0.2)

    def test_signal_bar_itself_is_not_traded(self):
        # Сигнальная свеча задела бы стоп, но вход на её закрытии — она не считается.
        b = bars_from([(100, 100, 80, 100), (100, 131, 95, 130)])
        self.assertEqual(simulate(b, [Signal(0, 1, 100, 90)])[0].reason, "target")

    def test_costs(self):
        b = bars_from([(100, 100, 100, 100), (100, 131, 99, 130)])
        t = simulate(b, [Signal(0, 1, 100, 90)], costs=Costs(points=1, pct=1))[0]
        self.assertAlmostEqual(t.r, (30 - 1 - 1) / 10)
        self.assertAlmostEqual(t.r_gross, 3.0)

    def test_one_position_at_a_time(self):
        b = bars_from([(100, 100, 100, 100)] * 2 + [(100, 131, 99, 130)])
        tr = simulate(b, [Signal(0, 1, 100, 90), Signal(1, 1, 100, 90)])
        self.assertEqual(len(tr), 1)


class Metrics(unittest.TestCase):
    def _trades(self, rs):
        b = bars_from([(100, 100, 100, 100)] * (len(rs) * 2 + 2))
        from engine import Trade
        return b, [Trade(Signal(i * 2, 1, 100, 90), i * 2 + 1, 0, "x", r, r) for i, r in enumerate(rs)]

    def test_stats(self):
        _, tr = self._trades([3, -1, -1, -1, 3])
        s = stats(tr)
        self.assertEqual(s.n, 5)
        self.assertAlmostEqual(s.winrate, 0.4)
        self.assertAlmostEqual(s.expectancy_r, 0.6)
        self.assertAlmostEqual(s.profit_factor, 2.0)
        self.assertAlmostEqual(s.max_dd_r, 3.0)
        self.assertAlmostEqual(s.max_dd_pct_at_1pct, (1 - 0.99 ** 3) * 100)

    def test_split(self):
        b, tr = self._trades([1, 2, 3, 4])
        a, c = split_by_time(tr, b, b[4].t)
        self.assertEqual([t.r for t in a], [1, 2])
        self.assertEqual([t.r for t in c], [3, 4])


class NoLookahead(unittest.TestCase):
    def test_4h_trend_uses_only_closed_bars(self):
        # 4ч = 48 свечей по 5M. Тренд не должен меняться от свечей, которых ещё не было.
        rows = [(100 + i, 101 + i, 99 + i, 100 + i) for i in range(48 * 60)]
        b = bars_from(rows)
        f_full = trend_4h(b)
        cut = 48 * 55 + 10
        f_cut = trend_4h(b[:cut + 1])
        for i in range(48 * 52, cut + 1):
            self.assertEqual(f_full(i), f_cut(i))

    def test_placeholder_signals_dont_depend_on_future(self):
        import random
        random.seed(1)
        p, rows = 50000.0, []
        for _ in range(48 * 70):
            o = p
            p += random.gauss(0, 60)
            rows.append((o, max(o, p) + abs(random.gauss(0, 30)), min(o, p) - abs(random.gauss(0, 30)), p))
        b = bars_from(rows)
        full = [s.i for s in placeholder_breakout(b)]
        cut = 48 * 60
        part = [s.i for s in placeholder_breakout(b[:cut])]
        self.assertEqual([i for i in full if i < cut], part)


if __name__ == "__main__":
    unittest.main()
