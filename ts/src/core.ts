// The amendtrail core, TypeScript port: one operation, no database imports.
//
// traceCorrection(store, correctionId) returns the bookings whose CURRENT
// decision RELIED_ON a claim the correction WITHDRAWS, with quoted passages.
// Field names match the Python NamedTuples and the shared JSON fixtures.

export interface Booking { readonly id: string; readonly title: string }
export interface Decision { readonly id: string; readonly outcome: string }
export interface Claim { readonly id: string; readonly statement: string }
export interface Revision {
  readonly id: string;
  readonly document_id: string;
  readonly source_ref: string;
}
/** A quoted span of one revision; lines are 1-based and inclusive. */
export interface Passage {
  readonly id: string;
  readonly revision: Revision;
  readonly first_line: number;
  readonly last_line: number;
  readonly quote: string;
}
export interface Correction {
  readonly id: string;
  readonly summary: string;
  readonly notice: Passage;
}
export interface Reliance {
  readonly booking: Booking;
  readonly decision: Decision;
  readonly claim_id: string;
}
export interface Citation { readonly claim_id: string; readonly passage: Passage }
export interface Reason { readonly claim: Claim; readonly passages: readonly Passage[] }
export interface BookingReview {
  readonly booking: Booking;
  readonly decision: Decision;
  readonly reasons: readonly Reason[];
}
export interface ImpactReport {
  readonly correction: Correction;
  readonly reviews: readonly BookingReview[];
}

/** Reads that must all see one consistent snapshot of the store. */
export interface ImpactReader {
  correction(correctionId: string): Promise<Correction | null>;
  withdrawnClaims(correctionId: string): Promise<readonly Claim[]>;
  currentReliances(claimIds: readonly string[]): Promise<readonly Reliance[]>;
  citations(claimIds: readonly string[]): Promise<readonly Citation[]>;
}

/**
 * The port. `readSnapshot` is the TypeScript form of Python's async context
 * manager: the store opens a snapshot, runs `fn` inside it and always closes it.
 */
export interface ImpactStore {
  readSnapshot<T>(fn: (reader: ImpactReader) => Promise<T>): Promise<T>;
}

export class UnknownCorrection extends Error {
  readonly correctionId: string;
  constructor(correctionId: string) {
    super(`unknown correction: ${JSON.stringify(correctionId)}`);
    this.name = "UnknownCorrection";
    this.correctionId = correctionId;
  }
}

export class InconsistentStore extends Error {
  constructor(message: string) {
    super(message);
    this.name = "InconsistentStore";
  }
}

export const byId = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

function unique<T>(items: Iterable<T>, key: (item: T) => string): Map<string, T> {
  const seen = new Map<string, T>();
  for (const item of items) {
    const k = key(item);
    if (!seen.has(k)) seen.set(k, item);
  }
  return seen;
}

export async function traceCorrection(
  store: ImpactStore,
  correctionId: string,
): Promise<ImpactReport> {
  const { correction, claims, reliances, citations } = await store.readSnapshot(async (reader) => {
    const correction = await reader.correction(correctionId);
    if (correction === null) throw new UnknownCorrection(correctionId);
    const claims = unique(await reader.withdrawnClaims(correctionId), (c) => c.id);
    const claimIds = [...claims.keys()].sort(byId);
    const reliances = unique(
      (await reader.currentReliances(claimIds)).filter((r) => claims.has(r.claim_id)),
      (r) => JSON.stringify([r.booking.id, r.decision.id, r.claim_id]),
    );
    const reliedIds = [...new Set([...reliances.values()].map((r) => r.claim_id))].sort(byId);
    const citations = unique(
      (await reader.citations(reliedIds)).filter((c) => claims.has(c.claim_id)),
      (c) => JSON.stringify([c.claim_id, c.passage.id]),
    );
    return { correction, claims, reliances, citations };
  });

  const passagesByClaim = new Map<string, Passage[]>();
  for (const c of citations.values()) {
    const list = passagesByClaim.get(c.claim_id) ?? [];
    list.push(c.passage);
    passagesByClaim.set(c.claim_id, list);
  }
  const byBooking = new Map<string, Reliance[]>();
  for (const r of reliances.values()) {
    const list = byBooking.get(r.booking.id) ?? [];
    list.push(r);
    byBooking.set(r.booking.id, list);
  }

  const reviews: BookingReview[] = [];
  for (const bookingId of [...byBooking.keys()].sort(byId)) {
    const group = byBooking.get(bookingId)!;
    const decisions = [...new Set(group.map((r) => r.decision.id))].sort(byId);
    if (decisions.length !== 1) {
      throw new InconsistentStore(
        `booking ${JSON.stringify(bookingId)} has more than one current decision: ${JSON.stringify(decisions)}`,
      );
    }
    const claimIds = [...new Set(group.map((r) => r.claim_id))].sort(byId);
    const reasons = claimIds.map((claimId) => ({
      claim: claims.get(claimId)!,
      passages: [...(passagesByClaim.get(claimId) ?? [])].sort((a, b) => byId(a.id, b.id)),
    }));
    reviews.push({ booking: group[0]!.booking, decision: group[0]!.decision, reasons });
  }
  return { correction, reviews };
}
