"""SQLite adapter: six entity tables and three join tables.

A snapshot is one connection and one read transaction, opened, used and closed
on a single thread, so all four reads see the same committed state.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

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
from amendtrail.fixture import Graph, validate_graph

SCHEMA = """
CREATE TABLE revisions (
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL, source_ref TEXT NOT NULL);
CREATE TABLE passages (
  id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES revisions(id),
  first_line INTEGER NOT NULL, last_line INTEGER NOT NULL, quote TEXT NOT NULL);
CREATE TABLE claims (id TEXT PRIMARY KEY, statement TEXT NOT NULL);
CREATE TABLE corrections (
  id TEXT PRIMARY KEY, summary TEXT NOT NULL,
  notice_passage_id TEXT NOT NULL REFERENCES passages(id));
CREATE TABLE decisions (
  id TEXT PRIMARY KEY, outcome TEXT NOT NULL, booking_id TEXT);
CREATE TABLE bookings (
  id TEXT PRIMARY KEY, title TEXT NOT NULL,
  current_decision_id TEXT REFERENCES decisions(id));
CREATE TABLE withdrawals (correction_id TEXT NOT NULL, claim_id TEXT NOT NULL);
CREATE TABLE reliances (decision_id TEXT NOT NULL, claim_id TEXT NOT NULL);
CREATE TABLE citations (claim_id TEXT NOT NULL, passage_id TEXT NOT NULL);
"""

_PASSAGE_COLS = "p.id, p.first_line, p.last_line, p.quote, r.id, r.document_id, r.source_ref"


def _passage(row: Sequence) -> Passage:
    pid, first, last, quote, rid, doc, ref = row
    return Passage(pid, Revision(rid, doc, ref), int(first), int(last), quote)


def _marks(n: int) -> str:
    return ",".join("?" * n)


class _Reader:
    def __init__(self, conn: sqlite3.Connection, thread: OneThread) -> None:
        self._conn = conn
        self._thread = thread

    async def _rows(self, sql: str, params: Sequence) -> list[tuple]:
        return await self._thread.run(lambda: self._conn.execute(sql, tuple(params)).fetchall())

    async def correction(self, correction_id: str) -> Correction | None:
        rows = await self._rows(
            f"SELECT c.id, c.summary, {_PASSAGE_COLS} FROM corrections c "
            "LEFT JOIN passages p ON p.id = c.notice_passage_id "
            "LEFT JOIN revisions r ON r.id = p.revision_id WHERE c.id = ?",
            [correction_id],
        )
        if not rows:
            return None
        cid, summary, *passage = rows[0]
        if passage[0] is None or passage[4] is None:
            raise InconsistentStore(f"correction {correction_id!r} has no notice passage")
        return Correction(cid, summary, _passage(passage))

    async def withdrawn_claims(self, correction_id: str) -> list[Claim]:
        rows = await self._rows(
            "SELECT k.id, k.statement FROM withdrawals w JOIN claims k ON k.id = w.claim_id "
            "WHERE w.correction_id = ?",
            [correction_id],
        )
        return [Claim(*r) for r in rows]

    async def current_reliances(self, claim_ids: Sequence[str]) -> list[Reliance]:
        if not claim_ids:
            return []
        rows = await self._rows(
            "SELECT b.id, b.title, d.id, d.outcome, rl.claim_id FROM bookings b "
            "JOIN decisions d ON d.id = b.current_decision_id "
            "JOIN reliances rl ON rl.decision_id = d.id "
            f"WHERE rl.claim_id IN ({_marks(len(claim_ids))})",
            claim_ids,
        )
        return [Reliance(Booking(b, t), Decision(d, o), k) for b, t, d, o, k in rows]

    async def citations(self, claim_ids: Sequence[str]) -> list[Citation]:
        if not claim_ids:
            return []
        rows = await self._rows(
            f"SELECT ct.claim_id, {_PASSAGE_COLS} FROM citations ct "
            "JOIN passages p ON p.id = ct.passage_id JOIN revisions r ON r.id = p.revision_id "
            f"WHERE ct.claim_id IN ({_marks(len(claim_ids))})",
            claim_ids,
        )
        return [Citation(row[0], _passage(row[1:])) for row in rows]


class SqliteImpactStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @asynccontextmanager
    async def read_snapshot(self) -> AsyncGenerator[_Reader]:
        thread = OneThread("amendtrail-sqlite")
        try:
            conn = await thread.run(_open, self.path)
            try:
                yield _Reader(conn, thread)
            finally:
                await thread.run(_end, conn)
        finally:
            thread.shutdown()


def _open(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"SQLite store not found: {path}")
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.execute("BEGIN")
    # The read transaction starts at the first read; take it now so the whole
    # snapshot sees one state.
    conn.execute("SELECT count(*) FROM corrections").fetchone()
    return conn


def _end(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def write_graph(graph: Graph, path: str | Path) -> None:
    """Create a new SQLite file (WAL mode) holding ``graph``. Refuses to overwrite."""
    validate_graph(graph)
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"refusing to overwrite {path}")
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        with conn:
            ins = conn.executemany
            ins(
                "INSERT INTO revisions VALUES (?,?,?)",
                [(r["id"], r["document_id"], r["source_ref"]) for r in graph["revisions"]],
            )
            ins(
                "INSERT INTO passages VALUES (?,?,?,?,?)",
                [
                    (p["id"], p["revision"], p["first_line"], p["last_line"], p["quote"])
                    for p in graph["passages"]
                ],
            )
            ins(
                "INSERT INTO claims VALUES (?,?)",
                [(k["id"], k["statement"]) for k in graph["claims"]],
            )
            ins(
                "INSERT INTO corrections VALUES (?,?,?)",
                [(c["id"], c["summary"], c["notice"]) for c in graph["corrections"]],
            )
            ins(
                "INSERT INTO decisions VALUES (?,?,?)",
                [(d["id"], d["outcome"], d.get("booking")) for d in graph["decisions"]],
            )
            ins(
                "INSERT INTO bookings VALUES (?,?,?)",
                [(b["id"], b["title"], b.get("current_decision")) for b in graph["bookings"]],
            )
            ins(
                "INSERT INTO withdrawals VALUES (?,?)",
                [(w["correction"], w["claim"]) for w in graph["withdrawals"]],
            )
            ins(
                "INSERT INTO reliances VALUES (?,?)",
                [(r["decision"], r["claim"]) for r in graph["reliances"]],
            )
            ins(
                "INSERT INTO citations VALUES (?,?)",
                [(c["claim"], c["passage"]) for c in graph["citations"]],
            )
    finally:
        conn.close()
