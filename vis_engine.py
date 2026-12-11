"""VIS research engine: consolidation-box breakouts on 5m candles + pre-breakout features.

Box at bar i = bars i-N .. i-1. "Compressed" if box height <= H_MAX x ATR (ATR = mean 5m true range of last 24h).
Breakout = bar i trades above box high (long) or below box low (short) -> stop-entry at the box edge
(or at the bar open if it already gapped past). Exits: stop, target, time limit. One trade per coin at a time.
All features use ONLY bars up to i-1 (no look-ahead).
"""
import numpy as np, pandas as pd, glob, os

TK, MK, SLIP = 0.00055, 0.0002, 0.0002
SKIP = ('USDC', 'XAUT', 'PAXG', 'USDE', 'FDUSD')


DATA = os.environ.get('VIS_DATA5M', 'data5m')
SCALE = {}          # symbol -> factor to turn Binance volume into Bybit-sized volume (set by the caller)


def coins():
    return sorted(os.path.basename(f)[:-4] for f in glob.glob(os.path.join(DATA, '*.npz')) if not os.path.basename(f).startswith(SKIP))


def load(sym):
    z = np.load(os.path.join(DATA, f'{sym}.npz'))
    d = dict(t=z['t'].astype(np.int64), o=z['o'].astype(float), h=z['h'].astype(float), l=z['l'].astype(float),
             c=z['c'].astype(float), v=z['turnover'].astype(float) * SCALE.get(sym, 1.0))
    return d


def btc_frame():
    b = load('BTCUSDT')
    s = pd.Series(b['c'], index=b['t'])
    return s


def roll_max(a, n):
    return pd.Series(a).rolling(n).max().shift(1).values


def roll_min(a, n):
    return pd.Series(a).rolling(n).min().shift(1).values


def build(sym, cfg, btc):
    d = load(sym); t, O, H, L, C, V = d['t'], d['o'], d['h'], d['l'], d['c'], d['v']
    n = len(C)
    pc = np.r_[C[0], C[:-1]]
    tr = np.maximum(H - L, np.maximum(abs(H - pc), abs(L - pc)))
    atr = pd.Series(tr).rolling(288).mean().shift(1).values            # avg 5m range, last 24h (known before bar i)
    N = cfg['N']
    bh, bl = roll_max(H, N), roll_min(L, N)
    height = (bh - bl) / atr
    comp = height <= cfg['H_MAX']
    up = comp & (H > bh); dn = comp & (L < bl)
    if cfg.get('SHORT_ALL'):
        up = np.zeros_like(up); cand = np.flatnonzero(dn & ~np.isnan(atr))   # live-like: every bar that breaks the box low
    else:
        cand = np.flatnonzero((up ^ dn) & ~np.isnan(atr))                    # ignore bars that break both sides
    # helpers for features
    hi24, lo24 = roll_max(H, 288), roll_min(L, 288)
    hi7d, lo7d = roll_max(H, 2016), roll_min(L, 2016)
    vs = pd.Series(V)
    v12 = vs.rolling(12).sum().shift(1).values
    v_avg12 = vs.rolling(2016).mean().shift(1).values * 12               # 7-day average 1h turnover
    vN = vs.rolling(N).sum().shift(1).values
    vprevN = vs.rolling(N).sum().shift(N + 1).values
    cs = pd.Series(C)
    r1h = (C / cs.shift(12).values - 1)
    r4h = (C / cs.shift(48).values - 1)
    r24 = (C / cs.shift(288).values - 1)
    # BTC aligned to this coin's timestamps (previous bar close)
    bt = btc.reindex(t).ffill().values
    bs = pd.Series(bt)
    b1h = bt / bs.shift(12).values - 1
    b24 = bt / bs.shift(288).values - 1
    # Bollinger width percentile (20-bar, over last 7 days)
    sd = cs.rolling(20).std()
    bbw = (4 * sd / cs.rolling(20).mean())
    bbw_pct = bbw.rolling(2016).rank(pct=True).shift(1).values
    out, busy = [], -1
    hours = ((t // 3_600_000) % 24)
    for i in cand:
        if (i <= busy and not cfg.get('NOBUSY')) or i < 2100 or i + cfg['HOLD'] + 2 >= n:
            continue
        side = 1 if up[i] else -1
        edge = bh[i] if side == 1 else bl[i]
        entry = max(edge, O[i]) if side == 1 else min(edge, O[i])
        if cfg['STOP'] == 'mid':
            stop = (bh[i] + bl[i]) / 2
        elif cfg['STOP'] == 'far':
            stop = bl[i] if side == 1 else bh[i]
        else:                                                           # ATR stop
            stop = entry - side * cfg['STOP'] * atr[i]
        risk = abs(entry - stop)
        if risk <= 0 or risk / entry < cfg.get('MIN_RISK', 0.002):
            continue
        tgt = entry + side * cfg['TGT'] * risk
        # simulate from bar i (entry bar): stop can hit on entry bar if bar also reaches stop
        res, j_exit, why = None, None, None
        cur = stop
        trail = cfg.get('TRAIL')
        best = entry
        for j in range(i, min(i + cfg['HOLD'], n)):
            lo_j, hi_j = (L[j], H[j]) if side == 1 else (-H[j], -L[j])
            e_, c_ = entry * side, cur * side
            if lo_j <= c_ and (j > i or (C[i] - O[i]) * side < 0 or cfg.get('STRICT')):     # entry bar: stop only if the bar turned against us after the break
                res, j_exit, why = (cur - entry) * side / risk, j, 'stop'; break
            if j > i and hi_j >= tgt * side:
                res, j_exit, why = cfg['TGT'], j, 'target'; break
            if trail and j > i:
                best = max(best * side, hi_j) * side
                if (best - entry) * side >= cfg.get('TRAIL_START', 1.0) * risk:
                    newc = best - side * trail * risk
                    if (newc - cur) * side > 0:
                        cur = newc
        if res is None:
            j_exit = min(i + cfg['HOLD'], n) - 1
            res, why = (C[j_exit] - entry) * side / risk, 'time'
        exit_px = entry + side * res * risk
        fee_frac = (TK + SLIP) + (MK if why == 'target' else TK + SLIP)
        fee_R = fee_frac * entry / risk
        zero_R = (0.0003 * 2 if why != 'target' else 0.0003) * entry / risk      # Lighter-like: no fee, small taker slippage
        busy = j_exit
        a = atr[i]
        box = slice(i - N, i)
        # touches of the breakout edge inside the box (within 0.15 ATR)
        if side == 1:
            touches = int(np.sum(H[box] >= bh[i] - 0.15 * a))
            lows = L[box]; slope = np.polyfit(np.arange(N), lows, 1)[0] / a
            pos = (C[i - 1] - bl[i]) / (bh[i] - bl[i])
            room24 = (hi24[i] - bh[i]) / a
        else:
            touches = int(np.sum(L[box] <= bl[i] + 0.15 * a))
            highs = H[box]; slope = -np.polyfit(np.arange(N), highs, 1)[0] / a
            pos = (bh[i] - C[i - 1]) / (bh[i] - bl[i])
            room24 = (bl[i] - lo24[i]) / a
        out.append(dict(
            sym=sym, t=int(t[i]), exit_t=int(t[j_exit]), side=side, R_gross=res, R_bybit=res - fee_R, R_zero=res - zero_R, why=why,
            risk_pct=risk / entry * 100, gap=abs(entry - edge) / a,
            height=height[i], h12=(roll_max(H[i - 144:i], 144)[-1] if False else (H[i - 144:i].max() - L[i - 144:i].min()) / a),
            bbw_pct=bbw_pct[i - 1], vol_1h=v12[i] / v_avg12[i] if v_avg12[i] > 0 else np.nan,
            vol_build=vN[i] / vprevN[i] if vprevN[i] > 0 else np.nan, touches=touches, slope=slope, pos_close=pos,
            room24=room24, r1h=r1h[i - 1] * side, r4h=r4h[i - 1] * side, r24=r24[i - 1] * side,
            btc1h=b1h[i - 1] * side, btc24=b24[i - 1] * side, rs24=(r24[i - 1] - b24[i - 1]) * side,
            atr_pct=a / C[i - 1] * 100, pos7d=((C[i - 1] - lo7d[i]) / (hi7d[i] - lo7d[i]) if side == 1 else (hi7d[i] - C[i - 1]) / (hi7d[i] - lo7d[i])),
            hour=int(hours[i]), dow=int((t[i] // 86_400_000 + 4) % 7), turnover_24h=float(vs.iloc[i - 288:i].sum())))
    return out


_G = {}


def _job(sym):
    return build(sym, _G['cfg'], _G['btc'])


def run(cfg, syms=None, procs=2):
    import multiprocessing as mp
    _G['cfg'] = cfg; _G['btc'] = btc_frame()
    syms = syms or coins()
    with mp.get_context('fork').Pool(procs) as p:
        parts = p.map(_job, syms, chunksize=1)
    df = pd.DataFrame([r for part in parts for r in part])
    df['dt'] = pd.to_datetime(df.t, unit='ms')
    df['Y'] = np.where(df.dt < '2025-12-01', 1, 2)
    return df


def summary(df, col='R_bybit'):
    if len(df) == 0:
        return 'none'
    t = df[col].mean() / (df[col].std() / np.sqrt(len(df)))
    y1, y2 = df[df.Y == 1][col].mean(), df[df.Y == 2][col].mean()
    return (f"n {len(df):6d}  gross {df.R_gross.mean():+.3f}  bybit {df.R_bybit.mean():+.3f}  zero-fee {df.R_zero.mean():+.3f} (t {t:+.1f}) "
            f"| Y1 {y1:+.3f} Y2 {y2:+.3f} | win {(df.R_gross > 0).mean() * 100:.0f}% risk {df.risk_pct.median():.2f}%")
