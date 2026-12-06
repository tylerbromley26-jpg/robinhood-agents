#!/usr/bin/env python3
"""eventlog: record every event-contract evaluation and measure how good the model really is.

  add      log an evaluation (traded or not) right after eventcalc runs
  resolve  set the settlement result for a logged row
  report   calibration: Brier score, predicted-vs-actual by bucket, P/L of signalled trades

The log is logs/event-signals.csv in the current directory (git-ignored).

  python3 tools/eventlog.py add --id 2026-12-06T02:10Z-43800 --contract "above 43800" \
      --settle 2026-12-06T02:15Z --spot 43657 --p-median 0.13 --p-lo 0.06 --p-hi 0.24 \
      --yes 0.30 --no 0.71 --signal NO --contracts 1 --cost 0.71
  python3 tools/eventlog.py resolve --id 2026-12-06T02:10Z-43800 --outcome NO \
      --settle-price 43712.5 --source user
  python3 tools/eventlog.py report
"""
import argparse
import csv
import os
import sys

PATH = os.path.join("logs", "event-signals.csv")
FIELDS = ["id", "contract", "settle", "spot", "p_median", "p_lo", "p_hi", "yes", "no",
          "signal", "contracts", "cost", "outcome", "settle_price", "source"]


def load():
    if not os.path.exists(PATH):
        return []
    with open(PATH, newline="") as f:
        return list(csv.DictReader(f))


def save(rows):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    for k in ["id", "contract", "settle", "spot", "p-median", "p-lo", "p-hi", "yes", "no", "signal"]:
        a.add_argument("--" + k, required=True)
    a.add_argument("--contracts", default="0")
    a.add_argument("--cost", default="")
    r = sub.add_parser("resolve")
    r.add_argument("--id", required=True)
    r.add_argument("--outcome", choices=["YES", "NO"], required=True)
    r.add_argument("--settle-price", default="")
    r.add_argument("--source", choices=["user", "official", "rh-mark-approx"], required=True)
    sub.add_parser("report")
    o = ap.parse_args()

    rows = load()
    if o.cmd == "add" and o.signal not in ("YES", "NO", "NO TRADE"):
        sys.exit("--signal must be YES, NO or NO TRADE")
    if o.cmd == "add":
        if any(x["id"] == o.id for x in rows):
            sys.exit(f"id {o.id} already logged")
        rows.append({"id": o.id, "contract": o.contract, "settle": o.settle, "spot": o.spot,
                     "p_median": o.p_median, "p_lo": o.p_lo, "p_hi": o.p_hi, "yes": o.yes, "no": o.no,
                     "signal": o.signal, "contracts": o.contracts, "cost": o.cost,
                     "outcome": "", "settle_price": "", "source": ""})
        save(rows)
        print(f"logged {o.id}; {sum(1 for x in rows if not x['outcome'])} unresolved")
    elif o.cmd == "resolve":
        for x in rows:
            if x["id"] == o.id:
                x.update(outcome=o.outcome, settle_price=o.settle_price, source=o.source)
                save(rows)
                print(f"resolved {o.id} -> {o.outcome} ({o.source})")
                return
        sys.exit(f"id {o.id} not found")
    else:
        done = [x for x in rows if x["outcome"]]
        print(f"rows: {len(rows)}  resolved: {len(done)}  unresolved: {len(rows) - len(done)}")
        if not done:
            return
        y = [1.0 if x["outcome"] == "YES" else 0.0 for x in done]
        pm = [float(x["p_median"]) for x in done]
        mk = [float(x["yes"]) for x in done]
        brier_m = sum((p - t) ** 2 for p, t in zip(pm, y)) / len(y)
        brier_k = sum((p - t) ** 2 for p, t in zip(mk, y)) / len(y)
        print(f"Brier score  model {brier_m:.4f}  vs market {brier_k:.4f}  (lower is better; "
              f"the model must beat the market for the edge to be real)")
        print("calibration (model p_median bucket -> actual YES rate):")
        for lo in [i / 10 for i in range(10)]:
            b = [(p, t) for p, t in zip(pm, y) if lo <= p < lo + 0.1 or (lo == 0.9 and p == 1.0)]
            if b:
                print(f"  {lo:.1f}-{lo + 0.1:.1f}: n={len(b):3d}  predicted {sum(p for p, _ in b) / len(b):.3f}"
                      f"  actual {sum(t for _, t in b) / len(b):.3f}")
        trades = [x for x in done if x["signal"] in ("YES", "NO") and int(x["contracts"] or 0) > 0]
        pnl = 0.0
        wins = 0
        for x in trades:
            n, cost = int(x["contracts"]), float(x["cost"])
            win = x["signal"] == x["outcome"]
            wins += win
            pnl += n * ((1 - cost) if win else -cost)
        sig = [x for x in done if x["signal"] in ("YES", "NO")]
        sig_hits = sum(x["signal"] == x["outcome"] for x in sig)
        print(f"signals: {len(sig)}  hit rate {sig_hits / len(sig):.3f}" if sig else "signals: 0")
        print(f"executed trades: {len(trades)}  wins {wins}  realized P/L ${pnl:.2f}" if trades
              else "executed trades: 0")
        approx = sum(x["source"] == "rh-mark-approx" for x in done)
        if approx:
            print(f"warning: {approx} rows resolved from Robinhood mark price, not the official settlement index")
        if len(done) < 50:
            print("note: fewer than 50 resolved rows; too few to trust these statistics yet")


if __name__ == "__main__":
    main()
