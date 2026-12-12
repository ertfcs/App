import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { beaches as baseBeaches, type Beach, type BeachLang } from "./beaches";
import { beachTextI18n } from "./beach_i18n";
import { mediaUri } from "./api";
import type { Poi } from "./queries";

// Beaches = built-in list + changes saved from the admin (overrides). Italian texts are editable;
// translations (beachText) are used only while the Italian text is unchanged.
export type MergedBeach = Beach & {
  image?: string;
  hidden?: boolean;
  custom?: boolean;
  /** Id of the attraction (reserve, island) this beach is part of; set from the admin. */
  zone?: string;
};
export type BeachOverride = Partial<Omit<MergedBeach, "it" | "en">> & {
  id: string;
  custom?: boolean; // beach added from the admin (not in the built-in list)
  type?: string;
  access?: string;
  desc?: string;
  crowd?: string;
  food?: string;
  seabed?: string;
  parking_info?: string;
  tips?: string;
};

const TEXT_FIELDS = ["type", "access", "desc", "crowd", "food", "seabed", "parking_info", "tips"] as const;

async function fetchOverrides(): Promise<BeachOverride[]> {
  try {
    return (await api.get<BeachOverride[]>("/beaches/overrides")).data ?? [];
  } catch {
    return [];
  }
}

/** A beach added from the admin: Italian texts only (other languages show them as written). */
function customBeach(o: BeachOverride): MergedBeach {
  const it = Object.fromEntries(TEXT_FIELDS.map((f) => [f, (o[f] as string | undefined) ?? ""])) as BeachLang;
  return {
    id: o.id, name: o.name ?? o.id, location: o.location ?? "", prov: (o.prov as Beach["prov"]) ?? "PA",
    lat: Number(o.lat ?? 0), lng: Number(o.lng ?? 0), time: o.time ?? "", dist: o.dist ?? "",
    kids: !!o.kids, lidi: !!o.lidi, snorkel: !!o.snorkel, park: !!o.park, parking_type: o.parking_type ?? "free",
    wind_bad: o.wind_bad ?? [], wind_good: o.wind_good ?? [], it, en: it, image: o.image ?? undefined, hidden: !!o.hidden, custom: true,
    zone: o.zone || undefined,
  };
}

export function mergeBeaches(overrides: BeachOverride[], includeHidden = false): MergedBeach[] {
  const byId = new Map(overrides.map((o) => [o.id, o]));
  const added = overrides.filter((o) => o.custom && !baseById.has(o.id)).map(customBeach);
  return [...baseBeaches
    .map((b): MergedBeach => {
      const o = byId.get(b.id);
      if (!o) return b;
      const it = { ...b.it };
      const top: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(o)) {
        if (v === null || v === undefined || k === "id" || k === "updated_at") continue;
        if ((TEXT_FIELDS as readonly string[]).includes(k)) (it as Record<string, unknown>)[k] = v;
        else top[k] = v;
      }
      return { ...b, ...top, it } as MergedBeach;
    }), ...added]
    .filter((b) => includeHidden || !b.hidden);
}

export function useBeaches(includeHidden = false) {
  return useQuery({ queryKey: ["beaches"], queryFn: fetchOverrides, select: (o) => mergeBeaches(o, includeHidden) });
}

const baseById = new Map(baseBeaches.map((b) => [b.id, b]));

/** Beach texts in the guest's language. A text changed in the admin (Italian only) is shown as written. */
export function beachText(beach: Beach, lang?: string): BeachLang {
  const code = (lang ?? "it").slice(0, 2);
  if (code === "it") return beach.it;
  const base = baseById.get(beach.id);
  if (!base) return beach.it; // added from the admin: Italian only
  const out = { ...beach.it };
  for (const f of TEXT_FIELDS) {
    const it = beach.it[f];
    if (!base || it !== base.it[f]) continue;
    out[f] = code === "en" ? base.en[f] : beachTextI18n[it]?.[code] ?? base.en[f];
  }
  return out;
}

export type BeachLink = {
  /** Attraction that is also this beach ("both"): shown as "Discover the place". */
  place?: Poi;
  /** Attraction used to add the beach to the itinerary (any linked one). */
  itinPoi?: Poi;
  /** Photo of a linked attraction, used when the beach has no photo of its own. */
  photo?: { uri: string; credit?: string };
};

/** Links between beaches and attractions, by beach id. */
export function useBeachLinks(pois: Poi[] | undefined): Map<string, BeachLink> {
  return useMemo(() => {
    const out = new Map<string, BeachLink>();
    for (const p of pois ?? []) {
      if (!p.beach_id || (p.beach_role !== "both" && p.beach_role !== "beach")) continue;
      const l = out.get(p.beach_id) ?? {};
      if (p.beach_role === "both" && !l.place) l.place = p;
      if (!l.itinPoi || p.beach_role === "both") l.itinPoi = l.place ?? p;
      if (p.image_url && (!l.photo || p.beach_role === "both")) l.photo = { uri: mediaUri(p.image_url), credit: p.image_credit };
      out.set(p.beach_id, l);
    }
    return out;
  }, [pois]);
}
