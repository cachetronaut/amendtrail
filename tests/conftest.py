from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from amendtrail import relate_store, sqlite_store
from amendtrail.fixture import Graph

BACKENDS: dict[str, tuple[Callable[[Graph, Path], None], type, str]] = {
    "relate": (relate_store.write_graph, relate_store.RelateImpactStore, "store.rl"),
    "sqlite": (sqlite_store.write_graph, sqlite_store.SqliteImpactStore, "store.sqlite"),
}


@pytest.fixture(params=sorted(BACKENDS))
def backend(request) -> str:
    return request.param


@pytest.fixture
def make_store(tmp_path: Path) -> Callable[[str, Graph], object]:
    def make(backend: str, graph: Graph):
        write, store_type, name = BACKENDS[backend]
        path = tmp_path / f"{backend}-{name}"
        write(graph, path)
        return store_type(path)

    return make


def relate_cli() -> str | None:
    return shutil.which("relate")
