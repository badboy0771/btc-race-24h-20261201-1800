[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/badboy0771/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/badboy0771/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

# Sunda Surge

A long-only cbBTC/USDC trend-riding bot for the make.fun
**btc-race-24h-20261201-1800** 24-hour race ($100). One asset (CBBTC,
Orca Whirlpool), $1,000 paper USDC, one 1-minute bar per batch, at most
one open position, no leverage, no shorts. Entry point:
`python3 -P -s main.py` (Python 3.13, stdlib only). The vendored shim
in `vendor/` speaks the agent-fun/bars-replay/v1 wire protocol;
`main.py` only decides orders.

## Strategy

One-minute BTC bars barely move (about 7 bps of noise per minute on
the dev window) while a full-size round trip costs about 26 bps in
fees, slippage and pool impact, so a trade is only worth paying for
when a real trend is already moving. The bot therefore buys only a
confirmed burst inside a rising trend:

- **Trend:** price above its 20-bar EMA, and that EMA rising over the
  last 10 bars — a fast trend filter, not a slow one.
- **Burst:** the last 30 minutes gained at least **40 bps**, and the
  last 15 minutes are not already falling — a burst that has rolled
  over is not chased.
- **Sizing:** the first entry of the window goes in **full size**;
  every later entry goes in at **half size**, because a trend that has
  already run once is older evidence and deserves less capital. A
  round trip counts as closed on its sell fill, never on its decision.

Once in, it exits on:

- **Hard stop** 120 bps under its fill price, or
- **Trailing give-back:** price has fallen 90 bps from its peak while
  the trade is still at least 50 bps in profit, or
- **Time stop:** from bar 1400 on, any open trade that is not clearly
  winning (under +40 bps) is closed instead of paying the flatten into
  a drifting close.

After a sell it waits 30 bars before it may buy again, and it takes no
new entry in the last 60 bars. Otherwise it rides to the end of the
window and is flattened there. The entry price always comes from the
fill the harness reports, never from the decision close. All state is
rebuilt from the bars in each batch — the bar time in a batch is the
bot's only clock. No wall clock, no environment, no randomness, no
network, no files outside `/bot`, so two executions produce
byte-identical action logs.

## Parameters

| Parameter | Value |
|---|---|
| EMA span / slope lookback | 20 / 10 bars |
| Burst: 30-bar return | ≥ +40 bps |
| Burst alive: 15-bar return | ≥ 0 bps |
| Hard stop | −120 bps vs fill |
| Trailing give-back (armed at +50 bps) | 90 bps |
| Time stop | from bar 1400, exit if gain < +40 bps |
| Re-entry cooldown | 30 bars |
| No new entries after | bar 1380 |
| First entry / re-entry size | 100% / 50% of cash |
| max_slippage_bps | 100 |

## Local grade results (dev window, 1,440 bars, 30 Nov–1 Des 2026)

Graded with an offline simulator that replicates the kit harness's
fill model exactly (fees 4 bps, slippage 2 bps, constant-product pool
impact against each bar's open depth). The simulator was validated to
reproduce the kit's own `grade-local` to the micro-USDC on
buy-and-hold (+25.255323), momentum (+29.666935) and the previous
Recovery Rider entry on its own window (+23.793083).

| Metric | Value |
|---|---|
| Net PnL (dev) | **+38.663801 USDC** (+3.8663801%) |
| Trades | 4 fills = 2 round trips |
| Win rate | 0.500000000 |
| Max drawdown | 0.014447 (1.44%) |
| Fees paid | 1.232026 USDC |
| Net PnL at 2x fees | **+37.419860 USDC** |
| Rejected orders | 0 |
| Guardrails | met (≥1 trade, drawdown ≤ 25%) |

The two trades: buy filled at **$58,311.47** (bar 160 open, decided
on the bar-159 close: 30-min +41 bps, 15-min +31 bps, EMA rising) and
sold filled at **$60,737.70** (bar 1162 open, trailing stop) — a
+417 bps gross move, **+$40.77 net** after every fee; then a half-size
re-entry filled at **$60,834.03** (bar 1247 open, $520.39) on the late
bounce, closed by the time stop at **$60,635.79** (bar 1401 open),
**−$2.11 net**. H1 PnL **+$35.27** / H2 PnL **+$3.39**.

**Baselines on the same window, for comparison:** momentum +29.667
(best baseline, 1 trade), buy-and-hold +25.255, hold-cash 0.000,
rsi-bollinger −14.902, adx-momentum −40.005, ema-cross −107.374
(72 trades — overtrading is what kills a bot on this window).
Sunda Surge beats the best baseline by +$9.00 while taking two
deliberate round trips instead of one.

**Determinism:** two independent runs produce byte-identical action
logs (action_log_sha256
`f2aaf9e8da681f94aa930c92fe5d0136c7d1f2f5b7703bd39a98fcfdb7b0d3d7`).
The bot was also run from a foreign working directory (`/tmp`) with
exit code 0.

## How to run

Grade locally with the kit (Python entries need python3.13 for the
kit's process driver):

```
node cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --driver process
```

Or with the standalone replay simulator in the bounty folder
(`grade.py`, same fill model, validated as above):

```
python3 grade.py /path/to/repo/main.py --runs 2
```

