#!/usr/bin/env python3
"""
VIS v2 - crypto breakout / breakdown bot, LONGS + SHORTS, on Bybit demo or Lighter (real money).
Open source (MIT licence). Not financial advice - always test on a demo account first.

Rules (7-year test Jan 2020 - Dec 2026, model re-learned every quarter):
  * Every 5 minutes, for each of the 25 coins: "box" = the last 36 closed 5-minute candles (3 hours).
  * A score model rates a breakout above the box high (long) and a breakdown below the box low (short).
    The better side is traded if its score >= the model's threshold (0.6).
  * Entry: stop order at the box edge, valid for this 5-minute candle only (if price is already through the edge:
    market order, re-scored at that price). Stop-loss: middle of the box. Skip if the stop is closer than 0.2%.
  * No fixed target. After +1R the stop trails 1R behind the best price (updated every 5 minutes, forward only).
    Time limit 8 hours -> close at market.
  * One trade per coin, max 10 open. Risk 0.5% of the balance per trade.
      - Bybit demo: virtual $2,000 + realised profit (compounding).
      - Lighter (real): the real account value, read before every order. If 0.5% risk makes an order smaller than
        Lighter's minimum ($10), the minimum is used ("mini mode", only while the balance is under $200,
        max 3 trades open and never more than 3% of the balance at risk on one trade).
  * The model file (vis_model.json) is re-trained every quarter by vis_retrain.py; the bot reloads it by itself.

Commands (in the bot folder):
  python3 vis.py check              live scores of all 25 coins (no keys)
  python3 vis.py selftest           Bybit demo keys test (places + cancels a far-away order)
  python3 vis.py lightertest 1      Lighter: keys, balance, markets (read only)
  python3 vis.py lightertest 2      Lighter: place + cancel far-away orders (nothing fills)
  python3 vis.py lightertest 3      Lighter: one minimum-size trade, opened and closed (costs cents)
  python3 vis.py run                start (normally done by the vis service)
  python3 vis.py report             monthly table
  python3 vis.py telegram           Telegram test message
Telegram: /help /status /scan /report /trades /pause /resume /closeall /exchange /switch /model
"""
import asyncio
import base64
import csv
import glob
import hashlib
import hmac
import io
import json
import math
import os
import shutil
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

# ======================================================================================
# SETTINGS
# ======================================================================================
BOT_VERSION = "v2"
START_BALANCE = 2000.0       # Bybit demo: virtual account size
RISK_FRAC = 0.005            # 0.5% of the balance per trade
MAX_OPEN = 10                # filled trades
MAX_ORDERS = 25              # filled + waiting entry orders
MINI_BELOW = 200.0           # Lighter: mini mode allowed while the balance is below this
MINI_MAX_OPEN = 3
MINI_MAX_RISK = 0.03         # mini mode: never more than 3% of the balance at risk on one trade
MAX_LEV, LEV_SAFETY, MARGIN_USE = 20, 1.5, 0.80
BOX, MIN_RISK = 36, 0.002
TRAIL_START_R, TRAIL_R = 1.0, 1.0
HOLD_BARS = 96               # 8 hours
HIST_BARS = 2300
TRAIL_MSG_STEP_R = 0.5       # Telegram: report a trailing move when the stop improved by >= 0.5R since the last message
COINS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "LINK", "AAVE", "NEAR", "PEPE", "SUI", "TAO", "BCH", "XLM", "ARB",
         "ICP", "UNI", "ONDO", "AVAX", "ADA", "DOT", "TRX", "ALGO", "LTC", "CRV"]
KEYS_FILE = "bybit_keys.txt"          # 2 lines: Bybit DEMO API key, secret
LIGHTER_KEYS_FILE = "lighter_keys.txt"  # 3 lines: account index, API key index, API private key
TELEGRAM_FILE = "telegram_keys.txt"   # 2 lines: bot token, chat id
MODEL_FILE, MODEL_PREV = "vis_model.json", "vis_model_prev.json"
DATA_DIR = "vis_data"
LOG_KEEP_DAYS = 30
REPORT_HOUR_IST = 9
LIGHTER_URL = "https://mainnet.zklighter.elliot.ai"
# ======================================================================================

IST = ZoneInfo("Asia/Kolkata")
BAR = 300_000
PUBLIC_BASE = "https://api.bybit.com"
DEMO_BASE = "https://api-demo.bybit.com"


class ExchangeError(Exception):
    pass


# ======================================================================================
# Model + features (same maths as the research engine - checked by replay)
# ======================================================================================
class Model:
    def __init__(self, path=MODEL_FILE):
        self.path = path
        self.load()

    def load(self):
        self.M = json.load(open(self.path))
        self.mtime = os.path.getmtime(self.path)
        self.F = self.M["features"]
        self.th = float(self.M.get("threshold", 0.6))
        self.version = self.M.get("version", "?")
        self.until = self.M.get("trained_until", "?")

    def changed(self):
        try:
            return os.path.getmtime(self.path) != self.mtime
        except OSError:
            return False

    def score(self, f):
        x = [f[k] for k in self.F]
        s = self.M["base"]
        for tr in self.M["trees"]:
            k = 0
            while tr[k][0] != -1:
                fi, thr, ml, lft, rgt, _ = tr[k]
                v = x[fi]
                k = (lft if ml else rgt) if v != v else (lft if v <= thr else rgt)
            s += tr[k][5]
        return s


def _slope(ys):
    n = len(ys); xm = (n - 1) / 2; ym = sum(ys) / n
    return sum((i - xm) * (y - ym) for i, y in enumerate(ys)) / sum((i - xm) ** 2 for i in range(n))


def _bbw(C, k):
    w = C[k - 19:k + 1]; m = sum(w) / 20
    return 4 * math.sqrt(sum((v - m) ** 2 for v in w) / 19) / m


def setup(rows, btc_close, t_i, side, entry=None, model=None):
    """rows = closed 5m candles [t,o,h,l,c,turnover] (last one = the candle before t_i). side +1 long / -1 short.
    entry = price if already through the edge, else None (stop order at the edge). Returns dict or a reason (str)."""
    n = len(rows)
    if n < 2100:
        return "not enough candles"
    T = [r[0] for r in rows]; H = [r[2] for r in rows]; L = [r[3] for r in rows]; C = [r[4] for r in rows]; V = [r[5] for r in rows]
    i = n
    a = sum(max(H[k] - L[k], abs(H[k] - C[k - 1]), abs(L[k] - C[k - 1])) for k in range(i - 288, i)) / 288
    bh, bl = max(H[i - BOX:i]), min(L[i - BOX:i])
    edge = bh if side == 1 else bl
    entry = edge if entry is None else (max(edge, entry) if side == 1 else min(edge, entry))
    stop = (bh + bl) / 2
    risk = abs(entry - stop)
    if a <= 0 or risk <= 0 or risk / entry < MIN_RISK:
        return "stop too close"
    bb = [_bbw(C, k) for k in range(i - 2017, i - 1)]
    x = bb[-1]; less = sum(v < x for v in bb); eq = sum(v == x for v in bb)
    v_avg12 = sum(V[i - 2016:i]) / 2016 * 12
    vprev = sum(V[i - 72:i - 36])
    hi7, lo7 = max(H[i - 2016:i]), min(L[i - 2016:i])
    bt = []
    for k in (i - 289, i - 13, i - 1):
        v = btc_close.get(T[k])
        if v is None:
            for back in range(1, 13):
                v = btc_close.get(T[k] - back * BAR)
                if v is not None:
                    break
        bt.append(v)
    if None in bt or v_avg12 <= 0 or vprev <= 0 or hi7 <= lo7:
        return "missing data"
    r1, r4, r24 = C[i - 1] / C[i - 13] - 1, C[i - 1] / C[i - 49] - 1, C[i - 1] / C[i - 289] - 1
    b1, b24 = bt[2] / bt[1] - 1, bt[2] / bt[0] - 1
    if side == 1:
        touches = sum(1 for v in H[i - BOX:i] if v >= bh - 0.15 * a); slope = _slope(L[i - BOX:i]) / a
        pos = (C[i - 1] - bl) / (bh - bl); room = (max(H[i - 288:i]) - bh) / a; p7 = (C[i - 1] - lo7) / (hi7 - lo7)
    else:
        touches = sum(1 for v in L[i - BOX:i] if v <= bl + 0.15 * a); slope = -_slope(H[i - BOX:i]) / a
        pos = (bh - C[i - 1]) / (bh - bl); room = (bl - min(L[i - 288:i])) / a; p7 = (hi7 - C[i - 1]) / (hi7 - lo7)
    f = dict(height=(bh - bl) / a, h12=(max(H[i - 144:i]) - min(L[i - 144:i])) / a, bbw_pct=(less + (eq + 1) / 2) / 2016,
             vol_1h=sum(V[i - 12:i]) / v_avg12, vol_build=sum(V[i - BOX:i]) / vprev, touches=touches, slope=slope, pos_close=pos,
             room24=room, r1h=r1 * side, r4h=r4 * side, r24=r24 * side, btc1h=b1 * side, btc24=b24 * side, rs24=(r24 - b24) * side,
             atr_pct=a / C[i - 1] * 100, pos7d=p7, gap=abs(entry - edge) / a, risk_pct=risk / entry * 100,
             turnover_24h=sum(V[i - 288:i]), hour=(t_i // 3_600_000) % 24, dow=(t_i // 86_400_000 + 4) % 7, side=side)
    return dict(features=f, score=model.score(f) if model else None, edge=edge, entry=entry, stop=stop, side=side)


def leverage_for(stop_frac, coin_max):
    return max(1, min(MAX_LEV, int(float(coin_max or MAX_LEV)), int(1 / (stop_frac * LEV_SAFETY))))


# ======================================================================================
# Helpers
# ======================================================================================
def _dec(x):
    return Decimal(str(x))


def fmt_qty(x, step):
    d = _dec(step)
    return format(((_dec(x) / d).to_integral_value(rounding=ROUND_DOWN) * d).normalize(), "f")


def fmt_price(x, tick):
    d = _dec(tick)
    return format(((_dec(x) / d).to_integral_value(rounding=ROUND_HALF_UP) * d).normalize(), "f")


def _http_json(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers or {"User-Agent": "vis-bot"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def tg_keys():
    try:
        lines = [l.strip() for l in open(TELEGRAM_FILE).read().splitlines() if l.strip()]
    except OSError:
        return None
    return lines[:2] if len(lines) >= 2 else None


def tg_send(text):
    k = tg_keys()
    if not k:
        return False, f"{TELEGRAM_FILE} missing"
    ok, info = True, "sent"
    for i in range(0, max(len(text), 1), 3900):
        try:
            j = _http_json(f"https://api.telegram.org/bot{k[0]}/sendMessage",
                           urllib.parse.urlencode({"chat_id": k[1], "text": text[i:i + 3900]}).encode())
            if not j.get("ok"):
                ok, info = False, str(j)[:200]
        except Exception as e:
            ok, info = False, str(e)[:200]
    return ok, info


def tg_send_file(path, caption=""):
    k = tg_keys()
    if not k or not os.path.exists(path):
        return False
    bnd = uuid.uuid4().hex
    body = io.BytesIO()
    for name, val in (("chat_id", k[1]), ("caption", caption[:1000])):
        body.write(f"--{bnd}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode())
    body.write(f"--{bnd}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{os.path.basename(path)}\"\r\n"
               f"Content-Type: text/csv\r\n\r\n".encode())
    body.write(open(path, "rb").read()); body.write(f"\r\n--{bnd}--\r\n".encode())
    try:
        j = _http_json(f"https://api.telegram.org/bot{k[0]}/sendDocument", body.getvalue(),
                       {"Content-Type": f"multipart/form-data; boundary={bnd}", "User-Agent": "vis-bot"}, timeout=60)
        return bool(j.get("ok"))
    except Exception:
        return False


def tg_updates(offset):
    k = tg_keys()
    if not k:
        return []
    q = urllib.parse.urlencode({"offset": offset, "timeout": 0, "allowed_updates": json.dumps(["message"])})
    try:
        j = _http_json(f"https://api.telegram.org/bot{k[0]}/getUpdates?{q}", timeout=15)
        return j.get("result", []) if j.get("ok") else []
    except Exception:
        return []


# ======================================================================================
# Bybit: prices (always) + demo trading
# ======================================================================================
class Bybit:
    name = "bybit_demo"
    virtual = True
    label = "Bybit demo (virtual $2,000)"

    def __init__(self, key=None, secret=None):
        self.key, self.secret = key, secret

    def _req(self, method, base, path, params=None, auth=False):
        params = params or {}
        qs = urllib.parse.urlencode(params) if method == "GET" else ""
        body = json.dumps(params, separators=(",", ":")) if method == "POST" else ""
        last = ""
        for attempt in range(4):
            headers = {"User-Agent": "vis-bot", "Content-Type": "application/json"}
            if auth:
                if not self.key:
                    raise ExchangeError("Bybit API keys missing - see bybit_keys.txt")
                ts, rw = str(int(time.time() * 1000)), "10000"
                sign = hmac.new(self.secret.encode(), (ts + self.key + rw + (qs or body)).encode(), hashlib.sha256).hexdigest()
                headers.update({"X-BAPI-API-KEY": self.key, "X-BAPI-TIMESTAMP": ts, "X-BAPI-RECV-WINDOW": rw, "X-BAPI-SIGN": sign})
            req = urllib.request.Request(base + path + ("?" + qs if qs else ""), data=body.encode() if body else None,
                                         headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    j = json.loads(r.read())
            except urllib.error.HTTPError as e:
                txt = e.read().decode(errors="replace")[:300]
                if e.code == 429 or e.code >= 500:
                    last = f"HTTP {e.code}"; time.sleep(1 + attempt * 2); continue
                raise ExchangeError(f"HTTP {e.code}: {txt}")
            except Exception as e:
                last = str(e); time.sleep(1 + attempt * 2); continue
            code = j.get("retCode")
            if code == 0:
                return j.get("result", {})
            if code in (10006, 10018):
                last = "rate limit"; time.sleep(2 + attempt); continue
            raise ExchangeError(f"{code}: {j.get('retMsg')}")
        raise ExchangeError(f"network problem ({last})")

    # ---- public data
    def instruments(self):
        out, cursor = {}, ""
        while True:
            p = {"category": "linear", "limit": 1000}
            if cursor:
                p["cursor"] = cursor
            r = self._req("GET", PUBLIC_BASE, "/v5/market/instruments-info", p)
            for it in r.get("list", []):
                if it.get("quoteCoin") != "USDT" or it.get("contractType") != "LinearPerpetual":
                    continue
                lf, pf = it["lotSizeFilter"], it["priceFilter"]
                out[it["symbol"]] = dict(status=it["status"], qty_step=lf["qtyStep"], min_qty=lf["minOrderQty"], tick=pf["tickSize"],
                                         min_notional=lf.get("minNotionalValue") or "5",
                                         max_lev=(it.get("leverageFilter") or {}).get("maxLeverage") or "10")
            cursor = r.get("nextPageCursor") or ""
            if not cursor:
                return out

    def resolve(self, instr, coins):
        mapping, missing = {}, []
        for t in coins:
            for cand in (t + "USDT", "1000" + t + "USDT", t + "1000USDT", "10000" + t + "USDT", "1000000" + t + "USDT"):
                if cand in instr and instr[cand]["status"] == "Trading":
                    mapping[t] = cand; break
            else:
                missing.append(t)
        return mapping, missing

    def klines(self, symbol, limit=200, end=None):
        p = dict(category="linear", symbol=symbol, interval="5", limit=limit)
        if end:
            p["end"] = int(end)
        r = self._req("GET", PUBLIC_BASE, "/v5/market/kline", p)
        return sorted([int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[6])] for x in r["list"])

    def history(self, symbol, bars):
        out, end = {}, None
        while len(out) < bars:
            rows = self.klines(symbol, 1000, end)
            if not rows:
                break
            for r in rows:
                out[r[0]] = r
            end = rows[0][0] - 1
            if len(rows) < 1000:
                break
            time.sleep(0.05)
        return [out[k] for k in sorted(out)]

    def last_price(self, symbol):
        r = self._req("GET", PUBLIC_BASE, "/v5/market/tickers", dict(category="linear", symbol=symbol))
        return float(r["list"][0]["lastPrice"])

    # ---- trading adapter (demo)
    def markets(self, coins):
        instr = self.instruments()
        mapping, missing = self.resolve(instr, coins)
        return {tk: dict(instr[s], sym=s, data_sym=s) for tk, s in mapping.items()}, missing

    def balance(self):
        return None                                     # virtual

    def positions(self, mk):
        rev = {m["sym"]: tk for tk, m in mk.items()}
        out, cursor = {}, ""
        while True:
            p = dict(category="linear", settleCoin="USDT", limit=200)
            if cursor:
                p["cursor"] = cursor
            r = self._req("GET", DEMO_BASE, "/v5/position/list", p, auth=True)
            for x in r.get("list", []):
                size = float(x.get("size") or 0)
                if size > 0 and x["symbol"] in rev:
                    out[rev[x["symbol"]]] = dict(side=1 if x["side"] == "Buy" else -1, size=size, avg=float(x["avgPrice"]),
                                                 stop=float(x.get("stopLoss") or 0))
            cursor = r.get("nextPageCursor") or ""
            if not cursor:
                return out

    def set_leverage(self, m, x):
        try:
            self._req("POST", DEMO_BASE, "/v5/position/set-leverage",
                      dict(category="linear", symbol=m["sym"], buyLeverage=str(x), sellLeverage=str(x)), auth=True)
        except ExchangeError as e:
            if "110043" not in str(e):
                raise

    def place_entry(self, t, m, market_now):
        body = dict(category="linear", symbol=m["sym"], side="Buy" if t["side"] == 1 else "Sell", orderType="Market",
                    qty=fmt_qty(t["qty"], m["qty_step"]), positionIdx=0, orderLinkId=t["link"] + "_e", reduceOnly=False,
                    stopLoss=fmt_price(t["stop"], m["tick"]), slTriggerBy="LastPrice", tpslMode="Full", slOrderType="Market")
        if not market_now:
            body.update(triggerPrice=fmt_price(t["entry"], m["tick"]), triggerDirection=1 if t["side"] == 1 else 2, triggerBy="LastPrice")
        self._req("POST", DEMO_BASE, "/v5/order/create", body, auth=True)

    def entry_state(self, t, m, pos):
        if t["tk"] in pos:
            return "filled"
        st = self._order_status(m["sym"], t["link"] + "_e")
        if st in ("Untriggered", "New", "Created"):
            return "waiting"
        if st in ("Filled", "Triggered", "PartiallyFilled"):
            return "filled_and_closed"
        return "gone"

    def _order_status(self, symbol, link):
        r = self._req("GET", DEMO_BASE, "/v5/order/realtime", dict(category="linear", symbol=symbol, orderLinkId=link), auth=True)
        if r.get("list"):
            return r["list"][0].get("orderStatus")
        r = self._req("GET", DEMO_BASE, "/v5/order/history", dict(category="linear", symbol=symbol, orderLinkId=link), auth=True)
        return r["list"][0].get("orderStatus") if r.get("list") else None

    def cancel_entry(self, t, m):
        try:
            self._req("POST", DEMO_BASE, "/v5/order/cancel", dict(category="linear", symbol=m["sym"], orderLinkId=t["link"] + "_e"), auth=True)
        except ExchangeError as e:
            if not any(c in str(e) for c in ("110001", "170213", "170142")):
                raise

    def protect(self, t, m, p):
        if p and p.get("stop", 0) <= 0:
            self.move_stop(t, m, t["cur_stop"])

    def move_stop(self, t, m, price):
        self._req("POST", DEMO_BASE, "/v5/position/trading-stop",
                  dict(category="linear", symbol=m["sym"], stopLoss=fmt_price(price, m["tick"]), tpslMode="Full",
                       slTriggerBy="LastPrice", slOrderType="Market", positionIdx=0), auth=True)

    def close(self, t, m, p):
        self.cleanup(t, m)
        self._req("POST", DEMO_BASE, "/v5/order/create",
                  dict(category="linear", symbol=m["sym"], side="Sell" if p["side"] == 1 else "Buy", orderType="Market",
                       qty=fmt_qty(p["size"], m["qty_step"]), reduceOnly=True, positionIdx=0, orderLinkId=t["link"] + "_x"), auth=True)

    def cleanup(self, t, m):
        try:
            self._req("POST", DEMO_BASE, "/v5/order/cancel-all", dict(category="linear", symbol=m["sym"]), auth=True)
        except ExchangeError:
            pass

    def fills(self, t, m):
        out, cursor = [], ""
        while True:
            p = dict(category="linear", symbol=m["sym"], startTime=int(t["created"]), limit=100)
            if cursor:
                p["cursor"] = cursor
            r = self._req("GET", DEMO_BASE, "/v5/execution/list", p, auth=True)
            for e in r.get("list", []):
                if e.get("execType", "Trade") == "Trade" and int(e["execTime"]) >= t["created"]:
                    out.append(dict(side=1 if e["side"] == "Buy" else -1, price=float(e["execPrice"]), qty=float(e["execQty"]), fee=float(e["execFee"])))
            cursor = r.get("nextPageCursor") or ""
            if not cursor:
                return out

    def poll(self, *a):
        return

    def wallet_equity(self):
        r = self._req("GET", DEMO_BASE, "/v5/account/wallet-balance", dict(accountType="UNIFIED"), auth=True)
        return float(r["list"][0].get("totalEquity") or 0)


# ======================================================================================
# Lighter (real money). Uses the official SDK: pip install lighter-sdk (in the venv).
# ======================================================================================
class Lighter:
    name = "lighter"
    virtual = False
    label = "Lighter (real money)"
    T_LIMIT, T_MARKET, T_SL = 0, 1, 2
    TIF_IOC, TIF_GTT, TIF_POST = 0, 1, 2

    def __init__(self, keyfile=LIGHTER_KEYS_FILE, data=None, log=print):
        lines = [l.strip() for l in open(keyfile) if l.strip()]
        if len(lines) < 3:
            raise ExchangeError(f"{keyfile} needs 3 lines: account index, API key index, API private key")
        self.acct, self.key_idx, self.priv = int(lines[0]), int(lines[1]), lines[2]
        self.data = data or Bybit()          # price source for client-side triggers
        self.log = log
        self.loop = asyncio.new_event_loop()
        self.client = None
        self.watch = {}                      # client-side stop entries: link -> trade info
        self.entry_mode = "native"           # becomes "client" if Lighter refuses entry stop orders
        self._mk = None

    # ---- plumbing
    def _run(self, coro):
        return self.loop.run_until_complete(coro)

    def shutdown(self):
        """Close the SDK's network session cleanly (avoids 'Unclosed client session' warnings)."""
        c, self.client = self.client, None
        if c is None:
            return
        try:
            closer = getattr(c, "close", None) or getattr(getattr(c, "api_client", None), "close", None)
            if closer:
                r = closer()
                if asyncio.iscoroutine(r):
                    self._run(r)
        except Exception:
            pass

    def _signer(self):
        if self.client is None:
            import lighter
            self.sdk = lighter

            async def make():
                try:
                    return lighter.SignerClient(url=LIGHTER_URL, account_index=self.acct, api_private_keys={self.key_idx: self.priv})
                except TypeError:
                    return lighter.SignerClient(url=LIGHTER_URL, private_key=self.priv, account_index=self.acct, api_key_index=self.key_idx)
            self.client = self._run(make())
        return self.client

    def _get(self, path, params=None, auth=False):
        url = LIGHTER_URL + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"User-Agent": "vis-bot"}
        if auth:
            headers["Authorization"] = self._auth_token()
        last = "rate limit"
        for attempt in range(3):
            try:
                return _http_json(url, headers=headers)
            except urllib.error.HTTPError as e:
                if e.code in (429, 405):
                    last = f"HTTP {e.code} (rate limit)"; time.sleep(5 + attempt * 10); continue
                raise ExchangeError(f"Lighter HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
            except Exception as e:
                last = str(e); time.sleep(2)
        raise ExchangeError(f"Lighter network problem ({last})")

    def _auth_token(self):
        c = self._signer()
        r = c.create_auth_token_with_expiry()
        tok, err = (r if isinstance(r, tuple) else (r, None))
        if err:
            raise ExchangeError(f"auth token: {err}")
        return tok

    def _tx(self, coro):
        res = self._run(coro)
        err = res[-1] if isinstance(res, tuple) else None
        if err:
            raise ExchangeError(str(err))
        return res

    def check_keys(self):
        err = self._signer().check_client()
        if err:
            raise ExchangeError(f"API key check failed: {err}")

    # ---- markets / account
    def markets(self, coins):
        j = self._get("/api/v1/orderBookDetails")
        books = j.get("order_book_details") or j.get("orderBookDetails") or []
        by_sym = {}
        for b in books:
            sym = str(b.get("symbol", "")).upper()
            if sym not in by_sym or str(b.get("status", "")).lower() == "active":
                by_sym[sym] = b
        bybit_instr = self.data.instruments()
        bmap, _ = self.data.resolve(bybit_instr, coins)
        out, missing = {}, []
        for tk in coins:
            b = None
            for cand in (tk, "1000" + tk, "K" + tk, "1000000" + tk):
                if cand.upper() in by_sym:
                    b = by_sym[cand.upper()]; break
            if b is None or tk not in bmap:
                missing.append(tk); continue
            sd, pd_ = int(b["size_decimals"]), int(b["price_decimals"])
            lp = float(b.get("last_trade_price") or 0)
            bp = float(self.data.klines(bmap[tk], 2)[-1][4])
            factor = 10 ** round(math.log10(lp / bp)) if lp > 0 and bp > 0 else 1.0     # Lighter price = Bybit price x factor
            out[tk] = dict(market_id=int(b["market_id"]), symbol=b.get("symbol"), size_dec=sd, price_dec=pd_, factor=factor,
                           qty_step=format((Decimal(1).scaleb(-sd) * Decimal(str(factor))).normalize(), "f"),
                           tick=format((Decimal(1).scaleb(-pd_) / Decimal(str(factor))).normalize(), "f"),
                           min_qty=str(float(b.get("min_base_amount") or 0) * factor),
                           min_notional=str(max(10.0, float(b.get("min_quote_amount") or 10))),
                           max_lev="10", data_sym=bmap[tk])
        self._mk = out
        return out, missing

    def account(self):
        j = self._get("/api/v1/account", {"by": "index", "value": self.acct})
        acc = (j.get("accounts") or [j])[0]
        return acc

    def balance(self):
        acc = self.account()
        for k in ("total_asset_value", "collateral"):
            if acc.get(k) not in (None, ""):
                return float(acc[k])
        raise ExchangeError("balance not found in Lighter account data")

    def positions(self, mk):
        rev = {m["market_id"]: tk for tk, m in mk.items()}
        out = {}
        for p in self.account().get("positions", []) or []:
            size = abs(float(p.get("position") or 0))
            mid = int(p.get("market_id", -1))
            if size > 0 and mid in rev:
                m = mk[rev[mid]]
                sign = int(p.get("sign", 1))
                out[rev[mid]] = dict(side=1 if sign > 0 else -1, size=size * m["factor"], avg=float(p.get("avg_entry_price") or 0) / m["factor"], stop=None)
        return out

    def set_leverage(self, m, x):
        return                                              # Lighter: account default (cross) is used

    # ---- conversions
    @staticmethod
    def _amt(qty, m):
        return int(Decimal(str(qty / m["factor"])).scaleb(m["size_dec"]).to_integral_value(rounding=ROUND_DOWN))

    @staticmethod
    def _px(price, m):
        return int(Decimal(str(price * m["factor"])).scaleb(m["price_dec"]).to_integral_value(rounding=ROUND_HALF_UP))

    def _cid(self, t, tag):
        t.setdefault("cids", {})
        if tag not in t["cids"]:
            t["cids"][tag] = (int(time.time() * 1000) * 100 + len(t["cids"])) % (2 ** 47)
        return t["cids"][tag]

    # ---- orders
    def _market(self, m, side, qty, ref_price, cid, reduce_only):
        worst = ref_price * (1.01 if side == 1 else 0.99)
        c = self._signer()
        return self._tx(c.create_market_order(market_index=m["market_id"], client_order_index=cid, base_amount=self._amt(qty, m),
                                              avg_execution_price=self._px(worst, m), is_ask=(side == -1), reduce_only=reduce_only))

    def _stop_order(self, m, side, qty, trigger, cid, reduce_only):
        """side = direction of THIS order (+1 buy / -1 sell). Market order once the mark price reaches the trigger."""
        worst = trigger * (1.02 if side == 1 else 0.98)
        c = self._signer()
        fn = getattr(c, "create_sl_order", None)
        if fn is not None:
            try:
                return self._tx(fn(market_index=m["market_id"], client_order_index=cid, base_amount=self._amt(qty, m),
                                   trigger_price=self._px(trigger, m), price=self._px(worst, m), is_ask=(side == -1), reduce_only=reduce_only))
            except TypeError:
                pass
        return self._tx(c.create_order(market_index=m["market_id"], client_order_index=cid, base_amount=self._amt(qty, m),
                                       price=self._px(worst, m), is_ask=(side == -1), order_type=self.T_SL, time_in_force=self.TIF_IOC,
                                       reduce_only=reduce_only, trigger_price=self._px(trigger, m), order_expiry=-1))

    def _cancel(self, m, cid):
        c = self._signer()
        try:
            self._tx(c.cancel_order(market_index=m["market_id"], order_index=cid))
            return True
        except ExchangeError as e:
            self.log(f"  Lighter cancel {cid}: {e}")
            return False

    def active_orders(self, m):
        j = self._get("/api/v1/accountActiveOrders", {"account_index": self.acct, "market_id": m["market_id"]}, auth=True)
        return j.get("orders", []) or []

    # ---- adapter used by the bot
    def place_entry(self, t, m, market_now):
        side = t["side"]
        if market_now:
            px = self.data.last_price(m["data_sym"])
            self._market(m, side, t["qty"], px, self._cid(t, "e"), False)
            t["entry_mode"] = "market"
            return
        if self.entry_mode == "native":
            try:
                self._stop_order(m, side, t["qty"], t["entry"], self._cid(t, "e"), False)
                t["entry_mode"] = "native"
                return
            except ExchangeError as e:
                if any(s in str(e).lower() for s in ("reduce", "21740", "21738", "trigger")):
                    self.entry_mode = "client"
                    self.log(f"  Lighter refused an entry stop order ({e}) - switching to bot-side triggers")
                else:
                    raise
        self.watch[t["link"]] = dict(tk=t["tk"], side=side)
        t["entry_mode"] = "client"

    def poll(self, t, m):
        """bot-side stop entry: buy/sell at market once the price crosses the trigger (checked every ~2 seconds)."""
        if t.get("entry_mode") != "client" or t["link"] not in self.watch:
            return
        px = self.data.last_price(m["data_sym"])
        if (t["side"] == 1 and px >= t["entry"]) or (t["side"] == -1 and px <= t["entry"]):
            self.watch.pop(t["link"], None)
            self._market(m, t["side"], t["qty"], px, self._cid(t, "e"), False)
            t["client_filled"] = True

    def entry_state(self, t, m, pos):
        if t["tk"] in pos:
            return "filled"
        if t.get("entry_mode") == "client":
            return "filled_and_closed" if t.get("client_filled") else ("waiting" if t["link"] in self.watch else "gone")
        if t.get("entry_mode") == "market":
            return "filled_and_closed"
        cid = t.get("cids", {}).get("e")
        for o in self.active_orders(m):
            if int(o.get("client_order_index", -1)) == cid:
                return "waiting"
        return "filled_and_closed" if self.fills(t, m) else "gone"   # filled and already stopped out, or cancelled/expired

    def cancel_entry(self, t, m):
        if t.get("entry_mode") == "client":
            self.watch.pop(t["link"], None); return
        cid = t.get("cids", {}).get("e")
        if cid is not None:
            self._cancel(m, cid)

    def protect(self, t, m, p):
        if t.get("sl_cid") is None:
            size = p["size"] if p else t["qty"]
            cid = self._cid(t, "s0")
            self._stop_order(m, -t["side"], size, t["cur_stop"], cid, True)
            t["sl_cid"] = cid

    def move_stop(self, t, m, price):
        n = len([k for k in t.get("cids", {}) if k.startswith("s")])
        cid = self._cid(t, f"s{n}")
        self._stop_order(m, -t["side"], t["qty"], price, cid, True)          # new stop first ...
        old = t.get("sl_cid")
        t["sl_cid"] = cid
        if old is not None:
            self._cancel(m, old)                                              # ... then remove the old one

    def close(self, t, m, p):
        px = self.data.last_price(m["data_sym"])
        self._market(m, -p["side"], p["size"], px, self._cid(t, "x"), True)
        self.cleanup(t, m)

    def cleanup(self, t, m):
        for tag, cid in t.get("cids", {}).items():
            if tag.startswith("s"):
                self._cancel(m, cid)
        t["sl_cid"] = None

    def fills(self, t, m):
        j = self._get("/api/v1/trades", {"account_index": self.acct, "market_id": m["market_id"], "sort_by": "timestamp",
                                         "sort_dir": "desc", "limit": 100})
        out = []
        for tr in j.get("trades", []) or []:
            ts = int(tr.get("timestamp") or 0)
            if ts < t["created"] - 5000:
                continue
            we_sold = int(tr.get("ask_account_id", -1)) == self.acct
            we_bought = int(tr.get("bid_account_id", -1)) == self.acct
            if not (we_sold or we_bought):
                continue
            out.append(dict(side=-1 if we_sold else 1, price=float(tr["price"]) / m["factor"], qty=float(tr["size"]) * m["factor"], fee=0.0))
        return out


# ======================================================================================
# Candle store (always Bybit public prices)
# ======================================================================================
class Candles:
    def __init__(self, data, log):
        self.data, self.log = data, log
        self.rows, self.live = {}, {}

    def update(self, sym, bar_t):
        have = self.rows.get(sym)
        rows = self.data.history(sym, HIST_BARS) if not have or len(have) < 2100 else self.data.klines(sym, 8)
        live = [r for r in rows if r[0] == bar_t]
        closed = [r for r in rows if r[0] < bar_t]
        if live:
            self.live[sym] = live[0]
        if have and len(have) >= 2100 and closed:
            d = {r[0]: r for r in have[-30:]}
            for r in closed:
                d[r[0]] = r
            merged = have[:-30] + [d[k] for k in sorted(d)]
            if any(merged[k + 1][0] - merged[k][0] != BAR for k in range(len(merged) - 40, len(merged) - 1)):
                self.log(f"  {sym}: gap in candles - reloading history")
                merged = [r for r in self.data.history(sym, HIST_BARS) if r[0] < bar_t]
            self.rows[sym] = merged[-HIST_BARS:]
        else:
            self.rows[sym] = closed[-HIST_BARS:]
        r = self.rows[sym]
        return bool(r) and r[-1][0] == bar_t - BAR and sym in self.live and self.live[sym][0] == bar_t


# ======================================================================================
# Bot
# ======================================================================================
def make_exchange(name, data, log):
    if name == "lighter":
        return Lighter(data=data, log=log)
    k = read_bybit_keys()
    return Bybit(*k)


class Bot:
    def __init__(self, data_dir=DATA_DIR, quiet=False, ex=None, data=None, model=None, start_exchange=None):
        self.dir, self.quiet = data_dir, quiet
        os.makedirs(self.dir, exist_ok=True)
        os.makedirs(os.path.join(self.dir, "logs"), exist_ok=True)
        self.state_path = os.path.join(self.dir, "state.json")
        self.state = dict(trades={}, next_id=1, lev={}, realized={}, fees={}, paused=False, tg_offset=0, exchange="bybit_demo",
                          peak_margin=0.0, last_bar=0, last_scan={}, day_counts={}, lighter_entry_mode="native")
        if os.path.exists(self.state_path):
            self.state.update(json.load(open(self.state_path)))
        if start_exchange:
            self.state["exchange"] = start_exchange
        self.data = data or Bybit()
        self.model = model or Model()
        self.candles = Candles(self.data, self.log)
        self.ex = ex
        self.mk = {}
        self.last_light = 0
        self.last_poll = 0

    # ---------- basics
    @staticmethod
    def now_ms():
        return int(time.time() * 1000)

    def log(self, msg):
        line = f"{datetime.now(IST):%Y-%m-%d %H:%M:%S} IST | {msg}"
        if not self.quiet:
            print(line, flush=True)
        with open(os.path.join(self.dir, "events.log"), "a") as f:
            f.write(line + "\n")

    def save(self):
        tmp = self.state_path + ".tmp"
        json.dump(self.state, open(tmp, "w"))
        os.replace(tmp, self.state_path)

    def append_csv(self, name, row):
        path = os.path.join(self.dir, name)
        new = not os.path.exists(path)
        header = list(row.keys())
        if not new:
            with open(path, newline="") as f:
                header = next(csv.reader(f), header)
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore", restval="")
            if new:
                w.writeheader()
            w.writerow(row)

    def notify(self, text):
        if not self.quiet:
            tg_send(text)

    def count(self, what):
        d = datetime.now(IST).strftime("%Y-%m-%d")
        c = self.state["day_counts"].setdefault(d, {})
        c[what] = c.get(what, 0) + 1

    def active(self):
        return [t for t in self.state["trades"].values() if t["state"] != "CLOSED"]

    def exname(self):
        return self.state["exchange"]

    def start(self):
        if self.ex is None:
            self.ex = make_exchange(self.exname(), self.data, self.log)
        if isinstance(self.ex, Lighter):
            self.ex.entry_mode = self.state.get("lighter_entry_mode", "native")
        self.mk, missing = self.ex.markets(COINS)
        return missing

    def balance(self):
        if self.ex.virtual:
            return START_BALANCE + self.state["realized"].get(self.exname(), 0.0)
        return self.ex.balance()

    def margin_used(self):
        return sum(t.get("margin", 0.0) for t in self.active())

    # ---------- every 5 minutes
    def on_bar(self, bar_t):
        ok = {}
        for tk, m in self.mk.items():
            try:
                ok[tk] = self.candles.update(m["data_sym"], bar_t)
            except ExchangeError as e:
                ok[tk] = False; self.log(f"  {tk}: could not read prices ({e})")
        if sum(ok.values()) < len(self.mk) // 2:
            return False
        if self.model.changed():
            old = self.model.version
            self.model.load()
            self.log(f"Model reloaded: {old} -> {self.model.version}")
        self.end_pending(bar_t)
        self.manage_open(bar_t)
        if self.now_ms() - bar_t > 90_000:
            self.log("  prices came late this candle - no new orders this time")
        else:
            self.scan(bar_t, ok)
        self.state["last_bar"] = bar_t
        self.save()
        return True

    def scan(self, bar_t, ok):
        btc_sym = self.mk.get("BTC", {}).get("data_sym")
        btc = {r[0]: r[4] for r in self.candles.rows.get(btc_sym, [])}
        busy = {t["tk"] for t in self.active()}
        found, scores = [], {}
        for tk, m in self.mk.items():
            if not ok.get(tk):
                continue
            rows = self.candles.rows[m["data_sym"]]
            price = self.candles.live[m["data_sym"]][4]
            best = None
            for side in (1, -1):
                edge = max(r[2] for r in rows[-BOX:]) if side == 1 else min(r[3] for r in rows[-BOX:])
                through = price >= edge if side == 1 else price <= edge
                s = setup(rows, btc, bar_t, side, entry=price if through else None, model=self.model)
                if isinstance(s, dict) and (best is None or s["score"] > best["score"]):
                    best = s
            if best:
                scores[tk] = (round(best["score"], 3), "L" if best["side"] == 1 else "S")
                if best["score"] >= self.model.th and tk not in busy:
                    found.append((tk, best, rows, btc))
        top = sorted(scores.items(), key=lambda z: -z[1][0])[:5]
        self.state["last_scan"] = dict(bar=bar_t, top=top, n=len(scores))
        if bar_t % 3_600_000 == 0:
            self.log(f"Scan {len(scores)} coins - best: " + ", ".join(f"{k} {v[1]} {v[0]:.2f}" for k, v in top))
        if not found:
            return
        if self.state.get("paused"):
            self.log(f"  {len(found)} signals but bot is PAUSED"); return
        found.sort(key=lambda z: -z[1]["score"])
        for tk, s, rows, btc in found:
            self.try_place(tk, s, bar_t, rows, btc)

    def try_place(self, tk, s, bar_t, rows=None, btc=None):
        m = self.mk[tk]
        side = s["side"]
        gap = (s["entry"] > s["edge"]) if side == 1 else (s["entry"] < s["edge"])
        entry = float(fmt_price(s["entry"], m["tick"])); stop = float(fmt_price(s["stop"], m["tick"]))
        risk_unit = abs(entry - stop)
        row = dict(time_ist=datetime.fromtimestamp(bar_t / 1000, IST).strftime("%Y-%m-%d %H:%M"), coin=tk, side="LONG" if side == 1 else "SHORT",
                   score=round(s["score"], 3), entry=entry, stop=stop, stop_pct=round(risk_unit / entry * 100, 3) if entry else "",
                   type="market" if gap else "stop-entry", exchange=self.exname(), balance="", risk_usd="", lev="", qty="", notional="", margin="")

        def skip(why):
            self.append_csv("signals.csv", {**row, "action": "SKIP: " + why})
            self.log(f"  {tk} {row['side']} score {s['score']:.2f}: skipped ({why})")

        if risk_unit <= 0 or risk_unit / entry < MIN_RISK:
            return skip("stop too close after rounding")
        n_open = sum(t["state"] == "OPEN" for t in self.active())
        try:
            bal = self.balance()
        except ExchangeError as e:
            return skip(f"balance not readable ({e})")
        mini = (not self.ex.virtual) and bal < MINI_BELOW
        max_open = MINI_MAX_OPEN if mini else MAX_OPEN
        if n_open >= max_open:
            return skip(f"{max_open} trades already open")
        if len(self.active()) >= (max_open + 5 if mini else MAX_ORDERS):
            return skip("too many trades/orders open")
        risk_usd = RISK_FRAC * bal
        q = risk_usd / risk_unit
        min_notional = max(5.0, float(m["min_notional"]))
        if q * entry < min_notional or q < float(m["min_qty"] or 0):
            if not mini:
                return skip("trade too small for this coin")
            q = max(min_notional * 1.05 / entry, float(m["min_qty"] or 0))
            if q * risk_unit > MINI_MAX_RISK * bal:
                return skip("mini mode: minimum order would risk too much")
        q = float(fmt_qty(q, m["qty_step"]))
        if q <= 0:
            return skip("size rounds to zero")
        lev = leverage_for(risk_unit / entry, m.get("max_lev"))
        notional = q * entry; margin = notional / lev
        row.update(balance=round(bal, 2), risk_usd=round(q * risk_unit, 2), lev=lev, qty=fmt_qty(q, m["qty_step"]),
                   notional=round(notional, 2), margin=round(margin, 2))
        if self.margin_used() + margin > MARGIN_USE * bal:
            return skip(f"margin limit ({int(MARGIN_USE * 100)}% of balance)")
        tid = str(self.state["next_id"]); self.state["next_id"] += 1
        t = dict(id=tid, tk=tk, side=side, entry=entry, stop=stop, cur_stop=stop, risk_unit=risk_unit, qty=q, link=f"v2_{tid}_{bar_t // 1000}",
                 state="PENDING", bar=bar_t, created=self.now_ms(), score=round(s["score"], 3), lev=lev, margin=margin, risk_usd=q * risk_unit,
                 balance_at_entry=bal, best=entry, seen_bar=bar_t, fill_ms=0, kind=row["type"], exchange=self.exname(), mini=mini,
                 msg_stop=stop, sl_cid=None)
        try:
            if self.state["lev"].get(f"{self.exname()}:{tk}") != lev:
                self.ex.set_leverage(m, lev); self.state["lev"][f"{self.exname()}:{tk}"] = lev
            self.ex.place_entry(t, m, market_now=gap)
        except ExchangeError as e:
            if gap is False and rows and "rigger" in str(e) and isinstance(self.ex, Bybit):
                try:
                    px = self.data.last_price(m["data_sym"])
                    s2 = setup(rows, btc, bar_t, side, entry=px, model=self.model)
                except ExchangeError:
                    s2 = None
                if isinstance(s2, dict) and s2["score"] >= self.model.th:
                    self.log(f"  {tk}: price already through the edge - entering at market")
                    return self.try_place(tk, s2, bar_t)
            return skip(f"order refused: {e}")
        if isinstance(self.ex, Lighter):
            self.state["lighter_entry_mode"] = self.ex.entry_mode
        self.state["trades"][tid] = t
        self.count("orders placed")
        self.save()
        self.append_csv("signals.csv", {**row, "action": "ORDER PLACED"})
        self.log(f"  {tk} {row['side']} score {s['score']:.2f} {row['type']} at {entry} stop {stop} ({row['stop_pct']}%) qty {row['qty']} "
                 f"(${notional:,.0f}, {lev}x, risk ${q * risk_unit:,.2f}){' [mini]' if mini else ''} - order placed")

    def end_pending(self, bar_t):
        pend = [t for t in self.active() if t["state"] == "PENDING" and t["bar"] < bar_t]
        if not pend:
            return
        pos = self.ex.positions(self.mk)
        for t in pend:
            m = self.mk[t["tk"]]
            try:
                st = self.ex.entry_state(t, m, pos)
                if st == "waiting":
                    self.ex.cancel_entry(t, m)
                    time.sleep(0.3)
                    pos = self.ex.positions(self.mk)
                    st = self.ex.entry_state(t, m, pos)
                    if st == "waiting":
                        st = "gone"
                if st == "filled":
                    self.open_trade(t, pos[t["tk"]])
                elif st == "filled_and_closed":
                    self.open_trade(t, None); t["flat_ms"] = self.now_ms()
                else:
                    t["state"] = "CLOSED"; t["result"] = "not triggered"; self.count("orders cancelled (not triggered)")
            except ExchangeError as e:
                self.log(f"  {t['tk']}: problem ending waiting order ({e}) - will retry")

    def open_trade(self, t, p):
        t["state"] = "OPEN"; t["fill_ms"] = self.now_ms()
        m = self.mk[t["tk"]]
        side_txt = "LONG" if t["side"] == 1 else "SHORT"
        if p:
            t["qty"] = p["size"]; t["fill_price"] = p["avg"] or t["entry"]
            try:
                self.ex.protect(t, m, p)
            except ExchangeError as e:
                self.log(f"  {t['tk']}: could not set stop ({e}) - closing at market")
                self.ex.close(t, m, p); t["closing"] = True; t["exit_reason"] = "no stop possible"
            self.log(f"  {t['tk']}: {side_txt} ENTRY FILLED at {t['fill_price']} (qty {p['size']}), stop {t['stop']}")
            self.notify(f"✅ Vis {side_txt} {t['tk']} filled\nEntry {t['fill_price']:.6g} | Stop {t['stop']:.6g} ({t['risk_unit'] / t['entry'] * 100:.2f}%)\n"
                        f"Size {p['size']:g} (~${p['size'] * t['fill_price']:,.0f}) | Risk ${t['risk_usd']:,.2f} | Score {t['score']:.2f}\n{self.ex.label}")
        else:
            self.log(f"  {t['tk']}: {side_txt} entry filled and already stopped out inside the candle")
        self.count("entries filled")

    def manage_open(self, bar_t):
        op = [t for t in self.active() if t["state"] == "OPEN"]
        if not op:
            return
        pos = self.ex.positions(self.mk)
        for t in op:
            try:
                self.manage(t, pos.get(t["tk"]), bar_t)
            except ExchangeError as e:
                self.log(f"  {t['tk']}: problem while managing trade ({e}) - will retry")
        self.state["peak_margin"] = round(max(self.state.get("peak_margin", 0), self.margin_used()), 2)

    def manage(self, t, p, bar_t):
        m = self.mk[t["tk"]]
        if not p:
            if not t.get("flat_ms"):
                t["flat_ms"] = self.now_ms()
                return
            if self.now_ms() - t["flat_ms"] >= 20_000:
                try:
                    self.ex.cleanup(t, m)
                except ExchangeError:
                    pass
                self.finish_trade(t)
            return
        if t.get("closing"):
            return
        if t.get("close_now"):
            t["closing"] = True; t["exit_reason"] = "closed by /closeall"
            self.ex.close(t, m, p); self.log(f"  {t['tk']}: closing at market (/closeall)"); return
        if bar_t is None:
            return
        if bar_t >= t["bar"] + HOLD_BARS * BAR:
            t["closing"] = True; t["exit_reason"] = "8h time exit"
            self.ex.close(t, m, p); self.log(f"  {t['tk']}: 8 hours reached - closing at market"); return
        rows = [r for r in self.candles.rows.get(m["data_sym"], []) if t["seen_bar"] < r[0] < bar_t]
        side = t["side"]
        if rows:
            ext = [r[2] for r in rows] if side == 1 else [r[3] for r in rows]
            t["best"] = max([t["best"]] + ext) if side == 1 else min([t["best"]] + ext)
            t["seen_bar"] = rows[-1][0]
        entry, R = t.get("fill_price", t["entry"]), t["risk_unit"]
        if (t["best"] - entry) * side >= TRAIL_START_R * R:
            new = t["best"] - side * TRAIL_R * R
            if (new - t["cur_stop"]) * side > float(m["tick"]):
                last = self.candles.live.get(m["data_sym"], [0, 0, 0, 0, 0])[4]
                if last and (last - new) * side <= 0:
                    t["closing"] = True; t["exit_reason"] = "trailing stop"
                    self.ex.close(t, m, p)
                    self.log(f"  {t['tk']}: price already past the new trailing level - closing at market"); return
                self.ex.move_stop(t, m, new)
                first = not t.get("trailing")
                t["cur_stop"] = new; t["trailing"] = True
                self.log(f"  {t['tk']}: trailing stop moved to {fmt_price(new, m['tick'])}")
                if first or abs(new - t["msg_stop"]) >= TRAIL_MSG_STEP_R * R:
                    locked = (new - entry) * side / R
                    self.notify(f"🔄 Vis {t['tk']} trailing stop {'activated' if first else 'moved'} to {new:.6g} "
                                f"(locks {locked:+.1f}R ≈ ${locked * t['risk_usd']:+,.2f})")
                    t["msg_stop"] = new

    def light_check(self):
        act = self.active()
        if not act:
            return
        pos = self.ex.positions(self.mk)
        full = sum(1 for t in act if t["state"] == "OPEN" or (t["state"] == "PENDING" and t["tk"] in pos)) >= MAX_OPEN
        for t in act:
            m = self.mk.get(t["tk"])
            try:
                if t["state"] == "PENDING":
                    if t["tk"] in pos:
                        self.open_trade(t, pos[t["tk"]])
                    elif t.get("cancel_now") or full:
                        self.ex.cancel_entry(t, m)
                        t["state"] = "CLOSED"; t["result"] = "cancelled"
                elif t["state"] == "OPEN":
                    self.manage(t, pos.get(t["tk"]), None)
            except ExchangeError as e:
                self.log(f"  {t['tk']}: problem in check ({e})")
        self.save()

    def finish_trade(self, t):
        m = self.mk[t["tk"]]
        fl = self.ex.fills(t, m)
        side = t["side"]
        ent = [e for e in fl if e["side"] == side]; out = [e for e in fl if e["side"] == -side]
        qi, qo = sum(e["qty"] for e in ent), sum(e["qty"] for e in out)
        vi, vo = sum(e["qty"] * e["price"] for e in ent), sum(e["qty"] * e["price"] for e in out)
        fees = sum(e["fee"] for e in fl)
        pnl = (vo - vi) * side - fees
        if not (qi > 0 and abs(qi - qo) <= max(1e-12, 0.002 * qi)):
            if self.now_ms() - t.get("flat_ms", self.now_ms()) < 600_000:
                return                                      # fills not visible yet - try again later
            self.log(f"  {t['tk']}: WARNING fills incomplete (in {qi}, out {qo}) - result estimated from fills found")
            if qi <= 0:
                pnl = -t["risk_usd"]
        R = pnl / (t["risk_usd"] or 1e-9)
        outcome = t.get("exit_reason") or ("trailing stop" if t.get("trailing") else "stop loss")
        t["state"] = "CLOSED"
        ex = t.get("exchange", self.exname())
        self.state["realized"][ex] = self.state["realized"].get(ex, 0.0) + pnl
        self.state["fees"][ex] = self.state["fees"].get(ex, 0.0) + fees
        self.log(f"  {t['tk']}: CLOSED - {outcome} | {pnl:+.2f} USD ({R:+.2f}R), fees {fees:.2f}")
        self.notify(f"🏁 Vis {'LONG' if side == 1 else 'SHORT'} {t['tk']} closed - {outcome}\n"
                    f"{'+' if pnl >= 0 else '-'}${abs(pnl):,.2f} ({R:+.2f}R)\nEntry {vi / qi if qi else 0:.6g} → Exit {vo / qo if qo else 0:.6g}")
        self.count("trades closed")
        try:
            bal_after = round(self.balance(), 2)
        except ExchangeError:
            bal_after = ""
        self.append_csv("trades.csv", dict(
            id=t["id"], coin=t["tk"], side="LONG" if side == 1 else "SHORT", score=t.get("score", ""), outcome=outcome,
            opened_ist=datetime.fromtimestamp((t["fill_ms"] or t["created"]) / 1000, IST).strftime("%Y-%m-%d %H:%M"),
            closed_ist=datetime.now(IST).strftime("%Y-%m-%d %H:%M"), entry_fill=round(vi / qi, 8) if qi else "",
            exit_avg=round(vo / qo, 8) if qo else "", qty=qi, notional=round(vi, 2), lev=t["lev"], stop_pct=round(t["risk_unit"] / t["entry"] * 100, 3),
            risk_usd=round(t["risk_usd"], 2), gross_usd=round(pnl + fees, 4), fees_usd=round(fees, 4), pnl_usd=round(pnl, 4), R_net=round(R, 3),
            balance_after=bal_after, exchange=ex, mini=t.get("mini", False)))
        old = [k for k, v in self.state["trades"].items() if v["state"] == "CLOSED"]
        for k in old[:-200]:
            del self.state["trades"][k]

    # ---------- reports
    def read_trades(self, exchange=None):
        path = os.path.join(self.dir, "trades.csv")
        if not os.path.exists(path):
            return []
        out = []
        for r in csv.DictReader(open(path)):
            try:
                if exchange and r.get("exchange") != exchange:
                    continue
                out.append(dict(coin=r["coin"], side=r.get("side", ""), pnl=float(r["pnl_usd"]), fee=float(r["fees_usd"]), gross=float(r["gross_usd"]),
                                R=float(r["R_net"]), closed=datetime.strptime(r["closed_ist"], "%Y-%m-%d %H:%M").replace(tzinfo=IST),
                                outcome=r["outcome"], exchange=r.get("exchange", "")))
            except (ValueError, KeyError, TypeError):
                pass
        return out

    @staticmethod
    def summary(rows):
        if not rows:
            return "no finished trades"
        w = sum(r["pnl"] > 0 for r in rows)
        return (f"{len(rows)} trades, {w} wins / {len(rows) - w} losses ({w / len(rows) * 100:.0f}%), net {sum(r['pnl'] for r in rows):+,.2f} USD, "
                f"fees {sum(r['fee'] for r in rows):,.2f}, avg {sum(r['R'] for r in rows) / len(rows):+.3f}R")

    def monthly_table(self):
        rows = self.read_trades(self.exname())
        if not rows:
            return f"No finished trades yet on {self.exname()}."
        bym = {}
        for r in rows:
            bym.setdefault(r["closed"].strftime("%Y-%m"), []).append(r)
        lines = [f"Exchange: {self.exname()}", "Month    Trd  W   L   Net$     Fees$", "-" * 38]
        for mth in sorted(bym):
            g = bym[mth]; w = sum(r["pnl"] > 0 for r in g)
            lines.append(f"{mth}  {len(g):4d} {w:3d} {len(g) - w:3d} {sum(r['pnl'] for r in g):+8.2f} {sum(r['fee'] for r in g):8.2f}")
        lines += ["-" * 38, "All: " + self.summary(rows),
                  f"Longs: {self.summary([r for r in rows if r['side'] == 'LONG'])}",
                  f"Shorts: {self.summary([r for r in rows if r['side'] == 'SHORT'])}"]
        try:
            lines.append(f"Balance for sizing: {self.balance():,.2f} USD")
        except Exception:
            pass
        return "\n".join(lines)

    def status_text(self):
        act = self.active()
        op = [t for t in act if t["state"] == "OPEN"]; pend = [t for t in act if t["state"] == "PENDING"]
        try:
            bal = self.balance(); bal_txt = f"{bal:,.2f} USD -> risk per trade {RISK_FRAC * bal:,.2f}" + (" (mini mode)" if (not self.ex.virtual and bal < MINI_BELOW) else "")
        except Exception as e:
            bal_txt = f"not readable ({e})"
        lines = [f"Vis {BOT_VERSION} on {self.ex.label}{' (PAUSED)' if self.state.get('paused') else ''}",
                 f"Model {self.model.version} (data until {self.model.until}), threshold {self.model.th}",
                 f"Balance: {bal_txt}", f"Open trades {len(op)}, waiting orders {len(pend)}, margin {self.margin_used():,.2f} USD"]
        for t in op:
            hrs = (self.now_ms() - t["bar"]) / 3_600_000
            lines.append(f"  {t['tk']:5s} {'LONG ' if t['side'] == 1 else 'SHORT'} in {t.get('fill_price', t['entry']):.6g} stop {t['cur_stop']:.6g}, {hrs:.1f}h"
                         + (" [trailing]" if t.get("trailing") else ""))
        day = [r for r in self.read_trades(self.exname()) if r["closed"] >= datetime.now(IST) - timedelta(hours=24)]
        lines.append("Last 24h: " + self.summary(day))
        return "\n".join(lines)

    def scan_text(self):
        s = self.state.get("last_scan") or {}
        if not s:
            return "No scan yet."
        when = datetime.fromtimestamp(s["bar"] / 1000, IST).strftime("%H:%M")
        return (f"Last scan {when} IST, {s['n']} coins. Trade needs score >= {self.model.th}.\nTop scores (L=long, S=short):\n"
                + "\n".join(f"  {k:5s} {v[1]} {v[0]:+.2f}" for k, v in s["top"]))

    def maybe_daily(self):
        ist = datetime.now(IST)
        key = f"{ist:%Y-%m-%d}"
        if ist.hour < REPORT_HOUR_IST or self.state.get("last_report") == key:
            return
        first = "last_report" not in self.state
        self.state["last_report"] = key; self.save()
        if first:
            return                                          # first start: no report, no log rotation
        yday = (ist - timedelta(days=1)).strftime("%Y-%m-%d")
        counts = self.state["day_counts"].get(yday, {})
        ctext = ", ".join(f"{k} {v}" for k, v in counts.items()) or "no activity"
        ok, info = tg_send(f"📊 Vis daily report\n{self.status_text()}\n\nYesterday: {ctext}\n\n{self.monthly_table()}")
        # file with yesterday's closed trades
        rows = [r for r in csv.DictReader(open(os.path.join(self.dir, "trades.csv")))] if os.path.exists(os.path.join(self.dir, "trades.csv")) else []
        day_rows = [r for r in rows if r.get("closed_ist", "").startswith(yday)]
        if day_rows:
            p = os.path.join(self.dir, f"vis_trades_{yday}.csv")
            with open(p, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(day_rows[0].keys())); w.writeheader(); w.writerows(day_rows)
            tg_send_file(p, f"Vis trades {yday}")
            os.remove(p)
        self.log("Daily report " + ("sent" if ok else f"NOT sent ({info})"))
        self.rotate_logs(yday)
        for d in list(self.state["day_counts"]):
            if d < (ist - timedelta(days=LOG_KEEP_DAYS)).strftime("%Y-%m-%d"):
                del self.state["day_counts"][d]
        self.save()

    def rotate_logs(self, yday):
        src = os.path.join(self.dir, "events.log")
        if os.path.exists(src):
            shutil.move(src, os.path.join(self.dir, "logs", f"events-{yday}.log"))
        cutoff = time.time() - LOG_KEEP_DAYS * 86400
        for f in glob.glob(os.path.join(self.dir, "logs", "events-*.log")):
            if os.path.getmtime(f) < cutoff:
                os.remove(f)

    # ---------- Telegram commands
    def telegram_commands(self):
        k = tg_keys()
        if not k:
            return
        ups = tg_updates(self.state.get("tg_offset", 0))
        if not self.state.get("tg_ready"):
            if ups:
                self.state["tg_offset"] = ups[-1]["update_id"] + 1
            self.state["tg_ready"] = True; self.save()
            return
        for u in ups:
            self.state["tg_offset"] = u["update_id"] + 1
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != str(k[1]):
                continue
            parts = (msg.get("text") or "").strip().split()
            cmd = parts[0].split("@")[0].lower() if parts else ""
            try:
                reply = self.handle(cmd, [p for p in parts[1:]])
            except Exception as e:
                reply = f"Error: {str(e)[:200]}"
            if reply:
                tg_send(reply)
        self.save()

    def handle(self, cmd, args):
        a = " ".join(args).strip()
        if cmd in ("/start", "/help"):
            return ("Vis commands:\n/status - balance, open trades, last 24h\n/scan - latest scores\n/report - month by month\n"
                    "/trades - last 15 closed trades\n/pause - no new trades\n/resume - trade again\n/closeall YES - close everything and pause\n"
                    "/exchange - where it trades now\n/switch lighter | /switch bybit - change exchange (only with no trades open)\n"
                    "/model - model info\n/model rollback - go back to the previous model")
        if cmd == "/status":
            return self.status_text()
        if cmd == "/scan":
            return self.scan_text()
        if cmd == "/report":
            return self.monthly_table()
        if cmd == "/trades":
            rows = self.read_trades()[-15:]
            return "\n".join(f"{r['closed']:%d %b %H:%M} {r['coin']:5s} {r['side'][:1]} {r['pnl']:+8.2f} ({r['R']:+.2f}R) {r['outcome']} [{r['exchange'][:7]}]"
                             for r in rows) or "No finished trades yet."
        if cmd == "/pause":
            self.state["paused"] = True; self.save(); self.log("Paused by Telegram")
            return "Paused: no new trades. Open trades are still managed. /resume to trade again."
        if cmd == "/resume":
            self.state["paused"] = False; self.save(); self.log("Resumed by Telegram")
            return "Resumed."
        if cmd == "/closeall":
            act = self.active()
            if a.upper() != "YES":
                return (f"This cancels {sum(t['state'] == 'PENDING' for t in act)} waiting orders and closes "
                        f"{sum(t['state'] == 'OPEN' for t in act)} open trades at market, then pauses.\nSend: /closeall YES")
            for t in act:
                t["cancel_now" if t["state"] == "PENDING" else "close_now"] = True
            self.state["paused"] = True; self.save(); self.log("/closeall by Telegram")
            return "Closing everything now and pausing. Check /status in a minute."
        if cmd == "/exchange":
            extra = ""
            if isinstance(self.ex, Lighter):
                extra = f"\nEntry orders: {'exchange stop orders' if self.ex.entry_mode == 'native' else 'bot-side triggers'}"
            return f"Trading on: {self.ex.label}{extra}\nSwitch with /switch lighter or /switch bybit (only when no trades are open)."
        if cmd == "/switch":
            target = (args[0].lower() if args else "")
            target = {"lighter": "lighter", "bybit": "bybit_demo"}.get(target)
            if not target:
                return "Use /switch lighter or /switch bybit"
            if target == self.exname():
                return f"Already on {self.ex.label}."
            if self.active():
                return "There are open trades or waiting orders. Use /closeall YES first (or wait), then switch."
            if len(args) < 2 or args[1].upper() != "CONFIRM":
                warn = "REAL MONEY on Lighter." if target == "lighter" else "Bybit demo (virtual money)."
                return f"Switch to {warn}\nSend: /switch {args[0].lower()} CONFIRM"
            try:
                new_ex = make_exchange(target, self.data, self.log)
                new_mk, missing = new_ex.markets(COINS)
                if target == "lighter":
                    new_ex.check_keys(); bal = new_ex.balance()
                else:
                    bal = None
            except Exception as e:
                return f"Switch failed, still on {self.ex.label}: {str(e)[:200]}"
            if hasattr(self.ex, "shutdown"):
                self.ex.shutdown()
            self.ex, self.mk = new_ex, new_mk
            self.state["exchange"] = target; self.save()
            self.log(f"Switched exchange to {target} (missing coins: {missing or 'none'})")
            return f"Now trading on {self.ex.label}." + (f" Balance {bal:,.2f} USD." if bal is not None else "") + \
                   (f"\nCoins not on this exchange: {', '.join(missing)}" if missing else "")
        if cmd == "/model":
            if args and args[0].lower() == "rollback":
                if not os.path.exists(MODEL_PREV):
                    return "No previous model saved yet."
                if len(args) < 2 or args[1].upper() != "CONFIRM":
                    prev = json.load(open(MODEL_PREV))
                    return f"Go back from {self.model.version} to {prev.get('version')}?\nSend: /model rollback CONFIRM"
                tmp = MODEL_FILE + ".swap"
                shutil.copy(MODEL_FILE, tmp); shutil.copy(MODEL_PREV, MODEL_FILE); shutil.move(tmp, MODEL_PREV)
                self.model.load(); self.log(f"Model rolled back to {self.model.version}")
                return f"Rolled back. Now using {self.model.version} (data until {self.model.until})."
            prev = json.load(open(MODEL_PREV)).get("version") if os.path.exists(MODEL_PREV) else "none"
            return (f"Model {self.model.version}\nTrained on data until {self.model.until} ({self.model.M.get('trained_rows', '?')} setups)\n"
                    f"Threshold {self.model.th}\nPrevious model: {prev}\nRetrained automatically on 1 Jan / Apr / Jul / Oct.")
        return None

    # ---------- main loop step
    def tick(self):
        now = self.now_ms()
        bar_t = now // BAR * BAR
        if bar_t > self.state.get("last_bar", 0) and now - bar_t >= 3000:
            if now - bar_t > 120_000 and self.state.get("last_bar", 0) < bar_t - BAR:
                self.log("Started mid-candle - first scan at the next 5-minute mark")
                self.state["last_bar"] = bar_t; self.save()
            elif not self.on_bar(bar_t):
                time.sleep(3)
            return
        # bot-side entry triggers (Lighter only), every ~2 seconds
        watching = [t for t in self.active() if t["state"] == "PENDING" and t.get("entry_mode") == "client"]
        for t in watching:
            try:
                self.ex.poll(t, self.mk[t["tk"]])
                if t.get("client_filled"):
                    self.last_light = 0                      # check the fill right away
            except ExchangeError as e:
                self.log(f"  {t['tk']}: trigger check problem ({e})")
        light_every = 10_000 if any(t["state"] == "PENDING" for t in self.active()) else 20_000
        if now - self.last_light >= light_every:
            self.last_light = now
            self.light_check()
            self.maybe_daily()
            self.telegram_commands()


# ======================================================================================
# Command line
# ======================================================================================
def read_bybit_keys():
    if not os.path.exists(KEYS_FILE):
        raise ExchangeError(f"Missing {KEYS_FILE} (2 lines: Bybit DEMO API key, secret)")
    lines = [l.strip() for l in open(KEYS_FILE) if l.strip()]
    if len(lines) < 2:
        raise ExchangeError(f"{KEYS_FILE} must have 2 lines")
    return lines[0], lines[1]


def cmd_check():
    data = Bybit(); model = Model()
    instr = data.instruments()
    mapping, missing = data.resolve(instr, COINS)
    print(f"{len(mapping)} of {len(COINS)} coins found on Bybit. Missing: {', '.join(missing) or 'none'}")
    print(f"Model {model.version} (data until {model.until}), trade needs score >= {model.th}")
    print("Loading 8 days of 5-minute candles per coin (about 30 seconds) ...")
    bar_t = int(time.time() * 1000) // BAR * BAR
    hist = {tk: data.history(s, HIST_BARS) for tk, s in mapping.items()}
    btc = {r[0]: r[4] for r in hist["BTC"] if r[0] < bar_t}
    res = []
    for tk, rows in hist.items():
        closed = [r for r in rows if r[0] < bar_t]; live = [r for r in rows if r[0] == bar_t]
        price = live[0][4] if live else closed[-1][4]
        best = None
        for side in (1, -1):
            edge = max(r[2] for r in closed[-BOX:]) if side == 1 else min(r[3] for r in closed[-BOX:])
            through = price >= edge if side == 1 else price <= edge
            s = setup(closed, btc, bar_t, side, entry=price if through else None, model=model)
            if isinstance(s, dict) and (best is None or s["score"] > best["score"]):
                best = s
        res.append((tk, best, price))
    res.sort(key=lambda z: -(z[1]["score"] if z[1] else -9))
    for tk, s, price in res:
        if s:
            print(f"  {tk:6s} {'LONG ' if s['side'] == 1 else 'SHORT'} score {s['score']:+.2f}  price {price:.6g}  edge {s['edge']:.6g} "
                  f"({(price / s['edge'] - 1) * 100:+.2f}% away)  stop {s['stop']:.6g}")
        else:
            print(f"  {tk:6s} -- no setup")
    print("\nIf you see scores, prices and the model work.")


def cmd_selftest():
    ex = Bybit(*read_bybit_keys())
    ok = lambda s: print("  OK   " + s)
    print("Testing Bybit DEMO account (Vis) ...")
    ok(f"keys work - demo equity {ex.wallet_equity():,.2f} USDT")
    mk, missing = ex.markets(COINS); ok(f"{len(mk)} of {len(COINS)} coins found")
    m = mk["BTC"]; ex.set_leverage(m, 10); ok("leverage set on BTCUSDT")
    px = ex.klines(m["sym"], 5)[-1][4]
    qty = float(fmt_qty(math.ceil(max(float(m["min_qty"]), 6.0 / px) / float(m["qty_step"])) * float(m["qty_step"]), m["qty_step"]))
    t = dict(side=-1, qty=qty, entry=px * 0.8, stop=px * 0.9, link=f"v2test{int(time.time())}", tk="BTC")
    ex.place_entry(t, m, market_now=False); time.sleep(1)
    ok(f"stop-entry SELL placed 20% below price (never fills), status = {ex._order_status(m['sym'], t['link'] + '_e')}")
    ex.cancel_entry(t, m); time.sleep(1)
    ok(f"order cancelled, status = {ex._order_status(m['sym'], t['link'] + '_e')}")
    ok(f"positions readable ({len(ex.positions(mk))} open)")
    print("  " + ("OK   Telegram keys found" if tg_keys() else "--   no telegram_keys.txt"))
    print("\nAll tests passed.")


def cmd_lightertest(step):
    print(f"Lighter test step {step} ...")
    ex = Lighter(log=print)
    try:
        _lightertest(ex, step)
    finally:
        ex.shutdown()


def _lightertest(ex, step):
    try:
        import lighter  # noqa
    except ImportError:
        sys.exit("The Lighter SDK is not installed. Use the venv python: ./venv/bin/python vis.py lightertest 1")
    ex.check_keys(); print(f"  OK   API key accepted for account {ex.acct}")
    bal = ex.balance(); print(f"  OK   account value {bal:,.2f} USD")
    mk, missing = ex.markets(COINS)
    print(f"  OK   {len(mk)} of {len(COINS)} coins found on Lighter. Missing: {', '.join(missing) or 'none'}")
    for tk, m in mk.items():
        print(f"       {tk:5s} market {m['market_id']:3d} {m['symbol']:10s} price x{m['factor']:g}  min ${m['min_notional']}  min qty {m['min_qty']}")
    pos = ex.positions(mk); print(f"  OK   positions readable: {pos or 'none open'}")
    if step == "1":
        print("\nStep 1 passed. Next: lightertest 2"); return
    tk = "XRP" if "XRP" in mk else list(mk)[0]
    m = mk[tk]; px = Bybit().last_price(m["data_sym"])
    q = float(fmt_qty(max(12.0 / px, float(m["min_qty"])), m["qty_step"]))
    if step == "2":
        t = dict(tk=tk, side=1, qty=q, entry=px * 1.25, link=f"lt{int(time.time())}")
        print(f"  ..   placing a LONG stop-entry on {tk} 25% ABOVE price ({px * 1.25:.6g}), size {q} - will not fill")
        ex.place_entry(t, m, market_now=False)
        print(f"  OK   entry mode = {ex.entry_mode} ({'Lighter accepts entry stop orders' if ex.entry_mode == 'native' else 'Lighter refused - bot will trigger entries itself'})")
        time.sleep(3)
        if t.get("entry_mode") == "native":
            orders = ex.active_orders(m); print(f"  OK   active orders on {tk}: {len(orders)}")
            ex.cancel_entry(t, m); time.sleep(3)
            print(f"  OK   cancelled - active orders now: {len(ex.active_orders(m))}")
        json.dump({"lighter_entry_mode": ex.entry_mode}, open("lighter_test_result.json", "w"))
        print("\nStep 2 passed. Next: lightertest 3 (one tiny real trade)"); return
    if step == "3":
        t = dict(tk=tk, side=1, qty=q, entry=px, stop=px * 0.97, cur_stop=px * 0.97, link=f"lt{int(time.time())}", created=int(time.time() * 1000))
        print(f"  ..   BUY {q} {tk} at market (~${q * px:.2f})")
        ex.place_entry(t, m, market_now=True); time.sleep(4)
        pos = ex.positions(mk); p = pos.get(tk)
        print(f"  OK   position: {p}")
        if not p:
            sys.exit("  !!   no position seen - send a screenshot to Claude")
        ex.protect(t, m, p); time.sleep(3)
        print(f"  OK   stop-loss placed 3% below; active orders on {tk}: {len(ex.active_orders(m))}")
        ex.close(t, m, p); time.sleep(4)
        print(f"  OK   closed; position now: {ex.positions(mk).get(tk)}; active orders left: {len(ex.active_orders(m))}")
        fl = ex.fills(t, m)
        print(f"  OK   fills found: {len(fl)} -> {fl}")
        print(f"  OK   account value now {ex.balance():,.4f} USD")
        print("\nStep 3 passed. Lighter is ready.")


def cmd_run():
    bot = Bot()
    missing = bot.start()
    ex = bot.ex
    bot.log(f"Vis {BOT_VERSION} started on {ex.label}. Coins {len(bot.mk)} (missing: {', '.join(missing) or 'none'}). "
            f"Model {bot.model.version}, threshold {bot.model.th}.")
    ok, info = tg_send(f"Vis {BOT_VERSION} started - {ex.label}, {len(bot.mk)} coins, model {bot.model.version}. Send /help for commands.")
    bot.log("Telegram: " + ("connected" if ok else f"not connected ({info})"))
    errors = 0
    while True:
        try:
            bot.tick(); errors = 0
        except KeyboardInterrupt:
            bot.log("Stopped by user."); return
        except Exception:
            errors += 1
            bot.log("Unexpected problem: " + traceback.format_exc(limit=2).replace("\n", " | "))
            time.sleep(min(60, 10 * errors))
        time.sleep(2)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        print(__doc__)
    elif a[0] == "check":
        cmd_check()
    elif a[0] == "run":
        cmd_run()
    elif a[0] == "selftest":
        cmd_selftest()
    elif a[0] == "lightertest":
        cmd_lightertest(a[1] if len(a) > 1 else "1")
    elif a[0] == "report":
        b = Bot(quiet=True, ex=Bybit()); print(b.monthly_table())
    elif a[0] == "telegram":
        ok, info = tg_send("Test message from Vis v2. If you can read this, Telegram works.")
        print("Telegram:", "sent" if ok else f"FAILED - {info}")
    else:
        print(__doc__)
