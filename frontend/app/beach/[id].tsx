import React from "react";
import { ScrollView, View } from "react-native";
import { router, useLocalSearchParams } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Button, EmptyState, Loading } from "@/src/components/ui";
import { BeachCard } from "@/src/components/GuideCards";
import { beachExtras } from "@/src/components/GuestExamples";
import { makeStyles } from "@/src/theme";
import { spacing } from "@/src/lib/typography";
import { useBeaches, useBeachLinks } from "@/src/lib/beachData";
import { fetchWeather } from "@/src/lib/beachWeather";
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
  const weather = useQuery({ queryKey: ["beach-weather"], queryFn: fetchWeather, staleTime: 10 * 60 * 1000 });
  const beach = beaches.data?.find((b) => b.id === id);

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
      <Header title={beach.name} kicker={t("ui.beaches.kicker")} showBack showLang={false} />
      <ScrollView
        contentContainerStyle={[{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.md }, layout.content, layout.wide && { maxWidth: 720 }]}
        showsVerticalScrollIndicator={false}
      >
        <BeachCard beach={beach} windName={weather.data?.windName ?? ""} link={links.get(beach.id)} {...beachExtras(beach, t)} />
        <Button testID="beach-all" label={t("ui.beaches.all_beaches")} icon="beach" variant="outline" onPress={() => router.push("/beaches")} />
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
}));
