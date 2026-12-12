import React from "react";
import { View } from "react-native";
import { router } from "expo-router";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Button, EmptyState } from "@/src/components/ui";
import { makeStyles } from "@/src/theme";
import { spacing } from "@/src/lib/typography";

// Shown for addresses that do not exist (the server also answers them with a 404 status).
export default function NotFound() {
  const { t } = useTranslation();
  const s = useStyles();
  return (
    <View style={s.screen}>
      <Header title={t("not_found.title")} showBack={false} />
      <View style={s.body}>
        <EmptyState icon="map-marker-question-outline" title={t("not_found.title")} subtitle={t("not_found.text")} />
        <Button testID="not-found-home" label={t("not_found.home")} icon="home-outline" onPress={() => router.replace("/")} />
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  body: { flex: 1, alignItems: "center", justifyContent: "center", padding: spacing.lg, gap: spacing.md },
}));
