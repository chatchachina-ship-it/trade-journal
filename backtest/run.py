"""Бэктест: python3 backtest/run.py --start 2024-01-01 --end 2026-12-01

По умолчанию: сигналы QCISD Confirm индикатора cd_Quarterly_cycles (BTCUSDT + пары ETHUSDT, ADAUSDT),
5M, фьючерсы Binance, цель 3R, окно 288 свечей,
издержки = комиссия Binance 0.10% за круг (тейкер 0.05% × 2) — можно добавить пункты (--fee-points 22).
Первые 70% периода — обучение (train), последние 30% — проверка (test).
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data import INTERVAL_MS, SOURCES, iso, load, load_csv, check_gaps  # noqa: E402
from engine import Costs, simulate, split_by_time, stats  # noqa: E402
from strategies import placeholder_breakout, signals_from_csv, qcisd_signals, green_light  # noqa: E402
from qcisd import qcisd_events  # noqa: E402


def fmt_row(name: str, st) -> str:
    pf = "∞" if st.profit_factor == float("inf") else f"{st.profit_factor:.2f}"
    return (f"| {name:<14} | {st.n:>6} | {st.winrate * 100:>6.1f}% | {st.expectancy_r:>+8.3f} | {st.gross_expectancy_r:>+8.3f} | "
            f"{pf:>6} | {st.total_r:>+8.1f} | {st.max_dd_r:>7.1f} | {st.max_dd_pct_at_1pct:>7.1f}% |")


HEADER = ("| Период         | Сделок | Побед   | Ожид. R  | R без изд | PF     | Сумма R  | Просад R | Просад 1% |\n"
          "|----------------|--------|---------|----------|-----------|--------|----------|----------|-----------|")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--interval", default="5m", choices=INTERVAL_MS)
    p.add_argument("--start", help="начало, напр. 2024-01-01")
    p.add_argument("--end", help="конец, напр. 2026-12-01")
    p.add_argument("--market", default="futures", choices=SOURCES)
    p.add_argument("--bars", help="готовый CSV свечей (t,o,h,l,c,v) вместо загрузки")
    p.add_argument("--strategy", default="qcisd", choices=["qcisd", "placeholder"])
    p.add_argument("--pairs", default="ETHUSDT,ADAUSDT", help="пары для SSMT в порядке индикатора")
    p.add_argument("--event", default="confirm", choices=["confirm", "retest"], help="какое событие QCISD — вход")
    p.add_argument("--tz", type=float, default=-4, help="часовой пояс индикатора, ч (по умолч. UTC-4)")
    p.add_argument("--signals", help="CSV сигналов (time,side[,entry,stop,tag]) вместо расчёта")
    p.add_argument("--no-filters", action="store_true", help="не применять «зелёный светофор»")
    p.add_argument("--target-r", type=float, default=3.0)
    p.add_argument("--max-bars", type=int, default=288)
    p.add_argument("--fee-pct", type=float, default=0.10, help="комиссия за круг, %% от цены (по умолч. 0.10)")
    p.add_argument("--fee-points", type=float, default=0.0, help="издержки за круг в пунктах (PU Prime: 22)")
    p.add_argument("--split", type=float, default=0.7, help="доля периода под обучение (по умолч. 0.7)")
    p.add_argument("--trades-csv", help="сохранить список сделок")
    a = p.parse_args(argv)

    if a.bars:
        bars = load_csv(a.bars)
    else:
        if not (a.start and a.end):
            p.error("нужны --start и --end (или --bars)")
        bars = load(a.symbol, a.interval, a.start, a.end, a.market)
    gaps = check_gaps(bars, a.interval)
    print(f"Свечи: {len(bars)} ({iso(bars[0].t)} — {iso(bars[-1].t)} UTC), пропусков в истории: {len(gaps)}")

    if a.signals:
        sigs = signals_from_csv(bars, a.signals)
        src = f"сигналы из {a.signals}"
    elif a.strategy == "qcisd":
        pairs = {}
        for ps in a.pairs.split(","):
            pairs[ps] = load_csv(a.bars.replace(a.symbol, ps)) if a.bars else load(ps, a.interval, a.start, a.end, a.market)
        ev = qcisd_events(bars, pairs, a.interval, tz_offset_h=a.tz)
        sigs = qcisd_signals(bars, ev, a.event)
        n_hp = sum(s.tag.startswith("HP") for s in sigs)
        src = f"QCISD {a.event} (пары {a.pairs}; из них HP {n_hp})"
        if not a.no_filters:
            sigs = green_light(bars, sigs)
            src += " + зелёный светофор"
    else:
        sigs = placeholder_breakout(bars, use_filters=not a.no_filters)
        src = "ЗАГЛУШКА (пробой 20 свечей" + ("" if a.no_filters else " + фильтры светофора") + ") — это НЕ индикатор QCISD"
    costs = Costs(points=a.fee_points, pct=a.fee_pct)
    trades = simulate(bars, sigs, a.target_r, a.max_bars, costs)

    split_ms = bars[0].t + int((bars[-1].t - bars[0].t) * a.split)
    train, test = split_by_time(trades, bars, split_ms)
    mid_ms = bars[0].t + (bars[-1].t - bars[0].t) // 2
    h1, h2 = split_by_time(trades, bars, mid_ms)

    print(f"Сигналы: {src}; найдено {len(sigs)}, сделок {len(trades)} (остальные — пока была открыта позиция)")
    print(f"Цель {a.target_r}R, окно {a.max_bars} свечей, издержки {a.fee_pct}% + {a.fee_points} п. за круг")
    print(f"Обучение до {iso(split_ms)}, проверка после\n")
    print(HEADER)
    for name, tt in (("Обучение", train), ("Проверка", test), ("1-я половина", h1), ("2-я половина", h2), ("Всё", trades)):
        print(fmt_row(name, stats(tt)))
    st = stats(trades)
    print(f"\nВыходы: {st.reasons}")
    print("\nЧувствительность к издержкам (ожидание в R: обучение / проверка):")
    for label, cc in (("без издержек", Costs()), ("5 п.", Costs(points=5)), ("10 п.", Costs(points=10)),
                      ("22 п. (PU Prime)", Costs(points=22)), ("Binance 0.10%", Costs(pct=0.10)), ("Binance 0.04% (мейкер)", Costs(pct=0.04))):
        tt = simulate(bars, sigs, a.target_r, a.max_bars, cc)
        tr_, te_ = split_by_time(tt, bars, split_ms)
        print(f"  {label:<24} {stats(tr_).expectancy_r:+.3f} / {stats(te_).expectancy_r:+.3f}")
    for name, tt in (("обучении", train), ("проверке", test)):
        if len(tt) < 20:
            print(f"! На {name} меньше 20 сделок — выводы делать нельзя")
    if not a.signals and a.strategy == "placeholder":
        print("! Это прогон ЗАГЛУШКИ: цифры показывают, что движок работает, а не качество индикатора.")

    if a.trades_csv:
        import csv
        with open(a.trades_csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["signal_time", "side", "entry", "stop", "exit_time", "exit", "reason", "r", "r_gross", "tag"])
            for t in trades:
                s = t.signal
                w.writerow([iso(bars[s.i].t), "long" if s.side > 0 else "short", s.entry, s.stop,
                            iso(bars[t.exit_i].t), t.exit_price, t.reason, round(t.r, 4), round(t.r_gross, 4), s.tag])
        print(f"Сделки сохранены в {a.trades_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
