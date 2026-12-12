# Changelog

## v2.1 - 12 December 2026
- Retraining now **learns from 39 coins but trades the same 25**. `vis_retrain.py` also downloads 14 extra Lighter coins
  (ZEC HYPE LIT XMR VVV GRAM ENA STRK ZRO WLFI TRUMP MON PUMP XPL) and uses them only as extra training examples.
  Walk-forward test, Jan 2021 – Dec 2026, Lighter costs, $2,000: **$39,251, deepest dip 13.7%, 20 of 70 losing months**,
  against $36,565 / 15.9% / 23 of 71 when learning from the 25 alone.
- Each coin is built in a short-lived helper process, so memory stays flat on a 1 GB server (about 300 MB plus swap, about 1 hour).
- Model versions are now `v2.1-<date>`; the model file records `coins_trained: 39`.
- The 91-day check and the trade-share safety gate look only at the 25 coins the bot trades.
- The `vis_model.json` in this repository is still the v2 model (25 coins); the first retrain (or `--dry` plus a manual swap) makes a v2.1 model.

## v2 - December 2026 (first public release)
- Longs **and** shorts: both sides are scored at every 5-minute candle and the better one is traded if it scores at least 0.6.
- New model trained on about 410,000 setups (Jan 2020 – Dec 2026), with volume scaled to Bybit's level.
- Fully automatic quarterly retraining with safety gates, model hot-reload, `/model rollback`.
- Lighter connector (real money): balance-based sizing, mini mode for small accounts, 3-step key test, `/switch` from Telegram.
- Telegram: fill / trailing / close messages, daily report with a trades file, `/scan`, `/closeall YES`.
- Logs rotate daily and are deleted after 30 days.
- Clean shutdown of the Lighter connection (no "Unclosed client session" warnings).

## v1 - December 2026 (private)
- First version: shorts only, Bybit demo. A 7-year test showed the fixed (never retrained) v1 model lost 23–41% in 2021,
  which led to walk-forward testing and quarterly retraining in v2.
