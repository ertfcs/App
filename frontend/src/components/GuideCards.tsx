import React from "react";
import { View, Text, Pressable, Linking } from "react-native";
import { Photo } from "./Photo";
import { useTranslation } from "react-i18next";

import { Icon, IconName } from "@/src/components/Icon";
import { DetailsToggle } from "@/src/components/DetailsToggle";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { analyzeBeach, type Beach } from "@/src/lib/beaches";
import { beachText, type BeachLink } from "@/src/lib/beachData";
import { useItinerary } from "@/src/lib/itinerary";
import { router } from "expo-router";
import { localizeDish, type MergedDish } from "@/src/lib/dishes";
import { useFavorites } from "@/src/lib/favorites";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/src/lib/api";
import { usePois } from "@/src/lib/queries";
import { useHydrated } from "@/src/lib/layout";

export type BathingState = "open" | "ban" | "ban_part" | "ban_near";
/** Bathing status of every beach, one request for the whole list (data from the Ministry, cached on the server). */
export function useBathingSummary(enabled: boolean) {
  return useQuery({
    queryKey: ["bathing-summary"],
    queryFn: async () => (await api.get<Record<string, { state: BathingState; quality: string }>>("/beaches/bathing-summary")).data,
    staleTime: 30 * 60 * 1000,
    enabled,
  }).data;
}

/** "A pagamento — A pagamento in piazza…" reads twice: when the note already opens with the label, show the note alone. */
function parkingValue(label: string, info?: string): string {
  const i = (info || "").trim();
  if (!i) return label;
  return i.toLowerCase().startsWith(label.toLowerCase()) ? i : `${label} — ${i}`;
}

function useZonePoi(zone?: string) {
  const pois = usePois();
  return zone ? pois.data?.find((p) => p.id === zone) : undefined;
}

function BathingLine({ state, quality }: { state: BathingState; quality: string }) {
  const { t } = useTranslation();
  const { colors } = useTheme();
  const s = useStyles();
  if (!useHydrated()) return null;
  const ban = state !== "open";
  const text = ban ? `⛔ ${t(`ui.bathing.line_${state}`)}` : `🌊 ${t("ui.bathing.quality")}: ${t(`ui.bathing.q_${quality}`)}`;
  return <Text testID="bathing-line" style={[s.bathLine, { color: ban ? colors.error : colors.success }]}>{text}</Text>;
}

// Food and beach cards with the same look as the attraction cards (PlaceCard).

type Badge = { text: string; kind?: "light" | "star" };
// essential: still shown on a compact list card that opens its own page (the rest is on that page)
type Row = { icon: string; label: string; value?: React.ReactNode; essential?: boolean };

function GuideCard(props: {
  testID: string;
  image?: { uri: string } | number;
  credit?: string;
  placeholderIcon?: IconName;
  placeholderEmoji?: string;
  badges: Badge[];
  status?: { text: string; color: string };
  title: string;
  sub?: string;
  desc?: string;
  rows?: Row[];
  extra?: React.ReactNode;
  tip?: { title: string; text: string };
  actions: React.ReactNode;
  /** Opens the item's own page when the photo or the title is tapped. */
  onOpen?: () => void;
  /** Short line under the subtitle (e.g. bathing status). */
  note?: React.ReactNode;
  /** Shown with rows and tip, hidden while a compact card is closed. */
  details?: React.ReactNode;
  /** Long lists: description cut to 3 lines; rows/details/tip behind "Show all details",
   *  or only on the item's own page when the card opens one (onOpen). */
  compact?: boolean;
}) {
  const s = useStyles();
  const { colors } = useTheme();
  const [open, setOpen] = React.useState(false);
  const shut = !!props.compact && !open;
  const rows = (props.rows ?? []).filter((r) => r.value);
  const hasMore = rows.length > 0 || !!props.details || !!props.tip;
  const Photo_ = props.onOpen ? Pressable : View;
  return (
    <View style={s.card} testID={props.testID}>
      <Photo_ style={s.photo} {...(props.onOpen ? { onPress: props.onOpen, accessibilityRole: "link" as const, accessibilityLabel: props.title, testID: `${props.testID}-open` } : {})}>
        {props.image ? (
          <Photo source={props.image} accessibilityLabel={props.title} style={s.photoImg} contentFit="cover" />
        ) : (
          <View style={[s.photoImg, s.noPhoto]}>
            {props.placeholderEmoji ? (
              <Text style={{ fontSize: 48 }}>{props.placeholderEmoji}</Text>
            ) : (
              <Icon name={props.placeholderIcon ?? "image-outline"} size={44} color={colors.muted} />
            )}
          </View>
        )}
        <View style={s.badges}>
          {props.badges.map((b) => (
            <Text key={b.text} style={[s.badge, b.kind === "light" && s.badgeLight, b.kind === "star" && s.badgeStar]}>
              {b.text}
            </Text>
          ))}
        </View>
      </Photo_>
      <View style={s.body}>
        {props.status ? (
          <Text style={[s.status, { color: props.status.color, backgroundColor: props.status.color + "1F" }]}>{props.status.text}</Text>
        ) : null}
        {props.onOpen ? (
          <Pressable onPress={props.onOpen} accessibilityRole="link">
            <Text style={[s.title, s.titleLink]}>{props.title}</Text>
          </Pressable>
        ) : (
          <Text style={s.title}>{props.title}</Text>
        )}
        {props.sub ? <Text style={s.sub}>{props.sub}</Text> : null}
        {props.note}
        {props.desc ? <Text style={s.desc} numberOfLines={shut ? 3 : undefined}>{props.desc}</Text> : null}
        {props.compact && hasMore && !props.onOpen ? <DetailsToggle open={open} onToggle={() => setOpen((v) => !v)} testID={`${props.testID}-details`} /> : null}
        {(shut ? rows.filter((r) => r.essential) : rows).length ? (
          <View style={s.box}>
            {(shut ? rows.filter((r) => r.essential) : rows).map((r) => (
              <Text key={r.label} style={s.row}>
                <Text style={s.rowLabel}>
                  {r.icon} {r.label}:{" "}
                </Text>
                {r.value}
              </Text>
            ))}
          </View>
        ) : null}
        {shut ? null : props.details}
        {props.extra}
        {(!shut || props.onOpen) && props.tip ? (
          <Text style={s.tip}>
            <Text style={s.tipTitle}>💡 {props.tip.title} </Text>
            {props.tip.text}
          </Text>
        ) : null}
        <View style={s.actions}>{props.actions}</View>
      </View>
    </View>
  );
}

// ---------------- food
export function DishCard({ dish: raw, image, credit, compact }: { dish: MergedDish; image?: { uri: string } | number; credit?: string; compact?: boolean }) {
  const { t, i18n } = useTranslation();
  const dish = localizeDish(raw, i18n.language);
  const s = useStyles();
  const { colors } = useTheme();
  const { isFav, toggle } = useFavorites();
  const fav = isFav(dish.id);
  return (
    <GuideCard
      testID={`dish-${dish.id}`}
      image={image}
      credit={credit}
      placeholderEmoji={dish.icon}
      badges={[]}
      title={dish.name}
      sub={dish.region}
      desc={dish.description}
      compact={compact}
      details={
        dish.ingredients?.length ? (
          <View style={{ gap: 6 }}>
            <Text style={s.rowLabel}>{t("ui.ex.ingredients")}</Text>
            <View style={s.chips}>
              {dish.ingredients.map((i) => (
                <Text key={i} style={s.chip}>
                  {i}
                </Text>
              ))}
            </View>
          </View>
        ) : null
      }
      tip={dish.funFact ? { title: t("ui.ex.did_you_know"), text: dish.funFact } : undefined}
      actions={
        <Pressable
          testID={`fav-${dish.id}`}
          onPress={() => toggle(dish.id)}
          style={({ pressed }) => [s.mainBtn, fav && s.mainBtnOn, pressed && { opacity: 0.85 }]}
          accessibilityRole="button"
        >
          <Icon name={fav ? "heart" : "heart-outline"} size={18} color={fav ? colors.brandPrimary : "#FFFFFF"} />
          <Text style={[s.mainTxt, fav && { color: colors.brandPrimary }]}>{fav ? t("ui.dish.in_favorites") : t("ui.dish.add_favorite")}</Text>
        </Pressable>
      }
    />
  );
}

// ---------------- beaches
export function BeachCard({
  beach,
  windName,
  wave,
  image,
  credit,
  extra,
  link,
  openable,
}: {
  beach: Beach & { zone?: string };
  windName: string;
  /** Wave height (m) in the beach's zone, when known. */
  wave?: number | null;
  image?: number | { uri: string };
  credit?: string;
  extra?: { desc?: string; howTo?: string; tip?: string; mustSee?: boolean };
  /** Linked attraction: "Discover the place", itinerary button and its photo when the beach has none. */
  link?: BeachLink;
  /** In the beach list: photo and name open the beach page; adds the bathing line and button. */
  openable?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const itin = useItinerary();
  const bathing = useBathingSummary(true)?.[beach.id];
  const zonePoi = useZonePoi(openable ? beach.zone : undefined); // the beach page has its own "Part of" box
  const openBeach = () => router.push({ pathname: "/beach/[id]", params: { id: beach.id } });
  if (!image && link?.photo) {
    image = { uri: link.photo.uri };
    credit = link.photo.credit;
  }
  const itinId = link?.itinPoi?.id;
  const added = itinId ? itin.has(itinId) : false;
  const bl = beachText(beach, i18n.language);
  const st = windName ? analyzeBeach(beach, windName, wave, bathing?.state) : "neutral";
  const status =
    st === "recommended"
      ? { text: t("ui.ex.rec_today"), color: colors.success }
      : st === "avoid"
        ? { text: t("ui.ex.avoid_today"), color: colors.error }
        : { text: t("ui.ex.neutral_today"), color: colors.muted };
  const parking =
    beach.parking_type === "free" ? t("ui.beaches.pk_free") : beach.parking_type === "paid" ? t("ui.beaches.pk_paid") : t("ui.beaches.pk_mixed");
  const services = [
    beach.kids && t("ui.beaches.chip_kids"),
    beach.lidi && t("ui.beaches.chip_lidi"),
    beach.snorkel && t("ui.beaches.chip_snorkel"),
  ].filter(Boolean) as string[];
  const badges: Badge[] = [{ text: beach.location }, { text: `🏖️ ${bl.type}`, kind: "light" }];
  if (extra?.mustSee) badges.push({ text: t("ui.ex.must"), kind: "star" });
  return (
    <GuideCard
      testID={`beach-${beach.id}`}
      image={image}
      credit={credit}
      placeholderIcon="beach"
      badges={badges}
      status={windName ? status : undefined}
      title={beach.name.replace(/\s*\(.*\)$/, "")}
      sub={`${beach.location} (${beach.prov}) · ${beach.time} · ${beach.dist}`}
      desc={extra?.desc ? `${bl.desc} ${extra.desc}` : bl.desc}
      onOpen={openable ? openBeach : undefined}
      compact={openable}
      note={openable && bathing ? <BathingLine state={bathing.state} quality={bathing.quality} /> : null}
      rows={[
        { icon: "🧗", label: t("ui.ex.access"), value: bl.access, essential: true },
        { icon: "🌊", label: t("ui.ex.seabed"), value: bl.seabed, essential: true },
        { icon: "👥", label: t("ui.ex.crowd"), value: bl.crowd },
        { icon: "🍹", label: t("ui.ex.food"), value: bl.food },
        { icon: "✅", label: t("ui.beaches.services"), value: services.join(" · "), essential: true },
        { icon: "🅿️", label: t("ui.ex.parking"), value: parkingValue(parking, bl.parking_info), essential: true },
        { icon: "🚗", label: t("ui.place.how_to"), value: extra?.howTo },
      ]}
      tip={extra?.tip ? { title: t("ui.ex.tip"), text: extra.tip } : bl.tips ? { title: t("ui.place.note"), text: bl.tips } : undefined}
      extra={
        <>
        {zonePoi ? (
          <Pressable
            testID={`beach-zone-${beach.id}`}
            onPress={() => router.push({ pathname: "/place/[id]", params: { id: zonePoi.id } })}
            style={({ pressed }) => [s.placeLink, pressed && { opacity: 0.8 }]}
            accessibilityRole="link"
          >
            <Icon name="map-marker-radius-outline" size={20} color={colors.brandText} />
            <Text style={s.placeLinkTxt}>{t("ui.zone.part_of")}: {zonePoi.name}</Text>
            <Icon name="chevron-right" size={18} color={colors.brandText} />
          </Pressable>
        ) : null}
        {openable ? (
          <Pressable
            testID={`beach-bathing-${beach.id}`}
            onPress={openBeach}
            style={({ pressed }) => [s.placeLink, s.seaLink, pressed && { opacity: 0.8 }]}
            accessibilityRole="link"
          >
            <Icon name="waves" size={20} color={colors.brandText} />
            <Text style={s.placeLinkTxt}>{t("ui.bathing.button")}</Text>
            <Icon name="chevron-right" size={18} color={colors.brandText} />
          </Pressable>
        ) : null}
        {link?.place ? (
          <Pressable
            testID={`beach-place-${beach.id}`}
            onPress={() => router.push({ pathname: "/place/[id]", params: { id: link.place!.id } })}
            style={({ pressed }) => [s.placeLink, pressed && { opacity: 0.8 }]}
            accessibilityRole="link"
          >
            <Icon name="map-marker-star-outline" size={20} color={colors.brandText} />
            <Text style={s.placeLinkTxt}>{t("ui.beaches.discover_place")}</Text>
            <Icon name="chevron-right" size={18} color={colors.brandText} />
          </Pressable>
        ) : null}
        </>
      }
      actions={
        <>
        {itinId ? (
          <Pressable
            testID={`beach-add-${beach.id}`}
            onPress={() => itin.toggle(itinId)}
            style={({ pressed }) => [s.mainBtn, s.oliveBtn, added && s.oliveBtnOn, pressed && { opacity: 0.85 }]}
            accessibilityRole="button"
          >
            <Icon name={added ? "check" : "calendar-plus"} size={18} color={added ? colors.olive : "#FFFFFF"} />
            <Text style={[s.mainTxt, added && { color: colors.olive }]}>{added ? t("ui.ex.added") : t("ui.place.add")}</Text>
          </Pressable>
        ) : null}
        <Pressable
          testID={`beach-dir-${beach.id}`}
          onPress={() =>
            Linking.openURL(`https://www.google.com/maps/dir/?api=1&origin=Trappeto,PA&destination=${beach.lat},${beach.lng}`).catch(() => {})
          }
          style={({ pressed }) => [s.mainBtn, pressed && { opacity: 0.85 }]}
          accessibilityRole="link"
        >
          <Icon name="directions" size={18} color="#FFFFFF" />
          <Text style={s.mainTxt}>{t("ui.beaches.take_me")}</Text>
        </Pressable>
        </>
      }
    />
  );
}

const useStyles = makeStyles((c) => ({
  card: { flex: 1, backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, overflow: "hidden" },
  photo: { width: "100%", aspectRatio: 16 / 9, backgroundColor: c.surfaceTertiary },
  photoImg: { width: "100%", height: "100%" },
  noPhoto: { alignItems: "center", justifyContent: "center", backgroundColor: c.surfaceTertiary },
  badges: { position: "absolute", top: 10, left: 10, right: 10, flexDirection: "row", flexWrap: "wrap", gap: 6 },
  badge: { overflow: "hidden", fontSize: 12, fontWeight: "700", fontFamily: fonts.body, color: "#FFFFFF", backgroundColor: "rgba(28,26,24,0.82)", paddingHorizontal: 9, paddingVertical: 3, borderRadius: radius.pill },
  badgeLight: { backgroundColor: "rgba(255,255,255,0.93)", color: "#2C2A28" },
  badgeStar: { backgroundColor: "#9A5238", marginLeft: "auto" },
  body: { padding: 14, gap: 8, flexGrow: 1 },
  status: { alignSelf: "flex-start", overflow: "hidden", fontSize: 12, fontWeight: "700", fontFamily: fonts.body, paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill },
  title: { color: c.onSurface, fontSize: 18, lineHeight: 22, fontFamily: fonts.heading },
  sub: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginTop: -5 },
  desc: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  box: { gap: 5, padding: 10, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceTertiary },
  row: { color: c.onSurfaceSecondary, fontSize: 13, lineHeight: 18, fontFamily: fonts.body },
  rowLabel: { color: c.onSurface, fontWeight: "700", fontSize: 13, fontFamily: fonts.body },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  chip: { overflow: "hidden", color: "#4E5E40", backgroundColor: c.olive + "14", fontSize: 12, fontWeight: "500", fontFamily: fonts.body, paddingHorizontal: 8, paddingVertical: 3, borderRadius: radius.pill },
  tip: { color: c.onSurface, fontSize: 13, lineHeight: 18, fontFamily: fonts.body, backgroundColor: c.terracottaSoft, padding: 10, borderRadius: radius.md, overflow: "hidden" },
  tipTitle: { color: c.brandText, fontWeight: "700" },
  actions: { flexDirection: "row", gap: spacing.sm, marginTop: "auto", paddingTop: 4 },
  mainBtn: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8, paddingVertical: 10, borderRadius: radius.md, backgroundColor: c.brandPrimary, borderWidth: 1, borderColor: c.brandPrimary },
  mainBtnOn: { backgroundColor: c.surfaceSecondary },
  oliveBtn: { backgroundColor: c.olive, borderColor: c.olive },
  oliveBtnOn: { backgroundColor: c.surfaceSecondary },
  placeLink: { flexDirection: "row", alignItems: "center", gap: 8, padding: 10, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, backgroundColor: c.terracottaSoft },
  seaLink: { marginTop: 8 },
  bathLine: { fontSize: 13, fontWeight: "700", fontFamily: fonts.body, marginTop: 2 },
  titleLink: { textDecorationLine: "underline", textDecorationColor: c.border },
  placeLinkTxt: { flex: 1, color: c.brandText, fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
  mainTxt: { color: "#FFFFFF", fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
}));
