"""Проверки переноса QCISD: python3 -m unittest discover backtest/tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data import Bar  # noqa: E402
from qcisd import session_index, qcisd_events, cycle_for  # noqa: E402
from strategies import qcisd_signals  # noqa: E402

T0 = 1704146400000  # 2024-01-01 22:00 UTC = 18:00 UTC-4, начало суток индикатора
M5 = 300_000


def flat(n, p):
    return [Bar(T0 + i * M5, p, p + 1, p - 1, p, 1) for i in range(n)]


class Sessions(unittest.TestCase):
    def test_day_starts_at_22_utc(self):
        c, name = cycle_for("5m")
        self.assertEqual(name, "90M")
        self.assertEqual(session_index(T0, c), 0)
        self.assertEqual(session_index(T0 - M5, c), 15)
        self.assertEqual(session_index(T0 + 90 * 60_000, c), 1)
        self.assertEqual(cycle_for("15m")[1], "Daily")
        self.assertEqual(session_index(T0 + 6 * 3_600_000, cycle_for("15m")[0]), 1)


class BearishConfirm(unittest.TestCase):
    def setUp(self):
        btc, eth = flat(60, 90), flat(60, 90)
        btc[5] = Bar(btc[5].t, 90, 100, 89, 90, 1)       # сессия A: максимумы 100 у обоих
        eth[5] = Bar(eth[5].t, 90, 100, 89, 90, 1)
        btc[20] = Bar(btc[20].t, 95, 110, 94, 105, 1)    # сессия B: BTC выше, ETH ниже — медвежий SSMT
        btc[21] = Bar(btc[21].t, 105, 106, 100, 101, 1)
        btc[22] = Bar(btc[22].t, 93, 93, 91, 92, 1)      # закрытие ниже 95 (открытие зелёной свечи-пивота)
        self.btc, self.eth = btc, eth

    def test_confirm_at_pivot_open(self):
        ev = qcisd_events(self.btc, {"ETHUSDT": self.eth}, "5m")
        conf = [e for e in ev if e.kind == "confirm"]
        self.assertEqual([(e.i, e.dir, e.lvl) for e in conf], [(22, -1, 95)])
        s = qcisd_signals(self.btc, ev)[0]
        self.assertEqual((s.side, s.entry, s.stop), (-1, 92, 93))

    def test_no_signal_without_divergence(self):
        eth = list(self.eth)
        eth[20] = Bar(eth[20].t, 95, 120, 94, 105, 1)    # ETH тоже обновил максимум — дивергенции нет
        ev = qcisd_events(self.btc, {"ETHUSDT": eth}, "5m")
        self.assertFalse([e for e in ev if e.kind == "confirm" and e.dir == -1])

    def test_no_lookahead(self):
        full = qcisd_events(self.btc, {"ETHUSDT": self.eth}, "5m")
        cut = qcisd_events(self.btc[:23], {"ETHUSDT": self.eth[:23]}, "5m")
        self.assertEqual([(e.i, e.kind) for e in full if e.i < 23], [(e.i, e.kind) for e in cut])


if __name__ == "__main__":
    unittest.main()
