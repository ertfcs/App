import React, { useCallback, useMemo, useState } from "react";
import { View, Text, Pressable, ScrollView, Modal, Linking } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Button } from "@/src/components/ui";
import { Icon, IconName } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { usePois, Poi , poiText, useItineraries } from "@/src/lib/queries";
import { useItinerary } from "@/src/lib/itinerary";
import { ItinerarySwitcher } from "@/src/components/ItinerarySwitcher";
import { ItineraryPlanner } from "@/src/components/ItineraryPlanner";
import { SuggestedItineraries } from "@/src/components/SuggestedItineraries";
import { router } from "expo-router";
import { useGuestAccess } from "@/src/lib/guestAccess";
import { useLayout } from "@/src/lib/layout";

const CAT_TINT: Record<string, (c: any) => string> = {
  art: (c) => c.brandPrimary,
  beach: (c) => c.info,
  nature: (c) => c.olive,
};

export default function MapScreen() {
  const layout = useLayout();
  const { t, i18n } = useTranslation();
  const suggested = useItineraries(i18n.language);
  const s = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const pois = usePois();
  const { toggle, has, ids } = useItinerary();
  // Two tabs once Matteo has published suggested itineraries: the guest's own, and his. Until the guest
  // picks one, it opens on their own itinerary if it has stops, otherwise on Matteo's tips.
  const hasTips = (suggested.data ?? []).length > 0;
  const [tab, setTab] = useState<"mine" | "tips" | null>(null);
  const shown = !hasTips ? "mine" : tab ?? (ids.length ? "mine" : "tips");

  const access = useGuestAccess();
  const unlocked = access.unlocked;
  const [detail, setDetail] = useState<Poi | null>(null);

  const all = useMemo(() => pois.data ?? [], [pois.data]);

  const tintFor = useCallback((category: string) => (CAT_TINT[category] ?? CAT_TINT.art)(colors), [colors]);

  const openDirections = (p: Poi) => {
    const url = p.maps_url || `https://www.google.com/maps/dir/?api=1&destination=${p.lat},${p.lng}`;
    Linking.openURL(url).catch(() => {});
  };

  return (
    <View style={s.screen}>
      <Header title={t("guest.map_title")} kicker={t("guest.map_kicker")} />
      <ScrollView contentContainerStyle={[{ padding: spacing.md, paddingBottom: insets.bottom + 24, gap: spacing.md }, layout.content]} showsVerticalScrollIndicator={false}>
        {hasTips ? (
          <View style={s.seg} accessibilityRole="tablist">
            {(["mine", "tips"] as const).map((k) => (
              <Pressable
                key={k}
                testID={`itin-tab-${k}`}
                onPress={() => setTab(k)}
                style={[s.segBtn, shown === k && s.segOn]}
                accessibilityRole="tab"
                accessibilityState={{ selected: shown === k }}
              >
                <Icon name={k === "mine" ? "map-marker-path" : "star-outline"} size={17} color={shown === k ? colors.onBrandPrimary : colors.onSurfaceSecondary} />
                <Text style={[s.segTxt, shown === k && { color: colors.onBrandPrimary }]} numberOfLines={1}>{t(k === "mine" ? "itin.tab_mine" : "itin.tab_tips")}</Text>
              </Pressable>
            ))}
          </View>
        ) : null}

        {/* Matteo's suggested itineraries (only once he has published some) */}
        {hasTips && shown === "tips" ? (
          <>
            <View style={{ gap: 4 }}>
              <Text style={s.kicker}>{t("itin.suggested_kicker")}</Text>
              <Text style={s.h2}>{t("itin.suggested_title")}</Text>
            </View>
            <SuggestedItineraries code={access.code} hideTitle />
          </>
        ) : null}

        {/* The guest's own itinerary */}
        {shown === "mine" ? (
        <View style={[s.createCard, hasTips && { marginTop: 0 }]} testID="create-itinerary">
          <Text style={s.kicker}>{t("itin.create_kicker")}</Text>
          <Text style={s.h2}>{t("itin.create_title")}</Text>
          {/* beaches have their own section, so they get their own button */}
          <View style={{ flexDirection: "row", gap: 10 }}>
            <View style={{ flex: 1 }}>
              <Button testID="pick-places" label={t("itin.add_places")} icon="plus" variant="outline" onPress={() => router.push("/places")} />
            </View>
            <View style={{ flex: 1 }}>
              <Button testID="pick-beaches" label={t("itin.add_beaches")} icon="plus" variant="outline" onPress={() => router.push("/beaches")} />
            </View>
          </View>

          <ItinerarySwitcher />

          <ItineraryPlanner pois={all} unlocked={unlocked} code={access.code} onDetail={setDetail} onDirections={openDirections} />
        </View>
        ) : null}
      </ScrollView>

      {/* POI detail sheet */}
      <Modal visible={!!detail} transparent animationType="slide" onRequestClose={() => setDetail(null)}>
        <Pressable style={s.backdrop} onPress={() => setDetail(null)}>
          <Pressable style={s.sheet} onPress={(e) => e.stopPropagation()}>
            {detail ? (
              <ScrollView showsVerticalScrollIndicator={false} contentContainerStyle={{ paddingBottom: insets.bottom + 8 }}>
                <View style={s.sheetHead}>
                  <View style={[s.sheetIcon, { backgroundColor: tintFor(detail.category) + "22" }]}>
                    <Icon name={detail.category === "beach" ? "beach" : detail.category === "nature" ? "pine-tree" : "bank"} size={22} color={tintFor(detail.category)} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={s.sheetTitle}>{detail.name}</Text>
                    <Text style={s.sheetLoc}>{detail.town ?? detail.province ?? "Sicilia"}</Text>
                  </View>
                  <Pressable testID="detail-close" onPress={() => setDetail(null)} hitSlop={8}><Icon name="close" size={24} color={colors.muted} /></Pressable>
                </View>

                {poiText(detail, "description", i18n.language) ? <Text style={s.sheetDesc}>{poiText(detail, "description", i18n.language)}</Text> : null}

                <View style={s.infoGrid}>
                  {poiText(detail, "price", i18n.language) ? <InfoChip icon="cash" label={poiText(detail, "price", i18n.language) ?? ""} c={colors} /> : null}
                  {poiText(detail, "hours", i18n.language) ? <InfoChip icon="clock-outline" label={poiText(detail, "hours", i18n.language) ?? ""} c={colors} /> : null}
                  {poiText(detail, "duration", i18n.language) ? <InfoChip icon="timer-sand" label={poiText(detail, "duration", i18n.language) ?? ""} c={colors} /> : null}
                  {poiText(detail, "discount", i18n.language) ? <InfoChip icon="sale" label={poiText(detail, "discount", i18n.language) ?? ""} c={colors} /> : null}
                </View>
                {poiText(detail, "notes", i18n.language) ? <Text style={s.notes}>ℹ️ {poiText(detail, "notes", i18n.language)}</Text> : null}
                <Text style={s.coords}>📍 {detail.lat.toFixed(4)}, {detail.lng.toFixed(4)}</Text>

                <View style={s.sheetBtns}>
                  <View style={{ flex: 1 }}>
                    <Button
                      testID="detail-add"
                      label={has(detail.id) ? t("map_page.remove") : t("guest.add")}
                      icon={has(detail.id) ? "playlist-remove" : "playlist-plus"}
                      variant={has(detail.id) ? "outline" : "primary"}
                      onPress={() => toggle(detail.id)}
                    />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Button testID="detail-directions" label={t("map_page.directions")} icon="directions" variant="olive" onPress={() => openDirections(detail)} />
                  </View>
                </View>
                {detail.ticket_url ? (
                  <Pressable testID="detail-ticket" style={s.ticketLink} onPress={() => Linking.openURL(detail.ticket_url!)}>
                    <Icon name="ticket-confirmation-outline" size={16} color={colors.brandPrimary} />
                    <Text style={s.ticketTxt}>{t("guest.tickets_site")}</Text>
                  </Pressable>
                ) : null}
              </ScrollView>
            ) : null}
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

function InfoChip({ icon, label, c }: { icon: IconName; label: string; c: any }) {
  return (
    <View style={{ flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: c.surfaceTertiary, borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 6 }}>
      <Icon name={icon} size={15} color={c.olive} />
      <Text style={{ color: c.onSurface, fontSize: 13, fontFamily: fonts.body }}>{label}</Text>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  kicker: { color: c.brandText, fontSize: 12, fontWeight: "700", letterSpacing: 1.2, textTransform: "uppercase", fontFamily: fonts.body },
  h2: { color: c.onSurface, fontSize: 24, lineHeight: 28, fontFamily: fonts.heading },
  seg: { flexDirection: "row", borderWidth: 1.5, borderColor: c.border, borderRadius: radius.pill, overflow: "hidden" },
  segBtn: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, minHeight: 44, paddingHorizontal: 8 },
  segOn: { backgroundColor: c.brandPrimary },
  segTxt: { color: c.onSurfaceSecondary, fontSize: 14, fontWeight: "600", fontFamily: fonts.body, flexShrink: 1 },
  createCard: { gap: spacing.sm, marginTop: spacing.md, padding: spacing.md, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  screen: { flex: 1, backgroundColor: c.surface },
  mapBox: { height: 340, overflow: "hidden", backgroundColor: c.surfaceTertiary, borderBottomWidth: 1, borderBottomColor: c.divider },
  lockOverlay: { ...({ position: "absolute" } as const), left: 0, right: 0, bottom: 10, alignItems: "center" },
  lockPill: { flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: c.brandPrimary, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 6 },
  lockPillTxt: { color: c.onBrandPrimary, fontSize: 12, fontFamily: fonts.body },
  hint: { color: c.muted, fontSize: 13, fontFamily: fonts.body, lineHeight: 19 },
  selRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: spacing.sm, borderWidth: 1, borderColor: c.border },
  num: { width: 24, height: 24, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  numTxt: { color: c.onBrandPrimary, fontSize: 12, fontFamily: fonts.heading },
  selName: { flex: 1, color: c.onSurface, fontSize: 14, fontFamily: fonts.body },
  unlockCard: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: spacing.md, borderWidth: 1, borderColor: c.border, gap: spacing.sm },
  unlockHead: { flexDirection: "row", alignItems: "center", gap: 6 },
  unlockTitle: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading },
  backdrop: { flex: 1, backgroundColor: "rgba(44,42,40,0.45)", justifyContent: "flex-end" },
  sheet: { backgroundColor: c.surfaceSecondary, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: spacing.lg, maxHeight: "82%" },
  sheetHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginBottom: spacing.sm },
  sheetIcon: { width: 44, height: 44, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
  sheetTitle: { color: c.onSurface, fontSize: 19, fontFamily: fonts.heading },
  sheetLoc: { color: c.muted, fontSize: 13, fontFamily: fonts.body, marginTop: 1 },
  sheetDesc: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body, lineHeight: 21, marginBottom: spacing.sm },
  infoGrid: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginBottom: spacing.sm },
  notes: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body, lineHeight: 19, marginBottom: 4 },
  coords: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginBottom: spacing.md },
  sheetBtns: { flexDirection: "row", gap: spacing.sm },
  ticketLink: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, marginTop: spacing.sm, paddingVertical: 8 },
  ticketTxt: { color: c.brandText, fontSize: 14, fontFamily: fonts.body, fontWeight: "600" },
}));
