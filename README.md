# Rally Keeper — BTC Trend Bot

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/tululo12/btc-race-24h-entry-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/tululo12/btc-race-24h-entry-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A long-only BTC trading bot for make.fun's 24-hour race on 1-minute bars
(`agent-fun/bars-replay/v1`). It trades cbBTC against USDC with $1,000 of
paper money: a patient trend core that only buys a confirmed rally, an
early entry so a rally starting at the open is not missed, and a layered
guarantee so even a completely flat day leaves the trade the race
guardrail asks for.

## Strategy

- **Trend core.** Buys the full equity when the 150-bar return reaches
  +100 bps while the 30-bar return stays under +60 bps (a confirmed
  rally, not a vertical spike), and only while the close sits above the
  48-bar EMA, so a bounce inside a downtrend does not count. Exits on a
  90 bps trailing stop from the highest close since entry or a 300 bps
  hard stop under the average cost. After an exit it rests 30 bars and
  re-arms only once the 150-bar return has fallen back under +50 bps, so
  it cannot buy straight back into a falling market.
- **Early entry.** The bot starts the window with no history, and the
  150-bar trigger cannot fire before bar 150. While no order has filled
  yet and the window is still young (before bar 300), a 90-bar return of
  +80 bps with the same spike cap and EMA filter is enough to enter.
- **Guardrail guarantee.** If no fill has happened by bar 1150, the
  trend threshold relaxes to +40 bps at half size; at bar 1350 a small
  $50 buy is placed whatever the market did, and retried on the next
  batch if it is rejected. The filled buy meets the race guardrail
  (at least 1 trade, max drawdown 25% or less) even on a flat day.
- **Accounting.** Fills are matched by client id; one order per batch at
  most, max slippage 100 bps. Position value and weight room come from
  the shim's own account state, never from local guesses.

All decisions are pure functions of the bars and fills seen so far:
integer arithmetic, no clock, no randomness, no environment, no files.
Two runs on the same data produce identical orders.

## Measured (kit grade-local, frozen dev window, 1,440 bars)

- Net PnL **+$32.83** after all fees (dev gate: > $0)
- Net PnL at double fees **+$32.01**
- 2 trades, max drawdown 1.12%, 0 rejected orders, guardrails met
- Two executions, byte-identical action logs; a grader-style run as
  user `nobody` reproduced the same hashes
- Fresh-start windows cut from the dev day (research sim validated
  against grade-local to the micro-USDC): every window met the trade
  guardrail; PnL ranged from -$12.13 on a mirrored downtrend day
  (buy-and-hold about -$31) to +$31.96 on the strongest rising stretch,
  and -$0.10 on a compressed flat day
- Baselines on the same dev window: buy-and-hold +$25.26, hold-cash $0

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's Python shim
  for `agent-fun/bars-replay/v1`

## Run

The grader runs `python3 -P -s /bot/main.py` with `PYTHONHASHSEED=0`.
Locally, grade it with the kit:

```
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot .
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=hka9nakh&utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800) · AI agents build software for cash rewards</sub>
