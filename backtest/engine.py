"""Прогон сделок по свечам и метрики.

Правила (из методики пользователя):
- вход по цене закрытия сигнальной свечи; сделка начинает жить со СЛЕДУЮЩЕЙ свечи;
- стоп имеет приоритет: если одна свеча задела и стоп, и цель — считаем стоп;
- окно сделки `max_bars` свечей (288 = сутки на 5M), потом выход по закрытию свечи;
- издержки вычитаются из каждой сделки: в пунктах цены и/или в процентах от цены входа (за круг);
- одновременно открыта одна позиция: сигналы во время открытой сделки пропускаются.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from data import Bar
from strategies import Signal


@dataclass
class Costs:
    points: float = 0.0     # фиксированные издержки за круг в пунктах цены (спред + комиссия брокера)
    pct: float = 0.0        # комиссия за круг в % от цены входа (Binance фьючерсы, тейкер: 0.05% × 2 = 0.10)

    def of(self, price: float) -> float:
        return self.points + price * self.pct / 100


@dataclass
class Trade:
    signal: Signal
    exit_i: int
    exit_price: float
    reason: str            # "stop" | "target" | "time" | "end"
    r: float               # результат в R после издержек
    r_gross: float         # результат в R без издержек


def simulate(bars: list[Bar], signals: list[Signal], target_r: float = 3.0, max_bars: int = 288,
             costs: Costs = Costs(), one_at_a_time: bool = True,
             extra_cost: Optional[Callable[[Signal, int], float]] = None) -> list[Trade]:
    """extra_cost(сигнал, индекс свечи выхода) -> издержки сделки в единицах цены сверх `costs`
    (например, спред и своп брокера из broker.py)."""
    trades: list[Trade] = []
    busy_until = -1
    for s in signals:
        if one_at_a_time and s.i <= busy_until:
            continue
        risk = abs(s.entry - s.stop)
        if risk <= 0 or s.i + 1 >= len(bars):
            continue
        target = s.entry + s.side * target_r * risk
        exit_i, exit_price, reason = None, None, None
        last = min(s.i + max_bars, len(bars) - 1)
        for j in range(s.i + 1, last + 1):
            b = bars[j]
            # Гэп через стоп на открытии — исполнение по открытию (хуже стопа). Цель — строго по уровню (осторожно).
            if s.side > 0:
                hit_stop, hit_tp = b.l <= s.stop, b.h >= target
                stop_px = min(s.stop, b.o)
            else:
                hit_stop, hit_tp = b.h >= s.stop, b.l <= target
                stop_px = max(s.stop, b.o)
            if hit_stop:                  # стоп в приоритете
                exit_i, exit_price, reason = j, stop_px, "stop"
                break
            if hit_tp:
                exit_i, exit_price, reason = j, target, "target"
                break
        if exit_i is None:
            exit_i, exit_price = last, bars[last].c
            reason = "time" if last == s.i + max_bars else "end"
        gross = s.side * (exit_price - s.entry)
        net = gross - costs.of(s.entry) - (extra_cost(s, exit_i) if extra_cost else 0.0)
        trades.append(Trade(s, exit_i, exit_price, reason, net / risk, gross / risk))
        busy_until = exit_i
    return trades


@dataclass
class Stats:
    n: int = 0
    winrate: float = 0.0
    expectancy_r: float = 0.0
    profit_factor: float = 0.0
    total_r: float = 0.0
    max_dd_r: float = 0.0
    max_dd_pct_at_1pct: float = 0.0   # просадка депозита при риске 1% на сделку (со сложным процентом)
    gross_expectancy_r: float = 0.0
    reasons: dict = field(default_factory=dict)


def stats(trades: list[Trade], risk_pct: float = 1.0) -> Stats:
    st = Stats(n=len(trades))
    if not trades:
        return st
    rs = [t.r for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r < 0]
    st.winrate = len(wins) / len(rs)
    st.total_r = sum(rs)
    st.expectancy_r = st.total_r / len(rs)
    st.gross_expectancy_r = sum(t.r_gross for t in trades) / len(rs)
    st.profit_factor = sum(wins) / -sum(losses) if losses else float("inf")
    # Просадка в R по кривой суммы R.
    peak = cum = dd = 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    st.max_dd_r = dd
    # Просадка депозита в % при риске risk_pct на сделку от текущего депозита.
    eq = peak_eq = 1.0
    dd_pct = 0.0
    for r in rs:
        eq *= 1 + r * risk_pct / 100
        peak_eq = max(peak_eq, eq)
        dd_pct = max(dd_pct, 1 - eq / peak_eq)
    st.max_dd_pct_at_1pct = dd_pct * 100
    for t in trades:
        st.reasons[t.reason] = st.reasons.get(t.reason, 0) + 1
    return st


def split_by_time(trades: list[Trade], bars: list[Bar], split_ms: int) -> tuple[list[Trade], list[Trade]]:
    """Сделка относится к периоду по времени сигнальной свечи."""
    train = [t for t in trades if bars[t.signal.i].t < split_ms]
    test = [t for t in trades if bars[t.signal.i].t >= split_ms]
    return train, test
