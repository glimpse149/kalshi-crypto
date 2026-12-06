from datetime import datetime, timezone

from crypto_paper import bot


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def fake_api(now, results):
    close = now + 30 * 60

    def get(path, params=None):
        if path == "/events":
            s = params["series_ticker"]
            if s == "KXHYPE":
                ms = [  # in band (12c), in band (6c), too cheap (2c), too pricey (40c)
                    {"ticker": "H-B1", "yes_bid_dollars": "0.10", "yes_ask_dollars": "0.12"},
                    {"ticker": "H-B2", "yes_bid_dollars": "0.04", "yes_ask_dollars": "0.06"},
                    {"ticker": "H-B3", "yes_bid_dollars": "0.00", "yes_ask_dollars": "0.02"},
                    {"ticker": "H-B4", "yes_bid_dollars": "0.38", "yes_ask_dollars": "0.40"},
                ]
            elif s == "KXXRPD":
                ms = [  # favorites: NO at 98c (riskiest), NO at 99c, YES at 99.6c (too high)
                    {"ticker": "X-T1", "yes_bid_dollars": "0.01", "yes_ask_dollars": "0.02", "no_ask_dollars": "0.99"},
                    {"ticker": "X-T2", "yes_bid_dollars": "0.02", "yes_ask_dollars": "0.03", "no_ask_dollars": "0.98"},
                    {"ticker": "X-T3", "yes_bid_dollars": "0.99", "yes_ask_dollars": "0.996"},
                ]
            else:
                return {"events": []}
            for m in ms:
                m.update(close_time=iso(close), open_time=iso(close - 3600))
            return {"events": [{"event_ticker": s + "-EV", "markets": ms}]}
        if path.startswith("/markets/"):
            t = path.split("/")[2]
            return {"market": {"ticker": t, "result": results.get(t, "")}}
        raise AssertionError(path)

    def levels(ticker, side):
        return {"H-B1": [(0.12, 4), (0.13, 100)], "H-B2": [(0.06, 3)],
                "X-T2": [(0.98, 50)], "X-T1": [(0.99, 50)]}.get(ticker, [])
    return get, levels


def test_full_cycle(tmp_path, monkeypatch):
    monkeypatch.setitem(bot.RULES["A"], "enabled", True)
    monkeypatch.setitem(bot.RULES["A"], "contracts", 10)
    monkeypatch.setitem(bot.RULES["B"], "contracts", 10)
    monkeypatch.setattr(bot, "TRADES", str(tmp_path / "t.csv"))
    monkeypatch.setattr(bot, "STATE", str(tmp_path / "s.json"))
    now = 1_800_000_000
    get, levels = fake_api(now, {"H-B1": "yes", "H-B2": "no", "X-T2": "no"})
    monkeypatch.setattr(bot, "get", get)
    monkeypatch.setattr(bot, "ask_levels", levels)

    picks = bot.candidates("A", now) + bot.candidates("B", now)
    assert sorted(p["ticker"] for p in picks) == ["H-B1", "H-B2", "X-T2"]   # one XRP pick, the riskiest
    rows = bot.enter(picks, now, set())
    by = {r["ticker"]: r for r in rows}
    assert by["H-B1"]["contracts"] == 10 and abs(by["H-B1"]["price"] - (4 * 0.12 + 6 * 0.13) / 10) < 1e-9
    assert by["H-B2"]["contracts"] == 3                                      # partial fill kept
    assert by["X-T2"]["side"] == "no" and by["X-T2"]["price"] == 0.98

    # no double entry on a second run in the same hour
    assert bot.enter(picks, now, {(r["rule"], r["ticker"]) for r in rows}) == []

    bot.save(rows)
    rows = bot.load()
    assert bot.settle(rows, now + 3700) == 3
    by = {r["ticker"]: r for r in rows}
    assert by["H-B1"]["result"] == "won" and by["H-B1"]["pnl"] > 8          # paid ~$1.26, got $10
    assert by["H-B2"]["result"] == "lost"
    assert by["X-T2"]["result"] == "won" and 0 < by["X-T2"]["pnl"] < 0.2    # 10 x 2c minus fee
    bot.save(rows)
    txt = bot.report_text(bot.load(), datetime.fromtimestamp(now + 3600, bot.ET).date())
    assert "Rule A" in txt and "Rule B" in txt and "All-time" in txt


def test_fee_matches_kalshi():
    assert bot.fee(0.98, 10) == 0.02
    assert bot.fee(0.12, 10) == 0.08


def test_rule_a_off_and_b_sizes_up():
    assert bot.RULES["A"]["enabled"] is False
    assert bot.RULES["B"]["enabled"] is True and bot.RULES["B"]["contracts"] == 100
    txt = bot.report_text([], datetime(2026, 12, 6).date())
    assert "Rule B" in txt and "Rule A" not in txt


def test_live_messages_go_to_weather_bot(monkeypatch):
    sent = []

    class R:
        def raise_for_status(self): pass
    monkeypatch.setattr(bot.requests, "post", lambda url, json, timeout: sent.append((url, json["chat_id"])) or R())
    monkeypatch.setenv("UPDATES_TELEGRAM_BOT_TOKEN", "UPD"); monkeypatch.setenv("UPDATES_TELEGRAM_CHAT_ID", "1")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False); monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    bot.send("x", live=True)                       # weather bot not set -> falls back to updates
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "WX"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "2")
    bot.send("paper")
    bot.send("live", live=True)
    assert sent == [("https://api.telegram.org/botUPD/sendMessage", "1"),
                    ("https://api.telegram.org/botUPD/sendMessage", "1"),
                    ("https://api.telegram.org/botWX/sendMessage", "2")]
