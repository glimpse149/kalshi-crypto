from datetime import datetime, timezone

from crypto_paper import live

SINCE = datetime(2026, 12, 6, 15, tzinfo=timezone.utc)


class FakeAuth:
    def __init__(self, cash=1600.0, positions=None, orders=None, settlements=None, fill=None):
        self.cash, self.pos, self.ords, self.sets = cash, positions or [], orders or [], settlements or []
        self.sent, self.fill = [], fill

    def balance(self): return self.cash
    def positions(self): return self.pos
    def resting_orders(self): return self.ords
    def settlements(self): return self.sets

    def buy(self, ticker, side, price, count):
        self.sent.append((ticker, side, round(price, 4), count))
        return {"filled": count if self.fill is None else self.fill}


def pick(t="KXXRPD-26DEC0711-T0.7799", side="no"):
    return {"ticker": t, "event": t.rsplit("-", 1)[0], "side": side}


def book(levels):
    return lambda ticker, side: levels


def st(t, revenue_cents, cost, when="2026-12-07T16:00:00Z"):
    return {"ticker": t, "revenue": revenue_cents, "no_total_cost_dollars": f"{cost:.4f}",
            "yes_total_cost_dollars": "0.0000", "fee_cost": "0.1100", "settled_time": when}


def test_off_sends_nothing():
    a = FakeAuth()
    assert live.run("off", a, SINCE, [pick()], book([(0.98, 500)]))["placed"] == [] and a.sent == []


def test_buys_up_to_300_at_band_prices_only():
    a = FakeAuth()
    levels = [(0.96, 30), (0.98, 60), (0.99, 100), (0.995, 500)]   # 96c below the band, 99.5c above it
    r = live.run("live", a, SINCE, [pick()], book(levels))
    assert a.sent == [("KXXRPD-26DEC0711-T0.7799", "no", 0.99, 160)]      # all that's offered in the band
    a = FakeAuth()
    live.run("live", a, SINCE, [pick()], book([(0.98, 250), (0.99, 400)]))
    assert a.sent == [("KXXRPD-26DEC0711-T0.7799", "no", 0.99, 300)]      # capped at 300


def test_thin_book_takes_what_is_there():
    a = FakeAuth()
    live.run("live", a, SINCE, [pick()], book([(0.98, 37), (1.0, 900)]))
    assert a.sent == [("KXXRPD-26DEC0711-T0.7799", "no", 0.98, 37)]
    a = FakeAuth()
    r = live.run("live", a, SINCE, [pick()], book([(0.995, 900)]))
    assert a.sent == [] and r["skipped"][0][1] == "nothing offered at 97-99c"


def test_one_per_coin_per_hour_and_no_doubles():
    held = [{"ticker": "KXXRPD-26DEC0711-T0.7599", "position_fp": "-100.00", "market_exposure_dollars": "98.00"}]
    a = FakeAuth(positions=held)
    r = live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))
    assert a.sent == [] and r["skipped"][0][1].startswith("already holding")


def test_open_cost_cap_counts_crypto_only():
    weather = [{"ticker": "KXHIGHNY-26DEC07-B60.5", "position_fp": "-30", "market_exposure_dollars": "1000.00"}]
    a = FakeAuth(positions=weather)
    live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))
    assert len(a.sent) == 1                                      # weather money doesn't block crypto
    crypto = [{"ticker": "KXDOGED-26DEC0711-T1", "position_fp": "-300", "market_exposure_dollars": "550.00"}]
    a = FakeAuth(positions=crypto)
    r = live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))
    assert a.sent == [] and r["skipped"][0][1] == "crypto open-cost cap"


def test_stop_after_200_of_crypto_losses_only():
    two_losses = [st("KXXRPD-26DEC0710-T1", 0, 98.0), st("KXDOGED-26DEC0710-T1", 0, 98.5),
                  st("KXXRPD-26DEC0709-T1", 0, 98.0)]                      # 3 losses (~$295) > $250 stop
    a = FakeAuth(settlements=two_losses)
    r = live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))
    assert a.sent == [] and r["stopped"]
    one_loss = two_losses[:2] + [st("KXHIGHNY-26DEC07-B60.5", 0, 500.0)]   # 2 losses + weather loss (not counted)
    a = FakeAuth(settlements=one_loss)
    assert live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))["stopped"] is None and a.sent
    old = [st("KXXRPD-26DEC0510-T1", 0, 98.0, when="2026-12-05T16:00:00Z")] * 3   # before CRYPTO_LIVE_FROM
    a = FakeAuth(settlements=old)
    assert live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))["stopped"] is None


def test_results_use_kalshi_units():
    rows = live.crypto_results([st("KXXRPD-26DEC0710-T1", 10000, 98.0)], SINCE)   # won: $100 paid
    assert rows[0]["pnl"] == round(100 - 98.0 - 0.11, 2) and rows[0]["won"]


def test_yes_side_and_order_body_prices():
    import time as _t
    sent = {}

    class S:
        def request(self, method, url, params=None, json=None, headers=None, timeout=None):
            sent["body"] = json
            class R:
                status_code, content = 200, b"1"
                def json(self): return {"order": {"fill_count_fp": "100.00"}}
            return R()
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    pem = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()).decode()
    c = live.AuthClient(live.PROD, "kid", pem, session=S())
    o = c.buy("T", "no", 0.98, 100)
    assert sent["body"]["side"] == "ask" and sent["body"]["price"] == "0.0200" and o["filled"] == 100
    c.buy("T", "yes", 0.985, 100)
    assert sent["body"]["side"] == "bid" and sent["body"]["price"] == "0.9850"
    assert sent["body"]["expiration_time"] <= int(_t.time()) + live.ORDER_TTL


def test_from_env_requires_keys_and_start(monkeypatch):
    import pytest
    monkeypatch.setenv("LIVE_MODE", "off")
    monkeypatch.delenv("KALSHI_API_KEY_ID", raising=False)
    assert live.from_env()[1] is None
    assert live.title("off") == "🪙 Crypto (live trading OFF)"
    assert live.run("off", FakeAuth(), SINCE, [pick()], book([(0.98, 500)]))["placed"] == []
    monkeypatch.setenv("LIVE_MODE", "live")
    for k in ("KALSHI_API_KEY_ID", "KALSHI_PRIVATE_KEY", "CRYPTO_LIVE_FROM"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(live.LiveError):
        live.from_env()


def test_summary_title_and_crypto_equity(monkeypatch):
    from datetime import date
    monkeypatch.setenv("CRYPTO_START_EQUITY", "450")
    a = FakeAuth(settlements=[st("KXXRPD-26DEC0711-T1", 10000, 98.0)])
    lines = live.summary_lines("live", a, SINCE, date(2026, 12, 7))
    assert lines[0] == "🪙 Crypto" and not any("LIVE" in l for l in lines)
    assert "Crypto equity: $451.89 (start $450.00, +1.89)" in lines


def test_six_live_coins():
    assert live.SERIES == ("KXXRPD-", "KXDOGED-")
    assert live.LIVE_CONTRACTS == 300 and live.MAX_OPEN_COST == 600 and live.STOP_LOSS == 250


def test_manual_trades_count_rearm_keeps_equity_and_cap_follows_equity(monkeypatch):
    from datetime import date
    monkeypatch.setenv("CRYPTO_START_EQUITY", "700")
    # bot 100 + manual 300 on the same ETH market: one settlement, ~$392 lost
    big = [st("KXXRPD-26DEC0719-T0.7999", 0, 392.0, when="2026-12-08T00:00:00Z")]
    a = FakeAuth(settlements=big)
    r = live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))
    assert r["stopped"] and a.sent == []                        # -$392 > $250 stop
    monkeypatch.setenv("CRYPTO_STOP_FROM", "2026-12-08T00:30Z")  # re-armed after reviewing
    a = FakeAuth(settlements=big)
    r = live.run("live", a, SINCE, [pick()], book([(0.98, 500)]))
    assert r["stopped"] is None and len(a.sent) == 1
    assert abs(r["cap"] - (700 - 392.11)) < 0.01                 # spend cap = crypto equity, not $600
    lines = live.summary_lines("live", FakeAuth(settlements=big), SINCE, date(2026, 12, 8))
    assert "Crypto equity: $307.89 (start $700.00, -392.11)" in lines    # loss still in the equity
    assert "Room before stop: $250.00" in lines


def test_eth_loss_still_counted_after_eth_moved_to_paper(monkeypatch):
    from datetime import date
    monkeypatch.setenv("CRYPTO_START_EQUITY", "700")
    rows = [st("KXETHD-26DEC0719-T1444.99", 0, 392.0, when="2026-12-08T00:00:00Z"),
            st("KXXRPD-26DEC0718-T0.7599", 10000, 99.0, when="2026-12-07T23:00:00Z")]
    lines = live.summary_lines("live", FakeAuth(settlements=rows), SINCE, date(2026, 12, 8))
    assert any("2 trades · 1 losses" in l for l in lines)
    assert "Crypto equity: $308.78 (start $700.00, -391.22)" in lines
    assert not live.mine("KXHIGHNY-26DEC07-B60.5") and live.mine("KXBTCD-26DEC0719-T1")
