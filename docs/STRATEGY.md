# Vis strategy specification

This is the complete rule set, with enough detail to rebuild Vis from scratch. The source of truth is `vis.py`
(live) and `vis_engine.py` (research). Both compute the same features; a replay test checks that they agree.

## 1. Universe and data

| Item | Value |
|---|---|
| Coins (25) | BTC ETH SOL XRP BNB DOGE LINK AAVE NEAR PEPE SUI TAO BCH XLM ARB ICP UNI ONDO AVAX ADA DOT TRX ALGO LTC CRV |
| Instrument | USDT-margined perpetual futures (`1000PEPEUSDT` for PEPE) |
| Candles | 5-minute, closed candles only. The live bot reads Bybit's public market data for every exchange |
| History needed | 2,300 candles per coin (8 days) |
| Training data | Binance USD-M 5-minute archive (data.binance.vision), Jan 2020 → yesterday, for the 25 coins plus 14 training-only coins (ZEC HYPE LIT XMR VVV GRAM ENA STRK ZRO WLFI TRUMP MON PUMP XPL; v2.1). Volume is scaled to Bybit's level per coin (`RATIO` in `vis_retrain.py`; 0.37 for the extra coins), because the live bot reads Bybit volume |

## 2. The box

At the start of each new 5-minute candle *i*, the **box** is the previous 36 closed candles (3 hours):

- `box_high` = highest high, `box_low` = lowest low, `box_mid` = (high + low) / 2
- `ATR` = mean 5-minute true range over the last 288 candles (24 hours), known before candle *i*

A **long setup** is a trade above `box_high`; a **short setup** is a trade below `box_low`.

## 3. The 23 features (all from data before candle *i*)

| Feature | Meaning (written for longs; shorts are mirrored) |
|---|---|
| `height` | box height / ATR |
| `h12` | 12-hour range / ATR |
| `bbw_pct` | 20-candle Bollinger width percentile over the last 7 days (low = compressed) |
| `vol_1h` | last-hour volume / 7-day average hourly volume |
| `vol_build` | volume inside the box / volume in the 36 candles before it |
| `touches` | candles in the box whose high came within 0.15 ATR of the breakout edge |
| `slope` | slope of the box lows (rising floor), in ATR per candle |
| `pos_close` | where the last close sits inside the box (1 = at the breakout edge) |
| `room24` | distance from the edge to the 24-hour extreme, in ATR (space to run) |
| `r1h`, `r4h`, `r24` | coin return over 1 h, 4 h, 24 h (sign-adjusted for side) |
| `btc1h`, `btc24` | Bitcoin return over 1 h and 24 h (sign-adjusted) |
| `rs24` | coin 24-hour return minus Bitcoin's (relative strength) |
| `atr_pct` | ATR as % of price |
| `pos7d` | position of price inside the 7-day range |
| `gap` | how far past the edge the entry is, in ATR (0 for a stop order at the edge) |
| `risk_pct` | distance entry → stop as % of entry |
| `turnover_24h` | 24-hour traded value (Bybit-scaled) |
| `hour`, `dow` | UTC hour and day of week |
| `side` | +1 long, −1 short |

## 4. The model

- `HistGradientBoostingRegressor` (scikit-learn): `max_iter=200, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=400, l2_regularization=1.0, random_state=0`, early stopping on by default.
- **Target:** the trade's result in R before costs, clipped to [−1.5, 6]. 1R = the distance from entry to stop.
- **Training set:** every setup since Jan 2020, from the research engine, taking one trade per coin at a time (about 410,000 setups in Dec 2026).
- **Score** = predicted R. **Threshold 0.6**: only setups the model expects to earn at least 0.6R before costs. This is typically well under 1% of setups.
- Exported as JSON trees (`vis_model.json`) and evaluated in plain Python by the bot. No scikit-learn is needed at run time.

## 5. Entry

Every 5 minutes, for each coin without an open trade or waiting order:

1. Score both sides with the entry at the box edge.
2. Take the side with the higher score if it is ≥ 0.6.
3. Skip if the stop distance (edge → box middle) is less than **0.2%** of price.
4. Place a **stop-entry order at the box edge**, valid for this one 5-minute candle; cancel it if it has not filled by the candle's close.
5. If the price is already beyond the edge, the setup is re-scored with the current price as the entry (so `gap` and `risk_pct` change). If it still scores ≥ 0.6, a market order is used.

## 6. Exit

| Rule | Detail |
|---|---|
| Stop-loss | `box_mid`, placed on the exchange right after the fill |
| Trailing stop | after the best price reaches +1R, the stop moves to 1R behind the best price, checked at each 5-minute close and only ever forward |
| Time limit | 96 candles (8 hours): close at market |
| Target | none; winners are left to run until the trailing stop is hit |

## 7. Position sizing and limits

| Item | Value |
|---|---|
| Risk per trade | 0.5% of balance: risk $ / stop distance = position size |
| Balance on Bybit demo | virtual $2,000 + realised profit (compounding), independent of the demo account's large balance |
| Balance on Lighter | the real account value, read before every order |
| Leverage | min(20, the coin's maximum, 1 / (1.5 × stop %)), so liquidation is always well beyond the stop |
| Margin cap | all open margin ≤ 80% of balance |
| Max open | 10 filled trades; 25 trades plus waiting orders; one per coin |
| Mini mode (Lighter, balance < $200) | if 0.5% risk is below the $10 minimum order, use the minimum (×1.05) as long as that risks ≤ 3% of balance; max 3 open |

## 8. Costs assumed in testing

| Exchange | Maker | Taker | Slippage per side |
|---|---:|---:|---:|
| Lighter (standard account) | 0% | 0% | 0.03% |
| Binance | 0.02% | 0.05% | 0.02% |
| Bybit | 0.02% | 0.055% | 0.02% |

Entries are stop orders and exits are stops or market orders, so both sides of a trade pay taker fees.

## 9. Retraining

Quarterly, by `vis_retrain.py`, with the same settings as above. Safety gates: the new training set must have at least 90% as many
setups as the last one, and on the last 91 days the new model's trade share must be within ×⅓ to ×3 of the current model's.
The previous model is kept as `vis_model_prev.json`.
