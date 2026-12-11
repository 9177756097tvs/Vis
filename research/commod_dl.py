#!/usr/bin/env python3
"""
Download 1-minute candles for GOLD, SILVER, WTI OIL and BRENT OIL from Dukascopy's free history,
1 Jan 2015 -> yesterday, for the Vis commodities backtest. Only the Python standard library is used.

  python3 commod_dl.py test      # 1 minute: checks that the data source works from this server
  python3 commod_dl.py all       # full download (resumable; run it again if it stops)
  python3 commod_dl.py status    # what has been downloaded so far
  python3 commod_dl.py pack      # makes commod_part_01.bin, _02 ... (each < 24 MB) to upload to Claude

Files go to ./commod_data/<INSTRUMENT>/<YYYY-MM>.xz  (closed-market minutes are skipped).
"""
import datetime as dt
import glob
import lzma
import os
import struct
import sys
import tarfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

INSTR = {"XAUUSD": (800, 6000), "XAGUSD": (8, 150), "LIGHTCMDUSD": (5, 200), "BRENTCMDUSD": (5, 200)}
NAMES = {"XAUUSD": "gold", "XAGUSD": "silver", "LIGHTCMDUSD": "WTI oil", "BRENTCMDUSD": "Brent oil"}
START = dt.date(2015, 1, 1)
OUT = "commod_data"
URL = "https://datafeed.dukascopy.com/datafeed/{i}/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
REC_IN = struct.Struct(">Iiiiif")    # seconds from day start, open, close, low, high, volume
REC_OUT = struct.Struct(">Iiiiif")   # epoch seconds, open, close, low, high, volume
PART = 24 * 1024 * 1024


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fetch(instr, day, tries=6):
    url = URL.format(i=instr, y=day.year, m=day.month - 1, d=day.day)   # Dukascopy months start at 00
    raw = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=40) as r:
                raw = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            time.sleep(3 * (k + 1))
        except Exception:
            time.sleep(3 * (k + 1))
    if raw is None:
        raise RuntimeError(f"could not download {url}")
    if not raw:
        return []
    data = lzma.decompress(raw)
    base = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
    out = []
    for off in range(0, len(data) - len(data) % REC_IN.size, REC_IN.size):
        t, o, c, l, h, v = REC_IN.unpack_from(data, off)
        if v > 0:
            out.append((base + t, o, c, l, h, v))
    return out


def divisor(rows, lo, hi):
    if not rows:
        return None
    med = sorted(r[1] for r in rows)[len(rows) // 2]
    for d in (1, 10, 100, 1000, 10000, 100000):
        if lo <= med / d <= hi:
            return d
    return None


def first_month(instr):
    """First month with data for this market (some histories start after 2015). Cached in commod_data/<instr>/start.txt."""
    path = os.path.join(OUT, instr, "start.txt")
    if os.path.exists(path):
        y, m = map(int, open(path).read().split("-"))
        return y, m
    lo, hi = INSTR[instr]
    y, m = START.year, START.month
    last = dt.date.today()
    while dt.date(y, m, 1) < last:
        for d in range(4, 12):                       # try a few weekdays early in the month
            day = dt.date(y, m, d)
            if day.weekday() >= 5:
                continue
            try:
                rows = fetch(instr, day, tries=2)
            except Exception:
                rows = []
            if rows and divisor(rows, lo, hi):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write(f"{y}-{m}")
                log(f"{NAMES[instr]:9s} history starts {y}-{m:02d}")
                return y, m
            break                                    # one weekday per month is enough to decide
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return None


def month_days(y, m, last):
    d = dt.date(y, m, 1)
    while d.month == m and d <= last:
        yield d
        d += dt.timedelta(days=1)


def cmd_test():
    ok = True
    for instr, (lo, hi) in INSTR.items():
        for day in ((dt.date(2015, 1, 6),) if instr != "LIGHTCMDUSD" else ()) + (dt.date(2024, 3, 5),):
            try:
                rows = fetch(instr, day)
            except Exception as e:
                print(f"FAIL  {NAMES[instr]:9s} {day}: {e}"); ok = False; continue
            dv = divisor(rows, lo, hi)
            if not rows or not dv:
                print(f"FAIL  {NAMES[instr]:9s} {day}: {len(rows)} candles, price scale not recognised"); ok = False; continue
            t, o, c, l, h, v = rows[0]
            print(f"OK    {NAMES[instr]:9s} {day}: {len(rows):5d} candles, first {dt.datetime.fromtimestamp(t, dt.timezone.utc):%H:%M} UTC "
                  f"open {o / dv:,.3f}")
    fm = first_month("LIGHTCMDUSD")
    print(f"WTI oil history starts: {fm[0]}-{fm[1]:02d}" if fm else "WTI oil: no history found")
    print("\nReady - start the full download." if ok or fm else "\nSome tests failed - send Claude a screenshot.")


def cmd_all():
    last = dt.date.today() - dt.timedelta(days=1)
    cur = (last.year, last.month)
    for instr in INSTR:
        os.makedirs(os.path.join(OUT, instr), exist_ok=True)
        fm = first_month(instr)
        if fm is None:
            log(f"{NAMES[instr]:9s} no data found - skipped"); continue
        y, m = fm
        while (y, m) <= cur:
            path = os.path.join(OUT, instr, f"{y}-{m:02d}.xz")
            if not (os.path.exists(path) and (y, m) != cur):
                days = list(month_days(y, m, last))
                try:
                    with ThreadPoolExecutor(4) as ex:
                        parts = list(ex.map(lambda d: fetch(instr, d), days))
                    rows = sorted(r for p in parts for r in p)
                    blob = b"".join(REC_OUT.pack(*r) for r in rows)
                    with open(path + ".tmp", "wb") as f:
                        f.write(lzma.compress(blob, preset=6))
                    os.replace(path + ".tmp", path)
                    log(f"{NAMES[instr]:9s} {y}-{m:02d}: {len(rows):,} candles")
                except Exception as e:
                    log(f"{NAMES[instr]:9s} {y}-{m:02d}: FAILED ({e}) - will retry on the next run")
            m += 1
            if m == 13:
                y, m = y + 1, 1
    log("download finished - now run:  python3 commod_dl.py status")


def cmd_status():
    total = 0
    for instr in INSTR:
        files = sorted(glob.glob(os.path.join(OUT, instr, "*.xz")))
        size = sum(os.path.getsize(f) for f in files)
        total += size
        span = f"{os.path.basename(files[0])[:7]} -> {os.path.basename(files[-1])[:7]}" if files else "-"
        print(f"{NAMES[instr]:9s} {len(files):4d} months  {span}  {size / 1e6:6.1f} MB")
    print(f"total {total / 1e6:.1f} MB")


def cmd_pack():
    tar = "commod_data.tar"
    with tarfile.open(tar, "w") as t:
        t.add(OUT)
    for old in glob.glob("commod_part_*.bin"):
        os.remove(old)
    n = 0
    with open(tar, "rb") as f:
        while True:
            chunk = f.read(PART)
            if not chunk:
                break
            n += 1
            with open(f"commod_part_{n:02d}.bin", "wb") as p:
                p.write(chunk)
    os.remove(tar)
    print(f"{n} file(s) to upload to Claude:")
    for p in sorted(glob.glob("commod_part_*.bin")):
        print(f"  {os.path.abspath(p)}   {os.path.getsize(p) / 1e6:.1f} MB")


if __name__ == "__main__":
    {"test": cmd_test, "all": cmd_all, "status": cmd_status, "pack": cmd_pack}.get(
        sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
