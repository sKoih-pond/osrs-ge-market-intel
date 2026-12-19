# Prospects sheet back-test

**Status:** in use from December 2026. **Code:** `ge_intel.sheet_backtest`, `ge-intel paper backtest` and `backtest-pull`. **Rules source:** the paper record (`docs/methodology/paper_record.md`), re-implemented so that the check below is independent.

A prospects sheet is a handful of picks from `ge-intel paper picks`, sent to be traded in game. The back-test answers two questions once the sheet's 24 hours have passed:

1. **What did the sheet make?** Each pick is replayed over the 5-minute prices that came after it: as the screener listed it, and as it was actually sent (a checker may have moved a price or cut a quantity, and the sheet goes out some minutes after the hour went live).
2. **Does the screener's own reading agree with the official record?** The `as_listed` pick under the screener's rules must equal its row in `gold/paper_record` on every result field. A difference means either the back-test or the hourly scorer has a fault, and neither is trusted until it is found.

The rules are written out again in `ge_intel.sheet_backtest` rather than read from `paper.score_sql`, on purpose: a check that runs the same code twice proves nothing. Only the start time (`paper.entry_start`) and the tax (`reference.item_tax_per_item`, with the same exemptions seed as the mart) are shared. The rules below were also given, without any code, to two clean-room rebuilds, which matched the back-test on every row.

## Inputs

**The plans file** (JSON) holds `sheets`, each with `sheet` (a label), `hour` (the idea hour, UTC), `sent_at` (when the sheet was sent, UTC) and `picks`. Each pick has `item_id`, `name`, `listed {buy, sell, qty}` (the screener's row) and `sent {buy, sell, qty}` (what went out).

**A folder of three files**, as `backtest-pull` writes them:

- `prices_day.parquet`: the plans' items' rows of `silver/prices_5m`, one per item per 5-minute bucket, from the day before the first sheet's hour to the day after the last. `avg_low_price` and `low_volume` are instant sells (someone selling into buy offers); `avg_high_price` and `high_volume` are instant buys. A price is null when nothing traded on that side in the bucket.
- `publish_runs.parquet`: the `publish` rows of `ops/task_runs` (`task`, `status`, `interval_end`, `finished_at`). Only `status = 'success'` counts.
- `official_record.parquet`: each sheet hour's rows of `gold/paper_record` for the plans' items. If the file is missing, the check says the record was not read.

## Plans and readings

Each pick is replayed under up to three plans:

| Plan | Prices and quantity | From |
|---|---|---|
| `as_listed` | listed buy, sell and qty | the listed start |
| `as_sent` | sent buy, sell and qty | the sent start |
| `as_sent_listed_size` | sent buy and sell, listed qty; only when the sent qty differs | the sent start |

`as_sent_listed_size` replays a checker's cut at the size it was cut from, rather than scaling the result: a smaller stack finishes buying sooner, so it also starts selling sooner.

Each plan is read two ways:

| Reading | Share s | A bucket can buy if | A bucket can sell if |
|---|---|---|---|
| `screener` | 10% | `avg_low_price` <= buy | `avg_high_price` >= sell |
| `matched_first` | 100% | `avg_low_price` < buy | `avg_high_price` > sell |

`screener` is the paper record's own rules (`paper-v1` under `casual-v1`). `matched_first` reads the market more generously: a resting offer is matched before trades at worse prices, so every unit traded strictly past our price could have been ours. Trades exactly at the price are left out, because queue position there is unknown. Neither reading is the game; the manual-trade log will say which is closer.

## The rules

**Starts and horizon (per sheet).**

- **Listed start:** take the earliest `finished_at` among successful publish runs whose `interval_end` is the sheet's `hour`; with none, use `hour` + 45 minutes (the AT4 deadline). The start is the first 5-minute boundary at or after that time: 09:10:34 becomes 09:15, exactly 09:10:00.000000 stays 09:10. Fractional seconds count: 09:10:00.012768 becomes 09:15. This is the paper record's `t0`.
- **Sent start:** the first 5-minute boundary at or after `sent_at`, by the same rule (04:39 becomes 04:40).
- **Horizon:** start + 24 hours.

**For each plan and reading:**

1. **Buy.** Qualifying buy buckets are the item's buckets with `bucket_start` at or after the start and before start + 4 hours, where `avg_low_price` is not null and passes the reading's buy test. bought = min(qty, floor(s x the total `low_volume` of all qualifying buy buckets)). The share is applied once, to the total, and rounded down; never bucket by bucket.
2. **Buy completion.** If nothing is bought the plan does nothing: nothing sold, nothing left, 0 GP, no completion time. Otherwise walk the qualifying buy buckets in time order with a running total of `low_volume`. The buy completes at `bucket_start` + 5 minutes of the first bucket where floor(s x running total) reaches bought.
3. **Sell.** Qualifying sell buckets are the item's buckets with `bucket_start` at or after the buy completion and before the horizon, where `avg_high_price` is not null and passes the reading's sell test. sold = min(bought, floor(s x the total `high_volume` of all qualifying sell buckets)).
4. **Forced exit.** left = bought - sold. If any is left, the forced price is floor(sum(`avg_low_price` x `low_volume`) / sum(`low_volume`)) over the item's buckets with `avg_low_price` not null in the hour before the horizon. The sum is exact: each price is read as the decimal it prints as (prices carry at most two decimal places), because a float sum can move the floor by 1. With no such bucket, or no volume in them, use floor(`avg_low_price`) of the item's latest bucket before the horizon that has one.
5. **Tax** on one unit sold at price P: floor(P x 2 / 100), capped at 5,000,000 (ADR-0007). So there is no tax below 50 GP. Every sheet hour is after 29 May 2025, so the rate is 2%. An item on the exemptions seed (`seeds/tax_exemptions.csv`) in the sheet hour's era pays no tax at any price, as in the paper record.
6. **GP** = sold x (sell - tax(sell) - buy) + left x (forced price - tax(forced price) - buy).

**Short data.** A window that runs past the newest bucket is cut at the data's end, and the forced exit is priced from the hour before that end. Such a row has `window_complete` false, and so does the whole result: wait for the data and run again before reading it.

**The official check.** For each pick, the `as_listed` screener reading is compared with the one official row for the sheet's hour and item: bought, sold, forced, forced price and GP, the start (`entry_start`), and the plan's buy, sell and quantity (`buy_price`, `sell_price`, `feasible_quantity`). The pick's verdict is `match`, `DIFFERS on` the fields that differ, or the number of official rows when it is not exactly one. The result's `official_check` is `match` only if every pick matched.

## Commands

```
ge-intel paper backtest-pull PLANS DIR      # read only: the three files into DIR
ge-intel paper backtest PLANS DIR OUT       # local files only: OUT is the result as JSON
```

`backtest-pull` reads the same lake as `ge-intel paper pull` (`GE_LAKE_ROOT`, or R2 with `CLOUDFLARE_ACCOUNT_ID`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` from the environment) and writes nothing to it: one read each of `silver/prices_5m` (the plans' items over a few days), `ops/task_runs` and `gold/paper_record` (the sheets' hours and items). `backtest` reads nothing but DIR. It writes OUT (`data_end`, `window_complete`, `official_check` and each sheet's starts, items and totals) and prints one line per pick, plan and reading, each pick's official verdict and each sheet's totals of `as_listed` and `as_sent` under both readings. It returns 4, with a log line saying why, if PLANS is missing or is not a plans file (a non-empty `sheets` list, each sheet with `sheet`, `hour`, `sent_at` and `picks`, each pick with `item_id`, `name`, `listed` and `sent`), or if the prices or publish runs are missing.

## Data stays out of git

The prices are the OSRS Wiki's (CC BY-NC-SA 3.0, ADR-0013) and are never committed. Keep DIR and OUT under `data/` (git-ignored). The tests use hand-made prices only.
