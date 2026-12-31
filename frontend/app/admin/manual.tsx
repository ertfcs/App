import React, { useEffect, useState } from "react";
import { View, Text, Pressable, Switch, Linking, Platform } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { router } from "expo-router";
import * as Clipboard from "expo-clipboard";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, SectionTitle, Loading, useToast } from "@/src/components/ui";
import { DateField } from "@/src/components/CalendarLazy";
import { Icon } from "@/src/components/Icon";
import { QrCode, downloadQrPng } from "@/src/components/QrCode";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";
import { romeNow, TIME_RE, fmtRome } from "@/src/lib/romeTime";
import { SECTION_COLORS, SECTION_ICONS, RULE_ICONS, BIN_COLORS } from "@/src/lib/manualTheme";

const SITE = "https://appartamento-matteo-1jwr.onrender.com";
const origin = () => (Platform.OS === "web" && typeof window !== "undefined" ? window.location.origin : SITE);
const SECTIONS = ["arrivo", "casa", "regole", "rifiuti", "dintorni", "servizi", "itinerari", "faq", "partenza"];
const NAMES: Record<string, string> = {
  home: "Home",
  arrivo: "Arrivo", casa: "La casa", regole: "Regole", rifiuti: "Rifiuti", dintorni: "Dintorni", servizi: "Servizi",
  itinerari: "Itinerari", faq: "FAQ", partenza: "Partenza", wifi: "Wi-Fi",
};
const PALETTE = ["#9E5D45", "#C0604A", "#A5662A", "#8F7020", "#8A6A3C", "#627260", "#4F7D63", "#3F7A8C", "#3D6FA8", "#2F4B6E", "#7A5C8F", "#9A4F6A", "#55504A"];
const BINS = ["Organico", "Plastica", "Carta", "Vetro", "Indifferenziato"];
const DAYS: [string, string][] = [["1", "Lunedì"], ["2", "Martedì"], ["3", "Mercoledì"], ["4", "Giovedì"], ["5", "Venerdì"], ["6", "Sabato"], ["0", "Domenica"]];
const LANG_LABEL: Record<string, string> = { en: "EN", es: "ES", fr: "FR", de: "DE" };

type Item = { t?: string; p?: string; q?: string; a?: string; i?: string };
type C = Record<string, any>;

const randomCode = () => "M" + Array.from({ length: 6 }, () => "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[Math.floor(Math.random() * 31)]).join("");
const addDays = (d: string, n: number) => {
  const x = new Date(d + "T12:00:00Z");
  x.setUTCDate(x.getUTCDate() + n);
  return x.toISOString().slice(0, 10);
};

export default function AdminManual() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const [c, setC] = useState<C | null>(null);
  const [examples, setExamples] = useState<string[]>([]);
  const [tr, setTr] = useState<Record<string, boolean>>({});
  const [trError, setTrError] = useState<Record<string, string> | null>(null);
  const [translating, setTranslating] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const apply = (d: any) => {
    setC(d.content);
    setExamples(d.examples ?? []);
    setTr(d.translations ?? {});
    setTrError(d.translation_error ?? null);
  };
  const translateNow = async () => {
    setTranslating(true);
    try {
      const r = await api.post("/admin/manual/translate", {}, { timeout: 300000 });
      setTr(r.data.translations ?? {});
      setTrError(r.data.translation_error ?? null);
    } catch {
      toast.show("Traduzione non riuscita", "error");
    } finally {
      setTranslating(false);
    }
  };
  useEffect(() => {
    if (!token) return;
    api.get("/admin/manual").then((r) => apply(r.data)).catch(() => toast.show("Non riesco a caricare il manuale", "error"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  // While translations are being made, check again every few seconds.
  const pending = Object.values(tr).some((v) => !v);
  useEffect(() => {
    if (!pending || dirty || !token) return;
    const id = setInterval(async () => {
      try {
        const r = await api.get("/admin/manual");
        setTr(r.data.translations ?? {});
        setTrError(r.data.translation_error ?? null);
      } catch {}
    }, 6000);
    return () => clearInterval(id);
  }, [pending, dirty, token]);

  if (loading || !token || !c) return <Loading />;

  const set = (k: string, v: any) => {
    setC((o) => ({ ...(o as C), [k]: v }));
    setDirty(true);
  };
  const setItem = (k: string, i: number, f: string, v: string) => set(k, (c[k] as Item[]).map((it, j) => (j === i ? { ...it, [f]: v } : it)));
  const addItem = (k: string, it: any) => set(k, [...(c[k] ?? []), it]);
  const delItem = (k: string, i: number) => set(k, (c[k] as any[]).filter((_, j) => j !== i));
  const moveItem = (k: string, i: number, d: number) => {
    const a = [...(c[k] as any[])];
    const j = i + d;
    if (j < 0 || j >= a.length) return;
    [a[i], a[j]] = [a[j], a[i]];
    set(k, a);
  };
  const confirm = (k: string) => set("confermati", [...(c.confermati ?? []), k]);

  const save = async () => {
    for (const k of ["checkin", "checkout"]) {
      if (c[k] && !TIME_RE.test(c[k])) return toast.show("Scrivi gli orari come 15:00", "error");
    }
    setSaving(true);
    try {
      const r = await api.put("/admin/manual", { content: c });
      apply(r.data);
      setDirty(false);
      toast.show("Manuale salvato. Le traduzioni arrivano tra poco.", "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore nel salvataggio", "error");
    } finally {
      setSaving(false);
    }
  };

  const ex = (k: string) =>
    examples.includes(k) ? (
      <View style={s.exRow}>
        <Text style={s.exTxt}>Esempio: gli ospiti non lo vedono finché non lo cambi.</Text>
        <Pressable onPress={() => confirm(k)} style={s.exBtn} accessibilityRole="button" testID={`ok-${k}`}>
          <Text style={s.exBtnTxt}>È giusto così</Text>
        </Pressable>
      </View>
    ) : null;
  const label = (t: string) => <Text style={s.label}>{t}</Text>;
  const text = (k: string, title: string, ph?: string, multiline = true) => (
    <View style={{ gap: 4 }}>
      {label(title)}
      <Field value={c[k] ?? ""} onChangeText={(v) => set(k, v)} placeholder={ph ?? title} multiline={multiline} testID={`m-${k}`} />
      {ex(k)}
    </View>
  );
  const rowTools = (k: string, i: number) => (
    <View style={s.tools}>
      <Pressable onPress={() => moveItem(k, i, -1)} hitSlop={6} accessibilityLabel="Sposta su"><Icon name="arrow-up" size={20} color={colors.muted} /></Pressable>
      <Pressable onPress={() => moveItem(k, i, 1)} hitSlop={6} accessibilityLabel="Sposta giù"><Icon name="arrow-down" size={20} color={colors.muted} /></Pressable>
      <Pressable onPress={() => delItem(k, i)} hitSlop={6} accessibilityLabel="Togli"><Icon name="trash-can-outline" size={20} color={colors.error} /></Pressable>
    </View>
  );
  const list = (k: string, fields: [string, string][], blank: Item) => (
    <View style={{ gap: spacing.sm }}>
      {ex(k)}
      {(c[k] as Item[]).map((it, i) => (
        <View key={i} style={s.itemBox}>
          {rowTools(k, i)}
          {fields.map(([f, ph]) => (
            <Field key={f} value={(it as any)[f] ?? ""} onChangeText={(v) => setItem(k, i, f, v)} placeholder={ph} multiline={f !== "t" && f !== "q"} />
          ))}
        </View>
      ))}
      <Button label="Aggiungi" icon="plus" variant="outline" small onPress={() => addItem(k, blank)} />
    </View>
  );
  const sec = (key: string, children: React.ReactNode) => (
    <Card style={{ gap: spacing.md }}>
      <View style={s.secHead}>
        <View style={[s.secIc, { backgroundColor: c.colori?.[key] || SECTION_COLORS[key] }]}>
          <Icon name={SECTION_ICONS[key]} size={20} color="#fff" />
        </View>
        <Text style={s.secTitle}>{NAMES[key] ?? key}</Text>
      </View>
      {children}
    </Card>
  );

  return (
    <View style={s.screen}>
      <Header title="Manuale ospiti" kicker="Admin" showBack showLang={false} />
      <KeyboardAwareScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: 120, gap: spacing.md }} bottomOffset={20} showsVerticalScrollIndicator={false}>
        <SendManual />

        <Card style={{ gap: spacing.sm }}>
          <Text style={s.hint}>
            Scrivi i testi in italiano: quando salvi, Claude li traduce in inglese, spagnolo, francese e tedesco. I testi segnati "Esempio" restano
            nascosti agli ospiti finché non li cambi o tocchi "È giusto così". Wi-Fi e "Come entrare" li vede solo chi ha un codice valido.
          </Text>
          <View style={s.trRow}>
            {Object.entries(tr).map(([l, ok]) => (
              <View key={l} style={[s.trChip, { backgroundColor: ok ? colors.success + "22" : colors.warning + "22" }]}>
                <Text style={[s.trTxt, { color: ok ? colors.success : colors.warning }]}>{LANG_LABEL[l] ?? l} {ok ? "✓" : "…"}</Text>
              </View>
            ))}
            <Text style={s.hint}>{pending ? "Traduzioni in corso" : "Traduzioni aggiornate"}</Text>
          </View>
          {trError ? (
            <Text style={[s.hint, { color: colors.error }]} selectable testID="m-tr-error">
              Ultimo errore di traduzione: {Object.entries(trError).map(([l, e]) => `${LANG_LABEL[l] ?? l}: ${e}`).join(" · ")}
            </Text>
          ) : null}
          {pending ? (
            <Button label="Traduci adesso" icon="translate" variant="outline" small onPress={translateNow} loading={translating} disabled={dirty} testID="m-translate" />
          ) : null}
          <Button label="Apri il manuale come lo vede l'ospite" icon="open-in-new" variant="outline" small onPress={() => router.push("/manual")} />
        </Card>

        {sec("home", <>
          {text("benvenuto", "Messaggio di benvenuto")}
        </>)}

        {sec("arrivo", <>
          <View style={s.two}>
            <View style={{ flex: 1 }}>{text("checkin", "Check-in dalle", "15:00", false)}</View>
            <View style={{ flex: 1 }}>{text("checkout", "Check-out entro le", "10:00", false)}</View>
          </View>
          {text("entrare", "Come entrare (solo con codice)")}
          {text("parcheggio", "Parcheggio")}
          {text("pagare", "Da pagare all'arrivo")}
        </>)}

        {sec("wifi", <>
          {text("wifi_rete", "Nome della rete (solo con codice)", "Nome della rete", false)}
          <View style={{ gap: 4 }}>
            {label("Password (solo con codice; lascia vuoto se è scritta in casa)")}
            <Field value={c.wifi_password ?? ""} onChangeText={(v) => set("wifi_password", v)} placeholder="Password del Wi-Fi" autoCapitalize="none" testID="m-wifi_password" />
          </View>
          {text("wifi_dove", "Dove trovare la password")}
        </>)}

        {sec("casa", list("casa", [["t", "Titolo (es. Lavatrice)"], ["p", "Come si usa"]], { t: "", p: "" }))}

        {sec("regole", <>
          {ex("regole")}
          {(c.regole as Item[]).map((r, i) => (
            <View key={i} style={s.itemBox}>
              {rowTools("regole", i)}
              <View style={s.icRow}>
                {Object.entries(RULE_ICONS).map(([k, ic]) => (
                  <Pressable key={k} onPress={() => setItem("regole", i, "i", k)} style={[s.icPick, r.i === k && { borderColor: colors.onSurface, backgroundColor: colors.surfaceTertiary }]} accessibilityLabel={k}>
                    <Icon name={ic} size={20} color={colors.onSurface} />
                  </Pressable>
                ))}
              </View>
              <Field value={r.t ?? ""} onChangeText={(v) => setItem("regole", i, "t", v)} placeholder="Regola" />
            </View>
          ))}
          <Button label="Aggiungi regola" icon="plus" variant="outline" small onPress={() => addItem("regole", { i: "regole", t: "" })} />
        </>)}

        {sec("rifiuti", <>
          {text("rifiuti_dove", "Dove sono i bidoni")}
          {label("Calendario: tocca cosa si butta ogni sera")}
          {ex("rifiuti_cal")}
          {DAYS.map(([d, name]) => (
            <View key={d} style={s.dayRow}>
              <Text style={s.dayTxt}>{name}</Text>
              <View style={s.binRow}>
                {BINS.map((b) => {
                  const on = (c.rifiuti_cal?.[d] ?? []).includes(b);
                  return (
                    <Pressable
                      key={b}
                      onPress={() => {
                        const cur: string[] = c.rifiuti_cal?.[d] ?? [];
                        set("rifiuti_cal", { ...c.rifiuti_cal, [d]: on ? cur.filter((x) => x !== b) : BINS.filter((x) => x === b || cur.includes(x)) });
                      }}
                      style={[s.bin, on && { backgroundColor: BIN_COLORS[b], borderColor: BIN_COLORS[b] }]}
                      accessibilityState={{ selected: on }}
                    >
                      <Text style={[s.binTxt, on && { color: "#fff" }]}>{b}</Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>
          ))}
        </>)}

        {sec("dintorni", list("dintorni", [["t", "Nome (es. Farmacia Rossi)"], ["p", "Il tuo consiglio, orari, distanza"]], { t: "", p: "" }))}

        {sec("faq", <>
          <Text style={s.hint}>Le domande più importanti; sotto, il manuale manda alle FAQ complete del sito.</Text>
          {list("faq", [["q", "Domanda"], ["a", "Risposta"]], { q: "", a: "" })}
        </>)}

        {sec("partenza", <>
          {label("Prima di partire")}
          {ex("partenza")}
          {(c.partenza as string[]).map((x, i) => (
            <View key={i} style={s.itemBox}>
              {rowTools("partenza", i)}
              <Field value={x} onChangeText={(v) => set("partenza", (c.partenza as string[]).map((y, j) => (j === i ? v : y)))} placeholder="Cosa fare prima di partire" />
            </View>
          ))}
          <Button label="Aggiungi" icon="plus" variant="outline" small onPress={() => addItem("partenza", "")} />
          {text("saluto", "Messaggio di saluto")}
        </>)}

        <Card style={{ gap: spacing.md }}>
          <SectionTitle title="Sezioni e colori" />
          {SECTIONS.map((k) => {
            const hidden = (c.nascoste ?? []).includes(k);
            return (
              <View key={k} style={{ gap: 6 }}>
                <View style={s.visRow}>
                  <Text style={s.visTxt}>{NAMES[k]}</Text>
                  <Text style={s.hint}>{hidden ? "nascosta" : "visibile"}</Text>
                  <Switch
                    value={!hidden}
                    onValueChange={(v) => set("nascoste", v ? (c.nascoste ?? []).filter((x: string) => x !== k) : [...(c.nascoste ?? []), k])}
                    trackColor={{ true: colors.brandPrimary }}
                  />
                </View>
                <View style={s.palRow}>
                  {PALETTE.map((col) => {
                    const on = (c.colori?.[k] || SECTION_COLORS[k]).toUpperCase() === col;
                    return (
                      <Pressable key={col} onPress={() => set("colori", { ...(c.colori ?? {}), [k]: col })} style={[s.sw, { backgroundColor: col }, on && s.swOn]} accessibilityLabel={`Colore ${col}`} accessibilityState={{ selected: on }} />
                    );
                  })}
                </View>
              </View>
            );
          })}
        </Card>
      </KeyboardAwareScrollView>
      <View style={s.saveBar}>
        <Text style={s.saveTxt}>{dirty ? "Modifiche non salvate" : "Tutto salvato"}</Text>
        <Button label="Salva" icon="content-save-outline" onPress={save} loading={saving} disabled={!dirty} testID="m-save" />
      </View>
    </View>
  );
}

/** Creates a guest code for a stay and shows the manual link and QR code to send to the guest. */
function SendManual() {
  const s = useStyles();
  const toast = useToast();
  const now = romeNow();
  const [name, setName] = useState("");
  const [from, setFrom] = useState(now.date);
  const [fromTime, setFromTime] = useState(now.time.slice(0, 5));
  const [to, setTo] = useState(addDays(now.date, 3));
  const [toTime, setToTime] = useState("23:59");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<{ code: string; link: string; starts: string; ends: string } | null>(null);
  const [general, setGeneral] = useState(false);

  const create = async () => {
    if (!TIME_RE.test(fromTime) || !TIME_RE.test(toTime)) return toast.show("Scrivi l'ora come 14:30", "error");
    setBusy(true);
    try {
      for (let tries = 0; tries < 3; tries++) {
        const code = randomCode();
        try {
          const r = await api.post("/discount-codes", {
            code, type: "ai_access", percent: null, valid_from: from, valid_to: to, active: true,
            starts_at: `${from}T${fromTime}`, ends_at: `${to}T${toTime}${toTime.length === 5 ? ":59" : ""}`,
            note: name.trim() || undefined,
          });
          setMade({ code, link: `${origin()}/manual?code=${code}`, starts: r.data.starts_at, ends: r.data.ends_at });
          toast.show("Codice creato", "success");
          return;
        } catch (e: any) {
          if (e?.response?.data?.detail !== "Codice già esistente") throw e;
        }
      }
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setBusy(false);
    }
  };

  const link = general ? `${origin()}/manual` : made?.link;
  const message = made && !general
    ? `Ciao${name.trim() ? " " + name.trim() : ""}! Ecco il manuale della casa con tutto quello che serve per il soggiorno (Wi-Fi, arrivo, regole, rifiuti e consigli): ${made.link}`
    : `Manuale della casa: ${origin()}/manual`;

  return (
    <Card style={{ gap: spacing.sm }}>
      <SectionTitle title="Manda il manuale" />
      <Text style={s.hint}>
        Per gli ospiti che non hanno prenotato dal sito: scegli il soggiorno, il sito crea un codice valido solo in quell'intervallo (ora italiana) e
        ti dà link e QR code. Con il link l'ospite vede subito anche Wi-Fi e "Come entrare". Chi prenota dal sito usa il suo codice di prenotazione.
      </Text>
      <Field value={name} onChangeText={setName} placeholder="Nome dell'ospite (facoltativo)" icon="account-outline" testID="send-name" />
      <View style={{ gap: spacing.xs }}>
        <Text style={s.label}>DAL</Text>
        <View style={s.two}>
          <View style={{ flex: 3 }}><DateField value={from} onChange={setFrom} testID="send-from" /></View>
          <View style={{ flex: 2 }}><Field value={fromTime} onChangeText={setFromTime} placeholder="15:00" icon="clock-outline" testID="send-from-time" /></View>
        </View>
        <Text style={s.label}>AL</Text>
        <View style={s.two}>
          <View style={{ flex: 3 }}><DateField value={to} onChange={setTo} minDate={from} testID="send-to" /></View>
          <View style={{ flex: 2 }}><Field value={toTime} onChangeText={setToTime} placeholder="23:59" icon="clock-outline" testID="send-to-time" /></View>
        </View>
      </View>
      <Button label="Crea codice, link e QR" icon="qrcode-plus" onPress={create} loading={busy} testID="send-create" />
      <View style={s.visRow}>
        <Text style={[s.hint, { flex: 1 }]}>QR generico da stampare in casa (senza codice: Wi-Fi e ingresso restano nascosti)</Text>
        <Switch value={general} onValueChange={setGeneral} testID="send-general" />
      </View>
      {link ? (
        <View style={s.made}>
          {!general && made ? (
            <Text style={s.madeTxt}>
              Codice <Text style={{ fontWeight: "700" }}>{made.code}</Text> · valido dal {fmtRome(made.starts)} al {fmtRome(made.ends)}
            </Text>
          ) : null}
          <View style={{ alignItems: "center", paddingVertical: spacing.sm }}>
            <QrCode value={link} size={200} />
          </View>
          <Text style={s.linkTxt} selectable testID="send-link">{link}</Text>
          <View style={s.btnRow}>
            <Button small label="Copia link" icon="content-copy" variant="outline" onPress={async () => { await Clipboard.setStringAsync(link); toast.show("Link copiato", "success"); }} />
            <Button small label="WhatsApp" icon="whatsapp" variant="olive" onPress={() => Linking.openURL("https://wa.me/?text=" + encodeURIComponent(message))} />
            {Platform.OS === "web" ? (
              <Button small label="Scarica QR" icon="download" variant="outline" onPress={() => downloadQrPng(link, general ? "manuale-casa-qr.png" : `manuale-${made?.code}.png`)} />
            ) : null}
          </View>
        </View>
      ) : null}
    </Card>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  hint: { color: c.muted, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  label: { color: c.onSurfaceSecondary, fontSize: 13, fontWeight: "700", fontFamily: fonts.body },
  two: { flexDirection: "row", gap: spacing.sm },
  secHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  secIc: { width: 36, height: 36, borderRadius: 10, alignItems: "center", justifyContent: "center" },
  secTitle: { fontSize: 20, fontFamily: fonts.heading, color: c.onSurface },
  exRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, flexWrap: "wrap", backgroundColor: c.terracottaSoft, borderRadius: radius.md, padding: 8 },
  exTxt: { flex: 1, minWidth: 160, color: c.brandText, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  exBtn: { borderWidth: 1, borderColor: c.brandText, borderRadius: 999, paddingHorizontal: 12, minHeight: 32, justifyContent: "center" },
  exBtnTxt: { color: c.brandText, fontWeight: "700", fontSize: 13, fontFamily: fonts.body },
  itemBox: { gap: 6, padding: spacing.sm, borderRadius: radius.md, backgroundColor: c.surfaceTertiary },
  tools: { flexDirection: "row", justifyContent: "flex-end", gap: 14 },
  icRow: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  icPick: { width: 40, height: 40, borderRadius: 10, borderWidth: 1.5, borderColor: c.border, alignItems: "center", justifyContent: "center", backgroundColor: c.surfaceSecondary },
  dayRow: { gap: 6, paddingVertical: 4 },
  dayTxt: { fontSize: 14, fontWeight: "600", color: c.onSurface, fontFamily: fonts.body },
  binRow: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  bin: { borderWidth: 1, borderColor: c.border, borderRadius: 999, paddingHorizontal: 10, minHeight: 32, justifyContent: "center", backgroundColor: c.surfaceSecondary },
  binTxt: { fontSize: 13, color: c.onSurfaceSecondary, fontFamily: fonts.body },
  visRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  visTxt: { flex: 1, fontSize: 15, fontWeight: "600", color: c.onSurface, fontFamily: fonts.body },
  palRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  sw: { width: 30, height: 30, borderRadius: 15, borderWidth: 2, borderColor: "transparent" },
  swOn: { borderColor: c.onSurface },
  trRow: { flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" },
  trChip: { borderRadius: 999, paddingHorizontal: 10, paddingVertical: 3 },
  trTxt: { fontSize: 12.5, fontWeight: "700", fontFamily: fonts.body },
  saveBar: { position: "absolute", left: 0, right: 0, bottom: 0, flexDirection: "row", alignItems: "center", gap: spacing.md, padding: spacing.md, backgroundColor: c.surfaceSecondary, borderTopWidth: 1, borderTopColor: c.border },
  saveTxt: { flex: 1, color: c.onSurfaceSecondary, fontSize: 14, fontFamily: fonts.body },
  made: { gap: spacing.sm, borderTopWidth: 1, borderTopColor: c.border, paddingTop: spacing.sm },
  madeTxt: { color: c.onSurface, fontSize: 14, fontFamily: fonts.body },
  linkTxt: { color: c.brandText, fontSize: 13.5, fontFamily: fonts.body, textAlign: "center" },
  btnRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, justifyContent: "center" },
}));
