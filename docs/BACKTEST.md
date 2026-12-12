# Backtest results and method

All numbers are **hypothetical and simulated**. Past performance does not guarantee future results.
The full illustrated report is [Vis_Report.pdf](Vis_Report.pdf).

## Method (reference test)

| Item | Detail |
|---|---|
| Data | Binance USD-M futures, **1-minute candles**, Jan 2020 – Dec 2026, 25 coins, 77.5 million candles, checked (0 bad candles) |
| Signals | found on 5-minute candles, exactly as the live bot does |
| Exits | simulated on **1-minute candles**: stop, trailing stop, 8-hour limit. When a candle touches both a stop and a better level, the stop is assumed to come first |
| Walk-forward | 24 quarterly models, 2021 Q1 – 2026 Q4. Each one was trained only on setups that had closed before its quarter began, then traded that quarter blind |
| Account | $2,000, compounding, 0.5% risk per trade, max 10 open, one per coin, margin ≤ 80%, leverage ≤ 20× |
| Costs per side | Lighter 0% + 0.03% slippage · Binance 0.05% + 0.02% · Bybit 0.055% + 0.02% (taker on both entry and exit) |
| Not modelled | funding payments, market impact at large size, outages, order rejections |

## Headline (Jan 2021 – Dec 2026)

| | Lighter | Binance | Bybit |
|---|---:|---:|---:|
| End balance from $2,000 | **$36,565** | $7,142 | $5,741 |
| Growth per year | 63% | 24% | 19% |
| Deepest dip | 16% | 34% | 39% |
| Longest time without a new high | 343 days | 1,126 days | 1,196 days |
| Trades | 2,353 | 2,388 | 2,388 |
| Winners | 54% | 50% | 49% |
| Average trade after costs | +0.26R | +0.12R | +0.10R |
| Profit factor | 1.61 | 1.22 | 1.17 |
| Losing months | 23 of 71 | 32 of 71 | 33 of 71 |
| Best / worst month | +33% / -8% | +26% / -10% | +25% / -10% |

## Year by year

| Year | Trades | Win | Lighter return | Lighter dip | Binance return | Bybit return |
|---|---:|---:|---:|---:|---:|---:|
| 2021 | 767 | 56% | **+161%** | 16% | +68% | +60% |
| 2022 | 500 | 53% | **+100%** | 7% | +33% | +27% |
| 2023 | 457 | 53% | **+37%** | 13% | -10% | -15% |
| 2024 | 253 | 51% | **-3%** | 10% | -20% | -22% |
| 2025 | 135 | 58% | **+44%** | 9% | +31% | +30% |
| 2026* | 241 | 55% | **+84%** | 13% | +69% | +65% |

\*2026 runs to 8 December.

## Longs and shorts (Lighter)

| | Trades | Win | Average | Profit |
|---|---:|---:|---:|---:|
| Shorts | 1,555 | 56% | +0.31R | $32,061 |
| Longs | 798 | 52% | +0.17R | $2,504 |

## Is it luck?

After roughly 100 ideas were tried during research, the deflated Sharpe ratio estimates the probability that a result is real.
Walk-forward longs + shorts with Lighter costs: **Sharpe 1.9 per year, 91% probability**. It is the only version above 90%. With Bybit
or Binance fees the same signals score under 10%.

## Out-of-sample check from the production server

The December 2026 retraining dry runs trained on everything except the last 91 days. On those 91 days, the setups they picked
made **52 trades, +1.43R on average after Lighter costs** (v2, 25 coins) and **48 trades, +1.43R** on the 25 traded coins
(v2.1, learning from 39 coins, 12 Dec 2026).

## Learning from more coins (v2.1)

Adding 14 Lighter coins as training-only examples: $2,000 → **$39,251**, deepest dip **13.7%**, 20 of 70 losing months
(v2: $36,565, 15.9%, 23 of 71). Details in [RETRAINING.md](RETRAINING.md).

## Traditional markets (rejected)

The same method was tested on gold, silver, WTI and Brent oil, US500, US100 and 7 forex pairs (HistData 1-minute, 2015 – Nov 2026,
walk-forward). At score ≥ 0.6 it found only 7 trades in 11 years. Even at score ≥ 0.3, $2,000 ended at $1,708 for all markets
(dip 36%): metals $927, forex $1,852, indices $2,366, oil $3,377 (mostly from 2020). With exchange fees it loses heavily.
Vis stays crypto-only.

## Reproduce it yourself: `research/backtest.py`

The script in this repository runs the same walk-forward process (quarterly models, every breakout scored, one trade per coin,
compounding account, exchange costs) on **5-minute candles** that it downloads for free from data.binance.vision.

```bash
./venv/bin/python research/backtest.py --download   # first time only
./venv/bin/python research/backtest.py --venue lighter
```

Results from the script (Dec 2026 data):

| Costs | End balance | Deepest dip | Trades |
|---|---:|---:|---:|
| Lighter | $81,584 | 9% | 2,363 |
| Binance | $15,306 | 13% | 2,363 |
| Bybit | $12,413 | 14% | 2,363 |

The script finds the same trades as the reference test (2,363 against 2,353), but its results are **much more optimistic**. With only 5-minute
candles it cannot see what happened *inside* a candle, for example whether price fell back to the stop right after the entry filled,
so it gives the trade the benefit of the doubt more often. The
1-minute reference test resolves this and is the figure to plan with. The gap is a reminder that exit modelling matters as much as the signal.
Use the script to compare *changes* (a new feature, a different threshold) against its own baseline, not to predict returns.
