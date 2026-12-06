#!/usr/bin/env python3
"""btc15m_eval: one-shot YES / NO / NO TRADE call on the live Kalshi BTC 15-minute market.

Inputs that need the Robinhood MCP (the agent passes them in):
  --mark    Robinhood BTC-USD mark price
  --hv      scanner realized vols, VALUE:BAR, repeatable (e.g. 0.65:1m 0.51:1m 0.80:15m)
Everything else is fetched live from Kalshi (tools/kalshi15m.py).

Basis: settlement uses CF Benchmarks BRTI, not Robinhood's quote. Each time a window opens, record
`basis add <mark_at_open - target>`; the evaluator shifts the mark by the mean basis and also
prices at +/- max(2 x basis stdev, $25), keeping the worst case. Unknown basis is never ignored.

Fees per contract (conservative): Kalshi taker 0.07*P*(1-P) + Robinhood $0.01.

  python3 tools/btc15m_eval.py basis add 42.15
  python3 tools/btc15m_eval.py eval --mark 43696.49 --hv 0.65:1m --hv 0.51:1m --hv 0.80:15m --equity 4
"""
import argparse
import json
import math
import os
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASIS = os.path.join("logs", "btc_basis.json")
MIN_EDGE, MIN_MIN, MAX_MIN, P_FLOOR = 0.03, 3.0, 60.0, 0.10


def load_basis():
    try:
        return json.load(open(BASIS))
    except (OSError, ValueError):
        return []


def run(args):
    out = subprocess.run([sys.executable, *args], capture_output=True, text=True, check=False)
    try:
        return json.loads(out.stdout)
    except ValueError:
        sys.exit(json.dumps({"error": f"{args[0]} failed", "stderr": out.stderr[-500:]}))


def fee(p):
    return 0.07 * p * (1 - p) + 0.01


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("basis")
    b.add_argument("action", choices=["add", "show", "reset", "pending", "close"])
    b.add_argument("value", nargs="?", type=float)
    e = sub.add_parser("eval")
    e.add_argument("--mark", type=float, required=True)
    e.add_argument("--hv", action="append", required=True)
    e.add_argument("--equity", type=float, required=True)
    e.add_argument("--risk-pct", type=float, default=0.01)
    e.add_argument("--kelly", type=float, default=0.25)
    e.add_argument("--hv-scale", type=float, default=1.75,
                   help="also price every --hv scaled by this factor (kept alongside the raw HVs, so it only widens "
                        "the worst-case range). 1.75 from the first 48 settled calls: raw scanner HV was overconfident "
                        "(model said <10%%, YES happened 33%%); x1.75-2.0 minimised Brier and log loss. 1 disables.")
    o = ap.parse_args()

    if o.cmd == "basis":
        data = load_basis()
        pend = os.path.join("logs", "btc_basis_pending.json")
        if o.action == "reset":
            data = []
            os.makedirs("logs", exist_ok=True)
            json.dump(data, open(BASIS, "w"))
        if o.action == "pending":  # value = Robinhood mark sampled ~30s before close
            os.makedirs("logs", exist_ok=True)
            json.dump({"mark": o.value}, open(pend, "w"))
            print(json.dumps({"pending_mark": o.value}))
            return
        if o.action == "close":  # value = the new window's target (BRTI 60s average)
            try:
                m = json.load(open(pend))["mark"]
            except (OSError, ValueError, KeyError):
                sys.exit(json.dumps({"error": "no pending mark"}))
            os.remove(pend)
            o.value, o.action = round(m - o.value, 2), "add"
        if o.action == "add":
            data = (data + [o.value])[-40:]
            os.makedirs("logs", exist_ok=True)
            json.dump(data, open(BASIS, "w"))
        print(json.dumps({"n": len(data), "mean": round(statistics.mean(data), 2) if data else None,
                          "stdev": round(statistics.stdev(data), 2) if len(data) > 1 else None}))
        return

    k = run([os.path.join(HERE, "kalshi15m.py")])
    if "error" in k:
        sys.exit(json.dumps(k))
    M = k["minutes_left"]
    data = load_basis()
    mean_b = statistics.mean(data) if data else 0.0
    sd_b = statistics.stdev(data) if len(data) > 1 else None
    if sd_b is None:
        band = max(abs(mean_b), 50.0)
    else:
        band = max(2 * sd_b / math.sqrt(len(data)) + 10.0, 15.0)  # 2 SE of mean + $10 drift allowance
    spot = o.mark - mean_b
    spots = [spot - band, spot, spot + band]

    out = {"ticker": k["ticker"], "close_time": k["close_time"], "minutes_left": M, "target": k["target"],
           "rh_mark": o.mark, "basis_mean": round(mean_b, 2), "basis_band": round(band, 2),
           "brti_estimate": round(spot, 2), "yes_bid_ask": [k["yes_bid"], k["yes_ask"]],
           "no_bid_ask": [k["no_bid"], k["no_ask"]]}
    if not (MIN_MIN <= M <= MAX_MIN):
        out.update(call="NO TRADE", why=f"{M} min left, outside {MIN_MIN}-{MAX_MIN}")
        print(json.dumps(out, indent=2))
        return
    if None in (k["yes_ask"], k["no_ask"]) or k["yes_ask"] <= 0 or k["no_ask"] <= 0:
        out.update(call="NO TRADE", why="no ask on one side")
        print(json.dumps(out, indent=2))
        return

    hvs = list(o.hv)
    if o.hv_scale and o.hv_scale != 1.0:
        for h in o.hv:
            v, bar = h.split(":")
            hvs.append(f"{float(v) * o.hv_scale:.4f}:{bar}")
    lo, hi, med = 1.0, 0.0, []
    for s in spots:
        r = run([os.path.join(HERE, "eventcalc.py"), "--spot", str(s), "--above", str(k["target"]),
                 "--minutes", str(M), "--settle-avg-sec", "60", "--yes", "0.5",
                 *sum([["--hv", h] for h in hvs], [])])
        lo, hi = min(lo, r["p_yes_range"][0]), max(hi, r["p_yes_range"][1])
        med.append(r["p_yes_median"])
    ya, na = k["yes_ask"], k["no_ask"]
    e_yes = lo - ya - fee(ya)
    e_no = (1 - hi) - na - fee(na)
    out.update(p_yes_worst_range=[round(lo, 4), round(hi, 4)], p_yes_center=med[1],
               fees={"yes": round(fee(ya), 4), "no": round(fee(na), 4)},
               edge_yes=round(e_yes, 4), edge_no=round(e_no, 4))

    side = None
    if e_yes >= MIN_EDGE and e_yes >= e_no:
        side, edge, cost, pw = "YES", e_yes, ya + fee(ya), lo
    elif e_no >= MIN_EDGE:
        side, edge, cost, pw = "NO", e_no, na + fee(na), 1 - hi
    if side and not (P_FLOOR <= pw <= 1 - P_FLOOR):
        out.update(call="NO TRADE", why=f"{side} edge {edge:+.3f} but worst-case win prob {pw:.3f} is outside "
                                        f"{P_FLOOR}-{1 - P_FLOOR} (tail too model-sensitive)")
    elif side:
        bb = (1 - cost) / cost
        kf = max(0.0, (pw * bb - (1 - pw)) / bb)
        budget = min(o.equity * o.risk_pct, o.equity * kf * o.kelly)
        n = math.floor(budget / cost)
        out.update(call=f"BUY {side}", price=ya if side == "YES" else na, edge_per_contract=round(edge, 4),
                   worst_case_win_prob=round(pw, 4), contracts=n, max_loss=round(n * cost, 2),
                   expected_profit=round(n * edge, 2),
                   note=None if n >= 1 else f"not tradable at equity ${o.equity:.2f} (1 contract costs ${cost:.2f})")
    else:
        out.update(call="NO TRADE", why=f"worst-case edge YES {e_yes:+.3f} / NO {e_no:+.3f} < {MIN_EDGE}")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
