# Registration: casual-v2 (a model of the chance of profit, ranked by a cautious expected GP)

Written 19 December 2026 at about 08:25 UTC, in ADR-0010's format, before any figure from the test days was computed. Changing anything after results are seen needs a new registration with new, later test days.

- **Policy:** `casual-v2`, a candidate only. Nothing on the site changes: `casual-v1` stays published whatever the result. A pass earns a shadow week (scores logged, not shown) under a later registration; a fail is published as a negative result on the methodology page.

- **Candidate model(s) and baseline:**
  - **Candidate:** L2-regularised logistic regression for `y = 1` when an idea's realised GP under `paper-v1` is above 0 (a loss, flat result or no fill is 0). Features are standardised on the training rows. Penalty λ = 1.0 on the coefficients, none on the intercept. Fitted by Newton's method (IRLS) to a change below 1e-8, in DuckDB and plain Python, with no new dependency. Its score ranks ideas by a cautious expected GP: `p * promised_gp - (1 - p) * L`. Here `L` is the item's mean loss size (absolute GP) over its losing filled ideas in the Execution grade's window at the hour. Where the item has none, `L` is its group's mean, with the group defined as in `prediction-baseline-v1`.
  - **Baseline for GP:** `casual-v1`'s own order, its top 10 published ideas each hour (`idea_rank` 1 to 10).
  - **Baseline for Brier:** `prediction-baseline-v1`'s calibrated estimate, the same ideas.
  - **Candidate pool:** each hour's published ideas (the 100 the site shows). The candidate picks its top 10 from them by the score above, so both sides draw from the same ideas.

- **Training window rule:**
  - Weekly retraining.
  - For a test week starting at `W`, train on published ideas whose horizon closed at or before `W - 24 hours`. Rows whose label window overlaps the test week are dropped, plus a 24-hour embargo.
  - Training starts at the first hour with a 14-day record (3 November 2026).

- **Test weeks (first and last, UTC):**
  - **Development weeks:** from the week of 10 November to the week of 7 December, using only what was observable before 12 December 00:00. These are for development and are reported, but do not decide the gate.
  - **Gate:** idea hours **12 December 2026 00:00 to 17 December 2026 23:00 UTC**, six whole UTC days, run once by plain code after this file and the probe are committed. The model for them is fitted on rows with horizon at or before 11 December 00:00.
  - **Already seen in those days:** the prospects sheets of 13 December (01:00, 04:00, 09:00) and 15 December (03:00), nine items in four hours. These sheets come from the picks sheet, not from these rankings.
  - **The catch:** six day-blocks give little statistical power, so "not proven" is the likely outcome and is reported as such.

- **Primary metric and gate (as above):** both must hold on the test days.
  1. The lower end of the 90% confidence interval of the mean daily gain is above 0. The gain is net GP per slot-day: the summed realised GP of the candidate's 10 picks per hour minus `casual-v1`'s top 10, summed over each UTC day. The interval comes from a day-block bootstrap: 2,000 resamples of whole UTC days, seed 20261219, percentile interval.
  2. The candidate's Brier score for P(net > 0) on the test days' published ideas is no worse than `prediction-baseline-v1`'s calibrated Brier on the same ideas.

- **Secondary metrics reported:**
  - precision at 10 for both rankings;
  - a calibration table in ten bands;
  - AUC and log loss;
  - the daily gains and the bootstrap distribution;
  - the gain under the generous fill reading ("matched first") where it can be computed.
  - **Interval coverage:** not applicable, because the candidate gives no interval; reported as such.

- **Feature list frozen at commit** (all known at the idea hour; nothing from after it):
  1. `p0`, the shrunk record rate of `prediction-baseline-v1` (before calibration);
  2. `log(1 + n_filled)`, the item's filled ideas in the Execution grade's window;
  3. the item's capture in that window (realised over promised), clipped to [-3, 3], 0 with no record;
  4. `log(1 + sell - buy)`, the margin in coins;
  5. `(sell - buy) / buy`, the margin as a share of the buy;
  6. `log10(buy_price)`;
  7. exit load: `feasible_quantity` over the summed high-side (instant-buy) volume of the 24 hours before the hour, as in picks-v2;
  8. run-up: the low-side VWAP of the 24 hours before the hour over the low-side VWAP of the 7 days before it, minus 1;
  9. volatility: the standard deviation of hourly log returns of the low-side VWAP over the 7 days before the hour;
  10. Data grade A (1) or B (0);
  11. `sin` and `cos` of the UTC hour of day (2π × hour / 24);
  12. members (1) or free-to-play (0);
  13. one-coin margin (1) or wider (0).

  A missing feature (no trades in the window) takes the training rows' median, and a 0/1 flag for each such feature is added. The flag names are fixed now: `missing_run_up`, `missing_volatility`, `missing_exit_load`.

- **Registered by / date:** the maintainer (Claude), under Sylvester's delegation of 4 December 2026; 19 December 2026.
