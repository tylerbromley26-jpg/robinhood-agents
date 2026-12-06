#!/usr/bin/env python3
"""eventcalc: fair value and edge for short-dated BTC event contracts.

These are binary contracts such as "Will BTC be above $K at 9:15?": YES pays $1 if true,
NO pays $1 if false.

Model: driftless log-price over the time left, evaluated under EVERY supplied volatility
estimate and under two return distributions:
  * normal
  * Student-t (nu=4, same variance) for crypto's fat short-horizon tails
A trade is signalled only if the edge after fees stays above the threshold under the MOST
CONSERVATIVE of all those probabilities. Model uncertainty cuts against the trade, never for it.

Volatility inputs (repeat flags as needed):
  --hv  ANNUALIZED_VOL:BAR   annualized realized vol from the scanner, e.g. 0.50:1m.
                             Each value is expanded under both 365-day and 252-day
                             annualization, because the scanner's convention for 24/7
                             assets is unverified.
  --atr DOLLARS:BAR          ATR in $ for a bar length (1m, 5m, 15m, 1h).
                             Converted with sigma = ATR / 1.596 (Brownian range).
                             This overstates sigma when quotes are noisy, so it is a
                             useful high bound.
  --sigma-min PCT            a direct per-minute sigma, decimal (0.0007 = 0.07%).

Contract (exactly one):
  --above K | --below K | --between LO HI

Prices: --yes  YES price in $ (0-1), --no  NO price (optional; defaults to 1 - yes).
        --fee  $ fee per contract per side (default 0).

Example:
  python3 tools/eventcalc.py --spot 43657 --above 43800 --minutes 12.5 \
     --hv 0.50:1m --hv 0.61:1m --atr 94.3:1m --yes 0.31 --no 0.71 --fee 0.01 \
     --equity 500 --risk-pct 0.02 --min-edge 0.03
"""
import argparse
import json
import math
import sys

BAR_MIN = {"1m": 1, "2m": 2, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
NU = 4.0


def ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def t_cdf(x, nu=NU):
    """Student-t CDF via Simpson integration of the pdf (accurate to ~1e-9 for |x|<50)."""
    if x == 0:
        return 0.5
    c = math.gamma((nu + 1) / 2) / (math.sqrt(nu * math.pi) * math.gamma(nu / 2))
    f = lambda u: c * (1 + u * u / nu) ** (-(nu + 1) / 2)
    a, b = 0.0, abs(x)
    n = max(200, int(b * 400)) // 2 * 2
    h = (b - a) / n
    s = f(a) + f(b) + sum((4 if i % 2 else 2) * f(a + i * h) for i in range(1, n))
    area = s * h / 3
    return 0.5 + area if x > 0 else 0.5 - area


def prob_above(spot, k, sig_total, dist):
    """P(S_T > k) with driftless log returns of total stdev sig_total."""
    if sig_total <= 0:
        return 1.0 if spot > k else 0.0
    z = math.log(k / spot) / sig_total
    if dist == "normal":
        return 1.0 - ncdf(z)
    scale = math.sqrt((NU - 2) / NU)  # unit-variance t
    return 1.0 - t_cdf(z / scale)


def parse_pair(s, what):
    try:
        v, bar = s.split(":")
        if bar not in BAR_MIN:
            raise ValueError
        return float(v), bar
    except ValueError:
        raise SystemExit(json.dumps({"error": f"bad {what} '{s}', expected VALUE:BAR with BAR in {list(BAR_MIN)}"}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spot", type=float, required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--above", type=float)
    g.add_argument("--below", type=float)
    g.add_argument("--between", type=float, nargs=2)
    ap.add_argument("--minutes", type=float, required=True, help="minutes until settlement")
    ap.add_argument("--hv", action="append", default=[])
    ap.add_argument("--atr", action="append", default=[])
    ap.add_argument("--sigma-min", type=float, action="append", default=[])
    ap.add_argument("--yes", type=float, required=True)
    ap.add_argument("--no", type=float)
    ap.add_argument("--fee", type=float, default=0.0)
    ap.add_argument("--settle-avg-sec", type=float, default=0.0,
                    help="settlement is an average over the last N seconds (Kalshi KXBTC15M: 60)")
    ap.add_argument("--min-edge", type=float, default=0.03, help="required edge per $1 contract after fees")
    ap.add_argument("--equity", type=float)
    ap.add_argument("--risk-pct", type=float, default=0.02)
    ap.add_argument("--kelly", type=float, default=0.25, help="fraction of full Kelly (default 0.25)")
    a = ap.parse_args()

    if a.minutes <= 0:
        sys.exit(json.dumps({"error": "minutes must be > 0"}))
    if not (0 < a.yes < 1) or (a.no is not None and not (0 < a.no < 1)):
        sys.exit(json.dumps({"error": "prices must be between 0 and 1"}))
    no_price = a.no if a.no is not None else 1 - a.yes

    # per-minute sigma estimates
    sigmas = []
    for s in a.hv:
        v, bar = parse_pair(s, "--hv")
        for days in (365, 252):
            bars_per_year = days * 1440 / BAR_MIN[bar]
            per_bar = v / math.sqrt(bars_per_year)
            sigmas.append((f"hv {v}@{bar} ann{days}", per_bar / math.sqrt(BAR_MIN[bar])))
    for s in a.atr:
        v, bar = parse_pair(s, "--atr")
        per_bar = v / 1.596 / a.spot
        sigmas.append((f"atr ${v}@{bar}", per_bar / math.sqrt(BAR_MIN[bar])))
    for v in a.sigma_min:
        sigmas.append((f"sigma_min {v}", v))
    if not sigmas:
        sys.exit(json.dumps({"error": "give at least one --hv, --atr or --sigma-min"}))

    # An average over the final window of length w has variance sigma^2 * (T - 2w/3)
    # (Brownian motion), so the effective horizon is shorter than the time to close.
    w = a.settle_avg_sec / 60.0
    t_eff = a.minutes - (2.0 / 3.0) * min(w, a.minutes) if w > 0 else a.minutes

    def p_yes(sig_min, dist):
        st = sig_min * math.sqrt(t_eff)
        if a.above is not None:
            return prob_above(a.spot, a.above, st, dist)
        if a.below is not None:
            return 1 - prob_above(a.spot, a.below, st, dist)
        lo, hi = sorted(a.between)
        return prob_above(a.spot, lo, st, dist) - prob_above(a.spot, hi, st, dist)

    grid = []
    for name, sm in sigmas:
        for dist in ("normal", "t4"):
            grid.append({"sigma_source": name, "dist": dist, "sigma_per_min_pct": round(sm * 100, 5),
                         "move_1sd_$": round(a.spot * sm * math.sqrt(t_eff), 2),
                         "p_yes": round(p_yes(sm, dist), 4)})
    ps = [r["p_yes"] for r in grid]
    p_lo, p_hi = min(ps), max(ps)

    # edge per contract after paying fee on entry (settlement assumed fee-free; add it via --fee if not)
    edge_yes_worst = p_lo - a.yes - a.fee
    edge_no_worst = (1 - p_hi) - no_price - a.fee
    side, edge, cost, p_win = None, None, None, None
    if edge_yes_worst >= a.min_edge and edge_yes_worst >= edge_no_worst:
        side, edge, cost, p_win = "YES", edge_yes_worst, a.yes + a.fee, p_lo
    elif edge_no_worst >= a.min_edge:
        side, edge, cost, p_win = "NO", edge_no_worst, no_price + a.fee, 1 - p_hi

    res = {
        "inputs": {"spot": a.spot, "contract": ("above %g" % a.above if a.above is not None else
                                                "below %g" % a.below if a.below is not None else
                                                "between %g and %g" % tuple(sorted(a.between))),
                   "minutes": a.minutes, "effective_minutes": round(t_eff, 3), "yes": a.yes, "no": round(no_price, 4), "fee": a.fee},
        "distance_to_strike_pct": round(((a.above or a.below or sum(a.between) / 2) / a.spot - 1) * 100, 4),
        "p_yes_range": [p_lo, p_hi],
        "p_yes_median": round(sorted(ps)[len(ps) // 2], 4),
        "market_implied_p_yes": round(a.yes, 4),
        "market_overround": round(a.yes + no_price - 1, 4),
        "edge_yes_worst_case": round(edge_yes_worst, 4),
        "edge_no_worst_case": round(edge_no_worst, 4),
        "signal": side or "NO TRADE",
        "grid": grid,
    }
    if side:
        res["edge_per_contract_$"] = round(edge, 4)
        res["roi_on_cost"] = round(edge / cost, 4)
        # Kelly for a $1 binary bought at `cost` with win prob p_win
        b = (1 - cost) / cost
        f_full = max(0.0, (p_win * b - (1 - p_win)) / b)
        res["kelly_full_fraction"] = round(f_full, 4)
        if a.equity:
            budget = min(a.equity * a.risk_pct, a.equity * f_full * a.kelly)
            n = math.floor(budget / cost)
            res["sizing"] = {"risk_cap_$": round(a.equity * a.risk_pct, 2),
                             "kelly_cap_$": round(a.equity * f_full * a.kelly, 2),
                             "contracts": n, "max_loss_$": round(n * cost, 2),
                             "expected_profit_$": round(n * edge, 2),
                             "tradable": n >= 1}
            if n < 1:
                res["sizing"]["reason"] = f"one contract costs ${cost:.2f}; budget is ${budget:.2f}"
    else:
        res["reason"] = (f"worst-case edge YES {edge_yes_worst:+.4f}, NO {edge_no_worst:+.4f}; "
                         f"both below the {a.min_edge} threshold once model uncertainty is counted")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
