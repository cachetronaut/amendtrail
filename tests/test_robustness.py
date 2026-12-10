"""Failure modes and consistency: missing stores, WAL snapshots, broken invariants."""

from __future__ import annotations

import asyncio
import copy
import shutil
import sqlite3

import pytest
import relate

from amendtrail import InconsistentStore, trace_correction
from amendtrail.fixture import FIXTURES, InvalidGraph, load_graph, validate_graph
from amendtrail.relate_store import RelateImpactStore, check_store
from amendtrail.sqlite_store import SqliteImpactStore
from amendtrail.sqlite_store import write_graph as write_sqlite

VENUE = FIXTURES / "venue.json"


@pytest.mark.parametrize(
    ("store_type", "label"),
    [(RelateImpactStore, "Relate"), (SqliteImpactStore, "SQLite")],
)
def test_missing_store_file_raises(tmp_path, store_type, label):
    missing = tmp_path / "nope.db"
    with pytest.raises(FileNotFoundError, match=f"{label} store not found"):
        asyncio.run(trace_correction(store_type(missing), "C1"))
    assert not missing.exists(), "reading must never create the store"


def test_sqlite_snapshot_keeps_its_view_across_a_concurrent_wal_commit(tmp_path):
    path = tmp_path / "venue.sqlite"
    write_sqlite(load_graph(VENUE), path)
    assert sqlite3.connect(path).execute("PRAGMA journal_mode").fetchone() == ("wal",)

    def concurrent_write():
        writer = sqlite3.connect(path)
        with writer:
            writer.execute("INSERT INTO withdrawals VALUES ('C1', 'K-west-step-free')")
        writer.close()

    async def scenario():
        async with SqliteImpactStore(path).read_snapshot() as reader:
            before = await reader.withdrawn_claims("C1")
            await asyncio.to_thread(concurrent_write)  # commits while the snapshot is open
            during = await reader.withdrawn_claims("C1")
        async with SqliteImpactStore(path).read_snapshot() as reader:
            after = await reader.withdrawn_claims("C1")
        return before, during, after

    before, during, after = asyncio.run(scenario())
    assert [c.id for c in before] == ["K-east-step-free"]
    assert during == before
    assert sorted(c.id for c in after) == ["K-east-step-free", "K-west-step-free"]


def _graph():
    return copy.deepcopy(load_graph(VENUE))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda g: g["corrections"][0].pop("notice"), "is missing 'notice'"),
        (lambda g: g["corrections"][0].update(notice="P-nowhere"), "notice 'P-nowhere'"),
        (lambda g: g["claims"].append(dict(g["claims"][0])), "duplicate id 'K-east-step-free'"),
        (
            lambda g: g["bookings"][0].update(current_decision="D2"),
            "'B1' has current decision 'D2' of booking 'B2'",
        ),
        (lambda g: g["passages"][0].update(first_line=0), "1 <= first_line <= last_line"),
    ],
)
def test_loader_rejects_broken_invariants(mutate, message):
    graph = _graph()
    mutate(graph)
    with pytest.raises(InvalidGraph, match=message):
        validate_graph(graph)


def test_shipped_store_passes_the_invariant_check():
    check_store(FIXTURES / "venue.rl")


def _hand_edit(tmp_path, cypher):
    path = tmp_path / "edited.rl"
    shutil.copyfile(FIXTURES / "venue.rl", path)
    conn = relate.connect(str(path))
    try:
        conn.execute(cypher)
    finally:
        conn.close()
    return path


def test_hand_edited_rl_without_notice_is_rejected(tmp_path):
    path = _hand_edit(tmp_path, "MATCH (:Correction {id: 'C1'})-[e:DOCUMENTED_BY]->() DELETE e")
    with pytest.raises(InvalidGraph, match="correction without exactly one DOCUMENTED_BY.*: C1"):
        check_store(path)
    with pytest.raises(InconsistentStore, match="no DOCUMENTED_BY passage"):
        asyncio.run(trace_correction(RelateImpactStore(path), "C1"))


def test_hand_edited_rl_with_a_second_notice_outside_any_revision_is_rejected(tmp_path):
    path = _hand_edit(
        tmp_path,
        "MATCH (c:Correction {id: 'C1'}) "
        "CREATE (c)-[:DOCUMENTED_BY]->(:Passage {id: 'P-orphan', first_line: 1, "
        "last_line: 1, quote: 'stray'})",
    )
    with pytest.raises(InvalidGraph, match="correction without exactly one DOCUMENTED_BY.*: C1"):
        check_store(path)
    with pytest.raises(InconsistentStore, match="matched 2 notices"):
        asyncio.run(trace_correction(RelateImpactStore(path), "C1"))


def test_hand_edited_rl_with_two_current_decisions_is_rejected(tmp_path):
    path = _hand_edit(
        tmp_path,
        "MATCH (b:Booking {id: 'B1'}), (d:Decision {id: 'D2'}) "
        "CREATE (b)-[:HAS_CURRENT_DECISION]->(d)",
    )
    with pytest.raises(InvalidGraph, match="more than one current decision: B1"):
        check_store(path)
    with pytest.raises(InconsistentStore, match="more than one current decision"):
        asyncio.run(trace_correction(RelateImpactStore(path), "C1"))
