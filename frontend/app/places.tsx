import React, { useMemo, useState } from "react";
import { View, Text, FlatList } from "react-native";
import { CARD_PHOTO_WIDTH, imgUri } from "@/src/lib/api";
import { usePrefetchAhead } from "@/src/lib/prefetchAhead";
import { useTranslation } from "react-i18next";
import { townHaystack } from "@/src/lib/townSearch";

import { Header } from "@/src/components/Header";
import { ChipRow, EmptyState, Loading, Field } from "@/src/components/ui";
import { IconName } from "@/src/components/Icon";
import { makeStyles } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { fillRows } from "@/src/lib/gridFill";
import { usePois, Poi, isAttraction, TOURISM, TourismLevel } from "@/src/lib/queries";
import { useAuth } from "@/src/lib/auth";
import { ItineraryFab } from "@/src/components/ItineraryFab";
import { useGuestAccess } from "@/src/lib/guestAccess";
import { LockedSection, UnlockedNote } from "@/src/components/LockedSection";
import { ExamplePlaceCard, FreeLabel, placeOverride } from "@/src/components/GuestExamples";
import { PlaceCard } from "@/src/components/PlaceCard";
import { useLayout, useScreenSize } from "@/src/lib/layout";


const FREE_PLACES = ["Cattedrale di Palermo", "Tempio di Segesta"];

export default function PlacesScreen() {
  const layout = useLayout();
  const { t } = useTranslation();
  const s = useStyles();
  const pois = usePois();
  // attractions the host chose to show only among the beaches are not listed here
  const all = useMemo(() => (pois.data ?? []).filter(isAttraction), [pois.data]);
  const [cat, setCat] = useState("all");
  const [q, setQ] = useState("");
  const [level, setLevel] = useState("all"); // host only: filter by how touristy a place is
  const { unlocked } = useGuestAccess();
  const { token } = useAuth();
  const isHost = !!token;
  const levelChips = [
    { key: "all", label: "Tutti i livelli" },
    { key: "must", label: "⭐ Imperdibili" },
    ...(Object.keys(TOURISM) as TourismLevel[]).map((k) => ({ key: k, label: TOURISM[k].label })),
    { key: "none", label: "Senza livello" },
  ];

  const chips = [
    { key: "all", label: t("map_page.title"), icon: "map-marker-multiple" as IconName },
    { key: "art", label: t("map_page.categories.art"), icon: "bank" as IconName },
    // shown only while some attraction is still in the beaches category (beaches have their own section)
    ...(all.some((p) => p.category === "beach") ? [{ key: "beach", label: t("map_page.categories.beach"), icon: "beach" as IconName }] : []),
    { key: "nature", label: t("map_page.categories.nature"), icon: "pine-tree" as IconName },
  ];

  const filtered = useMemo(() => {
    let list = all;
    if (cat !== "all") list = list.filter((p) => p.category === cat);
    if (isHost && level !== "all") {
      list = list.filter((p) =>
        level === "must" ? p.must_see : level === "none" ? !p.must_see && !p.tourism : p.tourism === level,
      );
    }
    if (q.trim()) {
      const needle = q.toLowerCase();
      list = list.filter(
        (p) => p.name.toLowerCase().includes(needle) || townHaystack(p.town).includes(needle),
      );
    }
    return list;
  }, [all, cat, q, isHost, level]);
  const { width } = useScreenSize();
  const cols = width >= 1100 ? 3 : width >= 600 ? 2 : 1;
  // must-see first, then with a photo, then by name
  const sorted = useMemo(
    () => [...filtered].sort((a, b) => Number(!!b.must_see) - Number(!!a.must_see) || Number(!!b.image_url) - Number(!!a.image_url) || a.name.localeCompare(b.name)),
    [filtered],
  );
  const examples = all.filter((p) => FREE_PLACES.includes(p.name));
  const lockedNames = all.filter((p) => !FREE_PLACES.includes(p.name)).slice(0, 6).map((p) => p.name);


  const prefetch = usePrefetchAhead(
    useMemo(() => (unlocked ? sorted : []).map((p) => (p.image_url ? imgUri(p.image_url, CARD_PHOTO_WIDTH) : null)), [sorted, unlocked]),
  );

  const renderItem = ({ item }: { item: Poi | null }) => (
    <View style={{ flex: 1 }}>{item ? <PlaceCard poi={item} override={placeOverride(item, t)} openable /> : null}</View>
  );

  return (
    <View style={s.screen}>
      <Header title={t("services.places_title")} showBack />
      {unlocked ? (
        <View style={layout.content}>
          <View style={s.searchWrap}>
            <Field value={q} onChangeText={setQ} placeholder={t("map_page.search_placeholder")} icon="magnify" testID="poi-search" />
          </View>
          <ChipRow items={chips} selected={cat} onSelect={setCat} />
          {isHost ? (
            <View testID="tourism-filter">
              <Text style={s.hostNote}>Livello turistico · lo vedi solo tu</Text>
              <ChipRow items={levelChips} selected={level} onSelect={setLevel} />
            </View>
          ) : null}
        </View>
      ) : null}
      {pois.isLoading ? (
        <Loading />
      ) : (
        <FlatList
          testID="poi-list"
          key={cols}
          data={fillRows(unlocked ? sorted : [], cols)}
          keyExtractor={(p, i) => p?.id ?? `empty-${i}`}
          renderItem={renderItem}
          {...prefetch}
          numColumns={cols}
          columnWrapperStyle={cols > 1 ? { gap: spacing.md } : undefined}
          contentContainerStyle={[{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.md }, layout.content]}
          ListHeaderComponent={
            unlocked ? (
              <View>
                <UnlockedNote />
                <Text style={s.count}>{filtered.length} {t("map_page.itinerary_count")}</Text>
              </View>
            ) : (
              <View style={{ gap: spacing.md, marginHorizontal: -spacing.md }}>
                <View style={{ paddingHorizontal: spacing.md }}>
                  <FreeLabel />
                </View>
                <View style={{ flexDirection: cols > 1 ? "row" : "column", gap: spacing.md, paddingHorizontal: cols > 1 ? spacing.md : 0 }}>
                  {examples.map((p) => (
                    <ExamplePlaceCard key={p.id} poi={p} style={cols > 1 ? { flex: 1, marginHorizontal: 0 } : undefined} />
                  ))}
                </View>
              </View>
            )
          }
          ListFooterComponent={
            unlocked ? null : (
              <LockedSection
                compact
                names={lockedNames}
                title={t("lock.places_title", { count: Math.max(0, all.length - examples.length) })}
                text={t("lock.places_text")}
              />
            )
          }
          ListEmptyComponent={unlocked ? <EmptyState icon="map-search-outline" title={t("map_page.no_results")} /> : null}
          showsVerticalScrollIndicator={false}
        />
      )}
      <ItineraryFab />
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  addBtn: { alignItems: "center", justifyContent: "center", gap: 2, minWidth: 64, paddingHorizontal: 8, paddingVertical: 6, borderRadius: radius.md, borderWidth: 1, borderColor: c.brandPrimary },
  addTxt: { color: c.brandText, fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  screen: { flex: 1, backgroundColor: c.surface },
  hostNote: { color: c.muted, fontSize: 12, fontFamily: fonts.body, paddingHorizontal: spacing.md, marginTop: spacing.xs },
  searchWrap: { paddingHorizontal: spacing.md, paddingTop: spacing.sm },
  count: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginBottom: spacing.sm, textTransform: "uppercase", letterSpacing: 1 },
  card: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    padding: spacing.sm,
    borderWidth: 1,
    borderColor: c.border,
  },
  thumb: { width: 64, height: 64, borderRadius: radius.md, alignItems: "center", justifyContent: "center", overflow: "hidden" },
  thumbImg: { width: "100%", height: "100%" },
  cardTitle: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading },
  metaRow: { flexDirection: "row", alignItems: "center", gap: 4, marginTop: 2 },
  metaTxt: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  cardDesc: { color: c.onSurfaceSecondary, fontSize: 13, marginTop: 4, fontFamily: fonts.body, lineHeight: 18 },
  dirBtn: { width: 40, height: 40, borderRadius: radius.pill, backgroundColor: c.surfaceTertiary, alignItems: "center", justifyContent: "center" },
}));
