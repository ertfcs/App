import type { IconName } from "@/src/components/Icon";

// Colours and icons of the house manual sections (guest page and admin).
export const SECTION_COLORS: Record<string, string> = {
  home: "#9E5D45", arrivo: "#A5662A", casa: "#C0604A", regole: "#7A5C8F", rifiuti: "#627260", dintorni: "#3F7A8C",
  servizi: "#8F7020", itinerari: "#3D6FA8", faq: "#8A6A3C", partenza: "#9A4F6A", wifi: "#9E5D45",
};
export const SECTION_ICONS: Record<string, IconName> = {
  home: "home-outline", arrivo: "key-outline", casa: "sofa-outline", regole: "clipboard-text-outline", rifiuti: "trash-can-outline",
  dintorni: "map-marker-outline", servizi: "view-grid-outline", itinerari: "map-marker-path", faq: "help-circle-outline",
  partenza: "exit-to-app", wifi: "wifi",
};
export const RULE_ICONS: Record<string, IconName> = {
  fumo: "smoking-off", luna: "weather-night", festa: "party-popper", luce: "lightbulb-outline", ospiti: "account-group-outline", regole: "clipboard-text-outline",
};
export const BIN_COLORS: Record<string, string> = { Organico: "#8A6A3C", Plastica: "#D4AD00", Carta: "#3D6FD6", Vetro: "#2E9D6A", Indifferenziato: "#777777", Pannolini: "#9B7BB8" };
export const DAY_ORDER = [1, 2, 3, 4, 5, 6, 0];

/** `hex` mixed with `base` (amount of `hex` from 0 to 1). */
export function tint(hex: string, amount: number, base = "#FAF8F5") {
  const p = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const a = p(hex), b = p(base);
  return "#" + a.map((v, i) => Math.round(v * amount + b[i] * (1 - amount)).toString(16).padStart(2, "0")).join("");
}

