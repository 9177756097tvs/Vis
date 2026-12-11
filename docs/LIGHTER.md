# Real money on Lighter

[Lighter](https://lighter.xyz) is a decentralised perpetual futures exchange. Standard accounts pay **0% maker and
0% taker fees**, which is why Vis trades real money there. In the backtest the same signals ended at $36,565 with Lighter
costs and $5,741 with Bybit costs.

> Start only after several weeks on the Bybit demo, with an amount you can afford to lose.

## 1. What you need

- A Lighter account with USDC deposited.
- An **API key** for that account. Lighter gives you three values: the **account index**, the **API key index** and the
  **API private key**. See Lighter's own documentation (apidocs.lighter.xyz) for how to create one. Use an API key,
  **never your wallet's seed phrase or wallet private key.**
- A server outside the USA (Lighter blocks US IP addresses).

## 2. Key file

```bash
cd ~/vis
nano lighter_keys.txt     # 3 lines: account index, API key index, API private key
chmod 600 lighter_keys.txt
```

## 3. Three-step test (do them in order)

```bash
./venv/bin/python vis.py lightertest 1   # read only: key accepted, balance, all 25 markets, positions
./venv/bin/python vis.py lightertest 2   # places a stop order 25% away (cannot fill), then cancels it
./venv/bin/python vis.py lightertest 3   # ONE minimum-size real trade (~$12 of XRP): buy, stop-loss, close. Costs cents
```

Each step ends with "Step N passed". Step 2 also records whether Lighter accepts stop-entry orders (`native`). If it does not,
Vis triggers entries itself (`client` mode). Both modes work.

## 4. Switch

The switch needs nothing open on the current exchange. In Telegram:

```
/switch lighter
/switch lighter CONFIRM
```

Vis answers with the real balance. To go back to the demo: `/switch bybit` then `/switch bybit CONFIRM`. Trade history
keeps the exchange name on every row, so the results stay separate.

## 5. How sizing works on Lighter

- Before every order Vis reads the **real account value** and risks 0.5% of it. If you add money, the next trades
  are bigger automatically. Nothing needs to change.
- **Mini mode** (balance under $200): Lighter's minimum order is about $10. If 0.5% risk would give a smaller order,
  Vis uses the minimum (+5%) as long as that risks at most 3% of the balance on the trade, and keeps at most 3 trades open.
  Above $200 it returns to normal mode on its own.
- Prices on Lighter can be quoted per 1,000 coins (for example 1000PEPE). Vis converts sizes and prices automatically using a
  price factor checked against Bybit.

## 6. Limits to know

Standard Lighter accounts allow about 60 REST requests and 40 order transactions per minute, and orders see about 300 ms of
latency. Vis stays well inside these limits. Stop triggers use Lighter's mark price.
