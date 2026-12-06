#!/usr/bin/env python3
"""futcalc: exact futures position sizing and trade math.

Contract specs are CME standards. Confirm them in the Robinhood app before you trade
(Robinhood shows the multiplier and margin on each contract page).

Usage:
  python3 tools/futcalc.py --symbol /MESH27 --side long --entry 7371.5 --stop 7220 \
      --target 7675 --equity 25000 --risk-pct 0.02 [--atr 151.3] [--margin 1600]
  python3 tools/futcalc.py --list        # show the spec table

Outputs JSON: point value, ticks, $ risk per contract, contracts allowed by the risk budget,
reward:risk, breakeven win rate, stop distance in ATRs, and the margin check (if --margin given).
"""
import argparse
import json
import math
import re
import sys

# root: (description, $ per 1.0 price move, tick size)
SPECS = {
    "MES": ("Micro E-mini S&P 500", 5.0, 0.25),
    "ES": ("E-mini S&P 500", 50.0, 0.25),
    "MNQ": ("Micro E-mini Nasdaq-100", 2.0, 0.25),
    "NQ": ("E-mini Nasdaq-100", 20.0, 0.25),
    "MYM": ("Micro E-mini Dow", 0.5, 1.0),
    "YM": ("E-mini Dow", 5.0, 1.0),
    "M2K": ("Micro E-mini Russell 2000", 5.0, 0.10),
    "RTY": ("E-mini Russell 2000", 50.0, 0.10),
    "MGC": ("Micro Gold (10 oz)", 10.0, 0.10),
    "GC": ("Gold (100 oz)", 100.0, 0.10),
    "SIL": ("Micro Silver (1,000 oz)", 1000.0, 0.005),
    "SI": ("Silver (5,000 oz)", 5000.0, 0.005),
    "MHG": ("Micro Copper (2,500 lb)", 2500.0, 0.0005),
    "HG": ("Copper (25,000 lb)", 25000.0, 0.0005),
    "MCL": ("Micro WTI Crude (100 bbl)", 100.0, 0.01),
    "CL": ("WTI Crude (1,000 bbl)", 1000.0, 0.01),
    "NG": ("Henry Hub Nat Gas (10,000 MMBtu)", 10000.0, 0.001),
    "RB": ("RBOB Gasoline (42,000 gal)", 42000.0, 0.0001),
    "M6E": ("Micro EUR/USD (12,500 EUR)", 12500.0, 0.0001),
    "6E": ("EUR/USD (125,000 EUR)", 125000.0, 0.00005),
    "M6B": ("Micro GBP/USD (6,250 GBP)", 6250.0, 0.0001),
    "6B": ("GBP/USD (62,500 GBP)", 62500.0, 0.0001),
    "M6A": ("Micro AUD/USD (10,000 AUD)", 10000.0, 0.0001),
    "6A": ("AUD/USD (100,000 AUD)", 100000.0, 0.00005),
    "MCD": ("Micro CAD/USD (10,000 CAD)", 10000.0, 0.0001),
    "6C": ("CAD/USD (100,000 CAD)", 100000.0, 0.00005),
    "MSF": ("Micro CHF/USD (12,500 CHF)", 12500.0, 0.0001),
    "6S": ("CHF/USD (125,000 CHF)", 125000.0, 0.00005),
    "6N": ("NZD/USD (100,000 NZD)", 100000.0, 0.00005),
    "6J": ("JPY/USD (12,500,000 JPY)", 12500000.0, 0.0000005),
}
MONTHS = "FGHJKMNQUVXZ"


def root_of(symbol):
    s = symbol.lstrip("/").upper()
    m = re.fullmatch(r"([A-Z0-9]+?)([%s])(\d{2})" % MONTHS, s)
    if not m:
        return None, None
    return m.group(1), m.group(2) + m.group(3)


def round_tick(x, tick, mode):
    n = x / tick
    n = math.floor(n + 1e-9) if mode == "down" else math.ceil(n - 1e-9) if mode == "up" else round(n)
    return round(n * tick, 10)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--symbol")
    ap.add_argument("--side", choices=["long", "short"])
    ap.add_argument("--entry", type=float)
    ap.add_argument("--stop", type=float)
    ap.add_argument("--target", type=float)
    ap.add_argument("--equity", type=float)
    ap.add_argument("--risk-pct", type=float, default=0.02, help="decimal, e.g. 0.02")
    ap.add_argument("--atr", type=float, help="daily ATR(14) in price units")
    ap.add_argument("--margin", type=float, help="initial margin per contract from the Robinhood app")
    ap.add_argument("--fees", type=float, default=0.0, help="round-trip fees per contract, $")
    a = ap.parse_args()

    if a.list:
        print(json.dumps({k: {"name": v[0], "point_value": v[1], "tick": v[2], "tick_value": round(v[1] * v[2], 4)}
                          for k, v in SPECS.items()}, indent=2))
        return
    need = [a.symbol, a.side, a.entry, a.stop, a.target, a.equity]
    if any(v is None for v in need):
        ap.error("--symbol --side --entry --stop --target --equity are required")

    root, month = root_of(a.symbol)
    if root not in SPECS:
        print(json.dumps({"error": f"no verified spec for '{a.symbol}' (root {root}). "
                                   "Do not size it; get the multiplier from the Robinhood app."}))
        sys.exit(2)
    name, pv, tick = SPECS[root]

    if a.side == "long" and not (a.stop < a.entry < a.target):
        print(json.dumps({"error": "long requires stop < entry < target"})); sys.exit(2)
    if a.side == "short" and not (a.target < a.entry < a.stop):
        print(json.dumps({"error": "short requires target < entry < stop"})); sys.exit(2)

    # snap prices to valid ticks, rounding against yourself
    entry = round_tick(a.entry, tick, "nearest")
    stop = round_tick(a.stop, tick, "down" if a.side == "long" else "up")
    target = round_tick(a.target, tick, "down" if a.side == "long" else "up")

    stop_dist = abs(entry - stop)
    tgt_dist = abs(target - entry)
    risk_1 = stop_dist * pv + a.fees
    reward_1 = tgt_dist * pv - a.fees
    budget = a.equity * a.risk_pct
    contracts = math.floor(budget / risk_1) if risk_1 > 0 else 0
    rr = reward_1 / risk_1 if risk_1 > 0 else None

    res = {
        "contract": {"symbol": a.symbol.upper(), "root": root, "month": month, "name": name,
                     "point_value": pv, "tick": tick, "tick_value": round(pv * tick, 4)},
        "prices_tick_rounded": {"entry": entry, "stop": stop, "target": target},
        "stop_distance": {"points": round(stop_dist, 10), "ticks": round(stop_dist / tick),
                          "atr_multiple": round(stop_dist / a.atr, 2) if a.atr else None},
        "per_contract": {"risk_$": round(risk_1, 2), "reward_$": round(reward_1, 2)},
        "reward_to_risk": round(rr, 3) if rr else None,
        "breakeven_win_rate": round(1 / (1 + rr), 4) if rr and rr > 0 else None,
        "risk_budget_$": round(budget, 2),
        "contracts_allowed": contracts,
        "total_risk_$": round(contracts * risk_1, 2),
        "total_risk_pct_equity": round(contracts * risk_1 / a.equity, 4),
        "notional_$": round(contracts * entry * pv, 2),
        "notional_leverage_x": round(contracts * entry * pv / a.equity, 2),
        "tradable": contracts >= 1,
    }
    if a.margin is not None:
        res["margin_required_$"] = round(contracts * a.margin, 2)
        res["margin_pct_equity"] = round(contracts * a.margin / a.equity, 4)
    if contracts < 1:
        micro = next((k for k, v in SPECS.items() if k != root and v[0].startswith("Micro")
                      and k.lstrip("M") == root), None)
        hint = f"the micro /{micro} contract, " if micro else ""
        res["reason"] = (f"1 contract risks ${risk_1:,.2f} > budget ${budget:,.2f}. Options: {hint}"
                         f"a tighter stop that is still technically valid, or more equity. "
                         f"Never size up past the budget.")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
