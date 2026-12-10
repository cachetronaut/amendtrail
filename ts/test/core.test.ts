// Core behaviour against an in-memory store (no database at all).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  type Citation,
  type Claim,
  type Correction,
  type ImpactReader,
  type ImpactStore,
  InconsistentStore,
  type Reliance,
  traceCorrection,
  UnknownCorrection,
} from "../src/core.ts";

const NOTICE = {
  id: "P-n",
  revision: { id: "r2", document_id: "doc", source_ref: "doc-v2.txt" },
  first_line: 1,
  last_line: 1,
  quote: "withdrawn",
};
const CORRECTION: Correction = { id: "C", summary: "summary", notice: NOTICE };
const K: Claim = { id: "K", statement: "claim" };
const READS = ["correction", "withdrawnClaims", "currentReliances", "citations"] as const;

class FakeStore implements ImpactStore {
  log: string[] = [];
  private readonly reliances: Reliance[];
  private readonly cites: Citation[];
  private readonly failOn: string | undefined;
  private readonly claims: Claim[];
  constructor(
    opts: { claims?: Claim[]; reliances?: Reliance[]; citations?: Citation[]; failOn?: string } = {},
  ) {
    this.claims = opts.claims ?? [K];
    this.reliances = opts.reliances ?? [];
    this.cites = opts.citations ?? [];
    this.failOn = opts.failOn;
  }
  private read(name: string) {
    this.log.push(name);
    if (this.failOn === name) throw new Error(`disk on fire during ${name}`);
  }
  async readSnapshot<T>(fn: (reader: ImpactReader) => Promise<T>): Promise<T> {
    this.log.push("open");
    const reader: ImpactReader = {
      correction: async (id) => (this.read("correction"), id === "C" ? CORRECTION : null),
      withdrawnClaims: async () => (this.read("withdrawnClaims"), this.claims),
      currentReliances: async () => (this.read("currentReliances"), this.reliances),
      citations: async () => (this.read("citations"), this.cites),
    };
    try {
      return await fn(reader);
    } finally {
      this.log.push("close");
    }
  }
}

const rel = (booking: string, decision: string, claim = "K"): Reliance => ({
  booking: { id: booking, title: booking },
  decision: { id: decision, outcome: decision },
  claim_id: claim,
});

test("all four reads happen inside one snapshot", async () => {
  const store = new FakeStore({ reliances: [rel("B", "D")] });
  await traceCorrection(store, "C");
  assert.deepEqual(store.log, ["open", ...READS, "close"]);
});

test("unknown correction raises and closes the snapshot", async () => {
  const store = new FakeStore();
  await assert.rejects(traceCorrection(store, "nope"), UnknownCorrection);
  assert.deepEqual(store.log, ["open", "correction", "close"]);
});

for (const read of READS) {
  test(`storage error in ${read} raises, never returns empty`, async () => {
    const store = new FakeStore({ failOn: read });
    await assert.rejects(traceCorrection(store, "C"), /disk on fire/);
    assert.equal(store.log.at(-1), "close");
  });
}

test("two current decisions for one booking is an error", async () => {
  const store = new FakeStore({ reliances: [rel("B", "D1"), rel("B", "D2")] });
  await assert.rejects(traceCorrection(store, "C"), InconsistentStore);
});

test("rows for claims that were not withdrawn are ignored", async () => {
  const store = new FakeStore({
    reliances: [rel("B", "D"), rel("X", "DX", "OTHER")],
    citations: [{ claim_id: "OTHER", passage: { ...NOTICE, id: "P9" } }],
  });
  const report = await traceCorrection(store, "C");
  assert.deepEqual(report.reviews.map((r) => r.booking.id), ["B"]);
  assert.deepEqual(report.reviews[0]!.reasons[0]!.passages, []);
});

test("repeated withdrawal, reliance and citation rows collapse by id", async () => {
  const K2: Claim = { id: "K2", statement: "second" };
  const p = (id: string) => ({ ...NOTICE, id });
  const store = new FakeStore({
    claims: [K2, K, K2, K],
    reliances: [rel("B", "D", "K2"), rel("B", "D", "K"), rel("B", "D", "K2"), rel("A", "DA", "K")],
    citations: [
      { claim_id: "K", passage: p("P2") },
      { claim_id: "K", passage: p("P1") },
      { claim_id: "K", passage: p("P2") },
      { claim_id: "K2", passage: p("P3") },
      { claim_id: "K2", passage: p("P3") },
    ],
  });
  const report = await traceCorrection(store, "C");
  assert.deepEqual(
    report.reviews.map((r) => [
      r.booking.id,
      r.decision.id,
      r.reasons.map((x) => [x.claim.id, x.passages.map((q) => q.id)]),
    ]),
    [
      ["A", "DA", [["K", ["P1", "P2"]]]],
      ["B", "D", [["K", ["P1", "P2"]], ["K2", ["P3"]]]],
    ],
  );
});

test("the core imports no database module", () => {
  const source = readFileSync(new URL("../src/core.ts", import.meta.url), "utf8");
  assert.deepEqual(source.match(/^\s*import\b.*$/gm) ?? [], []);
});
