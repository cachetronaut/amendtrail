"""Core behaviour against a hand-written in-memory store (no database at all)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager

import pytest

from amendtrail import (
    Booking,
    Citation,
    Claim,
    Correction,
    Decision,
    InconsistentStore,
    Passage,
    Reliance,
    Revision,
    UnknownCorrection,
    trace_correction,
)

REV = Revision("r1", "doc", "doc-v1.txt")
NOTICE = Passage("P-n", Revision("r2", "doc", "doc-v2.txt"), 1, 1, "withdrawn")
CORRECTION = Correction("C", "summary", NOTICE)
K = Claim("K", "claim")


class FakeStore:
    def __init__(self, *, reliances=(), citations=(), fail_on=None):
        self._reliances = list(reliances)
        self._citations = list(citations)
        self.fail_on = fail_on
        self.log: list[str] = []

    @asynccontextmanager
    async def read_snapshot(self):
        self.log.append("open")
        try:
            yield self
        finally:
            self.log.append("close")

    def _read(self, name):
        self.log.append(name)
        if self.fail_on == name:
            raise OSError(f"disk on fire during {name}")

    async def correction(self, correction_id):
        self._read("correction")
        return CORRECTION if correction_id == "C" else None

    async def withdrawn_claims(self, correction_id):
        self._read("withdrawn_claims")
        return [K]

    async def current_reliances(self, claim_ids):
        self._read("current_reliances")
        return self._reliances

    async def citations(self, claim_ids):
        self._read("citations")
        return self._citations


def run(store, cid="C"):
    return asyncio.run(trace_correction(store, cid))


def test_all_four_reads_happen_inside_one_snapshot():
    store = FakeStore(reliances=[Reliance(Booking("B", "b"), Decision("D", "d"), "K")])
    run(store)
    assert store.log == [
        "open",
        "correction",
        "withdrawn_claims",
        "current_reliances",
        "citations",
        "close",
    ]


def test_unknown_correction_raises_and_closes_snapshot():
    store = FakeStore()
    with pytest.raises(UnknownCorrection):
        run(store, "nope")
    assert store.log == ["open", "correction", "close"]


@pytest.mark.parametrize(
    "read", ["correction", "withdrawn_claims", "current_reliances", "citations"]
)
def test_storage_errors_raise_never_empty(read):
    store = FakeStore(fail_on=read)
    with pytest.raises(OSError, match="disk on fire"):
        run(store)
    assert store.log[-1] == "close"


def test_two_current_decisions_for_one_booking_is_an_error():
    b = Booking("B", "b")
    store = FakeStore(
        reliances=[Reliance(b, Decision("D1", "x"), "K"), Reliance(b, Decision("D2", "y"), "K")]
    )
    with pytest.raises(InconsistentStore, match="more than one current decision"):
        run(store)


def test_rows_for_claims_not_withdrawn_are_ignored():
    store = FakeStore(
        reliances=[
            Reliance(Booking("B", "b"), Decision("D", "d"), "K"),
            Reliance(Booking("X", "x"), Decision("DX", "dx"), "OTHER"),
        ],
        citations=[Citation("OTHER", Passage("P9", REV, 9, 9, "q"))],
    )
    report = run(store)
    assert [r.booking.id for r in report.reviews] == ["B"]
    assert report.reviews[0].reasons[0].passages == ()


def test_importing_the_core_loads_no_database():
    code = (
        "import sys, amendtrail, amendtrail.core;"
        "bad = [m for m in ('relate', 'sqlite3', '_sqlite3') if m in sys.modules];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
