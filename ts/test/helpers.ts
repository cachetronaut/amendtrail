import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { ImpactStore } from "../src/core.ts";
import type { Graph } from "../src/fixture.ts";
import * as relate from "../src/relate.ts";
import * as sqlite from "../src/sqlite.ts";

export const BACKENDS = ["relate", "sqlite"] as const;
export type Backend = (typeof BACKENDS)[number];

export function tempDir(): string {
  return mkdtempSync(join(tmpdir(), "amendtrail-ts-"));
}

export function makeStore(backend: Backend, graph: Graph): ImpactStore {
  const dir = tempDir();
  if (backend === "relate") {
    const path = join(dir, "store.rl");
    relate.writeGraph(graph, path);
    return new relate.RelateImpactStore(path);
  }
  const path = join(dir, "store.sqlite");
  sqlite.writeGraph(graph, path);
  return new sqlite.SqliteImpactStore(path);
}
