# Quarterly self-retraining

Markets change, so Vis relearns from everything that has happened since January 2020, four times a year, with no human involved.

## When

`vis-retrain.timer` runs on **1 January, 1 April, 1 July and 1 October at 03:00** (India time by default; edit
`deploy/vis-retrain.timer` for another zone). If the server was off at that moment, the run starts as soon as it is back
(`Persistent=true`).

## What it does (`vis_retrain.py`)

1. **Update data.** It downloads 5-minute USD-M futures candles for the 25 coins from Binance's free public archive
   (`data.binance.vision`): monthly files for any new months, and daily files for the current month. Old months are kept in
   `./data5m` (compressed), so later runs only fetch what is new.
2. **Build setups.** The research engine (`vis_engine.py`) rebuilds every breakout and breakdown since 2020 with its 23
   features and its result in R (about 410,000 setups). Coins are built one at a time to keep memory low.
3. **Check on unseen months.** It trains a model on everything except the last 91 days, then measures how the setups it would
   pick in those 91 days actually did after costs. This is reported for information.
4. **Train** the final model on all data and export it to JSON.
5. **Safety gates.** The new model is rejected, and the old one kept, if:
   - the training set has fewer than 90% of the setups the current model was trained on (usually a download problem), or
   - on the last 91 days, the share of setups the new model would trade is outside ×⅓ to ×3 of the current model's share.
6. **Swap.** The current model is copied to `vis_model_prev.json` and the new one becomes `vis_model.json`. The
   bot notices the new file by itself at the next 5-minute candle. No restart is needed.
7. **Report** on Telegram: new version, data date, number of setups, run time and the 91-day check. If the model is rejected or the
   run fails, you get a warning and the current model stays in use.

## Resources

On a 1 GB server the run takes about an hour, with about 300 MB of RAM plus swap (the installer adds 2 GB of swap on
small servers). It runs at the lowest CPU and disk priority, and the service has `MemoryHigh=300M`, so the bot keeps trading normally.
Measured on the reference server (Dec 2026): 54 minutes, 302 MB memory peak, 337 MB swap peak.

## Commands

```bash
systemctl list-timers vis-retrain.timer                    # next run
journalctl -u vis-retrain -n 30 --no-pager                 # last run's log
./venv/bin/python vis_retrain.py --dry                     # full test; saves vis_model_candidate.json, live model untouched
sudo systemctl start vis-retrain                           # run a real retrain now
```

To test without blocking your terminal and with the same memory cap:

```bash
sudo systemd-run --unit=vis-retrain-test --uid=$USER --working-directory=$PWD -p MemoryHigh=300M -p Nice=19 \
     $PWD/venv/bin/python -u vis_retrain.py --dry
journalctl -u vis-retrain-test -f
```

Go back to the previous model at any time with Telegram `/model rollback CONFIRM`.
