#!/usr/bin/env python3
"""Strategy variation grid for Kalshi crypto 15m + hourly markets.

Rule families (weather-rulebook analogs):
  LATE_FAV  - buy favorite at ask in a price band, N min before close (weather v2 98-99c NO)
  STABLE    - LATE_FAV + favorite held >= S for the previous J minutes (lead locked in)
  CALM      - LATE_FAV + low price chop in the last 2 minutes (no whipsaw)
  MOMO      - LATE_FAV + favorite's price rose >= D over the previous J minutes
  MAKER     - post at favorite's bid N min before close; filled only if a later trade prints through
  DIP       - side that was >= A earlier dips by >= D, buy it (sports-dip analog)
  FADE_UP   - buy the underdog when it's cheap? -> banned (R2), not tested
Each with session filter: all / us (13-22 UTC) / off-hours.
Train = all but last TEST_DAYS days; test = last TEST_DAYS days.
"""
import json, math, os, sys, glob, itertools
from collections import defaultdict
import numpy as np
import pandas as pd

DATA = sys.argv[1] if len(sys.argv) > 1 else "data"
TEST_DAYS = 7
CONTRACTS = 10
TAKER, MAKER = 0.07, 0.0175


def fee(p, rate):
    return math.ceil(rate * CONTRACTS * p * (1 - p) * 100 - 1e-9) / 100 / CONTRACTS


def f(d, k):
    if not d: return None
    v = d.get(k + "_dollars")
    if v is None:
        v = d.get(k)
        return None if v is None else v / 100
    return float(v)


# ------------------------------------------------------------------ load
markets = json.load(open(os.path.join(DATA, "markets.json")))
mk = {m["ticker"]: m for m in markets}
series = {}   # ticker -> dict minute_before_close -> (bid_c, ask_c, bid_hi, bid_lo, last_hi, last_lo)
for fn in glob.glob(os.path.join(DATA, "candles", "*.json")):
    for t, cs in json.load(open(fn)).items():
        m = mk.get(t)
        if not m: continue
        s = {}
        for c in cs:
            mb = (m["close_ts"] - c["end_period_ts"]) // 60
            b, a = f(c.get("yes_bid"), "close"), f(c.get("yes_ask"), "close")
            if b is None or a is None: continue
            s[mb] = (b, a, f(c["yes_bid"], "high"), f(c["yes_bid"], "low"),
                     f(c.get("price"), "high"), f(c.get("price"), "low"))
        # forward-fill missing minutes (no candle = no change)
        if s:
            mx = max(s); last = None
            for mb in range(mx, -1, -1):
                if mb in s: last = s[mb]
                elif last: s[mb] = (last[0], last[1], last[0], last[0], None, None)
        series[t] = s
print("markets with candles:", len(series), file=sys.stderr)

t_end = max(m["close_ts"] for m in markets)
split = t_end - TEST_DAYS * 86400


def fav_at(s, mb):
    """returns (side, fav_bid, fav_ask) at minute-before-close mb"""
    x = s.get(mb)
    if not x: return None
    b, a = x[0], x[1]
    if a <= 0 or b >= 1 or a < b: return None
    if (a + b) / 2 >= 0.5: return ("yes", b, a)
    return ("no", 1 - a, 1 - b)


def side_bid(s, mb, side):
    x = s.get(mb)
    if not x: return None
    return x[0] if side == "yes" else 1 - x[1]


# ------------------------------------------------------------------ rules
def r_late(s, k, lo, hi, **_):
    fv = fav_at(s, k)
    if fv and lo <= fv[2] < hi: return fv[0], fv[2], TAKER


def r_stable(s, k, lo, hi, J, S, **_):
    t = r_late(s, k, lo, hi)
    if not t: return
    for j in range(1, J + 1):
        b = side_bid(s, k + j, t[0])
        if b is None or b < S: return
    return t


def r_calm(s, k, lo, hi, R, **_):
    t = r_late(s, k, lo, hi)
    if not t: return
    for j in (0, 1):
        x = s.get(k + j)
        if not x or x[2] is None or x[3] is None or x[2] - x[3] > R: return
    return t


def r_momo(s, k, lo, hi, J, D, **_):
    t = r_late(s, k, lo, hi)
    if not t: return
    b0 = side_bid(s, k + J, t[0])
    if b0 is None or side_bid(s, k, t[0]) - b0 < D: return
    return t


def r_maker(s, k, lo, hi, **_):
    fv = fav_at(s, k)
    if not fv or not (lo <= fv[1] < hi): return
    side, bid = fv[0], fv[1]
    for j in range(k - 1, -1, -1):          # later minutes
        x = s.get(j)
        if not x or x[4] is None: continue
        if side == "yes" and x[5] is not None and x[5] < bid - 1e-9: return side, bid, MAKER
        if side == "no" and x[4] > 1 - bid + 1e-9: return side, bid, MAKER
    return None


def r_dip(s, k, A, D, W, **_):
    # side that was >= A at some point in minutes k+1..k+W, now its ask <= A-D
    for side in ("yes", "no"):
        peak = max((side_bid(s, k + j, side) or 0) for j in range(1, W + 1))
        if peak < A: continue
        x = s.get(k)
        if not x: return
        ask = x[1] if side == "yes" else 1 - x[0]
        if 0.05 < ask <= A - D: return side, ask, TAKER
    return None


GRID_15 = []
bands = [(0.85, 0.93), (0.90, 0.95), (0.93, 0.97), (0.95, 0.97), (0.95, 0.98), (0.97, 0.98),
         (0.97, 0.99), (0.98, 0.99), (0.97, 0.995), (0.99, 0.995)]
for k in (1, 2, 3, 4, 5, 7, 10):
    for lo, hi in bands:
        p = dict(k=k, lo=lo, hi=hi)
        GRID_15.append(("LATE_FAV", r_late, p))
        for J, S in ((2, 0.80), (3, 0.80), (3, 0.90), (5, 0.70), (5, 0.85)):
            GRID_15.append(("STABLE", r_stable, {**p, "J": J, "S": S}))
        for R in (0.02, 0.05, 0.10):
            GRID_15.append(("CALM", r_calm, {**p, "R": R}))
        for J, D in ((2, 0.05), (3, 0.10)):
            GRID_15.append(("MOMO", r_momo, {**p, "J": J, "D": D}))
        GRID_15.append(("MAKER", r_maker, p))
for k in (1, 2, 3, 5):
    for A, D, W in ((0.85, 0.15, 5), (0.90, 0.20, 5), (0.80, 0.20, 8), (0.90, 0.30, 8)):
        GRID_15.append(("DIP", r_dip, dict(k=k, A=A, D=D, W=W)))

GRID_H = []
for k in (1, 3, 5, 10, 15, 20, 30):
    for lo, hi in bands:
        p = dict(k=k, lo=lo, hi=hi)
        GRID_H.append(("LATE_FAV", r_late, p))
        for J, S in ((3, 0.80), (5, 0.85), (5, 0.70)):
            GRID_H.append(("STABLE", r_stable, {**p, "J": J, "S": S}))
        for R in (0.02, 0.05):
            GRID_H.append(("CALM", r_calm, {**p, "R": R}))
        GRID_H.append(("MAKER", r_maker, p))

SESSIONS = {"all": lambda h: True, "us": lambda h: 13 <= h < 22, "off": lambda h: not (13 <= h < 22)}

# ------------------------------------------------------------------ run
def run_grid():
  global res
  by_kind = defaultdict(list)
  for m in markets:
      if m["ticker"] in series: by_kind[m["kind"]].append(m)

  rows = []
  for kind, grid in (("15m", GRID_15), ("1h_dir", GRID_H), ("1h_range", GRID_H)):
      ms = by_kind[kind]
      print(kind, len(ms), "markets,", len(grid), "rules", file=sys.stderr)
      for fam, fn, p in grid:
          trades = []
          for m in ms:
              t = fn(series[m["ticker"]], **p)
              if t:
                  side, px, rate = t
                  won = side == m["result"]
                  pnl = (1 - px if won else -px) - fee(px, rate)
                  trades.append((m["coin"], m.get("event") or m["ticker"], m["close_ts"], px, won, pnl))
          if not trades: continue
          df = pd.DataFrame(trades, columns=["coin", "event", "ts", "px", "won", "pnl"])
          if kind != "15m":   # G1: one bet per coin per hour -> keep lowest-priced qualifier
              df = df.sort_values("px").groupby("event", as_index=False).first()
          df["hour"] = (df.ts // 3600) % 24
          df["test"] = df.ts > split
          for sess, sf in SESSIONS.items():
              d0 = df[df.hour.map(sf)]
              for coin, d in list(d0.groupby("coin")) + [("ALL", d0)]:
                  tr, te = d[~d.test], d[d.test]
                  if len(tr) < 30: continue
                  sd = tr.pnl.std() or 1e-9
                  rows.append(dict(kind=kind, family=fam, params=json.dumps(p), session=sess, coin=coin,
                                   n_tr=len(tr), loss_tr=int((~tr.won).sum()), pnl_tr=tr.pnl.sum() * CONTRACTS,
                                   edge_tr=tr.pnl.mean() * 100, t_tr=tr.pnl.mean() / sd * math.sqrt(len(tr)),
                                   avgpx=tr.px.mean(),
                                   n_te=len(te), loss_te=int((~te.won).sum()), pnl_te=te.pnl.sum() * CONTRACTS,
                                   edge_te=te.pnl.mean() * 100 if len(te) else np.nan,
                                   per_day_te=te.pnl.sum() * CONTRACTS / TEST_DAYS))
  res = pd.DataFrame(rows)
  res.to_csv(os.path.join(DATA, "grid_results.csv"), index=False)
  print("configs tested:", len(res))


def trades_for(kind, fn, p):
    rows=[]
    for m in by_kind[kind]:
        t=fn(series[m['ticker']], **p)
        if t:
            side,px,rate=t; won=side==m['result']
            rows.append((m['coin'], m.get('event') or m['ticker'], m['close_ts'], px, won, (1-px if won else -px)-fee(px,rate)))
    df=pd.DataFrame(rows,columns=['coin','event','ts','px','won','pnl'])
    if kind!='15m' and len(df): df=df.sort_values('px').groupby('event',as_index=False).first()
    if len(df): df['hour']=(df.ts//3600)%24
    return df

by_kind = defaultdict(list)
for m in markets:
    if m['ticker'] in series: by_kind[m['kind']].append(m)

if __name__=='__main__':
    run_grid()
