# Architecture Decision Records

Each record captures one decision: the context, what was decided, the consequences and the alternatives rejected. Records are never edited to change a decision; a new record supersedes the old one and both stay.

Status values: **Accepted**, **Accepted, pending spike** (holds unless the named spike fails), **Superseded by ADR-NNNN**, **Proposed**.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-runtime-actions-now-vm-after-v1.md) | Runtime: GitHub Actions now, always-on VM after v1 | Accepted, amended by 0017 (clock) |
| [0002](0002-storage-cloudflare-r2.md) | Storage: Cloudflare R2, private lake and public bucket | Accepted, amended by 0015 |
| [0003](0003-table-format-delta-lake.md) | Table format: Delta Lake | Accepted (S1 passed); amended by 0015 |
| [0004](0004-orchestration-airflow-at-phase-c.md) | Orchestration: Airflow-ready tasks now, Airflow 3 at Phase C | Accepted, amended by 0016; history DAGs brought forward (2026-11-05) |
| [0005](0005-ingestion-grain-backfill-etiquette.md) | Ingestion grain, backfill scope and API etiquette | Accepted, amended by 0015, 0016 and 0018; backfill from the Kaggle dump (2026-10-20) |
| [0006](0006-regimes-as-data.md) | Market and measurement regimes as first-class data | Accepted |
| [0007](0007-tax-model.md) | Grand Exchange tax model | Accepted (exemption seed built in M1) |
| [0008](0008-execution-policies.md) | Execution policies: Flipper, Casual, Holder | Accepted (parameters provisional until M4); amended 12 November 2026 (items that cannot be re-sold as bought are never ideas) |
| [0009](0009-reliability-dimensions.md) | Reliability shown as separate, evidenced dimensions | Accepted, amended by 0016 (Data grade v2) |
| [0010](0010-ml-promotion-gate.md) | Pre-registered ML promotion gate | Accepted |
| [0011](0011-spark-scope.md) | Spark scope: backtest grid and reprocessing only | Accepted, amended by 0015; reprocessing first (2026-11-05) |
| [0012](0012-dashboard-worker-static-assets.md) | Dashboard served by a Cloudflare Worker at kohstack.tech/ge/ | Accepted (S2 passed); amended by 0015, 0016 and 0021 |
| [0013](0013-data-publication-licensing.md) | Data publication and licensing | Accepted, amended by 0015 |
| [0014](0014-repository-ci-secrets.md) | Repository, CI, secrets and code licence (MIT) | Accepted, amended by 0016 and 0021 |
| [0015](0015-r2-free-tier-by-construction.md) | R2 stays inside the free tier by construction | Accepted, amended by 0016; 0019 sets retention and checkpoint cadence; 0020 moves backfill raw responses to R2; storage fails closed (2026-12-05) |
| [0016](0016-m1-live-screener-implementation.md) | M1 live screener: implementation decisions | Accepted, amended by 0018 (gap-fill window); 0019 sets mart retention; 0021 changes decision 17's deploy command |
| [0017](0017-clock-cloudflare-cron-dispatch.md) | The hourly clock is a Cloudflare Cron Trigger, not GitHub's scheduler | Accepted (deployed); GitHub's schedule fires after all, late (2026-12-25); a stopped ge-clock does not silence the watchdog (2026-12-25) |
| [0018](0018-history-tables-and-bounded-gap-fill.md) | History has its own tables and writer; the live gap-fill looks back 7 days at most | Accepted 21 October 2026 (PR #10); amended by 0020 (runs on a GitHub runner) |
| [0019](0019-live-table-retention.md) | Live tables keep ideas for ever and the rest for 30 days; closed months in zstd; fewer checkpoints | Accepted 24 October 2026 (all four rules on); C2's destination set by 0020; amended 26 October (run time budget), 3 November (daily compaction) and 12 November 2026 (forced rebuilds of old hours refused, accepted 4 December) |
| [0020](0020-history-job-on-a-github-runner.md) | The history job runs on a GitHub runner started on request; its raw responses live in R2 | Accepted 21 October 2026 (PR #10) |
| [0021](0021-hourly-deploy-without-route-permission.md) | The hourly job deploys a Worker version and never touches routes | Accepted 2 December 2026 (PR #28) |
| [0022](0022-paper-record-and-execution-grade.md) | The paper record is scored every hour; the Execution grade is published, not ranked on | Accepted 5 December 2026 |

Source of the decisions: `docs/decisions/2026-10-20_kickoff_decisions.md`. Evidence: `docs/research/2026-10-20_discovery_report.md`.

## Template

```markdown
# ADR-NNNN: Title

- **Status:**
- **Date:**
- **Decided by:**

## Context
## Decision
## Consequences
## Alternatives considered
## References
```
