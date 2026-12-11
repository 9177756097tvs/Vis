#!/usr/bin/env python3
"""
Vis walk-forward backtest - reproduce the strategy's history yourself.

What it does
  1. (optional) downloads 5-minute USD-M futures candles for the 25 coins from Binance's free public archive
     (data.binance.vision), Jan 2020 -> yesterday, into ./data5m  (same downloader as the quarterly retrain).
  2. Builds every breakout / breakdown setup with the research engine (vis_engine.py) - the same code that
     trains the live model.
  3. Walk-forward: for every calendar quarter from 2021 Q1, a fresh model is trained ONLY on setups that had
     finished before that quarter began, then it scores every breakout of that quarter. Nothing from the future is used.
     Like the live bot, a breakout is traded if it scores >= 0.6, and a coin with an open trade takes no new one.
  4. Simulates a compounding account: 0.5% risk per trade, max 10 open trades, margin <= 80% of balance,
     leverage <= 20x, with the fees and slippage of the exchange you choose.

Needs about 4 GB of RAM (use a PC, not the 1 GB bot server). Usage (from the repo folder, requirements installed):
  python3 research/backtest.py --download           # first time only (~1-2 GB download, 20-40 min)
  python3 research/backtest.py                      # Lighter costs (default)
  python3 research/backtest.py --venue bybit        # Bybit costs
  python3 research/backtest.py --venue binance --start 2022-01-01 --risk 0.01

Outputs go to research/results/: trades_<venue>.csv, yearly_<venue>.csv, equity_<venue>.png (if matplotlib is installed).

Note: exits are simulated on 5-minute candles here, which is OPTIMISTIC: inside one candle the script cannot see the order
of moves (for example, whether price fell back to the stop right after the entry filled in the same candle). The published report simulated exits on 1-minute candles
(Lighter costs: $36,565 there vs about $81,600 here, same ~2,360 trades). Use this script to compare changes against its own
baseline; use the 1-minute report for expectations.
"""
import argparse
import heapq
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "research", "results")

# taker fee and slippage per side (fraction of price). Entries are stop orders and exits are stops/market -> taker both sides.
VENUES = {
    "lighter": dict(fee=0.0, slip=0.0003, label="Lighter (0% fee, 0.03% slippage)"),
    "bybit": dict(fee=0.00055, slip=0.0002, label="Bybit (0.055% taker, 0.02% slippage)"),
    "binance": dict(fee=0.0005, slip=0.0002, label="Binance (0.05% taker, 0.02% slippage)"),
}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def _coin_job(args):
    sym, nobusy = args
    import pandas as pd
    import vis_retrain as RT
    import vis_engine as E
    cfg = dict(RT.CFG, NOBUSY=True) if nobusy else RT.CFG
    rows = E.build(sym, cfg, E._G["btc"])
    if not rows:
        return None
    d = pd.DataFrame(rows, columns=list(rows[0].keys()))[RT.F + ["sym", "t", "exit_t", "R_gross"]].dropna(subset=RT.F)
    for c in RT.F + ["R_gross"]:
        d[c] = d[c].astype("float32")
    return d


def build_setups(procs, nobusy=False):
    """nobusy=False: the training set (one setup per coin at a time, exactly as the live model is trained).
    nobusy=True: every breakout bar, as the live bot sees them (scored, then filtered to one trade per coin)."""
    import multiprocessing as mp
    import pandas as pd
    import vis_retrain as RT          # sets VIS_DATA5M, coin list, volume ratios, engine settings
    import vis_engine as E
    E.DATA = os.environ.get("VIS_DATA5M", RT.DATA)
    E.SCALE.update({RT.SYM(c): RT.RATIO[c] for c in RT.COINS})
    syms = [RT.SYM(c) for c in RT.COINS if os.path.exists(os.path.join(E.DATA, f"{RT.SYM(c)}.npz"))]
    if not syms:
        sys.exit(f"No candle files in {E.DATA}. Run first:  python3 research/backtest.py --download")
    E._G["btc"] = E.btc_frame()
    log(f"building {'all breakouts' if nobusy else 'training setups'} for {len(syms)} coins with {procs} process(es) ...")
    with mp.get_context("fork").Pool(procs) as pool:
        parts = [p for p in pool.imap(_coin_job, [(s, nobusy) for s in syms]) if p is not None]
    df = pd.concat(parts, ignore_index=True).sort_values("t").reset_index(drop=True)
    log(f"{len(df):,} rows")
    return df


def walk_forward(train_df, score_df, start):
    """Each quarter: train only on training setups that had closed before the quarter began, score that quarter's breakouts."""
    import numpy as np
    import pandas as pd
    from sklearn.ensemble import HistGradientBoostingRegressor
    import vis_retrain as RT
    tr_exit = pd.to_datetime(train_df.exit_t, unit="ms")
    sc_dt = pd.to_datetime(score_df.t, unit="ms")
    score = np.full(len(score_df), np.nan, dtype="float32")
    q = pd.Timestamp(start).to_period("Q").start_time
    while q <= sc_dt.max():
        q2 = q + pd.offsets.QuarterBegin(startingMonth=1)
        train = (tr_exit < q).to_numpy()
        test = ((sc_dt >= q) & (sc_dt < q2)).to_numpy()
        if train.sum() > 5000 and test.any():
            m = HistGradientBoostingRegressor(**RT.HGB).fit(train_df.loc[train, RT.F].to_numpy(float),
                                                            train_df.R_gross[train].clip(-1.5, 6).to_numpy(float))
            score[test] = m.predict(score_df.loc[test, RT.F].to_numpy(float))
            log(f"{q:%Y}Q{q.quarter}: trained on {train.sum():,} setups, scored {test.sum():,} breakouts, {(score[test] >= 0.6).sum():,} above 0.6")
        q = q2
    out = score_df[["sym", "t", "exit_t", "side", "risk_pct", "R_gross"]].copy()
    out["score"] = score
    return out


def one_per_coin(T):
    """Live rule: a coin with an open trade takes no new trade until that trade has closed."""
    keep, busy = [], {}
    for r in T.sort_values("t").itertuples():
        if r.t > busy.get(r.sym, -1):
            keep.append(r.Index); busy[r.sym] = r.exit_t
    return T.loc[keep]


def simulate(T, venue, risk_frac=0.005, start_bal=2000.0, max_open=10, margin_use=0.8, max_lev=20):
    """Compounding account. T needs t, exit_t, sym, side, R_gross, risk_pct."""
    import pandas as pd
    v = VENUES[venue]
    T = T.sort_values("t").reset_index(drop=True)
    cost_R = 2 * (v["fee"] + v["slip"]) / (T.risk_pct.to_numpy(float) / 100)
    netR = T.R_gross.to_numpy(float) - cost_R
    ev = sorted([(int(r.t), 1, i) for i, r in enumerate(T.itertuples())] + [(int(r.exit_t), 0, i) for i, r in enumerate(T.itertuples())])
    eq, openp, used, rows, skipped = start_bal, {}, 0.0, [], 0
    for t, typ, i in ev:
        if typ == 1:
            rp = T.risk_pct.iat[i] / 100
            risk = eq * risk_frac
            lev = max(1, min(max_lev, int(1 / (rp * 1.5))))
            mg = risk / rp / lev
            if len(openp) >= max_open or used + mg > margin_use * eq:
                skipped += 1; continue
            openp[i] = (risk, mg); used += mg
        elif i in openp:
            risk, mg = openp.pop(i); used -= mg
            pnl = netR[i] * risk; eq += pnl
            rows.append((t, T.sym.iat[i], int(T.side.iat[i]), round(float(netR[i]), 4), round(pnl, 2), round(eq, 2)))
    D = pd.DataFrame(rows, columns=["exit_t", "coin", "side", "R_net", "pnl", "balance"])
    D["date"] = pd.to_datetime(D.exit_t, unit="ms")
    return D, skipped


def yearly(D, start_bal):
    import numpy as np
    import pandas as pd
    out, bal = [], start_bal
    for y, g in D.groupby(D.date.dt.year):
        e = np.r_[bal, g.balance.to_numpy()]; peak = np.maximum.accumulate(e)
        out.append(dict(year=y, trades=len(g), win_pct=round((g.R_net > 0).mean() * 100, 1), start=round(bal), end=round(e[-1]),
                        return_pct=round((e[-1] / bal - 1) * 100, 1), deepest_dip_pct=round((1 - e / peak).max() * 100, 1),
                        avg_R=round(g.R_net.mean(), 3), longs_pnl=round(g[g.side == 1].pnl.sum()), shorts_pnl=round(g[g.side == -1].pnl.sum())))
        bal = e[-1]
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser(description="Vis walk-forward backtest")
    ap.add_argument("--download", action="store_true", help="download / update 5-minute candles first")
    ap.add_argument("--venue", default="lighter", choices=VENUES)
    ap.add_argument("--start", default="2021-01-01", help="first walk-forward quarter (default 2021-01-01)")
    ap.add_argument("--risk", type=float, default=0.005, help="risk per trade as a fraction (default 0.005 = 0.5%%)")
    ap.add_argument("--balance", type=float, default=2000.0)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--rebuild", action="store_true", help="ignore the cached setups file")
    a = ap.parse_args()
    import numpy as np
    import pandas as pd
    os.makedirs(OUT, exist_ok=True)
    if a.download:
        import vis_retrain as RT
        RT.update_data()
    cache = os.path.join(OUT, "breakouts_scored.pkl")
    if os.path.exists(cache) and not a.rebuild and not a.download:
        df = pd.read_pickle(cache); log(f"using cached scored breakouts ({len(df):,}) - add --rebuild to redo")
    else:
        train_df = build_setups(a.procs, nobusy=False)
        score_df = build_setups(a.procs, nobusy=True)
        df = walk_forward(train_df, score_df, a.start)
        del train_df, score_df
        df = df[df.score.notna()]
        df.to_pickle(cache)
    T = one_per_coin(df[df.score >= 0.6])
    D, skipped = simulate(T, a.venue, a.risk, a.balance)
    Y = yearly(D, a.balance)
    e = np.r_[a.balance, D.balance.to_numpy()]
    dip = (1 - e / np.maximum.accumulate(e)).max() * 100
    months = D.groupby(D.date.dt.to_period("M")).pnl.sum()
    print()
    print(f"Vis walk-forward backtest - {VENUES[a.venue]['label']}, risk {a.risk * 100:.2g}% per trade")
    print(Y.to_string(index=False))
    print(f"\n${a.balance:,.0f} -> ${e[-1]:,.0f}   trades {len(D):,}   win {(D.R_net > 0).mean() * 100:.1f}%   avg {D.R_net.mean():+.3f}R   "
          f"deepest dip {dip:.1f}%   losing months {(months < 0).sum()} of {len(months)}   skipped (limits) {skipped}")
    D.to_csv(os.path.join(OUT, f"trades_{a.venue}.csv"), index=False)
    Y.to_csv(os.path.join(OUT, f"yearly_{a.venue}.csv"), index=False)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(9, 4))
        ax.plot(D.date, D.balance, lw=1.4, color="#0F8B8D"); ax.set_yscale("log"); ax.grid(alpha=0.3)
        ax.set_title(f"Vis walk-forward - {VENUES[a.venue]['label']}"); ax.set_ylabel("balance (USD, log scale)")
        fig.tight_layout(); fig.savefig(os.path.join(OUT, f"equity_{a.venue}.png"), dpi=150)
    except ImportError:
        pass
    print(f"Saved to {OUT}")


if __name__ == "__main__":
    main()
