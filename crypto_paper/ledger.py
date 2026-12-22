"""Daily account ledger (Dec 21, 2026 on): one row per day (Eastern time) in daily_ledger.csv.
Weather bot cancelled Dec 21: the ledger tracks the whole account and the (manual) crypto trades.

For each finished day it records, from Kalshi's own records (bot and manual trades alike):
  - realized P&L of markets that settled that day, split weather / crypto / other
    (payout - YES cost - NO cost - fees, from the settlement records)
  - settled markets, won, lost
  - orders placed that day (distinct orders in the fills) and contracts bought/sold
  - account value at the time of recording: cash + open positions at cost

Positions sold before settlement aren't in the settlement records, so their result
shows up in the account value line instead (and in the day-to-day change).
"""
from __future__ import annotations

import csv
import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(HERE, "daily_ledger.csv")
FIELDS = ["date", "pnl_total", "pnl_crypto", "pnl_crypto_15m", "pnl_crypto_hourly", "pnl_other",
          "settled", "won", "lost",
          "orders", "contracts", "cash", "open_cost", "account_value", "change_vs_prev_day", "recorded_at"]

# every Kalshi crypto series: hourly above/below, hourly ranges, 15-minute up/down (any coin)
CRYPTO = ("KXBTC", "KXETH", "KXSOL", "KXXRP", "KXRIPPLE", "KXDOGE", "KXHYPE", "KXBNB", "KXADA",
          "KXTON", "KXZEC", "KXBCH", "KXNEAR", "KXCRYPTO")


def category(ticker: str) -> str:
    t = (ticker or "").upper()
    if t.startswith(CRYPTO):
        return "crypto_15m" if "15M-" in t else "crypto_hourly"
    return "other"


def _dollars(d: dict, name: str) -> float:
    if d.get(f"{name}_dollars") not in (None, ""):
        return float(d[f"{name}_dollars"])
    return float(d.get(name) or 0) / 100.0


def _num(d: dict, *names) -> float:
    for n in names:
        if d.get(n) not in (None, ""):
            return float(d[n])
    return 0.0


def _when(d: dict, *names):
    for n in names:
        v = d.get(n)
        if v in (None, ""):
            continue
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v, timezone.utc)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return None


def day_bounds(day: date) -> tuple[int, int]:
    start = datetime(day.year, day.month, day.day, tzinfo=ET)
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


def open_value(positions) -> float:
    """Open positions at cost."""
    return sum(_dollars(p, "market_exposure") or _dollars(p, "total_cost")
               for p in positions if _num(p, "position_fp", "position"))


def build_day(auth, day: date) -> dict:
    lo, hi = day_bounds(day)
    pnl = {"crypto_15m": 0.0, "crypto_hourly": 0.0, "other": 0.0}
    settled = won = lost = 0
    for s in auth.settlements():
        w = _when(s, "settled_time", "ts")
        if w is None or not (lo <= w.timestamp() < hi):
            continue
        cost = _dollars(s, "yes_total_cost") + _dollars(s, "no_total_cost")
        if cost <= 0:
            continue
        p = _dollars(s, "revenue") - cost - _num(s, "fee_cost")
        pnl[category(s.get("ticker") or s.get("market_ticker"))] += p
        settled += 1
        won += p > 0
        lost += p <= 0
    orders, contracts = set(), 0.0
    for f in auth.fills(lo, hi):
        orders.add(f.get("order_id") or f.get("trade_id"))
        contracts += _num(f, "count_fp", "count")
    cash = auth.balance()
    open_cost = open_value(auth.positions())
    return {"date": day.isoformat(), "pnl_total": round(sum(pnl.values()), 2),
            "pnl_crypto": round(pnl["crypto_15m"] + pnl["crypto_hourly"], 2),
            "pnl_crypto_15m": round(pnl["crypto_15m"], 2), "pnl_crypto_hourly": round(pnl["crypto_hourly"], 2),
            "pnl_other": round(pnl["other"], 2), "settled": settled, "won": won, "lost": lost,
            "orders": len(orders), "contracts": round(contracts),
            "cash": round(cash, 2), "open_cost": round(open_cost, 2),
            "account_value": round(cash + open_cost, 2), "change_vs_prev_day": "",
            "recorded_at": datetime.now(ET).isoformat(timespec="minutes")}


def load(path: str = LEDGER) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def append(row: dict, path: str = LEDGER) -> list[dict]:
    rows = [r for r in load(path) if r["date"] != row["date"]]
    prev = [r for r in rows if r["date"] < row["date"]]
    if prev and prev[-1].get("account_value") not in (None, ""):
        row["change_vs_prev_day"] = round(float(row["account_value"]) - float(prev[-1]["account_value"]), 2)
    rows.append(row)
    rows.sort(key=lambda r: r["date"])
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    return rows


def money(x: float) -> str:
    return f"{'+' if x > 0 else '−' if x < 0 else ''}${abs(x):,.2f}"


def totals(rows: list[dict], upto: date, days: int) -> tuple[float, int]:
    since = (upto - timedelta(days=days - 1)).isoformat()
    sel = [r for r in rows if since <= r["date"] <= upto.isoformat()]
    return sum(float(r["pnl_total"]) for r in sel), len(sel)


def message(row: dict, rows: list[dict], final: bool = True) -> str:
    d = date.fromisoformat(row["date"])
    head = f"📒 Daily ledger — {d:%a %b %-d}" + ("" if final else " (so far today)")
    out = [head,
           f"Account balance: ${float(row['account_value']):,.2f}  (cash ${float(row['cash']):,.2f} + open "
           f"${float(row['open_cost']):,.2f})",
           f"Crypto P&L: {money(float(row['pnl_crypto']))}  (15-min {money(float(row['pnl_crypto_15m']))} · "
           f"hourly {money(float(row['pnl_crypto_hourly']))})" +
           (f" · other markets {money(float(row['pnl_other']))}" if float(row["pnl_other"]) else ""),
           f"Settled: {row['settled']} ({row['won']} won / {row['lost']} lost) · Orders: {row['orders']} "
           f"({row['contracts']} contracts)"]
    if row.get("change_vs_prev_day") not in (None, ""):
        out.insert(2, f"Balance change vs previous day: {money(float(row['change_vs_prev_day']))}")
    hist = rows if final else rows + [row]
    for n in (7, 30, 60, 90):
        t, k = totals(hist, d, n)
        if k >= 2 or n == 7:
            out.append(f"Last {n} days: {money(t)} over {k} recorded day{'s' if k != 1 else ''}")
    return "\n".join(out)


def history_message(rows: list[dict], today: date) -> str:
    out = ["📒 Ledger history"]
    for n in (7, 30, 60, 90):
        t, k = totals(rows, today, n)
        out.append(f"Last {n} days: {money(t)} ({k} days recorded)")
    last = rows[-10:]
    if last:
        out.append("")
        out += [f"{r['date']}: {money(float(r['pnl_total']))} · {r['settled']} trades "
                f"({r['won']}W/{r['lost']}L) · balance ${float(r['account_value']):,.2f}" for r in last]
    return "\n".join(out)
