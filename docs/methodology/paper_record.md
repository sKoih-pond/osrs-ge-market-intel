# Paper record and Execution grade

**Versions:** scorer `paper-v1`, Execution grade `exec-grade-v1`, under execution policy `casual-v1` (ADR-0008).
**Status:** in use from 5 December 2026 (first run: `docs/evidence/paper_record.md`).

The paper record answers one question for every idea the screener has produced: had someone followed it under the published execution policy, what would they have made? It is scored from the 5-minute prices that came after the idea, never from the idea's own numbers. Losing ideas are scored like winning ones (AT7).

## What is scored

- **Population:** every idea row (`is_idea`) in `gold/market_snapshot` under `casual-v1`. An idea is **published** when its `idea_rank` is 100 or better and its hour was deployed (a successful `publish` task in `ops/task_runs`). Items on the not-flippable list (`src/ge_intel/seeds/not_flippable.csv`) are scored but flagged, and left out of every summary: their round trip was never possible (ADR-0008 amendment).
- **Start:** a reader can act only once the hour is live. The entry window opens at `t0`, the first 5-minute bucket that starts at or after the hour's first successful publish. An hour that never published uses its AT4 deadline (45 minutes after the hour closes) instead.
- **Inputs from the idea row:** buy price `B`, sell price `S`, feasible quantity `Q`, `tax_exempt`, and `net_gp` (what the screener promised).

## The rules (ADR-0008, made exact)

1. **Buy.** A 5-minute bucket in `[t0, t0 + 4 h)` qualifies when its instant-sell average (`avg_low_price`) is at or below `B`. The quantity bought is `min(Q, floor(0.10 x the instant-sell volume of the qualifying buckets))`. The buy is complete at the end of the first qualifying bucket where 10% of the running volume reaches that quantity.
2. **Sell at the target.** From the end of the buy until `t0 + 24 h`, a bucket qualifies when its instant-buy average (`avg_high_price`) is at or above `S`. The quantity sold at `S` is `min(bought, floor(0.10 x the instant-buy volume of the qualifying buckets))`.
3. **Forced exit.** Whatever is left is sold at the horizon at the instant-sell VWAP of `[t0 + 23 h, t0 + 24 h)`, rounded down (summed exactly, so the result does not depend on row order). If nothing traded on that side in that hour, the last instant-sell average before the horizon is used, and the row says so (`forced_price_source`).
4. **Tax** (ADR-0007) is charged on every sale at its own price: 2%, rounded down, capped at 5M GP an item, none on an exempt item.
5. **Result:** `realised_gp = sold x (S - tax(S)) + forced x (F - tax(F)) - bought x B`. The outcome is `no_fill` (nothing bought), `win`, `loss` or `flat`.

An idea is scored once `t0 + 24 h` has passed and its buckets are ingested; until then it has no row. Nothing about a scored row changes later.

## Execution grade (`exec-grade-v1`)

Ideas name a price; the Execution grade says whether that kind of idea has held up for that item. It is read from the item's own paper record over the 14 days before the hour, using only ideas already scored at that time:

| Grade | Rule |
|---|---|
| A | at least 30 filled ideas, a positive total, and at least 30% of the promised net GP realised |
| B | at least 30 filled ideas and a positive total, but under 30% realised |
| C | at least 30 filled ideas and a total at or below zero |
| not rated | fewer than 30 filled ideas |

The 30% line was one of four candidate rules tried on a first, uncorrected scoring of the same weeks, so it is not fully out of sample; `docs/evidence/paper_record.md` shows how steady the gap between A and C was week by week, which is the evidence. The 30-idea floor is an operating rule.

## Accuracy figures (`accuracy-v1`)

The methodology page's "How accurate the ideas are" table (`paper.json` `accuracy`, contract 1.1.0, from 19 December 2026). It is computed from the same rows as the rest of `paper.json`: published ideas, not on the not-flippable list, whose horizon has passed. The figures are given over all of them (`overall`) and per UTC week from Monday (`weeks`, by the hour the idea was published). Percents are rounded to one decimal, half away from zero; a figure with nothing to divide by is null.

- `ideas`: the count. `filled`: those with `bought_qty > 0`.
- `fill_rate_percent`: `100 x filled / ideas`.
- `profit_rate_percent`: `100 x (ideas with realised_gp > 0) / ideas`. An idea that bought nothing counts as no profit.
- `win_rate_of_filled_percent`: `100 x (outcome = win) / filled`; null when nothing filled.
- `top10_ideas`: ideas with `idea_rank <= 10`. `top10_profit_rate_percent`: the share of them with `realised_gp > 0` (precision at 10); null when there are none.
- `promise_mae_gp`: the mean of `|realised_gp - promised_gp|` over all ideas, rounded to whole GP (the mean absolute error of the promise).
- `median_kept_percent`: the median of `100 x realised_gp / promised_gp` over ideas with `promised_gp > 0`, an idea that bought nothing keeping 0; the mean of the two middle values when the count is even. It differs from `share_kept_percent`, which divides the summed realised GP by the summed promise, so a few large ideas can move that one but not this.

These are figures of the simulation (`paper-v1`, at most 10% of the trades at the idea's price), with the biases below. Each idea's own chance of profit (ADR-0009's Prediction dimension) is on its card from snapshot contract 1.2.0: `docs/methodology/prediction.md`.

## casual-v2 shadow week

`casual-v1` ranks each hour's ideas by what they promise. `casual-v2` is a candidate that ranks the same 100 published ideas by a cautious expected GP: a small model's chance that the idea makes money, times the promise, less the item's usual loss times the chance it does not. Under ADR-0010 a candidate must first pass a gate registered before the test: on six unseen days (12 to 17 December 2026) its top 10 made more than `casual-v1`'s by +31.9M GP a day (90% interval +24.1M to +39.2M), and its chances scored a Brier of 0.2189 against the simple baseline's 0.2237. It passed (`docs/evidence/prediction_gate.md`).

A pass earns a shadow week, not a place on the page. From the first whole UTC day after the change is live, every published hour is scored by the frozen model and logged (`gold/shadow_scores`), and nothing is shown. The week is judged by checks fixed beforehand (`docs/registrations/casual-v2-shadow.md`):
- **Operations:** at least 95% of hours logged, and no publish delayed.
- **Parity:** the live scores agree with an offline recomputation to 1e-6.
- **The gate again:** the same two conditions as the gate, on the seven shadow days.

The result is published here whichever way it goes. If it fails, `casual-v1` stays. If it passes, a later change may propose showing `casual-v2`, with a one-step way back to `casual-v1`.

## The manual-trade sheet (`picks-v2`)

Kickoff decision 12's manual-trade log needs ideas to try in game. `ge-intel paper picks` lists them from one hour of ideas, each item graded at that hour as the page grades it, so the same data always gives the same sheet:

- Data grade A and Execution grade A that hour, at least 100 filled ideas in the item's 14-day record, and at least 90% of them won. Items on the not-flippable list never appear.
- **Exit load (new in `picks-v2`, 12 December 2026):** the listed stack must be under 5% of the item's instant-buy volume in the 24 hours before the hour. At a 10% queue share a bigger stack needs at least half a day of instant buys to sell, and only those at or above the target count, so much of it is forced out at the horizon. The sheet prints the volume as `instant_buy_volume_24h`.
- **Probes:** one-coin ideas (sell one coin above buy), at most one members and one free-to-play. They test the 10% queue assumption where it is weakest.
- **The rest** need at least two coins of spread: up to four members and two free-to-play, ranked by `net_gp` times the item's share of promise kept.
- The command refuses an hour more than 2 hours old: prices move, and an old sheet is not one to trade on.

Once a sent sheet's 24 hours have passed, `ge-intel paper backtest` replays each pick as listed and as sent, and checks the listed pick against its row in this record (`docs/methodology/sheet_backtest.md`).

**Trade the sheet within the hour, at its prices.** On the tuning weeks (2 to 25 November), acting an hour late cost `picks-v1` 6% of its paper result, and an hour late with both prices one coin lower cost 17%. On the holdout weeks (27 November to 10 December) the costs were 13% and 20%. The coin matters most on cheap items: under 100 GP, late and a coin lower kept only three quarters of the result, because one coin is 1 to 2% of the price.

`picks-v2` was tuned on the paper record and checked once on the holdout weeks (`docs/evidence/picks_tuning.md`). A second out-of-sample look, on 12 to 17 December, did not confirm it: it trailed `picks-v1` and missed three of the five criteria, with one hour deciding the `paper-v1` result (`docs/evidence/out_of_sample_1217.md`). Nothing there is a reason to roll back to `picks-v1`, so it stays. Changes that only help under the 10% queue share, and lose under the generous reading, wait for the manual-trade log to say which reading is closer to the game.

## Known biases

These come from ADR-0008 and stay until the M4 sensitivity grid and the manual-trade log test them:

- Bucket averages hide each bucket's extremes, so fills at a touch are under-detected.
- Queue position is unknown. The 10% share is an assumption, and it is weakest on one-coin ideas, where the sell price is one coin above the buy and very large queues wait at both prices (runes, essence, feathers, logs). There the simulator buys something for 99% of ideas, and 60% realise exactly what they promised (91% of the promise kept overall, against a 78% loss for every other idea). Those items need a real trade before their record is believed.
- Outage buckets: in a bucket where the source published far fewer items than usual (`docs/methodology/outage_rule.md`), an item missing from it reads as not traded, so a fill or a sale may be missed. Each row of the record counts the outage buckets in its window (`outage_buckets`); in the first run, 343 of 1,051 hours had at least one.
- Overlapping ideas: the same item can be an idea every hour, so the record sums ideas that one player could not all follow (the buy limit resets every 4 hours, and capital is shared). Totals measure the rule, not a reachable income.
