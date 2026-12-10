"""What actually happens when a second process writes while a Relate snapshot is open.

This runs the real ``relate`` CLI against a real .rl file. It is skipped (not
faked) if the CLI is not on PATH.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess

import pytest

from amendtrail.fixture import FIXTURES
from amendtrail.relate_store import RelateImpactStore

from .conftest import relate_cli

pytestmark = pytest.mark.skipif(relate_cli() is None, reason="relate CLI not on PATH")

WRITE = "CREATE (:Probe {id: 'P-concurrent'}) RETURN 1 AS ok"


def cli(path, query, *flags):
    exe = relate_cli()
    assert exe is not None
    return subprocess.run(
        [exe, "-d", str(path), "--json", *flags, query],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_open_snapshot_blocks_a_cli_writer_until_exit(tmp_path):
    path = tmp_path / "venue.rl"
    shutil.copyfile(FIXTURES / "venue.rl", path)

    async def scenario():
        async with RelateImpactStore(path).read_snapshot() as reader:
            before = await reader.withdrawn_claims("C1")
            during = await asyncio.to_thread(cli, path, WRITE)
            after_attempt = await reader.withdrawn_claims("C1")
        return before, during, after_attempt

    before, during, after_attempt = asyncio.run(scenario())
    assert during.returncode == 5, (during.returncode, during.stdout, during.stderr)
    error = json.loads(during.stdout)["error"]
    assert error["kind"] == "locked"
    assert "storage locked" in error["message"]
    assert before == after_attempt

    after = cli(path, WRITE)
    assert after.returncode == 0, (after.stdout, after.stderr)
    count = cli(path, "MATCH (p:Probe) RETURN count(p) AS n", "--read-only")
    assert json.loads(count.stdout)["data"] == [{"n": 1}]
