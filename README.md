# kalshi-crypto

**Paper-trading** bot for Kalshi crypto markets. It reads public Kalshi prices, logs simulated trades,
and sends a daily summary to the *updates* Telegram bot. It never places orders and needs no Kalshi API key.

Rules come from the Nov 30, 2026 strategy search: about 25,000 variations tested on 21 days of every
15-minute and hourly crypto market, then checked on 16 earlier days the search never saw.
Full write-up is in the KALSHI project (`crypto_strategy_search_v1.md`).

| Rule | Market | When | What | Backtest (10 contracts) |
|---|---|---|---|---|
| ~~A~~ (off) | HYPE hourly ranges (`KXHYPE`) | ~30 min before the hour closes | buy YES on every bracket priced 5–20¢ | **turned off Dec 6**: −$232 in 5 days live; backtest edge was look-ahead bias |
| **B** | XRP + DOGE hourly above/below (`KXXRPD`, `KXDOGED`) | ~30 min before close | buy the favorite at 97–99.5¢, one per coin per hour | weak: flat on holdout, watch only |

## How it trades (paper)
- Rule B tries for up to **100 contracts** per trade, filled by walking the **live order book**: you pay the real asks, plus the Kalshi taker fee.
  If fewer than 10 are available inside the price band, it takes what's there and logs the real size. If there are none, it logs `nofill`.
  (The backtest assumed 10 always fill, so the real fill sizes are part of what this bot is testing.)
- Hold to settlement. Each market is entered at most once.

## Schedule
- `.github/workflows/crypto-paper.yml` runs hourly. Main trigger: **cron-job.org at :28** every hour. Backup: GitHub schedule at :18.
  The bot waits until :30 if it starts early, enters only between :22 and :36, and otherwise just settles finished trades.
- Daily Telegram summary on the first run after 9pm ET. Manual run: Actions → crypto paper → Run workflow → mode `report`.

## Files
- `crypto_paper/bot.py`: the bot (`python -m crypto_paper.bot run | report | dry`)
- `crypto_paper/trades.csv`: every paper trade (created on first run)
- `research/`: the backtest and strategy-search scripts

## Secrets (Settings → Secrets and variables → Actions)
`UPDATES_TELEGRAM_BOT_TOKEN`, `UPDATES_TELEGRAM_CHAT_ID`: same values as in kalshi-sports-dip.

## Real money (Rule B only) — `crypto_paper/live.py`
Off unless the repository **variable** `LIVE_MODE` is `demo` or `live`. The paper bot keeps running next to it.
- **100 contracts** per trade, only at 97–99¢, only what the order book offers (limit order, expires in 60s).
- One position per coin per hour. Crypto money in open positions is capped at **$450**, so the weather bot's $1,100 stays free.
- **Stop:** no new orders once crypto P&L since `CRYPTO_LIVE_FROM` is **−$180** (about 2 losses). It counts only
  KXXRPD/KXDOGED settlements. To re-arm after reviewing, set `CRYPTO_LIVE_FROM` to the current date/time.
- Telegram: a message for each order, an alert for any error or stop, and a live section in the 9pm summary.

Setup: secrets `KALSHI_API_KEY_ID` + `KALSHI_PRIVATE_KEY` (same as kalshi-weather); variables
`CRYPTO_LIVE_FROM` (e.g. `2026-12-06T16:00Z`) and `LIVE_MODE`. Test the keys first: Actions → Run workflow → mode `check`.

## Paper variations of Rule B (since Dec 6, 2026)
Rule B itself trades real money, so its paper copy is off. Paper now tests 4 changes to it, 100 contracts each:

| Rule id | What changes vs. live Rule B | Question it answers |
|---|---|---|
| `B_COINS` | same rule on BTC, ETH, SOL, BNB, NEAR, TON, ZEC | more trades per hour? |
| `B_WIDE` | XRP/DOGE favorite at 95–97¢ | bigger profit per win worth the risk? |
| `B_EXTRA` | XRP/DOGE: the other 97–99.5¢ strikes (not the live one) | more volume per hour? |
| `B_AGAIN25` / `B_AGAIN20` / `B_AGAIN` | at :35 / :40 / :45, buy 100 more of the live XRP/DOGE pick if its price dipped to 70–90¢ (dip backtest: :35 −$250, :40 +$56, :45 +$463 over 37 days) | does buying the dip pay, and when to check? |
| `B_MAKER` | XRP/DOGE: resting buy at the bid (96–98.5¢) instead of paying the ask; filled only if trades print through it before close, maker fee 0.0175 | ~1¢ more per contract, and how often it fills? |
