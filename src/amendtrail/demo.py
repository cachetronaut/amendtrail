"""Demo: trace correction C1 through the shipped Relate graph ``fixtures/venue.rl``.

uv run python -m amendtrail.demo              # read fixtures/venue.rl as shipped
uv run python -m amendtrail.demo --rebuild    # regenerate it from fixtures/venue.json first
"""

from __future__ import annotations

import argparse
import asyncio
import os
import tempfile
from pathlib import Path

from amendtrail.core import ImpactReport, Passage, trace_correction
from amendtrail.fixture import FIXTURES, load_graph
from amendtrail.relate_store import RelateImpactStore, check_store, write_graph

DEFAULT_STORE = FIXTURES / "venue.rl"


def rebuild(store: Path) -> None:
    """Write venue.json into a fresh .rl next to ``store``, then swap it into place."""
    fd, tmp = tempfile.mkstemp(suffix=".rl", dir=store.parent)
    os.close(fd)
    os.unlink(tmp)
    try:
        write_graph(load_graph(FIXTURES / "venue.json"), tmp)
        os.replace(tmp, store)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _where(p: Passage) -> str:
    lines = str(p.first_line) if p.first_line == p.last_line else f"{p.first_line}-{p.last_line}"
    return f"{p.revision.source_ref}:{lines}"


def _quote(text: str) -> str:
    return '"' + text.replace("\n", " / ") + '"'


def render(report: ImpactReport, store: Path) -> str:
    c = report.correction
    out = [
        f"amendtrail: tracing correction {c.id} through Relate graph {store.name}",
        "",
        f"Correction {c.id}: {c.summary}",
        f"  notice  {_where(c.notice)}  {_quote(c.notice.quote)}",
        "",
    ]
    n = len(report.reviews)
    out.append(f"{n} booking{'s' if n != 1 else ''} need{'s' if n == 1 else ''} review:")
    for review in report.reviews:
        out += [
            "",
            f"  {review.booking.id}  {review.booking.title}",
            f"      current decision {review.decision.id}: {review.decision.outcome}",
        ]
        for reason in review.reasons:
            out.append(f"      relied on {reason.claim.id}: {_quote(reason.claim.statement)}")
            if not reason.passages:
                out.append("        (no cited passage recorded)")
            for p in reason.passages:
                out.append(f"        quoted  {_where(p)}  {_quote(p.quote)}")
    cli = f"relate query -d fixtures/{store.name} --read-only --mode table"
    out += [
        "",
        "Inspect the same paths yourself with the Relate CLI:",
        f"  {cli} < queries/impact.cypher",
        f"  {cli} < queries/decisions.cypher",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m amendtrail.demo")
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE, help="the .rl file to read")
    parser.add_argument("--correction", default="C1")
    parser.add_argument(
        "--rebuild", action="store_true", help="regenerate the store from fixtures/venue.json"
    )
    args = parser.parse_args(argv)
    if args.rebuild:
        rebuild(args.store)
    check_store(args.store)
    report = asyncio.run(trace_correction(RelateImpactStore(args.store), args.correction))
    print(render(report, args.store))


if __name__ == "__main__":
    main()
