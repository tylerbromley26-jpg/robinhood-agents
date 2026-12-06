# robinhood-agents

Claude Code subagents for the Robinhood MCP server.

| Agent | What it does | Can trade? |
|---|---|---|
| `options-strategist` | Analyzes chains, positions, earnings and technicals; compares strategies with max-loss/breakeven math; simulates with `review_option_order`; outputs a Trade Ticket | No (read + simulate only) |
| `option-trade-executor` | Takes an approved Trade Ticket, re-reviews it, and places/cancels **only after an explicit "yes"** | Yes, with confirmation |

## Use
Clone this repo (or copy `.claude/agents/` into `~/.claude/agents/` for all projects), make sure the Robinhood MCP is connected, then:

```
> Use options-strategist to find a covered call on my AAPL shares, ~30-45 DTE
> Use option-trade-executor to place that ticket
```

Tool access is restricted per agent via the `tools:` frontmatter, so the strategist physically cannot place orders.
