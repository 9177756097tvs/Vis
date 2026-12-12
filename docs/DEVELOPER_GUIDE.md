# Developer guide: how Vis is built and how to change it safely

## Design principles

1. **One file, standard library.** `vis.py` uses only the Python standard library, so it runs on any Python 3.10+. The model is
   plain JSON trees evaluated in pure Python. scikit-learn, numpy and pandas are only used for retraining and research.
2. **Research and live share the maths.** `vis_engine.py` (vectorised, numpy/pandas) and `setup()` in `vis.py` (plain Python) compute
   the same 23 features. Any change to one must be made to the other, and the replay test must pass.
3. **Exchange-agnostic core.** The `Bot` class never calls an exchange directly; it talks to an adapter. Market data always comes
   from Bybit's public API (`Bybit` class, no keys), whichever exchange trades.
4. **Crash-safe state.** Everything the bot must remember lives in `vis_data/state.json`, written atomically after each change.
   After a restart the bot re-reads it, checks the exchange, and carries on managing open trades.

## Files

| File | Role |
|---|---|
| `vis.py` | settings · `Model` (JSON trees, hot reload) · `setup()` (features + score) · `Bybit` (public data + demo trading) · `Lighter` (real-money adapter via `lighter-sdk`) · `Candles` (rolling 5-min cache) · `Bot` (scan, orders, trade management, Telegram, reports) · command line |
| `vis_engine.py` | research engine: builds every setup and its R result from 5-min candles (`build`, `run`) |
| `vis_retrain.py` | data download (Binance archive) → setups → train → gates → swap → Telegram |
| `vis_model.json` | `features`, `base`, `trees` (`[feature, threshold, missing_left, left, right, leaf_value]`, `-1` = leaf), `threshold`, `version`, `trained_rows`, `trained_until` |
| `research/backtest.py` | walk-forward backtest with account simulation |
| `deploy/` | installer, `vis.service`, `vis-retrain.service`, `vis-retrain.timer` |

### Runtime files (in `vis_data/`, never committed)

| File | Content |
|---|---|
| `state.json` | trades (PENDING / OPEN), exchange, paused, realised P&L, fees, day counts, Telegram offset, last scan, last report |
| `trades.csv` | every closed trade (exchange, coin, side, entry, exit, R, $ P&L, fees, outcome, times) |
| `signals.csv` | every setup that scored ≥ threshold: `ORDER PLACED` or `SKIP: <reason>` |
| `events.log` | today's log; rotated into `logs/events-<date>.log` daily and deleted after 30 days |

## The main loop (`Bot.tick`, about every 2 seconds)

```
new 5-minute candle (3 s after the mark)?  ->  on_bar():
      update candles for 25 coins + BTC, hot-reload the model if the file changed
      end_pending()     cancel entry orders from the previous candle that did not fill
      manage_open()     trailing stop at the candle close, 8-hour limit
      scan()            score both sides per coin -> try_place() for the best side >= threshold
                        (skipped if prices arrived more than 90 s late)
otherwise:
      client-side entry triggers (Lighter "client" mode only)
      every 10-20 s: light_check() (fills, stops hit, positions closed)
                     maybe_daily() (09:00 IST report + log rotation)
                     telegram_commands()
```

## Exchange adapter interface

To add an exchange (Binance, Hyperliquid, …), write a class with these members and register it in `make_exchange()`:

| Member | Must do |
|---|---|
| `name`, `label`, `virtual` | id string, display name, `True` if the balance is virtual (demo) |
| `markets(coins)` | → `({coin: {sym, data_sym, qty_step, min_qty, tick, min_notional, max_lev, factor…}}, missing_coins)` |
| `balance()` | real account value in USD, or `None` for virtual accounts |
| `positions(mk)` | → `{coin: {side, size, entry}}` for open positions |
| `set_leverage(m, x)` | set leverage (may be a no-op) |
| `place_entry(t, m, market_now)` | stop-entry at `t['entry']` for one candle, or a market order |
| `entry_state(t, m, pos)` | → `"filled"`, `"waiting"`, `"filled_and_closed"` or `"gone"` for the entry order |
| `cancel_entry(t, m)` | cancel the waiting entry |
| `protect(t, m, p)` | place the stop-loss (reduce-only) right after a fill |
| `move_stop(t, m, price)` | move the stop (trailing) |
| `close(t, m, p)` | close at market (time limit, `/closeall`) |
| `cleanup(t, m)` | remove leftover orders for a finished trade |
| `fills(t, m)` | executions for this trade (price, qty, fee, time), used for exact P&L |
| `poll(t, m)` | client-side triggers (no-op if the exchange holds stop orders) |
| `shutdown()` | optional: close network sessions |

Quantities and prices pass through `fmt_qty` / `fmt_price` with the market's step and tick. If an exchange quotes a coin per
1,000 units, set `factor` and convert, as the `Lighter` class does.

## Tests to run before every release

| Test | How | Pass when |
|---|---|---|
| Syntax | `python3 -m py_compile vis.py vis_engine.py vis_retrain.py` | no output |
| Live data + model | `vis.py check` | 25 of 25 coins, scores printed |
| Feature replay | score a random sample of research setups with `setup()` and compare with the engine's features and the scikit-learn model | score difference ≈ 0 (`bbw_pct` may differ by <1% on ties) |
| Simulated exchange | run `Bot` against a fake adapter that fills from historical candles, with the clock mocked | the same trades as the research engine for the same days |
| Demo keys | `vis.py selftest` | "All tests passed." |
| Lighter | `vis.py lightertest 1`, `2`, `3` | each step passes |
| Retraining | `vis_retrain.py --dry` | "dry run OK", plus the last-3-months line |

The reference project ran the replay on 600 setups (score difference 0.00) and the mock exchange on two periods
(29 Aug 2026, 3 days: all 11 research trades reproduced; 21 Aug 2026, 2 days: 2 of 2).

## Rules for changes

- **Strategy numbers** (box 36, stop at the middle, 0.2% minimum, trail 1R after +1R, 8 hours, threshold 0.6, 23 features) are what
  the backtest tested. Change them only with a new walk-forward backtest (`research/backtest.py`) that supports the change, and
  then retrain the model so the features and the targets match.
- **Never break `state.json`.** Add keys with defaults (`state.get("x", default)`); do not rename or remove existing ones. A
  running bot with open trades must survive an upgrade.
- Keep every Telegram command and message, `trades.csv` columns, and the `check / selftest / lightertest / run / report / telegram` commands.
- Real-money changes go through the demo first, then `lightertest` 1-2-3, then small size.

## Tried and rejected (do not repeat without a new reason)

| Idea | Result |
|---|---|
| Grid trading on Vis signals (with-trend, reverse and neutral grids) | worse than plain trades everywhere; reverse and neutral grids blew up on strong breakouts |
| Fixed model, never retrained | lost 23-41% in 2021 when tested on unseen years; walk-forward retraining fixed this |
| BTC 200-day trend filter (longs only above, shorts only below) | cut profit more than risk; shorts also made money in bull markets |
| Trading at Bybit / Binance fees with real money | edge mostly eaten by fees: losing years in 2023-24, 39% deepest dip |
| Longs only | $2,000 → $3,834 on Lighter: positive but weak. Longs + shorts is clearly better |
| Gold, silver, oil, US500, US100, forex (11 years, 1-minute) | no edge: 7 trades in 11 years at score ≥ 0.6; at ≥ 0.3 $2,000 → $1,708, 36% dip |
| Trading the 14 extra Lighter coins | 14 coins alone $2,000 → $2,607; with all 39 the gain vanishes at 0.06–0.10% slippage. They are used for training only |

## Ideas worth testing next

- Per-coin or per-volatility risk scaling; dropping coins that keep losing (ARB, ALGO, ONDO were negative in the test, but samples are small).
- A second box length (for example 6 hours) as an extra feature set.
- Funding-rate and open-interest features (needs another data source).
- Other zero- or low-fee venues as adapters.
