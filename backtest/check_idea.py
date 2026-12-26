"""Проверка торговой идеи до того, как рисковать деньгами.

Идея описывается файлом JSON (пример — backtest/ideas/min_stop_1000.json) и проверяется на одной или нескольких
историях с издержками PU Prime. На выходе — вердикт простыми словами:

    python3 backtest/check_idea.py backtest/ideas/min_stop_1000.json \\
        --broker-bars backtest/data/backtest_BTCUSD_M5.csv --broker-spec backtest/data/backtest_BTCUSD_spec.txt \\
        --binance 2022-01-01:2024-01-01

- `--broker-bars/--broker-spec` — котировки и условия вашего счёта PU Prime из mt5/ExportForBacktest.mq5;
- `--binance A:B` — свечи Binance за период, но с издержками PU Prime (спред — медиана по вашим свечам MT5,
  своп и комиссия — из условий символа). Нужен, когда истории у брокера мало. Можно указать несколько раз.

Что считается «держится»: на каждой истории сделок не меньше 30, ожидание с издержками выше нуля и на обучении
(первые 70%), и на проверке (последние 30%), нижняя граница 95% интервала (бутстрэп) выше нуля, и в плюсе
не меньше 60% кварталов. Каждая проверка записывается в backtest/data/ideas_log.csv: чем больше идей проверено,
тем выше шанс, что «находка» случайна, и отчёт об этом напоминает.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
from dataclasses import replace
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data import INTERVAL_MS, Bar, iso, load  # noqa: E402
from engine import Costs, simulate, split_by_time, stats  # noqa: E402
from qcisd import qcisd_events  # noqa: E402
from strategies import Signal, green_light, qcisd_signals  # noqa: E402

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "ideas_log.csv")


def apply_idea(bars: list[Bar], sigs: list[Signal], idea: dict) -> list[Signal]:
    f = idea.get("filter", {})
    if f.get("green_light", True):
        sigs = green_light(bars, sigs, f.get("min_stop", 0) or 0, f.get("max_stop") or float("inf"),
                           drop_hp=not f.get("keep_hp", False))
    elif not f.get("keep_hp", True):
        sigs = [s for s in sigs if not s.tag.startswith("HP")]
    side = f.get("sides", "both")
    if side in ("long", "short"):
        sigs = [s for s in sigs if s.side == (1 if side == "long" else -1)]
    hours = f.get("hours_utc")
    if hours:
        sigs = [s for s in sigs if datetime.fromtimestamp(bars[s.i].t / 1000, tz=timezone.utc).hour in hours]
    md = idea.get("stop", {}).get("min_distance", 0) or 0
    if md:
        sigs = [replace(s, stop=s.entry - s.side * max(abs(s.entry - s.stop), md)) for s in sigs]
    return sigs


def bootstrap_ci(rs: list[float], n_boot: int = 2000, seed: int = 7) -> tuple[float, float]:
    """95% интервал для среднего R: пересобираем сделки с повторами 2000 раз."""
    if len(rs) < 2:
        return float("nan"), float("nan")
    rnd = random.Random(seed)
    n = len(rs)
    means = sorted(sum(rs[rnd.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return means[int(0.025 * n_boot)], means[int(0.975 * n_boot) - 1]


def quarters(trades, bars) -> tuple[int, int]:
    by_q: dict[str, list[float]] = {}
    for t in trades:
        d = datetime.fromtimestamp(bars[t.signal.i].t / 1000, tz=timezone.utc)
        by_q.setdefault(f"{d.year}Q{(d.month - 1) // 3 + 1}", []).append(t.r)
    full = [v for v in by_q.values() if len(v) >= 5]
    return sum(sum(v) > 0 for v in full), len(full)


def evaluate(name: str, bars, trades, split: float = 0.7) -> dict:
    split_ms = bars[0].t + int((bars[-1].t - bars[0].t) * split)
    tr, te = split_by_time(trades, bars, split_ms)
    s, s1, s2 = stats(trades), stats(tr), stats(te)
    lo, hi = bootstrap_ci([t.r for t in trades])
    qp, qn = quarters(trades, bars)
    if s.n < 30 or min(s1.n, s2.n) < 10:
        verdict = "мало сделок — вывод делать нельзя"
    elif s1.expectancy_r > 0 and s2.expectancy_r > 0 and lo > 0 and qn and qp / qn >= 0.6:
        verdict = "держится"
    elif s.expectancy_r > 0:
        verdict = "в плюсе, но не доказано: может быть случайностью"
    else:
        verdict = "не работает"
    exits = ", ".join(f"{k} {v * 100 // max(s.n, 1)}%" for k, v in sorted(s.reasons.items(), key=lambda x: -x[1]))
    return dict(exits=exits, name=name, period=f"{iso(bars[0].t)[:10]} — {iso(bars[-1].t)[:10]}", n=s.n, win=s.winrate,
                e=s.expectancy_r, e_gross=s.gross_expectancy_r, pf=s.profit_factor, dd=s.max_dd_r,
                dd_pct=s.max_dd_pct_at_1pct, e_train=s1.expectancy_r, e_test=s2.expectancy_r, n_train=s1.n,
                n_test=s2.n, ci=(lo, hi), q=(qp, qn), verdict=verdict)


def pu_costs_for(bars: list[Bar], spec: dict, spread_points: int, bar_ms: int):
    """Издержки PU Prime для чужих свечей: постоянный спред и своп/комиссия из условий символа."""
    from broker import BrokerCosts, server_offset_hours
    server_t = [b.t + server_offset_hours(b.t + 2 * 3_600_000) * 3_600_000 for b in bars]
    return BrokerCosts(spec, [spread_points] * len(bars), server_t, bar_ms)


def run_on(name, bars, pairs, idea, extra, interval) -> dict:
    sg = idea.get("signals", {})
    ev = qcisd_events(bars, pairs, interval, tz_offset_h=sg.get("tz", -4))
    sigs = apply_idea(bars, qcisd_signals(bars, ev, sg.get("event", "confirm")), idea)
    trades = simulate(bars, sigs, idea.get("target_r", 3.0), idea.get("max_bars", 288), Costs(), extra_cost=extra)
    return evaluate(name, bars, trades)


def log_check(idea: dict, results: list[dict]) -> int:
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["checked_at_utc", "idea", "dataset", "trades", "expectancy_r", "verdict"])
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        for r in results:
            w.writerow([now, idea.get("name", "?"), r["name"], r["n"], round(r["e"], 4), r["verdict"]])
    with open(LOG, newline="") as f:
        return len({row["idea"] for row in csv.DictReader(f)})


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("idea", help="файл JSON с описанием идеи")
    p.add_argument("--broker-bars")
    p.add_argument("--broker-spec")
    p.add_argument("--binance", action="append", default=[], help="период Binance A:B (YYYY-MM-DD:YYYY-MM-DD)")
    p.add_argument("--interval", default="5m", choices=INTERVAL_MS)
    p.add_argument("--no-log", action="store_true", help="не записывать проверку в журнал идей")
    a = p.parse_args(argv)

    with open(a.idea, encoding="utf-8") as f:
        idea = json.load(f)
    pair_names = idea.get("signals", {}).get("pairs", "ETHUSDT,ADAUSDT").split(",")
    bar_ms = INTERVAL_MS[a.interval]
    print(f"Идея: {idea.get('name')}\n  {idea.get('description', '')}\n")

    spec, spread_med = {}, 1700
    results = []
    if a.broker_bars:
        from broker import BrokerCosts, load_mt5, load_spec
        bars, spreads, server_t = load_mt5(a.broker_bars)
        spec = load_spec(a.broker_spec) if a.broker_spec else {}
        spread_med = sorted(spreads)[len(spreads) // 2]
        start, end = iso(bars[0].t)[:10], iso(bars[-1].t + 86_400_000)[:10]
        pairs = {n: load(n, a.interval, start, end) for n in pair_names}
        extra = BrokerCosts(spec, spreads, server_t, bar_ms)
        results.append(run_on(f"PU Prime {spec.get('server', '')}", bars, pairs, idea, extra, a.interval))
    elif a.binance:
        p.error("для --binance нужны условия счёта: добавьте --broker-bars и --broker-spec")
    for period in a.binance:
        s, e = period.split(":")
        bars = load("BTCUSDT", a.interval, s, e)
        pairs = {n: load(n, a.interval, s, e) for n in pair_names}
        extra = pu_costs_for(bars, spec, spread_med, bar_ms)
        results.append(run_on(f"Binance + издержки PU Prime", bars, pairs, idea, extra, a.interval))

    print("| История | Период | Сделок | Побед | Ожид. R | без изд. | Обуч. / пров. | 95% интервал | Кварталы в плюсе | Просадка R | Выходы | Вердикт |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in results:
        print(f"| {r['name']} | {r['period']} | {r['n']} | {r['win'] * 100:.0f}% | {r['e']:+.3f} | {r['e_gross']:+.3f} | "
              f"{r['e_train']:+.3f} / {r['e_test']:+.3f} | {r['ci'][0]:+.3f}…{r['ci'][1]:+.3f} | {r['q'][0]} из {r['q'][1]} | "
              f"{r['dd']:.1f} | {r['exits']} | {r['verdict']} |")
    if not results:
        p.error("нет данных: укажите --broker-bars/--broker-spec и, если нужно, --binance")
    ok = all(r["verdict"] == "держится" for r in results)
    print("\nИтог: " + ("идея держится на всех историях." if ok else
                       "идея НЕ подтверждена — деньгами на ней рисковать рано."))
    if not a.no_log:
        k = log_check(idea, results)
        print(f"В журнале проверено идей: {k}. Чем их больше, тем вероятнее, что одна «держится» случайно"
              + (f" (при {k} идеях ждать случайную «удачу» — нормально)." if k >= 5 else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
