// A borgo shown under its own name (Mondello, Scopello…) is also found by searching its comune.
const COMUNE: Record<string, string> = {
  mondello: "palermo",
  scopello: "castellammare del golfo",
  aspra: "bagheria",
  levanzo: "favignana",
  marettimo: "favignana",
  ficuzza: "corleone",
};

/** Town text plus the comune of each borgo in it, lowercased, for search. */
export function townHaystack(town?: string): string {
  const t = (town ?? "").toLowerCase();
  const extra = t.split("/").map((p) => COMUNE[p.trim()]).filter(Boolean);
  return [t, ...extra].join(" ");
}
