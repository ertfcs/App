import React, { useRef, useState } from "react";
import { ScrollView, View } from "react-native";
import { router, useLocalSearchParams } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Button, EmptyState, Loading } from "@/src/components/ui";
import { BeachCard } from "@/src/components/GuideCards";
import { beachExtras } from "@/src/components/GuestExamples";
import { BathingBox, BeachPlaces } from "@/src/components/BeachZone";
import { makeStyles } from "@/src/theme";
import { spacing } from "@/src/lib/typography";
import { useBeaches, useBeachLinks } from "@/src/lib/beachData";
import { fetchPointWeather, fetchWeather, nearestZone, pointKey } from "@/src/lib/beachWeather";
import { usePois } from "@/src/lib/queries";
import { useLayout } from "@/src/lib/layout";

// One beach of the guide on its own page: opened from the attractions ("Swimming here") and found by search engines.
export default function BeachDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { t } = useTranslation();
  const s = useStyles();
  const layout = useLayout();
  const beaches = useBeaches();
  const pois = usePois();
  const links = useBeachLinks(pois.data);
  const weather = useQuery({ queryKey: ["beach-weather"], queryFn: fetchWeather, staleTime: 10 * 60 * 1000, retry: 1 });
  const beach = beaches.data?.find((b) => b.id === id);
  // Wind and waves at each beach: same request (and cache) as the beaches page.
  const all = beaches.data ?? [];
  const pointsKey = all.map((b) => pointKey(b.lat, b.lng)).sort().join(";");
  const points = useQuery({
    queryKey: ["beach-points", pointsKey],
    queryFn: () => fetchPointWeather(all),
    staleTime: 30 * 60 * 1000,
    retry: 1,
    enabled: beaches.isSuccess && all.length > 0,
  });
  const here = beach ? points.data?.get(pointKey(beach.lat, beach.lng)) : undefined;
  // the card shows the name under its photo: the top bar shows it only once that has scrolled away
  const nameAt = useRef(0);
  const [pastName, setPastName] = useState(false);

  if (beaches.isLoading) return <Loading />;
  if (!beach) {
    return (
      <View style={s.screen}>
        <Header title="—" showBack showLang={false} />
        <EmptyState icon="beach" title={t("ui.beaches.not_found")} />
      </View>
    );
  }

  return (
    <View style={s.screen}>
      <Header title={beach.name} kicker={t("ui.beaches.kicker")} showBack showLang={false} titleHidden={!pastName} />
      <ScrollView
        scrollEventThrottle={32}
        onScroll={(e) => {
          const past = e.nativeEvent.contentOffset.y > nameAt.current;
          if (past !== pastName) setPastName(past);
        }}
        contentContainerStyle={[{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.md }, layout.content, layout.wide && { maxWidth: 720 }]}
        showsVerticalScrollIndicator={false}
      >
        <View onLayout={(e) => { nameAt.current = (e.nativeEvent.layout.width * 9) / 16 + 30; }}>
        <BeachCard
          beach={beach}
          windName={here?.windName || nearestZone(weather.data?.zones ?? [], beach.lat, beach.lng)?.windName || weather.data?.windName || ""}
          wave={here?.windName ? here.wave : nearestZone(weather.data?.zones ?? [], beach.lat, beach.lng)?.wave}
          link={links.get(beach.id)} {...beachExtras(beach, t)} />
        </View>
        <BathingBox beachId={beach.id} />
        <BeachPlaces beach={beach} />
        <Button testID="beach-all" label={t("ui.beaches.all_beaches")} icon="beach" variant="outline" onPress={() => router.push("/beaches")} />
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
}));
