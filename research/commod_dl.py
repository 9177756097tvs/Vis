#!/usr/bin/env python3
"""
Download 1-minute candles from Dukascopy's free history, 1 Jan 2015 -> yesterday, for the Vis backtest on
gold, silver, WTI + Brent oil, US500, US100 and 7 forex pairs. Only the Python standard library is used.

  python3 commod_dl.py test      # 1 minute: checks that the data source works from this server
  python3 commod_dl.py auto      # EVERYTHING: download (up to 4 passes to fill gaps) + status + pack
  python3 commod_dl.py all       # one download pass (resumable; run it again if it stops)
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

# instrument: (lowest, highest plausible price) - used to recognise the price scale
INSTR = {"XAUUSD": (800, 6000), "XAGUSD": (8, 150), "LIGHTCMDUSD": (5, 200), "BRENTCMDUSD": (5, 200),
         "USA500IDXUSD": (1500, 9000), "USATECHIDXUSD": (3000, 32000),
         "EURUSD": (0.8, 1.7), "GBPUSD": (1.0, 2.0), "USDJPY": (70, 200), "AUDUSD": (0.5, 1.2),
         "USDCAD": (0.9, 1.7), "USDCHF": (0.6, 1.3), "NZDUSD": (0.45, 1.0)}
NAMES = {"XAUUSD": "gold", "XAGUSD": "silver", "LIGHTCMDUSD": "WTI oil", "BRENTCMDUSD": "Brent oil",
         "USA500IDXUSD": "US500", "USATECHIDXUSD": "US100", "EURUSD": "EURUSD", "GBPUSD": "GBPUSD",
         "USDJPY": "USDJPY", "AUDUSD": "AUDUSD", "USDCAD": "USDCAD", "USDCHF": "USDCHF", "NZDUSD": "NZDUSD"}
START = dt.date(2015, 1, 1)
OUT = "commod_data"
URL = "https://datafeed.dukascopy.com/datafeed/{i}/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
REC_IN = struct.Struct(">Iiiiif")    # seconds from day start, open, close, low, high, volume
REC_OUT = struct.Struct(">Iiiiif")   # epoch seconds, open, close, low, high, volume
PART = 24 * 1024 * 1024


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def download(instr, day, tries=7):
    """Raw .bi5 bytes for one day (b"" if the day has no file). Waits politely when the server is busy."""
    url = URL.format(i=instr, y=day.year, m=day.month - 1, d=day.day)   # Dukascopy months start at 00
    err = ""
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return b""
            err = f"HTTP {e.code}"
        except Exception as e:
            err = type(e).__name__
        time.sleep([5, 10, 20, 40, 60, 90, 120][k])
    raise RuntimeError(f"{err} for {url}")


def parse(raw, day):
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


def fetch(instr, day, tries=7):
    return parse(download(instr, day, tries), day)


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
                rows = fetch(instr, day, tries=5)      # patient: a busy server must not look like "no data"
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
        if d.weekday() != 5:                 # Saturday: every market here is closed
            yield d
        d += dt.timedelta(days=1)


def cmd_test():
    ok = True
    day = dt.date(2024, 3, 5)
    for instr, (lo, hi) in INSTR.items():
        try:
            rows = fetch(instr, day, tries=3)
        except Exception as e:
            print(f"FAIL  {NAMES[instr]:9s} {day}: {e}"); ok = False; continue
        dv = divisor(rows, lo, hi)
        if not rows or not dv:
            print(f"FAIL  {NAMES[instr]:9s} {day}: {len(rows)} candles, price scale not recognised"); ok = False; continue
        t, o, c, l, h, v = rows[0]
        print(f"OK    {NAMES[instr]:9s} {day}: {len(rows):5d} candles, open {o / dv:,.5g}")
    print("\nAll tests passed - start the download." if ok else "\nSome tests failed - send Claude a screenshot.")


def cmd_all():
    last = dt.date.today() - dt.timedelta(days=1)
    cur = (last.year, last.month)
    total_missing = 0
    for instr in INSTR:
        os.makedirs(os.path.join(OUT, instr, "days"), exist_ok=True)
        fm = first_month(instr)
        if fm is None:
            log(f"{NAMES[instr]:9s} no data found - skipped"); continue
        y, m = fm
        while (y, m) <= cur:
            path = os.path.join(OUT, instr, f"{y}-{m:02d}.xz")
            if not (os.path.exists(path) and (y, m) != cur):
                days = list(month_days(y, m, last))
                missing = 0
                for d in days:                                   # one request at a time, keep each finished day
                    dp = os.path.join(OUT, instr, "days", f"{d}.bi5")
                    if os.path.exists(dp) and (d != last):
                        continue
                    try:
                        raw = download(instr, d)
                        with open(dp + ".tmp", "wb") as f:
                            f.write(raw)
                        os.replace(dp + ".tmp", dp)
                    except Exception as e:
                        missing += 1
                        log(f"{NAMES[instr]:9s} {d}: {e}")
                    time.sleep(0.3)
                if missing:
                    total_missing += missing
                    log(f"{NAMES[instr]:9s} {y}-{m:02d}: {missing} day(s) still missing - next run fills them")
                else:
                    rows = []
                    for d in days:
                        dp = os.path.join(OUT, instr, "days", f"{d}.bi5")
                        rows += parse(open(dp, "rb").read(), d)
                    rows.sort()
                    blob = b"".join(REC_OUT.pack(*r) for r in rows)
                    with open(path + ".tmp", "wb") as f:
                        f.write(lzma.compress(blob, preset=6))
                    os.replace(path + ".tmp", path)
                    if (y, m) != cur:
                        for d in days:
                            os.remove(os.path.join(OUT, instr, "days", f"{d}.bi5"))
                    log(f"{NAMES[instr]:9s} {y}-{m:02d}: {len(rows):,} candles")
            m += 1
            if m == 13:
                y, m = y + 1, 1
    log(f"download pass finished ({total_missing} day(s) missing)")
    return total_missing


def cmd_auto():
    for p in range(1, 5):
        log(f"=== pass {p} ===")
        if cmd_all() == 0:
            break
        time.sleep(300)
    cmd_status()
    cmd_pack()
    log("ALL DONE")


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
        t.add(OUT, filter=lambda ti: None if "/days" in ti.name else ti)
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
    {"test": cmd_test, "auto": cmd_auto, "all": cmd_all, "status": cmd_status, "pack": cmd_pack}.get(
        sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
