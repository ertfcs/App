import React, { useMemo, useState } from "react";
import { Linking, Platform, Pressable, Text, View } from "react-native";
import { Calendar, LocaleConfig } from "react-native-calendars";
import { useTranslation } from "react-i18next";
import { router } from "expo-router";

import { Icon } from "@/src/components/Icon";
import { useToast } from "@/src/components/ui";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { festivalDateSet } from "@/src/lib/festivals";
import { localizeFestival } from "@/src/lib/festivalsI18n";
import { toISODate } from "@/src/lib/format";

export type DateRange = { start: string | null; end: string | null };

function daysBetween(start: string, end: string): string[] {
  const out: string[] = [];
  const cur = new Date(start + "T00:00:00");
  const last = new Date(end + "T00:00:00");
  while (cur <= last) {
    out.push(toISODate(cur));
    cur.setDate(cur.getDate() + 1);
  }
  return out;
}

// Month and day names in the 5 languages of the site (from the browser's own translations).
function setupCalendarLocale(lng: string) {
  const code = (lng || "it").slice(0, 2);
  if (!LocaleConfig.locales[code]) {
    const month = (m: number, style: "long" | "short") => new Date(2026, m, 1).toLocaleDateString(code, { month: style });
    const day = (d: number, style: "long" | "short") => new Date(2026, 1, d + 1).toLocaleDateString(code, { weekday: style }); // 1 Feb 2026 is a Sunday
    const cap = (x: string) => x.charAt(0).toUpperCase() + x.slice(1);
    LocaleConfig.locales[code] = {
      monthNames: Array.from({ length: 12 }, (_, m) => cap(month(m, "long"))),
      monthNamesShort: Array.from({ length: 12 }, (_, m) => cap(month(m, "short"))),
      dayNames: Array.from({ length: 7 }, (_, d) => cap(day(d, "long"))),
      dayNamesShort: Array.from({ length: 7 }, (_, d) => cap(day(d, "short"))),
      today: "",
    };
  }
  LocaleConfig.defaultLocale = code;
  return code;
}

// Tap the arrival day, then the departure day. Booked days can't be chosen or crossed.
// Festival days are selectable like any other day; their festivals are listed below.
export function DateRangeCalendar({
  blocked,
  requestDates,
  minNights = 1,
  onAskHost,
  value,
  onChange,
  testID = "availability-calendar",
}: {
  blocked: Set<string>;
  /** Days outside the open period: selectable, price on request. */
  requestDates?: Set<string>;
  minNights?: number;
  /** Opens WhatsApp to the host for dates without a price (default: message with the dates only). */
  onAskHost?: () => void;
  value: DateRange;
  onChange: (r: DateRange) => void;
  testID?: string;
}) {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const festMap = useMemo(() => festivalDateSet(), []);
  const [lastDay, setLastDay] = useState<string | null>(null);
  // Month shown; changing jumpKey redraws the calendar on that month (after a date typed in the fields).
  const [month, setMonth] = useState<string>(value.start || toISODate(new Date()));
  const [jumpKey, setJumpKey] = useState(0);
  const jumpTo = (iso: string) => {
    setMonth(iso);
    setJumpKey((k) => k + 1);
  };
  const today = toISODate(new Date());
  const maxDay = (() => {
    const d = new Date();
    d.setDate(d.getDate() + 730);
    return toISODate(d);
  })();

  const marked = useMemo(() => {
    const marks: Record<string, any> = {};
    Object.keys(festMap).forEach((iso) => {
      marks[iso] = { marked: true, dotColor: colors.olive };
    });
    // Booked days: a grey band over the whole stay (no dot). Days without a price look like any other day.
    const isBooked = (iso: string) => blocked.has(iso);
    const shift = (iso: string, n: number) => {
      const x = new Date(iso + "T00:00:00");
      x.setDate(x.getDate() + n);
      return toISODate(x);
    };
    for (const d of blocked) {
      marks[d] = {
        disabled: true,
        color: colors.borderStrong,
        textColor: colors.onSurfaceSecondary,
        startingDay: !isBooked(shift(d, -1)),
        endingDay: !isBooked(shift(d, 1)),
      };
    }
    const sel = value.start && value.end ? daysBetween(value.start, value.end) : value.start ? [value.start] : [];
    sel.forEach((iso, i) => {
      marks[iso] = {
        ...(marks[iso] || {}),
        color: colors.brandPrimary,
        textColor: colors.onBrandPrimary,
        startingDay: i === 0,
        endingDay: i === sel.length - 1,
      };
    });
    return marks;
  }, [blocked, requestDates, value, festMap, colors]);

  const onDayPress = (day: { dateString: string }) => {
    const d = day.dateString;
    setLastDay(d);
    const { start, end } = value;
    const pickingCheckout = !!start && !end && d > start;
    // A booked day can still be the departure day (the next guest arrives that day).
    if (blocked.has(d) && !pickingCheckout) {
      toast.show(t("booking.toast_date_blocked"), "error");
      return;
    }
    if (!pickingCheckout) {
      onChange({ start: d, end: null });
      return;
    }
    setCheckout(start, d);
  };

  // Departure after the arrival: only the nights in between must be free, and at least minNights.
  const setCheckout = (start: string, d: string) => {
    // Check-out day itself may be the next guest's check-in, so only the nights in between must be free.
    const nights = daysBetween(start, d).slice(0, -1);
    if (nights.some((n) => blocked.has(n))) {
      toast.show(t("booking.toast_range_blocked"), "error");
      onChange(blocked.has(d) ? { start: null, end: null } : { start: d, end: null });
      return;
    }
    if (nights.length < minNights) {
      toast.show(t("booking.toast_min_nights", { n: minNights }), "error");
      return;
    }
    onChange({ start, end: d });
  };

  // Dates typed or chosen in the "Arrival" / "Departure" fields.
  const onArrivalField = (d: string) => {
    if (!d) return;
    jumpTo(d);
    if (d < today || d > maxDay) return;
    if (blocked.has(d)) {
      toast.show(t("booking.toast_date_blocked"), "error");
      return;
    }
    setLastDay(d);
    onChange({ start: d, end: null });
  };
  const onDepartureField = (d: string) => {
    if (!d) return;
    jumpTo(d);
    if (!value.start) {
      toast.show(t("calendar.pick_checkin"), "error");
      return;
    }
    if (d <= value.start) {
      toast.show(t("booking.toast_min_nights", { n: minNights }), "error");
      return;
    }
    setCheckout(value.start, d);
  };

  const fests = lastDay ? festMap[lastDay] ?? [] : [];
  // The chosen dates (or the arrival alone) include days without a price: say so right under the calendar.
  const onRequestPicked = (() => {
    if (!requestDates || !value.start) return false;
    const nights = value.end ? daysBetween(value.start, value.end).slice(0, -1) : [value.start];
    return nights.some((d) => requestDates.has(d));
  })();
  const calLocale = setupCalendarLocale(i18n.language);

  return (
    <View>
      <View style={s.fields}>
        <DateInput
          label={t("calendar.arrival")}
          value={value.start ?? ""}
          min={today}
          max={maxDay}
          onChange={onArrivalField}
          testID={`${testID}-arrival`}
        />
        <DateInput
          label={t("calendar.departure")}
          value={value.end ?? ""}
          min={value.start ?? today}
          max={maxDay}
          onChange={onDepartureField}
          testID={`${testID}-departure`}
        />
      </View>
      <Calendar
        key={`${calLocale}-${jumpKey}`}
        current={month}
        onMonthChange={(m: { dateString: string }) => setMonth(m.dateString)}
        testID={testID}
        markingType="period"
        markedDates={marked}
        onDayPress={onDayPress}
        minDate={toISODate(new Date())}
        firstDay={1}
        customHeader={MonthHeader}
        theme={{
          calendarBackground: colors.surfaceSecondary,
          monthTextColor: colors.onSurface,
          textMonthFontFamily: fonts.heading,
          textMonthFontSize: 18,
          dayTextColor: colors.onSurface,
          textDisabledColor: "#7A736C",
          todayTextColor: colors.brandText,
          textSectionTitleColor: colors.muted,
          arrowColor: colors.brandPrimary,
          textDayFontFamily: fonts.body,
          textDayHeaderFontFamily: fonts.body,
        }}
      />
      <View style={s.legend}>
        <Legend color={colors.brandPrimary} label={t("calendar.selected")} />
        <Legend color={colors.borderStrong} label={t("calendar.booked")} />
        <Legend color={colors.olive} label={t("calendar.festivals")} />
      </View>
      {onRequestPicked ? (
        <View style={s.reqNote} testID="calendar-on-request-note">
          <Icon name="message-text-outline" size={20} color={colors.brandText} />
          <View style={{ flex: 1 }}>
            <Text style={s.reqTitle}>{t("booking.on_request_title")}</Text>
            <Text style={s.reqTxt}>{t("calendar.on_request_note")}</Text>
            <Pressable
              testID="calendar-on-request-whatsapp"
              accessibilityRole="button"
              style={s.reqBtn}
              onPress={() => {
                if (onAskHost) return onAskHost();
                const fmt = (iso: string) => new Date(iso + "T00:00:00").toLocaleDateString(i18n.language, { day: "numeric", month: "long", year: "numeric" });
                const txt = value.end
                  ? t("calendar.on_request_whatsapp_dates", { start: fmt(value.start!), end: fmt(value.end) })
                  : t("calendar.on_request_whatsapp_from", { start: fmt(value.start!) });
                Linking.openURL(`https://wa.me/393881611514?text=${encodeURIComponent(txt)}`);
              }}
            >
              <Icon name="whatsapp" size={18} color={colors.onBrandPrimary} />
              <Text style={s.reqBtnTxt}>{t("booking.on_request_whatsapp_btn")}</Text>
            </Pressable>
          </View>
        </View>
      ) : null}
      {fests.length > 0 ? (
        <Pressable testID="calendar-fest-note" style={s.festNote} onPress={() => router.push("/festivals")}>
          <Text style={s.festTitle}>{t("calendar.festivals_that_day")}</Text>
          {fests.slice(0, 3).map((f) => (
            <Text key={f.id} style={s.festItem} numberOfLines={1}>
              {f.icon} {localizeFestival(f, i18n.language).name}
            </Text>
          ))}
        </Pressable>
      ) : null}
    </View>
  );
}

// Month title with arrows and weekday names. Replaces the library header, which on the web is marked as a
// slider without a value and gives the title a heading level that is not allowed there.
function MonthHeader({ month, addMonth, testID }: { month: { getMonth: () => number; getFullYear: () => number }; addMonth: (n: number) => void; testID?: string }) {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const loc = LocaleConfig.locales[(i18n.language || "it").slice(0, 2)] ?? LocaleConfig.locales[""];
  const days: string[] = loc.dayNamesShort;
  return (
    <View testID={testID}>
      <View style={s.mhRow}>
        <Pressable onPress={() => addMonth(-1)} accessibilityRole="button" accessibilityLabel={t("calendar.prev_month")} hitSlop={12} style={s.mhArrow} testID={`${testID}.leftArrow`}>
          <Icon name="chevron-left" size={26} color={colors.brandPrimary} />
        </Pressable>
        <Text style={s.mhTitle} role="heading" aria-level={3} testID={`${testID}.title`}>
          {loc.monthNames[month.getMonth()]} {month.getFullYear()}
        </Text>
        <Pressable onPress={() => addMonth(1)} accessibilityRole="button" accessibilityLabel={t("calendar.next_month")} hitSlop={12} style={s.mhArrow} testID={`${testID}.rightArrow`}>
          <Icon name="chevron-right" size={26} color={colors.brandPrimary} />
        </Pressable>
      </View>
      <View style={s.mhDays}>
        {[1, 2, 3, 4, 5, 6, 0].map((d) => (
          <Text key={d} style={s.mhDay}>{days[d]}</Text>
        ))}
      </View>
    </View>
  );
}

// Day / month / year field. On the web it is the browser's own date picker (typing or choosing).
function DateInput({ label, value, min, max, onChange, testID }: { label: string; value: string; min: string; max: string; onChange: (d: string) => void; testID?: string }) {
  const s = useStyles();
  const { colors } = useTheme();
  if (Platform.OS !== "web") return null;
  return (
    <View style={s.field}>
      <Text style={s.fieldLabel}>{label}</Text>
      {React.createElement("input", {
        type: "date",
        value,
        min,
        max,
        "aria-label": label,
        "data-testid": testID,
        onChange: (e: any) => onChange(e.target.value),
        style: {
          fontSize: 16,
          fontFamily: "inherit",
          color: colors.onSurface,
          background: colors.surfaceTertiary,
          border: `1px solid ${colors.border}`,
          borderRadius: 10,
          padding: "10px 10px",
          minHeight: 46,
          width: "100%",
          boxSizing: "border-box",
        },
      })}
    </View>
  );
}

function Legend({ color, label }: { color: string; label: string }) {
  const s = useStyles();
  return (
    <View style={s.legendItem}>
      <View style={[s.legendDot, { backgroundColor: color }]} />
      <Text style={s.legendTxt}>{label}</Text>
    </View>
  );
}

// "Tap arrival" / "Now tap departure" / "12 → 15 Jun · 3 nights" line under a calendar.
export function RangeHint({ value, onClear }: { value: DateRange; onClear: () => void }) {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const nights = value.start && value.end ? daysBetween(value.start, value.end).length - 1 : 0;
  const fmt = (iso: string) =>
    new Date(iso + "T00:00:00").toLocaleDateString(i18n.language, { day: "numeric", month: "short" });
  return (
    <View style={s.hint} testID="range-hint">
      <Icon name={nights > 0 ? "calendar-check" : "gesture-tap"} size={18} color={colors.brandPrimary} />
      <Text style={s.hintTxt}>
        {!value.start
          ? t("calendar.pick_checkin")
          : !value.end
            ? `${fmt(value.start)} → ${t("calendar.pick_checkout")}`
            : `${fmt(value.start)} → ${fmt(value.end)} · ${t(nights === 1 ? "calendar.night_one" : "calendar.night_other", { n: nights })}`}
      </Text>
      {value.start ? (
        <Pressable onPress={onClear} hitSlop={8} testID="range-clear" accessibilityRole="button" accessibilityLabel={t("calendar.clear")}>
          <Text style={s.clear}>{t("calendar.clear")}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  fields: { flexDirection: "row", gap: spacing.sm, paddingHorizontal: spacing.sm, paddingTop: spacing.xs, paddingBottom: spacing.sm },
  field: { flex: 1, minWidth: 0, gap: 4 },
  fieldLabel: { color: c.onSurfaceSecondary, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  mhRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: spacing.sm, marginTop: 6, marginBottom: 6 },
  mhArrow: { padding: 6 },
  mhTitle: { color: c.onSurface, fontFamily: fonts.heading, fontSize: 18 },
  mhDays: { flexDirection: "row", justifyContent: "space-around", marginBottom: 7 },
  mhDay: { width: 32, textAlign: "center", fontSize: 13, color: c.muted, fontFamily: fonts.body },
  legend: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md, paddingHorizontal: spacing.sm, paddingTop: spacing.sm },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 6 },
  legendDot: { width: 10, height: 10, borderRadius: 5 },
  legendTxt: { color: c.onSurfaceSecondary, fontSize: 12, fontFamily: fonts.body },
  reqNote: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.sm, marginHorizontal: spacing.sm, padding: spacing.md, borderRadius: radius.md, backgroundColor: c.terracottaSoft, borderWidth: 1, borderColor: c.brand },
  reqTitle: { color: c.brandText, fontSize: 16, fontWeight: "700", fontFamily: fonts.body },
  reqBtn: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8, alignSelf: "flex-start", marginTop: spacing.sm, paddingVertical: 10, paddingHorizontal: 16, borderRadius: 999, backgroundColor: c.brandPrimary },
  reqBtnTxt: { color: c.onBrandPrimary, fontSize: 15, fontWeight: "700", fontFamily: fonts.body },
  reqTxt: { color: c.onSurface, fontSize: 14, lineHeight: 20, fontFamily: fonts.body, marginTop: 2 },
  festNote: { marginTop: spacing.sm, marginHorizontal: spacing.sm, padding: spacing.sm, borderRadius: radius.md, backgroundColor: c.surfaceTertiary, gap: 2 },
  festTitle: { color: c.olive, fontSize: 12, fontWeight: "700", letterSpacing: 0.5, fontFamily: fonts.body, textTransform: "uppercase" },
  festItem: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body },
  hint: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.sm },
  hintTxt: { flex: 1, color: c.onSurface, fontSize: 15, fontFamily: fonts.body, fontWeight: "600" },
  clear: { color: c.brandText, fontSize: 13, fontFamily: fonts.body, fontWeight: "600", textDecorationLine: "underline" },
}));
