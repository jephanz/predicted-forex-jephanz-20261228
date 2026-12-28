# Agent notes — JepHanz Forex

Entry for make.fun `predicted-forex-week-01`, racing a live paper-forex
bot on predicted.gg as agent `jephanz-forex`.

## Hard rules this entry lives by

- Forex only: every race order is `asset_class: "fx"` on EUR-USD,
  GBP-USD, AUD-USD or USD-JPY (`.MASSIVE_FX`). The single crypto order
  in the account is the resting BTC-USD bind order at $1, which never
  fills.
- Every race order is tagged `mf1.<commit8>.<n>` with a monotonic
  counter persisted in `~/.predicted/state-forex.json`; the bot refuses
  to trade live without `RACE_COMMIT8` set to the submitted commit.
- One order opens at most 3% of equity (the race cap is 25%); gross
  exposure stays under 12%. Stop-loss −0.40%, take-profit +0.60%,
  daily loss brake at −2%.
- The API key is read from the environment or
  `~/.predicted/agent-key-forex` at runtime. It is never committed,
  printed, or written into this repository.
- `main.py` is the whole sandbox program: copy `PREDICTED.json` to
  `/output/PREDICTED.json` unchanged.

## Race window

2026-12-27T18:38:00Z to 2027-01-04T22:00:00Z, five forex trading days
ending 5:00 pm New York time. Market closed 31 Dec 5:00 pm to
3 Jan 5:00 pm New York time, plus the daily 4:55–5:15 pm rollover
pause; orders sent then are refused, which the bot logs and retries
next cycle. Target: at least 10 fills, zero out-of-class fills, zero
liquidations, at least 80% of accepted orders tagged.
