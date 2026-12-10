// Canonical JSON for reports: the same bytes as Python's report_to_json.
import type { ImpactReport, Passage } from "./core.ts";

const passage = (p: Passage) => ({
  id: p.id,
  revision: {
    id: p.revision.id,
    document_id: p.revision.document_id,
    source_ref: p.revision.source_ref,
  },
  first_line: p.first_line,
  last_line: p.last_line,
  quote: p.quote,
});

export function reportToObject(report: ImpactReport) {
  const c = report.correction;
  return {
    correction: { id: c.id, summary: c.summary, notice: passage(c.notice) },
    reviews: report.reviews.map((r) => ({
      booking: { id: r.booking.id, title: r.booking.title },
      decision: { id: r.decision.id, outcome: r.decision.outcome },
      reasons: r.reasons.map((reason) => ({
        claim: { id: reason.claim.id, statement: reason.claim.statement },
        passages: reason.passages.map(passage),
      })),
    })),
  };
}

/** Two-space indented, fixed key order, trailing newline. */
export function reportToJson(report: ImpactReport): string {
  return JSON.stringify(reportToObject(report), null, 2) + "\n";
}
