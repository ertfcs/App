import React, { useEffect, useRef, useState } from "react";
import { View, Text, ScrollView, Pressable, Modal, Switch, RefreshControl, Image } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, Loading, EmptyState, ChipRow, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";
import { downloadAuthedFile, uploadAuthedFile } from "@/src/lib/adminFiles";
import { confirmAction } from "@/src/lib/confirm";
import { BROCHURE_COVERS } from "@/src/components/SuggestedItineraries";

type Itin = {
  id?: string; title: string; subtitle?: string; days: number; theme?: string; preview_text?: string;
  highlights?: string[]; tags?: string[]; visibility: string; published: boolean; pdf_filename?: string | null; hero_image?: string;
};
const VIS = [
  { key: "public", label: "Pubblico" },
  { key: "preview", label: "Anteprima" },
  { key: "code_only", label: "Solo con codice" },
];
type Broch = { slug: string; title: string; pages: number; filename: string; visibility: string };
const BVIS = [
  { key: "public", label: "Pubblica", icon: "earth" },
  { key: "code_only", label: "Solo con codice", icon: "lock-outline" },
  { key: "hidden", label: "Nascosta", icon: "eye-off-outline" },
] as const;

// Compact dropdown for a brochure's visibility: shows the current choice, opens a small menu under it.
function VisMenu({ value, onSelect, testID }: { value: string; onSelect: (k: string) => void; testID?: string }) {
  const s = useStyles();
  const { colors } = useTheme();
  const ref = useRef<View>(null);
  const [pos, setPos] = useState<{ x: number; y: number; w: number } | null>(null);
  const tone: Record<string, string> = { public: colors.success, code_only: colors.warning, hidden: colors.muted };
  const cur = BVIS.find((v) => v.key === value) ?? BVIS[0];
  const open = () => ref.current?.measureInWindow((x, y, w, h) => setPos({ x, y: y + h + 4, w }));
  return (
    <>
      <Pressable ref={ref} testID={testID} onPress={open} style={[s.dd, { borderColor: tone[cur.key] }]} accessibilityRole="button" accessibilityLabel={`Visibilità: ${cur.label}`}>
        <Icon name={cur.icon as any} size={16} color={tone[cur.key]} />
        <Text style={[s.ddTxt, { color: tone[cur.key] }]}>{cur.label}</Text>
        <Icon name="chevron-down" size={18} color={tone[cur.key]} />
      </Pressable>
      <Modal visible={!!pos} transparent animationType="fade" onRequestClose={() => setPos(null)}>
        <Pressable style={{ flex: 1 }} onPress={() => setPos(null)}>
          {pos ? (
            <View style={[s.ddMenu, { left: pos.x, top: pos.y, minWidth: Math.max(pos.w, 200) }]} accessibilityRole="menu">
              {BVIS.map((v) => (
                <Pressable key={v.key} testID={`${testID}-${v.key}`} accessibilityRole="menuitem" style={s.ddItem} onPress={() => { setPos(null); onSelect(v.key); }}>
                  <Icon name={v.icon as any} size={18} color={tone[v.key]} />
                  <Text style={[s.ddItemTxt, v.key === value && { fontWeight: "700" }]}>{v.label}</Text>
                  {v.key === value ? <Icon name="check" size={18} color={colors.brandPrimary} /> : null}
                </Pressable>
              ))}
            </View>
          ) : null}
        </Pressable>
      </Modal>
    </>
  );
}
const EMPTY: Itin = { title: "", days: 3, visibility: "code_only", published: false };

export default function AdminItineraries() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [edit, setEdit] = useState<(Itin & { hl?: string; tg?: string }) | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const list = useQuery({
    queryKey: ["admin-itineraries"],
    enabled: !!token,
    queryFn: async () => (await api.get("/admin/itineraries")).data.itineraries as Itin[],
  });
  const broch = useQuery({
    queryKey: ["admin-brochures"],
    enabled: !!token,
    queryFn: async () => (await api.get("/admin/brochures")).data.brochures as Broch[],
  });
  const setBrochVis = async (b: Broch, visibility: string) => {
    if (visibility === b.visibility) return;
    try {
      await api.put(`/admin/brochures/${b.slug}`, { visibility });
      toast.show(`${b.title}: ${BVIS.find((v) => v.key === visibility)?.label}`, "success");
      qc.invalidateQueries({ queryKey: ["admin-brochures"] });
      qc.invalidateQueries({ queryKey: ["brochures"] });
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["admin-brochures"] });
    qc.invalidateQueries({ queryKey: ["admin-itineraries"] });
    qc.invalidateQueries({ queryKey: ["itineraries"] });
  };

  const save = async () => {
    if (!edit?.title.trim()) return toast.show("Titolo obbligatorio", "error");
    setBusy(true);
    const body = {
      title: edit.title, subtitle: edit.subtitle || "", days: Number(edit.days) || 1, theme: edit.theme || "",
      preview_text: edit.preview_text || "", hero_image: edit.hero_image || "", visibility: edit.visibility, published: edit.published,
      highlights: (edit.hl ?? (edit.highlights || []).join("\n")).split("\n"),
      tags: (edit.tg ?? (edit.tags || []).join(", ")).split(","),
    };
    try {
      if (edit.id) await api.put(`/admin/itineraries/${edit.id}`, body);
      else await api.post("/admin/itineraries", body);
      toast.show("Itinerario salvato", "success");
      setEdit(null);
      refresh();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setBusy(false);
    }
  };

  const act = async (fn: () => Promise<any>, ok: string) => {
    try {
      const r = await fn();
      if (r !== null) toast.show(ok, "success");
      refresh();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || e?.message || "Errore", "error");
    }
  };

  if (loading || !token) return <Loading />;
  const items = list.data ?? [];

  return (
    <View style={s.screen}>
      <Header
        title="Itinerari pronti"
        kicker="Admin"
        showBack
        showLang={false}
        right={
          <Pressable testID="itin-add" onPress={() => setEdit({ ...EMPTY })} style={s.addBtn} hitSlop={6}>
            <Icon name="plus" size={22} color={colors.onBrandPrimary} />
          </Pressable>
        }
      />
      <ScrollView
        contentContainerStyle={{ padding: spacing.md, gap: spacing.sm, paddingBottom: spacing.xxl }}
        refreshControl={<RefreshControl refreshing={false} onRefresh={refresh} tintColor={colors.brandPrimary} />}
      >
        <Text style={s.label}>BROCHURE DI MATTEO</Text>
        <Text style={s.hint}>Le brochure compaiono agli ospiti in "Itinerari di Matteo". Pubblica: tutti la aprono. Solo con codice: serve il codice di prenotazione. Nascosta: non compare.</Text>
        {broch.isLoading ? <Loading /> : (broch.data ?? []).map((b) => (
          <Card key={b.slug} testID={`broch-${b.slug}`} style={{ gap: 8 }}>
            <View style={{ flexDirection: "row", gap: spacing.sm, alignItems: "center" }}>
              {BROCHURE_COVERS[b.slug] ? <Image source={BROCHURE_COVERS[b.slug]} style={s.cover} accessibilityIgnoresInvertColors /> : null}
              <View style={{ flex: 1, gap: 2 }}>
                <Text style={s.name}>{b.title}</Text>
                <Text style={s.meta}>PDF · {b.pages} pagine</Text>
                <View style={[s.actions, { marginTop: 6, alignItems: "center" }]}>
                  <VisMenu value={b.visibility} onSelect={(k) => setBrochVis(b, k)} testID={`broch-vis-${b.slug}`} />
                  <Act icon="file-pdf-box" label="Apri PDF" testID={`broch-dl-${b.slug}`} onPress={() => act(() => downloadAuthedFile(`/admin/brochures/${b.slug}.pdf`, b.filename, token), "PDF scaricato")} c={colors.olive} s={s} />
                </View>
              </View>
            </View>
          </Card>
        ))}
        <Text style={[s.label, { marginTop: spacing.md }]}>ITINERARI PRONTI</Text>
        <Text style={s.hint}>Gli itinerari pubblicati compaiono agli ospiti in "Itinerari di Matteo". Il PDF si scarica liberamente (Pubblico) o con il codice di prenotazione.</Text>
        {list.isLoading ? <Loading /> : items.length === 0 ? (
          <EmptyState icon="book-open-page-variant-outline" title="Nessun itinerario" subtitle="Tocca + per crearne uno." />
        ) : items.map((it) => (
          <Card key={it.id} testID={`itin-${it.id}`} style={{ gap: 6 }}>
            <View style={s.head}>
              <Text style={s.name}>{it.title}</Text>
              <Text style={[s.pill, { color: it.published ? colors.success : colors.muted }]}>{it.published ? "Pubblicato" : "Bozza"}</Text>
            </View>
            <Text style={s.meta}>{it.days} giorni · {VIS.find((v) => v.key === it.visibility)?.label} · {it.pdf_filename ? "PDF presente" : "nessun PDF"}</Text>
            <View style={s.actions}>
              <Act icon="pencil-outline" label="Modifica" testID={`itin-edit-${it.id}`} onPress={() => setEdit({ ...it })} c={colors.brandPrimary} s={s} />
              <Act icon="upload" label="PDF" testID={`itin-upload-${it.id}`} onPress={() => act(() => uploadAuthedFile(`/admin/itineraries/${it.id}/upload-pdf`, token, ["application/pdf"]), "PDF caricato")} c={colors.olive} s={s} />
              {it.pdf_filename ? (
                <>
                  <Act icon="download" label="Scarica" testID={`itin-dl-${it.id}`} onPress={() => act(() => downloadAuthedFile(`/admin/itineraries/${it.id}/pdf`, "itinerario.pdf", token), "PDF scaricato")} c={colors.olive} s={s} />
                  <Act icon="file-remove-outline" label="Togli PDF" testID={`itin-rmpdf-${it.id}`} onPress={() => act(() => api.delete(`/admin/itineraries/${it.id}/pdf`), "PDF rimosso")} c={colors.warning} s={s} />
                </>
              ) : null}
              <Act icon="trash-can-outline" label="" testID={`itin-del-${it.id}`} onPress={async () => (await confirmAction(`Eliminare "${it.title}"?`)) && act(() => api.delete(`/admin/itineraries/${it.id}`), "Eliminato")} c={colors.error} s={s} />
            </View>
          </Card>
        ))}
      </ScrollView>

      <Modal visible={!!edit} transparent animationType="slide" onRequestClose={() => setEdit(null)}>
        <Pressable style={s.backdrop} onPress={() => setEdit(null)}>
          <Pressable style={s.sheet} onPress={(e) => e.stopPropagation()}>
            {edit ? (
              <KeyboardAwareScrollView bottomOffset={20} contentContainerStyle={{ gap: spacing.sm }}>
                <Text style={s.sheetTitle}>{edit.id ? "Modifica itinerario" : "Nuovo itinerario"}</Text>
                <Field value={edit.title} onChangeText={(v) => setEdit({ ...edit, title: v })} placeholder="Titolo" icon="format-title" testID="itin-f-title" />
                <Field value={edit.subtitle || ""} onChangeText={(v) => setEdit({ ...edit, subtitle: v })} placeholder="Sottotitolo" icon="subtitles-outline" testID="itin-f-subtitle" />
                <View style={{ flexDirection: "row", gap: spacing.sm }}>
                  <View style={{ flex: 1 }}><Field value={String(edit.days)} onChangeText={(v) => setEdit({ ...edit, days: Number(v) || 0 })} placeholder="Giorni" icon="calendar-range" keyboardType="numeric" testID="itin-f-days" /></View>
                  <View style={{ flex: 2 }}><Field value={edit.theme || ""} onChangeText={(v) => setEdit({ ...edit, theme: v })} placeholder="Tema (mare, cultura...)" icon="palette-outline" testID="itin-f-theme" /></View>
                </View>
                <Field value={edit.preview_text || ""} onChangeText={(v) => setEdit({ ...edit, preview_text: v })} placeholder="Testo di anteprima per gli ospiti" icon="text" multiline testID="itin-f-preview" />
                <Field value={edit.hl ?? (edit.highlights || []).join("\n")} onChangeText={(v) => setEdit({ ...edit, hl: v })} placeholder="Punti forti (uno per riga)" icon="star-outline" multiline testID="itin-f-highlights" />
                <Field value={edit.tg ?? (edit.tags || []).join(", ")} onChangeText={(v) => setEdit({ ...edit, tg: v })} placeholder="Tag separati da virgola" icon="tag-outline" testID="itin-f-tags" />
                <Text style={s.label}>VISIBILITÀ PDF</Text>
                <ChipRow items={VIS} selected={edit.visibility} onSelect={(k) => setEdit({ ...edit, visibility: k })} />
                <View style={s.switchRow}>
                  <Text style={s.name}>Pubblicato</Text>
                  <Switch testID="itin-f-published" value={edit.published} onValueChange={(v) => setEdit({ ...edit, published: v })} />
                </View>
                <Button testID="itin-save" label="Salva" icon="content-save" onPress={save} loading={busy} />
              </KeyboardAwareScrollView>
            ) : null}
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

function Act({ icon, label, onPress, c, s, testID }: any) {
  return (
    <Pressable testID={testID} onPress={onPress} style={s.act} hitSlop={4}>
      <Icon name={icon} size={16} color={c} />
      {label ? <Text style={[s.actTxt, { color: c }]}>{label}</Text> : null}
    </Pressable>
  );
}

const useStyles = makeStyles((c) => ({
  dd: { flexDirection: "row", alignItems: "center", gap: 6, borderWidth: 1.5, borderRadius: radius.pill, paddingVertical: 6, paddingHorizontal: 12, backgroundColor: c.surface },
  ddTxt: { fontSize: 14, fontFamily: fonts.body, fontWeight: "600" },
  ddMenu: { position: "absolute", backgroundColor: c.surface, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingVertical: 4, shadowColor: "#000", shadowOpacity: 0.15, shadowRadius: 12, shadowOffset: { width: 0, height: 4 }, elevation: 6 },
  ddItem: { flexDirection: "row", alignItems: "center", gap: 10, paddingVertical: 10, paddingHorizontal: 14 },
  ddItemTxt: { flex: 1, fontSize: 15, color: c.onSurface, fontFamily: fonts.body },
  cover: { width: 52, height: 74, borderRadius: 4, backgroundColor: c.border },
  screen: { flex: 1, backgroundColor: c.surface },
  addBtn: { width: 40, height: 40, borderRadius: radius.pill, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
  hint: { color: c.muted, fontSize: 13, lineHeight: 19, fontFamily: fonts.body, marginBottom: spacing.xs },
  head: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  name: { color: c.onSurface, fontSize: 15, fontFamily: fonts.heading, flexShrink: 1 },
  pill: { fontSize: 11, fontWeight: "700", fontFamily: fonts.body },
  meta: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md, borderTopWidth: 1, borderTopColor: c.divider, paddingTop: 8, marginTop: 2 },
  act: { flexDirection: "row", alignItems: "center", gap: 4 },
  actTxt: { fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  backdrop: { flex: 1, backgroundColor: "rgba(44,42,40,0.45)", justifyContent: "flex-end" },
  sheet: { backgroundColor: c.surfaceSecondary, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: spacing.lg, maxHeight: "90%" },
  sheetTitle: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading },
  label: { color: c.muted, fontSize: 10, letterSpacing: 1.5, fontWeight: "700", fontFamily: fonts.body },
  switchRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 4 },
}));
