"""纽交所交易日历：只用标准库（tools/should_run.py 在装依赖之前就要用它）。

用来回答一个问题：现在这个时刻，管线的数据"应该"更新到哪一个交易日。
以前只拿结果自己的数据日（asof）和自己比：2026-12-16 美东 06:47 的补跑，Yahoo 的标普日线停在 12-14，
程序就把数据日定成 12-14，再和 12-14 比，判为"完整"，当天早上没有再重试。

休市日按 NYSE 的固定规则推算，2026–2028 年逐日核对过官网的日历
（https://www.nyse.com/markets/hours-calendars）。临时休市（例如国葬日）推算不出来：那天会被当成交易日，
结果标"不完整"、多重试几次，不会写错数据。
"""
from __future__ import annotations

import datetime as dt

CLOSE_CUTOFF = dt.time(16, 30)      # 美东 16:30 之后，当天的日线才算收盘数据


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """某月第 n 个星期几（周一为 0）；n 为 -1 时取最后一个。"""
    if n > 0:
        d = dt.date(year, month, 1)
        return d + dt.timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
    d = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year: int) -> dt.date:
    """复活节（格里历，Meeus 算法）；耶稣受难日是它前面的周五。"""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return dt.date(year, month, day + 1)


def _observed(d: dt.date) -> dt.date:
    """固定日期的假日：落在周六，前一个周五休市；落在周日，后一个周一休市。"""
    return d + dt.timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))


def holidays(year: int) -> set[dt.date]:
    """这一年的全天休市日（2022 年起的规则，含六月节）。"""
    out = {
        _nth_weekday(year, 1, 0, 3),                    # 马丁·路德·金日
        _nth_weekday(year, 2, 0, 3),                    # 华盛顿诞辰
        _easter(year) - dt.timedelta(days=2),           # 耶稣受难日
        _nth_weekday(year, 5, 0, -1),                   # 阵亡将士纪念日
        _observed(dt.date(year, 6, 19)),                # 六月节
        _observed(dt.date(year, 7, 4)),                 # 独立日
        _nth_weekday(year, 9, 0, 1),                    # 劳动节
        _nth_weekday(year, 11, 3, 4),                   # 感恩节
        _observed(dt.date(year, 12, 25)),               # 圣诞节
    }
    new_year = dt.date(year, 1, 1)
    if new_year.weekday() != 5:                         # 元旦落在周六时不补休（例如 2028 年）
        out.add(_observed(new_year))
    return out


def is_session(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def previous_session(d: dt.date) -> dt.date:
    """d 之前（不含 d）最近的交易日。"""
    d -= dt.timedelta(days=1)
    while not is_session(d):
        d -= dt.timedelta(days=1)
    return d


def last_closed_session(now_et: dt.datetime) -> dt.date:
    """按美东时间，最近一个已经收盘的交易日；当天 16:30 之前不算当天。"""
    d = now_et.date()
    return d if is_session(d) and now_et.time() >= CLOSE_CUTOFF else previous_session(d)
