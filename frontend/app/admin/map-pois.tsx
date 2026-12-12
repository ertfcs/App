import React, { useEffect, useMemo, useState } from "react";
import { View, Text, ScrollView, Pressable, Modal, RefreshControl } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, Loading, EmptyState, ChipRow, SectionTitle, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api, mediaUri } from "@/src/lib/api";
import { pickAndUploadImage } from "@/src/lib/upload";
import { Image } from "expo-image";
import { Poi } from "@/src/lib/queries";
import { useBeaches } from "@/src/lib/beachData";
export default function AdminMapPois() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();

  const [cat, setCat] = useState("all");
  const [editing, setEditing] = useState<Partial<Poi> | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [uploading, setUploading] = useState(false);
  const beaches = useBeaches(true);
  const [beachQ, setBeachQ] = useState("");

  const uploadPhoto = async () => {
    setUploading(true);
    try {
      const url = await pickAndUploadImage();
      if (url) {
        setEditing((e) => ({ ...e, image_url: url }));
        toast.show("Foto caricata: ricordati di salvare", "success");
      }
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || e?.message || "Errore caricamento", "error");
    } finally {
      setUploading(false);
    }
  };

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const pois = useQuery({
    queryKey: ["pois"],
    enabled: !!token,
    queryFn: async () => (await api.get<Poi[]>("/pois")).data,
  });

  const list = useMemo(() => {
    const all = pois.data ?? [];
    const byCat = cat === "verify" ? all.filter((p) => (p.to_verify ?? []).length > 0) : cat === "all" ? all : all.filter((p) => p.category === cat);
    // search by name or town, ignoring accents and capitals
    const norm = (t?: string) => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const words = norm(q).split(/\s+/).filter(Boolean);
    return words.length ? byCat.filter((p) => words.every((w) => norm(`${p.name} ${p.town ?? ""}`).includes(w))) : byCat;
  }, [pois.data, cat, q]);
  const toVerify = (pois.data ?? []).filter((p) => (p.to_verify ?? []).length > 0).length;

  const chips = [
    { key: "all", label: `Tutti (${(pois.data ?? []).length})`, icon: "map-marker-multiple" as const },
    { key: "art", label: "Arte", icon: "bank" as const },
    { key: "beach", label: "Spiagge", icon: "beach" as const },
    { key: "nature", label: "Natura", icon: "pine-tree" as const },
    { key: "verify", label: `Da verificare (${toVerify})`, icon: "alert-circle-outline" as const },
  ];

  const save = async () => {
    if (!editing?.name?.trim()) return toast.show("Nome obbligatorio", "error");
    const lat = parseFloat(String(editing.lat));
    const lng = parseFloat(String(editing.lng));
    if (Number.isNaN(lat) || Number.isNaN(lng)) return toast.show("Coordinate non valide", "error");
    setBusy(true);
    const payload = {
      name: editing.name.trim(),
      category: editing.category || "art",
      lat,
      lng,
      town: editing.town || null,
      province: editing.province || null,
      description: editing.description || null,
      price: editing.price || null,
      hours: editing.hours || null,
      duration: editing.duration || null,
      best_time: editing.best_time || "",
      discount: editing.discount || null,
      notes: editing.notes || null,
      ticket_url: editing.ticket_url || null,
      maps_url: editing.maps_url || null,
      image_url: editing.image_url || null,
      how_to: editing.how_to || null,
      maps_query: editing.maps_query || null,
      must_see: !!editing.must_see,
      tourism: editing.tourism || "",
      to_verify: editing.to_verify ?? [],
      beach_role: editing.beach_role || "attraction",
      beach_id: editing.beach_role && editing.beach_role !== "attraction" ? editing.beach_id || "new" : editing.beach_id || null,
    };
    try {
      if (editing.id) await api.put(`/pois/${editing.id}`, payload);
      else await api.post("/pois", payload);
      toast.show("Attrazione salvata", "success");
      qc.invalidateQueries({ queryKey: ["pois"] });
      qc.invalidateQueries({ queryKey: ["beaches"] });
      setEditing(null);
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    try {
      await api.delete(`/pois/${id}`);
      qc.invalidateQueries({ queryKey: ["pois"] });
      toast.show("Eliminata", "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };

  const label = (text: string) => <Text style={s.label}>{text}</Text>;
  const vlabel = (text: string, field: string) => {
    const pending = (editing?.to_verify ?? []).includes(field);
    return (
      <View style={s.labelRow}>
        <Text style={[s.label, pending && { color: colors.warning }]}>{text}</Text>
        {pending ? (
          <Pressable
            testID={`verify-${field}`}
            onPress={() => setEditing((e) => ({ ...e, to_verify: (e?.to_verify ?? []).filter((f) => f !== field) }))}
            style={s.verifyBtn}
            hitSlop={6}
          >
            <Text style={s.verifyBtnTxt}>Da verificare · tocca se verificato ✓</Text>
          </Pressable>
        ) : null}
      </View>
    );
  };

  if (loading || !token) return <Loading />;

  return (
    <View style={s.screen}>
      <Header
        title="Attrazioni"
        kicker="Admin"
        showBack
        showLang={false}
        right={
          <Pressable testID="poi-add-btn" onPress={() => setEditing({ category: "art", province: "PA" })} hitSlop={6} style={s.addBtn}>
            <Icon name="plus" size={22} color={colors.onBrandPrimary} />
          </Pressable>
        }
      />

      <ScrollView
        contentContainerStyle={{ paddingBottom: spacing.xxl }}
        showsVerticalScrollIndicator={false}
        refreshControl={<RefreshControl refreshing={false} onRefresh={() => qc.invalidateQueries({ queryKey: ["pois"] })} tintColor={colors.brandPrimary} />}
      >
        <View style={{ padding: spacing.md }}>
          <RoutesCard />
        </View>

        <ChipRow items={chips} selected={cat} onSelect={setCat} />

        <View style={{ paddingHorizontal: spacing.md, paddingTop: spacing.sm }}>
          <Field value={q} onChangeText={setQ} placeholder="Cerca attrazione o paese" icon="magnify" testID="poi-search" autoCapitalize="none" />
          {q ? <Text style={[s.hint, { marginTop: spacing.xs }]}>{list.length} {list.length === 1 ? "risultato" : "risultati"}</Text> : null}
        </View>

        <View style={{ padding: spacing.md, gap: spacing.sm }}>
          {pois.isLoading ? (
            <Loading />
          ) : list.length === 0 ? (
            <EmptyState icon="map-marker-off-outline" title="Nessuna attrazione" subtitle="Tocca + per aggiungere un punto." />
          ) : (
            list.map((p) => (
              <Card key={p.id} testID={`poi-${p.id}`} style={s.item}>
                <View style={{ flex: 1 }}>
                  <Text style={s.itemName}>{p.name}</Text>
                  <Text style={s.itemMeta}>{p.town ?? "—"} · {p.province ?? "—"} · {p.lat.toFixed(4)},{p.lng.toFixed(4)}</Text>
                  {p.beach_role === "both" || p.beach_role === "beach" ? (
                    <Text style={s.roleTag}>{p.beach_role === "both" ? "🏛️ + 🏖️ Attrazione e spiaggia" : "🏖️ Solo nella sezione Spiagge"}</Text>
                  ) : null}
                  {!p.description ? <Text style={s.incomplete}>scheda da completare</Text> : null}
                  {(p.to_verify ?? []).length ? (
                    <Text style={s.verifyPill}>⚠️ {(p.to_verify ?? []).length} da verificare</Text>
                  ) : null}
                </View>
                <Pressable testID={`poi-edit-${p.id}`} onPress={() => setEditing(p)} hitSlop={6} style={s.iconBtn}>
                  <Icon name="pencil-outline" size={18} color={colors.brandPrimary} />
                </Pressable>
                <Pressable testID={`poi-del-${p.id}`} onPress={() => remove(p.id)} hitSlop={6} style={s.iconBtn}>
                  <Icon name="trash-can-outline" size={18} color={colors.error} />
                </Pressable>
              </Card>
            ))
          )}
        </View>
      </ScrollView>

      <Modal visible={!!editing} transparent animationType="slide" onRequestClose={() => setEditing(null)}>
        <Pressable style={s.backdrop} onPress={() => setEditing(null)}>
          <Pressable style={s.sheet} onPress={(e) => e.stopPropagation()}>
            <KeyboardAwareScrollView bottomOffset={20} showsVerticalScrollIndicator={false} contentContainerStyle={{ gap: spacing.sm }}>
              <View style={s.sheetHead}>
                <Text style={s.sheetTitle}>✏️ {editing?.id ? "Modifica attrazione" : "Nuova attrazione"}</Text>
                <Pressable onPress={() => setEditing(null)} hitSlop={10} testID="poi-close">
                  <Icon name="close" size={24} color={colors.muted} />
                </Pressable>
              </View>
              {(editing?.to_verify ?? []).length ? (
                <View style={s.verifyBanner}>
                  <Text style={s.verifyBannerTxt}>
                    ⚠️ {(editing?.to_verify ?? []).length} informazioni da verificare, segnate in arancione. Quando hai controllato tocca «Verificato».
                  </Text>
                </View>
              ) : null}

              {label("Nome attrazione")}
              <Field value={editing?.name || ""} onChangeText={(v) => setEditing((e) => ({ ...e, name: v }))} placeholder="Nome attrazione" testID="f-name" />
              <View style={s.row2}>
                <View style={{ flex: 1 }}>
                  {label("Città")}
                  <Field value={editing?.town || ""} onChangeText={(v) => setEditing((e) => ({ ...e, town: v }))} placeholder="Comune" testID="f-town" />
                </View>
                <View style={{ flex: 1 }}>
                  {label("Provincia")}
                  <ChipRow items={[{ key: "PA", label: "PA" }, { key: "TP", label: "TP" }]} selected={editing?.province || "PA"} onSelect={(k) => setEditing((e) => ({ ...e, province: k }))} />
                </View>
              </View>
              {label("Categoria")}
              <ChipRow
                items={[{ key: "art", label: "🏛️ Arte e cultura" }, { key: "beach", label: "🏖️ Spiagge" }, { key: "nature", label: "🌿 Natura" }]}
                selected={editing?.category || "art"}
                onSelect={(k) => setEditing((e) => ({ ...e, category: k as any }))}
              />
              <Pressable testID="f-must-see" onPress={() => setEditing((e) => ({ ...e, must_see: !e?.must_see }))} style={s.mustRow}>
                <Icon name={editing?.must_see ? "checkbox-marked" : "checkbox-blank-outline"} size={24} color={colors.brandPrimary} />
                <Text style={s.mustTxt}>⭐ Contrassegna come «Imperdibile»</Text>
              </Pressable>

              {label("Livello turistico (lo vedi solo tu)")}
              <ChipRow
                items={[
                  { key: "", label: "Nessuno" },
                  { key: "high", label: "Molto turistico" },
                  { key: "medium", label: "Turistico" },
                  { key: "low", label: "Poco turistico" },
                ]}
                selected={editing?.tourism || ""}
                onSelect={(k) => setEditing((e) => ({ ...e, tourism: k as any }))}
              />

              {label("Dove compare")}
              <ChipRow
                items={[
                  { key: "attraction", label: "🏛️ Solo attrazione" },
                  { key: "both", label: "🏛️ + 🏖️ Attrazione e spiaggia" },
                  { key: "beach", label: "🏖️ Solo spiaggia" },
                ]}
                selected={editing?.beach_role || "attraction"}
                onSelect={(k) =>
                  setEditing((e) => ({
                    ...e,
                    beach_role: k as Poi["beach_role"],
                    // first time it becomes a beach: suggest the beach with the same name, if there is one
                    beach_id: e?.beach_id || (k !== "attraction" ? suggestBeach(e?.name ?? "", beaches.data ?? []) : undefined),
                  }))
                }
              />
              <Text style={s.tip}>
                {(editing?.beach_role || "attraction") === "attraction"
                  ? "Compare solo tra i luoghi e le attrazioni."
                  : editing?.beach_role === "both"
                    ? "Compare tra le attrazioni e anche nella sezione Spiagge, con i pulsanti che collegano le due schede."
                    : "Sparisce dall'elenco delle attrazioni e resta solo nella sezione Spiagge. Non viene cancellata: puoi rimetterla quando vuoi."}
              </Text>
              {editing?.beach_role === "both" || editing?.beach_role === "beach" ? (
                <View style={s.beachBox} testID="f-beach-link">
                  <Text style={s.label}>Spiaggia collegata</Text>
                  <Text style={s.beachSel}>
                    {editing.beach_id && editing.beach_id !== "new"
                      ? `🏖️ ${(beaches.data ?? []).find((b) => b.id === editing.beach_id)?.name ?? editing.beach_id}`
                      : "➕ Nuova scheda spiaggia, creata da questa attrazione"}
                  </Text>
                  <Field value={beachQ} onChangeText={setBeachQ} placeholder="Cerca un'altra spiaggia della sezione Spiagge" icon="magnify" testID="f-beach-search" />
                  <View style={s.beachChoices}>
                    {(beaches.data ?? [])
                      .filter((b) => {
                        const needle = (beachQ || editing.name || "").toLowerCase().split(/[\s,()-]+/).filter((w) => w.length > 3);
                        const hay = `${b.name} ${b.location}`.toLowerCase();
                        return beachQ ? hay.includes(beachQ.toLowerCase()) : needle.some((w) => hay.includes(w));
                      })
                      .slice(0, 8)
                      .map((b) => (
                        <Pressable key={b.id} testID={`f-beach-${b.id}`} onPress={() => setEditing((e) => ({ ...e, beach_id: b.id }))} style={[s.beachChip, editing.beach_id === b.id && s.beachChipOn]}>
                          <Text style={[s.beachChipTxt, editing.beach_id === b.id && { color: "#FFFFFF" }]}>{b.name} · {b.location}</Text>
                        </Pressable>
                      ))}
                    <Pressable testID="f-beach-new" onPress={() => setEditing((e) => ({ ...e, beach_id: "new" }))} style={[s.beachChip, (!editing.beach_id || editing.beach_id === "new") && s.beachChipOn]}>
                      <Text style={[s.beachChipTxt, (!editing.beach_id || editing.beach_id === "new") && { color: "#FFFFFF" }]}>➕ Crea nuova spiaggia</Text>
                    </Pressable>
                  </View>
                  <Text style={s.tip}>Se crei una nuova spiaggia, prende nome, posizione, descrizione e foto da questa attrazione. Poi completa venti, parcheggio e servizi da Admin › Spiagge.</Text>
                </View>
              ) : null}

              {vlabel("Descrizione", "description")}
              <Field value={editing?.description || ""} onChangeText={(v) => setEditing((e) => ({ ...e, description: v }))} placeholder="Descrizione" multiline testID="f-desc" />
              {vlabel("Orari di apertura", "hours")}
              <Field value={editing?.hours || ""} onChangeText={(v) => setEditing((e) => ({ ...e, hours: v }))} placeholder="es. 9:00–19:00, chiuso lunedì" testID="f-hours" />
              {vlabel("Durata consigliata", "duration")}
              <Field value={editing?.duration || ""} onChangeText={(v) => setEditing((e) => ({ ...e, duration: v }))} placeholder="es. 2–3 ore" testID="f-duration" />
              <Text style={s.hint}>Momento migliore per la visita (lo usa l’itinerario intelligente)</Text>
              <ChipRow
                items={[{ key: "", label: "Qualsiasi" }, { key: "morning", label: "Mattina" }, { key: "afternoon", label: "Pomeriggio" }, { key: "evening", label: "Sera" }]}
                selected={editing?.best_time || ""}
                onSelect={(k) => setEditing((e) => ({ ...e, best_time: k as Poi["best_time"] }))}
              />
              {vlabel("Prezzo / Biglietti", "price")}
              <Field value={editing?.price || ""} onChangeText={(v) => setEditing((e) => ({ ...e, price: v }))} placeholder="es. €6 (ridotto €3)" testID="f-price" />
              {vlabel("Sconti", "discount")}
              <Field value={editing?.discount || ""} onChangeText={(v) => setEditing((e) => ({ ...e, discount: v }))} placeholder="es. gratis la 1ª domenica del mese" testID="f-discount" />
              {vlabel("Come arrivare (mezzi)", "how_to")}
              <Field value={editing?.how_to || ""} onChangeText={(v) => setEditing((e) => ({ ...e, how_to: v }))} placeholder="es. In auto da Trappeto circa 40 min" multiline testID="f-how-to" />
              {vlabel("Consiglio / Nota", "notes")}
              <Field value={editing?.notes || ""} onChangeText={(v) => setEditing((e) => ({ ...e, notes: v }))} placeholder="Un consiglio pratico per l'ospite" multiline testID="f-notes" />
              {vlabel("Link biglietti (sito ufficiale)", "ticket_url")}
              <Field value={editing?.ticket_url || ""} onChangeText={(v) => setEditing((e) => ({ ...e, ticket_url: v }))} placeholder="https://..." autoCapitalize="none" testID="f-ticket" />
              {label("URL immagine")}
              <Field value={editing?.image_url || ""} onChangeText={(v) => setEditing((e) => ({ ...e, image_url: v }))} placeholder="https://... oppure carica una foto" autoCapitalize="none" testID="f-image" />
              {editing?.image_url ? <Image source={{ uri: mediaUri(editing.image_url) }} style={s.preview} contentFit="cover" testID="f-image-preview" /> : null}
              <Button testID="f-image-upload" label={editing?.image_url ? "Cambia foto" : "Carica foto dal telefono"} icon="image-plus" variant="outline" onPress={uploadPhoto} loading={uploading} />
              {label("Query Google Maps")}
              <Field value={editing?.maps_query || ""} onChangeText={(v) => setEditing((e) => ({ ...e, maps_query: v }))} placeholder="es. Cattedrale di Palermo, Corso Vittorio Emanuele, Palermo" autoCapitalize="none" testID="f-maps-query" />
              <Text style={s.tip}>Il tasto 📍 della scheda apre Google Maps con questa ricerca.</Text>
              {label("Coordinate (latitudine, longitudine)")}
              <View style={s.row2}>
                <View style={{ flex: 1 }}>
                  <Field value={editing?.lat != null ? String(editing.lat) : ""} onChangeText={(v) => setEditing((e) => ({ ...e, lat: v as any }))} placeholder="Latitudine" keyboardType="numeric" testID="f-lat" />
                </View>
                <View style={{ flex: 1 }}>
                  <Field value={editing?.lng != null ? String(editing.lng) : ""} onChangeText={(v) => setEditing((e) => ({ ...e, lng: v as any }))} placeholder="Longitudine" keyboardType="numeric" testID="f-lng" />
                </View>
              </View>
              <View style={s.footer}>
                <Pressable onPress={() => setEditing(null)} hitSlop={8} testID="poi-cancel">
                  <Text style={s.cancel}>Annulla</Text>
                </Pressable>
                <View style={{ flex: 1 }}>
                  <Button testID="poi-save" label="Salva attrazione" icon="content-save" onPress={save} loading={busy} />
                </View>
              </View>
            </KeyboardAwareScrollView>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

/** Beach of the Beaches section whose name matches the attraction's, if any. */
function suggestBeach(name: string, list: { id: string; name: string; location: string }[]): string | undefined {
  const words = name.toLowerCase().replace(/spiaggia (di|delle|dell'|della)?/g, "").split(/[\s,()'-]+/).filter((w) => w.length > 3);
  const scored = list
    .map((b) => ({ id: b.id, n: words.filter((w) => `${b.name} ${b.location}`.toLowerCase().includes(w)).length }))
    .filter((x) => x.n > 0)
    .sort((a, b) => b.n - a.n);
  return scored[0]?.id;
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  roleTag: { color: c.info, fontSize: 12, fontWeight: "700", fontFamily: fonts.body, marginTop: 2 },
  beachBox: { gap: spacing.xs, padding: spacing.sm, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceTertiary },
  beachSel: { color: c.onSurface, fontSize: 15, fontWeight: "700", fontFamily: fonts.body },
  beachChoices: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  beachChip: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  beachChipOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  beachChipTxt: { color: c.onSurface, fontSize: 13, fontFamily: fonts.body },
  addBtn: { width: 40, height: 40, borderRadius: radius.pill, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
  hint: { color: c.muted, fontSize: 12, fontFamily: fonts.body, lineHeight: 17 },
  item: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  itemName: { color: c.onSurface, fontSize: 15, fontFamily: fonts.heading },
  itemMeta: { color: c.muted, fontSize: 11, fontFamily: fonts.body, marginTop: 2 },
  incomplete: { color: c.warning, fontSize: 11, fontFamily: fonts.body, marginTop: 2 },
  iconBtn: { padding: 6 },
  backdrop: { flex: 1, backgroundColor: "rgba(44,42,40,0.45)", justifyContent: "flex-end" },
  sheet: { backgroundColor: c.surfaceSecondary, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: spacing.lg, maxHeight: "90%" },
  sheetTitle: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading, marginBottom: 4 },
  row2: { flexDirection: "row", gap: spacing.sm, alignItems: "center" },
  tip: { color: c.muted, fontSize: 11, fontFamily: fonts.body, marginTop: -2 },
  sheetHead: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: 4 },
  label: { color: c.onSurface, fontSize: 13, fontWeight: "700", fontFamily: fonts.body, marginTop: 4 },
  labelRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, flexWrap: "wrap", marginTop: 4 },
  verifyBtn: { backgroundColor: c.warning + "22", borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 4 },
  verifyBtnTxt: { color: c.warning, fontSize: 11, fontWeight: "700", fontFamily: fonts.body },
  verifyBanner: { backgroundColor: c.warning + "18", borderRadius: radius.md, borderWidth: 1, borderColor: c.warning + "55", padding: spacing.sm },
  verifyBannerTxt: { color: c.onSurface, fontSize: 13, lineHeight: 18, fontFamily: fonts.body },
  verifyPill: { alignSelf: "flex-start", marginTop: 4, color: c.warning, fontSize: 11, fontWeight: "700", fontFamily: fonts.body },
  mustRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.sm, borderRadius: radius.md, backgroundColor: c.terracottaSoft, borderWidth: 1, borderColor: c.border },
  mustTxt: { color: c.onSurface, fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
  footer: { flexDirection: "row", alignItems: "center", gap: spacing.lg, marginTop: spacing.sm },
  cancel: { color: c.muted, fontSize: 15, fontWeight: "600", fontFamily: fonts.body },
  preview: { width: "100%", height: 160, borderRadius: radius.md, backgroundColor: c.surfaceTertiary },
}));

/** Road times between the places (openrouteservice): state of the table and a button to rebuild it. */
function RoutesCard() {
  const s = useStyles();
  const toast = useToast();
  const { colors } = useTheme();
  const q = useQuery({
    queryKey: ["admin-routes"],
    queryFn: async () => (await api.get("/admin/routes")).data as { key: boolean; places: number; updated_at?: string; error?: string; running: boolean; home_exact: boolean },
    refetchInterval: (query) => (query.state.data?.running ? 5000 : false),
  });
  const d = q.data;
  const refresh = async () => {
    try {
      await api.post("/admin/routes/refresh");
      toast.show("Ricalcolo avviato: ci vuole circa un minuto", "success");
      q.refetch();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Ricalcolo non riuscito", "error");
    }
  };
  return (
    <Card style={{ gap: spacing.sm }} testID="routes-card">
      <SectionTitle title="Percorsi per l'itinerario" />
      {!d ? (
        <Text style={s.hint}>Carico…</Text>
      ) : !d.key ? (
        <Text style={s.hint}>
          Manca la chiave di openrouteservice (ORS_API_KEY su Render). Finché non c’è, gli ospiti vedono tempi stimati in linea d’aria.
        </Text>
      ) : (
        <>
          <Text style={s.hint}>
            {d.running
              ? "Calcolo dei percorsi in corso…"
              : d.updated_at
                ? `Tempi in auto e a piedi su strada per ${d.places} luoghi, aggiornati il ${new Date(d.updated_at).toLocaleString("it-IT", { dateStyle: "short", timeStyle: "short" })}. Si aggiornano da soli quando aggiungi o sposti un luogo, e una volta al mese.`
                : "Percorsi non ancora calcolati."}
            {d.updated_at && !d.home_exact ? " La posizione della casa è approssimativa (centro di Trappeto)." : ""}
          </Text>
          {d.error ? <Text style={[s.hint, { color: colors.error }]} selectable>Ultimo errore: {d.error}</Text> : null}
          <Button small label="Ricalcola ora" icon="refresh" variant="outline" onPress={refresh} loading={d.running} testID="routes-refresh" />
        </>
      )}
    </Card>
  );
}
