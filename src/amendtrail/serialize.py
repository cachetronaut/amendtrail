"""Canonical JSON for reports. The TypeScript port emits the same bytes."""

from __future__ import annotations

import json
from typing import Any

from amendtrail.core import ImpactReport, Passage


def _passage(p: Passage) -> dict[str, Any]:
    return {
        "id": p.id,
        "revision": {
            "id": p.revision.id,
            "document_id": p.revision.document_id,
            "source_ref": p.revision.source_ref,
        },
        "first_line": p.first_line,
        "last_line": p.last_line,
        "quote": p.quote,
    }


def report_to_dict(report: ImpactReport) -> dict[str, Any]:
    c = report.correction
    return {
        "correction": {"id": c.id, "summary": c.summary, "notice": _passage(c.notice)},
        "reviews": [
            {
                "booking": {"id": r.booking.id, "title": r.booking.title},
                "decision": {"id": r.decision.id, "outcome": r.decision.outcome},
                "reasons": [
                    {
                        "claim": {"id": reason.claim.id, "statement": reason.claim.statement},
                        "passages": [_passage(p) for p in reason.passages],
                    }
                    for reason in r.reasons
                ],
            }
            for r in report.reviews
        ],
    }


def report_to_json(report: ImpactReport) -> str:
    """Two-space indented, key order as above, trailing newline (matches JSON.stringify)."""
    return json.dumps(report_to_dict(report), indent=2, ensure_ascii=False) + "\n"
