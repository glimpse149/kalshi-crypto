"""Kalshi crypto paper bot — two rules from the Nov 30, 2026 strategy search.

Rule A  HYPE hourly ranges (KXHYPE): ~30 min before the hour closes, buy YES on
        every bracket priced 5-20c. Backtest: +$453 / 21 days, holdout +$380 / 16 days
        at 10 contracts.
Rule B  XRP + DOGE hourly above/below (KXXRPD, KXDOGED): ~30 min before close, buy
        the favorite side at 97-99.5c; one per coin per hour (the lowest-priced one).
        Weak in the holdout, so it is here to be watched, not trusted.

Paper only: reads public Kalshi data, never places orders, needs no API key.
Fills walk the live order book (you pay the real asks for the full size, plus the
Kalshi taker fee). If the book doesn't have enough contracts, the trade is logged
as "no fill" and counts for nothing.

Usage:
  python -m crypto_paper.bot run          # hourly: settle, enter if in the window, daily report at 9pm ET
  python -m crypto_paper.bot run --force  # ignore the time window (testing)
  python -m crypto_paper.bot report       # send the summary now
  python -m crypto_paper.bot dry          # show what it would buy right now, save nothing
  python -m crypto_paper.bot check        # test the Kalshi API keys, send balance to Telegram

Real money for Rule B lives in crypto_paper/live.py (off unless LIVE_MODE is demo or live).
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

API = "https://api.elections.kalshi.com/trade-api/v2"
ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
TRADES = os.path.join(HERE, "trades.csv")
STATE = os.path.join(HERE, "state.json")

CONTRACTS = 10
TAKER_RATE = 0.07
# entry window, in minutes before the hourly close (backtest: 25-35 all worked, 30 best)
WINDOW_EARLY, WINDOW_TARGET, WINDOW_LATE = 38, 30, 24   # i.e. enter between :22 and :36
# Entry slots, in minutes before close (Dec 6, 2026). cron-job.org starts runs 2 min early
# (:28, :33, :38, :43); the bot waits for the exact minute. Each slot accepts +/-2 minutes.
SLOTS = (30, 25, 20, 15)
SLOT_SPAN = 2.0


def slot_for(mins_to_close: float) -> int | None:
    """Which entry slot a run is in (30, 25, 20, 15 minutes before close), or None (settle only)."""
    for s in SLOTS:
        if abs(mins_to_close - s) <= SLOT_SPAN:
            return s
    return None
REPORT_HOUR_ET = 21

RULES = {
    # Rule A turned off Dec 6, 2026: lost -$232 in 5 days live; its backtest edge came from a look-ahead bias.
    "A": {"label": "Rule A · HYPE ranges, buy YES 5–20¢", "series": ["KXHYPE"], "lo": 0.05, "hi": 0.20,
          "enabled": False, "contracts": 10},
    # Rule B runs with real money (live.py) since Dec 6; its paper copy is off. live.py still uses candidates("B").
    "B": {"label": "Rule B · XRP/DOGE above/below, favorite 97–99.5¢",
          "series": ["KXXRPD", "KXDOGED"],
          "lo": 0.97, "hi": 0.995, "enabled": False, "contracts": 100, "pick": "riskiest"},
    # Dec 6, 2026: paper variations of the live Rule B, all 100 contracts, ~30 min before close.
    # Dec 7 night: BTC/ETH/SOL/BNB back to paper after a live ETH loss; 37-day backtest had them about break-even.
    "B_COINS": {"label": "B·coins · same rule on BTC/ETH/SOL/BNB",
                "series": ["KXBTCD", "KXETHD", "KXSOLD", "KXBNBD"],
                "lo": 0.97, "hi": 0.995, "enabled": True, "contracts": 100, "pick": "riskiest"},
    "B_WIDE": {"label": "B·wide · XRP/DOGE favorite at 95–97¢", "series": ["KXXRPD", "KXDOGED"],
               "lo": 0.95, "hi": 0.97, "enabled": True, "contracts": 100, "pick": "riskiest"},
    "B_EXTRA": {"label": "B·extra · other 97–99.5¢ strikes (not the live one), all 6 live coins",
                # BTC/ETH/SOL/BNB added Dec 7
                "series": ["KXXRPD", "KXDOGED", "KXBTCD", "KXETHD", "KXSOLD", "KXBNBD"], "lo": 0.97, "hi": 0.995, "enabled": True, "contracts": 100,
                "pick": "all_but_riskiest"},
    "B_T15": {"label": "B·T15 · live rule but 15 min before close (XRP/DOGE 97–99.5¢)",
              "series": ["KXXRPD", "KXDOGED"], "lo": 0.97, "hi": 0.995, "enabled": True, "contracts": 100,
              "pick": "riskiest", "mins": 15},
    # Dec 6, 2026 dip backtest: buying 100 more when the favorite's ask is 70-90c at T-15 was +$463 / 37 days.
    # Dip backtest by check time (all coins, 37 days): :35 -$250 (both halves negative),
    # :40 +$56 (halves -$338 / +$394), :45 +$463 (both positive). Paper-tested side by side.
    "B_AGAIN25": {"label": "B·again:35 · buy 100 more of the live pick (any of the 6 coins) if it dipped to 70–90¢ at T-25",
                  "series": ["KXXRPD", "KXDOGED"], "lo": 0.70, "hi": 0.90, "enabled": True, "contracts": 100,
                  "mins": 25, "again": True},
    "B_AGAIN20": {"label": "B·again:40 · buy 100 more of the live pick (any of the 6 coins) if it dipped to 70–90¢ at T-20",
                  "series": ["KXXRPD", "KXDOGED"], "lo": 0.70, "hi": 0.90, "enabled": True, "contracts": 100,
                  "mins": 20, "again": True},
    "B_AGAIN": {"label": "B·again:45 · buy 100 more of the live pick (any of the 6 coins) if it dipped to 70–90¢ at T-15",
                "series": ["KXXRPD", "KXDOGED"], "lo": 0.70, "hi": 0.90, "enabled": True, "contracts": 100,
                "mins": 15, "again": True},
    "B_MAKER": {"label": "B·maker · XRP/DOGE wait at the bid 96–98.5¢ instead of paying the ask",
                "series": ["KXXRPD", "KXDOGED"], "lo": 0.96, "hi": 0.985, "enabled": True, "contracts": 100,
                "pick": "riskiest", "maker": True},
}
MAKER_RATE = 0.0175      # Kalshi maker fee multiplier (conservative; some markets charge none)
COIN = {"KXHYPE": "HYPE", "KXXRPD": "XRP", "KXDOGED": "DOGE", "KXBTCD": "BTC", "KXETHD": "ETH",
        "KXSOLD": "SOL", "KXBNBD": "BNB", "KXNEARD": "NEAR", "KXTOND": "TON", "KXZECD": "ZEC"}
FIELDS = ["rule", "coin", "event", "ticker", "bracket", "side", "contracts", "price", "fee", "cost",
          "entry_time", "close_time", "mins_before", "status", "result", "pnl"]

S = requests.Session()
S.headers["User-Agent"] = "crypto-paper/1.0"


# ------------------------------------------------------------------ Kalshi
def get(path: str, params: dict | None = None) -> dict:
    for i in range(5):
        try:
            r = S.get(API + path, params=params, timeout=20)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(1.5 * (i + 1)); continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if i == 4:
                raise
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(path)


def px(m: dict, key: str) -> float | None:
    v = m.get(f"{key}_dollars")
    if v not in (None, ""):
        return float(v)
    v = m.get(key)
    return None if v in (None, "") else float(v) / 100


def ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def next_hour_events(series: str, now: int) -> list[dict]:
    """Open events of a series that close at the next top of the hour and last <= ~1 hour."""
    data = get("/events", {"series_ticker": series, "status": "open", "with_nested_markets": "true", "limit": 50})
    out = []
    for ev in data.get("events", []):
        ms = ev.get("markets") or []
        if not ms:
            continue
        close = ts(ms[0]["close_time"])
        if not (0 < close - now <= 3600):
            continue
        if close - ts(ms[0]["open_time"]) > 70 * 60:      # skip daily events in the same series
            continue
        out.append(ev)
    return out


def ask_levels(ticker: str, side: str) -> list[tuple[float, float]]:
    """Asks to BUY `side`, cheapest first: [(price, size)]. YES asks come from NO bids and vice versa."""
    ob = get(f"/markets/{ticker}/orderbook", {"depth": 20})
    book = ob.get("orderbook_fp") or ob.get("orderbook") or {}
    other = "no" if side == "yes" else "yes"
    lv = book.get(f"{other}_dollars") or book.get(other) or []
    out = []
    for p, q in lv:
        p = float(p)
        p = p / 100 if p > 1 else p
        out.append((round(1 - p, 4), float(q)))
    return sorted(out)


def fill(ticker: str, side: str, contracts: int, max_price: float) -> tuple[float, int] | None:
    """Walk the asks up to max_price. Returns (avg price, whole contracts filled, max `contracts`),
    or None if nothing is available in the band. Partial fills are kept: they show the real capacity."""
    need, cost, got = contracts, 0.0, 0
    for p, q in ask_levels(ticker, side):
        if p > max_price + 1e-9:
            break
        take = min(need, int(q))
        cost += take * p
        got += take
        need -= take
        if need <= 0:
            break
    return (cost / got, got) if got else None


def fee(price: float, contracts: int) -> float:
    return math.ceil(TAKER_RATE * contracts * price * (1 - price) * 100 - 1e-9) / 100


# ------------------------------------------------------------------ rules
def again_candidates(rule: str, now: int) -> list[dict]:
    """The live Rule B picks saved by the :30 run (state 'b_picks') whose favorite ask has dipped into the band."""
    cfg, picks = RULES[rule], []
    for b in load_state().get("b_picks", []):
        if not (0 < b["close"] - now <= 3600):
            continue
        m = get(f"/markets/{b['ticker']}").get("market", {})
        yb, ya = px(m, "yes_bid") or 0.0, px(m, "yes_ask")
        if ya is None:
            continue
        ask = ya if b["side"] == "yes" else round(1 - yb, 4)
        if cfg["lo"] <= ask <= cfg["hi"]:
            picks.append({**{k: b[k] for k in ("coin", "event", "ticker", "bracket", "side", "close")},
                          "rule": rule, "quoted": ask, "mins": round((b["close"] - now) / 60, 1)})
    return picks


def candidates(rule: str, now: int) -> list[dict]:
    cfg = RULES[rule]
    if cfg.get("again"):
        return again_candidates(rule, now)
    picks = []
    for series in cfg["series"]:
        for ev in next_hour_events(series, now):
            close = ts(ev["markets"][0]["close_time"])
            mins = (close - now) / 60
            pool = []
            for m in ev["markets"]:
                yb, ya = px(m, "yes_bid"), px(m, "yes_ask")
                if ya is None or ya <= 0:
                    continue
                yb = yb or 0.0
                if rule == "A":
                    # underdog bracket, YES ask in band
                    if cfg["lo"] <= ya <= cfg["hi"] and (yb + ya) / 2 < 0.5:
                        pool.append((m, "yes", ya))
                elif cfg.get("maker"):
                    # favorite's BID: where a resting buy order would sit
                    side, bid = ("yes", yb) if (yb + ya) / 2 >= 0.5 else ("no", round(1 - ya, 4))
                    if cfg["lo"] <= bid < cfg["hi"]:
                        pool.append((m, side, bid))
                else:
                    if (yb + ya) / 2 >= 0.5:
                        side, ask = "yes", ya
                    else:
                        side, ask = "no", px(m, "no_ask") or round(1 - yb, 4)
                    if cfg["lo"] <= ask < cfg["hi"]:
                        pool.append((m, side, ask))
            pick = cfg.get("pick")
            if pick and pool:
                riskiest = min(pool, key=lambda t: t[2])      # lowest-priced qualifier = closest to the money
                pool = [riskiest] if pick == "riskiest" else [t for t in pool if t is not riskiest]
            for m, side, ask in pool:
                picks.append({"rule": rule, "coin": COIN.get(series, series), "event": ev["event_ticker"],
                              "ticker": m["ticker"], "bracket": m.get("subtitle") or m.get("yes_sub_title") or "",
                              "side": side, "quoted": ask, "close": close, "mins": round(mins, 1)})
    return picks


def enter(picks: list[dict], now: int, have: set) -> list[dict]:
    rows = []
    for p in picks:
        if (p["rule"], p["ticker"]) in have:
            continue
        cfg = RULES[p["rule"]]
        if cfg.get("maker"):
            rows.append({"rule": p["rule"], "coin": p["coin"], "event": p["event"], "ticker": p["ticker"],
                         "bracket": p["bracket"], "side": p["side"], "contracts": cfg["contracts"],
                         "price": p["quoted"], "fee": 0, "cost": 0,
                         "entry_time": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
                         "close_time": datetime.fromtimestamp(p["close"], timezone.utc).isoformat(timespec="seconds"),
                         "mins_before": p["mins"], "status": "resting", "result": "", "pnl": ""})
            continue
        got = fill(p["ticker"], p["side"], cfg.get("contracts", CONTRACTS), cfg["hi"] if p["rule"] == "A" else cfg["hi"] - 0.0001)
        row = {"rule": p["rule"], "coin": p["coin"], "event": p["event"], "ticker": p["ticker"],
               "bracket": p["bracket"], "side": p["side"], "contracts": got[1] if got else 0,
               "entry_time": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
               "close_time": datetime.fromtimestamp(p["close"], timezone.utc).isoformat(timespec="seconds"),
               "mins_before": p["mins"], "result": "", "pnl": ""}
        if got is None or got[0] < cfg["lo"] - 1e-9:
            row.update(price=p["quoted"], fee=0, cost=0, status="nofill")
        else:
            avg, n = got
            f = fee(avg, n)
            row.update(price=round(avg, 4), fee=f, cost=round(avg * n + f, 4), status="open")
        rows.append(row)
    return rows


# ------------------------------------------------------------------ storage
def load() -> list[dict]:
    if not os.path.exists(TRADES):
        return []
    with open(TRADES, newline="") as fh:
        return list(csv.DictReader(fh))


def save(rows: list[dict]) -> None:
    with open(TRADES, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def load_state() -> dict:
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def through_count(ticker: str, side: str, price: float, start: int, end: int) -> float:
    """Contracts that traded THROUGH a resting buy of `side` at `price` between start and end
    (strictly better for the other trader), i.e. an honest paper fill for a maker order."""
    yes_limit = price if side == "yes" else 1 - price
    total, cursor = 0.0, None
    while True:
        q = {"ticker": ticker, "min_ts": start, "max_ts": end, "limit": 1000, **({"cursor": cursor} if cursor else {})}
        d = get("/markets/trades", q)
        for t in d.get("trades", []):
            yp = px(t, "yes_price")
            n = float(t.get("count_fp") or t.get("count") or 0)
            if yp is None:
                continue
            if (side == "yes" and yp < yes_limit - 1e-9) or (side == "no" and yp > yes_limit + 1e-9):
                total += n
        cursor = d.get("cursor")
        if not cursor or not d.get("trades"):
            return total


def fill_resting(rows: list[dict], now: int) -> None:
    for r in rows:
        if r["status"] != "resting" or ts(r["close_time"]) > now - 60:
            continue
        got = int(min(float(r["contracts"]), through_count(r["ticker"], r["side"], float(r["price"]),
                                                         ts(r["entry_time"]), ts(r["close_time"]))))
        if got <= 0:
            r.update(status="nofill", contracts=0)
            continue
        p = float(r["price"])
        f = math.ceil(MAKER_RATE * got * p * (1 - p) * 100 - 1e-9) / 100
        r.update(status="open", contracts=got, fee=f, cost=round(p * got + f, 4))


def settle(rows: list[dict], now: int) -> int:
    fill_resting(rows, now)
    n = 0
    for r in rows:
        if r["status"] != "open" or ts(r["close_time"]) > now - 60:
            continue
        m = get(f"/markets/{r['ticker']}").get("market", {})
        res = m.get("result")
        if res not in ("yes", "no"):
            continue
        c, p, f = int(r["contracts"]), float(r["price"]), float(r["fee"])
        won = res == r["side"]
        r["result"] = "won" if won else "lost"
        r["pnl"] = round(((1 - p) if won else -p) * c - f, 4)
        r["status"] = "settled"
        n += 1
    return n


# ------------------------------------------------------------------ report
def money(x: float) -> str:
    return f"{'+' if x > 0 else '−' if x < 0 else ''}${abs(x):.2f}"


def stats(rs: list[dict]) -> dict:
    s = [r for r in rs if r["status"] == "settled"]
    pnl = sum(float(r["pnl"]) for r in s)
    staked = sum(float(r["cost"]) for r in s)
    wins = sum(r["result"] == "won" for r in s)
    ct = sum(int(r["contracts"]) for r in s)
    return {"n": len(s), "wins": wins, "losses": len(s) - wins, "pnl": pnl, "staked": staked,
            "avg_ct": ct / len(s) if s else 0}


def report_text(rows: list[dict], day_et) -> str:
    out = [f"🪙 Crypto paper bot — {day_et:%a %b %-d}"]
    for rule, cfg in RULES.items():
        if not cfg.get("enabled", True):
            continue
        rr = [r for r in rows if r["rule"] == rule]
        today = [r for r in rr if r["status"] == "settled"
                 and datetime.fromisoformat(r["close_time"]).astimezone(ET).date() == day_et]
        t, a = stats(today), stats(rr)
        nof = sum(1 for r in rr if r["status"] == "nofill"
                  and datetime.fromisoformat(r["entry_time"]).astimezone(ET).date() == day_et)
        opn = sum(1 for r in rr if r["status"] == "open")
        out += ["", cfg["label"]]
        if t["n"]:
            out.append(f"Today: {money(t['pnl'])} · {t['wins']} won / {t['losses']} lost of {t['n']} · avg {t['avg_ct']:.1f} contracts filled")
        else:
            out.append("Today: no settled trades")
        by_coin = {}
        for r in today:
            by_coin[r["coin"]] = by_coin.get(r["coin"], 0) + float(r["pnl"])
        if len(by_coin) > 1:
            out.append("  " + " · ".join(f"{c} {money(v)}" for c, v in sorted(by_coin.items())))
        if nof:
            out.append(f"No fill (book too thin): {nof}")
        if opn:
            out.append(f"Open: {opn}")
        if a["n"]:
            roi = a["pnl"] / a["staked"] * 100 if a["staked"] else 0
            out.append(f"All-time: {money(a['pnl'])} on {a['n']} trades · win {a['wins'] / a['n'] * 100:.1f}% · ROI {roi:+.1f}%")
    return "\n".join(out)


def send(text: str, live: bool = False) -> None:
    """Paper results go to the 'updates' bot. Real-money messages (live=True) go to the weather
    bot's Telegram (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID), falling back to 'updates' if those aren't set."""
    token = (os.getenv("UPDATES_TELEGRAM_BOT_TOKEN") or "").strip()
    chat = (os.getenv("UPDATES_TELEGRAM_CHAT_ID") or "").strip()
    if live and (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip() and (os.getenv("TELEGRAM_CHAT_ID") or "").strip():
        token, chat = os.getenv("TELEGRAM_BOT_TOKEN").strip(), os.getenv("TELEGRAM_CHAT_ID").strip()
    if not (token and chat):
        print("[telegram not configured]\n" + text); return
    for i in range(4):                      # retry network hiccups (e.g. 'connection reset')
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text[:4000]}, timeout=20).raise_for_status()
            return
        except Exception as e:
            if i == 3:
                print(f"[telegram failed] {e}\n{text}")
            else:
                time.sleep(3 * (i + 1))


# ------------------------------------------------------------------ main
def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "run"
    force = "--force" in argv
    rows = load()
    state = load_state()

    from . import live
    try:
        lmode, auth, since = live.from_env()
    except Exception as e:
        lmode, auth, since = "error", None, None
        print(f"live setup error: {e}")
        if cmd in ("run", "check"):
            send(f"{live.title()}: can't start: {str(e)[:200]}", live=True)

    def live_lines():
        if auth:      # also when LIVE_MODE=off: read-only record, no orders
            return "\n\n" + "\n".join(live.summary_lines(lmode, auth, since, datetime.now(ET).date()))
        return ""

    from . import ledger
    if cmd in ("ledger", "history"):
        if not auth:
            send("📒 Ledger: no Kalshi keys in use, can't read the account.", live=True); return
        today = datetime.now(ET).date()
        try:
            if cmd == "ledger":
                send(ledger.message(ledger.build_day(auth, today), ledger.load(), final=False), live=True)
            else:
                send(ledger.history_message(ledger.load(), today), live=True)
        except Exception as e:
            send(f"📒 Ledger failed: {str(e)[:200]}", live=True)
        return

    if cmd == "check":
        if not auth:
            send(f"{live.title()} check: LIVE_MODE={lmode}, no keys in use.", live=True); return
        try:
            send(f"{live.title(lmode)} check OK: account cash ${auth.balance():.2f}" + live_lines(), live=True)
        except Exception as e:
            send(f"{live.title(lmode)} check FAILED: {str(e)[:200]}", live=True)
        return

    if cmd == "report":
        send(report_text(rows, datetime.now(ET).date()))
        if live_lines():
            send(live_lines().strip(), live=True)
        return

    now = int(time.time())
    mins_to_close = 60 - datetime.now(timezone.utc).minute - datetime.now(timezone.utc).second / 60
    # wait for the exact slot minute if early: up to 3 min early for any slot, or from :15 for the :30 slot
    # (GitHub's backup start at :18)
    for target, early_from in [(s, s + 3) for s in SLOTS] + [(30, 45)]:
        if cmd == "run" and not force and target + 0.5 < mins_to_close <= early_from:
            wait = (mins_to_close - target) * 60
            print(f"early by {wait:.0f}s, waiting for :{60 - target}")
            time.sleep(max(0, wait))
            now = int(time.time())
            mins_to_close = target
            break

    if cmd == "dry":
        for rule in [r for r, c in RULES.items() if c.get("enabled", True)]:
            for p in candidates(rule, now):
                got = fill(p["ticker"], p["side"], RULES[rule].get("contracts", CONTRACTS), RULES[rule]["hi"])
                print(rule, p["coin"], p["ticker"], p["bracket"], p["side"], "quote", p["quoted"],
                      "fill", got and (round(got[0], 4), got[1]), f"{p['mins']}m left")
        return

    n_set = settle(rows, now)
    added = []
    slot = 30 if force else slot_for(mins_to_close)
    if slot:
        have = {(r["rule"], r["ticker"]) for r in rows}
        picks_b = None
        for rule in [r for r, c in RULES.items() if c.get("enabled", True) and c.get("mins", 30) == slot]:
            try:
                picks = candidates(rule, now)
                if rule == "B":
                    picks_b = picks
                added += enter(picks, now, have)
            except Exception as e:      # one rule failing shouldn't stop the other
                print(f"rule {rule} failed: {e}")
        if slot == 30:      # remember the live rule's picks so B·again can check them at :45
            try:
                if picks_b is None:
                    picks_b = candidates("B", now)
                state["b_picks"] = [{k: p[k] for k in ("coin", "event", "ticker", "bracket", "side", "close")}
                                    for p in picks_b]
            except Exception as e:
                print(f"saving B picks failed: {e}")
        if slot == 30 and lmode in ("demo", "live") and auth:     # real money: the 30-minute slot only
            try:
                if picks_b is None:
                    picks_b = candidates("B", now)
                res = live.run(lmode, auth, since, picks_b, ask_levels, alert=lambda t: send(t, live=True))
                if res["stopped"] and state.get("stop_alert") != datetime.now(ET).date().isoformat():
                    send(f"{live.title(lmode)} STOPPED: {res['stopped']}. Review, then set CRYPTO_STOP_FROM to now to re-arm.", live=True)
                    state["stop_alert"] = datetime.now(ET).date().isoformat()
                if res["placed"]:
                    send(f"{live.title(lmode)}: bought " + "; ".join(
                        f"{x['filled']}/{x['asked']} {x['side'].upper()} {x['ticker']} ≤{x['limit'] * 100:.1f}¢"
                        for x in res["placed"]), live=True)
            except Exception as e:
                print(f"live failed: {e}")
                send(f"{live.title(lmode)} error: {str(e)[:200]}", live=True)
    else:
        print(f"{mins_to_close:.1f} min to close: outside entry window, settle only")
    rows += added
    save(rows)
    print(f"settled {n_set}, new {sum(r['status'] == 'open' for r in added)}, no-fill {sum(r['status'] == 'nofill' for r in added)}")
    for r in added:
        print(r["rule"], r["coin"], r["ticker"], r["side"], r["price"], r["status"])

    # daily report: first run at/after 9pm ET that hasn't reported today
    now_et = datetime.now(ET)
    # daily ledger: on the first run after midnight ET, record the day that just ended (Dec 21, 2026 on)
    yday = (now_et - timedelta(days=1)).date()
    if auth and yday.isoformat() >= "2026-12-21" and state.get("last_ledger") != yday.isoformat():
        try:
            row = ledger.build_day(auth, yday)
            rows = ledger.append(row)
            send(ledger.message(row, rows), live=True)
            state["last_ledger"] = yday.isoformat()
        except Exception as e:
            print(f"ledger failed: {e}")

    if now_et.hour >= REPORT_HOUR_ET and state.get("last_report") != now_et.date().isoformat():
        send(report_text(rows, now_et.date()))
        # Dec 22, 2026: with live trading off, the daily ledger is the only real-money message
        if lmode != "off" and live_lines():
            send(live_lines().strip(), live=True)
        state["last_report"] = now_et.date().isoformat()
    state["last_run"] = now_et.isoformat(timespec="seconds")
    json.dump(state, open(STATE, "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])
