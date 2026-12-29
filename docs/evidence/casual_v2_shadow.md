# casual-v2 shadow week: the judge's report

29 December 2026. Written by `docs/research/probes/shadow_verdict.py` (`judge`) at commit `121822b616b12f155626cac83c1b403bb246643d`, from a read-only pull of the lake taken from 14:36 to 14:39 UTC by `docs/research/probes/shadow_pull.py` at commit `e6435253954f2384b2978aa093befc98c3ead898`. The result, and the two readings fixed before the judge ran, are in `docs/registrations/casual-v2-shadow.md` under "Result (29 December 2026): pass". The price data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git; the figures here are totals and rates only.

"Counted rows: 22,200" below counts every counted row in the pull; the 16,600 in the shadow days decide. The report follows as the judge wrote it, with its headings moved one level down.

## casual-v2 shadow week: verdict

**Verdict:** pass

**Consequence:** pass: a later pull request may propose showing casual-v2, with a one-step rollback to casual-v1; logging continues until that pull request is decided; nothing is shown

Shadow days: 2026-12-21 to 2026-12-27 (UTC)
Counted rows: 22,200. Warnings: 2.

| clause | result | figures |
|---|---|---|
| (a)1 logged share | pass | 166 of 168 published hours = 0.9881 (needs >= 0.95); 1 of them published no ideas (nothing to log); share without those, not deciding: 0.994 |
| (a)2 holds | pass | 0 holds over 4 min, longest 83.743 s, 0 late hours next to a hold |
| (b) parity | pass | 16,600 of 16,600 rows compared, 0 over 1e-06; outside the shadow days, not deciding: before 1,800 of 1,800 compared, 0 over 1e-06; after 3,800 of 3,800 compared, 0 over 1e-06 |
| (c)1 gain | pass | mean daily gain 22,884,750 GP, 90% interval [19496756, 26356933] over 7 days (prediction_gate's own: the lower end rounded to whole GP, above 0) |
| (c)2 Brier | pass | model 0.22149 vs baseline calibrated 0.22638 on 16,600 ideas |

### Secondary measures (reported, not deciding)

- Brier of the logged p_baseline (the frozen map): 0.22608; uncalibrated p0: 0.23204; baseline Brier skill: 0.0944
- Precision at 10: candidate 0.6163, casual-v1 0.4319
- AUC: model 0.6875, baseline 0.6674; log loss: model 0.63055, baseline 0.64147; base rate 0.5155
- Mean daily net GP: candidate 3,862,484, casual-v1 -19,022,266; picks in common 0.3325
- Bootstrap distribution: {'p05': 19496756, 'p25': 21466119, 'p50': 22884750, 'p75': 24365712, 'p95': 26356933}, share of resamples above 0 1.0
- Hours with the bond in casual-v1's top 10 (nine picks): 0
- casual-v1 filled from rank 11 (the other reading): {'hours_short_of_10': 0, 'mean_daily_gain': 22884750, 'gain_ci90': [19496756, 26356933]}
- Matched first: {'mean_daily_gain': 11121379, 'gain_ci90': [7414604, 14602823], 'picks_missing': 0, 'picks_rescored': 2768}
- Interval coverage: not applicable: the candidate gives no interval

Daily gains (GP):

| day | gain |
|---|---|
| 2026-12-21 | 20,729,297 |
| 2026-12-22 | 18,167,162 |
| 2026-12-23 | 13,136,564 |
| 2026-12-24 | 23,799,279 |
| 2026-12-25 | 26,189,809 |
| 2026-12-26 | 31,089,633 |
| 2026-12-27 | 27,081,508 |

Calibration of p_model (ten bands):

| band | n | mean p | observed |
|---|---|---|---|
| 0.0-0.1 | 110 | 0.0781 | 0.0182 |
| 0.1-0.2 | 732 | 0.1583 | 0.1462 |
| 0.2-0.3 | 1475 | 0.2581 | 0.2732 |
| 0.3-0.4 | 2227 | 0.3483 | 0.3763 |
| 0.4-0.5 | 2662 | 0.4526 | 0.4579 |
| 0.5-0.6 | 3741 | 0.5517 | 0.5755 |
| 0.6-0.7 | 3455 | 0.6489 | 0.637 |
| 0.7-0.8 | 1908 | 0.737 | 0.7144 |
| 0.8-0.9 | 63 | 0.8199 | 0.6984 |
| 0.9-1.0 | 227 | 0.9977 | 1.0 |

### Cross-check (reported, chooses no figure)

{'record_rows': 124322, 'local_rows': 124322, 'only_in_record': 0, 'only_in_local': 0, 'rows_differing': 0, 'evaluated_ideas_differing': 0, 'evaluated_ideas_not_rescored': 0, 'rows_differing_by_column': {'bought_qty': 0, 'realised_gp': 0, 'outcome': 0, 'horizon': 0}, 'data_end': '2026-12-29T14:00:00Z', 'note': "reported only, it chooses no figure; score_paper scored each hour once with the prices it had and its run's end as the data end, the cache's data end is later"}

### Inputs and probe

| file | SHA-256 |
|---|---|
| gold__market_snapshot.parquet | `c7dd500f913491fedfdfc3b1e229b59b22f668744534a56cc2fda11ef93c9aac` |
| gold__paper_record.parquet | `954ab81f7ce9b7557bac41e43b6a8a04c197acb4e5fa522611742534f7884f4d` |
| gold__shadow_scores.parquet | `fc831d4268a72241c49fd05e8eb0090122858c1f39b00b003a890cca3c960dad` |
| ops__task_runs.parquet | `45ff4f09f51e4b65854f07c3b16ffbb34ddb14c46fe7503dc80abe1d2e69ae07` |
| silver__prices_5m.parquet | `ed24836634a850cf70051e5d245329376c6fafa3816b6c1a71e2ff50d496e59b` |
| silver__wiki_5m_buckets.parquet | `9a710b3473687e659bd0c653bc57e07c7823628f8a812c97e7cfbf4cda5414dd` |
| pull.json | `8488fa87479eff9e27b91cae50f8e8799fbefc719f7f1050656d43e666fb3230` |
| main_commits | `287a2d8ffdea427327772a3e1cf6ee3e28a999bdd3ff267fdb247a73afa19818` |
| model | `49a4590e388b1892da0b2ee061fe18ec5d141fa168373350c291101da1a95ca4` |
| registration | `3d1dac6855e3ffd5641319d35b0f3a9900e60eba91217c53bc1cc33778946071` |

Probe commit `121822b616b12f155626cac83c1b403bb246643d`, uncommitted changes: False, files changed since 4291d03: [].

### Warnings

- hour 2026-12-23T12:00:00Z has no casual-v1 idea rows in the mart
- 1 published shadow-day hours had no ideas, so nothing to log; they count as not logged (share without them, not deciding: 0.994)
