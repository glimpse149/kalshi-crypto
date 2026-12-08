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
    monkeypatch.setitem(bot.RULES["B"], "enabled", True)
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


def test_paper_runs_variations_not_live_rule():
    assert bot.RULES["A"]["enabled"] is False and bot.RULES["B"]["enabled"] is False   # B is live money now
    on = [r for r, c in bot.RULES.items() if c.get("enabled", True)]
    assert on == ["B_COINS", "B_WIDE", "B_EXTRA", "B_T15", "B_AGAIN25", "B_AGAIN20", "B_AGAIN", "B_MAKER"]
    assert all(bot.RULES[r]["contracts"] == 100 for r in on)
    txt = bot.report_text([], datetime(2026, 12, 6).date())
    assert "B·coins" in txt and "B·maker" in txt and "Rule A" not in txt and "Rule B ·" not in txt


def test_extra_takes_the_strikes_live_skips(monkeypatch):
    now = 1_800_000_000
    get, levels = fake_api(now, {})
    monkeypatch.setattr(bot, "get", get)
    picks = bot.candidates("B_EXTRA", now)
    assert [p["ticker"] for p in picks] == ["X-T1"]                  # X-T2 (98c, riskiest) is the live one
    assert [p["ticker"] for p in bot.candidates("B", now)] == ["X-T2"]


def test_maker_rests_then_fills_only_on_trade_through(tmp_path, monkeypatch):
    now = 1_800_000_000
    get, _ = fake_api(now, {"X-T1": "no", "X-T2": "no"})
    trades = {"X-T1": [{"yes_price_dollars": "0.0300", "count_fp": "60"},     # YES at 3c: through our NO@98c
                       {"yes_price_dollars": "0.0300", "count_fp": "80"}]}

    def get2(path, params=None):
        if path == "/markets/trades":
            return {"trades": trades.get(params["ticker"], []), "cursor": ""}
        return get(path, params)
    monkeypatch.setattr(bot, "get", get2)
    monkeypatch.setitem(bot.RULES["B_MAKER"], "pick", None)          # take both, to test both cases
    picks = bot.candidates("B_MAKER", now)
    by = {p["ticker"]: p for p in picks}
    assert by["X-T1"]["quoted"] == 0.98 and by["X-T2"]["quoted"] == 0.97   # NO bid = 1 - YES ask
    rows = bot.enter(picks, now, set())
    assert all(r["status"] == "resting" for r in rows)
    trades["X-T2"] = [{"yes_price_dollars": "0.0300", "count_fp": "500"}]      # 3c = exactly our 97c NO: not through
    bot.settle(rows, now + 3700)
    by = {r["ticker"]: r for r in rows}
    assert by["X-T1"]["contracts"] == 100 and by["X-T1"]["result"] == "won"
    assert by["X-T1"]["pnl"] == round(100 * 0.02 - 0.04, 4)               # 100 x 2c minus maker fee
    assert by["X-T2"]["status"] == "nofill"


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


def test_slots_and_t15_rule():
    assert [bot.slot_for(m) for m in (30, 28.5, 31.9, 25, 20, 15, 13)] == [30, 30, 30, 25, 20, 15, 15]
    assert bot.slot_for(5) is None and bot.slot_for(45) is None and bot.slot_for(10) is None
    t15 = bot.RULES["B_T15"]
    assert t15["mins"] == 15 and t15["lo"] == bot.RULES["B"]["lo"]
    assert {r: c["mins"] for r, c in bot.RULES.items() if c.get("mins", 30) != 30} == \
        {"B_T15": 15, "B_AGAIN25": 25, "B_AGAIN20": 20, "B_AGAIN": 15}


def test_again_buys_more_only_when_live_pick_dipped(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(bot, "STATE", str(tmp_path / "s.json"))
    now = 1_800_000_000
    close = now + 15 * 60
    json.dump({"b_picks": [
        {"coin": "XRP", "event": "E1", "ticker": "X-DIP", "bracket": "", "side": "yes", "close": close},
        {"coin": "DOGE", "event": "E2", "ticker": "D-OK", "bracket": "", "side": "no", "close": close},
        {"coin": "XRP", "event": "E0", "ticker": "X-OLD", "bracket": "", "side": "yes", "close": now - 60}]},
        open(bot.STATE, "w"))
    mk = {"X-DIP": {"yes_bid_dollars": "0.84", "yes_ask_dollars": "0.87"},        # YES ask 87c: in 70-90 band
          "D-OK": {"yes_bid_dollars": "0.01", "yes_ask_dollars": "0.02"}}         # NO ask 99c: no dip
    monkeypatch.setattr(bot, "get", lambda path, params=None: {"market": mk[path.split("/")[2]]})
    monkeypatch.setattr(bot, "ask_levels", lambda t, side: [(0.87, 60), (0.89, 100), (0.91, 500)])
    picks = bot.candidates("B_AGAIN", now)
    assert [(p["ticker"], p["quoted"]) for p in picks] == [("X-DIP", 0.87)]
    row = bot.enter(picks, now, set())[0]
    assert row["contracts"] == 100 and abs(row["price"] - (60 * 0.87 + 40 * 0.89) / 100) < 1e-9   # never above 90c


def test_extra_covers_six_coins_and_coins_rule_is_paper_100():
    assert bot.RULES["B_EXTRA"]["series"] == ["KXXRPD", "KXDOGED", "KXBTCD", "KXETHD", "KXSOLD", "KXBNBD"]
    assert bot.RULES["B_COINS"]["series"] == ["KXBTCD", "KXETHD", "KXSOLD", "KXBNBD"]
    assert bot.RULES["B_COINS"]["contracts"] == 100 and bot.RULES["B"]["series"] == ["KXXRPD", "KXDOGED"]
