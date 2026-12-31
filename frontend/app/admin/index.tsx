import React, { useEffect } from "react";
import { View, Text, ScrollView, Pressable, RefreshControl } from "react-native";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Loading } from "@/src/components/ui";
import { Icon, IconName } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";

export default function AdminDashboard() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, role, loading, logout } = useAuth();
  const isMarketing = role === "marketing";
  const qc = useQueryClient();

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const stats = useQuery({
    queryKey: ["admin-stats"],
    enabled: !!token && !isMarketing,
    queryFn: async () => (await api.get("/admin/stats")).data,
  });

  if (loading || !token) return <Loading />;

  const st = stats.data;

  const kpis: { icon: IconName; label: string; value: string | number; tint: string }[] = [
    { icon: "email-fast-outline", label: "In attesa", value: st?.pending_bookings ?? 0, tint: colors.warning },
    { icon: "check-decagram", label: "Approvate", value: st?.approved_bookings ?? 0, tint: colors.success },
    { icon: "eye-outline", label: "Visite", value: st?.total_visits ?? 0, tint: colors.info },
    { icon: "trending-up", label: "Conversione", value: `${st?.conversion_rate ?? 0}%`, tint: colors.brandPrimary },
  ];

  const sections: { title: string; tiles: { icon: IconName; label: string; desc: string; route: string }[] }[] = [
    {
      title: "Prenotazioni & resoconti",
      tiles: [
        { icon: "calendar-multiple-check", label: "Prenotazioni", desc: "Approva o rifiuta richieste", route: "/admin/bookings" },
        { icon: "plus-box-outline", label: "Prenotazione manuale", desc: "Inserisci una prenotazione a mano", route: "/admin/manual-booking" },
        { icon: "chart-box-outline", label: "Statistiche", desc: "Visite, conversioni, sorgenti", route: "/admin/stats" },
        { icon: "map-search-outline", label: "Itinerari degli ospiti", desc: "Luoghi più scelti e itinerari per soggiorno", route: "/admin/guest-itineraries" },
        { icon: "calculator-variant-outline", label: "Contabilità", desc: "Lordo, netto e trattenute", route: "/admin/accounting" },
      ],
    },
    {
      title: "Il tuo alloggio",
      tiles: [
        { icon: "home-edit-outline", label: "La casa", desc: "Camere, descrizione e servizi", route: "/admin/house" },
        { icon: "cash-multiple", label: "Prezzi & Calendario", desc: "Tariffe e disponibilità", route: "/admin/prices" },
        { icon: "percent-outline", label: "Costi & tariffe", desc: "Commissioni Booking.com", route: "/admin/commissions" },
        { icon: "book-open-variant", label: "Manuale ospiti", desc: "Testi della casa, link e QR per gli ospiti", route: "/admin/manual" },
        { icon: "ticket-percent-outline", label: "Codici sconto e accesso", desc: "Sconti e accesso ospiti con data e ora", route: "/admin/discounts" },
        { icon: "image-multiple-outline", label: "Foto", desc: "Galleria pubblica e privata", route: "/admin/photos" },
        { icon: "silverware-fork-knife", label: "Guida culinaria", desc: "Piatti: foto, descrizione, ingredienti, curiosità", route: "/admin/food" },
        { icon: "beach", label: "Spiagge", desc: "Foto, descrizione, servizi, parcheggio, venti", route: "/admin/beaches" },
        { icon: "map-marker-multiple", label: "Attrazioni", desc: "Schede, foto, informazioni da verificare", route: "/admin/map-pois" },
        { icon: "clipboard-check-outline", label: "Verifiche prezzi e orari", desc: "Cantine, attrazioni e spiagge: cosa è cambiato", route: "/admin/verifiche" },
      ],
    },
    {
      title: "Carmelo · assistente",
      tiles: [
        { icon: "comment-question-outline", label: "Domande ospiti", desc: "Messaggi ricevuti", route: "/admin/questions" },
        { icon: "frequently-asked-questions", label: "FAQ", desc: "Domande frequenti", route: "/admin/faqs" },
        { icon: "robot-happy-outline", label: "Carmelo IA", desc: "Chat, itinerari, PDF, adatta file", route: "/admin/carmelo" },
        { icon: "book-open-page-variant-outline", label: "Itinerari pronti", desc: "Libreria pubblica + PDF", route: "/admin/itineraries" },
      ],
    },
    {
      title: "Marketing & notifiche",
      tiles: [
        { icon: "chart-line", label: "Carmelo Crescita", desc: "Cosa fare per farti trovare su Google e dalle AI", route: "/admin/crescita" },
        { icon: "bullhorn-outline", label: "Marketing AI", desc: "Genera post e contenuti", route: "/admin/marketing" },
        { icon: "google", label: "Google Business", desc: "Recensioni e post GBP", route: "/admin/google-business" },
        { icon: "movie-open-outline", label: "Reel", desc: "Video, didascalie e stato per Instagram e TikTok", route: "/admin/reels" },
        { icon: "star-circle-outline", label: "Recensioni Booking e Google", desc: "Vetrina recensioni in Home", route: "/admin/booking-reviews" },
        { icon: "whatsapp", label: "WhatsApp", desc: "Notifiche prenotazioni e verifiche", route: "/admin/whatsapp" },
      ],
    },
  ];

  // the marketing account sees only the marketing tiles (the server refuses everything else too)
  const MARKETING_ROUTES = ["/admin/crescita", "/admin/marketing", "/admin/google-business", "/admin/reels"];
  const shown = isMarketing
    ? [{ title: "Marketing", tiles: sections.flatMap((x) => x.tiles).filter((t) => MARKETING_ROUTES.includes(t.route)) }]
    : sections;

  return (
    <View style={s.screen}>
      <Header
        title={isMarketing ? "Marketing" : "Dashboard"}
        showLang={false}
        right={
          <Pressable
            testID="admin-logout"
            onPress={async () => {
              await logout();
              router.replace("/(guest)");
            }}
            style={s.logoutBtn}
            hitSlop={6}
          >
            <Icon name="logout" size={20} color={colors.error} />
          </Pressable>
        }
      />
      <ScrollView
        contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl }}
        showsVerticalScrollIndicator={false}
        refreshControl={<RefreshControl refreshing={false} onRefresh={() => qc.invalidateQueries({ queryKey: ["admin-stats"] })} tintColor={colors.brandPrimary} />}
      >
        {isMarketing ? null : stats.isLoading ? (
          <Loading />
        ) : (
          <Card style={s.kpiStrip}>
            {kpis.map((k, i) => (
              <View key={k.label} style={[s.kpiCell, i > 0 && s.kpiDivider]}>
                <Text style={s.kpiLabel} numberOfLines={1}>{k.label}</Text>
                <Text style={s.kpiVal}>{k.value}</Text>
              </View>
            ))}
          </Card>
        )}
        {isMarketing ? null : (st?.pending_bookings ?? 0) > 0 ? (
          <Pressable testID="admin-pending-cta" onPress={() => router.push("/admin/bookings")} style={({ pressed }) => [s.pendingBtn, pressed && { opacity: 0.85 }]} accessibilityRole="button">
            <Icon name="bell-ring-outline" size={18} color={colors.onBrand} />
            <Text style={s.pendingTxt}>{st.pending_bookings === 1 ? "1 richiesta da approvare" : `${st.pending_bookings} richieste da approvare`}</Text>
            <Icon name="chevron-right" size={20} color={colors.onBrand} />
          </Pressable>
        ) : stats.data ? (
          <View style={s.noPending}>
            <Icon name="bell-outline" size={16} color={colors.success} />
            <Text style={s.noPendingTxt}>Nessuna richiesta da approvare</Text>
          </View>
        ) : null}

        {shown.map((section) => (
          <View key={section.title}>
            <Text style={s.sectionTitle}>{section.title}</Text>
            <Card style={s.list}>
              {section.tiles.map((tile, i) => (
                <Pressable
                  key={tile.label}
                  testID={`tile-${tile.label}`}
                  onPress={() => router.push(tile.route as any)}
                  style={({ pressed }) => [s.row, i > 0 && s.rowDivider, pressed && { backgroundColor: colors.surfaceTertiary }]}
                >
                  <Icon name={tile.icon} size={20} color={colors.brandPrimary} />
                  <View style={{ flex: 1 }}>
                    <Text style={s.tileLabel}>{tile.label}</Text>
                    <Text style={s.tileDesc}>{tile.desc}</Text>
                  </View>
                  {tile.route === "/admin/bookings" && (st?.pending_bookings ?? 0) > 0 ? (
                    <View style={s.badge} testID="tile-bookings-badge">
                      <Text style={s.badgeTxt}>{st.pending_bookings} da vedere</Text>
                    </View>
                  ) : null}
                  <Icon name="chevron-right" size={20} color={colors.muted} />
                </Pressable>
              ))}
            </Card>
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  logoutBtn: { width: 40, height: 40, borderRadius: radius.pill, backgroundColor: c.surfaceTertiary, alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: c.border },
  kpiStrip: { flexDirection: "row", padding: 0, overflow: "hidden" },
  kpiCell: { flex: 1, minWidth: 0, paddingVertical: spacing.sm, paddingHorizontal: 8, gap: 2 },
  kpiDivider: { borderLeftWidth: 1, borderLeftColor: c.border },
  kpiVal: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading, fontVariant: ["tabular-nums"] },
  kpiLabel: { color: c.muted, fontSize: 11.5, fontFamily: fonts.body },
  badge: { backgroundColor: c.brandPrimary, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 3 },
  badgeTxt: { color: c.onBrand, fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  pendingBtn: { flexDirection: "row", alignItems: "center", gap: spacing.sm, backgroundColor: c.brandPrimary, borderRadius: radius.md, paddingVertical: 12, paddingHorizontal: spacing.md, marginTop: spacing.sm },
  pendingTxt: { flex: 1, color: c.onBrand, fontSize: 15, fontWeight: "600", fontFamily: fonts.body },
  noPending: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: spacing.sm },
  noPendingTxt: { color: c.success, fontSize: 14, fontWeight: "500", fontFamily: fonts.body },
  sectionTitle: { color: c.onSurface, fontSize: 19, fontFamily: fonts.heading, marginTop: spacing.lg, marginBottom: spacing.sm },
  list: { padding: 0, overflow: "hidden" },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: 12, paddingHorizontal: spacing.md },
  rowDivider: { borderTopWidth: 1, borderTopColor: c.border },
  tileLabel: { color: c.onSurface, fontSize: 15, fontWeight: "600", fontFamily: fonts.body },
  tileDesc: { color: c.muted, fontSize: 13, fontFamily: fonts.body, marginTop: 1 },
}));
