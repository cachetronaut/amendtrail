"""Relate adapter: the impact graph lives in one ``.rl`` file as native nodes and edges.

    (Booking)-[:HAS_CURRENT_DECISION]->(Decision)-[:RELIED_ON]->(Claim)
    (Claim)-[:CITES]->(Passage)-[:IN_REVISION]->(Revision)
    (Correction)-[:WITHDRAWS]->(Claim)
    (Correction)-[:DOCUMENTED_BY]->(Passage)
    (Booking)-[:HAD_DECISION]->(Decision)   # superseded decisions, history only

A snapshot holds ONE read-only connection, opened, used and closed on a single
thread. While it is open Relate refuses a competing writer ("storage locked"),
so all four reads see the same graph.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import relate

from amendtrail._thread import OneThread
from amendtrail.core import (
    Booking,
    Citation,
    Claim,
    Correction,
    Decision,
    InconsistentStore,
    Passage,
    Reliance,
    Revision,
)
from amendtrail.fixture import Graph, InvalidGraph, validate_graph

_PASSAGE = (
    "p.id AS p_id, p.first_line AS p_first, p.last_line AS p_last, p.quote AS p_quote, "
    "r.id AS r_id, r.document_id AS r_doc, r.source_ref AS r_ref"
)

CORRECTION = f"""
MATCH (c:Correction {{id: $id}})
OPTIONAL MATCH (c)-[:DOCUMENTED_BY]->(p:Passage)
OPTIONAL MATCH (p)-[:IN_REVISION]->(r:Revision)
RETURN c.id AS id, c.summary AS summary, {_PASSAGE}
"""

WITHDRAWN = """
MATCH (:Correction {id: $id})-[:WITHDRAWS]->(k:Claim)
RETURN k.id AS id, k.statement AS statement
"""

CURRENT_RELIANCES = """
MATCH (b:Booking)-[:HAS_CURRENT_DECISION]->(d:Decision)-[:RELIED_ON]->(k:Claim)
WHERE k.id IN $ids
RETURN b.id AS b_id, b.title AS b_title, d.id AS d_id, d.outcome AS d_outcome, k.id AS k_id
"""

CITATIONS = f"""
MATCH (k:Claim)-[:CITES]->(p:Passage)-[:IN_REVISION]->(r:Revision)
WHERE k.id IN $ids
RETURN k.id AS k_id, {_PASSAGE}
"""


def _passage(row: Any) -> Passage:
    return Passage(
        id=row["p_id"],
        revision=Revision(row["r_id"], row["r_doc"], row["r_ref"]),
        first_line=int(row["p_first"]),
        last_line=int(row["p_last"]),
        quote=row["p_quote"],
    )


class _Reader:
    def __init__(self, conn: Any, thread: OneThread) -> None:
        self._conn = conn
        self._thread = thread

    async def _rows(self, query: str, params: dict[str, Any]) -> list[Any]:
        return await self._thread.run(lambda: list(self._conn.execute(query, params)))

    async def correction(self, correction_id: str) -> Correction | None:
        rows = await self._rows(CORRECTION, {"id": correction_id})
        if not rows:
            return None
        if len(rows) > 1:
            raise InconsistentStore(f"correction {correction_id!r} matched {len(rows)} notices")
        row = rows[0]
        if row["p_id"] is None or row["r_id"] is None:
            raise InconsistentStore(
                f"correction {correction_id!r} has no DOCUMENTED_BY passage in a revision"
            )
        return Correction(row["id"], row["summary"], _passage(row))

    async def withdrawn_claims(self, correction_id: str) -> list[Claim]:
        rows = await self._rows(WITHDRAWN, {"id": correction_id})
        return [Claim(r["id"], r["statement"]) for r in rows]

    async def current_reliances(self, claim_ids: Sequence[str]) -> list[Reliance]:
        rows = await self._rows(CURRENT_RELIANCES, {"ids": list(claim_ids)})
        return [
            Reliance(
                Booking(r["b_id"], r["b_title"]), Decision(r["d_id"], r["d_outcome"]), r["k_id"]
            )
            for r in rows
        ]

    async def citations(self, claim_ids: Sequence[str]) -> list[Citation]:
        rows = await self._rows(CITATIONS, {"ids": list(claim_ids)})
        return [Citation(r["k_id"], _passage(r)) for r in rows]


class RelateImpactStore:
    """Read-only ImpactStore over a single-file Relate graph."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @asynccontextmanager
    async def read_snapshot(self) -> AsyncGenerator[_Reader]:
        thread = OneThread("amendtrail-relate")
        try:
            conn = await thread.run(_open_read_only, self.path)
            try:
                yield _Reader(conn, thread)
            finally:
                await thread.run(conn.close)
        finally:
            thread.shutdown()


def _open_read_only(path: Path) -> Any:
    if not path.is_file():
        raise FileNotFoundError(f"Relate store not found: {path}")
    return relate.connect(str(path), read_only=True)


# --- writing: loaders live in the adapter, never in the core port -------------

_NODES = (
    ("Revision", "revisions", "{id: r.id, document_id: r.document_id, source_ref: r.source_ref}"),
    (
        "Passage",
        "passages",
        "{id: r.id, first_line: r.first_line, last_line: r.last_line, quote: r.quote}",
    ),
    ("Claim", "claims", "{id: r.id, statement: r.statement}"),
    ("Correction", "corrections", "{id: r.id, summary: r.summary}"),
    ("Decision", "decisions", "{id: r.id, outcome: r.outcome}"),
    ("Booking", "bookings", "{id: r.id, title: r.title}"),
)

# (section, from label, from key, edge, to label, to key)
_EDGES = (
    ("passages", "Passage", "id", "IN_REVISION", "Revision", "revision"),
    ("corrections", "Correction", "id", "DOCUMENTED_BY", "Passage", "notice"),
    ("current", "Booking", "id", "HAS_CURRENT_DECISION", "Decision", "current_decision"),
    ("history", "Booking", "booking", "HAD_DECISION", "Decision", "id"),
    ("withdrawals", "Correction", "correction", "WITHDRAWS", "Claim", "claim"),
    ("reliances", "Decision", "decision", "RELIED_ON", "Claim", "claim"),
    ("citations", "Claim", "claim", "CITES", "Passage", "passage"),
)


def write_graph(graph: Graph, path: str | Path) -> None:
    """Create a new ``.rl`` file holding ``graph``. Refuses to overwrite."""
    validate_graph(graph)
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"refusing to overwrite {path}")
    rows = dict(graph)
    rows["current"] = [b for b in graph["bookings"] if b.get("current_decision")]
    rows["history"] = [
        d
        for d in graph["decisions"]
        if d.get("booking")
        and not any(
            b["id"] == d["booking"] and b.get("current_decision") == d["id"]
            for b in graph["bookings"]
        )
    ]
    conn = relate.connect(str(path))
    try:
        conn.autocommit = False
        for label, section, props in _NODES:
            if rows[section]:
                conn.execute(
                    f"UNWIND $rows AS r CREATE (:{label} {props})", {"rows": rows[section]}
                )
        for section, a_label, a_key, edge, b_label, b_key in _EDGES:
            if rows[section]:
                conn.execute(
                    f"UNWIND $rows AS r "
                    f"MATCH (a:{a_label} {{id: r.{a_key}}}), (b:{b_label} {{id: r.{b_key}}}) "
                    f"CREATE (a)-[:{edge}]->(b)",
                    {"rows": rows[section]},
                )
        conn.commit()
    finally:
        conn.close()
    check_store(path)


# Invariants a hand-edited .rl file must keep. trace_correction also fails loudly
# (InconsistentStore) when it meets a violation, but only on the paths it reads.
STORE_INVARIANTS = (
    (
        "correction without exactly one DOCUMENTED_BY edge to a passage in exactly one revision",
        "MATCH (c:Correction) "
        "OPTIONAL MATCH (c)-[d:DOCUMENTED_BY]->(p:Passage) "
        "OPTIONAL MATCH (p)-[i:IN_REVISION]->(:Revision) "
        "WITH c, count(DISTINCT d) AS notices, count(DISTINCT i) AS revisions "
        "WHERE notices <> 1 OR revisions <> 1 RETURN c.id AS id ORDER BY id",
    ),
    (
        "booking with more than one current decision",
        "MATCH (b:Booking)-[:HAS_CURRENT_DECISION]->(d:Decision) "
        "WITH b, count(d) AS n WHERE n > 1 RETURN b.id AS id ORDER BY id",
    ),
)


def check_store(path: str | Path) -> None:
    """Check STORE_INVARIANTS on an existing .rl file; raise InvalidGraph naming each breach."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Relate store not found: {path}")
    conn = relate.connect(str(path), read_only=True)
    try:
        problems = [
            f"{rule}: {row['id']}"
            for rule, query in STORE_INVARIANTS
            for row in conn.execute(query)
        ]
    finally:
        conn.close()
    if problems:
        raise InvalidGraph(f"{path.name} breaks store invariants:\n  " + "\n  ".join(problems))


def dump_graph(path: str | Path) -> list[str]:
    """Every node and edge as sorted text lines, to compare two stores logically."""
    conn = relate.connect(str(path), read_only=True)
    try:
        nodes = conn.execute("MATCH (n) RETURN labels(n) AS l, properties(n) AS p")
        edges = conn.execute(
            "MATCH (a)-[e]->(b) RETURN a.id AS a, type(e) AS t, b.id AS b, properties(e) AS p"
        )
        lines = [f"node {sorted(r['l'])} {sorted(r['p'].items())}" for r in nodes]
        lines += [f"edge {r['a']} -{r['t']}-> {r['b']} {sorted(r['p'].items())}" for r in edges]
    finally:
        conn.close()
    return sorted(lines)
