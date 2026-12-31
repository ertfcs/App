import React, { useEffect, useState } from "react";
import { View, Text, Pressable, Platform, Linking, Alert, RefreshControl } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import * as Clipboard from "expo-clipboard";
import * as DocumentPicker from "expo-document-picker";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, SectionTitle, Loading, EmptyState, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api, API_BASE } from "@/src/lib/api";

type Reel = {
  id: string;
  title: string;
  caption: string;
  hashtags: string;
  channels: string[];
  status: "da_fare" | "pronto" | "in_buffer" | "pubblicato";
  planned_date: string;
  notes: string;
  size: number;
  has_video: boolean;
  created_at: string;
};

const STATUSES: { key: Reel["status"]; label: string }[] = [
  { key: "da_fare", label: "Da fare" },
  { key: "pronto", label: "Pronto" },
  { key: "in_buffer", label: "In Buffer" },
  { key: "pubblicato", label: "Pubblicato" },
];
const CHANNELS = [
  { key: "instagram", label: "Instagram" },
  { key: "tiktok", label: "TikTok" },
];

const mb = (b?: number | null) => (b == null ? "—" : `${(b / 1024 / 1024).toFixed(1)} MB`);

export default function AdminReels() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();

  const [title, setTitle] = useState("");
  const [caption, setCaption] = useState("");
  const [hashtags, setHashtags] = useState("");
  const [file, setFile] = useState<DocumentPicker.DocumentPickerAsset | null>(null);
  const [uploading, setUploading] = useState(false);
  const [filter, setFilter] = useState<string>("all");

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const reels = useQuery({
    queryKey: ["reels"],
    enabled: !!token,
    queryFn: async () => (await api.get<Reel[]>("/admin/reels")).data,
  });
  const storage = useQuery({
    queryKey: ["reels-storage"],
    enabled: !!token,
    queryFn: async () => (await api.get("/admin/reels/storage")).data,
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["reels"] });
    qc.invalidateQueries({ queryKey: ["reels-storage"] });
  };

  const pick = async () => {
    const res = await DocumentPicker.getDocumentAsync({ type: ["video/mp4", "video/quicktime"], copyToCacheDirectory: true });
    if (res.canceled || !res.assets?.[0]) return;
    const a = res.assets[0];
    if (a.size && a.size > 30 * 1024 * 1024) {
      toast.show("Video troppo grande: comprimilo sotto i 30 MB", "error");
      return;
    }
    setFile(a);
    if (!title.trim()) setTitle((a.name || "").replace(/\.[^.]+$/, "").replace(/[_-]+/g, " "));
  };

  const upload = async () => {
    if (!file || !title.trim()) {
      toast.show("Scegli un video e scrivi un titolo", "error");
      return;
    }
    setUploading(true);
    try {
      const fd = new FormData();
      const type = file.mimeType || "video/mp4";
      if (Platform.OS === "web" && (file as any).file) fd.append("file", (file as any).file as Blob, file.name);
      else fd.append("file", { uri: file.uri, name: file.name || "reel.mp4", type } as any);
      fd.append("title", title.trim());
      fd.append("caption", caption.trim());
      fd.append("hashtags", hashtags.trim());
      fd.append("channels", "instagram,tiktok");
      fd.append("status", "pronto");
      await api.post("/admin/reels", fd, { headers: { "Content-Type": "multipart/form-data" }, timeout: 300000 });
      setFile(null);
      setTitle("");
      setCaption("");
      setHashtags("");
      toast.show("Reel caricato", "success");
      refresh();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Caricamento non riuscito", "error");
    } finally {
      setUploading(false);
    }
  };

  if (loading || !token) return <Loading />;

  const list = (reels.data ?? []).filter((r) => filter === "all" || r.status === filter);
  const counts = Object.fromEntries(STATUSES.map((st) => [st.key, (reels.data ?? []).filter((r) => r.status === st.key).length]));

  return (
    <View style={s.screen}>
      <Header title="Reel" kicker="Marketing" showBack showLang={false} />
      <KeyboardAwareScrollView
        contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.md }}
        bottomOffset={24}
        showsVerticalScrollIndicator={false}
        refreshControl={<RefreshControl refreshing={false} onRefresh={refresh} tintColor={colors.brandPrimary} />}
      >
        <Text style={s.intro}>
          I video per Instagram e TikTok, con didascalia e hashtag pronti da copiare. Prima di pubblicare controlla che nel video non
          ci siano prezzi, codici o password. Quando segni un reel come «Pubblicato» il video viene tolto dal sito per non occupare
          spazio: titolo, didascalia e data restano.
        </Text>

        {storage.data ? (
          <Card style={{ gap: 6 }}>
            <View style={s.rowBetween}>
              <Text style={s.chipTxt}>Spazio per i video</Text>
              <Text style={s.chipTxt}>{mb(storage.data.videos_bytes)} di {mb(storage.data.cap_bytes)}</Text>
            </View>
            <View style={s.bar}>
              <View style={[s.barFill, { width: `${Math.min(100, Math.round((100 * storage.data.videos_bytes) / storage.data.cap_bytes))}%`, backgroundColor: storage.data.videos_bytes > 0.85 * storage.data.cap_bytes ? colors.error : colors.brandPrimary }]} />
            </View>
            {storage.data.videos_bytes > 0.85 * storage.data.cap_bytes ? (
              <Text style={[s.muted, { color: colors.error }]}>Quasi pieno: segna come «Pubblicato» o elimina i reel già usati.</Text>
            ) : null}
          </Card>
        ) : null}

        <Card style={{ gap: spacing.sm }}>
          <SectionTitle kicker="Nuovo" title="Carica un reel" />
          <Button testID="reel-pick" label={file ? file.name || "Video scelto" : "Scegli il video (MP4)"} icon="movie-open-outline" variant="olive" onPress={pick} />
          {file?.size ? <Text style={s.muted}>{mb(file.size)} · consigliato sotto i 10 MB</Text> : null}
          <Field value={title} onChangeText={setTitle} placeholder="Titolo (es. Oggi dove faccio il bagno?)" icon="format-title" testID="reel-title" />
          <Field value={caption} onChangeText={setCaption} placeholder="Didascalia" icon="text" multiline testID="reel-caption" />
          <Field value={hashtags} onChangeText={setHashtags} placeholder="#trappeto #estate2027 …" icon="pound" autoCapitalize="none" testID="reel-hashtags" />
          <Button testID="reel-upload" label="Carica" icon="upload" onPress={upload} loading={uploading} disabled={!file} />
        </Card>

        <View style={s.filters}>
          {[{ key: "all", label: `Tutti (${reels.data?.length ?? 0})` }, ...STATUSES.map((st) => ({ key: st.key, label: `${st.label} (${counts[st.key] ?? 0})` }))].map((f) => (
            <Pressable key={f.key} onPress={() => setFilter(f.key)} style={[s.chip, filter === f.key && s.chipOn]} accessibilityRole="button">
              <Text style={[s.chipTxt, filter === f.key && s.chipTxtOn]}>{f.label}</Text>
            </Pressable>
          ))}
        </View>

        {reels.isLoading ? (
          <Loading />
        ) : list.length === 0 ? (
          <EmptyState icon="movie-open-outline" title="Nessun reel" subtitle="Carica il primo video qui sopra." />
        ) : (
          list.map((r) => <ReelCard key={r.id} reel={r} token={token} onChanged={refresh} />)
        )}
      </KeyboardAwareScrollView>
    </View>
  );
}

function ReelCard({ reel, token, onChanged }: { reel: Reel; token: string; onChanged: () => void }) {
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const [caption, setCaption] = useState(reel.caption);
  const [hashtags, setHashtags] = useState(reel.hashtags);
  const [date, setDate] = useState(reel.planned_date || "");
  const [saving, setSaving] = useState(false);
  const [showVideo, setShowVideo] = useState(false);
  const videoUrl = `${API_BASE}/admin/reels/${reel.id}/video?token=${encodeURIComponent(token)}`;
  const dirty = caption !== reel.caption || hashtags !== reel.hashtags || date !== (reel.planned_date || "");

  const save = async (patch: Partial<Reel>) => {
    setSaving(true);
    try {
      await api.put(`/admin/reels/${reel.id}`, patch);
      onChanged();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Non salvato", "error");
    } finally {
      setSaving(false);
    }
  };

  const copy = async () => {
    await Clipboard.setStringAsync([caption.trim(), hashtags.trim()].filter(Boolean).join("\n\n"));
    toast.show("Didascalia copiata", "success");
  };

  const remove = () => {
    const go = async () => {
      try {
        await api.delete(`/admin/reels/${reel.id}`);
        onChanged();
      } catch {
        toast.show("Non eliminato", "error");
      }
    };
    if (Platform.OS === "web") {
      if (window.confirm(`Eliminare «${reel.title}»?`)) go();
    } else {
      Alert.alert("Eliminare il reel?", reel.title, [
        { text: "Annulla", style: "cancel" },
        { text: "Elimina", style: "destructive", onPress: go },
      ]);
    }
  };

  const setStatus = (k: Reel["status"]) => {
    if (k === reel.status) return;
    if (k !== "pubblicato" || !reel.has_video) return save({ status: k });
    const msg = "Il video verrà tolto dal sito per liberare spazio (resta su Instagram/TikTok). Titolo e didascalia restano.";
    if (Platform.OS === "web") {
      if (window.confirm(msg)) save({ status: k });
    } else {
      Alert.alert("Segnare come pubblicato?", msg, [
        { text: "Annulla", style: "cancel" },
        { text: "Pubblicato", onPress: () => save({ status: k }) },
      ]);
    }
  };

  const toggleChannel = (k: string) => {
    const next = reel.channels.includes(k) ? reel.channels.filter((c) => c !== k) : [...reel.channels, k];
    save({ channels: next });
  };

  return (
    <Card style={{ gap: spacing.sm }} testID={`reel-${reel.id}`}>
      <View style={s.rowBetween}>
        <Text style={s.title} numberOfLines={2}>{reel.title}</Text>
        <Text style={s.muted}>{reel.has_video ? mb(reel.size) : "video tolto"}</Text>
      </View>

      {reel.has_video && showVideo && Platform.OS === "web"
        ? React.createElement("video", { src: videoUrl, controls: true, playsInline: true, style: { width: "100%", maxHeight: 520, borderRadius: 12, background: "#000" } })
        : null}
      <View style={s.row}>
        {reel.has_video ? (
        <Button
          small
          variant="outline"
          icon="play-circle-outline"
          label={Platform.OS === "web" ? (showVideo ? "Nascondi video" : "Guarda") : "Guarda / scarica"}
          onPress={() => (Platform.OS === "web" ? setShowVideo(!showVideo) : Linking.openURL(videoUrl))}
        />
        ) : null}
        {reel.has_video && Platform.OS === "web" ? <Button small variant="outline" icon="download" label="Scarica" onPress={() => Linking.openURL(videoUrl)} /> : null}
        <Button small variant="olive" icon="content-copy" label="Copia didascalia" onPress={copy} />
      </View>

      <View style={s.filters}>
        {STATUSES.map((st) => (
          <Pressable key={st.key} onPress={() => setStatus(st.key)} style={[s.chip, reel.status === st.key && s.chipOn]} accessibilityRole="button">
            <Text style={[s.chipTxt, reel.status === st.key && s.chipTxtOn]}>{st.label}</Text>
          </Pressable>
        ))}
      </View>
      <View style={s.filters}>
        {CHANNELS.map((c) => {
          const on = reel.channels.includes(c.key);
          return (
            <Pressable key={c.key} onPress={() => toggleChannel(c.key)} style={[s.chip, on && s.chipOn]} accessibilityRole="checkbox" accessibilityState={{ checked: on }}>
              <Text style={[s.chipTxt, on && s.chipTxtOn]}>{on ? "✓ " : ""}{c.label}</Text>
            </Pressable>
          );
        })}
      </View>

      <Field value={date} onChangeText={setDate} placeholder="Data prevista (AAAA-MM-GG)" icon="calendar" autoCapitalize="none" />
      <Field value={caption} onChangeText={setCaption} placeholder="Didascalia" icon="text" multiline />
      <Field value={hashtags} onChangeText={setHashtags} placeholder="Hashtag" icon="pound" autoCapitalize="none" />
      <View style={s.row}>
        <Button small label="Salva" icon="content-save-outline" disabled={!dirty} loading={saving} onPress={() => save({ caption, hashtags, planned_date: date })} />
        <Pressable onPress={remove} style={s.delBtn} accessibilityRole="button" hitSlop={6}>
          <Icon name="trash-can-outline" size={18} color={colors.error} />
          <Text style={[s.chipTxt, { color: colors.error }]}>Elimina</Text>
        </Pressable>
      </View>
    </Card>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  intro: { fontFamily: fonts.body, fontSize: 14, lineHeight: 20, color: c.onSurfaceSecondary },
  muted: { fontFamily: fonts.body, fontSize: 12, color: c.onSurfaceSecondary },
  title: { flex: 1, fontFamily: fonts.heading, fontSize: 17, fontWeight: "700" as const, color: c.onSurface },
  row: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, alignItems: "center" },
  rowBetween: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: spacing.sm },
  filters: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  chip: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  chipOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  chipTxt: { fontFamily: fonts.body, fontSize: 13, fontWeight: "600" as const, color: c.onSurface },
  chipTxtOn: { color: c.onBrand },
  bar: { height: 8, borderRadius: 4, backgroundColor: c.surfaceTertiary, overflow: "hidden" },
  barFill: { height: 8, borderRadius: 4 },
  delBtn: { flexDirection: "row", alignItems: "center", gap: 4, marginLeft: "auto", paddingVertical: 6 },
}));
