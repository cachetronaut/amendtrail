from __future__ import annotations

import subprocess
import sys

import pytest

from amendtrail.fixture import FIXTURES, InvalidGraph, load_graph, validate_graph
from amendtrail.relate_store import dump_graph, write_graph


def test_venue_quotes_are_the_real_notice_lines():
    graph = load_graph(FIXTURES / "venue.json")
    refs = {r["id"]: r["source_ref"] for r in graph["revisions"]}
    for p in graph["passages"]:
        lines = (
            (FIXTURES / "notices" / refs[p["revision"]]).read_text(encoding="utf-8").splitlines()
        )
        assert "\n".join(lines[p["first_line"] - 1 : p["last_line"]]) == p["quote"], p["id"]


def test_shipped_rl_matches_what_the_loader_produces(tmp_path):
    fresh = tmp_path / "venue.rl"
    write_graph(load_graph(FIXTURES / "venue.json"), fresh)
    assert dump_graph(FIXTURES / "venue.rl") == dump_graph(fresh)


def test_demo_reads_the_shipped_store():
    proc = subprocess.run(
        [sys.executable, "-m", "amendtrail.demo"], capture_output=True, text=True, check=True
    )
    out = proc.stdout
    assert "2 bookings need review:" in out
    assert "  B1  " in out and "  B2  " in out
    assert "  B3  " not in out and "  B4  " not in out
    assert out.count('notice-v1.txt:2  "The east entrance has step-free access."') == 2


def test_loader_rejects_dangling_references():
    graph = load_graph(FIXTURES / "venue.json")
    graph["reliances"].append({"decision": "D-missing", "claim": "K-east-step-free"})
    with pytest.raises(InvalidGraph, match="decision 'D-missing' is not in decisions"):
        validate_graph(graph)
