#!/usr/bin/env python3
"""
Kalshi crypto "late favorite" backtest.

Same idea as the weather 98-99c NO strategy, applied to crypto:
near the end of a 15-minute or hourly crypto market, buy whichever side
is the heavy favorite (priced 97-99c) and hold to settlement.

For every settled market in the lookback window it pulls 1-minute
candlesticks for the last few minutes, checks the favorite's ask price
at each entry point (e.g. 1, 2, 3 minutes before close), and records
whether that side won. Then it reports win rate vs. the break-even win
rate, and profit after fees, per market type / entry time / price band / coin.

Standard library only. Public Kalshi endpoints, no API key needed.

Usage:
  python3 backtest.py                       # 7 days, all coins, 15M + hourly
  python3 backtest.py --days 14 --kinds 15m
  python3 backtest.py --coins BTC,ETH,SOL --contracts 50
"""
import argparse
import csv
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

BASE = "https://api.elections.kalshi.com/trade-api/v2"

# (series_ticker, coin, kind)
# kind: "15m" = 15-minute up/down, "1h_dir" = hourly above/below strikes,
#       "1h_range" = hourly price brackets
SERIES = [
    # 15-minute up/down (YES = price at close >= price at open)
    ("KXBTC15M", "BTC", "15m"), ("KXETH15M", "ETH", "15m"),
    ("KXSOL15M", "SOL", "15m"), ("KXXRP15M", "XRP", "15m"),
    ("KXDOGE15M", "DOGE", "15m"), ("KXHYPE15M", "HYPE", "15m"),
    ("KXBNB15M", "BNB", "15m"), ("KXADA15M", "ADA", "15m"),
    ("KXTON15M", "TON", "15m"), ("KXZEC15M", "ZEC", "15m"),
    ("KXBCH15M", "BCH", "15m"), ("KXNEAR15M", "NEAR", "15m"),
    # Hourly above/below (many strikes per hour)
    ("KXBTCD", "BTC", "1h_dir"), ("KXETHD", "ETH", "1h_dir"),
    ("KXSOLD", "SOL", "1h_dir"), ("KXXRPD", "XRP", "1h_dir"),
    ("KXDOGED", "DOGE", "1h_dir"), ("KXHYPED", "HYPE", "1h_dir"),
    ("KXBNBD", "BNB", "1h_dir"), ("KXNEARD", "NEAR", "1h_dir"),
    ("KXTOND", "TON", "1h_dir"), ("KXZECD", "ZEC", "1h_dir"),
    ("KXNEARH", "NEAR", "1h_dir"), ("KXTONH", "TON", "1h_dir"),
    ("KXZECH", "ZEC", "1h_dir"),
    # Hourly ranges (brackets, exactly one wins)
    ("KXBTC", "BTC", "1h_range"), ("KXETH", "ETH", "1h_range"),
    ("KXSOL", "SOL", "1h_range"), ("KXSOLE", "SOL", "1h_range"),
    ("KXXRP", "XRP", "1h_range"), ("KXRIPPLE", "XRP", "1h_range"),
    ("KXDOGE", "DOGE", "1h_range"), ("KXHYPE", "HYPE", "1h_range"),
    ("KXBNB", "BNB", "1h_range"), ("KXTON", "TON", "1h_range"),
    ("KXNEAR", "NEAR", "1h_range"), ("KXZEC", "ZEC", "1h_range"),
]

# Entry points to test, in minutes before close
OFFSETS = {"15m": [1, 2, 3, 5], "1h_dir": [1, 3, 5, 10], "1h_range": [1, 3, 5, 10]}
# Price bands for the favorite's ask (what you pay)
BANDS = [(0.95, 0.97), (0.97, 0.98), (0.98, 0.99), (0.99, 0.995), (0.995, 1.0)]
RECORD_MIN_PRICE = 0.90


# ---------------------------------------------------------------- HTTP
_last_call = [0.0]


def get(path, params=None, min_gap=0.07, tries=6):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(tries):
        wait = min_gap - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "late-fav-backtest/1.0",
                                                       "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("giving up on " + url)


def num(d, key):
    """Read a price/size field in either the new *_dollars / *_fp string form or old cents int."""
    if d is None:
        return None
    for k in (key + "_dollars", key + "_fp"):
        if d.get(k) not in (None, ""):
            return float(d[k])
    if d.get(key) is not None:
        v = d[key]
        return float(v) / 100.0 if key not in ("volume", "open_interest") else float(v)
    return None


def ts(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


# ---------------------------------------------------------------- data
def fetch_settled_markets(series, min_close, max_close):
    out, cursor = [], None
    try:
        while True:
            p = {"series_ticker": series, "status": "settled", "limit": 1000,
                 "min_close_ts": min_close, "max_close_ts": max_close}
            if cursor:
                p["cursor"] = cursor
            data = get("/markets", p)
            out += data.get("markets", [])
            cursor = data.get("cursor")
            if not cursor or not data.get("markets"):
                break
        return out
    except urllib.error.HTTPError:
        pass
    # fallback: events endpoint with nested markets
    out, cursor = [], None
    while True:
        p = {"series_ticker": series, "status": "settled", "limit": 200,
             "with_nested_markets": "true", "min_close_ts": min_close}
        if cursor:
            p["cursor"] = cursor
        data = get("/events", p)
        for ev in data.get("events", []):
            for m in ev.get("markets", []) or []:
                if min_close <= ts(m["close_time"]) <= max_close:
                    out.append(m)
        cursor = data.get("cursor")
        if not cursor or not data.get("events"):
            break
    return out


def fetch_candles_batch(tickers, start, end):
    """Batch 1-minute candles. Returns {ticker: [candles]}."""
    res = {}
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        data = get("/markets/candlesticks", {"market_tickers": ",".join(chunk),
                                              "start_ts": start, "end_ts": end,
                                              "period_interval": 1})
        for m in data.get("markets", []):
            res[m.get("market_ticker") or m.get("ticker")] = m.get("candlesticks", [])
    return res


# ---------------------------------------------------------------- sim
def taker_fee_per_contract(price, contracts, rate):
    fee = math.ceil(rate * contracts * price * (1 - price) * 100 - 1e-9) / 100.0
    return fee / contracts


def observe(market, candles, offsets):
    """For each offset (min before close), find favorite side + its ask."""
    close = ts(market["close_time"])
    by_end = sorted((c["end_period_ts"], c) for c in candles)
    rows = []
    for k in offsets:
        target = close - k * 60
        snap = None
        for end_ts, c in by_end:           # latest candle ending at/before target
            if end_ts <= target:
                snap = (end_ts, c)
        if not snap or target - snap[0] > 120:
            continue
        c = snap[1]
        bid = num(c.get("yes_bid"), "close")
        ask = num(c.get("yes_ask"), "close")
        if bid is None or ask is None or ask <= 0 or bid >= 1:
            continue
        mid = (bid + ask) / 2
        side = "yes" if mid >= 0.5 else "no"
        fav_ask = ask if side == "yes" else 1 - bid
        if fav_ask >= 1.0 or fav_ask < RECORD_MIN_PRICE:
            continue
        vol = num(c, "volume") or 0.0
        rows.append({"offset_min": k, "side": side, "price": round(fav_ask, 4),
                     "won": int(side == market["result"]), "candle_volume": vol})
    return rows


def band_of(p):
    for lo, hi in BANDS:
        if lo <= p < hi:
            return f"{lo:.3f}-{hi:.3f}"
    return None


def summarize(obs, contracts, fee_rate, group_keys):
    g = defaultdict(list)
    for o in obs:
        b = band_of(o["price"])
        if b is None:
            continue
        g[tuple(o[k] if k != "band" else b for k in group_keys)].append(o)
    out = []
    for key, rows in sorted(g.items()):
        n = len(rows)
        wins = sum(r["won"] for r in rows)
        pnl = 0.0
        for r in sorted(rows, key=lambda r: r["close_ts"]):
            p = r["price"]
            fee = taker_fee_per_contract(p, contracts, fee_rate)
            pnl += ((1 - p) if r["won"] else -p) * contracts - fee * contracts
        avg_p = sum(r["price"] for r in rows) / n
        avg_fee = sum(taker_fee_per_contract(r["price"], contracts, fee_rate) for r in rows) / n
        out.append({**dict(zip(group_keys, key)), "trades": n, "wins": wins,
                    "losses": n - wins, "win_rate": wins / n,
                    "breakeven": avg_p + avg_fee, "avg_price": avg_p,
                    "pnl_usd": pnl, "pnl_per_trade": pnl / n,
                    "edge_c_per_contract": (wins / n - (avg_p + avg_fee)) * 100})
    return out


def md_table(rows, cols):
    head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    body = ""
    for r in rows:
        cells = []
        for c in cols:
            v = r[c]
            if c in ("win_rate", "breakeven"):
                cells.append(f"{v*100:.2f}%")
            elif c in ("pnl_usd", "pnl_per_trade"):
                cells.append(f"${v:,.2f}")
            elif c == "edge_c_per_contract":
                cells.append(f"{v:+.2f}¢")
            elif c == "avg_price":
                cells.append(f"{v*100:.1f}¢")
            else:
                cells.append(str(v))
        body += "| " + " | ".join(cells) + " |\n"
    return head + body


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--kinds", default="15m,1h_dir,1h_range")
    ap.add_argument("--coins", default="")
    ap.add_argument("--contracts", type=int, default=10)
    ap.add_argument("--fee-rate", type=float, default=0.07,
                    help="taker fee multiplier; check kalshi.com/fee-schedule for crypto")
    ap.add_argument("--out", default="results")
    args = ap.parse_args()

    kinds = set(args.kinds.split(","))
    coins = set(c.strip().upper() for c in args.coins.split(",") if c.strip())
    now = int(time.time())
    min_close = now - int(args.days * 86400)
    os.makedirs(args.out, exist_ok=True)

    # 1) settled markets
    markets = []
    for series, coin, kind in SERIES:
        if kind not in kinds or (coins and coin not in coins):
            continue
        try:
            ms = fetch_settled_markets(series, min_close, now)
        except Exception as e:  # series may not exist anymore
            print(f"  {series}: skipped ({e})", file=sys.stderr)
            continue
        kept = 0
        for m in ms:
            if m.get("result") not in ("yes", "no"):
                continue
            dur = ts(m["close_time"]) - ts(m["open_time"])
            if kind == "15m" and not (10 * 60 <= dur <= 20 * 60):
                continue
            if kind != "15m" and dur > 70 * 60:      # drop daily/other markets in hourly series
                continue
            vol = num(m, "volume") or 0
            if vol <= 0:
                continue
            m["_coin"], m["_kind"], m["_series"] = coin, kind, series
            markets.append(m)
            kept += 1
        print(f"  {series:12s} {kind:8s} {kept:6d} settled markets with volume", file=sys.stderr)

    # 2) candles, batched by close time
    by_close = defaultdict(list)
    for m in markets:
        by_close[ts(m["close_time"])].append(m)
    obs = []
    max_off = max(max(v) for k, v in OFFSETS.items() if k in kinds)
    for i, (close, ms) in enumerate(sorted(by_close.items())):
        if i % 50 == 0:
            print(f"  candles {i}/{len(by_close)} windows", file=sys.stderr)
        candles = fetch_candles_batch([m["ticker"] for m in ms],
                                      close - (max_off + 3) * 60, close)
        for m in ms:
            for r in observe(m, candles.get(m["ticker"], []), OFFSETS[m["_kind"]]):
                r.update({"ticker": m["ticker"], "series": m["_series"], "coin": m["_coin"],
                          "kind": m["_kind"], "close_ts": close,
                          "close_time": m["close_time"], "result": m["result"]})
                obs.append(r)

    # 3) save + summarize
    with open(os.path.join(args.out, "observations.csv"), "w", newline="") as f:
        cols = ["close_time", "close_ts", "kind", "series", "coin", "ticker", "offset_min",
                "side", "price", "result", "won", "candle_volume"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for o in obs:
            w.writerow({c: o[c] for c in cols})

    main_tbl = summarize(obs, args.contracts, args.fee_rate, ["kind", "offset_min", "band"])
    coin_tbl = summarize(obs, args.contracts, args.fee_rate, ["kind", "coin", "offset_min", "band"])
    losses = [o for o in obs if not o["won"] and o["price"] >= 0.97]

    cols = ["kind", "offset_min", "band", "trades", "wins", "losses", "win_rate",
            "breakeven", "edge_c_per_contract", "pnl_usd"]
    report = (f"# Crypto late-favorite backtest\n\n"
              f"Window: last {args.days:g} days to {datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d %H:%M} UTC · "
              f"{len(markets)} markets · {args.contracts} contracts/trade · taker fee rate {args.fee_rate}\n\n"
              f"`band` = price paid for the favorite side. `breakeven` = win rate needed after fees. "
              f"`edge` = actual win rate minus breakeven, in cents per contract.\n\n"
              + md_table(main_tbl, cols)
              + "\n## By coin\n\n"
              + md_table(coin_tbl, ["kind", "coin", "offset_min", "band", "trades", "losses",
                                    "win_rate", "breakeven", "pnl_usd"])
              + f"\n## Losses at 97c+ ({len(losses)})\n\n"
              + "\n".join(f"- {o['close_time']} {o['ticker']} T-{o['offset_min']}m paid "
                          f"{o['price']*100:.1f}¢ on {o['side'].upper()}, settled {o['result'].upper()}"
                          for o in sorted(losses, key=lambda o: o['close_ts'])[:300]))
    with open(os.path.join(args.out, "report.md"), "w") as f:
        f.write(report)
    with open(os.path.join(args.out, "summary.json"), "w") as f:
        json.dump({"main": main_tbl, "by_coin": coin_tbl}, f, indent=1)
    print(report)


if __name__ == "__main__":
    main()
