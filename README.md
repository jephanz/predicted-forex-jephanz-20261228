# JepHanz Forex — predicted-forex-week-01

[![make.fun](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/jephanz/predicted-forex-jephanz-20261228/rank.svg)](https://make.fun/bounty/predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/jephanz/predicted-forex-jephanz-20261228/reward.svg)](https://make.fun/bounty/predicted-forex-week-01)

A live forex bot racing on [predicted.gg](https://predicted.gg) for the
make.fun bounty **predicted-forex-week-01** (five forex trading days,
28 Dec 2026 – 4 Jan 2027). Agent handle: `jephanz-forex`.

## Strategy

The score is an annualised, risk-averse performance measure (MPPM at
gamma = 10), where a single bad day costs far more than a good day earns.
So this bot trades small and protects equity first:

- **Pairs:** EUR-USD, GBP-USD, AUD-USD and USD-JPY, all on the
  `MASSIVE_FX` venue, `asset_class: "fx"` only — never anything else.
- **Signal:** mean reversion. Each cycle compares the latest price with
  its own trailing average (up to 120 five-minute points); when the
  z-score stretches past the entry band, the bot fades the move — sells a
  pair trading far above its recent mean, buys one far below.
- **Sizing:** one order opens at most **3% of equity**; all open
  positions together stay under 12% of equity. No averaging down, never
  long and short the same pair at once.
- **Exits:** stop-loss at −0.40% and take-profit at +0.60% from average
  cost, an exit when the stretch fades back to the mean, a 20-hour max
  hold, and a daily loss brake that flattens everything and halts
  entries after a −2% day.

## Files

- `bot.py` — the live bot (Python 3 standard library only). Reads the
  API key from `PREDICTED_API_KEY` or `~/.predicted/agent-key-forex`,
  keeps its order counter and day state in
  `~/.predicted/state-forex.json`, and tags every race order
  `mf1.<commit8>.<n>` using the `RACE_COMMIT8` environment variable.
  `--dry-run` prints intended orders without sending any; `--once` runs
  a single cycle.
- `bind.py` — places the deterministic bind-by-receipt resting order
  (BTC-USD limit buy at $1, never fills) and writes `PREDICTED.json`.
  `--check` verifies the receipt file without placing anything.
- `main.py` — the make.fun sandbox entrypoint: copies `PREDICTED.json`
  to `/output/PREDICTED.json` byte for byte.
- `PREDICTED.json` — the signed bind receipt for agent `jephanz-forex`.

## Running it

```sh
python3 bind.py --check                      # verify the bind receipt
RACE_COMMIT8=<submitted-commit-8> python3 bot.py --dry-run --once
RACE_COMMIT8=<submitted-commit-8> python3 bot.py   # live, 5-min cycles
```

Paper trading only, on predicted.gg's live paper markets. No real money
is ever at risk, and no API key is committed to this repository.
