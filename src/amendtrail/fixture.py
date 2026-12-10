"""The shared graph fixture format (JSON), used by both loaders and both languages.

Not part of the core: the core never writes. This module only reads JSON.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SECTIONS = (
    "revisions",
    "passages",
    "claims",
    "corrections",
    "decisions",
    "bookings",
    "withdrawals",
    "reliances",
    "citations",
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures"

Graph = dict[str, list[dict[str, Any]]]


def load_graph(path: str | Path) -> Graph:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    unknown = set(data) - set(SECTIONS)
    if unknown:
        raise ValueError(f"{path}: unknown fixture sections {sorted(unknown)}")
    return {name: list(data.get(name, [])) for name in SECTIONS}


class InvalidGraph(ValueError):
    """The fixture graph breaks a reference or an invariant; nothing is written."""


# (section, field, section the id must exist in, required)
_REFERENCES = (
    ("passages", "revision", "revisions", True),
    ("corrections", "notice", "passages", True),
    ("decisions", "booking", "bookings", False),
    ("bookings", "current_decision", "decisions", False),
    ("withdrawals", "correction", "corrections", True),
    ("withdrawals", "claim", "claims", True),
    ("reliances", "decision", "decisions", True),
    ("reliances", "claim", "claims", True),
    ("citations", "claim", "claims", True),
    ("citations", "passage", "passages", True),
)


def validate_graph(graph: Graph) -> None:
    """Check every reference and invariant before a loader writes anything.

    Invariants: ids are unique per section; every correction is DOCUMENTED_BY
    exactly one notice passage; a booking has at most one current decision, and
    that decision belongs to it; passage lines are 1-based with first <= last.
    """
    problems: list[str] = []
    ids: dict[str, set[str]] = {}
    for section in ("revisions", "passages", "claims", "corrections", "decisions", "bookings"):
        seen: set[str] = set()
        for row in graph[section]:
            if row["id"] in seen:
                problems.append(f"{section}: duplicate id {row['id']!r}")
            seen.add(row["id"])
        ids[section] = seen
    for section, field, target, required in _REFERENCES:
        for row in graph[section]:
            value = row.get(field)
            if value is None:
                if required:
                    problems.append(f"{section}: {row} is missing {field!r}")
            elif value not in ids[target]:
                problems.append(f"{section}: {field} {value!r} is not in {target}")
    owner = {d["id"]: d.get("booking") for d in graph["decisions"]}
    for b in graph["bookings"]:
        current = b.get("current_decision")
        if current is not None and owner.get(current) not in (None, b["id"]):
            problems.append(
                f"bookings: {b['id']!r} has current decision {current!r}"
                f" of booking {owner[current]!r}"
            )
    for p in graph["passages"]:
        if not 1 <= p["first_line"] <= p["last_line"]:
            problems.append(
                f"passages: {p['id']!r} lines must satisfy 1 <= first_line <= last_line"
            )
    if problems:
        raise InvalidGraph("invalid graph:\n  " + "\n  ".join(problems))


def load_case(name: str) -> dict[str, Any]:
    """A shared test case: its graph, the correction to trace and what to expect."""
    case = json.loads((FIXTURES / "cases" / f"{name}.json").read_text(encoding="utf-8"))
    graph = case["graph"]
    case["graph"] = load_graph(FIXTURES / graph) if isinstance(graph, str) else graph
    for section in SECTIONS:
        case["graph"].setdefault(section, [])
    return case


def case_names() -> list[str]:
    return sorted(p.stem for p in (FIXTURES / "cases").glob("*.json"))
