"""Robustness, horizon-specific scoring and replay checks; writes no secrets or orders."""
from argparse import ArgumentParser
from pathlib import Path
import numpy as np
import pandas as pd

import study_data
from close_signal import decide
from study import FEE, PERIODS, signals, policies, outcomes, events, first_days, portfolio, cut
from timing import Bar


def check_replay(x, s):
    bars = [Bar(t.date(),r.ndx,r.vix,r.spread) for t,r in x.loc["2013":].iterrows()]
    sig = first_days(s.watch)
    hold = policies(s)["trend_watch"]
    for i in range(199,len(bars)):
        day = bars[i].day
        _,mode,remaining = decide(bars[i-199:i+1])
        idx = pd.Timestamp(day)
        if (mode!="cash")!=bool(hold.at[idx]) or (remaining==5)!=bool(sig.at[idx]):
            raise ValueError(f"Alert replay mismatch on {day}")
    return len(bars)-199


def forward(x, evs):
    rows = []
    days = x.index.to_series()
    for p,(first,last) in PERIODS.items():
        for rule, ev in evs.items():
            if first < 2013 and rule in ("watch","deep","inverted"):
                continue
            for k in (1,3,5,10):
                ok = (days.dt.year>=first) & (days.shift(-1-k).dt.year<=last)
                z = ev.loc[ok.reindex(ev.index)]
                nq, qq = z["n"+str(k)], z["q"+str(k)]
                rows.append(dict(period=p,rule=rule,k=k,n=len(z),up=(nq>0).sum(),
                                 up_rate=(nq>0).mean(),ndx=nq.mean(),
                                 wins=(qq>0).sum(),win_rate=(qq>0).mean(),
                                 mean=qq.mean(),median=qq.median(),worst=qq.min(),
                                 worst_date=str(qq.idxmin().date()) if len(z) else ""))
    return pd.DataFrame(rows)


def resilience(x,s,out,out_data):
    rows = []
    for level in (28,30,32):
        for threshold in (0.04,0.05,0.06):
            for wait in (5,10,15):
                hits = first_days((x.vix>level) | (x.spread<=-threshold),wait)
                target = s.trend | hits.rolling(5,min_periods=1).max().astype(bool)
                stats,_ = portfolio(x,target,PERIODS["all"])
                mask = hits & (x.index.year>=2013)
                net = (x.open.shift(-6)/x.open.shift(-1)*(1-FEE)/(1+FEE)-1)[mask].dropna()
                rows.append(dict(level=level,discount=threshold,wait=wait,
                                 alerts=len(net),q5=net.mean(),q5_win=(net>0).mean(),**stats))
    pd.DataFrame(rows).to_csv(out/"settings.csv", index=False)
    alt = study_data.load(out_data,field="Settle")
    alt_sig = signals(alt)
    stress = []
    for label,st in (("close",s),("settle",alt_sig)):
        for rule in ("hold","trend","trend_watch"):
            target = policies(st)[rule]
            metrics,_=portfolio(x,target,(2014,2026))
            stress.append(dict(field=label,rule=rule,**metrics))
    pd.DataFrame(stress).to_csv(out/"settlement.csv",index=False)


def uncertainty(x,evs,out):
    # Resample whole calendar years together, preserving within-year dependence.
    # These are descriptive intervals, not corrections for strategy selection.
    y = x.index.to_series()
    ok = (y.dt.year >= 2013) & y.shift(-6).notna()
    years = np.arange(2013,2027)
    rng = np.random.default_rng(45173)
    idx = rng.integers(len(years),size=(10000,len(years)))
    def grouped(data):
        g = data.groupby(data.index.year).agg(["count","sum"]).reindex(years,fill_value=0)
        return g.to_numpy()[idx].sum(axis=1)
    def rates(data):
        a,b = grouped(data).T
        return np.divide(b,a,out=np.full_like(b,np.nan,dtype=float),where=a>0)
    results = []
    for key in ("base","vix30","deep","watch","dip"):
        z = evs[key].loc[ok.reindex(evs[key].index)]
        n = rates((z.n5>0).astype(float))
        q = rates(z.q5)
        if key=="base":
            base_n=n
            base_q=q
        for metric,v in [("up_rate",n),("mean",q),("extra_up",n-base_n),("extra_net",q-base_q)]:
            lo,hi=np.nanquantile(v,[.025,.975])
            results.append(dict(rule=key,metric=metric,low=lo,high=hi))
    pd.DataFrame(results).to_csv(out/"intervals.csv",index=False)


def evaluate(folder,out):
    out.mkdir(exist_ok=True,parents=True)
    x = study_data.load(folder)
    s = signals(x)
    y = outcomes(x)
    evs = events(x,s,y)
    count = check_replay(x,s)
    print("identical replay days",count)
    forward(x,evs).to_csv(out/"forward.csv",index=False)
    uncertainty(x,evs,out)
    resilience(x,s,out,folder)
    # Separate the extra or earlier observations from identical dates. They are
    # not necessarily independent from a spot alert occurring a few days later.
    a = evs["watch"].loc["2013":].dropna(subset=["q5"])
    audit = x.loc[a.index].join(s[["trend"]]).join(a)
    audit["same_day_vix30"] = audit.index.isin(evs["vix30"].index)
    audit["entry"] = x.index.to_series().shift(-1)
    audit["exit"] = x.index.to_series().shift(-6)
    audit["q5_delayed"] = x.open.shift(-7)/x.open.shift(-2)*(1-FEE)/(1+FEE)-1
    audit["q5_double_cost"] = x.open.shift(-6)/x.open.shift(-1)*(1-2*FEE)/(1+2*FEE)-1
    audit.loc[audit.through.isna(), ["bottom_lead","top_lead"]] = np.nan
    audit.to_csv(out/"watch.csv",index_label="signal")
    # An actual turning point must have all five possible early warning days observable.
    targets = []
    valid = cut(y,"all")
    for side in ("bottom","top"):
        eligible = y.index[(y.index > valid.index[4]) & (y.index<=x.index[-11]) & y[side]]
        for k in ("watch","vix30","deep","dip","diverge","calm"):
            z = cut(evs[k],"all")
            leads = z[side+"_lead"].astype(int)
            hits = x.index[x.index.get_indexer(z.index)+leads.to_numpy()]
            caught = len(set(hits[leads>0]) & set(eligible))
            targets.append(dict(side=side,rule=k,n=len(z),hit=(leads>0).sum(),
                                lead=leads[leads>0].median(),possible=len(eligible),caught=caught))
    pd.DataFrame(targets).to_csv(out/"turns.csv",index=False)


if __name__=="__main__":
    ap=ArgumentParser()
    ap.add_argument("folder",type=Path)
    ap.add_argument("out",type=Path)
    args=ap.parse_args()
    evaluate(args.folder,args.out)
