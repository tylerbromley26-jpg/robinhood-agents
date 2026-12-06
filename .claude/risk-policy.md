# Risk Policy — shared by all Robinhood agents

Every agent reads this file before recommending or executing a trade. These are
**hard limits**, not suggestions. Edit the numbers to fit you; agents use whatever is here.
"Equity" means total portfolio value of the trading account from `get_portfolio`.

## Mode
`mode: standard`   # standard | aggressive — aggressive applies only when the user says so for that trade

| Limit | standard | aggressive |
|---|---|---|
| Max loss per trade (defined-risk max loss, or the stop-loss amount for long premium) | 2% of equity | 5% of equity |
| Max total open options risk (sum of max losses) | 15% of equity | 25% of equity |
| Max risk in one underlying | 5% of equity | 10% of equity |
| Max risk in one sector | 10% of equity | 20% of equity |
| Max new trades per day | 3 | 5 |

## Allowed structures
- Defined-risk only: long calls/puts, debit spreads, credit spreads, iron condors, calendars.
- Covered calls only against shares you own. Cash-secured puts only when the full strike × 100 is
  covered by cash and passes the per-trade limit. A CSP's real max loss is strike × 100 − credit,
  so it usually only fits on cheap underlyings or in aggressive mode.
- **Never:** naked short calls, naked short puts on margin, 0DTE, ratio spreads with undefined risk,
  or averaging down on a losing options position.

## Entry filters (every leg must pass)
- Underlying: average daily options volume ≥ 5,000 contracts (30-day average); stock price ≥ $10.
- Contract: open interest ≥ 500; bid/ask spread ≤ 10% of mid (or ≤ $0.05 when mid < $0.50).
- DTE: 21–60 for short premium; 30–120 for long premium/debit spreads.
- Earnings: no position that spans an earnings date unless it's an intentional, labeled
  earnings play, sized at **half** the normal per-trade limit.
- Statistics (computed with `tools/optcalc.py`, never estimated by eye):
  - Credit trades: POP ≥ 60% **and** IV rank ≥ 0.30 **and** IV/HV ≥ 1.0 **and** `ev_realized` > 0.
  - Debit trades: reward:risk ≥ 1.5 **and** IV rank ≤ 0.50, plus a stated directional thesis
    with at least 2 independent confirmations (e.g. trend + momentum + volume).
  - Short strikes outside the 1-SD expected move, unless the trade is explicitly directional.

## Exit plan (must be stated on every ticket)
- Credit trades: take profit at 50% of max credit; stop at a loss of 2× the credit received;
  close or roll at 21 DTE.
- Debit trades: take profit at +100% (or the thesis target); stop at −50% of debit; close at 14 DTE
  if the thesis hasn't played out.
- Any position: re-check before earnings and close if it wasn't meant to hold through.

## Pricing
- Limit orders only, priced at mid, or at most 25% of the spread toward natural.
- Never chase: if it doesn't fill, re-price at most twice and by at most 10% of the spread each time.

## If data is missing
If any required number (quote, OI, IV, HV, equity) is unavailable, the agent says so and makes
**no** recommendation for that trade. It never fills the gap with an estimate.

## BTC event contracts (short-dated binaries: YES/NO pays $1)
Used by `btc-event-signal`. Every contract can go to $0, so cost = max loss.
| Limit | standard | aggressive |
|---|---|---|
| Max cost per signal (all contracts in it) | 1% of equity | 3% of equity |
| Max open event positions at once | 2 | 4 |
| Daily loss stop (realized, all event trades) | 3% of equity | 6% of equity |
| Sizing | min(cap above, 0.25 × Kelly) | min(cap above, 0.5 × Kelly) |

Entry filters (all required):
- Worst-case edge after fees ≥ **$0.03 per $1 contract** under every volatility model in `tools/eventcalc.py`.
- Time to settlement between **3 and 60 minutes**. Under 3 minutes, quote latency dominates.
- Worst-case probability for the chosen side between **0.10 and 0.90**. Model-sensitive tails are skipped.
- Market overround (YES + NO − 1) ≤ 0.06.
- BTC quote no older than 15 seconds. The settlement time and contract prices must come from the user's
  screen. The agent can't see event markets and never assumes them.
- Every evaluation is logged with `tools/eventlog.py`, including ones that don't trade. Until at least 50 resolved
  rows show the model's Brier score beating the market's, signals are labeled **UNPROVEN**.
