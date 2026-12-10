"""The amendtrail core: one operation, no database imports.

``trace_correction(store, correction_id)`` answers one question: which bookings
have a *current* decision that explicitly relied on a claim this correction
explicitly withdraws? Same document, same entrance or unrelated claims do not
count; only the RELIED_ON -> WITHDRAWS path does.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import NamedTuple, Protocol


class Booking(NamedTuple):
    id: str
    title: str


class Decision(NamedTuple):
    id: str
    outcome: str


class Claim(NamedTuple):
    id: str
    statement: str


class Revision(NamedTuple):
    id: str
    document_id: str
    source_ref: str


class Passage(NamedTuple):
    """A quoted span of one revision; lines are 1-based and inclusive."""

    id: str
    revision: Revision
    first_line: int
    last_line: int
    quote: str


class Correction(NamedTuple):
    id: str
    summary: str
    notice: Passage


class Reliance(NamedTuple):
    booking: Booking
    decision: Decision
    claim_id: str


class Citation(NamedTuple):
    claim_id: str
    passage: Passage


class Reason(NamedTuple):
    claim: Claim
    passages: tuple[Passage, ...]


class BookingReview(NamedTuple):
    booking: Booking
    decision: Decision
    reasons: tuple[Reason, ...]


class ImpactReport(NamedTuple):
    correction: Correction
    reviews: tuple[BookingReview, ...]


class UnknownCorrection(LookupError):
    """The store has no correction with this id."""

    def __init__(self, correction_id: str) -> None:
        super().__init__(f"unknown correction: {correction_id!r}")
        self.correction_id = correction_id


class InconsistentStore(RuntimeError):
    """The store broke an invariant the core relies on."""


class ImpactReader(Protocol):
    """Reads that must all see one consistent snapshot of the store."""

    async def correction(self, correction_id: str) -> Correction | None: ...

    async def withdrawn_claims(self, correction_id: str) -> Sequence[Claim]: ...

    async def current_reliances(self, claim_ids: Sequence[str]) -> Sequence[Reliance]: ...

    async def citations(self, claim_ids: Sequence[str]) -> Sequence[Citation]: ...


class ImpactStore(Protocol):
    def read_snapshot(self) -> AbstractAsyncContextManager[ImpactReader]: ...


async def trace_correction(store: ImpactStore, correction_id: str) -> ImpactReport:
    """Bookings whose current decision relied on a claim this correction withdraws."""
    async with store.read_snapshot() as reader:
        correction = await reader.correction(correction_id)
        if correction is None:
            raise UnknownCorrection(correction_id)
        claims = _unique(await reader.withdrawn_claims(correction_id), key=lambda c: c.id)
        claim_ids = tuple(sorted(claims))
        reliances = _unique(
            (r for r in await reader.current_reliances(claim_ids) if r.claim_id in claims),
            key=lambda r: (r.booking.id, r.decision.id, r.claim_id),
        )
        relied_ids = tuple(sorted({r.claim_id for r in reliances.values()}))
        citations = _unique(
            (c for c in await reader.citations(relied_ids) if c.claim_id in claims),
            key=lambda c: (c.claim_id, c.passage.id),
        )

    passages_by_claim: dict[str, list[Passage]] = {}
    for citation in citations.values():
        passages_by_claim.setdefault(citation.claim_id, []).append(citation.passage)

    by_booking: dict[str, list[Reliance]] = {}
    for reliance in reliances.values():
        by_booking.setdefault(reliance.booking.id, []).append(reliance)

    reviews = []
    for booking_id in sorted(by_booking):
        group = by_booking[booking_id]
        decisions = {r.decision.id for r in group}
        if len(decisions) != 1:
            raise InconsistentStore(
                f"booking {booking_id!r} has more than one current decision: {sorted(decisions)}"
            )
        reasons = tuple(
            Reason(
                claim=claims[claim_id],
                passages=tuple(sorted(passages_by_claim.get(claim_id, ()), key=lambda p: p.id)),
            )
            for claim_id in sorted({r.claim_id for r in group})
        )
        reviews.append(BookingReview(group[0].booking, group[0].decision, reasons))
    return ImpactReport(correction, tuple(reviews))


def _unique[T, K](items: Iterable[T], key) -> dict[K, T]:
    """First item per stable key; the caller sorts."""
    seen: dict = {}
    for item in items:
        seen.setdefault(key(item), item)
    return seen
