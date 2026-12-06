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

## Files
- `.claude/agents/*.md`: the agents
- `.claude/risk-policy.md`: **your hard limits** (risk per trade, total risk, allowed structures, entry filters, exits). Edit the numbers; every agent obeys them.
- `tools/optcalc.py`: Black-Scholes pricing and greeks, plus payoff integration over a lognormal distribution. Gives exact max P/L, breakevens, probability of profit, and expected value under implied and realized vol. Standard library only. Checked against textbook values.

## Setup
1. Options trading must be enabled on the Robinhood account the agents can trade in (Level 2 for single-leg, Level 3 for spreads).
2. Run Claude Code from this repo, or copy `.claude/agents/` **and** `.claude/risk-policy.md` into `~/.claude/`
   to use them everywhere. If you copy them, `tools/optcalc.py` must still be reachable. Keep the repo cloned and run from it.

```
> Use market-scanner to find plays for this week
> Use options-strategist on <SYMBOL>, bullish, 30-45 DTE
> Use option-trade-executor to place that ticket
```

Not financial advice. The agents enforce your limits; they can't promise profit.
