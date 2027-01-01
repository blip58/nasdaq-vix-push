"""VIX alerts vs NDX turns and investable QQQ outcomes. No orders or notifications."""
from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd

import study_data
from timing import Bar, observe, episode_starts

RULES = ("vix30","dip","jump","panic","dip_quiet","rebound","near","diverge","calm","inverted","deep","watch")
PERIODS = {"all": (2013,2026), "early": (2013,2019), "crisis": (2020,2022),
           "recent": (2023,2026), "pre": (2001,2012), "long": (2001,2026),
           "ex26": (2023,2025)}
FEE = 0.001


def signals(x):
    bars = [Bar(t.date(), row.ndx, row.vix, row.spread if pd.notna(row.spread) else None)
            for t,row in x.iterrows()]
    ob = [observe(bars[i-199:i+1]) for i in range(199,len(bars))]
    s = pd.DataFrame([{key: key in r.signals for key in RULES} | {"trend":r.trend}
                      for r in ob], index=x.index[199:])
    return s.reindex(x.index, fill_value=False)


def outcomes(x, fee=FEE):
    # Only this evaluation layer sees future data. No labels are passed into observe().
    y = pd.DataFrame(index=x.index)
    for k in (1,3,5,10):
        y[f"n{k}"] = x.ndx.shift(-k) / x.ndx - 1
        y[f"q{k}"] = x.open.shift(-1-k)/x.open.shift(-1)*(1-fee)/(1+fee)-1
    y["adverse5"] = x.low.rolling(5).min().shift(-5)/x.open.shift(-1)-1
    fmax = x.ndx.rolling(10).max().shift(-10)
    fmin = x.ndx.rolling(10).min().shift(-10)
    before = x.ndx.shift(1).rolling(10)
    y["bottom"] = (x.ndx < before.min()) & (x.ndx < fmin) & (fmax >= 1.03*x.ndx)
    y["top"] = (x.ndx > before.max()) & (x.ndx > fmax) & (fmin <= 0.97*x.ndx)
    for key in ("bottom","top"):
        leads = pd.concat([y[key].shift(-d,fill_value=False)*d for d in range(1,6)],axis=1)
        y[key+"_lead"] = leads.max(axis=1)
    y["through"] = x.index.to_series().shift(-15)
    return y


def first_days(mask, wait=10):
    """New episodes only, separated by at least wait trading sessions."""
    return pd.Series(list(episode_starts(mask, wait)),index=mask.index)


def events(x,s,y):
    return {"base":y, **{key:y.loc[first_days(s[key])] for key in RULES}}


def cut(y, period):
    start,end = PERIODS[period]
    return y.loc[(y.index.year>=start) & (y.through.dt.year<=end)]


def describe(y):
    o = {"n":len(y)}
    for k in (1,3,5,10):
        for asset in "nq":
            key = asset+str(k)
            o[key] = y[key].mean()
            o[key+"win"] = (y[key]>0).mean()
    for side in ("bottom","top"):
        lead = y[side+"_lead"]
        o[side+"_hit"] = (lead>0).sum()
        o[side+"_rate"] = (lead>0).mean()
        o[side+"_lead"] = lead[lead>0].median()
    o.update(q5wins=(y.q5>0).sum(), median=y.q5.median(), worst=y.q5.min(),
             worst_day=str(y.q5.idxmin().date()) if len(y) else "",
             adverse=y.adverse5.min(), n5wins=(y.n5>0).sum())
    return o


def event_table(evs):
    rows = []
    for period in PERIODS:
        for key,ev in evs.items():
            if period in ("long","pre") and key in ("inverted","deep","watch"):
                continue
            rows.append(dict(period=period,rule=key,**describe(cut(ev,period))))
    return pd.DataFrame(rows)


def policies(s):
    """Signals at close t produce holdings starting at t+1 open. Long-only, no leverage."""
    def active(k):
        return first_days(s[k]).rolling(5,min_periods=1).max().astype(bool)
    return {
        "hold":pd.Series(True,index=s.index),
        "trend":s.trend, "watch":active("watch"), "trend_watch":s.trend | active("watch"),
        "trend_vix30":s.trend | active("vix30"), "trend_deep":s.trend | active("deep"), "trend_panic":s.trend | active("panic"),
        "trend_dip":s.trend | active("dip"),
        "trend_rebound":s.trend | active("rebound"),
        "hold_avoid_diverge":~active("diverge"),
        "trend_avoid_diverge":s.trend & ~active("diverge"),
        **{k:active(k) for k in ("vix30","dip","panic","rebound","deep")},
    }


def portfolio(x,target,years,fee=FEE,delay=1):
    w = target.shift(delay,fill_value=False).astype(int)
    use = x.index.year
    a = x.loc[(use>=years[0]) & (use<=years[1])]
    w = w.loc[a.index].copy()
    # Each evaluation period begins in cash and is marked flat at its last open.
    w.iloc[-1] = 0
    prev = w.shift(1,fill_value=0)
    buy = (w>prev)
    sell = (w<prev)
    mult = (1 + prev*a.open.pct_change().fillna(0)) * (1-fee*sell) / (1+fee*buy)
    nav = mult.cumprod()
    at_close = nav * (1+w*(a.close/a.open-1))
    mark = pd.Series(np.column_stack([nav, at_close]).reshape(-1))
    dd = mark/mark.cummax().clip(lower=1)-1
    risk = mult.std()*np.sqrt(252)
    metrics = dict(trades=int(buy.sum()), exposure=w.iloc[:-1].mean(), total=nav.iloc[-1]-1,
                   cagr=nav.iloc[-1]**(365.25/(a.index[-1]-a.index[0]).days)-1,
                   mdd=dd.min(),vol=risk,sharpe=(mult.mean()-1)*252/risk if risk else np.nan)
    return metrics,at_close


def study(x,out):
    out.mkdir(exist_ok=True, parents=True)
    s = signals(x)
    y = outcomes(x)
    evs = events(x,s,y)
    stats = event_table(evs)
    stats.to_csv(out/"events.csv", index=False, float_format="%.8f")
    df = x.join(s).join(y)
    df["entry_day"] = x.index.to_series().shift(-1)
    df["exit_day"] = x.index.to_series().shift(-6)
    audit = pd.concat([df.loc[ev.index].assign(rule=k) for k,ev in evs.items() if k!="base"])
    audit = audit.loc[audit.q5.notna()].sort_index()
    audit.loc[audit.through.isna(), ["bottom_lead","top_lead"]] = np.nan
    audit.to_csv(out/"episodes.csv",index_label="signal_day",float_format="%.8f")
    df[x.columns.tolist()+s.columns.tolist()].to_csv(out/"daily.csv",index_label="date")
    rows, equity = [], {}
    for key,target in policies(s).items():
        for label,years in PERIODS.items():
            if label in ("long","pre") and key in ("deep","watch","trend_watch","trend_deep"):
                continue
            for fee,delay in [(FEE,1),(.002,1),(FEE,2)]:
                metrics,nav = portfolio(x,target,years,fee,delay)
                rows.append(dict(period=label,rule=key,fee=fee,delay=delay,**metrics))
                if label=="all" and fee==FEE and delay==1:
                    equity[key] = nav
    pd.DataFrame(rows).to_csv(out/"policies.csv",index=False,float_format="%.8f")
    pd.DataFrame(equity).to_csv(out/"equity.csv",index_label="date")
    print(stats.loc[stats.period=="all",["rule","n","bottom_rate","top_rate","n5win","q5","worst"]].round(4).to_string(index=False))


if __name__ == "__main__":
    ap = ArgumentParser()
    ap.add_argument("folder",type=Path)
    ap.add_argument("out",type=Path)
    args = ap.parse_args()
    study(study_data.load(args.folder),args.out)
