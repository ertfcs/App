import { useTranslation } from "react-i18next";
import React, { useMemo, useState } from "react";
import { View, Text, SectionList } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";

import { Header } from "@/src/components/Header";
import { Card, ChipRow, EmptyState, Field } from "@/src/components/ui";
import { Icon, IconName } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { upcomingFestivals, Festival, FESTIVAL_COUNT } from "@/src/lib/festivals";
import { localizeFestival } from "@/src/lib/festivalsI18n";
import { festivalKm } from "@/src/lib/festivalTowns";
import { useHydrated, useLayout } from "@/src/lib/layout";

const CAT_META: Record<Festival["category"], { icon: IconName; label: string }> = {
  religiosa: { icon: "church", label: "Festa religiosa" },
  sagra: { icon: "food-drumstick-outline", label: "Sagra" },
  folklore: { icon: "drama-masks", label: "Folklore" },
  nazionale: { icon: "flag-variant", label: "Festività" },
};

const FILTERS: { key: string; label: string; icon: IconName }[] = [
  { key: "all", label: "Tutte", icon: "calendar-star" },
  { key: "PA", label: "Palermo", icon: "map-marker" },
  { key: "TP", label: "Trapani", icon: "map-marker" },
  { key: "sagra", label: "Sagre", icon: "food-drumstick-outline" },
  { key: "nazionale", label: "Festività nazionali", icon: "flag-variant" },
];

export default function FestivalsScreen() {
  const layout = useLayout();
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const [filter, setFilter] = useState("all");
  // "Upcoming" depends on today's date: compute it only in the browser, so the prerendered HTML
  // (built on another day) never disagrees with the first client render.
  const hydrated = useHydrated();
  const all = useMemo(
    () => (hydrated ? upcomingFestivals().map((f) => localizeFestival(f, i18n.language)) : []),
    [hydrated, i18n.language],
  );
  const [q, setQ] = useState("");
  const [month, setMonth] = useState("all");
  const fold = (x: string) => x.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const sorted = useMemo(() => {
    let list = all;
    if (filter === "PA" || filter === "TP") list = list.filter((f) => f.province === filter);
    else if (filter !== "all") list = list.filter((f) => f.category === filter);
    const needle = fold(q.trim());
    if (needle) list = list.filter((f) => fold(f.place).includes(needle) || fold(f.name).includes(needle));
    return list;
  }, [all, filter, q]);
  // One section per month (by start date), with the month as a sticky heading.
  const monthName = (key: string) => {
    const [y, m] = key.split("-").map(Number);
    const txt = new Date(y, m - 1, 1).toLocaleDateString(i18n.language, { month: "long", year: "numeric" });
    return txt.charAt(0).toUpperCase() + txt.slice(1);
  };
  const months = useMemo(() => [...new Set(all.map((f) => f.start.slice(0, 7)))].sort(), [all]);
  const sections = useMemo(() => {
    const by = new Map<string, Festival[]>();
    for (const f of sorted) {
      const k = f.start.slice(0, 7);
      if (month !== "all" && k !== month) continue;
      by.set(k, [...(by.get(k) ?? []), f]);
    }
    return [...by.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([k, data]) => ({ key: k, title: monthName(k), data }));
  }, [sorted, month, i18n.language]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = sections.reduce((n, sec) => n + sec.data.length, 0);

  const renderItem = ({ item, index }: { item: Festival; index: number }) => {
    const meta = CAT_META[item.category];
    const km = festivalKm(item.place);
    return (
      <Animated.View entering={FadeInDown.delay((index % 8) * 50)}>
        <Card style={{ gap: spacing.sm }} testID={`festival-${item.id}`}>
          <View style={s.head}>
            <View style={s.glyphWrap}>
              <Text style={s.glyph}>{item.icon}</Text>
            </View>
            <View style={{ flex: 1 }}>
              <View style={s.catRow}>
                <Icon name={meta.icon} size={13} color={colors.brand} />
                <Text style={s.catTxt}>{t(`ui.fest.cat_${item.category}`).toUpperCase()}</Text>
              </View>
              <Text style={s.name}>{item.name}</Text>
              <View style={s.metaRow}>
                <Icon name="map-marker" size={13} color={colors.olive} />
                <Text style={s.place}>
                  {item.province === "IT" || item.province === "SIC" ? item.place : `${item.place} (${item.province})`}
                  {km !== null ? ` · ${km < 2 ? t("ui.fest.here") : t("ui.fest.km", { km })}` : ""}
                </Text>
              </View>
            </View>
          </View>

          <View style={s.dateBox}>
            <Icon name="calendar-star" size={16} color={colors.brandPrimary} />
            <Text style={s.dateTxt}>{item.dateLabel}</Text>
          </View>

          <Text style={s.desc}>{item.description}</Text>

          {item.curiosity ? (
            <View style={s.curiosity}>
              <Icon name="information-outline" size={15} color={colors.brand} />
              <Text style={s.curiosityTxt}>{item.curiosity}</Text>
            </View>
          ) : null}

          {item.note ? <Text style={s.note} testID={`festival-note-${item.id}`}>⚠️ {item.note}</Text> : null}
        </Card>
      </Animated.View>
    );
  };

  return (
    <View style={s.screen}>
      <Header title={t("ui.fest.title")} kicker={t("ui.food.kicker")} showBack />
      <SectionList
        testID="festivals-list"
        sections={sections}
        keyExtractor={(f) => f.id}
        renderItem={renderItem}
        stickySectionHeadersEnabled
        renderSectionHeader={({ section }) => (
          <View style={s.monthHead} testID={`fest-month-${section.key}`}>
            <Text style={s.monthTxt}>{section.title}</Text>
            <Text style={s.monthCount}>{section.data.length}</Text>
          </View>
        )}
        ListEmptyComponent={hydrated ? <EmptyState icon="calendar-search" title={t("ui.fest.none")} /> : null}
        contentContainerStyle={[{ padding: spacing.md, gap: spacing.md, paddingBottom: spacing.xxl }, layout.content]}
        showsVerticalScrollIndicator={false}
        ListHeaderComponent={
          <View style={s.intro}>
            <Text style={s.introTxt}>
              {t("ui.fest.intro", { n: FESTIVAL_COUNT })}
            </Text>
            <View style={{ marginHorizontal: -spacing.md }}>
              <ChipRow items={FILTERS.map((f) => ({ ...f, label: f.key === "all" ? t("ui.fest.f_all") : f.key === "sagra" ? t("ui.fest.f_sagre") : f.key === "nazionale" ? t("ui.fest.f_national") : f.label }))} selected={filter} onSelect={setFilter} />
            </View>
            <Field value={q} onChangeText={setQ} placeholder={t("ui.fest.search_ph")} icon="magnify" testID="fest-search" />
            <View style={{ marginHorizontal: -spacing.md }} testID="fest-months">
              <ChipRow
                items={[{ key: "all", label: t("ui.fest.month_all"), icon: "calendar-month-outline" as IconName }, ...months.map((k) => ({ key: k, label: monthName(k), icon: "calendar" as IconName }))]}
                selected={month}
                onSelect={setMonth}
              />
            </View>
            <Text style={s.introTxt} testID="festivals-count">{hydrated ? t("ui.fest.count", { n: shown }) : ""}</Text>
          </View>
        }
      />
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  intro: { marginBottom: spacing.xs, gap: spacing.sm },
  monthHead: { flexDirection: "row", alignItems: "baseline", justifyContent: "space-between", paddingVertical: 8, paddingHorizontal: 4, backgroundColor: c.surface, borderBottomWidth: 1, borderBottomColor: c.border },
  monthTxt: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading },
  monthCount: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  introTxt: { color: c.muted, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  head: { flexDirection: "row", gap: spacing.md, alignItems: "flex-start" },
  glyphWrap: { width: 52, height: 52, borderRadius: radius.md, backgroundColor: c.surfaceTertiary, alignItems: "center", justifyContent: "center" },
  glyph: { fontSize: 26 },
  catRow: { flexDirection: "row", alignItems: "center", gap: 4 },
  catTxt: { color: c.brandText, fontSize: 12, fontWeight: "700", letterSpacing: 1, fontFamily: fonts.body },
  name: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading, marginTop: 2, lineHeight: 21 },
  metaRow: { flexDirection: "row", alignItems: "center", gap: 4, marginTop: 2 },
  place: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  dateBox: { flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: c.terracottaSoft, paddingHorizontal: spacing.sm, paddingVertical: 8, borderRadius: radius.md, alignSelf: "flex-start" },
  dateTxt: { color: c.brandText, fontSize: 13, fontWeight: "700", fontFamily: fonts.body },
  desc: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  curiosity: { flexDirection: "row", gap: 6, backgroundColor: c.surfaceTertiary, padding: spacing.sm, borderRadius: radius.md },
  curiosityTxt: { color: c.onSurfaceSecondary, fontSize: 13, lineHeight: 18, flex: 1, fontStyle: "italic", fontFamily: fonts.body },
  note: { color: c.warning, fontSize: 12, fontFamily: fonts.body },
}));
