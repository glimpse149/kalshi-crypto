from datetime import date

from crypto_paper import ledger


class FakeAuth:
    def __init__(self, sets, fills, cash, pos):
        self.s, self.f, self.c, self.p = sets, fills, cash, pos
    def settlements(self): return self.s
    def fills(self, lo, hi): return [f for f in self.f if lo <= f["ts"] < hi]
    def balance(self): return self.c
    def positions(self): return self.p


def st(t, rev_cents, cost, when):
    return {"ticker": t, "revenue": rev_cents, "no_total_cost_dollars": f"{cost:.4f}",
            "yes_total_cost_dollars": "0.0000", "fee_cost": "0.1000", "settled_time": when}


def test_day_split_and_history(tmp_path):
    p = str(tmp_path / "l.csv")
    day = date(2026, 12, 21)                                   # ET day = 05:00Z Dec 21 .. 05:00Z Dec 22
    sets = [st("KXHIGHNY-26DEC21-B40.5", 3000, 29.4, "2026-12-21T15:00:00Z"),      # weather win  +0.50
            st("KXBTC15M-26DEC211930-30", 0, 50.0, "2026-12-22T00:45:00Z"),         # 15-min loss -50.10
            st("KXXRPD-26DEC2110-T0.6", 10000, 99.0, "2026-12-21T15:00:00Z"),       # hourly win  +0.90
            st("KXETHD-26DEC2201-T1", 0, 98.0, "2026-12-22T06:00:00Z")]             # next day: excluded
    fills = [{"order_id": "a", "count_fp": "30", "ts": 1798300000},
             {"order_id": "a", "count_fp": "20", "ts": 1798300001},
             {"order_id": "b", "count_fp": "100", "ts": 1798300002}]
    lo, hi = ledger.day_bounds(day)
    for f in fills: f["ts"] = lo + 3600
    pos = [{"ticker": "KXHIGHNY-26DEC22-B41.5", "position_fp": "-30", "market_exposure_dollars": "29.40"}]
    row = ledger.build_day(FakeAuth(sets, fills, 1000.0, pos), day)
    assert row["pnl_other"] == 0.5 and row["pnl_crypto"] == round(-50.1 + 0.9, 2)
    assert row["pnl_crypto_15m"] == -50.1 and row["pnl_crypto_hourly"] == 0.9
    assert row["settled"] == 3 and row["won"] == 2 and row["lost"] == 1
    assert row["orders"] == 2 and row["contracts"] == 150 and row["account_value"] == 1029.4
    rows = ledger.append(row, p)
    row2 = dict(row, date="2026-12-22", account_value=1050.0, pnl_total=20.6)
    rows = ledger.append(row2, p)
    assert rows[-1]["change_vs_prev_day"] == 20.6
    assert len(ledger.load(p)) == 2
    msg = ledger.message(rows[-1], rows)
    assert msg.splitlines() == [
        "📒 Daily ledger — Tue Dec 22", "Account balance: $1,050.00",
        "Day P&L: +$20.60  (15-min −$50.10 · hourly +$0.90 · other +$0.50)",
        "Settled: 3 (2 won / 1 lost) · Orders: 2 (150 contracts)", "Last 7 days: −$28.10"]
    assert "Last 30 days" in ledger.history_message(rows, date(2026, 12, 22))


def test_categories():
    assert ledger.category("KXHIGHDEN-26DEC08-B36.5") == "other"
    assert ledger.category("KXBTC15M-26DEC211930-30") == "crypto_15m"
    assert ledger.category("KXBTC-26DEC2119-B60150") == "crypto_hourly"
    assert ledger.category("KXNBAGAME-26DEC21-LAL") == "other"
