"""The methodology page's accuracy figures (`accuracy-v1`): how often the published ideas paid
off and how far they missed their promise, from the same rows as the rest of paper.json."""

import json
from datetime import timedelta

import pyarrow as pa
import pytest
from test_paper_page import AS_OF, docs, row

from ge_intel import paper, publish

GEN = AS_OF + timedelta(minutes=10)
RECENT = AS_OF - timedelta(days=2)  # the week from Monday 23 November
OLD = AS_OF - timedelta(days=9)  # the week from Monday 16 November


def known_rows():
    return [
        row(RECENT, 1, 80),  # kept 80%
        row(RECENT, 5, -40),  # a loss: kept -40%
        row(RECENT, 10, 0, bought=0, promised=50),  # no fill: kept 0%
        row(RECENT, 11, 31, promised=120),  # outside the top 10: kept 25.83%
        row(RECENT, 12, 10, promised=0),  # promised nothing: not in the median
        row(RECENT, 9, 200, promised=150),  # kept 133.3%
        row(OLD, 2, 50),
        row(OLD, 3, 20),
        row(RECENT, 4, 999, published=False),  # not on the page
        row(RECENT, 6, 999, flag=True),  # cannot be re-sold as bought
        row(AS_OF - timedelta(hours=20), 7, 999),  # horizon still open
    ]


def test_figures_for_a_known_set():
    acc = docs(known_rows())[0]["accuracy"]
    assert acc["definitions_version"] == "accuracy-v1"
    assert acc["overall"] == {
        "ideas": 8,
        "filled": 7,
        "fill_rate_percent": 87.5,
        "profit_rate_percent": 75.0,  # 6 of 8; the no-fill made nothing
        "win_rate_of_filled_percent": 85.7,  # 6 of 7
        "top10_ideas": 6,  # ranks 1, 2, 3, 5, 9 and 10; not 11 or 12
        "top10_profit_rate_percent": 66.7,  # 4 of 6
        "promise_mae_gp": 61,  # 489 / 8
        "median_kept_percent": 25.8,  # the middle of 7 ideas with a promise
    }


def test_figures_per_week_from_monday():
    weeks = docs(known_rows())[0]["accuracy"]["weeks"]
    assert [w["week_start"] for w in weeks] == ["2026-11-16T00:00:00Z", "2026-11-23T00:00:00Z"]
    old, recent = weeks
    assert (old["ideas"], old["filled"], old["top10_profit_rate_percent"]) == (2, 2, 100.0)
    assert (old["promise_mae_gp"], old["median_kept_percent"]) == (65, 35.0)  # even: the mean
    assert (recent["ideas"], recent["fill_rate_percent"], recent["profit_rate_percent"]) == (
        6,
        83.3,
        66.7,
    )
    assert (recent["win_rate_of_filled_percent"], recent["top10_profit_rate_percent"]) == (80, 50)
    assert (recent["promise_mae_gp"], recent["median_kept_percent"]) == (60, 25.8)


def test_nothing_to_divide_by_is_null_never_nan():
    rows = [row(RECENT, 20, 0, bought=0, promised=0), row(RECENT, 21, 0, bought=0, promised=0)]
    summary = docs(rows)[0]
    week = summary["accuracy"]["weeks"][0]
    assert week["filled"] == 0 and week["win_rate_of_filled_percent"] is None
    assert week["top10_ideas"] == 0 and week["top10_profit_rate_percent"] is None
    assert week["median_kept_percent"] is None and week["promise_mae_gp"] == 0
    json.dumps(summary, allow_nan=False)  # the browser's JSON parser rejects NaN
    publish.validate("paper", publish.paper_document(summary, GEN))


def test_no_accuracy_without_a_record():
    assert "accuracy" not in docs([row(RECENT, 1, 10, published=False)])[0]
    assert "accuracy" not in paper.record_documents(None, AS_OF, available=False)[0]


def test_the_contract_takes_1_1_0_with_accuracy_and_1_0_0_without():
    summary, days = docs(known_rows())
    doc = publish.paper_document(summary, GEN)
    assert doc["contract_version"] == "1.1.0"
    publish.validate("paper", doc)
    for day in days.values():
        publish.validate("paper_day", publish.paper_day_document(day))
    old = {k: v for k, v in doc.items() if k != "accuracy"} | {"contract_version": "1.0.0"}
    publish.validate("paper", old)
    doc["accuracy"]["overall"]["hit_rate"] = 1.0
    with pytest.raises(publish.ContractViolation):
        publish.validate("paper", doc)


def test_an_accuracy_fault_leaves_the_rest_of_the_page(monkeypatch, capsys):
    def broken(con):
        raise RuntimeError("boom")

    monkeypatch.setattr(paper, "read_published", lambda lake: pa.Table.from_pylist(known_rows()))
    monkeypatch.setattr(paper, "accuracy_figures", broken)
    record, days = publish.paper_page(None, AS_OF, GEN)
    assert record["available"] is True and record["totals"]["ideas"] == 8 and days
    assert "accuracy" not in record
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert events == [{"event": "paper_accuracy_unavailable", "error": "RuntimeError('boom')"}]
