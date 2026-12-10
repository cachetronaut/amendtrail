"""The shared cases in fixtures/cases, through both Python adapters.

The TypeScript suite runs the same cases against the same expected bytes.
"""

from __future__ import annotations

import asyncio

import pytest

from amendtrail import UnknownCorrection, report_to_json, trace_correction
from amendtrail.fixture import FIXTURES, case_names, load_case, load_graph

CASES = case_names()


def test_every_case_is_listed():
    assert CASES == [
        "missing_citation",
        "no_matches",
        "old_vs_current",
        "two_claims_dedupe",
        "two_passages_order",
        "unknown_correction",
        "venue_east_withdrawn",
    ]


@pytest.mark.parametrize("name", CASES)
def test_case(name, backend, make_store):
    case = load_case(name)
    store = make_store(backend, case["graph"])
    if case["expect"] == "unknown_correction":
        with pytest.raises(UnknownCorrection) as err:
            asyncio.run(trace_correction(store, case["correction_id"]))
        assert err.value.correction_id == case["correction_id"]
        return
    got = report_to_json(asyncio.run(trace_correction(store, case["correction_id"])))
    expected = (FIXTURES / "expected" / f"{name}.json").read_text(encoding="utf-8")
    assert got == expected


@pytest.mark.parametrize("name", [n for n in CASES if load_case(n)["expect"] == "report"])
def test_relate_and_sqlite_reports_are_byte_identical(name, make_store):
    case = load_case(name)
    outputs = {
        b: report_to_json(
            asyncio.run(trace_correction(make_store(b, case["graph"]), case["correction_id"]))
        )
        for b in ("relate", "sqlite")
    }
    assert outputs["relate"].encode() == outputs["sqlite"].encode()


def test_demo_scenario_flags_exactly_b1_and_b2(backend, make_store):
    report = asyncio.run(
        trace_correction(make_store(backend, load_graph(FIXTURES / "venue.json")), "C1")
    )
    assert [r.booking.id for r in report.reviews] == ["B1", "B2"]
    for review in report.reviews:
        [reason] = review.reasons
        [passage] = reason.passages
        assert (passage.revision.source_ref, passage.first_line) == ("notice-v1.txt", 2)
    assert report.correction.notice.revision.source_ref == "notice-v2.txt"


def test_empty_result_is_an_empty_tuple(backend, make_store):
    report = asyncio.run(
        trace_correction(make_store(backend, load_case("no_matches")["graph"]), "C-parking")
    )
    assert report.reviews == ()
    assert report.correction.id == "C-parking"


def test_missing_citation_keeps_reason_without_passages(backend, make_store):
    report = asyncio.run(
        trace_correction(make_store(backend, load_case("missing_citation")["graph"]), "C-nuts")
    )
    [review] = report.reviews
    [reason] = review.reasons
    assert reason.claim.id == "K-nut-free"
    assert reason.passages == ()


def test_two_withdrawn_claims_dedupe(backend, make_store):
    report = asyncio.run(
        trace_correction(make_store(backend, load_case("two_claims_dedupe")["graph"]), "C-av")
    )
    assert [r.booking.id for r in report.reviews] == ["B-a", "B-z"]
    keynote = report.reviews[1]
    assert [reason.claim.id for reason in keynote.reasons] == ["K-captions", "K-loop"]
    assert [len(reason.passages) for reason in keynote.reasons] == [1, 1]


def test_only_current_decision_counts(backend, make_store):
    report = asyncio.run(
        trace_correction(make_store(backend, load_case("old_vs_current")["graph"]), "C-lift")
    )
    assert [(r.booking.id, r.decision.id) for r in report.reviews] == [("B-new", "D-new-1")]
