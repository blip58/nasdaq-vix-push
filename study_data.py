"""Acquire the dated public input files, validate the front two contracts, build a digest."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import time
import argparse

import pandas as pd
import requests
from close_signal import VIX_URL, VX_ROOT, YAHOO, expiry

END = "2026-12-31"
HISTORY = "?period1=912556800&period2=1798761600&interval=1d&events=div%2Csplits&includeAdjustedClose=true"


def expiries():
    for year in range(2013, 2028):
        for month in range(1, 13):
            if (year, month) > (2027, 2):
                return
            yield expiry(year, month)


def sources():
    files = {"VIX.csv": VIX_URL, "QQQ.json": YAHOO + "QQQ" + HISTORY,
             "index_NDX.json": YAHOO + "%5ENDX" + HISTORY}
    for d in expiries():
        name = f"VX_{d}.csv"
        files["contracts/" + name] = VX_ROOT + name
    return files


def download(folder):
    def get(item):
        name, url = item
        f = folder/name
        if f.is_file():
            return
        f.parent.mkdir(exist_ok=True, parents=True)
        for i in range(3):
            try:
                r = requests.get(url, timeout=35, headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                if name.endswith(".json"):
                    r.json()["chart"]["result"][0]["timestamp"]
                elif not r.content.startswith((b"Trade Date,Futures,", b"DATE,OPEN,")):
                    raise ValueError(f"Unexpected response for {name}")
                f.write_bytes(r.content)
                return
            except (requests.RequestException, ValueError, KeyError, IndexError):
                if i == 2:
                    raise
                time.sleep(2 ** i)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(get, sources().items()))


def load(folder, field="Close"):
    def chart(name):
        r = json.loads((folder/name).read_bytes())["chart"]["result"][0]
        dt = pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert("America/New_York")
        x = pd.DataFrame(r["indicators"]["quote"][0], index=dt.tz_localize(None).normalize())
        x["adj"] = r["indicators"]["adjclose"][0]["adjclose"]
        if not x.index.is_unique or not x.index.is_monotonic_increasing:
            raise ValueError("ETF or index dates are unordered or repeated")
        return x.loc["2000":END]
    q = chart("QQQ.json")
    ix = chart("index_NDX.json")
    v = pd.read_csv(folder/"VIX.csv", index_col="DATE", parse_dates=True)
    if not ix.index.equals(q.index) or not v.index.is_unique or str(q.index[-1].date()) != END:
        raise ValueError("Unexpected equity calendar or cutoff")
    # A common adjustment factor preserves each bar's intraday price ratios.
    x = q[["open","high","low","close"]].mul(q.adj / q.close, axis=0)
    x["ndx"] = ix.close
    x["vix"] = v.CLOSE
    if x.isna().any().any() or (x <= 0).any().any():
        raise ValueError("Incomplete daily history")
    curves = {}
    for d in expiries():
        b = pd.read_csv(folder/"contracts"/f"VX_{d}.csv", index_col="Trade Date", parse_dates=True)
        if not b.index.is_unique or (b.index > pd.Timestamp(d)).any():
            raise ValueError(f"Invalid VX data for {d}")
        # Contract rolls on expiration morning. The expiring final settlement is not M1.
        curves[pd.Timestamp(d)] = b[field]
    vx = pd.DataFrame(curves)
    pairs = []
    for t in x.loc["2013":].index:
        m1, m2 = vx.columns[vx.columns > t][:2]
        a, b = vx.at[t,m1], vx.at[t,m2]
        if not (a > 0 and b > 0):
            if field == "Settle" and t.year == 2013:
                continue
            raise ValueError(f"Incomplete front pair {t} {m1} {m2}")
        pairs.append((t,m1,m2,a,b,b/a-1))
    return x.join(pd.DataFrame(pairs, columns=["date","expiry1","expiry2","vx1","vx2","spread"]).set_index("date"))


def manifest(folder, path):
    rows = {k: {"url": u, "sha256": hashlib.sha256((folder/k).read_bytes()).hexdigest()}
            for k,u in sources().items()}
    path.write_text(json.dumps(rows, indent=2), encoding="utf8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    args = ap.parse_args()
    download(args.folder)
    print(load(args.folder).tail())
    manifest(args.folder, args.folder/"manifest.json")
