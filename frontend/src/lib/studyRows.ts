import type { StudyItemSummary } from "../api/studies";

// One row per topic: a RAG/no-RAG pair with the lecturer-written module added to it, if any, which
// always share their file. A human-written packet loaded on its own has a row of its own.
export function rowsOf(items: StudyItemSummary[]) {
  const rows = new Map<string, StudyItemSummary[]>();
  for (const item of items) {
    const key = item.pair_id ?? item.id;
    rows.set(key, [...(rows.get(key) ?? []), item]);
  }
  return [...rows.values()];
}
