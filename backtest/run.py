"""Бэктест сигналов QCISD индикатора cd_Quarterly_cycles.

На котировках брокера (MetaTrader 5, PU Prime) — так, как вы торгуете:
    python3 backtest/run.py --broker-bars backtest/data/backtest_BTCUSD_M5.csv --broker-spec backtest/data/backtest_BTCUSD_spec.txt
  Файлы даёт скрипт mt5/ExportForBacktest.mq5. Издержки — спред каждой свечи, комиссия по вашим сделкам и своп
  из условий символа. Пары для SSMT (ETHUSDT, ADAUSDT) берутся с Binance, как в индикаторе.

На свечах Binance:
    python3 backtest/run.py --start 2024-01-01 --end 2026-12-01 --fee-points 22

Правила: вход на закрытии сигнальной свечи, стоп за её минимумом/максимумом, цель 3R, стоп в приоритете,
окно 288 свечей. Первые 70% периода — обучение, последние 30% — проверка, плюс две половины периода.
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data import INTERVAL_MS, SOURCES, iso, load, load_csv, check_gaps  # noqa: E402
from engine import Costs, simulate, split_by_time, stats  # noqa: E402
from strategies import placeholder_breakout, signals_from_csv, qcisd_signals, green_light  # noqa: E402
from qcisd import qcisd_events  # noqa: E402

HEADER = ("| Период         | Сделок | Побед   | Ожид. R  | R без изд | PF     | Сумма R  | Просад R | Просад 1% |\n"
          "|----------------|--------|---------|----------|-----------|--------|----------|----------|-----------|")
STOP_BUCKETS = [0, 40, 70, 100, 150, 200, 300, 500, 1000, float("inf")]
MIN_STOPS = [0, 50, 100, 150, 200, 300, 400, 600, 1000]


def fmt_row(name: str, st) -> str:
    pf = "∞" if st.profit_factor == float("inf") else f"{st.profit_factor:.2f}"
    return (f"| {name:<14} | {st.n:>6} | {st.winrate * 100:>6.1f}% | {st.expectancy_r:>+8.3f} | {st.gross_expectancy_r:>+9.3f} | "
            f"{pf:>6} | {st.total_r:>+8.1f} | {st.max_dd_r:>8.1f} | {st.max_dd_pct_at_1pct:>8.1f}% |")


def halves(trades, bars, split_ms):
    """(ожидание без издержек, с издержками, сделок) для обучения и проверки."""
    out = []
    for part in split_by_time(trades, bars, split_ms):
        n = len(part)
        out.append((sum(t.r_gross for t in part) / n if n else 0.0, sum(t.r for t in part) / n if n else 0.0, n))
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol", default="BTCUSDT", help="символ Binance (для режима Binance и сверки времени)")
    p.add_argument("--interval", default="5m", choices=INTERVAL_MS)
    p.add_argument("--start", help="начало, напр. 2024-01-01")
    p.add_argument("--end", help="конец, напр. 2026-12-01")
    p.add_argument("--market", default="futures", choices=SOURCES)
    p.add_argument("--bars", help="готовый CSV свечей Binance (t,o,h,l,c,v) вместо загрузки; пары ищутся рядом по имени")
    p.add_argument("--broker-bars", help="свечи брокера из mt5/ExportForBacktest.mq5")
    p.add_argument("--broker-spec", help="условия символа из mt5/ExportForBacktest.mq5")
    p.add_argument("--server-offset", type=float, help="сдвиг времени сервера от UTC, ч (по умолч. +2/+3 по летнему времени США)")
    p.add_argument("--commission-per-lot", type=float, help="комиссия за круг на 1 лот, $ (по умолч. — из ваших сделок)")
    p.add_argument("--strategy", default="qcisd", choices=["qcisd", "placeholder"])
    p.add_argument("--pairs", default="ETHUSDT,ADAUSDT", help="пары для SSMT в порядке индикатора")
    p.add_argument("--event", default="confirm", choices=["confirm", "retest"], help="какое событие QCISD — вход")
    p.add_argument("--tz", type=float, default=-4, help="часовой пояс индикатора, ч (по умолч. UTC-4)")
    p.add_argument("--signals", help="CSV сигналов (time,side[,entry,stop,tag]) вместо расчёта")
    p.add_argument("--no-filters", action="store_true", help="не применять «зелёный светофор»")
    p.add_argument("--keep-hp", action="store_true", help="оставить HP-сигналы в «зелёном светофоре»")
    p.add_argument("--min-stop", type=float, default=70, help="светофор: стоп от, пунктов ($)")
    p.add_argument("--max-stop", type=float, default=200, help="светофор: стоп до, пунктов ($)")
    p.add_argument("--target-r", type=float, default=3.0)
    p.add_argument("--max-bars", type=int, default=288)
    p.add_argument("--fee-pct", type=float, help="комиссия за круг, %% цены (Binance по умолч. 0.10, брокер 0)")
    p.add_argument("--fee-points", type=float, default=0.0, help="доп. издержки за круг, пунктов ($)")
    p.add_argument("--split", type=float, default=0.7, help="доля периода под обучение (по умолч. 0.7)")
    p.add_argument("--trades-csv", help="сохранить список сделок")
    a = p.parse_args(argv)

    extra = None
    if a.broker_bars:
        from broker import load_mt5, load_spec, BrokerCosts, check_offset
        bars, spreads, server_t = load_mt5(a.broker_bars, a.server_offset)
        spec = load_spec(a.broker_spec) if a.broker_spec else {}
        extra = BrokerCosts(spec, spreads, server_t, INTERVAL_MS[a.interval], a.commission_per_lot)
        start = a.start or iso(bars[0].t)[:10]
        end = a.end or iso(bars[-1].t + 86_400_000)[:10]
        fee_pct = 0.0 if a.fee_pct is None else a.fee_pct
        sp = sorted(x * extra.point for x in spreads)
        print(f"Брокер: {spec.get('company', '?')} {spec.get('server', '')}, {spec.get('symbol', '?')}; "
              f"пункт {extra.point}, контракт {extra.contract}")
        print(f"Спред по свечам, $: медиана {sp[len(sp) // 2]:.1f}, у 90% свечей до {sp[int(len(sp) * 0.9)]:.1f}; "
              f"комиссия за круг {extra.commission:.2f} $ (в единицах цены); своп за ночь: "
              f"лонг {extra.swap_per_night(1, bars[-1].c):.1f} $, шорт {extra.swap_per_night(-1, bars[-1].c):.1f} $ "
              f"(режим {extra.swap_mode}; плюс — списание)")
        try:
            ref = load_csv(a.bars) if a.bars else load(a.symbol, a.interval, start, end, a.market)
            print(f"Сверка времени сервера с Binance (сдвиг, ч → недель): {check_offset(bars, ref)} — 0 значит совпало")
        except Exception as e:  # сверка не обязательна
            print(f"! Сверку времени с Binance сделать не удалось: {e}")
    else:
        if a.bars:
            bars = load_csv(a.bars)
        else:
            if not (a.start and a.end):
                p.error("нужны --start и --end (или --bars / --broker-bars)")
            bars = load(a.symbol, a.interval, a.start, a.end, a.market)
        start, end = a.start, a.end
        fee_pct = 0.10 if a.fee_pct is None else a.fee_pct
    gaps = check_gaps(bars, a.interval)
    print(f"Свечи: {len(bars)} ({iso(bars[0].t)} — {iso(bars[-1].t)} UTC), пропусков в истории: {len(gaps)}")

    if a.signals:
        sigs = signals_from_csv(bars, a.signals)
        src = f"сигналы из {a.signals}"
    elif a.strategy == "qcisd":
        pairs = {}
        for ps in a.pairs.split(","):
            pairs[ps] = (load_csv(a.bars.replace(a.symbol, ps)) if a.bars
                         else load(ps, a.interval, start, end, a.market))
        ev = qcisd_events(bars, pairs, a.interval, tz_offset_h=a.tz)
        sigs = qcisd_signals(bars, ev, a.event)
        n_hp = sum(s.tag.startswith("HP") for s in sigs)
        src = f"QCISD {a.event} (пары {a.pairs}; из них HP {n_hp})"
    else:
        sigs = placeholder_breakout(bars, use_filters=False)
        src = "ЗАГЛУШКА-пробой 20 свечей — это НЕ индикатор"
    all_sigs = sigs
    if not a.no_filters:
        sigs = green_light(bars, sigs, a.min_stop, a.max_stop, drop_hp=not a.keep_hp)
        src += f" + зелёный светофор (стоп {a.min_stop:g}–{a.max_stop:g}" + (", с HP)" if a.keep_hp else ", без HP)")
    costs = Costs(points=a.fee_points, pct=fee_pct)
    trades = simulate(bars, sigs, a.target_r, a.max_bars, costs, extra_cost=extra)

    split_ms = bars[0].t + int((bars[-1].t - bars[0].t) * a.split)
    mid_ms = bars[0].t + (bars[-1].t - bars[0].t) // 2
    train, test = split_by_time(trades, bars, split_ms)
    h1, h2 = split_by_time(trades, bars, mid_ms)

    print(f"Сигналы: {src}; найдено {len(sigs)}, сделок {len(trades)} (остальные — пока была открыта позиция)")
    print(f"Цель {a.target_r}R, окно {a.max_bars} свечей, издержки: "
          + ("брокера (спред+комиссия+своп) + " if extra else "") + f"{fee_pct}% + {a.fee_points} п. за круг")
    print(f"Обучение до {iso(split_ms)}, проверка после\n")
    print(HEADER)
    for name, tt in (("Обучение", train), ("Проверка", test), ("1-я половина", h1), ("2-я половина", h2), ("Всё", trades)):
        print(fmt_row(name, stats(tt)))
    print(f"\nВыходы: {stats(trades).reasons}")
    if extra and trades:
        cs = sorted(extra(t.signal, t.exit_i) for t in trades)
        print(f"Издержки брокера на сделку, $: медиана {cs[len(cs) // 2]:.1f}, средняя {sum(cs) / len(cs):.1f}")
    for name, tt in (("обучении", train), ("проверке", test)):
        if len(tt) < 20:
            print(f"! На {name} меньше 20 сделок — выводы делать нельзя")

    # --- размер стопа: где стратегия переживает издержки ---------------------------------------------
    pool = all_sigs if a.no_filters else green_light(bars, all_sigs, 0, float("inf"), drop_hp=not a.keep_hp)
    pool_trades = simulate(bars, pool, a.target_r, a.max_bars, costs, extra_cost=extra)
    print("\nПо размеру стопа сигнальной свечи" + ("" if a.no_filters else " (светофор без ограничения стопа)")
          + ", ожидание в R — обучение / проверка:")
    print("| Стоп, $     | Сделок (об./пр.) | Без издержек    | С издержками    |")
    print("|-------------|------------------|-----------------|-----------------|")
    for lo, hi in zip(STOP_BUCKETS, STOP_BUCKETS[1:]):
        tt = [t for t in pool_trades if lo <= abs(t.signal.entry - t.signal.stop) < hi]
        if not tt:
            continue
        (g1, n1, c1), (g2, n2, c2) = halves(tt, bars, split_ms)
        rng = f"{lo:g}–{hi:g}" if hi != float("inf") else f"{lo:g}+"
        flag = "  <20!" if min(c1, c2) < 20 else ""
        print(f"| {rng:<11} | {c1:>7} / {c2:<6} | {g1:+.3f} / {g2:+.3f} | {n1:+.3f} / {n2:+.3f} |{flag}")

    print("\nЕсли стоп ставить не ближе X $ от входа (дальше минимума/максимума свечи), ожидание в R — обучение / проверка:")
    print("| X, $  | Сделок | Без издержек    | С издержками    | Просадка R |")
    print("|-------|--------|-----------------|-----------------|------------|")
    for x in MIN_STOPS:
        moved = [replace(s, stop=s.entry - s.side * max(abs(s.entry - s.stop), x)) for s in pool]
        tt = simulate(bars, moved, a.target_r, a.max_bars, costs, extra_cost=extra)
        (g1, n1, _), (g2, n2, _) = halves(tt, bars, split_ms)
        print(f"| {x:>5g} | {len(tt):>6} | {g1:+.3f} / {g2:+.3f} | {n1:+.3f} / {n2:+.3f} | {stats(tt).max_dd_r:>10.1f} |")
    print("! Строк в этих таблицах много, часть «хороших» — случайность. Верить только тому, что держится и на обучении, и на проверке.")

    if a.trades_csv:
        import csv
        with open(a.trades_csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["signal_time_utc", "side", "entry", "stop", "risk", "exit_time_utc", "exit", "reason", "r", "r_gross",
                        "cost", "tag"])
            for t in trades:
                s = t.signal
                cost = (extra(s, t.exit_i) if extra else 0) + costs.of(s.entry)
                w.writerow([iso(bars[s.i].t), "long" if s.side > 0 else "short", s.entry, s.stop, round(abs(s.entry - s.stop), 2),
                            iso(bars[t.exit_i].t), t.exit_price, t.reason, round(t.r, 4), round(t.r_gross, 4), round(cost, 2), s.tag])
        print(f"Сделки сохранены в {a.trades_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
