import React, { useEffect, useState } from "react";
import { View, Text, ScrollView, Pressable, RefreshControl } from "react-native";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Loading, ChipRow, SectionTitle } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";

type Stop = { id: string; name: string; at?: { d: number; s: "m" | "p" | "s" } | null };
type Itin = { id: string; name: string; days: number; mode: "car" | "foot"; stops: Stop[] };
type Guest = { name: string; from: string; to: string; kind: string; delete_after: string; pdf: number; dir: number; itineraries: Itin[] };
type Rank = { id: string; name: string; n: number };
type Data = { keep_days: number; usage: { itineraries: number; pdf: number; dir: number }; ranking_all: Rank[]; ranking_30: Rank[]; guests: Guest[] };

const SLOT = { m: "Mattina", p: "Pomeriggio", s: "Sera" } as const;
const day = (iso?: string) => {
  if (!iso) return "—";
  const d = new Date(iso.length === 10 ? `${iso}T12:00:00` : iso);
  return d.toLocaleDateString("it-IT", { day: "numeric", month: "short", timeZone: "Europe/Rome" });
};

/** What guests put in their itineraries: anonymous place ranking, and each stay's itineraries (deleted 5 days after). */
export default function AdminGuestItineraries() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const qc = useQueryClient();
  const [range, setRange] = useState("all");
  const [open, setOpen] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const q = useQuery({
    queryKey: ["admin-guest-itineraries"],
    enabled: !!token,
    queryFn: async () => (await api.get<Data>("/admin/guest-itineraries")).data,
  });

  if (loading || !token) return <Loading />;
  const d = q.data;
  const rank = (range === "all" ? d?.ranking_all : d?.ranking_30) ?? [];
  const max = Math.max(1, ...rank.map((r) => r.n));
  const withItin = (d?.guests ?? []).filter((g) => g.itineraries.some((i) => i.stops.length)).length;

  return (
    <View style={s.screen}>
      <Header title="Itinerari degli ospiti" kicker="Admin" showBack showLang={false} />
      <ScrollView
        contentContainerStyle={{ padding: spacing.md, gap: spacing.md, paddingBottom: spacing.xxl }}
        refreshControl={<RefreshControl refreshing={false} onRefresh={() => qc.invalidateQueries({ queryKey: ["admin-guest-itineraries"] })} tintColor={colors.brandPrimary} />}
      >
        {q.isLoading || !d ? (
          <Loading />
        ) : (
          <>
            <View style={s.figs}>
              <Fig v={`${withItin}`} l="ospiti con itinerari (ultimi soggiorni)" />
              <Fig v={`${d.usage.itineraries}`} l="itinerari creati in tutto" />
              <Fig v={`${d.usage.pdf}`} l="PDF scaricati in tutto" />
              <Fig v={`${d.usage.dir}`} l="indicazioni aperte in tutto" />
            </View>

            <Card style={{ gap: spacing.sm }} testID="gi-rank">
              <SectionTitle title="Luoghi più scelti" />
              <Text style={s.hint}>Quante volte ogni luogo è finito in un itinerario (una volta per ospite). Sono conteggi senza nomi: restano anche dopo la cancellazione degli itinerari.</Text>
              <ChipRow items={[{ key: "all", label: "Sempre" }, { key: "30", label: "Ultimi 30 giorni" }]} selected={range} onSelect={setRange} />
              {rank.length ? (
                rank.map((r) => (
                  <View key={r.id} style={s.row}>
                    <Text style={s.rowName} numberOfLines={2}>{r.name}</Text>
                    <View style={s.track}>
                      <View style={[s.bar, { width: `${(r.n / max) * 100}%` }]} />
                    </View>
                    <Text style={s.rowN}>{r.n}</Text>
                  </View>
                ))
              ) : (
                <Text style={s.empty}>Ancora nessun dato: si riempie quando gli ospiti con il codice creano itinerari.</Text>
              )}
            </Card>

            <View style={{ gap: 4 }}>
              <SectionTitle title="Per soggiorno" />
              <Text style={s.hint}>Itinerari degli ospiti che hanno inserito il codice. Si cancellano da soli {d.keep_days} giorni dopo la fine del soggiorno.</Text>
            </View>
            {d.guests.length === 0 ? <Text style={s.empty}>Nessun ospite per ora.</Text> : null}
            {d.guests.map((g, gi) => (
              <Card key={gi} style={{ gap: 6 }} testID={`gi-guest-${gi}`}>
                <View style={s.top}>
                  <Text style={s.name}>{g.name || "Ospite senza nome"}</Text>
                  <Text style={s.when}>{day(g.from)} – {day(g.to)}</Text>
                </View>
                <Text style={s.del}>Si cancella il {day(g.delete_after)}</Text>
                <Text style={s.stats}>
                  {g.itineraries.length} itinerari · {g.pdf} PDF · {g.dir} indicazioni aperte
                </Text>
                {g.itineraries.length === 0 ? <Text style={s.empty}>Ha usato il codice ma non ha creato itinerari.</Text> : null}
                {g.itineraries.map((it, k) => {
                  const key = `${gi}-${it.id}`;
                  const isOpen = open[key] ?? k === 0;
                  const days = Array.from({ length: it.days }, (_, i) => i + 1);
                  const todo = it.stops.filter((x) => !x.at);
                  return (
                    <View key={key} style={s.itin}>
                      <Pressable onPress={() => setOpen((o) => ({ ...o, [key]: !isOpen }))} style={s.itinHead} accessibilityRole="button" testID={`gi-itin-${key}`}>
                        <Icon name={isOpen ? "chevron-down" : "chevron-right"} size={18} color={colors.brandPrimary} />
                        <Text style={s.itinName}>{it.name || `Itinerario ${k + 1}`}</Text>
                        <Text style={s.itinMeta}>
                          {it.days} {it.days === 1 ? "giorno" : "giorni"} · {it.stops.length} tappe · {it.mode === "foot" ? "a piedi" : "in auto"}
                        </Text>
                      </Pressable>
                      {isOpen ? (
                        <View style={{ paddingLeft: 26, gap: 6 }}>
                          {days.map((n) => {
                            const st = it.stops.filter((x) => x.at?.d === n);
                            if (!st.length) return null;
                            return (
                              <View key={n} style={{ gap: 2 }}>
                                <Text style={s.dayT}>Giorno {n}</Text>
                                {(["m", "p", "s"] as const).flatMap((sl) =>
                                  st.filter((x) => x.at?.s === sl).map((x, j) => (
                                    <View key={x.id} style={s.slot}>
                                      <Text style={[s.slotT, { color: sl === "m" ? colors.warning : sl === "p" ? colors.brandText : "#5A58A6" }]}>{j === 0 ? SLOT[sl] : ""}</Text>
                                      <Text style={s.slotN}>{x.name}</Text>
                                    </View>
                                  )),
                                )}
                              </View>
                            );
                          })}
                          {todo.length ? (
                            <View style={{ gap: 2 }}>
                              <Text style={s.dayT}>Da sistemare</Text>
                              {todo.map((x) => (
                                <Text key={x.id} style={s.slotN}>• {x.name}</Text>
                              ))}
                            </View>
                          ) : null}
                        </View>
                      ) : null}
                    </View>
                  );
                })}
              </Card>
            ))}
          </>
        )}
      </ScrollView>
    </View>
  );
}

function Fig({ v, l }: { v: string; l: string }) {
  const s = useStyles();
  return (
    <View style={s.fig}>
      <Text style={s.figV}>{v}</Text>
      <Text style={s.figL}>{l}</Text>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  hint: { color: c.muted, fontSize: 13, fontFamily: fonts.body, lineHeight: 18 },
  empty: { color: c.muted, fontSize: 14, fontFamily: fonts.body },
  figs: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  fig: { flexGrow: 1, flexBasis: 150, backgroundColor: c.surfaceSecondary, borderWidth: 1, borderColor: c.border, borderRadius: radius.md, padding: spacing.sm },
  figV: { color: c.brandText, fontSize: 26, fontFamily: fonts.heading },
  figL: { color: c.muted, fontSize: 12.5, fontFamily: fonts.body },
  row: { flexDirection: "row", alignItems: "center", gap: 10, paddingVertical: 3 },
  rowName: { width: 130, color: c.onSurface, fontSize: 13.5, fontFamily: fonts.body },
  track: { flex: 1, height: 12 },
  bar: { height: 12, borderRadius: 6, backgroundColor: c.brandPrimary },
  rowN: { width: 28, textAlign: "right", color: c.onSurface, fontWeight: "700", fontFamily: fonts.body },
  top: { flexDirection: "row", flexWrap: "wrap", alignItems: "baseline", gap: 8 },
  name: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading },
  when: { color: c.muted, fontSize: 13.5, fontFamily: fonts.body },
  del: { color: c.warning, fontSize: 12.5, fontWeight: "600", fontFamily: fonts.body },
  stats: { color: c.muted, fontSize: 13, fontFamily: fonts.body },
  itin: { borderTopWidth: 1, borderTopColor: c.border, paddingTop: 8, gap: 6 },
  itinHead: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", gap: 6 },
  itinName: { color: c.onSurface, fontSize: 15, fontWeight: "700", fontFamily: fonts.body },
  itinMeta: { color: c.muted, fontSize: 12.5, fontFamily: fonts.body },
  dayT: { color: c.onSurface, fontSize: 13.5, fontWeight: "700", fontFamily: fonts.body, marginTop: 2 },
  slot: { flexDirection: "row", gap: 8 },
  slotT: { width: 84, fontSize: 12.5, fontWeight: "700", fontFamily: fonts.body },
  slotN: { flex: 1, color: c.onSurface, fontSize: 14, fontFamily: fonts.body },
}));
