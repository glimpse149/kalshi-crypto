"""Real-money Rule B on Kalshi: XRP + DOGE hourly above/below, buy the favorite at 97-99c
about 30 minutes before the hour closes, one per coin per hour, hold to settlement.

Turned on Dec 6, 2026 after 5 days / 76 paper trades with 0 losses (+$9.94 at 10 contracts).
The paper bot keeps running next to it, so the two can be compared.

Modes (repository variable LIVE_MODE):
  off   (default) nothing is sent; the paper bot runs as before
  demo  Kalshi's demo exchange (fake money): secrets KALSHI_DEMO_KEY_ID / KALSHI_DEMO_PRIVATE_KEY
  live  real money: secrets KALSHI_API_KEY_ID / KALSHI_PRIVATE_KEY

Safety limits (enforced here):
  - up to LIVE_CONTRACTS (300) per order, only at 97-99c, and only what the book offers at that price
    (limit order that expires after ORDER_TTL seconds, so nothing is left resting)
  - one position per coin per hour, never a ticker already held
  - crypto money in open positions capped at MAX_OPEN_COST ($450), so the weather bot's $1,100 stays free
  - stop: no new orders once crypto P&L since CRYPTO_LIVE_FROM is STOP_LOSS ($180: two 100-contract losses at 98c are ~$197) or more
    down. P&L comes from Kalshi's own settlement records for KXXRPD/KXDOGED only.
    Re-arm after reviewing: set the CRYPTO_LIVE_FROM variable to the current date/time.
The account is shared with the weather bot; it counts only weather positions toward its own cap/stop.
Balances go to Telegram only (GitHub Actions logs are public).
"""
from __future__ import annotations

import base64
import os
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

PROD = "https://api.elections.kalshi.com/trade-api/v2"
DEMO = "https://demo-api.kalshi.co/trade-api/v2"
SERIES = ("KXXRPD-", "KXDOGED-")          # Dec 7 night: back to XRP/DOGE only (the only coins with an edge in the
                                           # 37-day backtest); BTC/ETH/SOL/BNB returned to paper after the ETH loss.
# Dec 21, 2026: every crypto market (hourly above/below, hourly ranges, 15-minute up/down), so manual
# trades on any of them show in the crypto summary. Same list the daily ledger uses.
COUNTED = ("KXBTC", "KXETH", "KXSOL", "KXXRP", "KXRIPPLE", "KXDOGE", "KXHYPE", "KXBNB", "KXADA",
           "KXTON", "KXZEC", "KXBCH", "KXNEAR", "KXCRYPTO")
                                           # P&L, equity, stop and spend cap count every crypto coin ever traded
                                           # live (incl. the Dec 7 ETH loss), even after it's moved back to paper.
LIVE_CONTRACTS = 300                       # 2026-12-07: "as many as they can": takes what the book offers at 97-99c,
                                           # up to 300 (XRP showed ~320 available; DOGE is often thinner)
MIN_PRICE, MAX_PRICE = 0.97, 0.99          # the Rule B band (0.995 cap -> 99c in whole cents)
MAX_OPEN_COST = 600.0                      # 2026-12-07: XRP + DOGE x 300 x ~$0.985 = ~$591 in one hour (share $700)
STOP_LOSS = 250.0                          # 2026-12-07: ~3 losses (each ~$97-99) now that 6 coins trade
ORDER_TTL = 60                             # seconds a limit order may rest
TAKER_RATE = 0.07


class LiveError(RuntimeError):
    pass


def _num(d: dict, *names) -> float:
    for n in names:
        if d.get(n) not in (None, ""):
            return float(d[n])
    return 0.0


def _dollars(d: dict, name: str) -> float:
    """`<name>_dollars` (dollars) or `<name>` (cents)."""
    if d.get(f"{name}_dollars") not in (None, ""):
        return float(d[f"{name}_dollars"])
    return float(d.get(name) or 0) / 100.0


def _when(d: dict, *names):
    for n in names:
        v = d.get(n)
        if v in (None, ""):
            continue
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v, timezone.utc)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return None


class AuthClient:
    """Signed Kalshi trade-api v2 calls (same scheme as the kalshi-weather live bot)."""

    def __init__(self, base_url: str, key_id: str, private_key_pem: str, session=None):
        from cryptography.hazmat.primitives import serialization
        self.base_url = base_url.rstrip("/")
        self.prefix = urlparse(self.base_url).path
        self.key_id = key_id
        pem = private_key_pem.replace("\\n", "\n").strip().encode()
        self.key = serialization.load_pem_private_key(pem, password=None)
        self.session = session or requests.Session()

    def headers(self, method: str, path: str) -> dict:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        ts = str(int(time.time() * 1000))
        msg = (ts + method.upper() + self.prefix + path.split("?")[0]).encode()
        if isinstance(self.key, Ed25519PrivateKey):
            sig = self.key.sign(msg)
        else:
            sig = self.key.sign(msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                                 salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
        return {"KALSHI-ACCESS-KEY": self.key_id, "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(), "Content-Type": "application/json"}

    def request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        r = self.session.request(method, self.base_url + path, params=params, json=body,
                                 headers=self.headers(method, path), timeout=20)
        if r.status_code >= 400:
            raise LiveError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def balance(self) -> float:
        d = self.request("GET", "/portfolio/balance")
        return _dollars(d, "balance")

    def _paged(self, path: str, key: str) -> list[dict]:
        out, cursor = [], None
        while True:
            d = self.request("GET", path, params={"limit": 200, **({"cursor": cursor} if cursor else {})})
            out += d.get(key) or []
            cursor = d.get("cursor")
            if not cursor:
                return out

    def positions(self) -> list[dict]:
        return self._paged("/portfolio/positions", "market_positions")

    def settlements(self) -> list[dict]:
        return self._paged("/portfolio/settlements", "settlements")

    def fills(self, min_ts: int, max_ts: int) -> list[dict]:
        out, cursor = [], None
        while True:
            q = {"min_ts": min_ts, "max_ts": max_ts, "limit": 200, **({"cursor": cursor} if cursor else {})}
            d = self.request("GET", "/portfolio/fills", params=q)
            out += d.get("fills") or []
            cursor = d.get("cursor")
            if not cursor or not d.get("fills"):
                return out

    def resting_orders(self) -> list[dict]:
        return self.request("GET", "/portfolio/orders", params={"status": "resting", "limit": 200}).get("orders") or []

    def buy(self, ticker: str, side: str, price: float, count: int) -> dict:
        """Buy `side` at up to `price`. Kalshi's V2 book is all YES: buying YES is a bid at P,
        buying NO at P is an ask (selling YES) at 1 - P."""
        yes_px = price if side == "yes" else 1 - price
        body = {"ticker": ticker, "side": "bid" if side == "yes" else "ask", "count": str(int(count)),
                "price": f"{yes_px:.4f}", "time_in_force": "good_till_canceled",
                "expiration_time": int(time.time()) + ORDER_TTL,
                "self_trade_prevention_type": "taker_at_cross",
                "client_order_id": f"kc-{uuid.uuid4().hex[:16]}"}
        d = self.request("POST", "/portfolio/events/orders", body=body)
        o = d.get("order") or d
        o["filled"] = _num(o, "fill_count_fp", "fill_count")
        return o


def from_env():
    mode = (os.environ.get("LIVE_MODE") or "off").strip().lower()
    since = (os.environ.get("CRYPTO_LIVE_FROM") or "").strip()
    since_dt = datetime.fromisoformat(since.replace("Z", "+00:00")) if since else None
    if since_dt and since_dt.tzinfo is None:
        since_dt = since_dt.replace(tzinfo=timezone.utc)
    if mode == "off":
        # read-only: keep reporting the real-money record (no orders are ever sent in "off")
        kid, pem = os.environ.get("KALSHI_API_KEY_ID"), os.environ.get("KALSHI_PRIVATE_KEY")
        return mode, (AuthClient(PROD, kid, pem) if kid and pem and since_dt else None), since_dt
    if mode == "demo":
        base, kid, pem = DEMO, os.environ.get("KALSHI_DEMO_KEY_ID"), os.environ.get("KALSHI_DEMO_PRIVATE_KEY")
    elif mode == "live":
        base, kid, pem = PROD, os.environ.get("KALSHI_API_KEY_ID"), os.environ.get("KALSHI_PRIVATE_KEY")
    else:
        raise LiveError(f"unknown LIVE_MODE {mode!r}")
    if not (kid and pem):
        raise LiveError(f"LIVE_MODE={mode} but the API key secrets are missing")
    if since_dt is None:
        raise LiveError("set the CRYPTO_LIVE_FROM repository variable (e.g. 2026-12-06T16:00Z)")
    return mode, AuthClient(base, kid, pem), since_dt


def mine(ticker: str) -> bool:
    """Counts toward crypto P&L / equity / stop / cap (all coins ever traded live, manual trades included)."""
    return (ticker or "").startswith(COUNTED)


def fee(price: float, contracts: int) -> float:
    import math
    return math.ceil(TAKER_RATE * contracts * price * (1 - price) * 100 - 1e-9) / 100


def crypto_results(settlements: list[dict], since: datetime) -> list[dict]:
    """One row per settled Rule B market since `since`: payout - costs - fees (Kalshi's numbers)."""
    rows = []
    for s in settlements:
        t = s.get("ticker") or s.get("market_ticker") or ""
        w = _when(s, "settled_time", "ts")
        if not mine(t) or w is None or w < since:
            continue
        cost = _dollars(s, "yes_total_cost") + _dollars(s, "no_total_cost")
        if cost <= 0:
            continue
        pnl = _dollars(s, "revenue") - cost - _num(s, "fee_cost")
        rows.append({"ticker": t, "at": w, "pnl": round(pnl, 2), "won": pnl > 0, "cost": cost})
    return rows


def open_cost(positions: list[dict]) -> float:
    tot = 0.0
    for p in positions:
        if not mine(p.get("ticker")) or not _num(p, "position_fp", "position"):
            continue
        tot += _dollars(p, "market_exposure") or _dollars(p, "total_cost")
    return round(tot, 2)


def plan_size(levels: list[tuple[float, float]], want: int) -> tuple[int, float, float]:
    """From the asks (cheapest first): contracts available in the band up to `want`,
    the highest price needed (the limit), and the total cost before fees."""
    got, cost, limit = 0, 0.0, 0.0
    for p, q in levels:
        if p > MAX_PRICE + 1e-9:
            break
        if p < MIN_PRICE - 1e-9:
            continue
        take = min(want - got, int(q))
        if take <= 0:
            continue
        got, cost, limit = got + take, cost + take * p, p
        if got >= want:
            break
    return got, limit, cost


def run(mode: str, auth, since: datetime, picks: list[dict], ask_levels, log=print, alert=None) -> dict:
    """Place real orders for the Rule B picks of this hour. `picks` come from bot.candidates('B')."""
    out = {"placed": [], "skipped": [], "stopped": None}
    if mode == "off" or not picks:
        return out
    results = crypto_results(auth.settlements(), min(since, stop_from(since)))
    sf = stop_from(since)
    pnl = sum(r["pnl"] for r in results if r["at"] >= sf)
    if pnl <= -STOP_LOSS:
        out["stopped"] = f"crypto P&L ${pnl:+.2f} since {sf:%b %d %H:%M} UTC (stop at -${STOP_LOSS:.0f})"
        log("STOP: crypto loss limit reached; no new orders")
        return out
    positions, orders = auth.positions(), auth.resting_orders()
    held = {p["ticker"] for p in positions if _num(p, "position_fp", "position")} | {o.get("ticker") for o in orders}
    held_events = {t.rsplit("-", 1)[0] for t in held if t}
    cash, tied = auth.balance(), open_cost(positions)
    # never spend more than crypto's own share: min($600, crypto equity) when CRYPTO_START_EQUITY is set
    se = start_equity()
    equity = None if se is None else se + sum(r["pnl"] for r in results if r["at"] >= since)
    cap = MAX_OPEN_COST if equity is None else max(0.0, min(MAX_OPEN_COST, equity))
    out["cap"] = cap
    for p in picks:
        t, ev = p["ticker"], p["event"]
        if t in held or ev in held_events:
            out["skipped"].append((t, "already holding this coin/hour")); continue
        n, limit, cost = plan_size(ask_levels(t, p["side"]), LIVE_CONTRACTS)
        if n <= 0:
            out["skipped"].append((t, "nothing offered at 97-99c")); continue
        cost += fee(cost / n, n)
        why = ("crypto open-cost cap" if tied + cost > cap else
               "not enough cash" if cash < cost + 1.0 else None)
        if why:
            out["skipped"].append((t, why)); log(f"skip {t}: {why}"); continue
        try:
            o = auth.buy(t, p["side"], limit, n)
        except LiveError as e:
            out["skipped"].append((t, "order error")); log(f"ORDER ERROR {t}: {e}")
            if alert:
                alert(f"{title(mode)}: order failed for {t}: {str(e)[:200]}")
            continue
        held.add(t); held_events.add(ev)
        filled = int(o.get("filled") or 0)
        tied, cash = tied + cost * (filled / n if n else 0), cash - cost * (filled / n if n else 0)
        out["placed"].append({"ticker": t, "side": p["side"], "limit": limit, "asked": n, "filled": filled})
        log(f"ORDER {mode.upper()} {n}x {p['side'].upper()} {t} limit {limit:.3f} -> filled {filled}")
    return out


def title(mode: str = "live") -> str:
    """Message title. The weather bot's Telegram is real money only, so live needs no label."""
    return "🪙 Crypto" + {"demo": " (DEMO)", "off": " (manual trades)"}.get(mode, "")


def stop_from(since: datetime) -> datetime:
    """When the loss stop counts from: CRYPTO_STOP_FROM (set it to 'now' to re-arm after a stop),
    else CRYPTO_LIVE_FROM. Crypto equity always counts from CRYPTO_LIVE_FROM, so re-arming doesn't
    erase losses from the equity (Dec 7, 2026)."""
    v = (os.environ.get("CRYPTO_STOP_FROM") or "").strip()
    if not v:
        return since
    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def start_equity() -> float | None:
    """Crypto's share of the account (repository variable CRYPTO_START_EQUITY)."""
    try:
        v = os.environ.get("CRYPTO_START_EQUITY")
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def summary_lines(mode: str, auth, since: datetime, day_et) -> list[str]:
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    out = [title(mode)]
    try:
        rows = crypto_results(auth.settlements(), since)
        positions = auth.positions()
    except LiveError as e:
        return out + [f"Account unreadable: {str(e)[:120]}"]
    today = [r for r in rows if r["at"].astimezone(et).date() == day_et]
    pnl = sum(r["pnl"] for r in rows)
    sf = stop_from(since)
    stop_pnl = sum(r["pnl"] for r in rows if r["at"] >= sf)
    w = sum(r["won"] for r in today)
    out.append(f"Today: ${sum(r['pnl'] for r in today):+.2f} · {w} won / {len(today) - w} lost")
    out.append(f"Since {since.astimezone(et):%b %-d}: ${pnl:+.2f} on {len(rows)} trades · "
               f"{sum(not r['won'] for r in rows)} losses · open now {sum(1 for p in positions if mine(p.get('ticker')) and _num(p, 'position_fp', 'position'))}")
    if mode == "off":   # Dec 21: weather bot cancelled, live crypto off -> whole-account balance, no equity/stop
        try:
            from .ledger import open_value
            cash = auth.balance()
            op = open_value(positions)
            out.append(f"Account balance: ${cash + op:,.2f} (cash ${cash:,.2f} + open ${op:,.2f})")
        except Exception as e:
            out.append(f"Balance unreadable: {str(e)[:120]}")
        return out
    se = start_equity()
    if se is not None:
        out.append(f"Crypto equity: ${se + pnl:.2f} (start ${se:.2f}, {pnl:+.2f})")
    if stop_pnl <= -STOP_LOSS:
        out.append(f"STOPPED: down ${-stop_pnl:.2f} (limit ${STOP_LOSS:.0f}). Review, then set CRYPTO_STOP_FROM to now to re-arm.")
    else:
        out.append(f"Room before stop: ${STOP_LOSS + stop_pnl:.2f}")
    return out
