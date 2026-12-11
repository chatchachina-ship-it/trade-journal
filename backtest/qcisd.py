"""Сигналы QCISD индикатора cd_Quarterly_cycles, перенесённые из Pine (indicator/cd_Quarterly_cycles_SSMT_TPD_Cx.pine).

Что перенесено (номера строк — по файлу Pine):
- f_main_process (≈1341–1460): максимум/минимум текущей и двух прошлых сессий цикла, свеча-пивот, «bias»;
- f_ssmt (≈1464–1830): SSMT-дивергенция BTC с парой (ETH и ADA — триада Auto для BTC), создание линии QCISD
  и движок сопровождения: Confirm / Retest / Invalidated, с меткой HP (по направлению bias);
- сессии цикла (≈795–995): сутки начинаются в 18:00 по часовому поясу индикатора (по умолчанию UTC-4,
  т. е. 22:00 UTC); 90-минутный цикл — для графиков 3–10 мин, суточный (4 × 6 ч) — для 15–30 мин.

Не перенесено (на сигналы QCISD не влияет): рисование, скрытые SSMT, PSP/TPD, остальные циклы.
Допущения помечены «ДОГАДКА».
"""
from __future__ import annotations

from dataclasses import dataclass, field

from data import Bar, INTERVAL_MS

DAY_MS = 86_400_000


def session_index(t: int, cycle_ms: int, tz_offset_h: float = -4, day_start_hour: int = 18) -> int:
    """Номер сессии внутри суток цикла (0..15 для 90 мин, 0..3 для 6 ч)."""
    start_utc_ms = int(((day_start_hour - tz_offset_h) % 24) * 3_600_000)
    return ((t - start_utc_ms) % DAY_MS) // cycle_ms


def cycle_for(interval: str) -> tuple[int, str]:
    """Какой цикл рисует QCISD на этом таймфрейме (qcisd_vis в f_ssmt)."""
    s = INTERVAL_MS[interval] // 1000
    if 180 <= s <= 600:
        return 90 * 60_000, "90M"
    if 900 <= s <= 1800:
        return 6 * 3_600_000, "Daily"
    raise ValueError("QCISD перенесён для таймфреймов 3–10 мин (цикл 90M) и 15–30 мин (цикл Daily)")


class Proc:
    """f_main_process для одного актива."""

    def __init__(self, b: Bar):
        self.o0 = self.o1 = self.o2 = b.o
        self.c1 = self.c2 = b.c
        self.hmax = self.hmax1 = self.hmax2 = b.h
        self.lmin = self.lmin1 = self.lmin2 = b.l
        self.hmaxt = self.lmint = self.hmaxt1 = self.lmint1 = b.t
        self.hmax_o, self.hmax_c, self.hmax_po = b.o, b.c, b.o
        self.lmin_o, self.lmin_c, self.lmin_po = b.o, b.c, b.o
        self.bias = 0
        self.prev_close = b.c
        self.prev_open = b.o

    def step(self, b: Bar, changed: bool, same: bool) -> None:
        p_hmax, p_lmin, p_hmaxt, p_lmint, p_o0 = self.hmax, self.lmin, self.hmaxt, self.lmint, self.o0
        p_close, p_open = self.prev_close, self.prev_open
        if changed:
            self.o0, self.hmax, self.lmin = b.o, b.h, b.l
            self.hmaxt = self.lmint = b.t
            self.hmax_o, self.hmax_c, self.hmax_po = b.o, b.c, p_open
            self.lmin_o, self.lmin_c, self.lmin_po = b.o, b.c, p_open
        if same:
            if b.h >= self.hmax:
                self.hmax, self.hmaxt = b.h, b.t
                self.hmax_o, self.hmax_c, self.hmax_po = b.o, b.c, p_open
            if b.l <= self.lmin:
                self.lmin, self.lmint = b.l, b.t
                self.lmin_o, self.lmin_c, self.lmin_po = b.o, b.c, p_open
        if changed:
            self.hmax2, self.lmin2 = self.hmax1, self.lmin1
            self.hmax1, self.lmin1 = p_hmax, p_lmin
            self.hmaxt1, self.lmint1 = p_hmaxt, p_lmint
            self.o2, self.o1 = self.o1, p_o0
            self.c2, self.c1 = self.c1, p_close
            c1, c2, o2 = self.c1, self.c2, self.o2
            h1, h2, l1, l2 = self.hmax1, self.hmax2, self.lmin1, self.lmin2
            bias = 0
            if c1 > h2:
                bias = 1
            if c1 < l2:
                bias = -1
            if h2 > c1 > l2 and h1 > h2 and l1 > l2:
                bias = -1
            if l2 < c1 < h2 and h1 < h2 and l1 < l2:
                bias = 1
            if h1 <= h2 and l1 >= l2:
                bias = 1 if c2 > o2 else -1
            self.bias = bias
        self.prev_close, self.prev_open = b.c, b.o


@dataclass
class Line:
    lvl: float
    dir: int        # +1 бычья (поддержка), −1 медвежья (сопротивление)
    hp: bool
    conf: bool
    x1: int
    born: int       # индекс свечи создания


@dataclass
class Event:
    i: int
    kind: str       # confirm | retest | invalidated
    dir: int
    hp: bool
    lvl: float
    pair: str


@dataclass
class _SsmtState:
    prev_bear0: bool = False
    prev_bull0: bool = False


def _div(a2, a1, a0, b2, b1, b0):
    """Условие дивергенции из f_ssmt (без инверсии — для криптотриады инверсии нет)."""
    x1 = ((a2 >= a1 and b2 <= b1) or (a2 <= a1 and b2 >= b1)) and not (a2 == a1 and b2 == b1)
    x0 = ((a1 >= a0 and b1 <= b0) or (a1 <= a0 and b1 >= b0)) and not (a1 == a0 and b1 == b0)
    return x1, x0


def qcisd_events(main: list[Bar], pairs: dict[str, list[Bar]], interval: str,
                 tz_offset_h: float = -4, day_start_hour: int = 18, max_lines: int = 50) -> list[Event]:
    """Все события QCISD на свечах `main` (BTC). `pairs` — свечи пар в порядке вызова f_ssmt (ETH, затем ADA)."""
    cycle_ms, _ = cycle_for(interval)
    bar_ms = INTERVAL_MS[interval]
    # Пары выравниваем по времени; пропуск — берём прошлую свечу (как request.security).
    aligned: dict[str, list[Bar]] = {}
    for name, bars in pairs.items():
        by_t = {b.t: b for b in bars}
        out, last = [], None
        for b in main:
            last = by_t.get(b.t, last)
            out.append(last if last is not None else b)
        aligned[name] = out

    procs = {"_main": Proc(main[0]), **{n: Proc(aligned[n][0]) for n in aligned}}
    states = {n: _SsmtState() for n in aligned}
    lines: list[Line] = []
    events: list[Event] = []
    prev_ses = None
    first = next(iter(aligned))
    closes, opens = [b.c for b in main], [b.o for b in main]

    for i, b in enumerate(main):
        ses = session_index(b.t, cycle_ms, tz_offset_h, day_start_hour)
        changed = prev_ses is not None and ses != prev_ses
        same = prev_ses is not None and ses == prev_ses
        prev_ses = ses
        m = procs["_main"]
        prev_hmaxt, prev_lmint = m.hmaxt, m.lmint
        if i:
            m.step(b, changed, same)
            for n in aligned:
                procs[n].step(aligned[n][i], changed, same)

        for pname in aligned:
            x = procs[pname]
            st = states[pname]
            # Так в Pine: для 1-й пары HP считается по bias BTC (mbias), для 2-й — по bias самой пары (ybias).
            bias = m.bias if pname == first else x.bias
            _, bear0 = _div(m.hmax2, m.hmax1, m.hmax, x.hmax2, x.hmax1, x.hmax)
            _, bull0 = _div(m.lmin2, m.lmin1, m.lmin, x.lmin2, x.lmin1, x.lmin)
            if not i:
                st.prev_bear0, st.prev_bull0 = bear0, bull0
                continue
            new_bear = bear0 and not st.prev_bear0
            bear_moved = bear0 and m.hmaxt != prev_hmaxt
            new_bull = bull0 and not st.prev_bull0
            bull_moved = bull0 and m.lmint != prev_lmint
            st.prev_bear0, st.prev_bull0 = bear0, bull0

            for d, new, moved in ((-1, new_bear, bear_moved), (1, new_bull, bull_moved)):
                if not (new or moved):
                    continue
                if d < 0:
                    green = m.hmax_c > m.hmax_o
                    lvl = m.hmax_o if green else m.hmax_po
                    pivot_t = m.hmaxt
                    is_hp = bias == -1
                    x1 = pivot_t if green else pivot_t - bar_ms
                    is_conf = b.c < lvl
                else:
                    red = m.lmin_c < m.lmin_o
                    lvl = m.lmin_o if red else m.lmin_po
                    pivot_t = m.lmint
                    is_hp = bias == 1
                    x1 = pivot_t if red else pivot_t - bar_ms
                    is_conf = b.c > lvl
                if lvl is None:
                    continue
                target = next((k for k, ln in enumerate(lines) if ln.dir == d), -1)
                delete_last = skip = False
                if target != -1:
                    if moved:
                        delete_last = True
                    elif lines[target].x1 == pivot_t:
                        if lines[target].hp and not is_hp:
                            skip = True
                        else:
                            delete_last = True
                if not skip and delete_last:
                    lines.pop(target)
                if not skip:
                    lines.insert(0, Line(lvl, d, is_hp, is_conf, x1, i))
                    if new and is_conf:
                        events.append(Event(i, "confirm", d, is_hp, lvl, pname))

            while len(lines) > max_lines:
                lines.pop()

            # Движок сопровождения. Pine v6 пересчитывает границу цикла на каждом шаге, после удаления
            # следующий элемент пропускается — повторяем как есть.
            k = 0
            while k < len(lines):
                ln = lines[k]
                c0, o0 = closes[i], opens[i]
                c1_, o1_ = closes[i - 1], opens[i - 1]
                c2_, o2_ = (closes[i - 2], opens[i - 2]) if i >= 2 else (c1_, o1_)
                delete = False
                if ln.dir == 1:
                    if c0 > ln.lvl and not ln.conf:
                        ln.conf = True
                        events.append(Event(i, "confirm", 1, ln.hp, ln.lvl, pname))
                    if all(c < ln.lvl and o < ln.lvl for c, o in ((c0, o0), (c1_, o1_), (c2_, o2_))):
                        delete = True
                        events.append(Event(i, "invalidated", 1, ln.hp, ln.lvl, pname))
                    if not delete and b.l <= ln.lvl and c0 > ln.lvl:
                        events.append(Event(i, "retest", 1, ln.hp, ln.lvl, pname))
                else:
                    if c0 < ln.lvl and not ln.conf:
                        ln.conf = True
                        events.append(Event(i, "confirm", -1, ln.hp, ln.lvl, pname))
                    if all(c > ln.lvl and o > ln.lvl for c, o in ((c0, o0), (c1_, o1_), (c2_, o2_))):
                        delete = True
                        events.append(Event(i, "invalidated", -1, ln.hp, ln.lvl, pname))
                    if not delete and b.h >= ln.lvl and c0 < ln.lvl:
                        events.append(Event(i, "retest", -1, ln.hp, ln.lvl, pname))
                if delete:
                    lines.pop(k)
                k += 1
    return events
