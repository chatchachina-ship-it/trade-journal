"""Проверки издержек брокера: python3 -m unittest discover backtest/tests"""
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from broker import BrokerCosts, server_offset_hours  # noqa: E402
from strategies import Signal  # noqa: E402

M5 = 300_000


def ms(*a):
    return int(datetime(*a, tzinfo=timezone.utc).timestamp() * 1000)


class Offset(unittest.TestCase):
    def test_ny_close(self):
        self.assertEqual(server_offset_hours(ms(2025, 1, 15, 12)), 2)   # зима
        self.assertEqual(server_offset_hours(ms(2025, 7, 15, 12)), 3)   # лето США
        self.assertEqual(server_offset_hours(ms(2025, 3, 7, 12)), 2)    # до 9 марта 2025
        self.assertEqual(server_offset_hours(ms(2025, 3, 10, 12)), 3)


class Costs(unittest.TestCase):
    def setUp(self):
        # Время сервера: среда 2025-01-15 23:50 и далее по 5 минут.
        t0 = ms(2025, 1, 15, 23, 50)
        self.st = [t0 + i * M5 for i in range(600)]
        spec = {"point": "0.01", "contract_size": "1", "swap_mode": "points", "swap_long": "-2000",
                "swap_short": "500", "swap_3days": "3", "my_lots": "2", "my_commission_total": "-12"}
        self.c = BrokerCosts(spec, [1700] * 600, self.st, M5)

    def test_spread_and_commission_without_overnight(self):
        s = Signal(0, 1, 100.0, 90.0)
        self.assertAlmostEqual(self.c(s, 0), 17 + 6)

    def test_triple_swap_on_wednesday_night(self):
        s = Signal(0, 1, 100.0, 90.0)
        self.assertEqual(self.c.nights(0, 5), 3)                 # полночь среда→четверг — тройной своп
        self.assertAlmostEqual(self.c(s, 5), 17 + 6 + 3 * 20)
        self.assertEqual(self.c.nights(0, 300), 4)               # + полночь на пятницу

    def test_positive_swap_reduces_cost(self):
        s = Signal(0, -1, 100.0, 110.0)
        self.assertAlmostEqual(self.c(s, 5), 17 + 6 - 3 * 5)


if __name__ == "__main__":
    unittest.main()
