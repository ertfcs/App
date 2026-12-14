import React, { useMemo, useState } from "react";
import { View, Text, FlatList } from "react-native";
import { CARD_PHOTO_WIDTH, imgUri } from "@/src/lib/api";
import { usePrefetchAhead } from "@/src/lib/prefetchAhead";
import { LinearGradient } from "expo-linear-gradient";
import { useQuery } from "@tanstack/react-query";
import { townHaystack } from "@/src/lib/townSearch";

import { Header } from "@/src/components/Header";
import { ChipRow, Field, Loading } from "@/src/components/ui";
import { IconName } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { analyzeBeach, BeachStatus, beaches as builtInBeaches } from "@/src/lib/beaches";
import { fetchWeather } from "@/src/lib/beachWeather";
import { usePois } from "@/src/lib/queries";
import { useBeaches, useBeachLinks, type MergedBeach } from "@/src/lib/beachData";
import { useGuestAccess } from "@/src/lib/guestAccess";
import { LockedSection, UnlockedNote } from "@/src/components/LockedSection";
import { ExampleBeachCard, FreeLabel, EXAMPLE_BEACH, beachExtras } from "@/src/components/GuestExamples";
import { BeachCard } from "@/src/components/GuideCards";
import { fillRows } from "@/src/lib/gridFill";
import { useTranslation } from "react-i18next";
import { useLayout, useScreenSize } from "@/src/lib/layout";

const NORTH = ["Tramontana", "Grecale", "Maestrale"];
const SOUTH = ["Scirocco", "Ostro", "Libeccio"];

export default function BeachesScreen() {
  const layout = useLayout();
  const s = useStyles();
  const { colors } = useTheme();
  const { t } = useTranslation();
  const [cat, setCat] = useState("all");
  const [q, setQ] = useState("");
  const { unlocked } = useGuestAccess();
  const beachData = useBeaches();
  const beaches: MergedBeach[] = beachData.data ?? builtInBeaches;
  const pois = usePois();
  const links = useBeachLinks(pois.data);
  const { width } = useScreenSize();
  const cols = width >= 1100 ? 3 : width >= 600 ? 2 : 1;

  const weather = useQuery({ queryKey: ["beach-weather"], queryFn: fetchWeather, staleTime: 10 * 60 * 1000, retry: 1 });
  const w = weather.data;
  const windName = w?.windName ?? "";

  const advice = useMemo(() => {
    if (!windName) return { rec: "", avoid: "" };
    if (NORTH.includes(windName))
      return {
        rec: t("ui.beaches.north_rec", { wind: w!.windLabel }),
        avoid: t("ui.beaches.north_avoid"),
      };
    if (SOUTH.includes(windName))
      return {
        rec: t("ui.beaches.south_rec", { wind: w!.windLabel }),
        avoid: t("ui.beaches.south_avoid"),
      };
    return {
      rec: t("ui.beaches.side_rec", { wind: w!.windLabel }),
      avoid: t("ui.beaches.side_avoid", { wind: w!.windLabel }),
    };
  }, [windName, w, t]);

  const chips: { key: string; label: string; icon: IconName }[] = [
    { key: "all", label: t("ui.beaches.chip_all"), icon: "beach" },
    { key: "kids", label: t("ui.beaches.chip_kids"), icon: "baby-face-outline" },
    { key: "lidi", label: t("ui.beaches.chip_lidi"), icon: "umbrella-outline" },
    { key: "snorkel", label: t("ui.beaches.chip_snorkel"), icon: "diving-snorkel" },
    { key: "park", label: t("ui.beaches.chip_park"), icon: "parking" },
    { key: "park_free", label: t("ui.beaches.chip_park_free"), icon: "cash-off" },
  ];

  const filtered = useMemo(() => {
    let list = [...beaches];
    if (cat === "park_free") list = list.filter((b) => b.parking_type === "free");
    else if (cat !== "all") list = list.filter((b) => (b as any)[cat] === true);
    if (q.trim()) {
      const needle = q.toLowerCase();
      list = list.filter(
        (b) => b.name.toLowerCase().includes(needle) || townHaystack(b.location).includes(needle) || b.prov.toLowerCase().includes(needle),
      );
    }
    if (windName) {
      const score: Record<BeachStatus, number> = { recommended: 1, neutral: 2, avoid: 3 };
      list.sort((a, b) => score[analyzeBeach(a, windName)] - score[analyzeBeach(b, windName)]);
    }
    return list;
  }, [cat, q, windName, beaches]);




  const prefetch = usePrefetchAhead(
    useMemo(() => (unlocked ? filtered : []).map((b) => (b.image ? imgUri(b.image, CARD_PHOTO_WIDTH) : null)), [filtered, unlocked]),
  );

  const renderItem = ({ item }: { item: MergedBeach | null }) => (
    <View style={{ flex: 1, paddingHorizontal: cols > 1 ? 0 : spacing.md }}>
      {item ? <BeachCard beach={item} windName={windName} link={links.get(item.id)} openable {...beachExtras(item, t)} /> : null}
    </View>
  );

  return (
    <View style={s.screen}>
      <Header title={t("ui.beaches.title")} kicker={t("ui.beaches.kicker")} showBack />
      <FlatList
        testID="beaches-list"
        data={fillRows(unlocked ? filtered : [], cols)}
        keyExtractor={(b, i) => b?.id ?? `empty-${i}`}
        renderItem={renderItem}
        {...prefetch}
        key={cols}
        numColumns={cols}
        columnWrapperStyle={cols > 1 ? { gap: spacing.md, paddingHorizontal: spacing.md } : undefined}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={[{ paddingBottom: spacing.xxl, gap: spacing.md }, layout.content]}
        showsVerticalScrollIndicator={false}
        ListFooterComponent={
          unlocked ? null : (
            <LockedSection
              names={beaches.filter((b) => b.id !== EXAMPLE_BEACH.id).slice(0, 6).map((b) => `${b.name} · ${b.location}`)}
              title={t("ui.beaches.lock_title", { n: beaches.length - 1 })} text={t("ui.beaches.lock_text")} />
          )
        }
        ListHeaderComponent={
          <View>
            {/* Live weather */}
            <View style={s.weatherWrap}>
              <LinearGradient colors={[colors.brandPrimary, colors.olive]} style={s.weatherBg} />
              {weather.isLoading ? (
                <View style={{ padding: spacing.lg }}>
                  <Loading label={t("ui.beaches.loading")} />
                </View>
              ) : weather.isError ? (
                <View style={{ padding: spacing.lg }}>
                  <Text style={s.weatherMissing}>{t("ui.beaches.weather_unavailable")}</Text>
                </View>
              ) : (
                <View style={s.weatherRow}>
                  <WeatherCell icon="🌡️" label={t("ui.beaches.temp")} value={`${w?.temp ?? "--"}°`} />
                  <WeatherCell icon="🌬️" label={t("ui.beaches.wind")} value={w?.windName ?? "--"} sub={`${w?.windSpeed ?? "--"} km/h`} />
                  <WeatherCell icon="☀️" label={t("ui.beaches.uv")} value={w?.uv != null ? `${w.uv}` : "--"} />
                  <WeatherCell icon="🌅" label={t("ui.beaches.sunset")} value={w?.sunset ?? "--"} />
                </View>
              )}
            </View>

            {/* Advice */}
            {w ? (
              <View style={s.adviceWrap}>
                <View style={[s.advice, { backgroundColor: colors.success + "18", borderColor: colors.success }]}>
                  <Text style={[s.adviceTitle, { color: colors.success }]}>{t("ui.beaches.rec_title")}</Text>
                  <Text style={s.adviceTxt}>{advice.rec}</Text>
                </View>
                <View style={[s.advice, { backgroundColor: colors.error + "14", borderColor: colors.error }]}>
                  <Text style={[s.adviceTitle, { color: colors.error }]}>{t("ui.beaches.avoid_title")}</Text>
                  <Text style={s.adviceTxt}>{advice.avoid}</Text>
                </View>
              </View>
            ) : null}

            {unlocked ? (
              <>
                <UnlockedNote />
                <View style={{ paddingHorizontal: spacing.md, paddingTop: spacing.sm }}>
                  <Field value={q} onChangeText={setQ} placeholder={t("ui.beaches.search_ph")} icon="magnify" testID="beach-search" />
                </View>
                <ChipRow items={chips} selected={cat} onSelect={setCat} />
                <Text style={s.count}>{t("ui.beaches.count", { n: filtered.length })}</Text>
              </>
            ) : (
              <View style={{ gap: spacing.md, paddingTop: spacing.md }}>
                <View style={{ paddingHorizontal: spacing.md }}>
                  <FreeLabel />
                </View>
                {beaches
                  .filter((b) => b.id === EXAMPLE_BEACH.id)
                  .map((b) => (
                    <ExampleBeachCard key={b.id} beach={b} windName={windName} />
                  ))}
              </View>
            )}
          </View>
        }
      />
    </View>
  );
}

function WeatherCell({ icon, label, value, sub }: { icon: string; label: string; value: string; sub?: string }) {
  const s = useStyles();
  return (
    <View style={s.wCell}>
      <Text style={s.wLabel}>{label.toUpperCase()}</Text>
      <Text style={s.wValue}>
        {icon} {value}
      </Text>
      {sub ? <Text style={s.wSub}>{sub}</Text> : null}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  weatherWrap: { margin: spacing.md, borderRadius: radius.lg, overflow: "hidden", minHeight: 92 },
  weatherBg: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0 },
  weatherRow: { flexDirection: "row", padding: spacing.md, gap: spacing.sm },
  weatherMissing: { color: "#fff", fontSize: 15, lineHeight: 21, textAlign: "center" },
  wCell: { flex: 1, alignItems: "center" },
  wLabel: { color: "rgba(255,255,255,0.8)", fontSize: 12, letterSpacing: 1, fontFamily: fonts.body, fontWeight: "700" },
  wValue: { color: "#fff", fontSize: 15, fontFamily: fonts.heading, marginTop: 4, textAlign: "center" },
  wSub: { color: "rgba(255,255,255,0.85)", fontSize: 12, fontFamily: fonts.body },
  adviceWrap: { paddingHorizontal: spacing.md, gap: spacing.sm },
  advice: { borderRadius: radius.md, borderWidth: 1, borderLeftWidth: 4, padding: spacing.md },
  adviceTitle: { fontSize: 13, fontWeight: "800", fontFamily: fonts.body, marginBottom: 4 },
  adviceTxt: { color: c.onSurfaceSecondary, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  count: { color: c.muted, fontSize: 12, fontFamily: fonts.body, paddingHorizontal: spacing.md, textTransform: "uppercase", letterSpacing: 1 },
  card: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, padding: spacing.md, marginHorizontal: spacing.md, gap: spacing.sm },
  cardHead: { flexDirection: "row", alignItems: "flex-start", gap: spacing.sm },
  name: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading },
  metaRow: { flexDirection: "row", alignItems: "center", gap: 4, marginTop: 2 },
  metaTxt: { color: c.muted, fontSize: 12, fontFamily: fonts.body, flexShrink: 1 },
  statusPill: { paddingHorizontal: 8, paddingVertical: 5, borderRadius: radius.pill },
  statusTxt: { fontSize: 12, fontWeight: "800", fontFamily: fonts.body },
  desc: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  infoBox: { backgroundColor: c.surfaceTertiary, borderRadius: radius.md, padding: spacing.sm, gap: 4 },
  infoLine: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  infoKey: { color: c.onSurface, fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  pkBadge: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: radius.sm },
  pkTxt: { fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  infoVal: { color: c.onSurfaceSecondary, fontSize: 12, lineHeight: 17, fontFamily: fonts.body },
  infoGrid: { gap: 2, marginTop: 2 },
  infoSmall: { color: c.onSurfaceTertiary, fontSize: 12, fontFamily: fonts.body },
  tip: { flexDirection: "row", gap: 6, backgroundColor: c.terracottaSoft, padding: spacing.sm, borderRadius: radius.md },
  tipTxt: { color: c.onSurfaceSecondary, fontSize: 12, fontStyle: "italic", flex: 1, fontFamily: fonts.body },
  cardFoot: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", borderTopWidth: 1, borderTopColor: c.divider, paddingTop: spacing.sm },
  tags: { flexDirection: "row", gap: spacing.sm },
  dirBtn: { flexDirection: "row", alignItems: "center", gap: 5, backgroundColor: c.brandPrimary, paddingHorizontal: spacing.md, paddingVertical: 8, borderRadius: radius.pill },
  dirTxt: { color: c.onBrandPrimary, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
}));
