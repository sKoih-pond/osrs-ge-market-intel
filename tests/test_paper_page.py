"""The methodology page's data (AT7): totals and weeks of the published record, and one file
per day with every published idea and its outcome."""

from datetime import UTC, datetime, timedelta

import pyarrow as pa

from ge_intel import paper, publish

AS_OF = datetime(2026, 11, 30, 12, tzinfo=UTC)


def row(hour, rank, realised, *, published=True, flag=False, bought=1, promised=100):
    return {
        "snapshot_at": hour,
        "snapshot_date": hour.date(),
        "item_id": rank,
        "name": f"item {rank}",
        "idea_rank": rank,
        "published": published,
        "not_flippable": flag,
        "entry_start": hour + timedelta(minutes=15),
        "horizon": hour + timedelta(hours=24, minutes=15),
        "buy_price": 100,
        "sell_price": 110,
        "feasible_quantity": 10,
        "promised_gp": promised,
        "bought_qty": bought,
        "buy_completed_at": hour + timedelta(minutes=20) if bought else None,
        "sold_qty": bought,
        "forced_qty": 0,
        "forced_price": None,
        "forced_price_source": None,
        "realised_gp": realised,
        "outcome": "no_fill" if not bought else ("win" if realised > 0 else "loss"),
    }


def docs(rows, as_of=AS_OF):
    return paper.record_documents(pa.Table.from_pylist(rows), as_of)


def test_totals_and_weeks_count_published_scored_ideas_only():
    old = AS_OF - timedelta(days=9)  # the week before
    recent = AS_OF - timedelta(days=2)
    rows = [
        row(old, 1, 50),
        row(old, 2, -30),
        row(recent, 1, 20),
        row(recent, 2, 0, bought=0),
        row(recent, 3, 999, published=False),  # not on the page
        row(recent, 4, 999, flag=True),  # cannot be re-sold as bought
        row(AS_OF - timedelta(hours=20), 5, 999),  # horizon still open
    ]
    summary, days = docs(rows)
    t = summary["totals"]
    assert (t["ideas"], t["filled"], t["wins"], t["losses"], t["no_fill"]) == (4, 3, 2, 1, 1)
    assert (t["realised_gp"], t["promised_gp"], t["share_kept_percent"]) == (40, 400, 10.0)
    assert [w["ideas"] for w in summary["weeks"]] == [2, 2]
    assert summary["first_hour"] == "2026-11-21T12:00:00Z"
    assert summary["last_hour"] == "2026-11-28T12:00:00Z"
    assert summary["available"] is True


def test_the_page_lists_the_last_seven_days_idea_by_idea():
    rows = [row(AS_OF - timedelta(days=d), 1, 10) for d in range(2, 12)]
    summary, days = docs(rows)
    assert len(summary["days"]) == 7 and summary["days"] == sorted(days)
    first = days[summary["days"][-1]]["ideas"][0]
    assert first["snapshot_at"] == "2026-11-28T12:00:00Z" and first["outcome"] == "win"


def test_documents_validate_and_say_when_the_record_is_missing():
    gen = AS_OF + timedelta(minutes=10)
    summary, days = docs([row(AS_OF - timedelta(days=2), 1, 10)])
    publish.validate("paper", publish.paper_document(summary, gen))
    for doc in days.values():
        publish.validate("paper_day", publish.paper_document(doc, gen))
    empty, none = paper.record_documents(None, AS_OF, available=False)
    doc = publish.paper_document(empty, gen)
    publish.validate("paper", doc)
    assert doc["available"] is False and doc["totals"] is None and none == {}
