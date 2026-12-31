import React, { useEffect, useRef, useState } from "react";
import { View, Text, ScrollView, Pressable, Linking } from "react-native";
import { useLocalSearchParams } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Loading, EmptyState } from "@/src/components/ui";
import { makeStyles } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { api } from "@/src/lib/api";

type Winery = {
  key: string; n: number; name: string; place: string; experiences: string[];
  when: string; book: string; url: string; verified_at?: string | null;
};

/** «**€40** · 1 h» → testo con il grassetto sui prezzi, come nella brochure. */
function Rich({ text, style, boldStyle }: { text: string; style: any; boldStyle: any }) {
  const parts = text.split("**");
  return (
    <Text style={style}>
      {parts.map((p, i) => (i % 2 ? <Text key={i} style={boldStyle}>{p}</Text> : p))}
    </Text>
  );
}

export default function WineriesScreen() {
  const s = useStyles();
  const { t, i18n } = useTranslation();
  const { c } = useLocalSearchParams<{ c?: string }>();
  const scroll = useRef<ScrollView>(null);
  const [ys, setYs] = useState<Record<string, number>>({});

  const q = useQuery<{ wineries: Winery[] }>({
    queryKey: ["wineries", (i18n.language || "it").slice(0, 2)],
    queryFn: async () => (await api.get("/wineries", { params: { lang: (i18n.language || "it").slice(0, 2) } })).data,
  });

  // arrivando dal QR di una cantina, la pagina si apre su quella cantina
  useEffect(() => {
    if (c && ys[c] !== undefined) scroll.current?.scrollTo({ y: Math.max(ys[c] - 8, 0), animated: false });
  }, [c, ys]);

  const fmt = (iso?: string | null) =>
    iso ? new Date(iso).toLocaleDateString(i18n.language || "it", { month: "long", year: "numeric" }) : "";

  return (
    <View style={s.screen}>
      <Header title={t("wineries.title")} kicker={t("wineries.kicker")} showBack />
      <ScrollView ref={scroll} contentContainerStyle={s.content}>
        <Text style={s.intro}>{t("wineries.intro")}</Text>
        {q.isLoading ? (
          <Loading />
        ) : !q.data?.wineries.length ? (
          <EmptyState icon="glass-wine" title={t("wineries.empty")} />
        ) : (
          q.data.wineries.map((w) => (
            <View
              key={w.key}
              style={[s.card, c === w.key && s.cardActive]}
              onLayout={(e) => {
                const y = e.nativeEvent.layout.y;
                setYs((prev) => (prev[w.key] === y ? prev : { ...prev, [w.key]: y }));
              }}
              testID={`winery-${w.key}`}
            >
              <View style={s.head}>
                <View style={s.num}><Text style={s.numText}>{w.n}</Text></View>
                <View style={{ flex: 1 }}>
                  <Text style={s.name}>{w.name}</Text>
                  <Text style={s.place}>{w.place}</Text>
                </View>
              </View>
              {w.experiences.map((e, i) => (
                <View key={i} style={s.bulletRow}>
                  <Text style={s.bullet}>•</Text>
                  <Rich text={e} style={s.body} boldStyle={s.bold} />
                </View>
              ))}
              {w.when ? <Rich text={w.when} style={s.when} boldStyle={s.bold} /> : null}
              {w.book ? (
                <Text style={s.body}>
                  <Text style={s.bold}>{t("wineries.book")}: </Text>
                  {w.book.split("**").join("")}
                </Text>
              ) : null}
              <View style={s.footer}>
                <Pressable onPress={() => Linking.openURL(w.url)} accessibilityRole="link" hitSlop={6}>
                  <Text style={s.link}>{t("wineries.official")}</Text>
                </Pressable>
                {w.verified_at ? <Text style={s.verified}>{t("wineries.verified", { date: fmt(w.verified_at) })}</Text> : null}
              </View>
            </View>
          ))
        )}
        <Text style={s.note}>{t("wineries.note")}</Text>
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  content: { padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.sm, maxWidth: 760, width: "100%", alignSelf: "center" },
  intro: { color: c.onSurfaceSecondary, fontSize: 15, lineHeight: 22, fontFamily: fonts.body, marginBottom: spacing.xs },
  card: { backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: spacing.md, gap: 6, borderWidth: 1, borderColor: c.border },
  cardActive: { borderColor: c.brandPrimary, borderWidth: 2 },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginBottom: 4 },
  num: { width: 30, height: 30, borderRadius: 15, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
  numText: { color: c.onBrandPrimary, fontFamily: fonts.body, fontWeight: "700", fontSize: 14 },
  name: { color: c.onSurface, fontFamily: fonts.heading, fontSize: 19 },
  place: { color: c.muted, fontFamily: fonts.body, fontSize: 13 },
  bulletRow: { flexDirection: "row", gap: 6 },
  bullet: { color: c.brandPrimary, fontSize: 15, lineHeight: 21 },
  body: { flex: 1, color: c.onSurface, fontFamily: fonts.body, fontSize: 15, lineHeight: 21 },
  bold: { fontWeight: "700" },
  when: { color: c.onSurfaceSecondary, fontFamily: fonts.body, fontSize: 14, lineHeight: 20 },
  footer: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: spacing.sm, marginTop: 4 },
  link: { color: c.brandPrimary, fontFamily: fonts.body, fontSize: 14, textDecorationLine: "underline" },
  verified: { color: c.muted, fontFamily: fonts.body, fontSize: 12 },
  note: { color: c.muted, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, marginTop: spacing.sm },
}));
