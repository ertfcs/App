import React, { useMemo, useState } from "react";
import { View, Text, Pressable, FlatList } from "react-native";
import { useTranslation } from "react-i18next";
import { useGuestAccess } from "@/src/lib/guestAccess";
import { LockedSection, UnlockedNote } from "@/src/components/LockedSection";
import { ExampleDishCard, FreeLabel, dishPhoto } from "@/src/components/GuestExamples";
import { DishCard } from "@/src/components/GuideCards";
import { LinearGradient } from "expo-linear-gradient";

import { Header } from "@/src/components/Header";
import { EmptyState, Field } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { culinaryData } from "@/src/lib/culinary";
import { useDishes, foodCategories, MergedDish } from "@/src/lib/dishes";
import { useFavorites } from "@/src/lib/favorites";
import { useLayout, useScreenSize } from "@/src/lib/layout";
import { Diet, matchesDiet } from "@/src/lib/diet";

export default function FoodList() {
  const layout = useLayout();
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const { favorites } = useFavorites();
  const dishes = useDishes();
  const [cat, setCat] = useState("All");
  const [favOnly, setFavOnly] = useState(false);
  const [diet, setDiet] = useState<Diet>("all");
  const [q, setQ] = useState("");
  const [panel, setPanel] = useState(false);
  const { unlocked } = useGuestAccess();
  const { width } = useScreenSize();
  const cols = width >= 1100 ? 3 : width >= 600 ? 2 : 1;

  const dietOpts: { key: Diet; label: string }[] = [
    { key: "gf", label: t("ui.food.diet_gf") },
    { key: "lf", label: t("ui.food.diet_lf") },
  ];
  const zones = foodCategories.filter((c) => c !== "All");
  const norm = (x: string) => x.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

  const filtered = useMemo(() => {
    let list = dishes.data ?? [];
    if (favOnly) list = list.filter((d) => favorites.includes(d.id));
    if (cat !== "All") list = list.filter((d) => d.category === cat);
    if (diet !== "all") list = list.filter((d) => matchesDiet(d.id, diet));
    if (q.trim()) {
      const needle = norm(q.trim());
      list = list.filter((d) =>
        norm([d.name, d.region, d.category, d.description, ...(d.ingredients ?? [])].join(" ")).includes(needle),
      );
    }
    return list;
  }, [cat, diet, q, favOnly, favorites, dishes.data]);
  const nFilters = (cat !== "All" ? 1 : 0) + (diet !== "all" ? 1 : 0);

  const Pill = ({ label, active, onPress, testID, icon }: { label: string; active: boolean; onPress: () => void; testID: string; icon?: string }) => (
    <Pressable testID={testID} onPress={onPress} style={[s.pill, active && s.pillOn]}>
      {icon ? <Icon name={icon as any} size={16} color={active ? colors.onBrandPrimary : colors.onSurfaceTertiary} /> : null}
      <Text style={[s.pillTxt, { color: active ? colors.onBrandPrimary : colors.onSurfaceTertiary }]}>{label}</Text>
    </Pressable>
  );

  const renderItem = ({ item }: { item: MergedDish }) => (
    <View style={{ flex: 1, paddingHorizontal: cols > 1 ? 0 : spacing.md }}>
      <DishCard dish={item} {...dishPhoto(item)} />
    </View>
  );

  return (
    <View style={s.screen}>
      <Header
        title={t("ui.food.title")}
        kicker={t("services.kicker")}
        showBack
        right={
          <Pressable
            testID="fav-filter"
            onPress={() => setFavOnly((v) => !v)}
            style={[s.favFilter, favOnly && { backgroundColor: colors.error + "22", borderColor: colors.error }]}
            hitSlop={6}
          >
            <Icon name={favOnly ? "heart" : "heart-outline"} size={18} color={favOnly ? colors.error : colors.onSurfaceTertiary} />
          </Pressable>
        }
      />
      {unlocked ? (
        <View style={layout.content}>
          <View style={s.searchWrap}>
            <Field value={q} onChangeText={setQ} placeholder={t("ui.food.search_ph")} icon="magnify" testID="food-search" />
          </View>
          <View style={s.filterRow}>
            <Pill testID="food-filters" label={nFilters ? `${t("ui.food.filters")} · ${nFilters}` : t("ui.food.filters")} icon="tune-variant" active={panel || nFilters > 0} onPress={() => setPanel((v) => !v)} />
            {cat !== "All" ? <Pill testID="clear-zone" label={`${cat}  ✕`} active={false} onPress={() => setCat("All")} /> : null}
            {diet !== "all" ? <Pill testID="clear-diet" label={`${t(`ui.food.diet_${diet}`)}  ✕`} active={false} onPress={() => setDiet("all")} /> : null}
          </View>
          {panel ? (
            <View style={s.panel} testID="filter-panel">
              <Text style={s.panelHead}>{t("ui.food.zone")}</Text>
              <View style={s.wrap}>
                {zones.map((z) => (
                  <Pill key={z} testID={`zone-${z}`} label={z} active={cat === z} onPress={() => setCat(cat === z ? "All" : z)} />
                ))}
              </View>
              <Text style={s.panelHead}>{t("ui.food.diet")}</Text>
              <View style={s.wrap}>
                {dietOpts.map((o) => (
                  <Pill key={o.key} testID={`chip-${o.key}`} label={o.label} active={diet === o.key} onPress={() => setDiet(diet === o.key ? "all" : o.key)} />
                ))}
              </View>
              <Pressable testID="filters-done" onPress={() => setPanel(false)} style={s.done}>
                <Text style={s.doneTxt}>{t("ui.food.show_n", { count: filtered.length })}</Text>
              </Pressable>
            </View>
          ) : null}
        </View>
      ) : null}
      <FlatList
        testID="food-list"
        data={unlocked ? filtered : []}
        keyExtractor={(d) => d.id}
        renderItem={renderItem}
        key={cols}
        numColumns={cols}
        columnWrapperStyle={cols > 1 ? { gap: spacing.md, paddingHorizontal: spacing.md } : undefined}
        contentContainerStyle={[{ paddingBottom: spacing.xxl, gap: spacing.md }, layout.content]}
        showsVerticalScrollIndicator={false}
        ListHeaderComponent={
          <View>
            {unlocked ? null : (
              <View style={s.cover}>
                <LinearGradient colors={[colors.brandPrimary, colors.olive]} style={s.coverBg} />
                <View style={s.coverContent}>
                  <Icon name="silverware-fork-knife" size={28} color="#fff" />
                  <Text style={s.coverTitle}>{t("ui.food.cover_title")}</Text>
                </View>
              </View>
            )}
            {unlocked ? (
              <>
                <UnlockedNote />
                <Text style={s.count}>{t("ui.food.count", { count: filtered.length })}</Text>
                {diet === "gf" ? (
                  <View style={s.dietNote} testID="diet-note">
                    <Icon name="information-outline" size={18} color={colors.brand} />
                    <Text style={[s.dietTxt, { flex: 1 }]}>{t("ui.food.diet_gf_note")}</Text>
                  </View>
                ) : null}
              </>
            ) : (
              <View style={{ gap: spacing.md, paddingTop: spacing.md }}>
                <View style={{ paddingHorizontal: spacing.md }}>
                  <FreeLabel />
                </View>
                <View style={{ flexDirection: cols > 1 ? "row" : "column", gap: spacing.md, paddingHorizontal: cols > 1 ? spacing.md : 0 }}>
                  {(dishes.data ?? [])
                    .filter((d) => d.id === "arancina" || d.id === "pane-ca-meusa")
                    .map((d) => (
                      <ExampleDishCard key={d.id} dish={d} style={cols > 1 ? { flex: 1, marginHorizontal: 0 } : undefined} />
                    ))}
                </View>
              </View>
            )}
          </View>
        }
        ListFooterComponent={
          unlocked ? null : (
            <LockedSection
              names={(dishes.data ?? []).filter((d) => d.id !== "arancina" && d.id !== "pane-ca-meusa").slice(0, 6).map((d) => d.name)}
              title={t("ui.food.lock_title", { n: (dishes.data?.length ?? culinaryData.length) - 2 })} text={t("ui.food.lock_text")} />
          )
        }
        ListEmptyComponent={
          !unlocked ? null : <EmptyState icon="heart-off-outline" title={t("ui.food.none_title")} subtitle={favOnly ? t("ui.food.none_fav") : t("ui.food.none_results")} />
        }
      />
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  freeLabel: { color: c.olive, fontSize: 12, fontWeight: "700", letterSpacing: 1, textTransform: "uppercase", fontFamily: fonts.body, paddingHorizontal: spacing.md, paddingTop: spacing.md },
  screen: { flex: 1, backgroundColor: c.surface },
  searchWrap: { paddingHorizontal: spacing.md, paddingTop: spacing.sm },
  filterRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, paddingHorizontal: spacing.md, paddingTop: spacing.sm },
  pill: { height: 38, borderRadius: radius.pill, paddingHorizontal: spacing.md, flexDirection: "row", alignItems: "center", gap: 6, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceTertiary },
  pillOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  pillTxt: { fontSize: 14, fontWeight: "600", fontFamily: fonts.body },
  panel: { margin: spacing.md, marginBottom: 0, padding: spacing.md, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary, gap: spacing.sm },
  panelHead: { color: c.muted, fontSize: 12, fontFamily: fonts.body, textTransform: "uppercase", letterSpacing: 1, marginTop: 4 },
  wrap: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  done: { marginTop: spacing.sm, height: 44, borderRadius: radius.pill, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
  doneTxt: { color: c.onBrandPrimary, fontSize: 15, fontWeight: "700", fontFamily: fonts.body },
  count: { color: c.muted, fontSize: 12, fontFamily: fonts.body, textTransform: "uppercase", letterSpacing: 1, paddingHorizontal: spacing.md, marginTop: spacing.sm },
  dietNote: { flexDirection: "row", gap: 10, marginHorizontal: spacing.md, marginTop: spacing.sm, padding: spacing.md, borderRadius: radius.md, backgroundColor: c.surfaceTertiary, borderWidth: 1, borderColor: c.border },
  dietTxt: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  favFilter: { width: 40, height: 40, borderRadius: radius.pill, backgroundColor: c.surfaceTertiary, alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: c.border },
  cover: { margin: spacing.md, borderRadius: radius.lg, overflow: "hidden", minHeight: 130 },
  coverBg: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0 },
  coverContent: { padding: spacing.lg, gap: 6 },
  coverTitle: { color: "#fff", fontSize: 22, fontFamily: fonts.heading, marginTop: 4 },
  coverSub: { color: "rgba(255,255,255,0.9)", fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  cell: { flex: 1 },
  card: { flex: 1, backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: spacing.md, borderWidth: 1, borderColor: c.border, gap: 6 },
  glyphWrap: { height: 110, backgroundColor: c.surfaceTertiary, borderRadius: radius.md, overflow: "hidden", alignItems: "center", justifyContent: "center" },
  glyph: { fontSize: 44 },
  thumbImg: { ...({ position: "absolute", top: 0, left: 0, right: 0, bottom: 0 } as const) },
  thumbShade: { position: "absolute", left: 0, right: 0, bottom: 0, height: 50 },
  glyphBadge: { position: "absolute", left: 6, bottom: 6, fontSize: 22 },
  heart: { position: "absolute", top: 6, right: 6, width: 30, height: 30, borderRadius: radius.pill, backgroundColor: c.surfaceSecondary, alignItems: "center", justifyContent: "center" },
  name: { color: c.onSurface, fontSize: 15, fontFamily: fonts.heading, lineHeight: 18, marginTop: 2 },
  regionRow: { flexDirection: "row", alignItems: "center", gap: 3 },
  region: { color: c.muted, fontSize: 12, fontFamily: fonts.body, flexShrink: 1 },
}));
