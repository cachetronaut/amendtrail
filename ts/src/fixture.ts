// The shared graph fixture format (JSON). Not part of the core: it only reads files.
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export const REPO_ROOT = fileURLToPath(new URL("../../", import.meta.url));
export const FIXTURES = `${REPO_ROOT}fixtures/`;

type Row = Record<string, string | number | null | undefined>;
export interface Graph {
  revisions: Row[];
  passages: Row[];
  claims: Row[];
  corrections: Row[];
  decisions: Row[];
  bookings: Row[];
  withdrawals: Row[];
  reliances: Row[];
  citations: Row[];
}
export const SECTIONS = [
  "revisions",
  "passages",
  "claims",
  "corrections",
  "decisions",
  "bookings",
  "withdrawals",
  "reliances",
  "citations",
] as const;

export interface Case {
  description: string;
  graph: Graph;
  correction_id: string;
  expect: "report" | "unknown_correction";
}

function normalize(data: Record<string, unknown>, where: string): Graph {
  const unknown = Object.keys(data).filter((k) => !(SECTIONS as readonly string[]).includes(k));
  if (unknown.length) throw new Error(`${where}: unknown fixture sections ${unknown.sort()}`);
  const graph = {} as Graph;
  for (const s of SECTIONS) graph[s] = ((data[s] as Row[] | undefined) ?? []).slice();
  return graph;
}

export function loadGraph(path: string): Graph {
  return normalize(JSON.parse(readFileSync(path, "utf8")), path);
}

export function loadCase(name: string): Case {
  const raw = JSON.parse(readFileSync(`${FIXTURES}cases/${name}.json`, "utf8"));
  raw.graph =
    typeof raw.graph === "string"
      ? loadGraph(`${FIXTURES}${raw.graph}`)
      : normalize(raw.graph, name);
  return raw as Case;
}

export function caseNames(): string[] {
  return readdirSync(`${FIXTURES}cases`)
    .filter((f) => f.endsWith(".json"))
    .map((f) => f.slice(0, -".json".length))
    .sort();
}

export class InvalidGraph extends Error {
  constructor(message: string) {
    super(message);
    this.name = "InvalidGraph";
  }
}

// [section, field, section the id must exist in, required]
const REFERENCES: [keyof Graph, string, keyof Graph, boolean][] = [
  ["passages", "revision", "revisions", true],
  ["corrections", "notice", "passages", true],
  ["decisions", "booking", "bookings", false],
  ["bookings", "current_decision", "decisions", false],
  ["withdrawals", "correction", "corrections", true],
  ["withdrawals", "claim", "claims", true],
  ["reliances", "decision", "decisions", true],
  ["reliances", "claim", "claims", true],
  ["citations", "claim", "claims", true],
  ["citations", "passage", "passages", true],
];

/** Same checks as Python's validate_graph; loaders call it before writing. */
export function validateGraph(graph: Graph): void {
  const problems: string[] = [];
  const ids = new Map<string, Set<string>>();
  for (const s of ["revisions", "passages", "claims", "corrections", "decisions", "bookings"] as const) {
    const seen = new Set<string>();
    for (const row of graph[s]) {
      if (seen.has(String(row.id))) problems.push(`${s}: duplicate id '${row.id}'`);
      seen.add(String(row.id));
    }
    ids.set(s, seen);
  }
  for (const [section, field, target, required] of REFERENCES) {
    for (const row of graph[section]) {
      const value = row[field];
      if (value === undefined || value === null) {
        if (required) problems.push(`${section}: ${JSON.stringify(row)} is missing '${field}'`);
      } else if (!ids.get(target)!.has(String(value))) {
        problems.push(`${section}: ${field} '${value}' is not in ${target}`);
      }
    }
  }
  const owner = new Map(graph.decisions.map((d) => [String(d.id), d.booking ?? null]));
  for (const b of graph.bookings) {
    const current = b.current_decision;
    if (current != null) {
      const o = owner.get(String(current));
      if (o != null && o !== b.id) {
        problems.push(`bookings: '${b.id}' has current decision '${current}' of booking '${o}'`);
      }
    }
  }
  for (const p of graph.passages) {
    if (!(1 <= Number(p.first_line) && Number(p.first_line) <= Number(p.last_line))) {
      problems.push(`passages: '${p.id}' lines must satisfy 1 <= first_line <= last_line`);
    }
  }
  if (problems.length) throw new InvalidGraph(`invalid graph:\n  ${problems.join("\n  ")}`);
}
