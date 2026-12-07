#!/usr/bin/env python3
"""kalshi15m: live state of Kalshi's BTC 15-minute "up or down" market (series KXBTC15M).

Robinhood's 15-minute BTC event contracts are listed on Kalshi. This reads Kalshi's public,
unauthenticated market-data API (host api.elections.kalshi.com must be allowed by the network).

Contract: YES if the 60-second average of CF Benchmarks' BRTI before close is >= the target,
where the target is the 60-second BRTI average before the window opened.

  python3 tools/kalshi15m.py            # current open market as JSON
  python3 tools/kalshi15m.py --watch [--resume]   # --resume: skip the current window's past events
                                        # one line per event, for a background monitor:
                                        #   OPEN   when a new window opens
                                        #   CHECK  at 8 and 4 minutes before close
                                        #   BASIS  ~30s before close: sample the Robinhood mark
                                        #          (the midpoint of the settlement average)
                                        #   ERROR  when the API fails 3 times in a row
"""
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = "KXBTC15M"
CHECK_AT_MIN_LEFT = (8.0, 4.0)


def get(path, tries=4):
    """GET with retry: HTTP 429 (rate limit) and 5xx back off 2, 4, 8 s; other errors raise at once."""
    req = urllib.request.Request(API + path, headers={"Accept": "application/json", "User-Agent": "rh-agents/1.0"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if i == tries - 1 or not (e.code == 429 or e.code >= 500):
                raise
            time.sleep(2 ** (i + 1))


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def current():
    ms = get(f"/markets?series_ticker={SERIES}&status=open&limit=10").get("markets", [])
    if not ms:
        return None
    m = sorted(ms, key=lambda x: x["close_time"])[0]
    # The list endpoint's prices can lag by minutes (seen 67c listed vs 89c live). Re-read the
    # single-market endpoint, which matches the live orderbook, for every price we act on.
    try:
        m = get(f"/markets/{m['ticker']}").get("market") or m
    except Exception:
        pass
    # Freshest of all: the orderbook itself (both summary endpoints trail it by seconds, and quotes
    # move ~10c in seconds near the strike). Best YES ask = 1 - best NO bid, and vice versa.
    try:
        ob = get(f"/markets/{m['ticker']}/orderbook").get("orderbook_fp") or {}
        yb = max((float(p) for p, _ in ob.get("yes_dollars") or []), default=None)
        nb = max((float(p) for p, _ in ob.get("no_dollars") or []), default=None)
        if yb is not None and nb is not None:
            m = dict(m, yes_bid_dollars=yb, no_bid_dollars=nb,
                     yes_ask_dollars=round(1 - nb, 4), no_ask_dollars=round(1 - yb, 4))
    except Exception:
        pass
    now = datetime.now(timezone.utc)
    close = datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
    opened = datetime.fromisoformat(m["open_time"].replace("Z", "+00:00"))
    return {
        "ticker": m["ticker"],
        "title": m.get("title"),
        "target": f(m.get("floor_strike")),
        "strike_type": m.get("strike_type"),
        "open_time": m["open_time"],
        "close_time": m["close_time"],
        "minutes_left": round((close - now).total_seconds() / 60, 2),
        "minutes_elapsed": round((now - opened).total_seconds() / 60, 2),
        "yes_bid": f(m.get("yes_bid_dollars")), "yes_ask": f(m.get("yes_ask_dollars")),
        "no_bid": f(m.get("no_bid_dollars")), "no_ask": f(m.get("no_ask_dollars")),
        "yes_ask_size": f(m.get("yes_ask_size_fp")), "yes_bid_size": f(m.get("yes_bid_size_fp")),
        "last": f(m.get("last_price_dollars")),
        "volume": f(m.get("volume_fp")),
        "status": m.get("status"),
        "fetched_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def watch(resume=False):
    """resume=True: on restart, stay silent about the current window's OPEN and any checks already past."""
    seen_open, fired, fails = None, set(), 0
    while True:
        try:
            c = current()
            fails = 0
        except Exception as e:  # network or API error
            fails += 1
            if fails == 3:
                print(f"ERROR kalshi api failing: {e}", flush=True)
            time.sleep(20)
            continue
        if c:
            if c["ticker"] != seen_open and resume:
                resume = False
                seen_open = c["ticker"]
                fired = {t for t in CHECK_AT_MIN_LEFT if c["minutes_left"] <= t}
            elif c["ticker"] != seen_open and c["target"] is not None:  # target can post seconds after open
                seen_open = c["ticker"]
                fired = set()
                print(f"OPEN {c['ticker']} target={c['target']} close={c['close_time']} "
                      f"yes={c['yes_bid']}/{c['yes_ask']}", flush=True)
            for t in CHECK_AT_MIN_LEFT:
                if t not in fired and c["minutes_left"] <= t and c["minutes_left"] > 3.0:
                    fired.add(t)
                    print(f"CHECK {c['ticker']} minutes_left={c['minutes_left']} target={c['target']} "
                          f"yes={c['yes_bid']}/{c['yes_ask']} no={c['no_bid']}/{c['no_ask']}", flush=True)
            if "basis" not in fired and 0.25 < c["minutes_left"] <= 0.65:
                fired.add("basis")
                print(f"BASIS {c['ticker']} minutes_left={c['minutes_left']} "
                      f"(quote the Robinhood mark now; next window's target is the 60s BRTI average ending at close)",
                      flush=True)
        time.sleep(5 if c and c["minutes_left"] <= 1.2 else 15)


if __name__ == "__main__":
    if "--watch" in sys.argv:
        watch(resume="--resume" in sys.argv)
    else:
        c = current()
        print(json.dumps(c, indent=2) if c else json.dumps({"error": "no open KXBTC15M market"}))
