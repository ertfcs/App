import React, { useState } from "react";
import { View, Pressable, ScrollView, Text } from "react-native";
import { Photo } from "@/src/components/Photo";
import { useTranslation } from "react-i18next";

import { Header } from "@/src/components/Header";
import { Loading } from "@/src/components/ui";
import { PhotoViewer } from "@/src/components/PhotoViewer";
import { makeStyles } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAllPhotos } from "@/src/lib/queries";
import { imgUri } from "@/src/lib/api";
import { useLayout, useScreenSize } from "@/src/lib/layout";

// Every photo: the house first, then the gallery. Tap one to open it full screen.
export default function PhotosScreen() {
  const layout = useLayout();
  const { t } = useTranslation();
  const s = useStyles();
  const { width } = useScreenSize();
  const photos = useAllPhotos();
  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  const cols = width >= 760 ? 3 : 2;
  // exact cell width, so a last row with fewer photos keeps the same size instead of stretching
  const [gridW, setGridW] = useState(0);
  const cellW = gridW ? (gridW - spacing.sm * (cols - 1)) / cols : undefined;
  // the first photo goes full width only when that leaves every row full (15 photos: 3 columns of 5 rows)
  const wideFirst = (photos.data.length - 1) % cols === 0;

  return (
    <View style={s.screen}>
      <Header title={t("home_new.photos_title")} kicker={t("home_new.photos_kicker", { count: photos.data.length })} showBack />
      {photos.isLoading ? (
        <Loading />
      ) : (
        <ScrollView contentContainerStyle={[s.content, layout.content]} showsVerticalScrollIndicator={false}>
          <View style={s.grid} onLayout={(e) => setGridW(e.nativeEvent.layout.width)}>
            {photos.data.map((p, i) => (
              <Pressable
                key={p.id}
                testID={`all-photo-${i}`}
                onPress={() => setViewerIndex(i)}
                accessibilityRole="imagebutton"
                style={[s.cell, cellW ? { width: cellW } : { flexBasis: cols === 3 ? "31%" : "47%", flexGrow: 1 }, i === 0 && wideFirst && s.first]}
              >
                <Photo source={{ uri: imgUri(p.data_url, i === 0 && wideFirst ? Math.min(width, 1200) : Math.min(width, 1200) / cols) }} accessibilityLabel={t("ui.photo_alt", { n: i + 1 })} style={s.img} contentFit="cover" />
              </Pressable>
            ))}
          </View>
          {photos.data.length === 0 ? <Text style={s.empty}>—</Text> : null}
        </ScrollView>
      )}
      <PhotoViewer photos={photos.data.map((p) => ({ id: p.id, uri: imgUri(p.data_url, 1000) }))} index={viewerIndex} onClose={() => setViewerIndex(null)} />
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  cell: { aspectRatio: 4 / 3, borderRadius: radius.md, overflow: "hidden", backgroundColor: c.surfaceTertiary },
  first: { width: "100%" },
  img: { width: "100%", height: "100%" },
  empty: { color: c.muted, fontFamily: fonts.body, textAlign: "center", marginTop: spacing.xl },
}));
