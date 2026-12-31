import React, { useMemo, useState } from "react";
import { ScrollView, View, Text, Pressable, RefreshControl, Modal, Platform } from "react-native";
import { Photo } from "@/src/components/Photo";
import { Asset } from "expo-asset";
import { LinearGradient } from "expo-linear-gradient";
import { useTranslation } from "react-i18next";
import { useLayout } from "@/src/lib/layout";
import { router, type Href } from "expo-router";
import { useQueryClient } from "@tanstack/react-query";
import Animated, { FadeInDown } from "react-native-reanimated";

import { Header } from "@/src/components/Header";
import { Button, Card, SectionTitle, Loading } from "@/src/components/ui";
import { Icon, IconName } from "@/src/components/Icon";
import { BookingReviews } from "@/src/components/BookingReviews";
import { PhotoViewer } from "@/src/components/PhotoViewer";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useProperty, useAllPhotos, useAvailability } from "@/src/lib/queries";
import { euro } from "@/src/lib/format";
import { imgUri } from "@/src/lib/api";
import { useGuestAccess } from "@/src/lib/guestAccess";
import { DateRangeCalendar, DateRange, RangeHint } from "@/src/components/CalendarLazy";

const HERO_IMG = require("../../assets/images/hero-trappeto.jpg");
const AMENITIES_PREVIEW = 6;

// What guests receive when booking here (texts in i18n "home_new.perk_<key>"); each row opens its section.
type Perk = { key: string; icon: IconName; href?: Href; locked?: boolean };
const KEYRING: Perk = { key: "keyring", icon: "key-chain-variant" };
const ITINERARY: Perk = { key: "itinerary", icon: "map-marker-path", href: "/(guest)/map" };
// Photo of the souvenir keyring: set it here once the file is in assets/images (null = "photo coming soon").
const KEYRING_PHOTO: number | null = require("../../assets/images/keyring.jpg");
const GUIDE: Perk[] = [
  { key: "places", icon: "bank-outline", href: "/places", locked: true },
  { key: "beaches", icon: "weather-windy", href: "/beaches", locked: true },
  { key: "festivals", icon: "calendar-star", href: "/festivals" },
  { key: "food", icon: "silverware-fork-knife", href: "/food", locked: true },
];

function PerkRow({ perk, label, onPress }: { perk: Perk; label: string; onPress?: () => void }) {
  const s = useStyles();
  const { t } = useTranslation();
  const { unlocked } = useGuestAccess();
  const { colors } = useTheme();
  return (
    <Pressable
      testID={`perk-${perk.key}`}
      accessibilityRole="link"
      onPress={() => (onPress ? onPress() : perk.href && router.push(perk.href))}
      style={({ pressed }) => [s.perk, pressed && { opacity: 0.7 }]}
    >
      <View style={s.perkIcon}>
        <Icon name={perk.icon} size={18} color={colors.brandPrimary} />
      </View>
      <Text style={s.perkTxt}>{label}</Text>
      {perk.locked && !unlocked ? (
        <View style={s.pastelPill}>
          <Icon name="lock-outline" size={12} color={colors.brandText} />
          <Text style={s.pastelTxt}>{t("lock.see_preview")}</Text>
        </View>
      ) : (
        <Icon name="chevron-right" size={20} color={colors.muted} />
      )}
    </Pressable>
  );
}

export default function HomeScreen() {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const qc = useQueryClient();

  const property = useProperty(i18n.language);
  const allPhotos = useAllPhotos();
  const availability = useAvailability();

  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  const [showAllAmenities, setShowAllAmenities] = useState(false);
  const [keyringOpen, setKeyringOpen] = useState(false);
  const [range, setRange] = useState<DateRange>({ start: null, end: null });
  const { unlocked, lock } = useGuestAccess();
  const { isDesktop, isTablet, content } = useLayout();
  // Two columns (booking card on the side) only on computers; tablets get the phone layout, wider and centered.
  const wide = isDesktop;
  const tabletCol = isTablet ? s.tabletCol : null;

  const av = availability.data;
  // "From" price: the lowest nightly price still to come in the calendar (what Google and guests should read).
  // No number until the data arrives, so the static page never shows a made-up price.
  const fromPrice = (() => {
    if (!av) return null;
    const today = new Date().toISOString().slice(0, 10);
    const future = Object.entries(av.prices || {}).filter(([d, p]) => d >= today && p > 0).map(([, p]) => p);
    return future.length ? Math.min(...future) : av.base_price || null;
  })();
  const blocked = useMemo(() => new Set(av?.blocked_dates ?? []), [av]);
  const requestDates = useMemo(() => new Set(av?.request_dates ?? []), [av]);
  const seeAvailability = () =>
    range.start && range.end
      ? router.push({ pathname: "/booking", params: { start: range.start, end: range.end } })
      : router.push("/booking");
  // The calendar sits further down the same card: scroll to it (web); the app opens the booking page.
  const goToCalendar = () =>
    Platform.OS === "web"
      ? document.getElementById("home-calendar-wrap")?.scrollIntoView({ behavior: "smooth", block: "start" })
      : router.push("/booking");
  const amenities = showAllAmenities
    ? property.data?.amenities ?? []
    : (property.data?.amenities ?? []).slice(0, AMENITIES_PREVIEW);
  const onRefresh = () => {
    qc.invalidateQueries({ queryKey: ["property"] });
    qc.invalidateQueries({ queryKey: ["photos"] });
    qc.invalidateQueries({ queryKey: ["gallery-photos"] });
    qc.invalidateQueries({ queryKey: ["availability"] });
  };

  const features: { icon: IconName; label: string; value: number }[] = property.data
    ? [
        { icon: "bed-king-outline", label: t("property.feature_rooms"), value: property.data.rooms },
        { icon: "shower", label: t("property.feature_bathrooms"), value: property.data.bathrooms },
        { icon: "silverware-fork-knife", label: t("property.feature_kitchen"), value: property.data.kitchen },
        { icon: "sofa-outline", label: t("property.feature_living"), value: property.data.living_room },
        { icon: "account-group-outline", label: t("property.feature_max_guests"), value: property.data.max_guests },
      ]
    : [];

  const priceBlock = (
    <>
              <View style={s.priceRow}>
                {fromPrice != null ? (
                  <View>
                    <Text style={s.priceKicker}>{t("booking.from")}</Text>
                    <Text style={s.price}>
                      {euro(fromPrice)}
                      <Text style={s.perNight}> {t("booking.per_night")}</Text>
                    </Text>
                  </View>
                ) : (
                  <View />
                )}
                <View style={s.badge}>
                  <Icon name="tag-outline" size={14} color={colors.onOlive} />
                  <Text style={s.badgeTxt}>{t("home_new.no_fees_badge")}</Text>
                </View>
              </View>
    </>
  );
  const perksBlock = (
    <>
              <Text style={s.perksTitle}>{t("home_new.perks_title")}</Text>
              <View style={[s.codeHero, unlocked && s.codeHeroOn]} testID="home-code-note">
                <View style={s.codeHeroIcon}>
                  <Icon name={unlocked ? "lock-open-variant" : "key-variant"} size={22} color={unlocked ? colors.success : colors.brandPrimary} />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={[s.codeHeroTitle, unlocked && s.onGreen]}>{unlocked ? t("lock.home_unlocked_title") : t("lock.home_code_title")}</Text>
                  <Text style={[s.codeHeroTxt, unlocked && s.onGreenSoft]}>{unlocked ? t("lock.home_unlocked") : t("lock.home_note")}</Text>
                </View>
                {unlocked ? (
                  <Pressable testID="home-lock-logout" onPress={lock} hitSlop={8} accessibilityRole="button" style={s.codeLogout}>
                    <Text style={s.codeLogoutTxt}>{t("lock.logout")}</Text>
                  </Pressable>
                ) : null}
              </View>
              <View style={s.perks}>
                <PerkRow perk={KEYRING} label={t("home_new.perk_keyring")} onPress={() => setKeyringOpen(true)} />
                <View style={s.guide}>
                  <View style={s.guideHead}>
                    <Icon name="compass-outline" size={18} color={colors.olive} />
                    <Text style={s.guideTitle}>{t("home_new.guide_title")}</Text>
                  </View>
                  {unlocked ? null : <Text style={s.guideHint}>{t("lock.home_hint")}</Text>}
                  {GUIDE.map((p) => (
                    <PerkRow key={p.key} perk={p} label={t(`home_new.perk_${p.key}`)} />
                  ))}
                </View>
                <PerkRow perk={ITINERARY} label={t("home_new.perk_itinerary")} />
              </View>
    </>
  );
  const calendarBlock = (
    <>
              <View style={s.calWrap} nativeID="home-calendar-wrap">
                <Text style={s.perksTitle}>{t("home_new.pick_dates")}</Text>
                <DateRangeCalendar blocked={blocked} requestDates={requestDates} minNights={av?.min_nights ?? 6} value={range} onChange={setRange} testID="home-calendar" />
                <RangeHint value={range} onClear={() => setRange({ start: null, end: null })} />
              </View>
              <Button testID="home-book-cta" label={t("home_new.see_availability")} icon="calendar-check" onPress={seeAvailability} />
    </>
  );

  return (
    <View style={s.screen}>
      <Header hideTitleOnWide title={property.data?.name ?? "Appartamento Matteo"} />
      <ScrollView
        testID="home-scroll"
        contentContainerStyle={{ paddingBottom: spacing.xxl }}
        showsVerticalScrollIndicator={false}
        refreshControl={<RefreshControl refreshing={false} onRefresh={onRefresh} tintColor={colors.brandPrimary} />}
      >
        {/* Hero */}
        <View style={wide ? [content, { marginTop: spacing.lg }] : null}>
        <View style={[s.hero, isTablet && s.heroTablet, wide && { height: 460, borderRadius: radius.lg, overflow: "hidden" }]}>
          {/* First thing on screen: load it at once, with no fade, so it shows as early as possible. */}
          {Platform.OS === "web" ? (
            // A plain <img> is already in the page sent by the server, so the photo shows at once.
            React.createElement("img", {
              src: Asset.fromModule(HERO_IMG).uri,
              alt: t("ui.hero_alt"),
              fetchPriority: "high",
              style: { width: "100%", height: "100%", objectFit: "cover", display: "block" },
            })
          ) : (
            <Photo source={HERO_IMG} accessibilityLabel={t("ui.hero_alt")} style={s.heroImg} contentFit="cover" priority="high" />
          )}
          <LinearGradient colors={["rgba(44,42,40,0.1)", "rgba(44,42,40,0.75)"]} style={s.heroOverlay} />
          <View style={[s.heroContent, wide && s.heroContentWide]}>
            <View style={wide ? { paddingHorizontal: 40, paddingRight: 460 } : [tabletCol, isTablet && { paddingHorizontal: spacing.md }]}>
              <Text role="heading" aria-level={1} style={[s.heroTitle, wide && s.heroTitleWide, isTablet && s.heroTitleTablet]}>
                {t("hero.title_line1")} {t("hero.title_line2")}
              </Text>
            </View>
          </View>
        </View>

        </View>
        <View style={wide ? [content, s.wideRow] : [s.body, tabletCol]}>
        <View style={wide ? s.mainCol : null}>
          {/* 1. Prezzo + prenota (telefono: una scheda unica; tablet e computer: vedi colonna destra) */}
          {wide ? null : (
          // no entrance animation on the web: the server already drew this card (seo.home_shell), it must not blink
          <Animated.View entering={Platform.OS === "web" ? undefined : FadeInDown.delay(80)}>
            <Card style={{ marginTop: -spacing.xl }}>
              {priceBlock}
              <Button testID="home-dates-cta" label={t("home_new.pick_dates")} icon="calendar-range" onPress={goToCalendar} />
              <View style={{ height: spacing.md }} />
              {perksBlock}
              {calendarBlock}
            </Card>
          </Animated.View>
          )}
          {wide ? <Card style={{ marginTop: spacing.lg }}>{perksBlock}</Card> : null}

          {/* 2. Foto: la casa prima, poi la galleria */}
          {allPhotos.data.length > 0 ? (
            <View style={s.section} testID="home-photos">
              <SectionTitle title={t("home_new.gallery_title")} />
              <View style={wide ? s.mosaic : null}>
              <Pressable onPress={() => setViewerIndex(0)} testID="gallery-photo-0" accessibilityRole="imagebutton" style={wide ? { flex: 1 } : null}>
                <Photo source={{ uri: imgUri(allPhotos.data[0].data_url, wide ? 640 : 420) }} accessibilityLabel={t("ui.photo_alt", { n: 1 })} style={[s.photoMain, wide && s.photoMainWide]} contentFit="cover" />
              </Pressable>
              <View style={[s.photoGrid, wide && s.photoGridWide]}>
                {allPhotos.data.slice(1, 5).map((p, k) => {
                  const i = k + 1;
                  const rest = allPhotos.data.length - 5;
                  const last = k === 3 && rest > 0;
                  return (
                    <Pressable
                      key={p.id}
                      style={[s.photoCell, wide && s.photoCellWide]}
                      onPress={() => (last ? router.push("/photos") : setViewerIndex(i))}
                      testID={`gallery-photo-${i}`}
                      accessibilityRole="imagebutton"
                    >
                      <Photo source={{ uri: imgUri(p.data_url, 220) }} accessibilityLabel={t("ui.photo_alt", { n: k + 2 })} style={s.photoThumb} contentFit="cover" />
                      {last ? (
                        <View style={s.moreOverlay}>
                          <Text style={s.moreTxt}>+{rest}</Text>
                        </View>
                      ) : null}
                    </Pressable>
                  );
                })}
              </View>
              </View>
              <Pressable testID="home-all-photos" onPress={() => router.push("/photos")} style={s.allPhotosBtn} accessibilityRole="button">
                <Icon name="image-multiple-outline" size={18} color={colors.onSurface} />
                <Text style={s.allPhotosTxt}>{t("home_new.all_photos", { count: allPhotos.data.length })}</Text>
              </Pressable>
            </View>
          ) : null}

          {/* 3. L'appartamento */}
          {property.isLoading ? (
            <Loading />
          ) : (
            <View style={s.section}>
              <SectionTitle kicker={t("home_new.apartment_kicker")} title={property.data?.name ?? ""} />
              <Text style={s.desc} numberOfLines={showAllAmenities ? undefined : 4}>{property.data?.description}</Text>
              <View style={s.features}>
                {features.map((f) => (
                  <View key={f.label} style={s.feature}>
                    <Icon name={f.icon} size={22} color={colors.olive} />
                    <Text style={s.featureVal}>{f.value}</Text>
                    <Text style={s.featureLabel}>{f.label}</Text>
                  </View>
                ))}
              </View>
              <View style={s.amenities}>
                {amenities.map((a) => (
                  <View key={a} style={s.amenityChip}>
                    <Icon name="check-circle-outline" size={14} color={colors.olive} />
                    <Text style={s.amenityTxt}>{a}</Text>
                  </View>
                ))}
              </View>
              {(property.data?.amenities.length ?? 0) > AMENITIES_PREVIEW ? (
                <Pressable testID="home-amenities-toggle" onPress={() => setShowAllAmenities((v) => !v)} style={s.linkBtn}>
                  <Text style={s.linkTxt}>
                    {showAllAmenities
                      ? t("home_new.less")
                      : t("home_new.all_amenities", { count: property.data?.amenities.length ?? 0 })}
                  </Text>
                  <Icon name={showAllAmenities ? "chevron-up" : "chevron-down"} size={18} color={colors.brandPrimary} />
                </Pressable>
              ) : null}
            </View>
          )}

          {/* 4. Recensioni */}
          <BookingReviews />

        </View>
        {wide ? (
          <View style={[s.sideCol, { width: 400 }]}>
            <Card style={s.sideCard}>
              {priceBlock}
              {calendarBlock}
            </Card>
          </View>
        ) : null}
        </View>
      </ScrollView>

      {/* Festival popup */}
      <Modal visible={keyringOpen} transparent animationType="fade" onRequestClose={() => setKeyringOpen(false)}>
        <Pressable style={s.kBackdrop} onPress={() => setKeyringOpen(false)} testID="keyring-backdrop">
          <Pressable style={s.kSheet} onPress={() => {}}>
            {KEYRING_PHOTO ? (
              <Photo source={KEYRING_PHOTO} accessibilityLabel={t("ui.keyring_alt")} style={s.kPhoto} contentFit="cover" />
            ) : (
              <View style={[s.kPhoto, s.kPlaceholder]}>
                <Icon name="key-chain-variant" size={48} color={colors.brandPrimary} />
                <Text style={s.kSoon}>{t("home_new.keyring_photo_soon")}</Text>
              </View>
            )}
            <View style={{ padding: spacing.md, gap: spacing.sm }}>
              <Text style={s.kTitle}>{t("souvenir.title")}</Text>
              <Text style={s.kTxt}>{t("souvenir.description")}</Text>
              <Text style={s.kNote}>{t("souvenir.gift_note")}</Text>
              <Button testID="keyring-close" label={t("home_new.close")} variant="outline" onPress={() => setKeyringOpen(false)} />
            </View>
          </Pressable>
        </Pressable>
      </Modal>
      <PhotoViewer
        photos={allPhotos.data.map((p) => ({ id: p.id, uri: imgUri(p.data_url, 1000) }))}
        index={viewerIndex}
        onClose={() => setViewerIndex(null)}
      />
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  festBackdrop: { flex: 1, backgroundColor: "rgba(44,42,40,0.5)", justifyContent: "center", padding: spacing.lg },
  festSheet: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: spacing.lg, maxHeight: "80%" },
  festItem: { marginBottom: spacing.md, gap: spacing.sm },
  festHead: { flexDirection: "row", gap: spacing.sm, alignItems: "center" },
  fpGlyph: { fontSize: 30 },
  fpName: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading, lineHeight: 21 },
  festMetaRow: { flexDirection: "row", alignItems: "center", gap: 4, marginTop: 2 },
  festPlace: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  festDateBox: { flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: c.terracottaSoft, paddingHorizontal: spacing.sm, paddingVertical: 7, borderRadius: radius.md, alignSelf: "flex-start" },
  festDateTxt: { color: c.brandText, fontSize: 13, fontWeight: "700", fontFamily: fonts.body },
  festDesc: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  festCuriosity: { flexDirection: "row", gap: 6, backgroundColor: c.surfaceTertiary, padding: spacing.sm, borderRadius: radius.md },
  festNote: { color: c.warning, fontSize: 12, lineHeight: 17, fontFamily: fonts.body },
  festCuriosityTxt: { color: c.onSurfaceSecondary, fontSize: 13, lineHeight: 18, flex: 1, fontStyle: "italic", fontFamily: fonts.body },
  hero: { height: 340, backgroundColor: c.surfaceInverse },
  heroContentWide: { left: 0, right: 0, bottom: 48 },
  heroTitleWide: { fontSize: 64, lineHeight: 68 },
  heroTitleTablet: { fontSize: 52, lineHeight: 56 },
  heroTablet: { height: 440 },
  tabletCol: { width: "100%", maxWidth: 760, alignSelf: "center" },
  wideRow: { flexDirection: "row", alignItems: "flex-start", gap: 32 },
  mainCol: { flex: 1, minWidth: 0 },
  sideCol: { marginTop: -140, position: "sticky" as "relative", top: 16 },
  sideCard: { boxShadow: "0 12px 40px rgba(44, 42, 40, 0.14)" },
  mosaic: { flexDirection: "row", gap: spacing.sm, height: 420, overflow: "hidden" },
  photoMainWide: { aspectRatio: undefined, height: "100%" },
  photoGridWide: { flex: 1, marginTop: 0 },
  // 40% basis: two per row even when the column is narrow (tablet); 48% plus the gap wrapped to one per row
  photoCellWide: { aspectRatio: undefined, height: 206, flexBasis: "40%" },
  heroImg: { width: "100%", height: "100%" },
  heroOverlay: { position: "absolute", left: 0, right: 0, bottom: 0, top: 0 },
  heroContent: { position: "absolute", left: spacing.md, right: spacing.md, bottom: spacing.xl },
  heroTitle: { color: "#FFFFFF", fontSize: 42, fontFamily: fonts.heading, lineHeight: 44 },
  body: { paddingHorizontal: spacing.md },
  priceRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginBottom: spacing.md },
  priceKicker: { color: c.muted, fontSize: 13, fontFamily: fonts.body },
  price: { color: c.onSurface, fontSize: 30, fontFamily: fonts.heading },
  perNight: { fontSize: 14, color: c.muted, fontFamily: fonts.body },
  badge: { flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: c.olive, paddingHorizontal: 12, paddingVertical: 6, borderRadius: radius.pill },
  badgeTxt: { color: c.onOlive, fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  section: { marginTop: spacing.xl },
  desc: { color: c.onSurfaceSecondary, fontSize: 15, lineHeight: 23, fontFamily: fonts.body },
  features: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginTop: spacing.md },
  feature: {
    alignItems: "center",
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.md,
    paddingVertical: spacing.md,
    borderWidth: 1,
    borderColor: c.border,
    flexGrow: 1,
    minWidth: 90,
    gap: 2,
  },
  featureVal: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading, marginTop: 4 },
  featureLabel: { color: c.muted, fontSize: 12, fontFamily: fonts.body, textAlign: "center" },
  amenities: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginTop: spacing.md },
  amenityChip: { flexDirection: "row", alignItems: "center", gap: 5, backgroundColor: c.surfaceTertiary, paddingHorizontal: 12, paddingVertical: 8, borderRadius: radius.pill },
  amenityTxt: { color: c.onSurfaceTertiary, fontSize: 13, fontFamily: fonts.body },
  photoMain: { width: "100%", aspectRatio: 4 / 3, borderRadius: radius.lg, backgroundColor: c.surfaceTertiary },
  photoGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginTop: spacing.sm },
  photoCell: { flexBasis: "48%", flexGrow: 1, aspectRatio: 4 / 3, borderRadius: radius.md, overflow: "hidden", backgroundColor: c.surfaceTertiary },
  photoThumb: { width: "100%", height: "100%" },
  moreOverlay: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0, backgroundColor: "rgba(28,26,24,0.55)", alignItems: "center", justifyContent: "center" },
  moreTxt: { color: "#FFFFFF", fontSize: 26, fontFamily: fonts.heading },
  allPhotosBtn: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8, marginTop: spacing.sm, paddingVertical: 12, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  allPhotosTxt: { color: c.onSurface, fontSize: 15, fontWeight: "600", fontFamily: fonts.body },
  galleryImg: { width: 240, height: 170, borderRadius: radius.md, backgroundColor: c.surfaceTertiary },
  help: { color: c.muted, fontSize: 13, marginBottom: spacing.sm, fontFamily: fonts.body },
  legend: { flexDirection: "row", gap: spacing.lg, marginTop: spacing.sm, paddingHorizontal: spacing.sm, paddingBottom: 4 },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 6 },
  legendDot: { width: 12, height: 12, borderRadius: 6 },
  legendTxt: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  mapCta: { height: 200, borderRadius: radius.lg, overflow: "hidden" },
  mapCtaImg: { width: "100%", height: "100%" },
  foodCta: { flexDirection: "row", alignItems: "center", gap: spacing.md, backgroundColor: c.brandPrimary, borderRadius: radius.lg, padding: spacing.md },
  foodGlyphs: { width: 56, height: 56, borderRadius: radius.md, backgroundColor: "rgba(255,255,255,0.18)", alignItems: "center", justifyContent: "center", flexDirection: "row", flexWrap: "wrap" },
  foodGlyph: { fontSize: 18 },
  foodKicker: { color: "rgba(255,255,255,0.85)", fontSize: 12, letterSpacing: 2, fontFamily: fonts.body },
  foodTitle: { color: "#fff", fontSize: 19, fontFamily: fonts.heading, marginTop: 2 },
  foodSub: { color: "rgba(255,255,255,0.85)", fontSize: 12, fontFamily: fonts.body, marginTop: 2 },
  festRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, padding: spacing.sm },
  festGlyph: { fontSize: 24, width: 40, height: 40, textAlign: "center", lineHeight: 40, backgroundColor: c.surfaceTertiary, borderRadius: radius.sm, overflow: "hidden" },
  festName: { color: c.onSurface, fontSize: 14, fontFamily: fonts.heading },
  festMeta: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginTop: 1 },
  miniCta: { flex: 1, backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, padding: spacing.md, gap: 4 },
  miniCtaTitle: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading, marginTop: 4 },
  miniCtaSub: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  mapCtaOverlay: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0 },
  mapCtaContent: { position: "absolute", left: spacing.md, right: spacing.md, bottom: spacing.md, gap: spacing.sm },
  mapCtaKicker: { color: "rgba(255,255,255,0.85)", fontSize: 12, letterSpacing: 2, fontFamily: fonts.body },
  mapCtaTitle: { color: "#FFFFFF", fontSize: 24, fontFamily: fonts.heading, lineHeight: 27 },
  mapCtaBtn: { alignSelf: "flex-start", backgroundColor: "#FFFFFF", paddingHorizontal: spacing.md, paddingVertical: 10, borderRadius: radius.pill },
  mapCtaBtnTxt: { color: c.onSurface, fontWeight: "600", fontFamily: fonts.body },
  previewPill: { flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: c.success, paddingHorizontal: 9, paddingVertical: 5, borderRadius: radius.pill },
  previewTxt: { color: "#FFFFFF", fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  pastelPill: { flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: c.terracottaSoft, paddingHorizontal: 9, paddingVertical: 4, borderRadius: radius.pill },
  pastelTxt: { color: c.brandText, fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  calWrap: { borderTopWidth: 1, borderTopColor: c.border, paddingTop: spacing.md, marginBottom: spacing.md },
  codeHero: { flexDirection: "row", gap: spacing.sm, alignItems: "center", backgroundColor: c.terracottaSoft, borderWidth: 1.5, borderColor: c.brandPrimary, borderRadius: radius.lg, padding: spacing.md, marginBottom: spacing.md },
  codeHeroOn: { backgroundColor: c.success, borderColor: c.success },
  onGreen: { color: "#FFFFFF" },
  onGreenSoft: { color: "rgba(255,255,255,0.92)" },
  guideHint: { color: c.onSurfaceSecondary, fontSize: 13, lineHeight: 18, fontFamily: fonts.body },
  codeLogout: { paddingHorizontal: 10, paddingVertical: 5, borderRadius: radius.pill, borderWidth: 1, borderColor: "rgba(255,255,255,0.7)" },
  codeLogoutTxt: { color: "#FFFFFF", fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  codeHeroIcon: { width: 42, height: 42, borderRadius: 21, backgroundColor: "#FFFFFF", alignItems: "center", justifyContent: "center" },
  codeHeroTitle: { color: c.brandText, fontSize: 17, fontFamily: fonts.heading },
  codeHeroTxt: { color: c.onSurface, fontSize: 13, lineHeight: 18, fontFamily: fonts.body, marginTop: 2 },
  kBackdrop: { flex: 1, backgroundColor: "rgba(28,26,24,0.6)", justifyContent: "center", padding: spacing.lg },
  kSheet: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, overflow: "hidden", maxWidth: 480, width: "100%", alignSelf: "center" },
  kPhoto: { width: "100%", aspectRatio: 4 / 3 },
  kPlaceholder: { backgroundColor: c.terracottaSoft, alignItems: "center", justifyContent: "center", gap: 8 },
  kSoon: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body },
  kTitle: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading },
  kTxt: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  kNote: { color: c.brandText, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  codeNote: { flexDirection: "row", gap: spacing.sm, alignItems: "flex-start", backgroundColor: c.terracottaSoft, borderRadius: radius.md, padding: spacing.sm, marginBottom: spacing.md },
  codeNoteTxt: { flex: 1, color: c.onSurface, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  perksTitle: { color: c.onSurface, fontSize: 15, fontWeight: "700", fontFamily: fonts.body, marginBottom: spacing.sm },
  perks: { gap: 10, marginBottom: spacing.md },
  perk: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: 2 },
  perkIcon: { width: 32, height: 32, borderRadius: 16, backgroundColor: c.terracottaSoft, alignItems: "center", justifyContent: "center" },
  guide: { gap: 10, padding: spacing.sm, borderRadius: radius.md, backgroundColor: c.surfaceTertiary },
  guideHead: { flexDirection: "row", alignItems: "center", gap: 6 },
  guideTitle: { color: c.onSurface, fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
  perkTxt: { flex: 1, color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 19, fontFamily: fonts.body },
  services: { gap: spacing.sm },
  service: { flexDirection: "row", alignItems: "center", gap: spacing.md, backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, padding: spacing.md },
  serviceIcon: { width: 44, height: 44, borderRadius: 22, backgroundColor: c.terracottaSoft, alignItems: "center", justifyContent: "center" },
  serviceTitle: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading },
  serviceSub: { color: c.onSurfaceSecondary, fontSize: 13, lineHeight: 18, fontFamily: fonts.body, marginTop: 2 },
  linkBtn: { flexDirection: "row", alignItems: "center", gap: 4, alignSelf: "flex-start", marginTop: spacing.sm, paddingVertical: 6 },
  linkTxt: { color: c.brandText, fontSize: 14, fontWeight: "600", fontFamily: fonts.body },
  tiles: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  tile: { flexBasis: "47%", flexGrow: 1, backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, padding: spacing.md, gap: 4, minHeight: 120 },
  tileGlyph: { fontSize: 28 },
  tileTitle: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading, marginTop: 2 },
  tileSub: { color: c.muted, fontSize: 12, lineHeight: 16, fontFamily: fonts.body },
  endCard: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, padding: spacing.lg, gap: spacing.sm },
  endTitle: { color: c.onSurface, fontSize: 22, fontFamily: fonts.heading, textAlign: "center" },
  endSub: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body, textAlign: "center", marginBottom: spacing.sm },
  waBtn: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8, paddingVertical: 12, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border },
  waTxt: { color: c.onSurface, fontSize: 15, fontWeight: "600", fontFamily: fonts.body },
}));
