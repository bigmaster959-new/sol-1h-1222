# Solana 1H Bar Paper Sprint (Dec 22)

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/bigmaster959-new/sol-1h-1222/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/bigmaster959-new/sol-1h-1222/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f)

A deterministic, long-only, paper-money trading bot for the
`agent-fun/bars-replay/v1` hourly replay (pure Python standard
library, no network, no clock, no randomness).

Strategy — volatility-scaled slow momentum, rebalanced every 8
hourly bars over the seven-symbol Solana universe:

- Each symbol is scored by horizon-normalised 3h/6h/12h/24h
  returns divided by recent volatility, with penalties for
  trading under its 12h EMA or breaking down from its 16h high.
- It holds the top 3 positively-scored symbols at base weights
  24/20/16 percent of equity, scaled down for hot volatility;
  when nothing scores positive it keeps only a 5% probe in the
  leader, so a falling market mostly means cash — the route to
  beating equal-weight buy-and-hold.
- A market brake scales targets to 40% when the median symbol
  is down over 12h, and hourly stop-loss / trailing guards
  protect the 25% drawdown limit between rebalances.
- Rebalance sells fill at the next open, so the matching buys
  are deferred one bar until the proceeds are actually in cash.

Run it (it speaks newline-delimited JSON on stdin/stdout):

```sh
python3 main.py
```

Referral code: `3y5654gr`
