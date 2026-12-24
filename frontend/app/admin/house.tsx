import React, { useEffect, useState } from "react";
import { View, Text, Pressable } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, Loading, SectionTitle, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";

// The house as shown on the site (home, booking, Google data, AI assistants): rooms, description, amenities.
// The host writes in Italian; the server translates the new texts into the other 4 languages when saving.
type House = {
  name: string;
  location: string;
  rooms: number;
  bathrooms: number;
  kitchen: number;
  living_room: number;
  max_guests: number;
  description: string;
  amenities: string[];
  untranslated?: string[];
  translation_error?: string | null;
};

const COUNTS: { key: keyof House; label: string; min: number; max: number }[] = [
  { key: "rooms", label: "Camere da letto", min: 0, max: 10 },
  { key: "bathrooms", label: "Bagni", min: 0, max: 10 },
  { key: "kitchen", label: "Cucine", min: 0, max: 5 },
  { key: "living_room", label: "Soggiorni", min: 0, max: 5 },
  { key: "max_guests", label: "Ospiti massimi", min: 1, max: 20 },
];

export default function AdminHouse() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [form, setForm] = useState<House | null>(null);
  const [newAmenity, setNewAmenity] = useState("");
  const [busy, setBusy] = useState(false);
  const [missing, setMissing] = useState<string[]>([]);

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const house = useQuery({
    queryKey: ["admin-property"],
    enabled: !!token,
    queryFn: async () => (await api.get<House>("/admin/property")).data,
  });

  useEffect(() => {
    if (house.data && !form) {
      setForm(house.data);
      setMissing(house.data.untranslated ?? []);
    }
  }, [house.data, form]);

  if (loading || !token || !form) return <Loading />;

  const set = (patch: Partial<House>) => setForm((f) => (f ? { ...f, ...patch } : f));
  const addAmenity = () => {
    const a = newAmenity.trim();
    if (!a) return;
    if (form.amenities.some((x) => x.toLowerCase() === a.toLowerCase())) return toast.show("È già nell'elenco", "error");
    set({ amenities: [...form.amenities, a] });
    setNewAmenity("");
  };

  const save = async () => {
    if (!form.name.trim()) return toast.show("Scrivi il nome della casa", "error");
    if (!form.description.trim()) return toast.show("Scrivi la descrizione", "error");
    setBusy(true);
    try {
      const { untranslated, translation_error, ...body } = form;
      const { data } = await api.put<House>("/property", body);
      setMissing(data.untranslated ?? []);
      qc.invalidateQueries({ queryKey: ["property"] });
      qc.invalidateQueries({ queryKey: ["admin-property"] });
      if (data.translation_error) toast.show(`Salvato. ${data.translation_error}`, "error");
      else toast.show("Salvato e tradotto", "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore nel salvataggio", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <View style={s.screen}>
      <Header title="La casa" kicker="Admin" showBack showLang={false} />
      <KeyboardAwareScrollView
        contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.md }}
        keyboardShouldPersistTaps="handled"
        showsVerticalScrollIndicator={false}
      >
        <Text style={s.intro}>
          Quello che scrivi qui compare sul sito (home e prenotazione) e nei dati che leggono Google e gli assistenti AI.
          Scrivi in italiano: al salvataggio i testi nuovi vengono tradotti nelle altre 4 lingue.
        </Text>

        <SectionTitle title="Nome e località" />
        <Card style={{ gap: spacing.sm }}>
          <Field value={form.name} onChangeText={(v) => set({ name: v })} placeholder="Nome" icon="home-outline" testID="house-name" />
          <Field value={form.location} onChangeText={(v) => set({ location: v })} placeholder="Località" icon="map-marker-outline" testID="house-location" />
        </Card>

        <SectionTitle title="Spazi e ospiti" />
        <Card style={{ gap: 4 }}>
          {COUNTS.map((c) => {
            const v = form[c.key] as number;
            return (
              <View key={c.key} style={s.countRow}>
                <Text style={s.countLabel}>{c.label}</Text>
                <View style={s.stepper}>
                  <Pressable
                    testID={`house-${c.key}-minus`}
                    accessibilityRole="button"
                    accessibilityLabel={`${c.label}: meno`}
                    disabled={v <= c.min}
                    onPress={() => set({ [c.key]: Math.max(c.min, v - 1) } as Partial<House>)}
                    style={[s.stepBtn, v <= c.min && { opacity: 0.35 }]}
                    hitSlop={6}
                  >
                    <Icon name="minus" size={18} color={colors.brandPrimary} />
                  </Pressable>
                  <Text style={s.countVal} testID={`house-${c.key}`}>{v}</Text>
                  <Pressable
                    testID={`house-${c.key}-plus`}
                    accessibilityRole="button"
                    accessibilityLabel={`${c.label}: più`}
                    disabled={v >= c.max}
                    onPress={() => set({ [c.key]: Math.min(c.max, v + 1) } as Partial<House>)}
                    style={[s.stepBtn, v >= c.max && { opacity: 0.35 }]}
                    hitSlop={6}
                  >
                    <Icon name="plus" size={18} color={colors.brandPrimary} />
                  </Pressable>
                </View>
              </View>
            );
          })}
        </Card>

        <SectionTitle title="Descrizione" />
        <Card>
          <Field value={form.description} onChangeText={(v) => set({ description: v })} placeholder="Descrizione della casa" icon="text" multiline testID="house-description" />
          <Text style={s.hint}>{form.description.trim().length} caratteri</Text>
        </Card>

        <SectionTitle title="Servizi" />
        <Card style={{ gap: spacing.sm }}>
          <View style={s.chips}>
            {form.amenities.map((a) => (
              <View key={a} style={s.chip}>
                <Text style={s.chipTxt}>{a}</Text>
                <Pressable
                  testID={`house-amenity-remove-${a}`}
                  accessibilityRole="button"
                  accessibilityLabel={`Togli ${a}`}
                  onPress={() => set({ amenities: form.amenities.filter((x) => x !== a) })}
                  hitSlop={8}
                >
                  <Icon name="close" size={16} color={colors.muted} />
                </Pressable>
              </View>
            ))}
            {form.amenities.length === 0 ? <Text style={s.hint}>Nessun servizio</Text> : null}
          </View>
          <Field value={newAmenity} onChangeText={setNewAmenity} placeholder="Nuovo servizio (es. Parcheggio)" icon="plus-circle-outline" testID="house-amenity-new" />
          <Button label="Aggiungi servizio" icon="plus" onPress={addAmenity} variant="outline" small disabled={!newAmenity.trim()} testID="house-amenity-add" />
        </Card>

        {missing.length > 0 ? (
          <Card style={[s.warn, { borderColor: colors.warning }]}>
            <Text style={[s.warnTitle, { color: colors.warning }]}>Da tradurre</Text>
            <Text style={s.warnTxt}>
              Questi testi per ora compaiono in italiano anche agli ospiti stranieri: {missing.map((m) => `«${m.length > 60 ? m.slice(0, 60) + "…" : m}»`).join(", ")}.
              Salva di nuovo per riprovare la traduzione.
            </Text>
          </Card>
        ) : null}

        <Button label="Salva" icon="content-save-outline" onPress={save} loading={busy} testID="house-save" />
      </KeyboardAwareScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  intro: { color: c.muted, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  countRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: c.divider },
  countLabel: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body },
  stepper: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  stepBtn: { width: 36, height: 36, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, alignItems: "center", justifyContent: "center" },
  countVal: { color: c.onSurface, fontSize: 17, fontFamily: fonts.body, fontWeight: "700", minWidth: 24, textAlign: "center", fontVariant: ["tabular-nums"] },
  hint: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginTop: 6 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: { flexDirection: "row", alignItems: "center", gap: 6, paddingVertical: 8, paddingHorizontal: 12, borderRadius: radius.pill, backgroundColor: c.surface, borderWidth: 1, borderColor: c.border },
  chipTxt: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body },
  warn: { borderWidth: 1, gap: 4 },
  warnTitle: { fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
  warnTxt: { color: c.onSurface, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
}));
