import React, { useState } from "react";
import { View, Text, Pressable, ScrollView, LayoutAnimation, Platform, UIManager, Linking } from "react-native";
import { router } from "expo-router";
import { useTranslation } from "react-i18next";
import { apiErrorText } from "@/src/lib/apiError";
import Animated, { FadeIn } from "react-native-reanimated";

import { Header } from "@/src/components/Header";
import { Card, EmptyState, Loading, Button, Field, ChipRow, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useFaqs } from "@/src/lib/queries";
import { api } from "@/src/lib/api";
import { useMyQuestions } from "@/src/lib/myQuestions";
import { MyQuestions } from "@/src/components/MyQuestions";
import { useQuery } from "@tanstack/react-query";
import i18n from "@/src/i18n";
import { useLayout } from "@/src/lib/layout";

if (Platform.OS === "android" && UIManager.setLayoutAnimationEnabledExperimental) {
  UIManager.setLayoutAnimationEnabledExperimental(true);
}

export default function InfoScreen() {
  const layout = useLayout();
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const faqs = useFaqs(i18n.language);
  const [open, setOpen] = useState<string | null>(null);
  const [askOpen, setAskOpen] = useState(false);
  const [qName, setQName] = useState("");
  const [qContact, setQContact] = useState("");
  const [qMessage, setQMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [faqCat, setFaqCat] = useState("all");
  const myQ = useMyQuestions();
  const cats = useQuery({
    queryKey: ["faq-categories"],
    queryFn: async () => (await api.get("/faqs/categories")).data.categories as any[],
  });
  const lang = i18n.language?.slice(0, 2) || "it";
  const usedCats = new Set((faqs.data ?? []).map((f) => f.category));
  const catChips = [
    { key: "all", label: t("guest.all") },
    ...(cats.data ?? []).filter((c) => usedCats.has(c.key)).map((c) => ({ key: c.key, label: c[`label_${lang}`] || c.label_it })),
  ];
  const faqList = (faqs.data ?? []).filter((f) => faqCat === "all" || f.category === faqCat);

  const toggle = (id: string) => {
    LayoutAnimation.configureNext(LayoutAnimation.Presets.easeInEaseOut);
    setOpen((o) => (o === id ? null : id));
  };

  const sendQuestion = async () => {
    if (!qName.trim() || !qContact.trim() || !qMessage.trim()) {
      return toast.show(t("booking.toast_need_name_email"), "error");
    }
    setSending(true);
    try {
      const res = await api.post("/guest-questions", {
        name: qName,
        contact: qContact,
        contact_kind: qContact.includes("@") ? "email" : "phone",
        message: qMessage,
        language: i18n.language,
      });
      if (res.data?.id) myQ.add(res.data.id);
      toast.show(t("booking.toast_sent"), "success");
      setQName("");
      setQContact("");
      setQMessage("");
      setAskOpen(false);
    } catch (e: any) {
      toast.show(apiErrorText(e, t, t("booking.toast_error")), "error");
    } finally {
      setSending(false);
    }
  };

  return (
    <View style={s.screen}>
      <Header
        title={t("guest.info_title")}
        kicker="Appartamento Matteo"
        right={
          <Pressable testID="admin-entry" onPress={() => router.push("/admin/login")} style={s.adminBtn} hitSlop={6}>
            <Icon name="shield-account-outline" size={20} color={colors.onSurfaceTertiary} />
          </Pressable>
        }
      />
      <ScrollView contentContainerStyle={[{ padding: spacing.md, paddingBottom: spacing.xxl }, layout.content]} showsVerticalScrollIndicator={false}>
        {/* House manual for guests */}
        <Pressable testID="info-manual" onPress={() => router.push("/manual")} accessibilityRole="link" style={{ marginBottom: spacing.md }}>
          <Card style={s.manualCard}>
            <View style={s.manualIc}>
              <Icon name="book-open-page-variant-outline" size={26} color={colors.brandPrimary} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={s.manualTitle}>{t("manual.title")}</Text>
              <Text style={s.manualText}>{t("manual.info_card_text")}</Text>
              <Text style={s.manualOpen}>{t("manual.open")} ›</Text>
            </View>
          </Card>
        </Pressable>

        {/* Guest question CTA */}
        <Card style={{ backgroundColor: colors.brandPrimary, borderColor: colors.brandPrimary }}>
          <Text style={s.ctaTitle}>{t("map_tutorial.badge")}</Text>
          <Text style={s.ctaDesc}>{t("ai_itinerary.description")}</Text>
          <View style={{ marginTop: spacing.md }}>
            <Button testID="ask-question-btn" label={t("guest.ask_btn")} icon="chat-question-outline" variant="secondary" onPress={() => setAskOpen((v) => !v)} />
          </View>
          {askOpen ? (
            <Animated.View entering={FadeIn} style={{ gap: spacing.sm, marginTop: spacing.md }}>
              <Field value={qName} onChangeText={setQName} placeholder={t("booking.name_placeholder")} icon="account-outline" testID="q-name" />
              <Field value={qContact} onChangeText={setQContact} placeholder={t("booking.email_placeholder")} icon="email-outline" autoCapitalize="none" testID="q-contact" />
              <Field value={qMessage} onChangeText={setQMessage} placeholder={t("booking.message_placeholder")} icon="message-text-outline" multiline testID="q-message" />
              <Button testID="q-send" label={t("booking.submit")} icon="send" onPress={sendQuestion} loading={sending} />
            </Animated.View>
          ) : null}
        </Card>

        <MyQuestions ids={myQ.ids} />

        {/* FAQ: hidden until the host has published at least one question */}
        {faqs.isLoading || (faqs.data ?? []).length > 0 ? (<>
        <Text style={s.sectionTitle}>FAQ</Text>
        {catChips.length > 2 ? (
          <View style={{ marginHorizontal: -spacing.md, marginBottom: spacing.sm }}>
            <ChipRow items={catChips} selected={faqCat} onSelect={setFaqCat} />
          </View>
        ) : null}
        {faqs.isLoading ? (
          <Loading />
        ) : faqList.length === 0 ? (
          <EmptyState icon="frequently-asked-questions" title="—" subtitle={t("guest.no_faq")} />
        ) : (
          <View style={{ gap: spacing.sm }}>
            {faqList.map((f) => {
              const isOpen = open === f.id;
              return (
                <Pressable key={f.id} testID={`faq-${f.id}`} onPress={() => toggle(f.id)}>
                  <Card>
                    <View style={s.faqHead}>
                      <Text style={s.faqQ}>{f.question}</Text>
                      <Icon name={isOpen ? "chevron-up" : "chevron-down"} size={22} color={colors.brandPrimary} />
                    </View>
                    {isOpen ? <Text style={s.faqA}>{f.answer}</Text> : null}
                  </Card>
                </Pressable>
              );
            })}
          </View>
        )}
        </>) : null}

        {/* Contacts */}
        <Text style={s.sectionTitle}>{t("footer.contacts")}</Text>
        <Card style={{ gap: spacing.sm }}>
          <Pressable testID="contact-phone" style={s.contactRow} onPress={() => Linking.openURL("tel:+393881611514")}>
            <Icon name="phone" size={20} color={colors.olive} />
            <Text style={s.contactTxt}>+39 388 161 1514</Text>
          </Pressable>
          <Pressable testID="contact-whatsapp" style={s.contactRow} onPress={() => Linking.openURL("https://wa.me/393881611514")}>
            <Icon name="whatsapp" size={20} color={colors.olive} />
            <Text style={s.contactTxt}>WhatsApp: +39 388 161 1514</Text>
          </Pressable>
          <Pressable style={s.contactRow} onPress={() => Linking.openURL("mailto:appartamentomatteotrappeto@gmail.com")}>
            <Icon name="email-outline" size={20} color={colors.olive} />
            <Text style={s.contactTxt}>appartamentomatteotrappeto@gmail.com</Text>
          </Pressable>
          <Pressable
            testID="contact-address"
            style={s.contactRow}
            onPress={() => Linking.openURL("https://www.google.com/maps/search/?api=1&query=Appartamento%20Matteo%2C%20Via%20Gioacchino%20Rossini%2040%2C%2090040%20Trappeto%20PA")}
            accessibilityRole="link"
          >
            <Icon name="map-marker-outline" size={20} color={colors.olive} />
            <Text style={[s.contactTxt, { flexShrink: 1 }]}>Via Gioacchino Rossini, 40 · 90040 Trappeto (PA), Sicilia</Text>
          </Pressable>
          <Text style={s.copyright}>{t("footer.copyright", { year: new Date().getFullYear() })}</Text>
        </Card>

        {/* Codici struttura */}
        <Text style={s.sectionTitle}>{t("guest.codes_title")}</Text>
        <Card style={{ gap: spacing.sm }}>
          <View style={s.codeRow}>
            <View>
              <Text style={s.codeLabel}>{t("ui.info.cin")}</Text>
              <Text style={s.codeVal} testID="cin-value">IT082074C2NA6HPQMB</Text>
            </View>
            <Icon name="shield-check-outline" size={20} color={colors.olive} />
          </View>
          <View style={s.divider} />
          <View style={s.codeRow}>
            <View>
              <Text style={s.codeLabel}>{t("ui.info.cir")}</Text>
              <Text style={s.codeVal} testID="cir-value">19082074C252260</Text>
            </View>
            <Icon name="certificate-outline" size={20} color={colors.olive} />
          </View>
        </Card>

        {/* Photos under CC licences need their author named somewhere: here, not on the photo. */}
        <Text style={s.creditsTitle}>{t("ui.info.photo_credits")}</Text>
        {PHOTO_CREDITS.map((c) => (
          <Text key={c} style={s.creditLine}>{c}</Text>
        ))}
      </ScrollView>
    </View>
  );
}

const PHOTO_CREDITS = [
  "Tempio di Segesta: Ludvig14, CC BY-SA 4.0",
  "Spiaggia La Praiola: Ciccio20t, CC BY-SA 4.0",
  "Cala Rossa, Favignana: Arcona B&B, CC BY 3.0",
  "Villa Malfitano Whitaker: Vincenzo Russo, Terradamare",
  "Piana degli Albanesi: pianadeglialbanesi.info",
];

const useStyles = makeStyles((c) => ({
  manualCard: { flexDirection: "row", gap: spacing.md, alignItems: "flex-start" },
  manualIc: { width: 48, height: 48, borderRadius: 14, backgroundColor: c.terracottaSoft, alignItems: "center", justifyContent: "center" },
  manualTitle: { fontSize: 20, fontFamily: fonts.heading, color: c.onSurface },
  manualText: { fontSize: 14.5, lineHeight: 21, color: c.onSurfaceSecondary, fontFamily: fonts.body, marginTop: 2 },
  manualOpen: { fontSize: 15, fontWeight: "700", color: c.brandText, fontFamily: fonts.body, marginTop: 6 },
  screen: { flex: 1, backgroundColor: c.surface },
  adminBtn: { width: 40, height: 40, borderRadius: radius.pill, backgroundColor: c.surfaceTertiary, alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: c.border },
  ctaTitle: { color: c.onBrandPrimary, fontSize: 12, fontWeight: "700", letterSpacing: 1.5, fontFamily: fonts.body },
  ctaDesc: { color: "rgba(255,255,255,0.9)", fontSize: 14, lineHeight: 20, marginTop: 6, fontFamily: fonts.body },
  sectionTitle: { color: c.onSurface, fontSize: 22, fontFamily: fonts.heading, marginTop: spacing.xl, marginBottom: spacing.md },
  faqHead: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  faqQ: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body, fontWeight: "600", flex: 1 },
  faqA: { color: c.onSurfaceSecondary, fontSize: 14, lineHeight: 21, marginTop: spacing.sm, fontFamily: fonts.body },
  contactRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  contactTxt: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body },
  codeRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  codeLabel: { color: c.muted, fontSize: 12, fontFamily: fonts.body, letterSpacing: 0.5 },
  codeVal: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading, marginTop: 2, letterSpacing: 0.5 },
  divider: { height: 1, backgroundColor: c.divider },
  creditsTitle: { color: c.muted, fontSize: 13, fontWeight: "600", fontFamily: fonts.body, marginTop: spacing.xl, marginBottom: 4 },
  creditLine: { color: c.muted, fontSize: 12, lineHeight: 18, fontFamily: fonts.body },
  copyright: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginTop: spacing.sm },
}));
