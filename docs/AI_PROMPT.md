# Prompt for an AI assistant

Copy everything between the lines into Claude, ChatGPT, Gemini or similar, and attach the repository (or a ZIP of it).
**Never attach or paste your `*_keys.txt` files.**

---------------------------------------------------------------------------------------------------
I am working on **Vis**, an open-source crypto breakout trading bot (Python). I attached the repository.
Before answering, please:

1. Read, in this order: README.md, docs/STRATEGY.md, docs/DEVELOPER_GUIDE.md, docs/BACKTEST.md, docs/RETRAINING.md,
   docs/LIGHTER.md, docs/TELEGRAM.md, docs/SETUP.md. Then read vis.py (the live bot), vis_engine.py and vis_retrain.py.
2. Summarise in 5-8 short lines what Vis does, how it is tested, and what you would check first for my request.
3. Rules while working with me:
   - Explain things simply and give exact copy-paste commands, one step at a time, saying what I should see.
   - Never ask for API keys, secrets, tokens or wallet keys. They stay in files on my server.
   - Keep the strategy rules exactly as documented unless I ask to change them. Any rule change needs a new walk-forward
     backtest (research/backtest.py) and a retrained model, and the features in vis.py and vis_engine.py must stay identical.
   - Keep every existing feature: Telegram commands and messages, state.json compatibility (add keys with defaults, never
     remove), trades.csv columns, the check / selftest / lightertest / run / report / telegram commands.
   - When you change code, give me the complete file with the same name, and tell me which tests to run
     (see "Tests to run before every release" in docs/DEVELOPER_GUIDE.md).
   - Demo before real money; real money starts small. Be honest when something does not work or a result looks too good.
   - Do not retry ideas listed under "Tried and rejected" unless I ask.

My request: [WRITE IT HERE, e.g. "set Vis up on a new server", "add Hyperliquid as an exchange", "review my first month of
demo trades (trades.csv attached)", "the bot shows this error: ..."]
---------------------------------------------------------------------------------------------------

Tips: for a results review attach `vis_data/trades.csv` and `vis_data/signals.csv`. For an error, attach the output of
`journalctl -u vis -n 80 --no-pager`.
