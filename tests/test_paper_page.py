"""The paper record (AT7): the methodology page's totals and weeks, one file per day with every
scored idea and its outcome, and how the site words and prints the record."""

import csv
import re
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
        "tax_exempt": rank == 9,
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


def test_every_scored_day_has_its_own_file_idea_by_idea():
    rows = [row(AS_OF - timedelta(days=d), 1, 10) for d in range(2, 12)]
    rows.append(row(AS_OF - timedelta(days=2), 9, 10))  # tax exempt
    summary, days = docs(rows)
    assert len(summary["days"]) == 10 and summary["days"] == sorted(days)
    newest = days[summary["days"][-1]]["ideas"]
    assert [i["rank"] for i in newest] == [1, 9]
    assert newest[0]["snapshot_at"] == "2026-11-28T12:00:00Z" and newest[0]["outcome"] == "win"
    assert newest[1]["tax_exempt"] is True and newest[0]["tax_exempt"] is False


def test_documents_validate_and_say_when_the_record_is_missing():
    gen = AS_OF + timedelta(minutes=10)
    summary, days = docs([row(AS_OF - timedelta(days=2), 1, 10)])
    publish.validate("paper", publish.paper_document(summary, gen))
    for doc in days.values():
        day = publish.paper_day_document(doc)
        publish.validate("paper_day", day)
        assert "generated_at" not in day  # a closed day's file never changes
    empty, none = paper.record_documents(None, AS_OF, available=False)
    doc = publish.paper_document(empty, gen)
    publish.validate("paper", doc)
    assert doc["available"] is False and doc["totals"] is None and none == {}


def test_a_page_data_fault_never_stops_the_publish(monkeypatch):
    """A record row the contract rejects leaves the page unavailable; the hour still goes live."""
    gen = AS_OF + timedelta(minutes=10)
    bad = row(AS_OF - timedelta(days=2), 1, 10) | {"forced_price_source": "mid_price"}
    monkeypatch.setattr(paper, "read_published", lambda lake: pa.Table.from_pylist([bad]))
    record, days = publish.paper_page(None, AS_OF, gen)
    assert record["available"] is False and days == {}
    publish.validate("paper", record)


def test_the_page_names_the_items_the_record_leaves_out():
    # The record never scores an item in the not_flippable seed, so the page's description and
    # lede must not say that every published idea is replayed.
    names = [r["item_name"] for r in csv.DictReader(paper.SEED.read_text().splitlines())]
    page = (publish.ROOT / "site/src/ge/methodology/index.html").read_text()
    description = re.search(r'<meta name="description" content="([^"]*)">', page)[1]
    lede = re.search(r'<p class="lede">(.*?)</p>', page)[1]
    for text in (description, lede):
        assert "except" in text and all(f"the {name}'s" in text for name in names), text


def test_the_cards_print_the_kept_share_to_one_decimal_place():
    # Every kept share the site shows goes through pct(), so a card reads "100.0%", as the
    # record's totals do, and not "100%".
    js = (publish.ROOT / "site/src/ge/app.js").read_text()
    shown = re.findall(r"\$\{([^{}]*share_kept_percent[^{}]*)\}", js)
    assert shown and all(s.startswith("pct(") for s in shown), shown
