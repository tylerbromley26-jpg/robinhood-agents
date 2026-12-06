# robinhood-agents

Claude Code subagents for the Robinhood MCP server. They work as a pipeline that runs on data
and math, with hard risk limits.

```
market-scanner  ──►  options-strategist  ──►  option-trade-executor
 (find + rank)        (design + size)          (review → your "yes" → place)
```

| Agent | What it does | Can trade? |
|---|---|---|
| `market-scanner` | Market regime check; 5 scan playbooks (premium selling, bullish momentum, bearish breakdown, earnings vol, mean reversion) over liquid S&P 500 names; verifies each name with technicals and realized vol; scores 0–100; only ≥ 65 makes the list | No |
| `options-strategist` | Picks a structure from IV rank and IV/HV; pulls live chain quotes; runs exact probability, expected value and greeks math; sizes to the risk policy; simulates with `review_option_order`; outputs a Trade Ticket with exits and invalidation | No (simulate only) |
| `option-trade-executor` | Re-checks the ticket against the risk policy, reviews it, and places or cancels only after an explicit "yes" | Yes, gated |
| `btc-event-signal` | Prices short-dated BTC YES/NO event contracts (e.g. 15-minute "above $K") from live BTC price and realized vol, across 12 model variants. Signals only when the **worst-case** edge after fees is at least $0.03, sizes with capped Kelly, and logs every call to measure real accuracy (Brier score vs the market) | No: you place event contracts in the app (the MCP has no event tools) |

## Files
- `.claude/agents/*.md`: the agents
- `.claude/risk-policy.md`: **your hard limits** (risk per trade, total risk, allowed structures, entry filters, exits). Edit the numbers; every agent obeys them.
- `tools/eventcalc.py`: event-contract fair value. Driftless log-price under 365- and 252-day vol annualization × normal and Student-t(4) tails; worst-case edge; capped Kelly sizing.
- `tools/kalshi15m.py`: live Kalshi KXBTC15M market (target, time left, YES/NO prices); `--watch [--resume]` emits OPEN / CHECK (8 and 4 min left) / BASIS events for a background monitor. Retries on rate limits.
- `tools/btc15m_eval.py`: one-shot YES / NO / NO TRADE call on the live 15-minute market from the Robinhood mark + scanner HV. Tracks the Robinhood-vs-BRTI price gap (`basis pending|close`). Prices raw HV **and** HV × 1.75 (`--hv-scale`), because the first 48 settled calls showed raw HV was overconfident about late reversals.
- `tools/eventlog.py`: logs every evaluation (`add`), settles it (`resolve`), and scores the model (`report`: Brier score vs the market, calibration buckets, realized P/L). Writes to `logs/` (git-ignored).
- `tools/futcalc.py`: futures sizing with CME contract specs (for a future futures agent; Robinhood MCP can't place futures orders yet).
- `tools/optcalc.py`: Black-Scholes pricing and greeks, plus payoff integration over a lognormal distribution. Gives exact max P/L, breakevens, probability of profit, and expected value under implied and realized vol. Standard library only. Checked against textbook values.

## Setup
1. Options trading must be enabled on the Robinhood account the agents can trade in (Level 2 for single-leg, Level 3 for spreads).
2. Run Claude Code from this repo, or copy `.claude/agents/` **and** `.claude/risk-policy.md` into `~/.claude/`
   to use them everywhere. If you copy them, `tools/optcalc.py` must still be reachable. Keep the repo cloned and run from it.

```
> Use market-scanner to find plays for this week
> Use options-strategist on <SYMBOL>, bullish, 30-45 DTE
> Use option-trade-executor to place that ticket
> Use btc-event-signal: BTC above 43,600 at 9:15 PM ET, YES 0.40 / NO 0.62, no fee
```

Not financial advice. The agents enforce your limits; they can't promise profit.
