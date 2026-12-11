# Changelog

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
