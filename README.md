<div align="center">

# Vis

### A self-learning crypto breakout bot that trades both directions and retrains itself every quarter.

![Python](https://img.shields.io/badge/python-3.10%2B-1f6feb) ![License: MIT](https://img.shields.io/badge/license-MIT-2ea043) ![Exchanges](https://img.shields.io/badge/exchanges-Bybit%20demo%20%C2%B7%20Lighter-8250df) ![Status](https://img.shields.io/badge/status-forward--testing-d29922)

</div>

---

Markets go quiet before they move. **Vis** watches 25 of the most liquid crypto perpetual futures and waits for the
quiet part: a coin that has been coiling inside a tight three-hour range. When the price breaks out of that range, up or down,
a machine-learning model decides in milliseconds whether this breakout is one worth taking. Most are not, and Vis skips
**more than 99%** of them. The few it takes get a hard stop-loss, a trailing stop that locks in profit as the move runs, and an 8-hour time limit.

Every three months Vis downloads fresh market data, retrains its own model, runs safety checks on the new model, and
swaps it in with no human involved. If anything looks wrong it keeps the old model and tells you on Telegram.

It runs 24/7 on a small Linux server (1 GB of RAM is enough), on the free **Bybit demo** account or with real money on
**Lighter**, a zero-fee exchange. You control it from your phone with Telegram.

<div align="center">

| 7 years of 1-minute data | Walk-forward test, 2021 → 2026 | Deepest dip | Trades | Luck test |
|:---:|:---:|:---:|:---:|:---:|
| **77.5 million candles** | **$2,000 → $36,565** on Lighter | **16%** | **2,353** (54% winners) | **91%** confident it is real |

<sub>Hypothetical, simulated results, every trade made by a model that had never seen that period. Costs included. Past performance does not guarantee future results. Details: <a href="docs/BACKTEST.md">docs/BACKTEST.md</a>.</sub>

![Vis walk-forward equity](assets/equity.png)

</div>

## Why Vis is different

- **It learns, and it keeps learning.** A gradient-boosted model reads 23 measurements of every setup (how tight the range is, volume build-up, how often the edge was tested, momentum, what Bitcoin is doing, time of day and more) and predicts the payoff. Every quarter it relearns from everything that has happened up to the day before.
- **It is tested honestly.** The headline backtest is *walk-forward*: for each quarter since 2021 a fresh model was trained only on the past and then traded the next three months blind. Exits were simulated on 1-minute candles, and exchange fees and slippage were charged on every trade.
- **Both directions.** Vis buys breakouts and sells short breakdowns. Shorts did most of the work in the test, including in bull years.
- **Risk first.** It risks 0.5% of the balance per trade, holds at most 10 positions and one per coin, keeps margin at or below 80%, and limits leverage to keep each stop well inside liquidation. Every trade has its stop-loss placed on the exchange.
- **Built for real life.** You get a Telegram message for every fill, trailing-stop move and close, plus a daily report with a trades file, `/pause`, `/closeall` and `/switch` between exchanges. Logs clean themselves up after 30 days.
- **Small and readable.** The bot is one Python file with no third-party dependencies; the model is a JSON file evaluated in plain Python.

## How it works

```
every 5 minutes, for each of 25 coins
 │
 ├─ box   = last 36 closed 5-min candles (3 hours): high, low, middle
 ├─ score = model(23 features)  for a break ABOVE the box  (long)
 │          model(23 features)  for a break BELOW the box  (short)
 ├─ take the better side if its score ≥ 0.6     (otherwise do nothing)
 │
 ├─ entry  stop order at the box edge, valid for one candle
 ├─ stop   middle of the box     (skip if closer than 0.2%)
 ├─ trail  after +1R, stop follows 1R behind the best price
 └─ exit   stop, trailing stop, or 8 hours, whichever comes first
```

The full rules are in [docs/STRATEGY.md](docs/STRATEGY.md), with enough detail to rebuild Vis from scratch.

## Results at a glance

Same signals, same $2,000 start, three different cost levels (Jan 2021 – Dec 2026, walk-forward, 1-minute exits):

| Exchange costs | End balance | Yearly growth | Deepest dip | Profit factor | Losing months |
|---|---:|---:|---:|---:|---:|
| **Lighter** (0% fee, 0.03% slippage) | **$36,565** | 63% | 16% | 1.61 | 23 of 71 |
| Binance (0.05% taker) | $7,142 | 24% | 34% | 1.22 | 32 of 71 |
| Bybit (0.055% taker) | $5,741 | 19% | 39% | 1.17 | 33 of 71 |

**Fees decide almost everything.** Vis trades often, with a modest edge per trade. On a zero-fee exchange that
edge compounds. At normal futures fees most of it is paid to the exchange, and 2023–2024 were losing years.
That is why Vis trades with real money on Lighter and uses Bybit only as a free demo.

Even on Lighter there were long quiet stretches: the longest time without a new high was **343 days** (2024).

📄 The full report, with charts, yearly and monthly tables, per-coin results and every check, is **[docs/Vis_Report.pdf](docs/Vis_Report.pdf)**.

## Quick start

You need a Linux server (Debian/Ubuntu; 1 GB RAM is enough), a free Bybit **demo** account and a Telegram bot.

```bash
git clone https://github.com/9177756097tvs/Vis.git && cd Vis
bash deploy/install.sh                 # Python packages, services, swap on small servers
nano bybit_keys.txt                    # line 1: demo API key, line 2: secret
nano telegram_keys.txt                 # line 1: bot token,   line 2: your chat id
./venv/bin/python vis.py check         # live scores for all 25 coins (no keys needed)
./venv/bin/python vis.py selftest      # places and cancels one far-away demo order
sudo systemctl enable --now vis        # start, and restart automatically after reboots
```

Step by step for beginners, including creating the keys: **[docs/SETUP.md](docs/SETUP.md)**.

## Telegram control

| Command | What it does |
|---|---|
| `/status` | balance, open trades, last 24 hours |
| `/scan` | the latest scores for every coin |
| `/report` · `/trades` | month-by-month table · last 15 closed trades |
| `/pause` · `/resume` | stop / restart opening new trades |
| `/closeall YES` | close everything and pause |
| `/exchange` · `/switch lighter` · `/switch bybit` | where it trades, and moving between demo and real money (asks for `CONFIRM`) |
| `/model` · `/model rollback CONFIRM` | which model is live · go back to the previous one |

More in [docs/TELEGRAM.md](docs/TELEGRAM.md).

## Real money on Lighter

[Lighter](https://lighter.xyz) is a decentralised perpetuals exchange with zero trading fees for standard accounts. Vis
reads the real account balance before every order and sizes from it. Small accounts (under $200) use "mini mode": the
exchange's $10 minimum order, at most 3 trades open, never more than 3% at risk on one trade. A 3-step test
(read-only → orders that cannot fill → one tiny real trade) proves your keys before any real trading. See
[docs/LIGHTER.md](docs/LIGHTER.md).

## Self-retraining

A systemd timer runs `vis_retrain.py` at 03:00 on 1 January, April, July and October. It downloads new 5-minute
candles from Binance's free public archive, rebuilds every setup since 2020 (learning from 39 coins, trading 25), trains a new model and checks it:
there must be enough data, and the share of setups it would trade must stay within 3× of the current model. Then it
swaps the new model in, keeps the previous one for `/model rollback`, and sends you a summary with how the new
approach did on the last 3 months it was not trained on. The run takes about an hour at low priority on a 1 GB server, and the bot keeps trading meanwhile.
See [docs/RETRAINING.md](docs/RETRAINING.md).

## Reproduce the backtest

```bash
./venv/bin/python research/backtest.py --download     # first time: fetch candles (free, public)
./venv/bin/python research/backtest.py --venue lighter
./venv/bin/python research/backtest.py --venue bybit
```

This is a walk-forward run with quarterly retraining and a compounding account, and it finds the same trades as the report.
Its exits use 5-minute candles, which makes it **optimistic** ($81k instead of $36.6k with Lighter costs), because it cannot see the order of moves
inside a candle. Use it to compare changes; plan with the 1-minute figures. See [docs/BACKTEST.md](docs/BACKTEST.md).

## Repository

```
vis.py              the bot: scanner, model, Bybit + Lighter adapters, Telegram, reports
vis_model.json      the live model (gradient-boosted trees as JSON)
vis_retrain.py      quarterly retraining with safety checks
vis_engine.py       research engine: builds every setup + features from 5-minute candles
research/           walk-forward backtest you can run yourself
deploy/             installer + systemd service and timer
keys_examples/      the format of each key file (real key files are git-ignored)
docs/               strategy, setup, Lighter, Telegram, retraining, backtest, developer guide, report PDF
```

Want to change or extend Vis? Read [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md). It covers the architecture, the exchange
adapter interface, the tests, and the ideas that were tried and rejected. Working with an AI assistant? Paste
[docs/AI_PROMPT.md](docs/AI_PROMPT.md).

## Safety

- **Never commit or share your key files.** `*_keys.txt` is git-ignored. Use a Bybit **demo** key; on Lighter use an API key, never your wallet's seed phrase.
- Start on the demo. Move to real money only after weeks of demo results you understand, and start small.
- Crypto futures use leverage and can lose money fast. Exchanges, APIs and markets change; the backtest cannot see the future.

> **Disclaimer.** Vis is experimental software provided for education and research, "as is", without warranty
> of any kind (see [LICENSE](LICENSE)). Nothing here is financial advice. All performance figures are hypothetical
> and simulated. You alone are responsible for any trading decisions and losses.

## License

[MIT](LICENSE): free to use, change and share.

## ☕ Buy me a coffee

Vis is free and open source, and it stays that way. If it helped you learn something or made you money, a coffee keeps it going.

**EVM address** (Ethereum, Arbitrum, Base, BNB Chain, Polygon and other EVM networks):

```
0x69f554d1156e58dd260572a64e300d3d81accd77
```

Thank you! ⭐ Starring the repo helps too.
