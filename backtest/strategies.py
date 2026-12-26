"""Откуда берутся сигналы.

Сигнал = свеча, на закрытии которой мы входим: направление, вход, стоп.
Цель задаётся в движке кратной риску (1R, 2R, 3R), как уровни −1/−2/−3 Фибоначчи у индикатора.

Источники сигналов:
1. qcisd_signals — сигналы QCISD, пересчитанные из Pine-кода индикатора (см. qcisd.py);
2. signals_from_csv — готовые сигналы (например, выгрузка оповещений TradingView), чтобы сверить перенос;
3. placeholder_breakout — простая заглушка-пробой для проверки движка. Это НЕ индикатор.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from bisect import bisect_right

from data import Bar, INTERVAL_MS, to_ms


@dataclass
class Signal:
    i: int          # индекс сигнальной свечи (вход на её закрытии)
    side: int       # +1 лонг, −1 шорт
    entry: float
    stop: float
    tag: str = ""   # например, цвет «светофора»


def ema_series(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < n:
        return out
    k = 2 / (n + 1)
    e = sum(values[:n]) / n
    out[n - 1] = e
    for i in range(n, len(values)):
        e = values[i] * k + e * (1 - k)
        out[i] = e
    return out


def resample(bars: list[Bar], interval_ms: int) -> list[Bar]:
    out: list[Bar] = []
    for b in bars:
        t = b.t // interval_ms * interval_ms
        if out and out[-1].t == t:
            x = out[-1]
            x.h, x.l, x.c, x.v = max(x.h, b.h), min(x.l, b.l), b.c, x.v + b.v
        else:
            out.append(Bar(t, b.o, b.h, b.l, b.c, b.v))
    return out


def trend_4h(bars: list[Bar], fast: int = 20, slow: int = 50):
    """Функция i -> направление тренда 4ч (+1/−1/0) по ЗАКРЫТЫМ к моменту закрытия свечи i 4-часовым барам.
    Догадка: тренд = EMA20 выше/ниже EMA50 на 4ч. Как именно его считает индикатор — уточнить."""
    step4 = INTERVAL_MS["4h"]
    h4 = resample(bars, step4)
    c = [b.c for b in h4]
    ef, es = ema_series(c, fast), ema_series(c, slow)
    closes = [b.t + step4 for b in h4]  # время закрытия 4ч бара
    step = bars[1].t - bars[0].t if len(bars) > 1 else 0

    def at(i: int) -> int:
        now = bars[i].t + step               # момент закрытия сигнальной свечи
        j = bisect_right(closes, now) - 1    # последний 4ч бар, закрытый к этому моменту
        if j < 0 or ef[j] is None or es[j] is None:
            return 0
        return 1 if ef[j] > es[j] else -1 if ef[j] < es[j] else 0
    return at


def placeholder_breakout(bars: list[Bar], lookback: int = 20, min_stop: float = 70, max_stop: float = 200,
                         use_filters: bool = True) -> list[Signal]:
    """ЗАГЛУШКА. Закрытие свечи за максимумом/минимумом предыдущих `lookback` свечей вместо линии QCISD.
    Уровни как у индикатора: вход = закрытие сигнальной свечи, стоп = её минимум (лонг) / максимум (шорт).
    Фильтры «зелёного светофора» из заметок пользователя: цена по нужную сторону EMA50, тренд 4ч туда же,
    стоп 70–200 пунктов."""
    c = [b.c for b in bars]
    e50 = ema_series(c, 50)
    tr = trend_4h(bars)
    out: list[Signal] = []
    for i in range(max(lookback, 50), len(bars)):
        b = bars[i]
        hi = max(x.h for x in bars[i - lookback:i])
        lo = min(x.l for x in bars[i - lookback:i])
        side = 1 if b.c > hi else -1 if b.c < lo else 0
        if not side:
            continue
        entry, stop = b.c, (b.l if side > 0 else b.h)
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        if use_filters:
            if e50[i] is None or (b.c - e50[i]) * side <= 0:
                continue
            if tr(i) != side:
                continue
            if not (min_stop <= risk <= max_stop):
                continue
        out.append(Signal(i, side, entry, stop, "placeholder"))
    return out


def signals_from_csv(bars: list[Bar], path: str) -> list[Signal]:
    """Готовые сигналы из CSV. Колонки: time (ISO UTC или мс — время ОТКРЫТИЯ сигнальной свечи), side (long/short),
    необязательно entry, stop, tag. Если entry/stop пустые — берутся закрытие и минимум/максимум свечи."""
    idx = {b.t: i for i, b in enumerate(bars)}
    out: list[Signal] = []
    missing = 0
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            t = row["time"].strip()
            ms = int(t) if t.isdigit() else to_ms(t.replace(" ", "T"))
            i = idx.get(ms)
            if i is None:
                missing += 1
                continue
            side = 1 if row["side"].strip().lower() in ("long", "buy", "1", "+1") else -1
            b = bars[i]
            entry = float(row["entry"]) if row.get("entry") else b.c
            stop = float(row["stop"]) if row.get("stop") else (b.l if side > 0 else b.h)
            out.append(Signal(i, side, entry, stop, row.get("tag", "") or ""))
    if missing:
        print(f"! {missing} сигналов не нашли свою свечу в истории (другой таймфрейм или период?) — пропущены")
    return sorted(out, key=lambda s: s.i)


def green_light(bars: list[Bar], sigs: list[Signal], min_stop: float = 70, max_stop: float = 200,
                drop_hp: bool = True) -> list[Signal]:
    """«Зелёный светофор» из заметок (версия 23.09.2026): цена по нужную сторону EMA50, тренд 4ч туда же,
    стоп 70–200 пунктов, сигнал не HP. ДОГАДКА: EMA50 и тренд считаются на том же графике; как точно
    это сделано в копии индикатора — сверить."""
    e50 = ema_series([b.c for b in bars], 50)
    tr = trend_4h(bars)
    out = []
    for s in sigs:
        risk = abs(s.entry - s.stop)
        if e50[s.i] is None or (bars[s.i].c - e50[s.i]) * s.side <= 0:
            continue
        if tr(s.i) != s.side or not (min_stop <= risk <= max_stop):
            continue
        if drop_hp and s.tag.startswith("HP"):
            continue
        out.append(s)
    return out


def qcisd_signals(bars: list[Bar], events, kind: str = "confirm") -> list[Signal]:
    """События QCISD -> сигналы. Вход на закрытии свечи события, стоп за её минимумом/максимумом
    (точка 1 Фибоначчи), как в оповещениях индикатора. Несколько событий на одной свече в одну сторону — один сигнал."""
    seen, out = set(), []
    for e in events:
        if e.kind != kind or (e.i, e.dir) in seen:
            continue
        seen.add((e.i, e.dir))
        b = bars[e.i]
        stop = b.l if e.dir > 0 else b.h
        if abs(b.c - stop) <= 0:
            continue
        out.append(Signal(e.i, e.dir, b.c, stop, ("HP-" if e.hp else "") + e.pair))
    return sorted(out, key=lambda s: s.i)
