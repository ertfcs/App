import React, { useMemo } from "react";
import { Linking, Pressable, Text, View } from "react-native";
import { router } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { Card } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { api } from "@/src/lib/api";
import { useBeaches, type MergedBeach } from "@/src/lib/beachData";
import { usePois, type Poi } from "@/src/lib/queries";
import { useHydrated } from "@/src/lib/layout";
import { THEMES, themeNote } from "@/src/lib/themes";

/** Beaches and places within this distance are shown as "nearby". */
export const NEAR_KM = 8;

export function kmBetween(a: { lat: number; lng: number }, b: { lat: number; lng: number }) {
  const r = (d: number) => (d * Math.PI) / 180;
  const h = Math.sin(r(b.lat - a.lat) / 2) ** 2 + Math.cos(r(a.lat)) * Math.cos(r(b.lat)) * Math.sin(r(b.lng - a.lng) / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(h));
}

function kmLabel(km: number, lang: string) {
  return km < 1 ? `${Math.max(100, Math.round(km * 10) * 100)} m` : `${km.toLocaleString(lang, { maximumFractionDigits: 1 })} km`;
}

type Row = { key: string; title: string; sub: string; note?: string; onPress: () => void; icon: "beach" | "map-marker" | "image-filter-hdr" | "pillar" | "star-circle-outline" };

function LinkRows({ title, rows, testID }: { title: string; rows: Row[]; testID: string }) {
  const s = useStyles();
  const { colors } = useTheme();
  const hydrated = useHydrated();
  if (!hydrated || !rows.length) return null;
  return (
    <Card testID={testID} style={{ gap: spacing.xs }}>
      <Text style={s.title} role="heading" aria-level={2}>{title}</Text>
      {rows.map((r) => (
        <Pressable key={r.key} testID={`${testID}-${r.key}`} onPress={r.onPress} accessibilityRole="link" style={({ pressed }) => [s.row, pressed && { opacity: 0.6 }]}>
          <Icon name={r.icon} size={18} color={colors.olive} />
          <View style={{ flex: 1 }}>
            <Text style={s.rowTitle}>{r.title}</Text>
            {r.sub ? <Text style={s.rowSub}>{r.sub}</Text> : null}
            {r.note ? <Text style={s.rowNote}>{r.note}</Text> : null}
          </View>
          <Icon name="chevron-right" size={18} color={colors.muted} />
        </Pressable>
      ))}
    </Card>
  );
}

const openBeach = (id: string) => router.push({ pathname: "/beach/[id]", params: { id } });
const openPlace = (id: string) => router.push({ pathname: "/place/[id]", params: { id } });
const shortName = (n: string) => n.replace(/\s*\(.*\)$/, "");

/** On a reserve, island or attraction page: the beaches that belong to it, then the other beaches nearby. */
export function ZoneBeaches({ poi }: { poi: Poi }) {
  const { t, i18n } = useTranslation();
  const beaches = useBeaches();
  const { inZone, near } = useMemo(() => {
    const all = (beaches.data ?? []).filter((b) => b.id !== poi.beach_id);
    const inZone = all.filter((b) => b.zone === poi.id);
    const near = all
      .filter((b) => b.zone !== poi.id && b.lat && b.lng)
      .map((b) => ({ b, km: kmBetween(poi, b) }))
      .filter((x) => x.km <= NEAR_KM)
      .sort((a, b) => a.km - b.km)
      .slice(0, 5);
    return { inZone, near };
  }, [beaches.data, poi]);
  const row = (b: MergedBeach, km?: number): Row => ({
    key: b.id,
    title: shortName(b.name),
    sub: km === undefined ? b.location : `${b.location} · ${kmLabel(km, i18n.language)}`,
    onPress: () => openBeach(b.id),
    icon: "beach",
  });
  return (
    <>
      <LinkRows testID="zone-beaches" title={t("ui.zone.beaches_here")} rows={inZone.map((b) => row(b))} />
      <LinkRows testID="near-beaches" title={t("ui.zone.beaches_near")} rows={near.map((x) => row(x.b, x.km))} />
    </>
  );
}

/** On the page of a site that belongs to a theme (archaeology, UNESCO): the other sites, nearest first, with why they belong together. */
export function ThemePlaces({ poi }: { poi: Poi }) {
  const { t, i18n } = useTranslation();
  const pois = usePois();
  const groups = useMemo(
    () =>
      THEMES.filter((th) => th.names.includes(poi.name)).map((th) => ({
        th,
        rows: (pois.data ?? [])
          .filter((p) => p.id !== poi.id && th.names.includes(p.name) && p.lat && p.lng)
          .map((p) => ({ p, km: kmBetween(poi, p) }))
          .sort((a, b) => a.km - b.km)
          .map(({ p, km }): Row => ({
            key: p.id,
            title: p.name,
            sub: `${p.town ?? ""}${p.town ? " · " : ""}${kmLabel(km, i18n.language)}`,
            note: themeNote(poi.name, p.name, i18n.language),
            onPress: () => openPlace(p.id),
            icon: th.icon,
          })),
      })),
    [pois.data, poi, i18n.language],
  );
  return (
    <>
      {groups.map(({ th, rows }) => (
        <LinkRows key={th.key} testID={`theme-${th.key}`} title={t(th.title)} rows={rows} />
      ))}
    </>
  );
}

/** On a beach page: the reserve or island it is part of, then places worth seeing nearby. */
export function BeachPlaces({ beach }: { beach: MergedBeach }) {
  const { t, i18n } = useTranslation();
  const pois = usePois();
  const { zone, near } = useMemo(() => {
    const list = pois.data ?? [];
    const zone = beach.zone ? list.find((p) => p.id === beach.zone) : undefined;
    const near = list
      .filter((p) => p.id !== zone?.id && p.beach_id !== beach.id && p.beach_role !== "beach" && p.lat && p.lng)
      .map((p) => ({ p, km: kmBetween(beach, p) }))
      .filter((x) => x.km <= NEAR_KM)
      .sort((a, b) => a.km - b.km)
      .slice(0, 4);
    return { zone, near };
  }, [pois.data, beach]);
  return (
    <>
      {zone ? (
        <LinkRows
          testID="beach-zone"
          title={t("ui.zone.part_of")}
          rows={[{ key: zone.id, title: zone.name, sub: t("ui.zone.part_of_sub"), onPress: () => openPlace(zone.id), icon: "image-filter-hdr" }]}
        />
      ) : null}
      <LinkRows
        testID="beach-near-places"
        title={t("ui.zone.see_near")}
        rows={near.map(({ p, km }) => ({ key: p.id, title: p.name, sub: `${p.town ?? ""}${p.town ? " · " : ""}${kmLabel(km, i18n.language)}`, onPress: () => openPlace(p.id), icon: "map-marker" }))}
      />
    </>
  );
}

type BathingArea = {
  code: number; name: string; comune: string; dist_m: number;
  open: boolean; stato_desc: string; quality: string;
  season_from?: string; season_to?: string; last_sample?: string | null; last_sample_over_limits?: boolean | null;
  checked_at: string;
};
type Bathing = { match: "same" | "near"; areas: BathingArea[]; source: string; source_url: string };

// Official state names (Italian, as the portal writes them) → translation key.
const STATES: Record<string, string> = {
  "Balneabile": "open",
  "Temporaneamente vietata per inquinamento": "banned_pollution",
  "Temporaneamente vietata per altri motivi": "banned_other",
  "Non adibita alla balneazione per inquinamento": "not_bathing_pollution",
};

const SMALL = new Set(["di", "del", "della", "dei", "delle", "dal", "dalla", "da", "a", "al", "alla", "e", "in"]);
const ACCENT: Record<string, string> = { a: "à", e: "è", i: "ì", o: "ò", u: "ù" };
/** Official names are in capitals ("LOCALITA' CIAMMARITA"): "Località Ciammarita". */
function titleCase(s: string) {
  return s
    .toLowerCase()
    .replace(/\s+/g, " ")
    .replace(/([aeiou])'(?=\s|$)/g, (_, v: string) => ACCENT[v])
    .replace(/(^|[\s'(\-.])(\p{L}+)/gu, (m, a: string, w: string) => (a && SMALL.has(w) ? m : a + w[0].toUpperCase() + w.slice(1)));
}
/** The name without the town when the portal repeats it ("Cala Mazzo di Sciacca Castellammare del Golfo"). */
function areaName(name: string, comune: string) {
  const n = name.trim(), c = comune.trim();
  const rest = n.slice(0, -c.length).trim();
  // keep short names whole: "LIDO TRAPPETO" stays "Lido Trappeto"
  const cut = n.toUpperCase().endsWith(" " + c.toUpperCase()) && rest.split(/\s+/).length >= 3;
  return titleCase(cut ? rest : n);
}

function fmtDate(d: string | undefined | null, lang: string) {
  if (!d) return "";
  const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(d);
  const date = m ? new Date(Number(m[3]), Number(m[2]) - 1, Number(m[1])) : new Date(d);
  if (isNaN(date.getTime())) return d;
  return date.toLocaleDateString(lang, { day: "numeric", month: "short", year: "numeric" });
}

/** Official bathing-water status (Ministry of Health) of the monitoring points linked to the beach. */
export function BathingBox({ beachId }: { beachId: string }) {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const lang = i18n.language;
  const q = useQuery({
    queryKey: ["bathing", beachId],
    queryFn: async () => (await api.get<Bathing>(`/beaches/${beachId}/bathing`)).data,
    staleTime: 30 * 60 * 1000,
    retry: 1,
  });
  const hydrated = useHydrated();
  const d = q.data;
  if (!hydrated || !d || !d.areas.length) return null;
  const checked = d.areas.map((a) => a.checked_at).sort()[0];
  const a0 = d.areas[0];
  const today = new Date().toISOString().slice(0, 10);
  const offSeason = a0.season_from && a0.season_to && (today < a0.season_from || today > a0.season_to);
  const anyBan = d.areas.some((a) => !a.open);
  return (
    <Card testID="bathing" style={{ gap: spacing.sm }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
        <Icon name="water-check-outline" size={20} color={anyBan ? colors.error : colors.success} />
        <Text style={[s.title, { flex: 1 }]} role="heading" aria-level={2}>{t("ui.bathing.title")}</Text>
      </View>
      <Text style={s.rowSub}>
        {d.match === "near" ? t("ui.bathing.near_intro") : d.areas.length > 1 ? t("ui.bathing.same_many") : t("ui.bathing.same_one")}
      </Text>
      {d.areas.map((a) => {
        const key = STATES[a.stato_desc];
        const state = key ? t(`ui.bathing.state_${key}`) : a.stato_desc;
        return (
          <View key={a.code} testID={`bathing-${a.code}`} style={[s.area, !a.open && { borderColor: colors.error }]}>
            <View style={{ flexDirection: "row", alignItems: "flex-start", gap: spacing.sm }}>
              <Text style={[s.rowTitle, { flex: 1 }]}>
                {areaName(a.name, a.comune)}
                <Text style={s.rowSub}>{`  ${titleCase(a.comune)}${a.dist_m >= 300 ? ` · ${t("ui.bathing.dist", { d: kmLabel(a.dist_m / 1000, lang) })}` : ""}`}</Text>
              </Text>
              <Text style={[s.pill, { backgroundColor: a.open ? colors.success : colors.error }]}>{a.open ? t("ui.bathing.pill_open") : t("ui.bathing.pill_banned")}</Text>
            </View>
            {!a.open ? <Text style={[s.rowSub, { color: colors.error, fontWeight: "700" }]}>{state}</Text> : null}
            <Text style={s.rowSub}>
              {t("ui.bathing.quality")}: <Text style={s.strong}>{t(`ui.bathing.q_${a.quality}`)}</Text>
              {a.last_sample ? `  ·  ${t("ui.bathing.last_sample", { d: fmtDate(a.last_sample, lang) })}` : ""}
            </Text>
          </View>
        );
      })}
      {offSeason ? (
        <Text style={s.rowSub}>{t("ui.bathing.off_season", { from: fmtDate(a0.season_from, lang), to: fmtDate(a0.season_to, lang) })}</Text>
      ) : null}
      <Pressable testID="bathing-source" accessibilityRole="link" onPress={() => Linking.openURL(d.source_url).catch(() => {})}>
        <Text style={s.source}>
          {t("ui.bathing.source", { src: d.source, d: fmtDate(checked, lang) })} <Text style={{ textDecorationLine: "underline" }}>{t("ui.bathing.open_map")}</Text>
        </Text>
      </Pressable>
    </Card>
  );
}

const useStyles = makeStyles((c) => ({
  title: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: 8, minHeight: 44 },
  rowTitle: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body, fontWeight: "600" },
  rowNote: { color: c.brandPrimary, fontSize: 13, fontFamily: fonts.body, fontWeight: "600", lineHeight: 19 },
  rowSub: { color: c.muted, fontSize: 13, fontFamily: fonts.body, fontWeight: "400", lineHeight: 19 },
  strong: { color: c.onSurface, fontWeight: "700" },
  area: { borderWidth: 1, borderColor: c.border, borderRadius: radius.md, padding: spacing.sm, gap: 4, backgroundColor: c.surface },
  pill: { overflow: "hidden", color: "#FFFFFF", fontSize: 12, fontWeight: "700", fontFamily: fonts.body, paddingHorizontal: 8, paddingVertical: 3, borderRadius: radius.pill },
  source: { color: c.muted, fontSize: 12, fontFamily: fonts.body, lineHeight: 18 },
}));
