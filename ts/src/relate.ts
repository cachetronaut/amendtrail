// Relate adapter (official @relate/relate 1.2.0 binding), TypeScript port.
//
// Same graph and Cypher as src/amendtrail/relate_store.py. Each snapshot runs
// in one child process holding one read-only handle (see relate-child.ts for
// why); all four reads go to that one handle, and closing the snapshot ends
// the process, which releases the .rl lock.
import { type ChildProcessWithoutNullStreams, spawn, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";

import {
  type Citation,
  type Claim,
  type Correction,
  type ImpactReader,
  type ImpactStore,
  InconsistentStore,
  type Passage,
  type Reliance,
} from "./core.ts";
import { type Graph, validateGraph } from "./fixture.ts";

const CHILD = fileURLToPath(new URL("./relate-child.ts", import.meta.url));

const PASSAGE =
  "p.id AS p_id, p.first_line AS p_first, p.last_line AS p_last, p.quote AS p_quote, " +
  "r.id AS r_id, r.document_id AS r_doc, r.source_ref AS r_ref";

export const CORRECTION = `
MATCH (c:Correction {id: $id})
OPTIONAL MATCH (c)-[:DOCUMENTED_BY]->(p:Passage)
OPTIONAL MATCH (p)-[:IN_REVISION]->(r:Revision)
RETURN c.id AS id, c.summary AS summary, ${PASSAGE}`;

export const WITHDRAWN = `
MATCH (:Correction {id: $id})-[:WITHDRAWS]->(k:Claim)
RETURN k.id AS id, k.statement AS statement`;

export const CURRENT_RELIANCES = `
MATCH (b:Booking)-[:HAS_CURRENT_DECISION]->(d:Decision)-[:RELIED_ON]->(k:Claim)
WHERE k.id IN $ids
RETURN b.id AS b_id, b.title AS b_title, d.id AS d_id, d.outcome AS d_outcome, k.id AS k_id`;

export const CITATIONS = `
MATCH (k:Claim)-[:CITES]->(p:Passage)-[:IN_REVISION]->(r:Revision)
WHERE k.id IN $ids
RETURN k.id AS k_id, ${PASSAGE}`;

type Row = Record<string, unknown>;

const passage = (row: Row): Passage => ({
  id: String(row.p_id),
  revision: { id: String(row.r_id), document_id: String(row.r_doc), source_ref: String(row.r_ref) },
  first_line: Number(row.p_first),
  last_line: Number(row.p_last),
  quote: String(row.p_quote),
});

/** A Relate error raised in the reader process, with its original name and message. */
export class RelateReaderError extends Error {
  constructor(message: string, name = "RelateReaderError") {
    super(message);
    this.name = name;
  }
}

class ReaderProcess {
  private readonly child: ChildProcessWithoutNullStreams;
  private readonly pending = new Map<number, { resolve: (rows: Row[]) => void; reject: (e: Error) => void }>();
  private nextId = 1;
  private stderr = "";
  private fatal: string | null = null;
  private readonly exited: Promise<number | null>;

  private constructor(path: string, onReady: () => void, onFail: (e: Error) => void) {
    this.child = spawn(process.execPath, [CHILD, "read", path], { stdio: ["pipe", "pipe", "pipe"] });
    this.child.stderr.on("data", (d) => (this.stderr += d));
    let ready = false;
    createInterface({ input: this.child.stdout }).on("line", (line) => {
      const msg = JSON.parse(line);
      if (msg.ready) {
        ready = true;
        onReady();
      } else if (msg.fatal) {
        this.fatal = `${msg.fatal.name}: ${msg.fatal.message}`;
      } else {
        const waiter = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) waiter?.reject(new RelateReaderError(msg.error.message, msg.error.name));
        else waiter?.resolve(msg.rows);
      }
    });
    this.exited = new Promise((resolve) => {
      this.child.on("close", (code) => {
        const why = this.describeExit(code);
        if (!ready) onFail(new RelateReaderError(`Relate reader failed to start: ${why}`));
        for (const waiter of this.pending.values()) {
          waiter.reject(new RelateReaderError(`Relate reader stopped mid-snapshot: ${why}`));
        }
        this.pending.clear();
        resolve(code);
      });
    });
    this.child.on("error", (e) => onFail(e));
  }

  private describeExit(code: number | null): string {
    const detail = this.fatal ?? this.stderr.trim();
    return detail ? `${detail} (exit ${code})` : `exited (${code})`;
  }

  static start(path: string): Promise<ReaderProcess> {
    return new Promise((resolve, reject) => {
      const proc: ReaderProcess = new ReaderProcess(path, () => resolve(proc), reject);
    });
  }

  query(cypher: string, params: Row): Promise<Row[]> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.child.stdin.write(JSON.stringify({ id, cypher, params }) + "\n");
    });
  }

  async close(): Promise<void> {
    this.child.stdin.end();
    const code = await this.exited;
    if (code !== 0) throw new RelateReaderError(`Relate reader ${this.describeExit(code)}`);
  }
}

class RelateReader implements ImpactReader {
  private readonly proc: ReaderProcess;
  constructor(proc: ReaderProcess) {
    this.proc = proc;
  }

  async correction(correctionId: string): Promise<Correction | null> {
    const rows = await this.proc.query(CORRECTION, { id: correctionId });
    if (rows.length === 0) return null;
    if (rows.length > 1) {
      throw new InconsistentStore(`correction ${JSON.stringify(correctionId)} matched ${rows.length} notices`);
    }
    const row = rows[0]!;
    if (row.p_id == null || row.r_id == null) {
      throw new InconsistentStore(
        `correction ${JSON.stringify(correctionId)} has no DOCUMENTED_BY passage in a revision`,
      );
    }
    return { id: String(row.id), summary: String(row.summary), notice: passage(row) };
  }

  async withdrawnClaims(correctionId: string): Promise<Claim[]> {
    const rows = await this.proc.query(WITHDRAWN, { id: correctionId });
    return rows.map((r) => ({ id: String(r.id), statement: String(r.statement) }));
  }

  async currentReliances(claimIds: readonly string[]): Promise<Reliance[]> {
    const rows = await this.proc.query(CURRENT_RELIANCES, { ids: [...claimIds] });
    return rows.map((r) => ({
      booking: { id: String(r.b_id), title: String(r.b_title) },
      decision: { id: String(r.d_id), outcome: String(r.d_outcome) },
      claim_id: String(r.k_id),
    }));
  }

  async citations(claimIds: readonly string[]): Promise<Citation[]> {
    const rows = await this.proc.query(CITATIONS, { ids: [...claimIds] });
    return rows.map((r) => ({ claim_id: String(r.k_id), passage: passage(r) }));
  }
}

export class RelateImpactStore implements ImpactStore {
  readonly path: string;
  constructor(path: string) {
    this.path = path;
  }

  async readSnapshot<T>(fn: (reader: ImpactReader) => Promise<T>): Promise<T> {
    const proc = await ReaderProcess.start(this.path);
    let result: T;
    try {
      result = await fn(new RelateReader(proc));
    } catch (e) {
      await proc.close().catch(() => {});
      throw e;
    }
    await proc.close();
    return result;
  }
}

/** Create a new .rl file holding `graph` (in a child process). Refuses to overwrite. */
export function writeGraph(graph: Graph, path: string): void {
  validateGraph(graph);
  const run = spawnSync(process.execPath, [CHILD, "write", path], {
    input: JSON.stringify(graph),
    encoding: "utf8",
  });
  if (run.status !== 0) {
    const fatal = run.stdout.split("\n").find((l) => l.includes('"fatal"'));
    const detail = fatal ? JSON.parse(fatal).fatal.message : run.stderr.trim() || run.error?.message;
    throw new RelateReaderError(`Relate write failed (exit ${run.status}): ${detail}`);
  }
}
