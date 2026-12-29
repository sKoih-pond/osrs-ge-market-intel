"""The chance of profit (`prediction-baseline-v1`, docs/methodology/prediction.md): each rule on a
hand-made record, the contract with and without it, and a fault that never stops the hour."""

import json
import math
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pytest
from test_paper_task import HOUR, MART_EXTRA, idea_rows, lake_with

from ge_intel import paper, publish
from ge_intel.build import SNAPSHOT

H = datetime(2026, 12, 15, 10, tzinfo=UTC)
BOND = paper.not_flippable_ids()[0]
BANDS = [
    {
        "band": f"{b / 10:.1f}-{(b + 1) / 10:.1f}",
        "n": 100 * (b + 1),
        "observed": b / 10 + 0.05,
        "p10_realised_over_promised": -1.5,
    }
    for b in range(10)
]
PARAMS = {
    "params_version": "prediction-baseline-v1/test",
    "fitted_through": "2026-12-14T00:00:00Z",
    "alpha": 10,
    "calibration_days": 21,
    "clip": [0.01, 0.99],
    "map": {"blocks": [{"lo": 0.2, "p": 0.001}, {"lo": 0.4, "p": 0.55}, {"lo": 0.8, "p": 0.995}]},
    "bands": BANDS,
}


def scored(item, realised=10, *, at=H - timedelta(days=3), horizon=None, bought=1, flag=False):
    return {
        "item_id": item,
        "snapshot_at": at,
        "horizon": horizon or at + timedelta(hours=24, minutes=15),
        "bought_qty": bought,
        "realised_gp": realised if bought else 0,
        "promised_gp": 10,
        "outcome": "no_fill" if not bought else ("win" if realised > 0 else "loss"),
        "not_flippable": flag,
    }


def record(item, wins, losses=0, **kw):
    """`wins` ideas that made 10 GP and `losses` that lost 1 (each promised 10)."""
    return [scored(item, 10, **kw)] * wins + [scored(item, -1, **kw)] * losses


def hour_idea(item, buy=100, sell=110, *, members=True, is_idea=True):
    return {
        "item_id": item,
        "buy_price": buy,
        "sell_price": sell,
        "members": members,
        "is_idea": is_idea,
    }


def predict(rows, ideas, params=PARAMS):
    grades = paper.grades_from(pa.Table.from_pylist(rows), H) if rows else {}
    return paper.predictions_from(grades, ideas, params)


# --- n and k: exactly the Execution grade's window -------------------------------------------


def test_the_record_is_the_grade_window_with_its_edges():
    rows = (
        record(1, 30)
        + [scored(1, 10, at=H - timedelta(hours=25), horizon=H)]  # closed at h: counts
        + [scored(1, 10, at=H - timedelta(hours=24), horizon=H + timedelta(seconds=1))]  # open
        + [scored(1, 10, at=H - timedelta(days=14))]  # the 14-day edge: counts
        + [scored(1, 10, at=H - timedelta(days=14, seconds=1))]  # older: does not
    )
    x = predict(rows, [hour_idea(1)])[1]
    assert (x["n"], x["k"]) == (32, 32)


def test_k_counts_ideas_that_made_money_and_n_counts_every_idea():
    rows = record(1, 30, 5) + [scored(1, bought=0)] * 3 + [scored(1, 0)] * 2  # no fill, flat
    x = predict(rows, [hour_idea(1)])[1]
    assert (x["n"], x["k"], x["grade"]) == (40, 30, "A")


# --- The group: grade x one-coin x members, pooled over this hour's ideas only ---------------


def test_the_group_pools_only_this_hours_ideas_in_it():
    rows = (
        record(1, 30, 10)  # A, 30 of 40
        + record(2, 40, 10)  # A, 40 of 50
        + record(3, 50)  # A, but one-coin this hour: its own group
        + record(4, 50)  # A, but no idea this hour
        + record(5, 31)  # A, members unknown: free-to-play
        + record(6, 30)  # A, but its row is not an idea
        + record(BOND, 50, flag=True)  # never an idea, never pooled
    )
    ideas = [
        hour_idea(1),
        hour_idea(2),
        hour_idea(3, 100, 101),
        hour_idea(5, members=None),
        hour_idea(6, is_idea=False),
        hour_idea(BOND),
    ]
    out = predict(rows, ideas)
    assert set(out) == {1, 2, 3, 5}
    assert out[1]["group"] == out[2]["group"] == "A|wider|members"
    assert out[3]["group"] == "A|one-coin|members"
    assert out[5]["group"] == "A|wider|f2p"
    assert out[1]["m_g"] == out[2]["m_g"] == 70 / 90
    assert out[3]["m_g"] == 1.0 and out[5]["m_g"] == 1.0


def test_shrinkage_pulls_a_record_towards_its_group():
    rows = record(1, 30, 10) + record(2, 40, 10)
    out = predict(rows, [hour_idea(1), hour_idea(2)])
    m = 70 / 90
    assert out[1]["p0"] == (30 + 10 * m) / (40 + 10)
    assert out[2]["p0"] == (40 + 10 * m) / (50 + 10)


def test_a_group_with_no_record_falls_back_to_every_items_pooled_rate():
    rows = record(1, 30, 10) + record(4, 10, 10)  # item 4: unrated, and no idea this hour
    out = predict(rows, [hour_idea(1), hour_idea(9)])  # item 9 has no record at all
    x = out[9]
    assert (x["n"], x["k"], x["grade"], x["group"]) == (0, 0, "unrated", "unrated|wider|members")
    assert x["m_g"] == 40 / 60 and x["p0"] == 40 / 60  # n = 0: p0 is the rate itself


def test_with_no_record_anywhere_there_is_no_estimate():
    x = predict([], [hour_idea(1)])[1]
    assert x["p0"] is None and x["p"] is None
    assert publish.prediction_object(x, PARAMS) == {
        "available": False,
        "reason": "insufficient_history",
    }


def test_no_grades_means_no_predictions():
    assert paper.predictions_from(None, [hour_idea(1)], PARAMS) is None


# --- The map, the clip and the bands ----------------------------------------------------------


@pytest.mark.parametrize(
    ("p0", "p"),
    [
        (0.0, 0.01),  # below the first block: the first block's value, clipped up
        (0.2, 0.01),  # a block's own start
        (0.3999999, 0.01),
        (0.4, 0.55),
        (0.7999, 0.55),
        (0.8, 0.99),  # clipped down from 0.995
        (1.0, 0.99),
    ],
)
def test_the_step_map_at_block_edges_and_the_clip(p0, p):
    assert paper.chance_map(PARAMS, p0) == p


@pytest.mark.parametrize(
    ("p", "band"),
    [
        (0.01, "0.0-0.1"),
        (0.1, "0.1-0.2"),
        (0.3, "0.3-0.4"),
        (0.4999, "0.4-0.5"),
        (0.5, "0.5-0.6"),
        (0.6, "0.6-0.7"),
        (0.7, "0.7-0.8"),
        (0.99, "0.9-1.0"),
        (1.0, "0.9-1.0"),
    ],
)
def test_bands_include_their_lower_edge(p, band):
    assert paper.band_of(p) == band


def test_each_estimate_carries_its_bands_evidence():
    rows = record(1, 30, 10) + record(2, 40, 10)
    x = predict(rows, [hour_idea(1), hour_idea(2)])[1]
    assert x["p"] == 0.55 and x["band"] == "0.5-0.6"
    obj = publish.prediction_object(x, PARAMS)
    assert obj == {
        "available": True,
        "p_profit": 0.55,
        "band": "0.5-0.6",
        "band_hit_rate": 0.55,
        "band_n": 600,
        "band_p10_kept": -1.5,
        "params_version": "prediction-baseline-v1/test",
    }


def test_fewer_than_30_filled_ideas_is_insufficient_history():
    rows = record(1, 29) + [scored(1, bought=0)] * 20 + record(2, 30)
    out = predict(rows, [hour_idea(1), hour_idea(2)])
    assert out[1]["grade"] == "unrated" and out[1]["p"] is not None  # computed, not shown
    assert publish.prediction_object(out[1], PARAMS)["available"] is False
    assert out[2]["grade"] == "A"
    assert publish.prediction_object(out[2], PARAMS)["available"] is True


def test_the_shipped_parameters_load_and_are_aggregates_only():
    params = paper.prediction_params()
    assert params["params_version"] == "prediction-baseline-v1/2026-12-19"
    assert params["alpha"] == 10 and params["clip"] == [0.01, 0.99]
    assert [b["band"] for b in params["bands"]] == [b["band"] for b in BANDS]
    los = [b["lo"] for b in params["map"]["blocks"]]
    assert los == sorted(los) and "groups" not in params
    assert paper.PREDICTION_PARAMS.parent == paper.SEED.parent  # ships inside the package


def test_the_pages_round_the_test_band_gap_up_not_down():
    # The largest gap in a test band of 200 or more was 2.97 points (0.1-0.2): "2.9" understates it.
    for page in ("site/src/ge/methodology/index.html", "docs/methodology/prediction.md"):
        text = (publish.ROOT / page).read_text()
        assert "within 3 points" in text and "2.9 points" not in text, page


def test_the_methodology_page_names_the_shipped_parameters():
    # A refit ships a new parameters file (prediction.md); the page must name the one the cards use.
    params = paper.prediction_params()
    fitted = datetime.fromisoformat(params["fitted_through"])
    text = (publish.ROOT / "site/src/ge/methodology/index.html").read_text()
    assert f"(parameters {params['params_version']})" in text
    # Twice: how the map was fitted, and the band evidence a card names.
    assert text.count(f"{params['calibration_days']} days to {fitted.day} {fitted:%B %Y}") == 2


# --- The contract ------------------------------------------------------------------------------


def mart(items=(1, 2), hour=H):
    return [{**r, **MART_EXTRA} for r in idea_rows(hour, items=items)]


def full_doc():
    rows = record(1, 30, 10) + record(2, 10)
    grades = paper.grades_from(pa.Table.from_pylist(rows), H)
    m = mart()
    preds = paper.predictions_from(grades, m, PARAMS)
    return publish.snapshot_document(m, H, H + timedelta(minutes=9), grades, preds, PARAMS)


def test_the_snapshot_carries_each_ideas_chance_and_validates():
    doc = full_doc()
    publish.validate("snapshot", doc)
    assert doc["contract_version"] == "1.2.0"
    top = doc["prediction"]
    assert top["available"] is True and top["params_version"] == "prediction-baseline-v1/test"
    assert (top["fitted_through"], top["calibration_days"]) == ("2026-12-14T00:00:00Z", 21)
    first, second = doc["ideas"]
    assert first["prediction"]["available"] is True and first["prediction"]["band"] == "0.5-0.6"
    assert second["prediction"] == {"available": False, "reason": "insufficient_history"}


def test_without_predictions_the_snapshot_says_unavailable_and_validates():
    doc = publish.snapshot_document(mart(), H, H + timedelta(minutes=9))
    publish.validate("snapshot", doc)
    assert doc["prediction"]["available"] is False and "params_version" not in doc["prediction"]
    assert all("prediction" not in i for i in doc["ideas"])


def test_a_1_1_document_still_validates():
    doc = full_doc()
    del doc["prediction"]
    for idea in doc["ideas"]:
        del idea["prediction"]
    doc["contract_version"] = "1.1.0"
    publish.validate("snapshot", doc)


@pytest.mark.parametrize(
    "change",
    [
        {"p_profit": 1.2},
        {"band": "0.5-0.7"},
        {"band_n": -1},
        {"extra": 1},
        {"available": False},  # an unavailable one carries only its reason
    ],
)
def test_the_contract_refuses_a_malformed_prediction(change):
    doc = full_doc()
    doc["ideas"][0]["prediction"].update(change)
    with pytest.raises(publish.ContractViolation):
        publish.validate("snapshot", doc)


# --- Fail soft: the hour always goes live -----------------------------------------------------


def garbage(grades, rows, params):
    """Every key present, the wrong types: only the contract can refuse it."""
    wrong = {"p": "high", "band": "0.5-0.6", "band_hit_rate": 2, "band_n": 1.5}
    return {r["item_id"]: {"grade": "A", **wrong, "band_p10_kept": None} for r in rows}


PREDICT = paper.predictions_from


def nan(grades, rows, params):
    out = PREDICT(grades, rows, params)
    for x in out.values():
        x["p"] = x["band_hit_rate"] = math.nan
    return out


def boom(*args):
    raise RuntimeError("no prediction")


@pytest.mark.parametrize("fault", ["raises", "garbage", "nan", "params"])
def test_a_prediction_fault_publishes_the_snapshot_without_it(fault, monkeypatch, capsys):
    rows = record(1, 30, 10) + record(2, 10)
    grades = paper.grades_from(pa.Table.from_pylist(rows), H)
    if fault == "params":
        monkeypatch.setattr(paper, "prediction_params", boom)
    else:
        monkeypatch.setattr(
            paper, "predictions_from", {"raises": boom, "garbage": garbage, "nan": nan}[fault]
        )
    doc = publish.snapshot_with_prediction(mart(), H, H + timedelta(minutes=9), grades)
    publish.validate("snapshot", doc)
    json.dumps(doc, allow_nan=False)
    assert doc["prediction"]["available"] is False
    assert all("prediction" not in i for i in doc["ideas"])
    assert doc["ideas"][0]["execution_grade"] == "A"  # the grade is untouched
    event = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert event["event"] == "prediction_unavailable"
    if fault == "garbage":
        assert "ContractViolation" in event["error"]  # refused by the schema, not a KeyError


def test_the_hour_publishes_with_and_without_a_prediction_fault(tmp_path, monkeypatch):
    """The whole publish task on a local lake: one record read, the snapshot valid either way."""
    monkeypatch.delenv("GE_DEPLOY", raising=False)
    hours = [datetime(2026, 11, 10, 10, tzinfo=UTC) + k * HOUR for k in range(31)]
    ctx = lake_with(tmp_path, hours)
    end = hours[-1] + timedelta(hours=25)
    ctx.cache.clear()
    paper.score_paper(ctx, hours[0] + timedelta(hours=25), end)
    hour = pa.Table.from_pylist(mart(hour=end))
    ctx.lake.write(SNAPSHOT, hour, partition_by=["snapshot_date"], schema_mode="merge")
    reads = []
    read = paper.grades_for
    monkeypatch.setattr(paper, "grades_for", lambda lake, at: reads.append(at) or read(lake, at))

    def published(name):
        monkeypatch.setenv("GE_DIST_DIR", str(tmp_path / name))
        out = publish.publish(ctx, end - HOUR, end)
        assert out["status"] == "built"
        doc = json.loads((tmp_path / name / "ge" / "data" / "v1" / "snapshot.json").read_text())
        publish.validate("snapshot", doc)
        return doc

    ok = published("ok")
    assert ok["prediction"]["available"] is True
    assert ok["ideas"][0]["prediction"]["available"] is True  # item 1: 31 filled ideas, grade A
    assert ok["ideas"][1]["prediction"]["available"] is False  # item 2: no record
    for name, fault in (("raises", boom), ("garbage", garbage)):
        monkeypatch.setattr(paper, "predictions_from", fault)
        failed = published(name)
        assert failed["prediction"]["available"] is False
        assert all("prediction" not in i for i in failed["ideas"])
        assert failed["ideas"][0]["execution_grade"] == "A"
    assert reads == [end] * 3  # one record read per hour, shared with the grade
