import React, { useState } from "react";
import { Modal, Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { router, usePathname } from "expo-router";
import { useTranslation } from "react-i18next";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import i18n, { SUPPORTED_LANGUAGES } from "@/src/i18n";
import { Icon } from "./Icon";
import { useLayout } from "@/src/lib/layout";

// Website-style navigation shown on tablets and computers instead of the bottom tab bar.
const NAV: { href: string; key: string; match: RegExp }[] = [
  { href: "/", key: "nav.home", match: /^\/$/ },
  { href: "/services", key: "services.tab", match: /^\/(services|places|place|food|beaches|festivals)/ },
  { href: "/map", key: "services.itineraries_tab", match: /^\/map/ },
  { href: "/info", key: "nav.info", match: /^\/info/ },
];

function NavBar({ onLang }: { onLang: () => void }) {
  const s = useStyles();
  const { colors } = useTheme();
  const { t } = useTranslation();
  const path = usePathname();
  const { content, isDesktop } = useLayout();
  return (
    <View style={s.navWrap}>
      <View style={[s.navRow, content]}>
        <Pressable onPress={() => router.push("/")} accessibilityRole="link" style={s.brand}>
          <Text style={s.kicker}>TRAPPETO · SICILIA</Text>
          <Text style={s.brandName}>Appartamento Matteo</Text>
        </Pressable>
        <View style={s.navLinks}>
          {NAV.map((n) => {
            const active = n.match.test(path);
            return (
              <Pressable key={n.href} onPress={() => router.push(n.href as never)} accessibilityRole="link" style={[s.navLink, active && s.navLinkOn]} testID={`nav-${n.href}`}>
                <Text style={[s.navTxt, active && s.navTxtOn]}>{n.key === "nav.info" ? "Info" : t(n.key)}</Text>
              </Pressable>
            );
          })}
        </View>
        <View style={s.rightRow}>
          <LangButton onPress={onLang} />
          <Pressable onPress={() => router.push("/booking")} accessibilityRole="link" style={s.bookBtn} testID="nav-book">
            <Icon name="calendar-check" size={18} color={colors.onBrandPrimary} />
            {isDesktop ? <Text style={s.bookTxt}>{t("nav.book")}</Text> : null}
          </Pressable>
        </View>
      </View>
    </View>
  );
}

function LangButton({ onPress }: { onPress: () => void }) {
  const s = useStyles();
  const { colors } = useTheme();
  return (
    <Pressable
      testID="header-lang"
      onPress={onPress}
      style={s.langBtn}
      hitSlop={8}
      accessibilityRole="button"
      // Starts with the visible code (e.g. "EN") so voice control users can say what they see.
      accessibilityLabel={`${(i18n.language || "it").slice(0, 2).toUpperCase()} · ${i18n.t("ui.lang.change")}`}
    >
      <Text style={s.flagSmall}>{SUPPORTED_LANGUAGES.find((l) => l.code === i18n.language)?.flag ?? "🌐"}</Text>
      <Text style={s.langCode}>{(i18n.language || "it").slice(0, 2).toUpperCase()}</Text>
      <Icon name="chevron-down" size={16} color={colors.onSurfaceSecondary} />
    </Pressable>
  );
}

export function Header({
  title,
  kicker,
  showBack,
  showLang = true,
  right,
  hideTitleOnWide,
  titleHidden,
}: {
  title: string;
  kicker?: string;
  showBack?: boolean;
  showLang?: boolean;
  right?: React.ReactNode;
  hideTitleOnWide?: boolean;
  /** On phones, keep the title out of sight (e.g. while the page shows it large on its photo). */
  titleHidden?: boolean;
}) {
  const insets = useSafeAreaInsets();
  const s = useStyles();
  const { colors } = useTheme();
  const [langOpen, setLangOpen] = useState(false);
  const { wide, content } = useLayout();

  return (
    <View style={wide ? null : [s.wrap, { paddingTop: insets.top + spacing.sm }]}>
      {wide ? <NavBar onLang={() => setLangOpen(true)} /> : null}
      {wide && hideTitleOnWide ? null : (
      <View style={wide ? s.wideTitleWrap : null}>
      <View style={[s.row, wide && content]}>
        <View style={s.left}>
          {showBack ? (
            <Pressable testID="header-back" onPress={() => router.back()} style={s.iconBtn} hitSlop={10}>
              <Icon name="chevron-left" size={26} color={colors.onSurface} />
            </Pressable>
          ) : null}
          <View style={{ flexShrink: 1 }}>
            {kicker ? <Text style={s.kicker}>{kicker.toUpperCase()}</Text> : null}
            <Text
              style={[s.title, wide && s.titleWide, titleHidden && !wide && { opacity: 0 }]}
              numberOfLines={1}
              // The page's main heading, unless the page shows its own (home hero, name on the photo).
              role={hideTitleOnWide || titleHidden ? undefined : "heading"}
              aria-level={hideTitleOnWide || titleHidden ? undefined : 1}
              accessibilityElementsHidden={titleHidden && !wide}
              importantForAccessibility={titleHidden && !wide ? "no-hide-descendants" : "auto"}
            >
              {title}
            </Text>
          </View>
        </View>
        <View style={s.rightRow}>
          {right}
          {showLang && !wide ? <LangButton onPress={() => setLangOpen(true)} /> : null}
        </View>
      </View>
      </View>
      )}

      <Modal visible={langOpen} transparent animationType="fade" onRequestClose={() => setLangOpen(false)}>
        <Pressable style={s.backdrop} onPress={() => setLangOpen(false)}>
          <View style={s.sheet}>
            <Text style={s.sheetTitle}>Lingua · Language</Text>
            {SUPPORTED_LANGUAGES.map((l) => {
              const active = l.code === i18n.language;
              return (
                <Pressable
                  key={l.code}
                  testID={`lang-${l.code}`}
                  style={[s.langRow, active && { backgroundColor: colors.surfaceTertiary }]}
                  onPress={() => {
                    i18n.changeLanguage(l.code);
                    setLangOpen(false);
                  }}
                >
                  <Text style={s.flag}>{l.flag}</Text>
                  <Text style={s.langLabel}>{l.label}</Text>
                  {active ? <Icon name="check" size={20} color={colors.brandPrimary} /> : null}
                </Pressable>
              );
            })}
          </View>
        </Pressable>
      </Modal>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  wrap: {
    backgroundColor: c.surface,
    paddingHorizontal: spacing.md,
    paddingBottom: spacing.sm,
    borderBottomWidth: 1,
    borderBottomColor: c.divider,
  },
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", minHeight: 44 },
  navWrap: { backgroundColor: c.surfaceSecondary, borderBottomWidth: 1, borderBottomColor: c.divider, paddingVertical: 12 },
  navRow: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  brand: { gap: 1 },
  brandName: { color: c.onSurface, fontSize: 22, fontFamily: fonts.heading },
  navLinks: { flex: 1, flexDirection: "row", justifyContent: "center", gap: spacing.xs },
  navLink: { paddingHorizontal: 14, paddingVertical: 9, borderRadius: radius.pill },
  navLinkOn: { backgroundColor: c.terracottaSoft },
  navTxt: { color: c.onSurfaceSecondary, fontSize: 15, fontWeight: "600", fontFamily: fonts.body },
  navTxtOn: { color: c.brandText },
  bookBtn: { flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: c.brandPrimary, height: 42, paddingHorizontal: 18, borderRadius: radius.pill },
  bookTxt: { color: c.onBrandPrimary, fontSize: 15, fontWeight: "700", fontFamily: fonts.body },
  wideTitleWrap: { backgroundColor: c.surface, paddingTop: spacing.lg, paddingBottom: spacing.sm },
  titleWide: { fontSize: 34 },
  left: { flexDirection: "row", alignItems: "center", gap: spacing.xs, flexShrink: 1 },
  iconBtn: { padding: 4, marginLeft: -4 },
  kicker: { color: c.brandText, fontSize: 12, letterSpacing: 2, fontWeight: "700", fontFamily: fonts.body },
  title: { color: c.onSurface, fontSize: 24, fontFamily: fonts.heading },
  rightRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  langBtn: {
    height: 40,
    paddingLeft: 10,
    paddingRight: 6,
    borderRadius: radius.pill,
    backgroundColor: c.surfaceTertiary,
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    borderWidth: 1,
    borderColor: c.border,
  },
  flagSmall: { fontSize: 18 },
  langCode: { color: c.onSurface, fontSize: 13, fontWeight: "700", fontFamily: fonts.body, letterSpacing: 0.5 },
  flag: { fontSize: 20 },
  backdrop: { flex: 1, backgroundColor: "rgba(44,42,40,0.45)", justifyContent: "center", padding: spacing.lg },
  sheet: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: spacing.md, gap: 4 },
  sheetTitle: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading, marginBottom: spacing.sm },
  langRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: 14,
    paddingHorizontal: spacing.md,
    borderRadius: radius.md,
  },
  langLabel: { flex: 1, color: c.onSurface, fontSize: 16, fontFamily: fonts.body, fontWeight: "500" },
}));
