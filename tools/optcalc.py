#!/usr/bin/env python3
"""optcalc: exact option-strategy math for the Robinhood agents.

Pure standard library. Prices every leg with Black-Scholes, then integrates
the expiry payoff over a lognormal distribution to get max profit/loss,
breakevens, probability of profit (POP) and expected value (EV).

EV is reported twice:
  * ev_implied  - under the market's implied vol (risk-neutral). Close to
                  -(slippage), i.e. ~0 if you trade at fair value.
  * ev_realized - under realized/historical vol (--hv). This is the
                  statistical edge: positive when you sell premium that is
                  rich vs. how much the stock actually moves, or buy cheap
                  premium.

Legs: "QTY TYPE STRIKE PRICE [iv=X]"
  QTY   signed contracts (+ long, - short); for stock, signed shares
  TYPE  C (call), P (put), S (stock; STRIKE = entry price, PRICE ignored)
  PRICE per-share premium you pay/receive (use your limit price)
  iv=   optional per-leg IV override (decimal)

Example (cash-secured put + check edge vs 1-month realized vol):
  python3 tools/optcalc.py --spot 95.84 --iv 0.21 --hv 0.19 --dte 40 \
      --leg "-1 P 90 1.20"
Example (bull put spread):
  python3 tools/optcalc.py --spot 95.84 --iv 0.21 --dte 40 \
      --leg "-1 P 92.5 1.85" --leg "+1 P 87.5 0.70"
"""
import argparse
import json
import math
import sys

MULT = 100  # option contract multiplier


def ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs(spot, strike, t, r, iv, kind, q=0.0):
    """Black-Scholes price and greeks (per share). theta is per calendar day."""
    if t <= 0 or iv <= 0:
        intrinsic = max(0.0, spot - strike) if kind == "C" else max(0.0, strike - spot)
        delta = (1.0 if spot > strike else 0.0) if kind == "C" else (-1.0 if spot < strike else 0.0)
        return {"price": intrinsic, "delta": delta, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    st = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * iv * iv) * t) / st
    d2 = d1 - st
    dq, dr = math.exp(-q * t), math.exp(-r * t)
    if kind == "C":
        price = spot * dq * ncdf(d1) - strike * dr * ncdf(d2)
        delta = dq * ncdf(d1)
        theta = (-spot * dq * npdf(d1) * iv / (2 * math.sqrt(t))
                 - r * strike * dr * ncdf(d2) + q * spot * dq * ncdf(d1))
    else:
        price = strike * dr * ncdf(-d2) - spot * dq * ncdf(-d1)
        delta = -dq * ncdf(-d1)
        theta = (-spot * dq * npdf(d1) * iv / (2 * math.sqrt(t))
                 + r * strike * dr * ncdf(-d2) - q * spot * dq * ncdf(-d1))
    gamma = dq * npdf(d1) / (spot * st)
    vega = spot * dq * npdf(d1) * math.sqrt(t) / 100.0  # per 1 vol point
    return {"price": price, "delta": delta, "gamma": gamma, "theta": theta / 365.0, "vega": vega}


def parse_leg(s):
    parts = s.split()
    if len(parts) < 3:
        raise ValueError(f"bad leg '{s}'")
    qty = float(parts[0])
    kind = parts[1].upper()
    if kind not in ("C", "P", "S"):
        raise ValueError(f"leg type must be C, P or S: '{s}'")
    strike = float(parts[2])
    price = float(parts[3]) if len(parts) > 3 and "=" not in parts[3] else (strike if kind == "S" else None)
    if price is None:
        raise ValueError(f"option leg needs a price: '{s}'")
    iv = None
    for p in parts[3:]:
        if p.startswith("iv="):
            iv = float(p[3:])
    return {"qty": qty, "kind": kind, "strike": strike, "price": price, "iv": iv}


def leg_payoff(leg, s_t):
    """P/L at expiry in dollars for one leg."""
    if leg["kind"] == "S":
        return leg["qty"] * (s_t - leg["strike"])
    intrinsic = max(0.0, s_t - leg["strike"]) if leg["kind"] == "C" else max(0.0, leg["strike"] - s_t)
    return leg["qty"] * MULT * (intrinsic - leg["price"])


def total_payoff(legs, s_t):
    return sum(leg_payoff(l, s_t) for l in legs)


def lognormal_stats(legs, spot, t, r, vol, n=20000, width=8.0):
    """Integrate payoff over the lognormal terminal distribution (drift r)."""
    mu = math.log(spot) + (r - 0.5 * vol * vol) * t
    sd = vol * math.sqrt(t)
    lo, hi = mu - width * sd, mu + width * sd
    step = (hi - lo) / n
    ev = pop = 0.0
    for i in range(n):
        z = lo + (i + 0.5) * step
        w = npdf((z - mu) / sd) / sd * step
        pl = total_payoff(legs, math.exp(z))
        ev += w * pl
        if pl > 0:
            pop += w
    return ev, pop


def breakevens(legs, lo, hi, n=40000):
    out = []
    prev_s, prev_p = lo, total_payoff(legs, lo)
    for i in range(1, n + 1):
        s = lo + (hi - lo) * i / n
        p = total_payoff(legs, s)
        if (prev_p <= 0 < p) or (prev_p > 0 >= p):
            # linear interpolation between grid points
            be = prev_s + (s - prev_s) * (0 - prev_p) / (p - prev_p) if p != prev_p else s
            out.append(round(be, 4))
        prev_s, prev_p = s, p
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spot", type=float, required=True, help="underlying price")
    ap.add_argument("--iv", type=float, required=True, help="implied vol, decimal (0.25 = 25%%)")
    ap.add_argument("--hv", type=float, help="realized/historical vol, decimal, for edge calc")
    ap.add_argument("--dte", type=float, required=True, help="calendar days to expiration")
    ap.add_argument("--rate", type=float, default=0.04, help="risk-free rate, decimal (default 0.04)")
    ap.add_argument("--div", type=float, default=0.0, help="dividend yield, decimal")
    ap.add_argument("--leg", action="append", required=True, help='"QTY TYPE STRIKE PRICE [iv=X]"')
    a = ap.parse_args()

    try:
        legs = [parse_leg(s) for s in a.leg]
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(2)

    t = a.dte / 365.0
    out_legs, net_delta, net_theta, net_vega, net_gamma = [], 0.0, 0.0, 0.0, 0.0
    fair_total = paid_total = 0.0
    for l in legs:
        if l["kind"] == "S":
            g = {"price": a.spot, "delta": 1.0, "gamma": 0, "theta": 0, "vega": 0}
            m = 1.0
        else:
            g = bs(a.spot, l["strike"], t, a.rate, l["iv"] or a.iv, l["kind"], a.div)
            m = MULT
        net_delta += l["qty"] * m * g["delta"]
        net_gamma += l["qty"] * m * g["gamma"]
        net_theta += l["qty"] * m * g["theta"]
        net_vega += l["qty"] * m * g["vega"]
        if l["kind"] != "S":
            fair_total += l["qty"] * MULT * g["price"]
            paid_total += l["qty"] * MULT * l["price"]
        out_legs.append({
            "leg": f'{l["qty"]:+g} {l["kind"]} {l["strike"]:g}',
            "your_price": l["price"],
            "bs_fair": round(g["price"], 4),
            "delta": round(g["delta"], 4),
            "prob_itm": round(ncdf(-(math.log(a.spot / l["strike"]) + (a.rate - 0.5 * (l["iv"] or a.iv) ** 2) * t)
                                   / ((l["iv"] or a.iv) * math.sqrt(t)))
                              if l["kind"] == "C" else
                              ncdf((math.log(l["strike"] / a.spot) - (a.rate - 0.5 * (l["iv"] or a.iv) ** 2) * t)
                                   / ((l["iv"] or a.iv) * math.sqrt(t))), 4) if l["kind"] != "S" and t > 0 else None,
        })

    # payoff extremes over a wide grid; flag unbounded tails
    lo, hi = 0.0, a.spot * 5
    grid = [lo + (hi - lo) * i / 20000 for i in range(20001)]
    pls = [total_payoff(legs, s) for s in grid]
    net_calls = sum(l["qty"] for l in legs if l["kind"] == "C") * MULT + sum(l["qty"] for l in legs if l["kind"] == "S")
    max_profit = "unlimited" if net_calls > 0 else round(max(pls), 2)
    max_loss = "unlimited" if net_calls < 0 else round(min(pls), 2)

    ev_iv, pop_iv = lognormal_stats(legs, a.spot, t, a.rate, a.iv)
    res = {
        "inputs": {"spot": a.spot, "iv": a.iv, "hv": a.hv, "dte": a.dte, "rate": a.rate},
        "net_premium": round(-paid_total, 2),  # + = credit received, - = debit paid
        "net_type": "credit" if paid_total < 0 else "debit",
        "edge_vs_bs_fair": round(fair_total - paid_total, 2),  # + = you traded better than BS fair value
        "max_profit": max_profit,
        "max_loss": max_loss,
        "breakevens": breakevens(legs, lo, hi),
        "expected_move_1sd": round(a.spot * a.iv * math.sqrt(t), 2),
        "pop_implied": round(pop_iv, 4),
        "ev_implied": round(ev_iv, 2),
        "greeks_position": {"delta_shares": round(net_delta, 2), "gamma": round(net_gamma, 4),
                            "theta_per_day": round(net_theta, 2), "vega_per_vol_pt": round(net_vega, 2)},
        "legs": out_legs,
    }
    if isinstance(max_profit, float) and isinstance(max_loss, float) and max_loss < 0:
        res["reward_to_risk"] = round(max_profit / -max_loss, 3)
    if a.hv:
        ev_hv, pop_hv = lognormal_stats(legs, a.spot, t, a.rate, a.hv)
        res["pop_realized"] = round(pop_hv, 4)
        res["ev_realized"] = round(ev_hv, 2)
        res["iv_hv_ratio"] = round(a.iv / a.hv, 3)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
