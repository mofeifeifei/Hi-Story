import type { QueryClient } from "@tanstack/react-query";

/** Keep every view of a work coherent after a mutation, including background work. */
export async function refreshWork(client: QueryClient, workId: number | null) {
  if (!workId) return;
  await Promise.all([
    "work", "outline-state", "outline-chapter", "chapter", "library-counts",
    "library-page", "library-item", "records-page", "record-detail", "export-dir",
  ].map((name) => client.invalidateQueries({ queryKey: [name, workId] })));
  await client.invalidateQueries({ queryKey: ["works"] });
}
