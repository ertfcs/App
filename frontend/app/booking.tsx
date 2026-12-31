import React, { useEffect, useMemo, useState } from "react";
import { View, Text, Pressable, Switch, Linking, Platform } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useLocalSearchParams, router } from "expo-router";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { apiErrorText } from "@/src/lib/apiError";

import { Header } from "@/src/components/Header";
import { Button, Card, Field, SectionTitle, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { api } from "@/src/lib/api";
import { euro, nightsBetween } from "@/src/lib/format";
import { useAvailability, useProperty } from "@/src/lib/queries";
import { DateRangeCalendar, DateRange, RangeHint } from "@/src/components/CalendarLazy";
import { useLayout } from "@/src/lib/layout";
import { firstChannel } from "@/src/lib/visits";

const FOUND_VIA = ["instagram", "tiktok", "facebook", "google", "booking", "passaparola", "altro"];

export default function BookingScreen() {
  const layout = useLayout();
  const params = useLocalSearchParams<{ start?: string; end?: string }>();
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const insets = useSafeAreaInsets();

  const [guests, setGuests] = useState(2);
  const [ac, setAc] = useState(false);
  const [discount, setDiscount] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [message, setMessage] = useState("");
  const [foundVia, setFoundVia] = useState("");
  const [submitting, setSubmitting] = useState(false);
  // After sending: the request is saved; last step is the guest's own WhatsApp message to the host.
  const [sent, setSent] = useState<null | { text: string }>(null);

  const availability = useAvailability();
  const blocked = useMemo(() => new Set(availability.data?.blocked_dates ?? []), [availability.data]);
  const requestDates = useMemo(() => new Set(availability.data?.request_dates ?? []), [availability.data]);
  const minNights = availability.data?.min_nights ?? 6;
  const [range, setRange] = useState<DateRange>({ start: params.start || null, end: params.end || null });
  const start = range.start || "";
  const end = range.end || "";
  const nights = nightsBetween(start, end);
  // A stay shorter than the minimum (e.g. from a link) is not priced: the calendar opens and says why.
  const tooShort = !!start && !!end && nights > 0 && nights < minNights;
  const canQuote = !!start && !!end && nights > 0 && !tooShort;
  const [showCalendar, setShowCalendar] = useState(!(params.start && params.end));
  useEffect(() => {
    if (tooShort) setShowCalendar(true);
  }, [tooShort]);
  const maxGuests = useProperty().data?.max_guests || 5;
  const fmtDate = (iso: string) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "");

  const quoteBody = useMemo(
    () => ({
      guest_name: name || "x",
      guest_email: email || "x@x.it",
      check_in: start,
      check_out: end,
      guests,
      extras: { ac },
      discount_code: discount || null,
    }),
    [name, email, start, end, guests, ac, discount],
  );

  const quote = useQuery({
    queryKey: ["quote", start, end, guests, ac, discount],
    enabled: canQuote,
    queryFn: async () => (await api.post("/quote", quoteBody)).data,
  });

  const code = discount.trim().toUpperCase();
  const discountCheck = useQuery({
    queryKey: ["discount-validate", code],
    enabled: code.length >= 3,
    retry: false,
    queryFn: async () => {
      try {
        const d = (await api.get(`/discount-codes/validate/${encodeURIComponent(code)}`)).data;
        return { ok: true, code: d.code, percent: d.percent, error: "" };
      } catch (e: any) {
        return { ok: false, code, percent: 0, error: apiErrorText(e, t, "Codice non valido") };
      }
    },
  });

  const submit = async () => {
    if (tooShort) return toast.show(t("booking.toast_min_nights", { n: minNights }), "error");
    if (!canQuote) return toast.show(t("booking.toast_select_dates"), "error");
    if (!name.trim() || !email.trim()) return toast.show(t("booking.toast_need_name_email"), "error");
    if (!phone.trim()) return toast.show(t("booking.toast_need_phone"), "error");
    setSubmitting(true);
    try {
      const res = await api.post("/bookings", {
        guest_name: name,
        guest_email: email,
        guest_phone: phone,
        check_in: start,
        check_out: end,
        guests,
        extras: { ac },
        discount_code: discount || null,
        message: message || null,
        found_via: foundVia || null,
        channel: await firstChannel(),
      });
      const b = res.data || {};
      const bq = b.quote || {};
      const ref = String(b.id || "").slice(0, 8).toUpperCase();
      const base = { name: name.trim(), start: fmtDate(start), end: fmtDate(end), nights, guests, ref };
      const text = bq.on_request
        ? t("booking.sent_whatsapp_request", base)
        : t("booking.sent_whatsapp", { ...base, total: euro(bq.total ?? 0), tax: euro(bq.tourist_tax ?? 0) });
      setSent({ text });
      // Straight to WhatsApp with the message ready (same tab: not stopped by popup blockers).
      const wa = `https://wa.me/393881611514?text=${encodeURIComponent(text)}`;
      if (Platform.OS === "web" && typeof window !== "undefined") window.location.assign(wa);
      else Linking.openURL(wa);
    } catch (e: any) {
      toast.show(apiErrorText(e, t, t("booking.toast_error")), "error");
    } finally {
      setSubmitting(false);
    }
  };

  const q = quote.data;
  const onRequest = !!q?.on_request;
  const whatsappHost = () => {
    const txt = t("booking.on_request_whatsapp", { start: fmtDate(start), end: fmtDate(end), nights, guests });
    Linking.openURL(`https://wa.me/393881611514?text=${encodeURIComponent(txt)}`);
  };

  const openWhatsApp = (text: string) => Linking.openURL(`https://wa.me/393881611514?text=${encodeURIComponent(text)}`);

  if (sent) {
    return (
      <View style={s.screen}>
        <Header title={t("booking.title")} showBack showLang={false} />
        <View style={[{ padding: spacing.md, paddingTop: spacing.xl }, layout.content]}>
          <Card style={{ gap: spacing.md }} testID="booking-sent">
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <Icon name="check-circle" size={28} color={colors.success} />
              <Text style={s.sentTitle}>{t("booking.sent_title")}</Text>
            </View>
            <Text style={s.sentTxt}>{t("booking.sent_text")}</Text>
            <Button testID="booking-sent-whatsapp" label={t("booking.sent_whatsapp_btn")} icon="whatsapp" onPress={() => openWhatsApp(sent.text)} />
            <Text style={s.taxNote}>{t("booking.sent_note")}</Text>
            <Button testID="booking-sent-home" label={t("booking.sent_home")} variant="outline" onPress={() => router.replace("/")} />
          </Card>
        </View>
      </View>
    );
  }

  return (
    <View style={s.screen}>
      <Header title={t("booking.title")} showBack showLang={false} />
      <KeyboardAwareScrollView
        testID="booking-scroll"
        contentContainerStyle={[{ padding: spacing.md, paddingBottom: spacing.xxl }, layout.content]}
        bottomOffset={20}
        showsVerticalScrollIndicator={false}
      >
        {/* Tablet and computer: dates on the left, guests and details on the right */}
        <View style={layout.wide ? { flexDirection: "row", alignItems: "flex-start", gap: 32 } : null}>
        <View style={layout.wide ? { flex: 1, minWidth: 0 } : null}>
        {/* Dates: chosen on the home page (summary + "Cambia date"), or picked here */}
        {showCalendar ? (
          <Card style={{ padding: spacing.sm }}>
            <View style={{ paddingHorizontal: spacing.sm, paddingTop: spacing.xs }}>
              <SectionTitle title={t("booking.dates_title")} />
            </View>
            <DateRangeCalendar blocked={blocked} requestDates={requestDates} minNights={minNights} onAskHost={canQuote ? whatsappHost : undefined} value={range} onChange={setRange} testID="booking-calendar" />
            <View style={{ paddingHorizontal: spacing.sm }}>
              <RangeHint value={range} onClear={() => setRange({ start: null, end: null })} />
            </View>
          </Card>
        ) : (
          <Card style={s.datesCard} testID="booking-dates-summary">
            <Icon name="calendar-check" size={22} color={colors.olive} />
            <View style={{ flex: 1 }}>
              <Text style={s.datesLabel}>{t("booking.dates_title")}</Text>
              <Text style={s.datesValue}>
                {fmtDate(start)} → {fmtDate(end)} · {t(nights === 1 ? "calendar.night_one" : "calendar.night_other", { n: nights })}
              </Text>
            </View>
            <Pressable testID="booking-change-dates" onPress={() => setShowCalendar(true)} hitSlop={8}>
              <Text style={s.datesChange}>{t("booking.change_dates")}</Text>
            </Pressable>
          </Card>
        )}
        </View>
        <View style={layout.wide ? { width: layout.isDesktop ? 440 : 340 } : null}>

        {/* Guests + AC */}
        <Card style={{ marginTop: layout.wide ? 0 : spacing.md, gap: spacing.md }}>
          <View style={s.stepperRow}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <Icon name="account-group-outline" size={20} color={colors.olive} />
              <Text style={s.rowLabel}>{t("booking.guests")}</Text>
            </View>
            <View style={s.stepper}>
              <Pressable testID="guests-minus" onPress={() => setGuests((g) => Math.max(1, g - 1))} style={s.stepBtn}>
                <Icon name="minus" size={18} color={colors.onSurface} />
              </Pressable>
              <Text style={s.stepVal}>{guests}</Text>
              <Pressable testID="guests-plus" onPress={() => setGuests((g) => Math.min(maxGuests, g + 1))} style={s.stepBtn}>
                <Icon name="plus" size={18} color={colors.onSurface} />
              </Pressable>
            </View>
          </View>
          <View style={s.divider} />
          <View style={s.stepperRow}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <Icon name="snowflake" size={20} color={colors.info} />
              <Text style={s.rowLabel}>{t("booking.ac")}</Text>
            </View>
            <Switch
              testID="ac-switch"
              accessibilityLabel={t("booking.ac")}
              value={ac}
              onValueChange={setAc}
              trackColor={{ true: colors.olive, false: colors.border }}
              thumbColor="#fff"
            />
          </View>
        </Card>

        {/* Discount */}
        <View style={{ marginTop: spacing.md }}>
          <Field value={discount} onChangeText={setDiscount} placeholder={t("booking.discount_code")} icon="ticket-percent-outline" autoCapitalize="characters" testID="discount-code" />
          {discountCheck.data ? (
            <Text testID="discount-status" style={[s.discountStatus, { color: discountCheck.data.ok ? colors.success : colors.error }]}>
              {discountCheck.data.ok ? `✓ ${discountCheck.data.code} −${discountCheck.data.percent}%` : `✗ ${discountCheck.data.error}`}
            </Text>
          ) : null}
        </View>

        {/* Quote breakdown */}
        {canQuote && q && onRequest ? (
          <Card style={{ marginTop: spacing.md, gap: spacing.sm }} testID="on-request-card">
            <SectionTitle title={t("booking.on_request_title")} />
            <Text style={s.taxNote}>{t("booking.on_request_text")}</Text>
            <Button testID="on-request-whatsapp" label={t("booking.on_request_whatsapp_btn")} icon="whatsapp" variant="secondary" onPress={whatsappHost} />
            <Text style={s.taxNote}>{t("booking.on_request_form")}</Text>
          </Card>
        ) : null}
        {canQuote && q && !onRequest ? (
          <Card style={{ marginTop: spacing.md, gap: spacing.sm }}>
            <SectionTitle title={t("booking.site_total")} />
            <QuoteRow label={t("booking.n_nights", { n: q.nights })} value={euro(q.nightly_total)} />
            {q.extra_guest_fees > 0 ? <QuoteRow label={t("booking.extra_guests")} value={euro(q.extra_guest_fees)} /> : null}
            {q.ac_fee > 0 ? <QuoteRow label={t("booking.ac")} value={euro(q.ac_fee)} /> : null}
            <QuoteRow label={t("booking.cleaning")} value={euro(q.cleaning_fee)} />
            {(q.custom_fees ?? []).map((cf: any) => (
              <QuoteRow key={cf.name} label={cf.name} value={euro(cf.cost)} />
            ))}
            {q.discount_amount > 0 ? (
              <QuoteRow
                label={t("booking.discount_label", { code: q.discount_info?.code, percent: q.discount_info?.percent })}
                value={`- ${euro(q.discount_amount)}`}
                highlight
              />
            ) : null}
            <View style={s.divider} />
            <View style={s.totalRow}>
              <Text style={s.totalLabel}>{t("booking.site_total")}</Text>
              <Text style={s.totalVal}>{euro(q.total)}</Text>
            </View>
            {q.tourist_tax > 0 ? (
              <Text style={s.taxNote} testID="tourist-tax-note">
                {t("booking.tourist_tax_note", {
                  rate: euro(q.tourist_tax_per_person_per_night ?? 0),
                  amount: euro(q.tourist_tax),
                })}
              </Text>
            ) : null}
            {q.savings > 0 ? (
              <View style={s.savings}>
                <Icon name="tag-heart" size={15} color={colors.success} />
                <Text style={s.savingsTxt}>{t("booking.save_here", { amount: euro(q.savings) })}</Text>
              </View>
            ) : null}
          </Card>
        ) : null}

        {/* Guest details */}
        <View style={{ marginTop: spacing.md, gap: spacing.sm }}>
          <Field value={name} onChangeText={setName} placeholder={t("booking.name_placeholder")} icon="account-outline" testID="guest-name" autoCapitalize="words" />
          <Field value={email} onChangeText={setEmail} placeholder={t("booking.email_placeholder")} icon="email-outline" keyboardType="email-address" autoCapitalize="none" testID="guest-email" />
          <Field value={phone} onChangeText={setPhone} placeholder={t("booking.phone_placeholder")} icon="phone-outline" keyboardType="phone-pad" testID="guest-phone" />
          <Field value={message} onChangeText={setMessage} placeholder={t("booking.message_placeholder")} icon="message-text-outline" multiline testID="guest-message" />
          <Text style={s.foundQ}>{t("booking.found_via_q")}</Text>
          <View style={s.foundRow} testID="found-via">
            {FOUND_VIA.map((k) => (
              <Pressable
                key={k}
                onPress={() => setFoundVia(foundVia === k ? "" : k)}
                style={[s.foundChip, foundVia === k && s.foundChipOn]}
                accessibilityRole="radio"
                accessibilityState={{ checked: foundVia === k }}
              >
                <Text style={[s.foundTxt, foundVia === k && s.foundTxtOn]}>{t(`booking.found_via.${k}`)}</Text>
              </Pressable>
            ))}
          </View>
        </View>
        </View>
        </View>

      </KeyboardAwareScrollView>

      {/* Always-visible total + send */}
      <View style={[s.footer, { paddingBottom: insets.bottom + spacing.sm }]}>
        <View style={{ flex: 1 }}>
          {canQuote && q ? (
            <>
              <Text style={s.footerLabel}>
                {t("booking.total")} · {t(nights === 1 ? "calendar.night_one" : "calendar.night_other", { n: nights })}
              </Text>
              <Text style={s.footerTotal} testID="footer-total">{onRequest ? t("booking.on_request_short") : euro(q.total)}</Text>
              {q.tourist_tax > 0 && !onRequest ? (
                <Text style={s.footerLabel}>{t("booking.tourist_tax_footer", { amount: euro(q.tourist_tax) })}</Text>
              ) : null}
            </>
          ) : (
            <Text style={[s.footerLabel, tooShort && { color: colors.error }]} testID="footer-hint">
              {tooShort ? t("booking.toast_min_nights", { n: minNights }) : t("booking.toast_select_dates")}
            </Text>
          )}
        </View>
        <View style={{ flexShrink: 0, minWidth: 150 }}>
          <Button testID="booking-submit" label={t("booking.submit_short")} icon="send" onPress={submit} loading={submitting} />
        </View>
      </View>
    </View>
  );
}

function QuoteRow({ label, value, highlight }: { label: string; value: string; highlight?: boolean }) {
  const s = useStyles();
  const { colors } = useTheme();
  return (
    <View style={s.quoteRow}>
      <Text style={[s.quoteLabel, highlight && { color: colors.success }]} numberOfLines={1}>
        {label}
      </Text>
      <Text style={[s.quoteVal, highlight && { color: colors.success }]}>{value}</Text>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  foundQ: { fontFamily: fonts.body, fontSize: 14, color: c.onSurfaceSecondary, marginTop: spacing.xs },
  foundRow: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  foundChip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  foundChipOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  foundTxt: { fontFamily: fonts.body, fontSize: 13, color: c.onSurface },
  foundTxtOn: { color: c.onBrand },
  datesCard: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  datesLabel: { color: c.muted, fontSize: 12, fontWeight: "700", letterSpacing: 0.6, textTransform: "uppercase", fontFamily: fonts.body },
  datesValue: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading, marginTop: 2 },
  datesChange: { color: c.brandText, fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
  footer: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingHorizontal: spacing.md,
    paddingTop: spacing.sm,
    backgroundColor: c.surfaceSecondary,
    borderTopWidth: 1,
    borderTopColor: c.divider,
  },
  footerLabel: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body },
  footerTotal: { color: c.brandText, fontSize: 22, fontFamily: fonts.heading },
  discountStatus: { fontSize: 13, fontFamily: fonts.body, fontWeight: "600", marginTop: 6, marginLeft: 4 },
  screen: { flex: 1, backgroundColor: c.surface },
  datesRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  dateBox: { flex: 1 },
  dateLabel: { color: c.muted, fontSize: 12, letterSpacing: 1, fontFamily: fonts.body, textTransform: "uppercase" },
  dateVal: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading, marginTop: 2 },
  changeDates: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: spacing.md, alignSelf: "flex-start" },
  changeDatesTxt: { color: c.brandText, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  stepperRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  rowLabel: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body, fontWeight: "500" },
  stepper: { flexDirection: "row", alignItems: "center", gap: spacing.md, backgroundColor: c.surfaceTertiary, borderRadius: radius.pill, paddingHorizontal: 6, paddingVertical: 4 },
  stepBtn: { width: 34, height: 34, borderRadius: radius.pill, backgroundColor: c.surfaceSecondary, alignItems: "center", justifyContent: "center" },
  stepVal: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading, minWidth: 20, textAlign: "center" },
  divider: { height: 1, backgroundColor: c.divider },
  quoteRow: { flexDirection: "row", justifyContent: "space-between", gap: spacing.md },
  quoteLabel: { color: c.onSurfaceSecondary, fontSize: 14, fontFamily: fonts.body, flexShrink: 1 },
  quoteVal: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body, fontWeight: "500" },
  totalRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  totalLabel: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading },
  totalVal: { color: c.brandText, fontSize: 24, fontFamily: fonts.heading },
  sentTitle: { flex: 1, color: c.onSurface, fontSize: 22, fontFamily: fonts.heading },
  sentTxt: { color: c.onSurface, fontSize: 16, lineHeight: 23, fontFamily: fonts.body },
  taxNote: { color: c.muted, fontSize: 13, lineHeight: 18, fontFamily: fonts.body },
  savings: { flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: c.surfaceTertiary, padding: spacing.sm, borderRadius: radius.md },
  savingsTxt: { color: c.success, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  giftCard: { marginTop: spacing.md, backgroundColor: c.surfaceTertiary, borderColor: c.olive, borderWidth: 1, gap: spacing.sm },
  giftHead: { gap: 6 },
  giftBadge: { flexDirection: "row", alignItems: "center", gap: 6, alignSelf: "flex-start", backgroundColor: c.olive, borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4 },
  giftBadgeTxt: { color: c.onOlive, fontSize: 12, fontWeight: "700", letterSpacing: 1.2, fontFamily: fonts.body },
  giftTitle: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading },
  giftRow: { flexDirection: "row", alignItems: "flex-start", gap: spacing.sm },
  giftItemTitle: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body, fontWeight: "600" },
  giftItemDesc: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body, lineHeight: 18, marginTop: 1 },
}));
