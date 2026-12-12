#!/usr/bin/env python3
"""
Vis quarterly retraining (runs by itself on 1 Jan / 1 Apr / 1 Jul / 1 Oct via the vis-retrain timer).

1. Updates 5-minute futures candles from Binance's public archive (data.binance.vision), Jan 2020 -> yesterday, for the 25 coins
   the bot trades PLUS 14 extra Lighter coins that are used only as extra training examples (Dec 2026 test: more profit,
   smaller dip than training on the 25 alone). The bot still trades only the 25.
   Only new months are downloaded; old months are kept in ./data5m.
2. Rebuilds every breakout setup with the research engine and trains a new model the same way as in the 7-year test.
3. Safety checks: enough data, and the share of setups the new model would trade is not wildly different from the current model.
4. If OK: the current model is kept as vis_model_prev.json and the new one becomes vis_model.json.
   The bot notices the new file by itself at the next 5-minute candle. A Telegram message reports what happened.

Run by hand (low priority):  nice -n 19 ./venv/bin/python vis_retrain.py
Test without changing the live model:  ./venv/bin/python vis_retrain.py --dry
"""
import io, json, os, sys, time, zipfile, csv, shutil, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
DATA = os.environ.get("VIS_DATA5M") or os.path.join(HERE, "data5m")   # candle folder (override with VIS_DATA5M)
os.environ["VIS_DATA5M"] = DATA
MODEL_FILE, MODEL_PREV = "vis_model.json", "vis_model_prev.json"
BASE = "https://data.binance.vision/data/futures/um"
COINS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "LINK", "AAVE", "NEAR", "PEPE", "SUI", "TAO", "BCH", "XLM", "ARB",
         "ICP", "UNI", "ONDO", "AVAX", "ADA", "DOT", "TRX", "ALGO", "LTC", "CRV"]
TRAIN_ONLY = ["ZEC", "HYPE", "LIT", "XMR", "VVV", "GRAM", "ENA", "STRK", "ZRO", "WLFI", "TRUMP", "MON", "PUMP", "XPL"]
TRAIN_FROM = {"LIT": 1766448000000}      # 2025-12-23: before this, Binance's LIT ticker was a different coin (Litentry)
ALL = COINS + TRAIN_ONLY
SYM = lambda c: "1000PEPEUSDT" if c == "PEPE" else c + "USDT"
# Bybit volume / Binance volume, measured Dec 2024 - Dec 2026 (the live bot reads Bybit volume)
RATIO = {'BTC': 0.476, 'ETH': 0.328, 'SOL': 0.461, 'XRP': 0.501, 'BNB': 0.129, 'DOGE': 0.34, 'LINK': 0.366, 'AAVE': 0.392, 'NEAR': 0.448,
         'PEPE': 0.327, 'SUI': 0.396, 'TAO': 0.312, 'BCH': 0.24, 'XLM': 0.315, 'ARB': 0.444, 'ICP': 0.381, 'UNI': 0.259, 'ONDO': 0.563,
         'AVAX': 0.295, 'ADA': 0.423, 'DOT': 0.306, 'TRX': 0.205, 'ALGO': 0.353, 'LTC': 0.364, 'CRV': 0.411}
F = ['height', 'h12', 'bbw_pct', 'vol_1h', 'vol_build', 'touches', 'slope', 'pos_close', 'room24', 'r1h', 'r4h', 'r24', 'btc1h', 'btc24', 'rs24',
     'atr_pct', 'pos7d', 'gap', 'risk_pct', 'turnover_24h', 'hour', 'dow', 'side']
CFG = dict(N=36, H_MAX=99, STOP='mid', TGT=10, HOLD=96, TRAIL=1.0, TRAIL_START=1.0)
HGB = dict(max_iter=200, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=400, l2_regularization=1.0, random_state=0)


def log(*a):
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def tg(text):
    try:
        k = [l.strip() for l in open("telegram_keys.txt") if l.strip()][:2]
        data = urllib.parse.urlencode({"chat_id": k[1], "text": text}).encode()
        urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{k[0]}/sendMessage", data=data), timeout=20).read()
    except Exception as e:
        log("telegram failed:", e)


def fetch(url):
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "vis-retrain"}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(3 + attempt * 5)
        except Exception:
            time.sleep(3 + attempt * 5)
    raise RuntimeError("download failed: " + url)


def rows_from_zip(blob):
    out = []
    z = zipfile.ZipFile(io.BytesIO(blob))
    for name in z.namelist():
        for r in csv.reader(io.TextIOWrapper(z.open(name), "ascii")):
            if r and r[0][:1].isdigit():
                t = int(r[0]); t = t // 1000 if t > 10 ** 14 else t
                out.append((t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])))
    return out


def update_data():
    import numpy as np
    os.makedirs(DATA, exist_ok=True)
    man_path = os.path.join(DATA, "months.json")
    man = json.load(open(man_path)) if os.path.exists(man_path) else {}
    today = datetime.now(timezone.utc).date()
    first_of_month = today.replace(day=1)
    months = []
    y, m = 2020, 1
    while (y, m) < (first_of_month.year, first_of_month.month):
        months.append(f"{y}-{m:02d}"); m += 1
        if m == 13:
            y, m = y + 1, 1
    days = [(first_of_month + timedelta(days=i)).isoformat() for i in range((today - first_of_month).days)]
    for c in ALL:
        s = SYM(c)
        path = os.path.join(DATA, f"{s}.npz")
        rows = {}
        if os.path.exists(path):
            z = np.load(path)
            for t, o, h, l, cl, v in zip(z["t"], z["o"], z["h"], z["l"], z["c"], z["turnover"]):
                rows[int(t)] = (int(t), float(o), float(h), float(l), float(cl), float(v))
        have = set(man.get(s, []))
        new = 0
        for mo in months:
            if mo in have:
                continue
            b = fetch(f"{BASE}/monthly/klines/{s}/5m/{s}-5m-{mo}.zip")
            if b:
                for r in rows_from_zip(b):
                    rows[r[0]] = r
                new += 1
            have.add(mo)                  # months before a coin existed are remembered as checked too
        for d in days:                    # current month: daily files (always refreshed)
            b = fetch(f"{BASE}/daily/klines/{s}/5m/{s}-5m-{d}.zip")
            if b:
                for r in rows_from_zip(b):
                    rows[r[0]] = r
        ts = sorted(t for t in rows if t >= TRAIN_FROM.get(c, 0))
        if ts:
            a = np.array([rows[t] for t in ts])
            np.savez_compressed(path, t=a[:, 0].astype(np.int64), o=a[:, 1], h=a[:, 2], l=a[:, 3], c=a[:, 4], turnover=a[:, 5])
        man[s] = sorted(have)
        json.dump(man, open(man_path, "w"))
        log(f"{s}: {len(ts):,} candles, {new} new months" + (f", last {datetime.fromtimestamp(ts[-1] / 1000, timezone.utc):%Y-%m-%d %H:%M}" if ts else ""))


def export(m, rows, until):
    import numpy as np
    trees = []
    for it in m._predictors:
        tr = []
        for nd in it[0].nodes:
            tr.append([-1, 0, 0, 0, 0, float(nd["value"])] if nd["is_leaf"] else
                      [int(nd["feature_idx"]), float(nd["num_threshold"]), int(nd["missing_go_to_left"]), int(nd["left"]), int(nd["right"]), 0])
        trees.append(tr)
    return dict(features=F, base=float(np.ravel(m._baseline_prediction)[0]), trees=trees, trained_rows=int(rows), trained_until=until,
                threshold=0.6, version=f"v2.1-{until}", coins_trained=39)


def score_json(M, X):
    import numpy as np
    out = np.empty(len(X))
    for n, x in enumerate(X):
        s = M["base"]
        for tr in M["trees"]:
            k = 0
            while tr[k][0] != -1:
                fi, thr, ml, l, r, _ = tr[k]; v = x[fi]
                k = (l if ml else r) if v != v else (l if v <= thr else r)
            s += tr[k][5]
        out[n] = s
    return out


def _build_one(s):
    import pandas as pd
    import vis_engine as E
    rows = E.build(s, CFG, E._G["btc"])
    if not rows:
        return None
    keep = F + ["sym", "t", "R_gross", "R_zero"]
    return pd.DataFrame(rows, columns=list(rows[0].keys()))[keep].dropna(subset=F)   # full precision, same as the live bot


def main(dry=False):
    t0 = time.time()
    log("Vis retraining started" + (" (dry run)" if dry else ""))
    update_data()
    import numpy as np, pandas as pd
    from sklearn.ensemble import HistGradientBoostingRegressor
    import vis_engine as E
    E.SCALE.update({SYM(c): RATIO.get(c, 0.37) for c in ALL})     # 0.37 = median volume ratio of the 25 coins
    syms = [SYM(c) for c in ALL if os.path.exists(os.path.join(DATA, f"{SYM(c)}.npz"))]
    trade_syms = {SYM(c) for c in COINS}
    log(f"building setups for {len(syms)} coins (this takes a while) ...")
    E._G["cfg"] = CFG; E._G["btc"] = E.btc_frame()
    import gc, multiprocessing as mp
    parts = []
    # each coin is built in a short-lived helper process, so its memory is fully released afterwards (1 GB servers)
    with mp.get_context("fork").Pool(1, maxtasksperchild=1) as pool:
        for s, part in zip(syms, pool.imap(_build_one, syms)):
            if part is not None and len(part):
                parts.append(part)
            log(f"  {s}: {0 if part is None else len(part):,} setups")
    d = pd.concat(parts, ignore_index=True); del parts; E._G.clear(); gc.collect()
    d["dt"] = pd.to_datetime(d.t, unit="ms")
    until = str(d.dt.max())[:10]
    log(f"{len(d):,} training setups up to {until}")
    old = json.load(open(MODEL_FILE)) if os.path.exists(MODEL_FILE) else None
    problems = []
    if old and len(d) < 0.9 * old.get("trained_rows", 0):
        problems.append(f"fewer setups than last time ({len(d):,} vs {old['trained_rows']:,}) - data download may be incomplete")
    # out-of-sample check on the last 3 months (information only)
    X = d[F].to_numpy(np.float64); y = d.R_gross.clip(-1.5, 6).to_numpy(); rz = d.R_zero.to_numpy()
    recent_mask = (d.dt >= d.dt.max() - pd.Timedelta(days=91)).to_numpy()
    traded = d.sym.isin(trade_syms).to_numpy()            # checks below look at the 25 coins the bot actually trades
    n_rows = len(d); del d; gc.collect()
    oos = ""
    if (~recent_mask).sum() > 10000 and recent_mask.sum() > 100:
        mo = HistGradientBoostingRegressor(**HGB).fit(X[~recent_mask], y[~recent_mask])
        rt = recent_mask & traded
        pick = mo.predict(X[rt]) >= 0.6
        del mo; gc.collect()
        oos = (f"last 3 months, 25 traded coins (model not trained on them): {int(pick.sum())} trades, avg {rz[rt][pick].mean():+.2f}R after costs"
               if pick.any() else "last 3 months: no trades")
    m = HistGradientBoostingRegressor(**HGB).fit(X, y)
    M = export(m, n_rows, until)
    del m; gc.collect()
    if old:
        recent = X[recent_mask & traded]
        share_new = float((score_json(M, recent) >= 0.6).mean()); share_old = float((score_json(old, recent) >= 0.6).mean())
        if share_old > 0 and not (share_old / 3 <= share_new <= share_old * 3):
            problems.append(f"new model would trade {share_new * 100:.2f}% of setups vs {share_old * 100:.2f}% now - too different")
    mins = (time.time() - t0) / 60
    if problems:
        msg = "⚠️ Vis retraining: new model NOT used (kept " + (old or {}).get("version", "?") + ")\n- " + "\n- ".join(problems)
        log(msg); tg(msg); return 1
    if dry:
        json.dump(M, open("vis_model_candidate.json", "w"), separators=(",", ":"))
        log(f"dry run OK - candidate saved as vis_model_candidate.json ({mins:.0f} min). {oos}"); return 0
    if os.path.exists(MODEL_FILE):
        shutil.copy(MODEL_FILE, MODEL_PREV)
    tmp = MODEL_FILE + ".tmp"
    json.dump(M, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, MODEL_FILE)
    msg = (f"🧠 Vis model updated: {M['version']} (data until {until}, {n_rows:,} setups, {mins:.0f} min).\n{oos}\n"
           f"Previous model kept - /model rollback CONFIRM to go back.")
    log(msg); tg(msg)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(dry="--dry" in sys.argv))
    except Exception as e:
        import traceback
        log(traceback.format_exc())
        tg(f"⚠️ Vis retraining failed: {str(e)[:300]}. The current model is still in use.")
        sys.exit(1)
