// Child process that owns one Relate handle for one snapshot (or one load).
//
// Why a process: @relate/relate 1.2.0 exposes no Database.close(), so an
// in-process handle would keep the .rl file locked until the parent exits.
// Process exit is the one reliable release, so each snapshot gets its own.
//
//   node relate-child.ts read  <file.rl>   stdin/stdout: one JSON request/response per line
//   node relate-child.ts write <file.rl>   stdin: graph JSON; creates the file
//
// Every failure is reported as a JSON line {"fatal": {name, message}} before exit 1.
import { existsSync, readFileSync, statSync } from "node:fs";
import { createInterface } from "node:readline";

import relate from "@relate/relate";

type Json = null | boolean | number | string | Json[] | { [k: string]: Json };

const send = (msg: unknown) => process.stdout.write(JSON.stringify(msg) + "\n");

function errorInfo(e: unknown): { name: string; message: string } {
  if (e instanceof Error) return { name: e.name, message: e.message };
  return { name: "Error", message: String(e) };
}

function plain(value: unknown): Json {
  if (typeof value === "bigint") return Number(value);
  if (Array.isArray(value)) return value.map(plain);
  if (value !== null && typeof value === "object") {
    const out: { [k: string]: Json } = {};
    for (const [k, v] of Object.entries(value)) out[k] = plain(v);
    return out;
  }
  return value as Json;
}

const NODES: [string, string, string][] = [
  ["Revision", "revisions", "{id: r.id, document_id: r.document_id, source_ref: r.source_ref}"],
  ["Passage", "passages", "{id: r.id, first_line: r.first_line, last_line: r.last_line, quote: r.quote}"],
  ["Claim", "claims", "{id: r.id, statement: r.statement}"],
  ["Correction", "corrections", "{id: r.id, summary: r.summary}"],
  ["Decision", "decisions", "{id: r.id, outcome: r.outcome}"],
  ["Booking", "bookings", "{id: r.id, title: r.title}"],
];

// [section, from label, from key, edge, to label, to key] — same as relate_store.py
const EDGES: [string, string, string, string, string, string][] = [
  ["passages", "Passage", "id", "IN_REVISION", "Revision", "revision"],
  ["corrections", "Correction", "id", "DOCUMENTED_BY", "Passage", "notice"],
  ["current", "Booking", "id", "HAS_CURRENT_DECISION", "Decision", "current_decision"],
  ["history", "Booking", "booking", "HAD_DECISION", "Decision", "id"],
  ["withdrawals", "Correction", "correction", "WITHDRAWS", "Claim", "claim"],
  ["reliances", "Decision", "decision", "RELIED_ON", "Claim", "claim"],
  ["citations", "Claim", "claim", "CITES", "Passage", "passage"],
];

type Row = Record<string, Json>;

function write(path: string): void {
  if (existsSync(path)) throw new Error(`refusing to overwrite ${path}`);
  const graph = JSON.parse(readFileSync(0, "utf8")) as Record<string, Row[]>;
  const bookings = graph.bookings ?? [];
  const rows: Record<string, Row[]> = {
    ...graph,
    current: bookings.filter((b) => b.current_decision != null),
    history: (graph.decisions ?? []).filter(
      (d) =>
        d.booking != null &&
        !bookings.some((b) => b.id === d.booking && b.current_decision === d.id),
    ),
  };
  const conn = relate.Database.open(path).connect();
  conn.begin();
  for (const [label, section, props] of NODES) {
    const data = rows[section] ?? [];
    if (data.length) conn.query(`UNWIND $rows AS r CREATE (:${label} ${props})`, { rows: data });
  }
  for (const [section, aLabel, aKey, edge, bLabel, bKey] of EDGES) {
    const data = rows[section] ?? [];
    if (data.length) {
      conn.query(
        `UNWIND $rows AS r MATCH (a:${aLabel} {id: r.${aKey}}), (b:${bLabel} {id: r.${bKey}}) ` +
          `CREATE (a)-[:${edge}]->(b)`,
        { rows: data },
      );
    }
  }
  conn.commit();
}

function read(path: string): void {
  if (!existsSync(path) || !statSync(path).isFile()) {
    throw new Error(`Relate store not found: ${path}`);
  }
  const conn = relate.Database.open(path, { readOnly: true }).connect();
  send({ ready: true });
  const lines = createInterface({ input: process.stdin });
  lines.on("line", (line) => {
    const { id, cypher, params } = JSON.parse(line) as { id: number; cypher: string; params: Row };
    try {
      send({ id, rows: plain(conn.query(cypher, params).rows) });
    } catch (e) {
      send({ id, error: errorInfo(e) });
    }
  });
  // stdin closed: the snapshot is over. Exiting releases the read lock.
  lines.on("close", () => process.exit(0));
}

const [mode, path] = process.argv.slice(2);
try {
  if (path === undefined) throw new Error("usage: relate-child.ts read|write <file.rl>");
  if (mode === "read") read(path);
  else if (mode === "write") write(path);
  else throw new Error(`unknown mode ${JSON.stringify(mode)}`);
} catch (e) {
  send({ fatal: errorInfo(e) });
  process.exit(1);
}
