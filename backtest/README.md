# Бэктест на истории Binance

Только стандартная библиотека Python 3.10+. Свечи — фьючерсы Binance (тот же источник, что в `supabase/functions/analyst/market.ts`), кэшируются в `backtest/data/` (не в git).

## Под ваш счёт PU Prime (MetaTrader 5)

1. В MT5 откройте график BTCUSD, перетащите на него скрипт `mt5/ExportForBacktest.mq5` (Навигатор → Скрипты).
   Скрипт только читает: пишет свечи со спредом и условия символа (своп, размер пункта, комиссия по вашим сделкам)
   в `MQL5/Files` (Файл → Открыть каталог данных).
2. Положите оба файла в `backtest/data/` и запустите:
   `python3 backtest/run.py --broker-bars backtest/data/backtest_BTCUSD_M5.csv --broker-spec backtest/data/backtest_BTCUSD_spec.txt`

Время сервера переводится в UTC по правилу «UTC+2 зимой, UTC+3 летом США» и сверяется со свечами Binance.
В конце отчёта — таблицы по размеру стопа: где стратегия переживает издержки.

## Проверить идею

Опишите идею файлом в `backtest/ideas/` (см. `ideas/README.md`) и запустите
`python3 backtest/check_idea.py backtest/ideas/<файл>.json --broker-bars … --broker-spec … --binance 2022-01-01:2024-01-01`.
Отчёт даёт вердикт: «держится», «в плюсе, но не доказано», «не работает» или «мало сделок».
Каждая проверка пишется в журнал `backtest/data/ideas_log.csv`.

## Команды

```bash
python3 -m unittest discover backtest/tests                         # проверки движка
python3 backtest/run.py --start 2024-01-01 --end 2026-12-01         # заглушка-стратегия
python3 backtest/run.py --start 2024-01-01 --end 2026-12-01 --signals my_signals.csv   # свои сигналы
```

Правила: вход на закрытии сигнальной свечи, стоп = минимум/максимум свечи, цель N·R (по умолчанию 3R),
стоп в приоритете, если свеча задела и стоп, и цель; окно 288 свечей, потом выход по времени; одна позиция за раз.
Издержки за круг: `--fee-pct` (по умолчанию 0.10% — тейкер Binance 0.05% × 2) и/или `--fee-points` (PU Prime: 22).
Метрики: ожидание в R, profit factor, сумма R, макс. просадка в R и в % депозита при риске 1%.
Периоды: первые 70% — обучение, последние 30% — проверка (`--split`), плюс две половины для проверки устойчивости.

По умолчанию сигналы — QCISD Confirm индикатора cd_Quarterly_cycles, перенесённые из Pine (`qcisd.py`, нужны свечи ETHUSDT и ADAUSDT). `--strategy placeholder` — простая заглушка-пробой для проверки движка.
CSV сигналов: `time,side,entry,stop,tag` (time — время открытия сигнальной свечи в UTC, entry/stop можно оставить пустыми).
