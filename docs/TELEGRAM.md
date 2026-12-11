# Telegram: messages and commands

Vis talks to one Telegram chat: the chat id in `telegram_keys.txt`. It ignores messages from anyone else.

## Messages you receive

| Message | When |
|---|---|
| `Vis v2 started - <exchange>, 25 coins, model <version>` | the bot (re)starts |
| `✅ Vis LONG/SHORT <coin> filled`: entry, stop, size, risk | an entry order fills |
| `🔄 Vis <coin> trailing stop activated / moved to …` | the trade reaches +1R, then each time the stop has moved another 0.5R or more |
| `🏁 Vis LONG/SHORT <coin> closed - <outcome>`: result in $ and R | stop, trailing stop or 8-hour limit |
| `📊 Vis daily report` + `vis_trades_<date>.csv` | every day at 09:00 IST: status, yesterday's counts, month-by-month table, and a file with yesterday's closed trades |
| `🧠 Vis model updated …` / `⚠️ … NOT used` | after quarterly retraining |

Orders that are placed and then expire without filling are counted in the daily report. They are not messaged one by one, to keep the chat quiet.

## Commands

| Command | What it does |
|---|---|
| `/help` | list of commands |
| `/status` | exchange, model, balance and risk per trade, open trades with stops, last 24 hours |
| `/scan` | time of the last scan and the top scores (L = long, S = short) |
| `/report` | month-by-month results |
| `/trades` | last 15 closed trades |
| `/pause` · `/resume` | no new trades / trade again (open trades are still managed) |
| `/closeall YES` | cancel waiting orders, close all positions, pause |
| `/exchange` | where Vis trades now |
| `/switch lighter` · `/switch bybit` | move between real money (Lighter) and the demo (Bybit). Only works with nothing open, and asks you to repeat the command with `CONFIRM` |
| `/model` | live model version, training date, threshold |
| `/model rollback CONFIRM` | go back to the previous model |

## Command menu for @BotFather (`/setcommands`)

```
status - balance, open trades, last 24h
scan - latest scores
report - month by month
trades - last 15 closed trades
pause - no new trades
resume - trade again
closeall - close everything (needs YES)
exchange - where it trades now
switch - change exchange (lighter / bybit)
model - model info / rollback
help - list of commands
```
