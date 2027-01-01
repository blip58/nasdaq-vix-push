"""Completed US sessions only. Standalone preview or opt-in alert, never sends orders."""
import csv
import io
import math
from datetime import date, datetime, timedelta, timezone

import requests
from timing import Bar, episode_starts, observe, stressed

VIX_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
VX_ROOT = "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
HISTORY = "?range=2y&interval=1d"
BJ = timezone(timedelta(hours=8))


def expiry(year, month):
    """Standard M1/M2 only. Holiday exceptions for the range of this study and alerts."""
    if not 2013 <= year <= 2030:
        raise ValueError("需要更新 CFE 月度到期日表")
    f = date(year + (month == 12), month % 12 + 1, 15)
    f += timedelta(days=(4 - f.weekday()) % 7)
    d = f - timedelta(days=30)
    good_fridays = {"2014-04-18", "2019-04-19", "2022-04-15", "2025-04-18", "2028-04-14",
                    "2030-04-19"}
    holiday = (str(f) in good_fridays or
               (f.year >= 2022 and f.month == 6 and f.day in (18,19)) or
               (d.year >= 2022 and d.month == 6 and d.day == 19))
    return d - timedelta(days=int(holiday))


def contracts(day):
    i = day.year*12 + day.month-1 + (day >= expiry(day.year, day.month))
    return [expiry(m//12, m%12+1) for m in (i, i+1)]


def positive(value):
    v = float(value)
    if not math.isfinite(v) or v <= 0:
        raise ValueError("价格无效")
    return v


def parse_history(raw, field):
    out = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        day = (date.fromisoformat(row["Trade Date"]) if field == "Close"
               else datetime.strptime(row["DATE"], "%m/%d/%Y").date())
        if day in out:
            raise ValueError("日期重复")
        out[day] = row[field]
    return out


def completed_day(now):
    # 07:00 Beijing is later than the US close throughout both DST regimes.
    bj = now.astimezone(BJ)
    return bj.date() - timedelta(days=1 if bj.hour >= 7 else 2)


def read_bars(max_day):
    with requests.Session() as session:
        session.headers["User-Agent"] = "Mozilla/5.0"

        def get(url):
            r = session.get(url, timeout=(5,12))
            r.raise_for_status()
            return r

        data = get(YAHOO+"%5ENDX"+HISTORY).json()["chart"]["result"][0]
        if data["meta"]["symbol"] != "^NDX":
            raise ValueError("纳指代码不符")
        prices = {}
        for ts, value in zip(data["timestamp"], data["indicators"]["quote"][0]["close"], strict=True):
            d = datetime.fromtimestamp(ts, timezone.utc).date()
            if d <= max_day:
                if d in prices or d.weekday() >= 5:
                    raise ValueError("纳指日线日期错误")
                prices[d] = positive(value)
        days = sorted(prices)[-200:]
        if len(days) < 200 or (max_day-days[-1]).days > 4:
            raise ValueError("纳指数据不完整或过期")
        vix = parse_history(get(VIX_URL).content,"CLOSE")
        recent = days[-45:]
        monthly = {exp:parse_history(get(f"{VX_ROOT}VX_{exp}.csv").content, "Close")
                   for exp in sorted({m for t in recent for m in contracts(t)})}
        bars = []
        for day in days:
            spread = None
            if day >= recent[0]:
                f1,f2 = [positive(monthly[m][day]) for m in contracts(day)]
                spread = f2/f1-1
            bars.append(Bar(day,prices[day],positive(vix[day]),spread))
        return bars


def decide(bars):
    r = observe(bars)
    recent = bars[-45:]
    if any(b.spread is None or not math.isfinite(b.spread) or b.spread <= -1 for b in recent):
        raise ValueError("缺少期货月合约")
    flags = [stressed(b.vix, b.spread) for b in recent]
    # A sufficiently long quiet interval erases any cooldown predating this window.
    rising = [now and not prior for prior, now in zip(flags, flags[1:])]
    if not any(not any(rising[i:i+10]) for i in range(len(rising)-14)):
        raise ValueError("无法确认上一轮信号，等待完整冷却期")
    starts = list(episode_starts(flags))
    remaining = max((k+1 for k,v in enumerate(starts[-5:]) if v), default=0)
    mode = "trend" if r.trend else ("bounce" if remaining else "cash")
    return r,mode,remaining


def describe(bars):
    r,mode,left = decide(bars)
    names = {"trend":"趋势持有", "bounce":"短期反弹观察", "cash":"等待"}
    title = f"纳指做多观察 | {names[mode]}" + (" · 新提醒" if left == 5 else "")
    lines = [f"美股 {r.day} 收盘 · 下一交易日参考", f"纳指100 {r.index:,.2f}，VIX {r.vix:.2f}"]
    if mode == "trend":
        lines.append("指数在 200 日均线上方，模型保持做多。")
    elif mode == "bounce":
        lines.append("指数仍在长期均线下方，模型仅观察短期反弹。")
    else:
        lines.append("指数未站上 200 日均线，也没有有效反弹信号。模型等待。")
    if left:
        lines.append(f"反弹观察期还剩 {left} 个交易日。已持有时不重复加仓。")
    lines.append("仅做多或现金，不预测精确底部，不自动交易。")
    return title,"\n\n".join(lines)


def preview():
    bars = read_bars(completed_day(datetime.now(BJ)))
    print(*describe(bars),sep="\n")


if __name__ == "__main__":
    preview()
