import React, { useRef, useState } from "react";
import { ScrollView, View, Text, Linking } from "react-native";
import { Photo } from "@/src/components/Photo";
import { LinearGradient } from "expo-linear-gradient";
import { Redirect, router, useLocalSearchParams } from "expo-router";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Button, Card, EmptyState, useToast } from "@/src/components/ui";
import { Icon, IconName } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { usePois, poiText, infoUpdatedLabel, TOURISM } from "@/src/lib/queries";
import { useItinerary } from "@/src/lib/itinerary";
import { imgUri } from "@/src/lib/api";
import { useLayout } from "@/src/lib/layout";
import { ThemePlaces, ZoneBeaches } from "@/src/components/BeachZone";
import { isUnesco } from "@/src/lib/themes";

export default function PlaceDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const pois = usePois();
  const { has, toggle } = useItinerary();
  const toast = useToast();
  const poi = pois.data?.find((p) => p.id === id);
  const { wide, isDesktop, content } = useLayout();
  // the name is already large on the photo: the top bar shows it only once the photo has scrolled away
  const heroH = useRef(0);
  const [pastHero, setPastHero] = useState(false);

  // an attraction shown only among the beaches opens its beach card
  if (poi?.beach_role === "beach" && poi.beach_id) return <Redirect href={{ pathname: "/beach/[id]", params: { id: poi.beach_id } }} />;

  if (!poi) {
    return (
      <View style={s.screen}>
        <Header title="—" showBack showLang={false} />
        <EmptyState icon="map-marker-off" title={t("map_page.no_results")} />
      </View>
    );
  }

  const openDirections = () => {
    const url = poi.maps_url || `https://www.google.com/maps/dir/?api=1&destination=${poi.lat},${poi.lng}`;
    Linking.openURL(url).catch(() => {});
  };

  const rows: { icon: IconName; label: string; value?: string }[] = [
    { icon: "cash", label: t("map_page.price"), value: poiText(poi, "price", i18n.language) },
    { icon: "clock-outline", label: t("map_page.hours"), value: poiText(poi, "hours", i18n.language) },
    { icon: "timer-sand", label: t("map_page.duration"), value: poiText(poi, "duration", i18n.language) },
    { icon: "tag-outline", label: t("map_page.discount"), value: poiText(poi, "discount", i18n.language) },
  ].filter((r) => r.value);

  const heroEl = (
        <View style={[s.hero, wide && s.heroWide]} onLayout={(e) => { heroH.current = e.nativeEvent.layout.height; }}>
          {poi.image_url ? (
            <Photo source={{ uri: imgUri(poi.image_url, 720) }} accessibilityLabel={poi.town ? `${poi.name}, ${poi.town}` : poi.name} style={s.heroImg} contentFit="cover" priority="high" />
          ) : (
            <View style={[s.heroImg, { backgroundColor: colors.olive, alignItems: "center", justifyContent: "center" }]}>
              <Icon name="image-off-outline" size={40} color={colors.onOlive} />
            </View>
          )}
          {poi.image_url && poi.image_credit ? (
            <Text style={s.credit} numberOfLines={1}>
              Foto: {poi.image_credit}
            </Text>
          ) : null}
          <LinearGradient colors={["transparent", "rgba(44,42,40,0.7)"]} style={s.heroOverlay} />
          <View style={[s.heroContent, wide && { left: 24, right: 24, bottom: 24 }]}>
            <View style={{ gap: wide ? 8 : 6 }}>
            <View style={s.badgeRow}>
              <View style={s.catBadge}>
                <Text style={s.catTxt}>{t(`map_page.categories.${poi.category}`)}</Text>
              </View>
              {poi.tourism ? (
                <View testID="place-tourism" style={[s.catBadge, { backgroundColor: TOURISM[poi.tourism].color }]}>
                  <Text style={[s.catTxt, { color: "#FFFFFF" }]}>{TOURISM[poi.tourism].label}</Text>
                </View>
              ) : null}
              {isUnesco(poi.name) ? (
                <View testID="place-unesco" style={[s.catBadge, { backgroundColor: "#1D5FA8" }]}>
                  <Text style={[s.catTxt, { color: "#FFFFFF" }]}>UNESCO</Text>
                </View>
              ) : null}
            </View>
            {wide ? null : <Text style={s.heroTitle}>{poi.name}</Text>}
            <View style={s.metaRow}>
              <Icon name="map-marker" size={14} color="#fff" />
              <Text style={[s.metaTxt, wide && { fontSize: 16 }]}>{poi.town ?? poi.province ?? "Sicilia"}</Text>
            </View>
            </View>
          </View>
        </View>
  );

  return (
    <View style={s.screen}>
      <Header title={poi.name} showBack showLang={false} titleHidden={!pastHero} />
      <ScrollView
        contentContainerStyle={{ paddingBottom: spacing.xxl }}
        showsVerticalScrollIndicator={false}
        scrollEventThrottle={32}
        onScroll={(e) => {
          const past = e.nativeEvent.contentOffset.y > heroH.current - 120;
          if (past !== pastHero) setPastHero(past);
        }}
      >
        {wide ? null : heroEl}
        <View style={wide ? [content, s.wideRow] : s.body}>
        <View style={wide ? s.mainCol : null}>
          {wide ? heroEl : null}
          {poiText(poi, "description", i18n.language) ? <Text style={[s.desc, wide && s.descWide]}>{poiText(poi, "description", i18n.language)}</Text> : null}
          {poiText(poi, "notes", i18n.language) ? (
            <Card style={{ marginTop: spacing.md, backgroundColor: colors.terracottaSoft, borderColor: colors.brandSecondary }}>
              <View style={{ flexDirection: "row", gap: spacing.sm }}>
                <Icon name="lightbulb-on-outline" size={18} color={colors.brandPrimary} />
                <Text style={[s.desc, wide && s.descWide, { flex: 1 }]}>{poiText(poi, "notes", i18n.language)}</Text>
              </View>
            </Card>
          ) : null}
        </View>
        <View style={wide ? [s.sideCol, { width: isDesktop ? 400 : 330 }] : null}>

          {rows.length > 0 ? (
            <Card style={{ marginTop: wide ? 0 : spacing.md, gap: spacing.sm }}>
              {rows.map((r) => (
                <View key={r.label} style={[s.infoRow, wide && s.infoRowWide]}>
                  <Icon name={r.icon} size={18} color={colors.olive} />
                  <Text style={s.infoLabel}>{r.label}</Text>
                  <Text style={s.infoVal}>{r.value}</Text>
                </View>
              ))}
            </Card>
          ) : null}

          <View style={{ marginTop: wide ? spacing.md : spacing.lg, gap: spacing.sm }}>
            <Button
              testID="place-add-itinerary"
              label={has(poi.id) ? t("map_page.in_itinerary") : t("map_page.add_to_itinerary")}
              icon={has(poi.id) ? "playlist-check" : "playlist-plus"}
              variant={has(poi.id) ? "outline" : "olive"}
              onPress={() => {
                toast.show(has(poi.id) ? t("guest.removed") : t("guest.added"), "success");
                toggle(poi.id);
              }}
            />
            <Button testID="place-directions" label={t("map_page.directions")} icon="directions" onPress={openDirections} />
            {poi.beach_role === "both" && poi.beach_id ? (
              <Button
                testID="place-beach"
                label={t("ui.beaches.swim")}
                icon="beach"
                variant="outline"
                onPress={() => router.push({ pathname: "/beach/[id]", params: { id: poi.beach_id! } })}
              />
            ) : null}
            {poi.ticket_url ? (
              <Button
                testID="place-tickets"
                label={t("map_page.tickets")}
                icon="ticket-confirmation-outline"
                variant="outline"
                onPress={() => Linking.openURL(poi.ticket_url!).catch(() => {})}
              />
            ) : null}
            {infoUpdatedLabel(poi, i18n.language) ? (
              <Text style={s.updated} testID="place-updated">
                {t("ui.place.updated", { date: infoUpdatedLabel(poi, i18n.language) })}
              </Text>
            ) : null}
          </View>
          <View style={{ marginTop: spacing.md, gap: spacing.md }}>
            <ZoneBeaches poi={poi} />
            <ThemePlaces poi={poi} />
          </View>
        </View>
        </View>
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  updated: { color: c.muted, fontSize: 12, fontFamily: fonts.body, textAlign: "center" },
  hero: { height: 260, backgroundColor: c.surfaceTertiary },
  heroImg: { width: "100%", height: "100%" },
  credit: { position: "absolute", right: 6, top: 6, maxWidth: "80%", fontSize: 11, color: "#FFFFFF", backgroundColor: "rgba(0,0,0,0.55)", paddingHorizontal: 6, paddingVertical: 2, borderRadius: 4, overflow: "hidden" },
  heroOverlay: { position: "absolute", left: 0, right: 0, bottom: 0, top: 0 },
  heroContent: { position: "absolute", left: spacing.md, right: spacing.md, bottom: spacing.md, gap: 6 },
  badgeRow: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  catBadge: { alignSelf: "flex-start", backgroundColor: c.brandPrimary, paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill },
  catTxt: { color: c.onBrandPrimary, fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  heroTitle: { color: "#fff", fontSize: 30, fontFamily: fonts.heading, lineHeight: 33 },
  metaRow: { flexDirection: "row", alignItems: "center", gap: 4 },
  metaTxt: { color: "rgba(255,255,255,0.9)", fontSize: 13, fontFamily: fonts.body },
  body: { padding: spacing.md },
  wideRow: { flexDirection: "row", alignItems: "flex-start", gap: 40, paddingTop: spacing.xl },
  mainCol: { flex: 1, minWidth: 0 },
  sideCol: { position: "sticky" as "relative", top: 16 },
  descWide: { fontSize: 17, lineHeight: 28 },
  heroWide: { height: undefined, aspectRatio: 16 / 9, borderRadius: radius.lg, overflow: "hidden", marginBottom: spacing.lg },
  infoRowWide: { alignItems: "flex-start" },
  desc: { color: c.onSurfaceSecondary, fontSize: 15, lineHeight: 23, fontFamily: fonts.body },
  infoRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  infoLabel: { color: c.muted, fontSize: 13, fontFamily: fonts.body, width: 70 },
  infoVal: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body, flex: 1, fontWeight: "500" },
}));
