# amendtrail

**The running demo reads a real Relate graph.** `python -m amendtrail.demo`
opens the shipped single-file database `fixtures/venue.rl` read-only and follows
its native Cypher relationships: a booking's **current decision** → the
**claim it relied on** → **withdrawn by** the correction → the **passage it cites**
→ that passage's **revision**. Nothing is precomputed, and you can run every
step yourself with the Relate CLI.

When a source document is corrected, which decisions have to be looked at again?
`amendtrail` answers that with one operation:

```python
report = await trace_correction(store, "C1")
```

It returns the bookings whose **current** decision explicitly **relied on** a
claim that the correction explicitly **withdraws**, with the original quoted
lines (file, revision, line numbers) and the correction notice. Nothing else
counts: a booking that only mentions the same document, the same entrance, or an
unrelated claim is not flagged, and neither is a booking whose *old* decision
relied on the claim but whose current decision does not.

SQLite is the second adapter. It does not power the demo. It runs the same
shared test cases and must produce byte-identical reports, which shows the rule
lives in the core rather than in one database's queries.

**Suggested judge path (2 minutes):**

1. Run the demo (below): B1 and B2 are flagged, each with the quoted line `notice-v1.txt:2`.
2. Run `queries/decisions.cypher` against `fixtures/venue.rl`. B4's **past**
   decision `D4-old` relied on the east claim, but its **current** decision
   `D4-current` relies on west, which is why B4 is not flagged.
3. Run `queries/impact.cypher` to see the demo's answer as one Cypher path.

Built for the *Relate by Neo4j* hackathon.

## The scenario

An event coordinator books rooms against a venue notice.

| | |
|---|---|
| `notice-v1.txt` line 2 | "The east entrance has step-free access." |
| `notice-v1.txt` line 3 | "The west entrance has step-free access via the ramp on Mill Street." |
| `notice-v2.txt` line 2 | "The east entrance will be closed during the workshops." (documents correction **C1**) |

East and west are separate claims, even though they come from one notice.

| Booking | Current decision relied on | Expected |
|---|---|---|
| B1 | east | needs review |
| B2 | east | needs review |
| B3 | west (control) | not flagged |
| B4 | west now; its *old* decision `D4-old` relied on east | not flagged |

## Run the demo

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/). The TypeScript port
needs Node.js 24+ (it uses the built-in `node:sqlite` and runs `.ts` files directly).

```bash
uv run --extra relate python -m amendtrail.demo            # reads fixtures/venue.rl as shipped
uv run --extra relate python -m amendtrail.demo --rebuild  # regenerate venue.rl from venue.json first
```

Real output:

```text
amendtrail: tracing correction C1 through Relate graph venue.rl

Correction C1: East entrance closed during the workshops; it is no longer a step-free route.
  notice  notice-v2.txt:2  "The east entrance will be closed during the workshops."

2 bookings need review:

  B1  Accessible design workshop (Tue)
      current decision D1: Wheelchair users meet the host at the east entrance.
      relied on K-east-step-free: "The east entrance has step-free access."
        quoted  notice-v1.txt:2  "The east entrance has step-free access."

  B2  Screen-reader lab (Wed)
      current decision D2: Step-free arrival via the east entrance; no ramp needed.
      relied on K-east-step-free: "The east entrance has step-free access."
        quoted  notice-v1.txt:2  "The east entrance has step-free access."

Inspect the same paths yourself with the Relate CLI:
  relate query -d fixtures/venue.rl --read-only --mode table < queries/impact.cypher
  relate query -d fixtures/venue.rl --read-only --mode table < queries/decisions.cypher
```

## Inspect the graph with the Relate CLI

`fixtures/venue.rl` is a single-file Relate database committed to the repo. Install
the [Relate CLI](https://github.com/relatedb/relate#install) and query it
directly. `--read-only` guarantees nothing is written.

The standalone Relate CLI sends anonymous usage metrics by default. The
embedded Python and Node libraries do not. To opt out:

```bash
relate telemetry off      # persists the opt-out; check with: relate telemetry status
# or per shell: export DO_NOT_TRACK=1   (or RELATE_TELEMETRY=0)
```

`queries/impact.cypher` is the whole traversal as one Cypher statement:

```text
$ relate query -d fixtures/venue.rl --read-only --mode table < queries/impact.cypher
+---------+----------+--------------------+-------------------+-------------------------------------------+
| booking | decision | claim              | quoted            | quote                                     |
+---------+----------+--------------------+-------------------+-------------------------------------------+
| "B1"    | "D1"     | "K-east-step-free" | "notice-v1.txt:2" | "The east entrance has step-free access." |
| "B2"    | "D2"     | "K-east-step-free" | "notice-v1.txt:2" | "The east entrance has step-free access." |
+---------+----------+--------------------+-------------------+-------------------------------------------+
```

`queries/decisions.cypher` shows why B4 is excluded: its past decision relied on
east, but its current one relies on west.

```text
$ relate query -d fixtures/venue.rl --read-only --mode table < queries/decisions.cypher
+---------+-----------+--------------+--------------------+
| booking | status    | decision     | relied_on          |
+---------+-----------+--------------+--------------------+
| "B1"    | "current" | "D1"         | "K-east-step-free" |
| "B2"    | "current" | "D2"         | "K-east-step-free" |
| "B3"    | "current" | "D3"         | "K-west-step-free" |
| "B4"    | "current" | "D4-current" | "K-west-step-free" |
| "B4"    | "past"    | "D4-old"     | "K-east-step-free" |
+---------+-----------+--------------+--------------------+
```

## Graph model

```text
(Booking)-[:HAS_CURRENT_DECISION]->(Decision)-[:RELIED_ON]->(Claim)
(Claim)-[:CITES]->(Passage)-[:IN_REVISION]->(Revision)
(Correction)-[:WITHDRAWS]->(Claim)
(Correction)-[:DOCUMENTED_BY]->(Passage)
(Booking)-[:HAD_DECISION]->(Decision)        // superseded decisions; history only
```

These are native Relate nodes and relationships, not JSON blobs, so every step
the library takes is a Cypher path you can run yourself.

### Invariants for hand-edited `.rl` files

You can edit `venue.rl` with the Relate CLI, but keep these invariants:

- every `Correction` has exactly one `DOCUMENTED_BY` edge, to a `Passage` that
  has exactly one `IN_REVISION` edge to a `Revision`;
- every `Booking` has at most one `HAS_CURRENT_DECISION` edge. Move an old
  decision to `HAD_DECISION` instead of adding a second current one.

The demo checks these before it traces (`relate_store.check_store`) and stops
with a clear error naming each breach. `trace_correction` also raises
`InconsistentStore` if it meets a breach on a path it reads. The JSON loaders
(`write_graph`) check every reference and invariant before writing, and
`check_store` runs again after writing.

## How it uses Relate

**Mode: single file.** The graph is one `.rl` file, `fixtures/venue.rl`, which
holds Relate's WAL, snapshot and catalog. It is not in-memory and not a
directory store.

**Why single file.**

- The store ships in the repo as one file. A judge can open the same graph
  the demo reads with the Relate CLI and check the answer, with no import step.
- The library is embedded: `relate-db` runs in-process from Python, with no
  server to run.
- A single-file store opens only while no writer holds it. A read snapshot
  holds one read-only connection, so a competing writer is refused
  (`storage locked`, exit 5) until the snapshot closes. The four reads can
  never see a half-applied change (see [Tests](#tests) for the observed output).

**What the graph models.** An event coordinator's bookings and the sources they
relied on, as native nodes and relationships (see [Graph model](#graph-model)):

- `Booking`, `Decision`, `Claim`, `Passage`, `Revision` and `Correction` nodes;
- `HAS_CURRENT_DECISION` / `HAD_DECISION` for which decision is in force;
- `RELIED_ON` for the claim a decision depends on;
- `CITES` → `IN_REVISION` for where the claim was quoted (file revision and line numbers);
- `WITHDRAWS` and `DOCUMENTED_BY` for what a correction retracts and where it says so.

The question *is* a path: decision → claim ← correction, then claim → passage → revision.
A graph keeps each link explicit, with a name, so "relied on" and "withdraws"
are things you can query rather than infer.

**Relate capabilities used** (all in the code):

- **Embedded single-file store, read-only:** Python opens it with
  `relate.connect(path, read_only=True)`; TypeScript uses
  `Database.open(path, { readOnly: true })`.
- **Cypher reads:** `MATCH`, `OPTIONAL MATCH`, `WHERE … IN $ids`, aggregation
  with `count(DISTINCT …)`, and parameters.
- **Cypher writes:** `UNWIND $rows … CREATE` in one explicit transaction
  (Python `autocommit = False` and `commit()`; TypeScript `begin()` and `commit()`).
- **The Relate CLI:** `relate query --read-only` over the two files in `queries/`,
  and the concurrency test as the competing writer.

The core library never imports Relate. Relate sits behind a small port, so the
same rule runs unchanged against SQLite, which the tests use to cross-check it.

## Where the data lives

- **Persistent store:** `fixtures/venue.rl` (Relate single-file graph, committed
  to the repo). The demo reads it as shipped.
- **Source of that store:** `fixtures/venue.json`, plus the notice texts in
  `fixtures/notices/`. `python -m amendtrail.demo --rebuild` regenerates
  `venue.rl` from them, and a test checks that the shipped file holds the same
  graph as a fresh rebuild.
- **Test stores:** created in temporary directories and never written to the repo.

## Tools used

- **Relate CLI 1.2.0:** inspection queries and the concurrency test. Installed
  from the signed v1.2.0 GitHub release.
- **`relate-db` 1.2.0 (Python):** the embedded single-file store used by the demo
  and the Python Relate adapter.
- **`@relate/relate` 1.2.0 (TypeScript/Node):** the official binding, used by the
  TypeScript Relate adapter.
- **SQLite:** the comparison adapter (Python `sqlite3`, Node `node:sqlite`). It
  runs the same cases and must produce byte-identical reports.
- **Dev tooling:** uv, pytest, ruff and ty for Python; TypeScript (`tsc`) and
  `node:test`.
- **AI tools:** built with AI coding agents (Claude and Codex), which wrote and
  reviewed the code.
- **No LLM at runtime:** amendtrail makes no model or network calls and needs no
  API key.

## Port design

```python
class ImpactReader(Protocol):          # all four reads inside one snapshot
    async def correction(self, correction_id) -> Correction | None
    async def withdrawn_claims(self, correction_id) -> Sequence[Claim]
    async def current_reliances(self, claim_ids) -> Sequence[Reliance]
    async def citations(self, claim_ids) -> Sequence[Citation]

class ImpactStore(Protocol):
    def read_snapshot(self) -> AbstractAsyncContextManager[ImpactReader]

async def trace_correction(store: ImpactStore, correction_id: str) -> ImpactReport
```

- The core groups rows by booking and claim, dedupes by stable id and sorts by
  id. Every backend therefore gives identical output.
- An unknown correction raises `UnknownCorrection`. A known correction with no
  matches returns `reviews=()`.
- A matched reliance whose claim has no cited passage is kept, with
  `passages=()`.
- Storage errors raise; they are never turned into an empty result. If the
  rows the core reads show one booking with two different current decisions,
  it raises `InconsistentStore`. The core only sees bookings that relied on a
  withdrawn claim. `check_store` catches the same breach for every booking in an
  `.rl` file.
- Writes are not part of the port. Loaders (`write_graph`) live in the adapters.
- Importing `amendtrail` loads neither database, and a test checks this.

The TypeScript port (`ts/`) has the same contract and field names. The only
difference is that `readSnapshot(fn)` takes a callback where Python uses an async
context manager.

## Backends

| | Python | TypeScript |
|---|---|---|
| Relate | `amendtrail.relate_store` (`relate-db==1.2.0`) | `ts/src/relate.ts` (official `@relate/relate` 1.2.0) |
| SQLite | `amendtrail.sqlite_store` (stdlib `sqlite3`) | `ts/src/sqlite.ts` (`node:sqlite`) |

- **Relate, Python:** each snapshot opens ONE `relate.connect(path, read_only=True)`.
  It opens, runs all four reads and closes on a single worker thread, because a
  Relate connection is bound to the thread that opened it.
- **Relate, TypeScript:** the 1.2.0 Node binding has no `Database.close()`, so an
  in-process handle would keep the `.rl` file locked until the process exits.
  Each snapshot therefore runs in one short-lived child process
  (`ts/src/relate-child.ts`) that holds one read-only handle. Ending the
  snapshot ends the process, and that releases the lock.
- **SQLite:** six entity tables (revisions, passages, claims, corrections,
  decisions, bookings), with `bookings.current_decision_id`, plus join tables
  `withdrawals`, `reliances` and `citations`. A snapshot is one connection and
  one read transaction. Stores are written in WAL mode.

## Shared fixtures

`fixtures/cases/*.json` describe a graph, a correction id and the expected
outcome. `fixtures/expected/*.json` hold the exact expected report bytes. Both
languages run every case through both adapters and compare bytes:

| Case | What it pins down |
|---|---|
| `venue_east_withdrawn` | the demo: exactly B1 and B2, quoted `notice-v1.txt:2` |
| `unknown_correction` | `UnknownCorrection` |
| `no_matches` | known correction, nothing relied on it: `reviews: []` |
| `missing_citation` | reason kept with `passages: []` |
| `two_claims_dedupe` | two withdrawn claims, duplicate rows, out-of-order inserts |
| `old_vs_current` | only the current decision counts |
| `two_passages_order` | one claim, two passages from different revisions: sorted by passage id |

## Tests

Python 3.12+ with uv; TypeScript needs Node.js 24+.

```bash
uv run --extra relate pytest                          # Python: core, both adapters, shared cases, demo, concurrency
(cd ts && npm ci && npm test && npm run typecheck)    # TypeScript: same cases, then tsc --noEmit
```

`ts/.npmrc` sets `ignore-scripts=true`. The Relate binding ships prebuilt
native libraries and needs no install scripts.

`relate-db` is the optional `relate` extra, so pass `--extra relate`; without it
the Relate tests cannot import `relate`.

The concurrency test opens a Relate read snapshot on a copy of `venue.rl` and
tries a write from a second process (the real `relate` CLI). The test is
skipped, not faked, when the CLI is not installed. Observed with Relate 1.2.0:

```text
during snapshot: exit 5
{"error":{"code":"conflict","exit_code":5,"kind":"locked","message":"storage locked: /tmp/c.rl","retryable":false}}
Failed to open Relate: storage locked: /tmp/c.rl
after snapshot: exit 0 {"data":[{"ok":1}],"planCache":"miss", ...
```

(stdout, then stderr, from the writer during the snapshot. After the snapshot
closes, the same write succeeds.)

So an open snapshot blocks a competing writer outright. Readers never see a
write land mid-snapshot, and a writer has to retry after the snapshot ends. The
TypeScript suite checks the same thing through its child reader process. For
SQLite, both suites check the other guarantee: a reader keeps its view while a
concurrent WAL commit lands, and the next snapshot sees the new row.

## Layout

```text
src/amendtrail/core.py          the core: types, port, trace_correction
src/amendtrail/relate_store.py  Relate adapter + .rl loader
src/amendtrail/sqlite_store.py  SQLite adapter + loader
src/amendtrail/demo.py          the demo CLI
fixtures/                       venue.json, venue.rl, notices/, cases/, expected/
queries/                        Cypher for the Relate CLI
ts/                             TypeScript port
```

## License

MIT
