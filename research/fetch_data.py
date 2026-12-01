#!/usr/bin/env python3
"""Cache settled crypto markets + 1-min candles to disk for strategy research.
15m markets: whole window. Hourly markets: last LOOKBACK_H minutes."""
import json, os, sys, time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import backtest as bt

DAYS = float(sys.argv[1]) if len(sys.argv) > 1 else 21
OUT = sys.argv[2] if len(sys.argv) > 2 else "data"
LOOKBACK_H = 40
os.makedirs(OUT, exist_ok=True)
now = int(time.time())
min_close = now - int(DAYS * 86400)

mfile = os.path.join(OUT, "markets.json")
if os.path.exists(mfile):
    markets = json.load(open(mfile))
else:
    markets = []
    for series, coin, kind in bt.SERIES:
        try:
            ms = bt.fetch_settled_markets(series, min_close, now)
        except Exception as e:
            print("skip", series, e, file=sys.stderr); continue
        k = 0
        for m in ms:
            if m.get("result") not in ("yes", "no"):
                continue
            dur = bt.ts(m["close_time"]) - bt.ts(m["open_time"])
            if kind == "15m" and not (600 <= dur <= 1200): continue
            if kind != "15m" and dur > 4200: continue
            if (bt.num(m, "volume") or 0) <= 0: continue
            markets.append({"ticker": m["ticker"], "series": series, "coin": coin, "kind": kind,
                            "open_ts": bt.ts(m["open_time"]), "close_ts": bt.ts(m["close_time"]),
                            "result": m["result"], "strike": m.get("floor_strike"),
                            "cap": m.get("cap_strike"), "strike_type": m.get("strike_type"),
                            "event": m.get("event_ticker"), "exp_value": m.get("expiration_value"),
                            "volume": bt.num(m, "volume")})
            k += 1
        print(f"{series:12s} {k}", file=sys.stderr)
    json.dump(markets, open(mfile, "w"))

groups = defaultdict(list)
for m in markets:
    groups[(m["close_ts"], m["kind"] == "15m")].append(m)

cdir = os.path.join(OUT, "candles"); os.makedirs(cdir, exist_ok=True)
todo = [(k, v) for k, v in sorted(groups.items())
        if not os.path.exists(os.path.join(cdir, f"{k[0]}_{int(k[1])}.json"))]
print("windows to fetch", len(todo), file=sys.stderr)


def work(item):
    (close, is15), ms = item
    start = (min(m["open_ts"] for m in ms) - 60) if is15 else close - (LOOKBACK_H + 2) * 60
    for attempt in range(3):
        try:
            c = bt.fetch_candles_batch([m["ticker"] for m in ms], start, close)
            json.dump(c, open(os.path.join(cdir, f"{close}_{int(is15)}.json"), "w"))
            return
        except Exception as e:
            time.sleep(3)
    print("failed", close, file=sys.stderr)


bt.get.__defaults__ = (0.0, 6)  # rate limit handled by worker count
done = 0
with ThreadPoolExecutor(6) as ex:
    for _ in ex.map(work, todo):
        done += 1
        if done % 100 == 0:
            print(f"{done}/{len(todo)}", file=sys.stderr)
print("done", file=sys.stderr)
