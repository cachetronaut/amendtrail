// Failure modes and consistency: missing stores, startup errors, the Relate
// lock against a real CLI writer, SQLite WAL snapshots, broken invariants.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";

import { InconsistentStore, traceCorrection } from "../src/core.ts";
import { FIXTURES, type Graph, InvalidGraph, loadGraph, validateGraph } from "../src/fixture.ts";
import { RelateImpactStore } from "../src/relate.ts";
import { SqliteImpactStore, writeGraph as writeSqlite } from "../src/sqlite.ts";
import { tempDir } from "./helpers.ts";

const VENUE = `${FIXTURES}venue.json`;
const relateCli = spawnSync("sh", ["-c", "command -v relate"], { encoding: "utf8" }).stdout.trim();

for (const [label, make] of [
  ["Relate", (p: string) => new RelateImpactStore(p)],
  ["SQLite", (p: string) => new SqliteImpactStore(p)],
] as const) {
  test(`${label}: a missing store file raises and is not created`, async () => {
    const missing = join(tempDir(), "nope.db");
    await assert.rejects(traceCorrection(make(missing), "C1"), new RegExp(`${label} store not found`));
    assert.equal(existsSync(missing), false);
  });
}

test("Relate: a startup failure keeps the engine's own error message", async () => {
  const path = join(tempDir(), "not-a-graph.rl");
  writeFileSync(path, "this is not a relate file\n");
  await assert.rejects(traceCorrection(new RelateImpactStore(path), "C1"), (e: Error) => {
    assert.match(e.message, /^Relate reader failed to start: \w+: .+ \(exit 1\)$/);
    assert.doesNotMatch(e.message, /failed to start: exited \(1\)$/);
    return true;
  });
});

test(
  "Relate: an open snapshot blocks a CLI writer until the snapshot ends",
  { skip: relateCli === "" ? "relate CLI not on PATH" : false },
  async () => {
    const path = join(tempDir(), "venue.rl");
    copyFileSync(`${FIXTURES}venue.rl`, path);
    const write = () =>
      spawnSync(relateCli, ["-d", path, "--json", "CREATE (:Probe {id: 'P-ts'}) RETURN 1 AS ok"], {
        encoding: "utf8",
      });

    const during = await new RelateImpactStore(path).readSnapshot(async (reader) => {
      const before = await reader.withdrawnClaims("C1");
      const attempt = write();
      assert.deepEqual(await reader.withdrawnClaims("C1"), before);
      return attempt;
    });
    assert.equal(during.status, 5, during.stdout + during.stderr);
    const error = JSON.parse(during.stdout).error;
    assert.equal(error.kind, "locked");
    assert.match(error.message, /storage locked/);

    const after = write();
    assert.equal(after.status, 0, after.stdout + after.stderr);
  },
);

test(
  "Relate: a second notice outside any revision is an inconsistent store",
  { skip: relateCli === "" ? "relate CLI not on PATH" : false },
  async () => {
    const path = join(tempDir(), "edited.rl");
    copyFileSync(`${FIXTURES}venue.rl`, path);
    const edit = spawnSync(
      relateCli,
      [
        "-d",
        path,
        "MATCH (c:Correction {id: 'C1'}) CREATE (c)-[:DOCUMENTED_BY]->" +
          "(:Passage {id: 'P-orphan', first_line: 1, last_line: 1, quote: 'stray'})",
      ],
      { encoding: "utf8" },
    );
    assert.equal(edit.status, 0, edit.stdout + edit.stderr);
    await assert.rejects(
      traceCorrection(new RelateImpactStore(path), "C1"),
      (e: Error) => e instanceof InconsistentStore && /matched 2 notices/.test(e.message),
    );
  },
);

test("SQLite: a snapshot keeps its view across a concurrent WAL commit", async () => {
  const path = join(tempDir(), "venue.sqlite");
  writeSqlite(loadGraph(VENUE), path);
  const ids = (claims: readonly { id: string }[]) => claims.map((c) => c.id).sort();

  const [before, during] = await new SqliteImpactStore(path).readSnapshot(async (reader) => {
    const before = ids(await reader.withdrawnClaims("C1"));
    const writer = new DatabaseSync(path);
    writer.exec("INSERT INTO withdrawals VALUES ('C1', 'K-west-step-free')");
    writer.close();
    return [before, ids(await reader.withdrawnClaims("C1"))];
  });
  const after = await new SqliteImpactStore(path).readSnapshot(async (r) => ids(await r.withdrawnClaims("C1")));

  assert.deepEqual(before, ["K-east-step-free"]);
  assert.deepEqual(during, before);
  assert.deepEqual(after, ["K-east-step-free", "K-west-step-free"]);
});

const broken: [string, (g: Graph) => void, RegExp][] = [
  ["correction without notice", (g) => delete g.corrections[0]!.notice, /is missing 'notice'/],
  ["dangling notice", (g) => (g.corrections[0]!.notice = "P-nowhere"), /notice 'P-nowhere'/],
  ["duplicate claim id", (g) => g.claims.push({ ...g.claims[0]! }), /duplicate id 'K-east-step-free'/],
  [
    "current decision of another booking",
    (g) => (g.bookings[0]!.current_decision = "D2"),
    /'B1' has current decision 'D2' of booking 'B2'/,
  ],
  ["line zero", (g) => (g.passages[0]!.first_line = 0), /1 <= first_line <= last_line/],
];
for (const [name, mutate, message] of broken) {
  test(`loader rejects a broken invariant: ${name}`, () => {
    const graph = loadGraph(VENUE);
    mutate(graph);
    assert.throws(() => validateGraph(graph), (e: Error) => e instanceof InvalidGraph && message.test(e.message));
  });
}
