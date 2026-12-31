import React from "react";
import { View, Text, Pressable, Linking, Image } from "react-native";
import { useTranslation } from "react-i18next";

import { Icon } from "./Icon";
import { useToast } from "./ui";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useItineraries, useBrochures, Brochure } from "@/src/lib/queries";
import { API_BASE } from "@/src/lib/api";
import i18n from "@/src/i18n";

// Matteo's brochures (Italian PDFs served by the backend); he picks in the admin who can open them.
export const BROCHURE_COVERS: Record<string, any> = {
  "palermo-arabo-normanna": require("../../assets/images/brochures/palermo-arabo-normanna.jpg"),
  "sicilia-antica": require("../../assets/images/brochures/sicilia-antica.jpg"),
  "vino-sicilia-occidentale": require("../../assets/images/brochures/vino-sicilia-occidentale.jpg"),
};
const BROCHURE_KEY: Record<string, string> = { "palermo-arabo-normanna": "unesco", "sicilia-antica": "archeo", "vino-sicilia-occidentale": "vino" };

// Public library of ready-made itineraries curated by Matteo (PDF downloads), after his brochures.
export function SuggestedItineraries({ code, hideTitle }: { code: string; hideTitle?: boolean }) {
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const list = useItineraries(i18n.language);
  const items = list.data ?? [];
  const brochures = (useBrochures().data ?? []).filter((b) => BROCHURE_KEY[b.slug]);
  const lang = (i18n.language || "it").slice(0, 2);

  const openBrochure = (b: Brochure) => {
    if (b.visibility === "code_only" && !code) return toast.show(t("guest.code_required"), "error");
    const q = code ? `?code=${encodeURIComponent(code)}` : "";
    Linking.openURL(`${API_BASE}/brochures/${b.slug}.pdf${q}`).catch(() => {});
  };

  const download = (it: any) => {
    if (!it.has_pdf) return;
    if (it.visibility !== "public" && !code) return toast.show(t("guest.code_required"), "error");
    const q = code ? `?code=${encodeURIComponent(code)}` : "";
    Linking.openURL(`${API_BASE}/itineraries/${it.slug}/pdf${q}`).catch(() => {});
  };

  return (
    <View style={{ gap: spacing.sm }} testID="suggested-itineraries">
      {hideTitle ? null : <Text style={s.title}>{t("guest.suggested_title")}</Text>}
      {brochures.map((b) => (
        <Pressable
          key={b.slug}
          testID={`brochure-${b.slug}`}
          style={s.card}
          accessibilityRole="link"
          accessibilityLabel={`${b.title}, ${t("itin.brochure_open")}`}
          onPress={() => openBrochure(b)}
        >
          <Image source={BROCHURE_COVERS[b.slug]} style={s.cover} accessibilityIgnoresInvertColors />
          <View style={{ flex: 1 }}>
            <Text style={s.kick}>{t(`itin.brochure_${BROCHURE_KEY[b.slug]}_kicker`)}</Text>
            <Text style={s.name}>{b.title}</Text>
            <Text style={s.preview} numberOfLines={3}>{t(`itin.brochure_${BROCHURE_KEY[b.slug]}_desc`)}</Text>
            <Text style={s.meta}>{t("itin.brochure_meta", { count: b.pages })}{lang !== "it" ? ` · ${t("itin.brochure_lang")}` : ""}</Text>
          </View>
          <Icon name={b.visibility === "public" || code ? "file-pdf-box" : "lock-outline"} size={24} color={colors.brandPrimary} />
        </Pressable>
      ))}
      {items.length === 0 && brochures.length === 0 && hideTitle ? (
        <Text style={s.empty} testID="suggested-empty">{t("itin.suggested_empty")}</Text>
      ) : null}
      {items.map((it: any) => (
        <Pressable key={it.id} testID={`sugg-${it.slug}`} style={s.card} onPress={() => download(it)}>
          <View style={{ flex: 1 }}>
            <Text style={s.name}>{it.title}</Text>
            <Text style={s.meta}>{t("plan.days_count", { count: it.days })}{it.theme ? ` · ${it.theme}` : ""}</Text>
            {it.preview_text ? <Text style={s.preview} numberOfLines={3}>{it.preview_text}</Text> : null}
          </View>
          {it.has_pdf ? (
            <Icon name={it.visibility === "public" || code ? "file-pdf-box" : "lock-outline"} size={24} color={colors.brandPrimary} />
          ) : null}
        </Pressable>
      ))}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  empty: { color: c.muted, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  title: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading, marginTop: spacing.sm },
  card: { flexDirection: "row", alignItems: "center", gap: spacing.sm, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: spacing.md, borderWidth: 1, borderColor: c.border },
  cover: { width: 64, height: 91, borderRadius: 6, backgroundColor: c.border },
  kick: { color: c.brandText, fontSize: 11, fontFamily: fonts.body, fontWeight: "700", letterSpacing: 0.8, textTransform: "uppercase", marginBottom: 2 },
  name: { color: c.onSurface, fontSize: 15, fontFamily: fonts.heading },
  meta: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginTop: 2 },
  preview: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body, lineHeight: 19, marginTop: 4 },
}));
