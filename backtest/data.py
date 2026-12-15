"""Загрузка свечей Binance (USDⓈ-M фьючерсы) с кэшем на диске.

Тот же источник, что в supabase/functions/analyst/market.ts (fapi.binance.com/fapi/v1/klines),
только постранично на всю нужную историю. Без зависимостей, кроме стандартной библиотеки.
"""
from __future__ import annotations

import csv
import json
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

INTERVAL_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
               "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "1d": 86_400_000}

SOURCES = {
    "futures": "https://fapi.binance.com/fapi/v1/klines",  # как в market.ts, лимит 1500 за запрос
    "spot": "https://api.binance.com/api/v3/klines",       # лимит 1000
}

CACHE_DIR = os.path.join(os.path.dirname(__file__), "data")


@dataclass
class Bar:
    t: int      # время открытия свечи, мс UTC
    o: float
    h: float
    l: float
    c: float
    v: float


def to_ms(s: str) -> int:
    """'2024-01-01' или '2024-01-01T12:00' -> мс UTC."""
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp() * 1000)


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def _get(url: str) -> list:
    err: Exception | None = None
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "trade-journal-backtest"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except Exception as e:  # сеть, 429, 5xx — повтор с паузой
            err = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Binance не ответил: {err}")


def fetch(symbol: str, interval: str, start_ms: int, end_ms: int, market: str = "futures") -> list[Bar]:
    """Свечи [start_ms, end_ms) постранично вперёд."""
    step = INTERVAL_MS[interval]
    limit = 1500 if market == "futures" else 1000
    out: list[Bar] = []
    t = start_ms
    while t < end_ms:
        q = urllib.parse.urlencode({"symbol": symbol, "interval": interval, "startTime": t,
                                    "endTime": end_ms - 1, "limit": limit})
        rows = _get(f"{SOURCES[market]}?{q}")
        if not rows:
            break
        for k in rows:
            out.append(Bar(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])))
        t = int(rows[-1][0]) + step
        time.sleep(0.15)  # бережно к лимитам Binance
    # Последняя свеча может быть ещё не закрыта: отбрасываем её.
    now = int(time.time() * 1000)
    return [b for b in out if b.t + step <= now]


def save_csv(bars: list[Bar], path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "o", "h", "l", "c", "v"])
        for b in bars:
            w.writerow([b.t, b.o, b.h, b.l, b.c, b.v])


def load_csv(path: str) -> list[Bar]:
    with open(path, newline="") as f:
        r = csv.DictReader(f)
        return [Bar(int(x["t"]), float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), float(x["v"])) for x in r]


def load(symbol: str, interval: str, start: str, end: str, market: str = "futures", refresh: bool = False) -> list[Bar]:
    """Свечи из кэша backtest/data/, а если их там нет — с Binance (и сохраняет в кэш)."""
    path = os.path.join(CACHE_DIR, f"{market}_{symbol}_{interval}_{start}_{end}.csv")
    if os.path.exists(path) and not refresh:
        return load_csv(path)
    bars = fetch(symbol, interval, to_ms(start), to_ms(end), market)
    if not bars:
        raise RuntimeError("Binance вернул пустую историю — проверь тикер и даты")
    save_csv(bars, path)
    return bars


def check_gaps(bars: list[Bar], interval: str) -> list[tuple[int, int]]:
    """Пропуски в истории (Binance иногда стоял на обслуживании). Возвращает (начало, длина в свечах)."""
    step = INTERVAL_MS[interval]
    return [(a.t, (b.t - a.t) // step - 1) for a, b in zip(bars, bars[1:]) if b.t - a.t != step]


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Скачать свечи Binance в backtest/data/")
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--interval", default="5m", choices=INTERVAL_MS)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--market", default="futures", choices=SOURCES)
    a = p.parse_args()
    bs = load(a.symbol, a.interval, a.start, a.end, a.market, refresh=True)
    print(f"{len(bs)} свечей: {iso(bs[0].t)} — {iso(bs[-1].t)}; пропусков: {len(check_gaps(bs, a.interval))}")
