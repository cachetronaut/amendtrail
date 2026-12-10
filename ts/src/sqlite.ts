// SQLite adapter (node:sqlite): six entity tables and three join tables.
// A snapshot is one connection and one read transaction.
import { existsSync, statSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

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

// Same schema as src/amendtrail/sqlite_store.py.
export const SCHEMA = `
CREATE TABLE revisions (
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL, source_ref TEXT NOT NULL);
CREATE TABLE passages (
  id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES revisions(id),
  first_line INTEGER NOT NULL, last_line INTEGER NOT NULL, quote TEXT NOT NULL);
CREATE TABLE claims (id TEXT PRIMARY KEY, statement TEXT NOT NULL);
CREATE TABLE corrections (
  id TEXT PRIMARY KEY, summary TEXT NOT NULL,
  notice_passage_id TEXT NOT NULL REFERENCES passages(id));
CREATE TABLE decisions (
  id TEXT PRIMARY KEY, outcome TEXT NOT NULL, booking_id TEXT);
CREATE TABLE bookings (
  id TEXT PRIMARY KEY, title TEXT NOT NULL,
  current_decision_id TEXT REFERENCES decisions(id));
CREATE TABLE withdrawals (correction_id TEXT NOT NULL, claim_id TEXT NOT NULL);
CREATE TABLE reliances (decision_id TEXT NOT NULL, claim_id TEXT NOT NULL);
CREATE TABLE citations (claim_id TEXT NOT NULL, passage_id TEXT NOT NULL);
`;

const PASSAGE_COLS =
  "p.id AS p_id, p.first_line AS p_first, p.last_line AS p_last, p.quote AS p_quote, " +
  "r.id AS r_id, r.document_id AS r_doc, r.source_ref AS r_ref";

type SqlRow = Record<string, unknown>;

const passage = (row: SqlRow): Passage => ({
  id: String(row.p_id),
  revision: { id: String(row.r_id), document_id: String(row.r_doc), source_ref: String(row.r_ref) },
  first_line: Number(row.p_first),
  last_line: Number(row.p_last),
  quote: String(row.p_quote),
});

const marks = (n: number) => Array.from({ length: n }, () => "?").join(",");

class SqliteReader implements ImpactReader {
  private readonly db: DatabaseSync;
  constructor(db: DatabaseSync) {
    this.db = db;
  }

  private rows(sql: string, params: readonly string[]): SqlRow[] {
    return this.db.prepare(sql).all(...params) as SqlRow[];
  }

  async correction(correctionId: string): Promise<Correction | null> {
    const [row] = this.rows(
      `SELECT c.id AS id, c.summary AS summary, ${PASSAGE_COLS} FROM corrections c
       LEFT JOIN passages p ON p.id = c.notice_passage_id
       LEFT JOIN revisions r ON r.id = p.revision_id WHERE c.id = ?`,
      [correctionId],
    );
    if (row === undefined) return null;
    if (row.p_id == null || row.r_id == null) {
      throw new InconsistentStore(`correction ${JSON.stringify(correctionId)} has no notice passage`);
    }
    return { id: String(row.id), summary: String(row.summary), notice: passage(row) };
  }

  async withdrawnClaims(correctionId: string): Promise<Claim[]> {
    return this.rows(
      `SELECT k.id AS id, k.statement AS statement FROM withdrawals w
       JOIN claims k ON k.id = w.claim_id WHERE w.correction_id = ?`,
      [correctionId],
    ).map((r) => ({ id: String(r.id), statement: String(r.statement) }));
  }

  async currentReliances(claimIds: readonly string[]): Promise<Reliance[]> {
    if (claimIds.length === 0) return [];
    return this.rows(
      `SELECT b.id AS b_id, b.title AS b_title, d.id AS d_id, d.outcome AS d_outcome,
              rl.claim_id AS k_id
       FROM bookings b JOIN decisions d ON d.id = b.current_decision_id
       JOIN reliances rl ON rl.decision_id = d.id
       WHERE rl.claim_id IN (${marks(claimIds.length)})`,
      claimIds,
    ).map((r) => ({
      booking: { id: String(r.b_id), title: String(r.b_title) },
      decision: { id: String(r.d_id), outcome: String(r.d_outcome) },
      claim_id: String(r.k_id),
    }));
  }

  async citations(claimIds: readonly string[]): Promise<Citation[]> {
    if (claimIds.length === 0) return [];
    return this.rows(
      `SELECT ct.claim_id AS k_id, ${PASSAGE_COLS} FROM citations ct
       JOIN passages p ON p.id = ct.passage_id JOIN revisions r ON r.id = p.revision_id
       WHERE ct.claim_id IN (${marks(claimIds.length)})`,
      claimIds,
    ).map((r) => ({ claim_id: String(r.k_id), passage: passage(r) }));
  }
}

export class SqliteImpactStore implements ImpactStore {
  readonly path: string;
  constructor(path: string) {
    this.path = path;
  }

  async readSnapshot<T>(fn: (reader: ImpactReader) => Promise<T>): Promise<T> {
    if (!existsSync(this.path) || !statSync(this.path).isFile()) {
      throw new Error(`SQLite store not found: ${this.path}`);
    }
    const db = new DatabaseSync(this.path);
    try {
      db.exec("BEGIN");
      // Start the read transaction now so every read sees this one state.
      db.prepare("SELECT count(*) FROM corrections").get();
      try {
        return await fn(new SqliteReader(db));
      } finally {
        db.exec("ROLLBACK");
      }
    } finally {
      db.close();
    }
  }
}

/** Create a new SQLite file (WAL mode) holding `graph`. Refuses to overwrite. */
export function writeGraph(graph: Graph, path: string): void {
  validateGraph(graph);
  if (existsSync(path)) throw new Error(`refusing to overwrite ${path}`);
  const db = new DatabaseSync(path);
  try {
    db.exec("PRAGMA journal_mode=WAL");
    db.exec(SCHEMA);
    db.exec("BEGIN");
    const insert = (table: string, rows: (string | number | null)[][]) => {
      if (rows.length === 0) return;
      const stmt = db.prepare(`INSERT INTO ${table} VALUES (${marks(rows[0]!.length)})`);
      for (const row of rows) stmt.run(...row);
    };
    const s = (v: unknown) => (v == null ? null : String(v));
    insert("revisions", graph.revisions.map((r) => [s(r.id), s(r.document_id), s(r.source_ref)]));
    insert(
      "passages",
      graph.passages.map((p) => [s(p.id), s(p.revision), Number(p.first_line), Number(p.last_line), s(p.quote)]),
    );
    insert("claims", graph.claims.map((k) => [s(k.id), s(k.statement)]));
    insert("corrections", graph.corrections.map((c) => [s(c.id), s(c.summary), s(c.notice)]));
    insert("decisions", graph.decisions.map((d) => [s(d.id), s(d.outcome), s(d.booking)]));
    insert("bookings", graph.bookings.map((b) => [s(b.id), s(b.title), s(b.current_decision)]));
    insert("withdrawals", graph.withdrawals.map((w) => [s(w.correction), s(w.claim)]));
    insert("reliances", graph.reliances.map((r) => [s(r.decision), s(r.claim)]));
    insert("citations", graph.citations.map((c) => [s(c.claim), s(c.passage)]));
    db.exec("COMMIT");
  } finally {
    db.close();
  }
}
