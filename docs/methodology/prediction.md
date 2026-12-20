# Chance of profit

**Version:** `prediction-baseline-v1`, parameters `prediction-baseline-v1/2026-12-19`.
**Status:** on the idea cards from snapshot contract 1.2.0 (built 19 December 2026). The method is registered in `docs/registrations/prediction-baseline-v1.md` and does not change without a new registration (ADR-0010).

ADR-0009's Prediction dimension: for each published idea, the chance that following it makes money, shown with its band's observed hit rate and count. It is an estimate from the paper record (`docs/methodology/paper_record.md`), a simulation, not real trades. It does not change the ranking (`casual-v1`, by net GP) or the manual-trade sheet.

## The event

An idea makes money when its realised GP under `paper-v1` is above 0. A loss, a flat result and an idea that buys nothing all count as not making money.

## How `p` is built, at the hour `h` being published

`h` is the hour's end, the same moment the Execution grade is read for (`paper.grades_for`). Code: `paper.predictions_from` and `publish.snapshot_with_prediction`.

1. **The item's record:** exactly the Execution grade's window. `n` is the item's ideas with `snapshot_at >= h - 14 days` and `horizon <= h`, not on the not-flippable list; `k` is those with realised GP above 0 (the grade's `wins`: an idea wins exactly when its realised GP is above 0). An item with no idea in the window has `n = k = 0`.
2. **Its group:** the item's Execution grade at `h` (A, B, C, or unrated below 30 filled ideas) × one-coin (this idea's `sell_price - buy_price = 1`) or wider × members or free-to-play (this idea's `members`; unknown counts as free-to-play).
3. **The group's rate** `m_g`: `sum k / sum n` over the records of every item whose idea **this hour** is in the same group. Every idea of the hour counts, not only the 100 published. When the group's records hold no idea (`sum n = 0`), the rate of every flippable item's record at `h` is used instead.
4. **Shrinkage:** `p0 = (k + a × m_g) / (n + a)` with `a = 10`, chosen on the development weeks (`docs/research/probes/prediction_baseline.py` and `docs/evidence/prediction_baseline.md`, branch `research/prediction-baseline`).
5. **The map:** `p` is the value of the map block with the largest start (`lo`) at or below `p0`, or the first block's when `p0` is below every start, then clipped to [0.01, 0.99]. The map is a pool-adjacent-violators fit of `p0` to the outcome on the published ideas of the 21 days before the parameters' `fitted_through`.
6. **The band:** `floor(10 × p)`, at most 9, as `"0.0-0.1"` to `"0.9-1.0"`. A band includes its lower edge: 0.5 is in `"0.5-0.6"`.

The parameters (`alpha`, `clip`, the map's blocks and the ten bands) are frozen in `src/ge_intel/seeds/prediction_baseline_v1.json`, which ships inside the package beside the other seeds. They are aggregates only. Rebuild: `python scripts/build_prediction_params.py <probe --params-out file>`; the file's `made_by` holds the commands that made it. The group rates are never read from the parameters: they are computed from each hour's own ideas.

## When there is no number

- **Not enough history** (`{"available": false, "reason": "insufficient_history"}`): the item is unrated for the Execution grade (fewer than 30 filled ideas in its 14 days). Its `p` is still computed, since unrated ideas form their own groups, but not shown.
- **Unavailable this hour** (top-level `prediction.available` false, and no per-idea objects): the paper record could not be read (the Execution grade is unavailable too), or any fault while building the prediction, a document the contract refuses or a value that is not a number included. The hourly job prints `{"event": "prediction_unavailable", "error": ...}` and publishes the snapshot without it, so the hour always goes live (AT4).

## Fields (`snapshot.json`, contract 1.2.0)

Top level, `prediction`:

| Field | Meaning |
|---|---|
| `version` | `prediction-baseline-v1`, the registered method |
| `available` | false when no idea carries a prediction this hour (see above) |
| `predicted_at` | `h`, the hour's end (equal to `data_as_of` and the grade's `graded_at`) |
| `definition` | one plain sentence saying what the number is |
| `params_version` | the frozen parameters' version (only when available) |
| `fitted_through` | the end of the data the map and bands were fitted on (only when available) |
| `calibration_days` | the days of published ideas before `fitted_through` that the map and bands use, 21 (only when available) |

Each idea, `prediction` (present only when the top-level block is available):

| Field | Meaning |
|---|---|
| `available` | true, or false with `reason` `insufficient_history` |
| `p_profit` | `p`, the chance of profit, 0.01 to 0.99 |
| `band` | the band of `p` |
| `band_hit_rate` | the share of the band's published ideas, in the 21 days to `fitted_through`, that made money (the map's own fitting ideas: see Limits) |
| `band_n` | how many published ideas those were |
| `band_p10_kept` | the 10th percentile of realised over promised GP among them (an idea that bought nothing counts as 0); -2.5 means a tenth lost at least 2.5 times what they promised |
| `params_version` | as above |

The card shows `p` as a whole percent with its band's evidence, for example "Chance of profit: 42%. Of 5,590 published ideas it put at 40% to 50% in the 21 days to 19 Dec 2026, 44% made money; 1 in 10 lost 4.5 times what they promised, or more." A positive `band_p10_kept` reads "9 in 10 kept at least X% of what they promised", and 0 reads "at least 1 in 10 made nothing or lost money".

## Evidence

Run once on test days the method had never seen, 12 to 17 December 2026 (UTC), on a sealed copy of the record (`docs/evidence/prediction_baseline.md`, branch `research/prediction-baseline`): 13,700 published ideas, Brier score 0.2237 against 0.2497 for always saying the calibration window's average hit rate, a Brier skill of 0.104. Every band with at least 200 published ideas had its mean `p` within 3 points of its observed rate (largest gap 2.97 points, band 0.1-0.2); the two thin bands, 0.0-0.1 (95 ideas) and 0.8-0.9 (48 ideas), missed by 10.4 and 13.3 points. So the display rule passed, and each card shows its band's own count and hit rate beside `p`.

- **Brier score:** the mean of `(p - y)^2`, `y` being 1 when the idea made money. Lower is better; 50% every time scores 0.25.
- **Brier skill:** `1 - Brier / Brier of the reference`, the reference being the pooled hit rate of each week's calibration window. Above 0 beats the average.

## Limits

- The outcome is `paper-v1`'s simulated fill (at most 10% of the hour's trades at the price), with the biases listed in `docs/methodology/paper_record.md`.
- Six test days in two calibration weeks, from one market. The ends of the range are thin.
- The bands' counts, hit rates and 10th percentiles come from the same 21 days of published ideas the map was fitted on, so a band's hit rate sits close to its `p` by construction. The out-of-sample check is the test above, on days the map had not seen.
- Live, the hour's record lags a replay by about one idea hour: `score_paper` runs after `publish` (`tasks.py`), so the idea hour whose horizon closed just before `h` is scored only after the page is built. The Execution grade reads the same record and lags the same way.
- The map and bands are frozen at 19 December 2026; the registration refits the map weekly, so a newer parameters file is a rebuild with the same script, not a new method.
