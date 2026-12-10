// The shared cases in fixtures/cases, through both TypeScript adapters,
// compared byte-for-byte with the same expected files the Python suite uses.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, test } from "node:test";

import { traceCorrection, UnknownCorrection } from "../src/core.ts";
import { caseNames, FIXTURES, loadCase, loadGraph } from "../src/fixture.ts";
import { reportToJson } from "../src/serialize.ts";
import { BACKENDS, makeStore } from "./helpers.ts";

const CASES = caseNames();

test("every case is listed", () => {
  assert.deepEqual(CASES, [
    "missing_citation",
    "no_matches",
    "old_vs_current",
    "two_claims_dedupe",
    "two_passages_order",
    "unknown_correction",
    "venue_east_withdrawn",
  ]);
});

for (const backend of BACKENDS) {
  describe(`${backend} adapter`, () => {
    for (const name of CASES) {
      test(`case ${name}`, async () => {
        const c = loadCase(name);
        const store = makeStore(backend, c.graph);
        if (c.expect === "unknown_correction") {
          await assert.rejects(traceCorrection(store, c.correction_id), (e: unknown) => {
            assert.ok(e instanceof UnknownCorrection);
            assert.equal(e.correctionId, c.correction_id);
            return true;
          });
          return;
        }
        const got = reportToJson(await traceCorrection(store, c.correction_id));
        assert.equal(got, readFileSync(`${FIXTURES}expected/${name}.json`, "utf8"));
      });
    }

    test("demo scenario flags exactly B1 and B2 with notice-v1.txt:2", async () => {
      const report = await traceCorrection(makeStore(backend, loadGraph(`${FIXTURES}venue.json`)), "C1");
      assert.deepEqual(report.reviews.map((r) => r.booking.id), ["B1", "B2"]);
      for (const review of report.reviews) {
        assert.equal(review.reasons.length, 1);
        const passages = review.reasons[0]!.passages;
        assert.equal(passages.length, 1);
        assert.deepEqual([passages[0]!.revision.source_ref, passages[0]!.first_line], ["notice-v1.txt", 2]);
      }
    });

    test("known correction with no matches returns empty reviews", async () => {
      const report = await traceCorrection(makeStore(backend, loadCase("no_matches").graph), "C-parking");
      assert.deepEqual(report.reviews, []);
      assert.equal(report.correction.id, "C-parking");
    });

    test("missing citation keeps the reason with no passages", async () => {
      const report = await traceCorrection(makeStore(backend, loadCase("missing_citation").graph), "C-nuts");
      assert.equal(report.reviews.length, 1);
      const reasons = report.reviews[0]!.reasons;
      assert.deepEqual(reasons.map((r) => [r.claim.id, r.passages.length]), [["K-nut-free", 0]]);
    });

    test("two withdrawn claims dedupe and sort", async () => {
      const report = await traceCorrection(makeStore(backend, loadCase("two_claims_dedupe").graph), "C-av");
      assert.deepEqual(report.reviews.map((r) => r.booking.id), ["B-a", "B-z"]);
      const keynote = report.reviews[1]!;
      assert.deepEqual(keynote.reasons.map((r) => r.claim.id), ["K-captions", "K-loop"]);
      assert.deepEqual(keynote.reasons.map((r) => r.passages.length), [1, 1]);
    });

    test("only the current decision counts", async () => {
      const report = await traceCorrection(makeStore(backend, loadCase("old_vs_current").graph), "C-lift");
      assert.deepEqual(report.reviews.map((r) => [r.booking.id, r.decision.id]), [["B-new", "D-new-1"]]);
    });
  });
}

for (const name of CASES.filter((n) => loadCase(n).expect === "report")) {
  test(`relate and sqlite reports are byte-identical: ${name}`, async () => {
    const c = loadCase(name);
    const [a, b] = await Promise.all(
      BACKENDS.map(async (backend) =>
        Buffer.from(reportToJson(await traceCorrection(makeStore(backend, c.graph), c.correction_id))),
      ),
    );
    assert.ok(a!.equals(b!));
  });
}
