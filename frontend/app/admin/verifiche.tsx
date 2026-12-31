import React, { useEffect, useState } from "react";
import { View, Text, Pressable, Linking, RefreshControl, ScrollView } from "react-native";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, SectionTitle, Loading, ChipRow, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";

type Proposal = { changed: boolean; price: string; hours: string; note: string; at?: string };
type Item = {
  id: string; kind: "winery" | "poi" | "beach" | "other"; label: string; url: string;
  price: string; hours: string; note?: string;
  status: "ok" | "changed" | "error" | "pending"; checked_at?: string; changed_at?: string; verified_at?: string;
  error?: string; added: string[]; removed: string[]; proposal?: Proposal | null;
};
type Watch = {
  items: Item[]; last_run?: string; next_check: string; ai_available: boolean; claude_cents_per_page: number; running: boolean;
  last_counts?: { new: number; same: number; changed: number; error: number };
};

const KIND: Record<Item["kind"], string> = { winery: "Cantina", poi: "Attrazione", beach: "Spiaggia", other: "Altro" };

const day = (iso?: string) => {
  if (!iso) return "—";
  const d = new Date(iso.length === 10 ? iso + "T12:00:00" : iso);
  return d.toLocaleDateString("it-IT", { day: "numeric", month: "long", year: "numeric" });
};

export default function AdminVerifiche() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [showOk, setShowOk] = useState(false);
  const [newLabel, setNewLabel] = useState("");
  const [newUrl, setNewUrl] = useState("");
  const [newKind, setNewKind] = useState<"beach" | "other">("beach");
  const [adding, setAdding] = useState(false);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const q = useQuery<Watch>({
    queryKey: ["admin-watch"],
    enabled: !!token,
    queryFn: async () => (await api.get("/admin/watch")).data,
    refetchInterval: (query) => ((query.state.data as Watch | undefined)?.running ? 5000 : false),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["admin-watch"] });

  if (loading || !token) return <Loading />;
  const d = q.data;
  const changed = d?.items.filter((i) => i.status === "changed") ?? [];
  const errors = d?.items.filter((i) => i.status === "error") ?? [];
  const ok = d?.items.filter((i) => i.status === "ok" || i.status === "pending") ?? [];
  const extras = d?.items.filter((i) => i.kind === "beach" || i.kind === "other") ?? [];

  const runNow = async () => {
    setStarting(true);
    try {
      await api.post("/admin/watch/run", {});
      toast.show("Controllo avviato: ci vuole circa un minuto", "success");
      refresh();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setStarting(false);
    }
  };

  const addExtra = async () => {
    setAdding(true);
    try {
      await api.post("/admin/watch/extra", { label: newLabel, url: newUrl, kind: newKind });
      setNewLabel("");
      setNewUrl("");
      toast.show("Pagina aggiunta: sarà letta al prossimo controllo", "success");
      refresh();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setAdding(false);
    }
  };

  return (
    <View style={s.screen}>
      <Header title="Verifiche prezzi e orari" kicker="Admin" showBack showLang={false} />
      <ScrollView
        contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.sm }}
        refreshControl={<RefreshControl refreshing={false} onRefresh={refresh} tintColor={colors.brandPrimary} />}
      >
        {q.isLoading || !d ? (
          <Loading />
        ) : (
          <>
            <Card style={{ gap: 6 }}>
              <Text style={s.hint}>
                Il sito rilegge da solo le pagine ufficiali il 1° di ogni mese, e da giugno a settembre anche il 15. Il confronto è
                gratuito: ti avvisa su WhatsApp solo se cambiano prezzi, orari o aperture. Poi decidi tu se controllare a mano o
                con Claude.
              </Text>
              <Text style={s.meta}>Ultimo controllo: {day(d.last_run)} · Prossimo: {day(d.next_check)}</Text>
              <Text style={s.meta}>
                Pagine sorvegliate: {d.items.length} · Claude:{" "}
                {d.ai_available ? `collegato (circa ${d.claude_cents_per_page} centesimi a pagina, solo quando lo chiedi)` : "non collegato (manca la chiave su Render)"}
              </Text>
              <View style={{ marginTop: spacing.xs }}>
                <Button
                  testID="watch-run"
                  label={d.running ? "Controllo in corso…" : "Controlla ora (gratis)"}
                  icon="refresh"
                  variant="outline"
                  small
                  onPress={runNow}
                  loading={starting || d.running}
                />
              </View>
            </Card>

            <SectionTitle title={`Da verificare (${changed.length})`} />
            {changed.length === 0 ? (
              <Card><Text style={s.hint}>Nessuna pagina cambiata dall'ultima verifica.</Text></Card>
            ) : (
              changed.map((it) => <ChangedCard key={it.id} it={it} ai={d.ai_available} cents={d.claude_cents_per_page} onDone={refresh} />)
            )}

            {errors.length > 0 && (
              <>
                <SectionTitle title={`Non leggibili (${errors.length})`} />
                <Card style={{ gap: spacing.sm }}>
                  <Text style={s.hint}>
                    Queste pagine non si possono controllare in automatico: il sito non si apre, oppure mostra prezzi e orari solo
                    con JavaScript. Per queste conta la verifica a mano: apri il link quando ti serve.
                  </Text>
                  {errors.map((it) => (
                    <View key={it.id} style={{ gap: 2 }}>
                      <Row it={it} right={`letta il ${day(it.checked_at)}`} />
                      {it.error ? <Text style={s.errText}>{it.error}</Text> : null}
                    </View>
                  ))}
                </Card>
              </>
            )}

            <Pressable onPress={() => setShowOk((v) => !v)} style={s.toggle} testID="watch-show-ok">
              <Text style={s.toggleText}>Senza cambiamenti ({ok.length})</Text>
              <Icon name={showOk ? "chevron-up" : "chevron-down"} size={20} color={colors.muted} />
            </Pressable>
            {showOk && (
              <Card style={{ gap: spacing.sm }}>
                {ok.map((it) => (
                  <Row key={it.id} it={it} right={it.verified_at ? `verificata il ${day(it.verified_at)}` : it.checked_at ? "letta" : "in attesa"} />
                ))}
              </Card>
            )}

            <SectionTitle title="Altre pagine da sorvegliare" />
            <Card style={{ gap: spacing.sm }}>
              <Text style={s.hint}>
                Per spiagge e Comuni: aggiungi la pagina degli avvisi (parcheggi, accessi, ordinanze di balneazione). Il sito la
                rilegge con le altre e ti avvisa se cambia.
              </Text>
              {extras.map((it) => (
                <View key={it.id} style={s.extraRow}>
                  <Row it={it} right="" />
                  <Pressable
                    hitSlop={8}
                    accessibilityLabel={`Rimuovi ${it.label}`}
                    onPress={async () => {
                      await api.delete(`/admin/watch/extra/${it.id.replace("extra:", "")}`);
                      refresh();
                    }}
                  >
                    <Icon name="trash-can-outline" size={20} color={colors.error} />
                  </Pressable>
                </View>
              ))}
              <ChipRow
                items={[{ key: "beach", label: "Spiaggia", icon: "beach" }, { key: "other", label: "Altro", icon: "web" }]}
                selected={newKind}
                onSelect={(k) => setNewKind(k as "beach" | "other")}
              />
              <Field value={newLabel} onChangeText={setNewLabel} placeholder="Nome (es. Comune di Balestrate, parcheggi)" icon="tag-outline" />
              <Field value={newUrl} onChangeText={setNewUrl} placeholder="https://…" icon="link-variant" autoCapitalize="none" keyboardType="url" />
              <Button label="Aggiungi pagina" icon="plus" small onPress={addExtra} loading={adding} disabled={!newLabel.trim() || !newUrl.trim()} />
            </Card>
          </>
        )}
      </ScrollView>
    </View>
  );
}

function Row({ it, right }: { it: Item; right: string }) {
  const s = useStyles();
  return (
    <Pressable style={s.row} onPress={() => Linking.openURL(it.url)} accessibilityRole="link">
      <View style={{ flex: 1 }}>
        <Text style={s.rowTitle} numberOfLines={1}>{it.label}</Text>
        <Text style={s.rowSub} numberOfLines={1}>{KIND[it.kind]} · {it.url.replace(/^https?:\/\//, "")}</Text>
      </View>
      {right ? <Text style={s.rowRight}>{right}</Text> : null}
    </Pressable>
  );
}

function ChangedCard({ it, ai, cents, onDone }: { it: Item; ai: boolean; cents: number; onDone: () => void }) {
  const s = useStyles();
  const toast = useToast();
  const editable = it.kind === "winery" || it.kind === "poi";
  const [price, setPrice] = useState(it.proposal?.price || it.price);
  const [hours, setHours] = useState(it.proposal?.hours || it.hours);
  const [busy, setBusy] = useState<"" | "ai" | "save" | "ok">("");
  const [prop, setProp] = useState<Proposal | null | undefined>(it.proposal);

  const call = async (kind: "ai" | "save" | "ok") => {
    setBusy(kind);
    const id = encodeURIComponent(it.id);
    try {
      if (kind === "ai") {
        const p: Proposal = (await api.post(`/admin/watch/${id}/analyze`, {})).data;
        setProp(p);
        if (p.price) setPrice(p.price);
        if (p.hours) setHours(p.hours);
        toast.show(p.changed ? "Claude ha trovato modifiche: controllale e salva" : "Claude non ha trovato modifiche", "success");
      } else if (kind === "save") {
        await api.post(`/admin/watch/${id}/apply`, { price, hours });
        toast.show("Salvato: il sito mostra già i valori nuovi", "success");
        onDone();
      } else {
        await api.post(`/admin/watch/${id}/verified`, {});
        toast.show("Segnata come verificata", "success");
        onDone();
      }
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setBusy("");
    }
  };

  return (
    <Card style={{ gap: spacing.sm }}>
      <View>
        <Text style={s.kicker}>{KIND[it.kind]} · cambiata il {day(it.changed_at)}</Text>
        <Text style={s.cardTitle}>{it.label}</Text>
        <Pressable onPress={() => Linking.openURL(it.url)} accessibilityRole="link">
          <Text style={s.link}>Apri la pagina ufficiale</Text>
        </Pressable>
      </View>

      {it.removed.length > 0 && (
        <View style={s.diffBox}>
          <Text style={s.diffHead}>Prima c'era</Text>
          {it.removed.slice(0, 10).map((l, i) => <Text key={i} style={[s.diffLine, s.removed]}>− {l}</Text>)}
        </View>
      )}
      {it.added.length > 0 && (
        <View style={s.diffBox}>
          <Text style={s.diffHead}>Ora c'è</Text>
          {it.added.slice(0, 10).map((l, i) => <Text key={i} style={[s.diffLine, s.added]}>+ {l}</Text>)}
        </View>
      )}

      {prop?.note ? (
        <View style={s.noteBox}>
          <Text style={s.diffHead}>Nota di Claude</Text>
          <Text style={s.diffLine}>{prop.note}</Text>
        </View>
      ) : null}

      {editable && (
        <>
          <Text style={s.label}>{it.kind === "winery" ? "Esperienze e prezzi (una per riga, **grassetto** sui prezzi)" : "Prezzo"}</Text>
          <Field value={price} onChangeText={setPrice} multiline />
          <Text style={s.label}>{it.kind === "winery" ? "Orari e note" : "Orari"}</Text>
          <Field value={hours} onChangeText={setHours} multiline />
        </>
      )}

      <View style={{ gap: spacing.xs }}>
        <Button
          label={ai ? `Analizza con Claude (circa ${cents} centesimi)` : "Analizza con Claude (non collegato)"}
          icon="robot-outline"
          variant="outline"
          small
          disabled={!ai}
          loading={busy === "ai"}
          onPress={() => call("ai")}
        />
        {editable && <Button label="Salva i valori e segna verificata" icon="content-save" small loading={busy === "save"} onPress={() => call("save")} />}
        <Button label="Controllata a mano: nessuna modifica" icon="check" variant="secondary" small loading={busy === "ok"} onPress={() => call("ok")} />
      </View>
    </Card>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  hint: { color: c.muted, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  meta: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body },
  kicker: { color: c.brandText, fontSize: 12, fontFamily: fonts.body, fontWeight: "700", textTransform: "uppercase", letterSpacing: 0.6 },
  cardTitle: { color: c.onSurface, fontSize: 17, fontFamily: fonts.body, fontWeight: "700", marginTop: 2 },
  link: { color: c.brandPrimary, fontSize: 14, fontFamily: fonts.body, textDecorationLine: "underline", marginTop: 4 },
  label: { color: c.onSurfaceSecondary, fontSize: 13, fontFamily: fonts.body, fontWeight: "700" },
  diffBox: { backgroundColor: c.surfaceTertiary, borderRadius: radius.md, padding: spacing.sm, gap: 3 },
  noteBox: { backgroundColor: c.terracottaSoft, borderRadius: radius.md, padding: spacing.sm, gap: 3 },
  diffHead: { color: c.muted, fontSize: 12, fontFamily: fonts.body, fontWeight: "700" },
  diffLine: { color: c.onSurface, fontSize: 13, lineHeight: 18, fontFamily: fonts.body },
  removed: { color: c.error, textDecorationLine: "line-through" },
  added: { color: c.success },
  toggle: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: spacing.sm },
  toggleText: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body, fontWeight: "700" },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.sm, flex: 1 },
  extraRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  rowTitle: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body, fontWeight: "700" },
  rowSub: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  errText: { color: c.warning, fontSize: 12, lineHeight: 17, fontFamily: fonts.body },
  rowRight: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
}));
