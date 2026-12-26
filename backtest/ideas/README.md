# Идеи для проверки

Каждая идея — файл JSON. Поля:

- `name`, `description` — как идея звучит словами;
- `signals.event` — вход по `confirm` или `retest` сигнала QCISD; `pairs` — пары SSMT; `tz` — часовой пояс индикатора;
- `filter.green_light` — «зелёный светофор» (EMA50, тренд 4ч, стоп от `min_stop` до `max_stop` $, без HP, если `keep_hp` = false);
- `filter.sides` — `both`, `long` или `short`; `filter.hours_utc` — список часов UTC, в которые разрешён вход (или `null`);
- `stop.min_distance` — стоп не ближе стольких $ от входа (0 — стоп за свечой);
- `target_r` — цель в R; `max_bars` — сколько свечей держать сделку.

Проверка: `python3 backtest/check_idea.py backtest/ideas/<файл>.json --broker-bars … --broker-spec … [--binance 2022-01-01:2024-01-01]`.
