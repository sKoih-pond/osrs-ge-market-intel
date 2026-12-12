# Picks tuning: pre-registered rules (written before any holdout result is seen)

Written 12 Dec 2026, before the proposers start. Nothing below changes after the holdout is read.

## Question

The 11 Dec back-test (three prospects, one day) suggested four lessons: a falling market forces
out held stock at a loss (Runite bolts), win share hides the size of losses, big stacks are slow
to sell at 10% of the volume, and a buy priced below a rising market never fills (Limpwurt root).
Do rules built on those lessons, known at the hour, pick better sheets than picks-v1 over the
full record?

## Data and split

- Candidates: every Data grade A idea on a rated item (at least 30 filled ideas in 14 days), not
  on the not-flippable list, with features known at its hour and its outcome under paper-v1.
- Tuning: hours from the first gradable hour to the embargo (1 day before the holdout).
- Holdout: hours from 27 Nov 2026 00:00 UTC to the newest scorable hour. Sealed: proposers and
  their verifiers never read it. It is evaluated once, by plain code, on the final rules only.

## Primary measure

GP per hour of the non-probe sheet (up to 4 members and 2 free-to-play picks), scored by paper-v1
(the 10% queue share, the site's own rule), an hour without a sheet counting as 0.

## A rule replaces picks-v1 only if, on the holdout, all of these hold

1. Its GP per hour beats picks-v1's in at least 90% of paired day-block bootstrap resamples.
2. Under the generous fill reading (matched first) its GP per hour is at least picks-v1's.
3. Its worst 5% of sheets (CVaR 5%) is no worse than picks-v1's.
4. No single item makes up more than 30% of its picks.
5. It holds in both halves of the tuning period (checked by the verifiers before the holdout).

If several pass, the simplest one (fewest conditions, one mechanism) ships. If none pass, picks-v1
stays and the result is published as a null result, with the harness, so the trade log can be
compared against the same machinery.

## Not tuned

The fill rule (paper-v1's 10% share and its prices), the screener's ideas (casual-v1), the Data
and Execution grades. Those feed the hourly page and need the in-game trade log first
(docs/plans/v1.md).

## Amendment, written after the tuning round and before the holdout is opened

Tuning round (4 proposers, 2 verifiers, 1 auditor): about 62 rule variants were tried on the
tuning weeks. Three lessons gave no rule (falling market, loss size, fills). One rule survived
verification and is the ONLY rule eligible to replace picks-v1:

- **exit-load-under-0.05**: picks-v1 plus `qty_over_highvol24 < 0.05` (the listed stack is under
  5% of the item's instant-buy volume in the 24 hours before the hour). Tuning weeks: +738 GP per
  hour with the corrected hour count (+833 per sheet), better in 100% of resamples, 10 days better
  and 0 worse, both halves.

Reported on the holdout but NOT eligible to ship this round (they failed criterion 2 on the
tuning weeks; they are shown to inform the trade log, which can tell the two readings apart):
- E1 load under 0.02: `... and qty_over_highvol24 < 0.02`
- E2 no 24 h run-up: `... and ret_24h_7d < 0.05`
- E3 liquid buys: `... and instant_sell_volume_1h >= 10000`

Also reported, descriptive: picks-v1's cost of acting an hour late, and an hour late at one
coin lower (the two things that turned the 11 Dec sheet from -17.7k into -110.5k).

Evaluator corrections from the audit, made before the holdout is read: rule SQL sees only the
columns known at the hour and cannot read files; GP per hour counts every clock hour in the
period (a sheetless hour as 0); size is fixed at 1. "GP per hour" is the mean GP of one sheet
traded on its own each hour, not an income: consecutive sheets repeat items and share buy limits.

Sensitivity: the holdout includes 11 Dec, the back-test day that suggested the lessons. Results
are also shown without 11 Dec; the decision uses the pre-registered full holdout.
