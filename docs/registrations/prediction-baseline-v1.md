# Registration: prediction-baseline-v1 (the chance that an idea makes money)

Written 19 December 2026 at about 08:25 UTC, before any figure from the test days was computed. Nothing below changes after the test days are read. A change needs a new registration with new, later test days (ADR-0010).

## Why

ADR-0009 promised a **Prediction** dimension: a calibrated chance that an idea makes money, shown with the observed hit rate of its band. It allows a *baseline* to be shown "once its own calibration is measured", without the ML gate. This file fixes how that baseline is built and measured, and the rule that decides whether the cards may show it.

## The event

For each idea, `y = 1` when its realised GP under `paper-v1` is above 0, else `y = 0`. A loss, a flat result and an idea that never fills all count as 0. Two parts are reported beside it: the chance of a fill (`bought_qty > 0`) and the chance of profit given a fill.

## Population

Every idea in the scored record (`paper-v1`, policy `casual-v1`, not on the not-flippable list). Figures are reported for **published ideas** (`published = true`, what the site shows) and for all ideas; the display rule is judged on published ideas.

## The estimate, at idea hour `h` for item `i`

1. **The item's record**, exactly the Execution grade's window (`src/ge_intel/paper.py:212-251`): the item's ideas with `snapshot_at >= h - 14 days` and `horizon <= h`. `n` is their count, `k` the count with realised GP above 0.
2. **Its group** `g`: the item's Execution grade at `h` (A, B, C, or unrated below 30 filled ideas) × one-coin margin (`sell - buy = 1`) or wider × members or free-to-play. The group's rate `m_g` is pooled `k / n` over every item's record in the group, from the same window at `h`.
3. **Shrinkage**: `p0 = (k + a * m_g) / (n + a)`. The weight `a` is chosen from {5, 10, 20, 50, 100} pseudo-ideas by the lowest Brier score over the development weeks, then fixed. With no record (`n = 0`), `p0 = m_g`; with no group rate either, the pooled rate of all records at `h`.
4. **Calibration**: a monotone (isotonic, pool-adjacent-violators) map from `p0` to `y`, fitted for each week on published ideas whose horizon closed before that week started and whose idea hour is within the 21 days before it. A week is only evaluated once at least 7 days of such ideas exist.
5. `p = calibrated(p0)`, clipped to [0.01, 0.99].

Pure Python and DuckDB; no new dependency.

## Weeks

UTC weeks starting Monday.

- **Development:** everything observable before **12 December 2026 00:00 UTC**: ideas and prices before it, and outcomes whose horizon closed before it. The development weeks run from the first evaluable week (expected to be the week of 10 November) to the week of 7 December, cut at that boundary.
- **Test:** idea hours **12 December 00:00 to 17 December 23:00 UTC** (six whole UTC days), their outcomes scored by `paper-v1`. Run once, by plain code, after this file and the probe are committed. No tuning has used these days: the 12 December picks holdout ended on 11 December at 09:00.
- **Already seen in the test days and not used for any choice here:** the prospects sheets of 13 December 01:00, 04:00 and 09:00 UTC and 15 December 03:00 UTC (nine items, four hours), their back-tests, and the dry-run figures of 15 December.

## Measures (each week, development and test)

- **Brier score.** Also **Brier skill** against the pooled rate of the same calibration window (above 0 means better than always saying the average), and its split into reliability, resolution and uncertainty (Murphy).
- **Reliability table** in ten equal bands of `p` (0 to 0.1 … 0.9 to 1.0): mean `p`, observed rate, n.
- **AUC** and **log loss**.
- **Precision at 10:** the share of each hour's published ideas ranked 1 to 10 (`idea_rank`) with `y = 1`.
- **Fill rate.**
- **Error of the promise:** the mean absolute error of promised GP against realised GP, and the median of realised over promised.

## Display rule (decided now)

The cards may show `p` only if both hold, judged on published ideas:

1. Brier skill is above 0 in every development week and in the test days.
2. In the test days, every band with n of at least 200 has its mean `p` within 5 points of its observed rate.

If either fails, `p` is not shown on the cards, and the methodology page reports the result as a negative result with its figures.

## Not tuned

The scorer (`paper-v1`, its 10% share and prices), `casual-v1`'s ideas and ranking, the Data and Execution grades.

## Registered by / date

The maintainer (Claude), under Sylvester's delegation of 4 December 2026; 19 December 2026.
