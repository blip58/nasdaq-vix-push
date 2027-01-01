"""Daily observations. Only data known by the end of session t may enter this module."""
from dataclasses import dataclass
from datetime import date
from math import isfinite
from statistics import fmean


@dataclass(frozen=True)
class Bar:
    day: date
    ndx: float
    vix: float
    spread: float | None = None  # VX month 2 / month 1 - 1; never a spot index ratio


@dataclass(frozen=True)
class Reading:
    day: date
    index: float
    vix: float
    five: float
    relative: float
    drawdown: float
    trend: bool
    signals: frozenset[str]


def stressed(vix, spread):
    return vix > 30 or (spread is not None and spread <= -0.05)


def episode_starts(flags, wait=10):
    """Rising edge only. Suppress repeat entries for the next wait-1 sessions."""
    last = -wait
    prev = False
    for i, flag in enumerate(flags):
        new = bool(flag and not prev and i - last >= wait)
        if new:
            last = i
        prev = flag
        yield new


def observe(bars):
    """Same close-only logic for replay and alerts. No future or intraday prices."""
    if len(bars) < 200:
        raise ValueError("至少需要 200 个共同交易日")
    b = bars[-200:]
    if any(x.day >= y.day for x, y in zip(b, b[1:])):
        raise ValueError("交易日必须严格递增")
    if any(not (isfinite(k) and k > 0) for x in b for k in (x.ndx, x.vix)):
        raise ValueError("价格缺失或无效")
    t = b[-1]
    five = t.ndx / b[-6].ndx - 1
    dd = t.ndx / max(x.ndx for x in b[-20:]) - 1
    relative = t.vix / fmean(x.vix for x in b[-21:-1]) - 1
    trend = t.ndx > fmean(x.ndx for x in b)
    dip = five <= -0.03
    jump = relative >= 0.20
    flags = {
        "vix30": t.vix > 30,
        "dip": dip,
        "jump": jump,
        "panic": dip and jump,
        "dip_quiet": dip and not jump,
        "near": dd >= -0.01,
        "diverge": dd >= -0.01 and t.vix >= 1.1 * b[-6].vix,
        "calm": dd >= -0.01 and t.vix < 15,
        "inverted": t.spread is not None and t.spread < 0,
        "deep": t.spread is not None and t.spread <= -0.05,
    }
    flags["watch"] = stressed(t.vix, t.spread)
    # A rebound has already begun. This can never count as a call of yesterday's low.
    flags["rebound"] = (t.ndx > b[-2].ndx and t.vix < b[-2].vix and
                        any(b[i].ndx <= 0.97*b[i-5].ndx and
                            b[i].vix >= 1.2*fmean(x.vix for x in b[i-20:i])
                            for i in (-2, -3, -4)))
    return Reading(t.day, t.ndx, t.vix, five, relative, dd, trend,
                   frozenset(k for k, v in flags.items() if v))
