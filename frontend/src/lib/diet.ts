// Dishes that are free of gluten / lactose in their traditional recipe (no wheat, bread, pasta or breadcrumbs;
// no milk, butter, cheese, ricotta or brioche). Doubtful dishes are left out on purpose. Shown with a note that
// every place cooks differently and guests with an intolerance must always ask.
export const GLUTEN_FREE = new Set([
  "stigghiola", "babbaluci", "quarume", "caponata-palermitana", "purpu-vugghiutu", "frutta-martorana",
  "manna-madonie", "caciocavallo-palermitano", "fagiolo-badda", "ghiotta", "gambero-rosso", "aglio-rosso-nubia",
  "olive-nocellara", "vastedda-belice", "capperi-pantelleria", "insalata-pantesca", "pesto-pantesco", "vino-passito",
  "tonno-rosso", "bottarga-tonno", "bresaola-tonno", "vino-marsala",
]);
export const LACTOSE_FREE = new Set([
  "panelle", "stigghiola", "frittola", "pasta-sarde", "frutta-martorana", "babbaluci", "quarume", "caponata-palermitana",
  "purpu-vugghiutu", "spaghetti-ricci", "ossa-di-morto", "broccoli-arriminati", "pane-monreale", "manna-madonie",
  "fagiolo-badda", "cous-cous-trapanese", "cabucio", "ghiotta", "mustaccioli", "gambero-rosso", "aglio-rosso-nubia",
  "pane-nero-castelvetrano", "olive-nocellara", "capperi-pantelleria", "insalata-pantesca", "pesto-pantesco",
  "vino-passito", "tonno-rosso", "bottarga-tonno", "lattume", "bresaola-tonno", "vino-marsala",
]);
export type Diet = "all" | "gf" | "lf";
export function matchesDiet(id: string, diet: Diet) {
  return diet === "all" || (diet === "gf" ? GLUTEN_FREE : LACTOSE_FREE).has(id);
}
