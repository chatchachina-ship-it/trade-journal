"""Котировки и издержки брокера (MetaTrader 5, например PU Prime) для бэктеста.

Данные даёт скрипт mt5/ExportForBacktest.mq5 — два файла из MQL5/Files терминала:
  backtest_<символ>_M5.csv   — свечи (Bid) со спредом каждой свечи;
  backtest_<символ>_spec.txt — условия символа: размер пункта, своп, контракт, комиссия по вашим сделкам.

Издержки сделки считаются так (в единицах цены, $ для BTCUSD):
- спред: спред сигнальной свечи (свечи MT5 строятся по Bid, покупка идёт по Ask = Bid + спред);
- комиссия: средняя по вашим сделкам на этом символе за круг на 1 лот, делённая на размер контракта;
- своп: за каждую полночь сервера, пока открыта позиция (в день тройного свопа — ×3).
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

from data import Bar
from strategies import Signal


def _us_dst(d: datetime) -> bool:
    """Летнее время США: со 2-го воскресенья марта до 1-го воскресенья ноября."""
    y = d.year
    mar = datetime(y, 3, 8, tzinfo=timezone.utc)
    start = mar + timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime(y, 11, 1, tzinfo=timezone.utc)
    end = nov + timedelta(days=(6 - nov.weekday()) % 7)
    return start <= d < end


def server_offset_hours(server_ms: int) -> int:
    """ДОГАДКА: сервер брокера живёт по «нью-йоркскому закрытию» — UTC+2 зимой, UTC+3 летом США
    (так у большинства брокеров MT5, включая PU Prime). Проверка: `check_offset` по свечам Binance."""
    d = datetime.fromtimestamp(server_ms / 1000 - 2 * 3600, tz=timezone.utc)
    return 3 if _us_dst(d) else 2


def load_mt5(path: str, fixed_offset_h: float | None = None) -> tuple[list[Bar], list[int], list[int]]:
    """Свечи MT5 -> (свечи с временем UTC, спред каждой свечи в пунктах символа, время сервера)."""
    bars, spreads, server_t = [], [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for x in csv.DictReader(f):
            ts = int(x["time_server"]) * 1000
            off = fixed_offset_h if fixed_offset_h is not None else server_offset_hours(ts)
            bars.append(Bar(int(ts - off * 3_600_000), float(x["open"]), float(x["high"]), float(x["low"]),
                            float(x["close"]), float(x["tick_volume"])))
            spreads.append(int(x["spread_points"]))
            server_t.append(ts)
    return bars, spreads, server_t


def load_spec(path: str) -> dict:
    spec = {}
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            if "=" in line:
                k, v = line.strip().split("=", 1)
                spec[k] = v
    return spec


def check_offset(broker: list[Bar], ref: list[Bar], candidates=(-1, 0, 1)) -> dict:
    """Насколько часов надо сдвинуть свечи брокера, чтобы они совпали с эталоном (Binance): по каждой
    неделе ищем сдвиг с наименьшим расхождением закрытий. Ответ: {сдвиг: число недель}."""
    ref_c = {b.t: b.c for b in ref}
    weeks: dict[int, dict[int, list[float]]] = {}
    for b in broker:
        w = b.t // (7 * 86_400_000)
        for h in candidates:
            c = ref_c.get(b.t + h * 3_600_000)
            if c:
                weeks.setdefault(w, {}).setdefault(h, []).append(abs(b.c - c) / c)
    out: dict[int, int] = {}
    for w, by_h in weeks.items():
        best = min(by_h, key=lambda h: sum(by_h[h]) / len(by_h[h]))
        out[best] = out.get(best, 0) + 1
    return out


class BrokerCosts:
    """extra_cost для engine.simulate: спред + комиссия + своп одной сделки в единицах цены."""

    def __init__(self, spec: dict, spreads: list[int], server_t: list[int], bar_ms: int,
                 commission_per_lot: float | None = None):
        self.point = float(spec.get("point", "0.01"))
        self.contract = float(spec.get("contract_size", "1")) or 1.0
        self.spreads = spreads
        self.server_t = server_t
        self.bar_ms = bar_ms
        if commission_per_lot is None:
            lots = float(spec.get("my_lots", "0") or 0)
            commission_per_lot = abs(float(spec.get("my_commission_total", "0") or 0)) / lots if lots else 0.0
        self.commission = commission_per_lot / self.contract
        self.swap_mode = spec.get("swap_mode", "disabled")
        self.swap_long = float(spec.get("swap_long", "0") or 0)
        self.swap_short = float(spec.get("swap_short", "0") or 0)
        self.swap3 = int(spec.get("swap_3days", "-1") or -1)  # 0 = воскресенье … 6 = суббота

    def swap_per_night(self, side: int, price: float) -> float:
        """Сколько своп ЗАБИРАЕТ за ночь, в единицах цены (плюс = расход)."""
        v = self.swap_long if side > 0 else self.swap_short
        m = self.swap_mode
        if m == "points":
            amt = v * self.point
        elif m in ("currency_symbol", "currency_deposit", "currency_margin"):
            amt = v / self.contract
        elif m in ("interest_current", "interest_open"):
            amt = price * v / 100 / 360
        else:
            amt = 0.0
        return -amt  # в MT5 своп со знаком «минус» — это списание

    def nights(self, entry_i: int, exit_i: int) -> int:
        """Сколько полуночей сервера позиция пересекла (с учётом тройного свопа)."""
        a = self.server_t[entry_i] + self.bar_ms     # вход на закрытии сигнальной свечи
        b = self.server_t[exit_i] + self.bar_ms
        n, day = 0, 86_400_000
        d = (a // day + 1) * day
        while d <= b:
            # День, который закончился в эту полночь (своп за среду списывается в полночь на четверг).
            wd = (datetime.fromtimestamp((d - 1) / 1000, tz=timezone.utc).weekday() + 1) % 7  # 0 = воскресенье
            n += 3 if wd == self.swap3 else 1
            d += day
        return n

    def __call__(self, s: Signal, exit_i: int) -> float:
        spread = self.spreads[s.i] * self.point
        swap = self.nights(s.i, exit_i) * self.swap_per_night(s.side, s.entry)
        return spread + self.commission + swap
