import React, { useEffect, useState } from "react";
import { View, Text, Pressable, Switch } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, SectionTitle, Loading, ChipRow, EmptyState, useToast } from "@/src/components/ui";
import { DateField } from "@/src/components/CalendarLazy";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";

const today = () => new Date().toISOString().slice(0, 10);
const inOneYear = () => {
  const d = new Date();
  d.setFullYear(d.getFullYear() + 1);
  return d.toISOString().slice(0, 10);
};

// Current Italian time as "YYYY-MM-DD" and "HH:MM:SS" (the codes run on Italian time, whatever the device says).
function romeNow(offsetMs = 0) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Rome", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  }).formatToParts(new Date(Date.now() + offsetMs));
  const g = (t: string) => parts.find((p) => p.type === t)?.value ?? "00";
  return { date: `${g("year")}-${g("month")}-${g("day")}`, time: `${g("hour")}:${g("minute")}:${g("second")}` };
}
const TIME_RE = /^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$/;
const isOver = (it: any) => (it.ends_at ? Date.parse(it.ends_at) < Date.now() : (it.valid_to || "9999") < romeNow().date);
const fmtWhen = (iso?: string) => {
  if (!iso) return "";
  const d = new Date(iso);
  return new Intl.DateTimeFormat("it-IT", { timeZone: "Europe/Rome", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: d.getSeconds() ? "2-digit" : undefined }).format(d);
};

export default function AdminDiscounts() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();

  const [code, setCode] = useState("");
  const [type, setType] = useState("discount");
  const [percent, setPercent] = useState("");
  const [from, setFrom] = useState(today());
  const [to, setTo] = useState(inOneYear());
  const [active, setActive] = useState(true);
  const [fromTime, setFromTime] = useState("00:00");
  const [toTime, setToTime] = useState("23:59");

  // Test: a guest code that works for one minute starting now.
  const oneMinute = () => {
    const a = romeNow(), b = romeNow(60_000);
    setType("ai_access");
    setFrom(a.date); setFromTime(a.time);
    setTo(b.date); setToTime(b.time);
    if (!code.trim()) setCode("PROVA" + a.time.replace(/:/g, "").slice(0, 4));
  };
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const codes = useQuery({
    queryKey: ["discount-codes"],
    enabled: !!token,
    queryFn: async () => (await api.get("/discount-codes")).data as any[],
  });

  const create = async () => {
    if (!code.trim()) return toast.show("Inserisci un codice", "error");
    if (type === "discount" && (!percent || parseFloat(percent) <= 0)) return toast.show("Percentuale obbligatoria", "error");
    if (type === "ai_access" && (!TIME_RE.test(fromTime) || !TIME_RE.test(toTime))) return toast.show("Scrivi l'ora come 14:30", "error");
    setSaving(true);
    try {
      await api.post("/discount-codes", {
        code: code.trim().toUpperCase(),
        type,
        percent: type === "discount" ? parseFloat(percent) : null,
        valid_from: from,
        valid_to: to,
        starts_at: type === "ai_access" ? `${from}T${fromTime}` : undefined,
        ends_at: type === "ai_access" ? `${to}T${toTime}${toTime.length === 5 ? ":59" : ""}` : undefined,
        active,
      });
      toast.show("Codice creato", "success");
      qc.invalidateQueries({ queryKey: ["discount-codes"] });
      setCode(""); setPercent("");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: string) => {
    try {
      await api.delete(`/discount-codes/${id}`);
      qc.invalidateQueries({ queryKey: ["discount-codes"] });
      toast.show("Codice eliminato", "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };

  const purgeExpired = async () => {
    try {
      const res = await api.delete("/discount-codes/expired");
      qc.invalidateQueries({ queryKey: ["discount-codes"] });
      toast.show(`Eliminati ${res.data?.deleted ?? 0} codici scaduti`, "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };

  if (loading || !token) return <Loading />;
  const list = codes.data ?? [];

  return (
    <View style={s.screen}>
      <Header title="Codici sconto e accesso" kicker="Admin" showBack showLang={false} />
      <KeyboardAwareScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl }} bottomOffset={20} showsVerticalScrollIndicator={false}>
        <Card style={{ gap: spacing.sm }}>
          <SectionTitle title="Nuovo codice" />
          <Field value={code} onChangeText={setCode} placeholder="Codice (es. ESTATE10)" icon="ticket-percent-outline" autoCapitalize="characters" testID="dc-code" />
          <ChipRow
            items={[{ key: "discount", label: "Sconto %", icon: "sale" }, { key: "ai_access", label: "Accesso ospite", icon: "key-variant" }]}
            selected={type}
            onSelect={setType}
          />
          {type === "discount" ? (
            <Field value={percent} onChangeText={setPercent} placeholder="Percentuale sconto (%)" icon="percent-outline" keyboardType="numeric" testID="dc-percent" />
          ) : null}
          <View style={s.dateRow}>
            <View style={{ flex: 1 }}>
              <Text style={s.miniLabel}>DAL</Text>
              <DateField value={from} onChange={setFrom} testID="dc-from" />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={s.miniLabel}>AL</Text>
              <DateField value={to} onChange={setTo} minDate={from} testID="dc-to" />
            </View>
          </View>
          {type === "ai_access" ? (
            <>
              <View style={s.dateRow}>
                <View style={{ flex: 1 }}>
                  <Text style={s.miniLabel}>DALLE ORE</Text>
                  <Field value={fromTime} onChangeText={setFromTime} placeholder="00:00" icon="clock-outline" testID="dc-from-time" />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={s.miniLabel}>ALLE ORE</Text>
                  <Field value={toTime} onChangeText={setToTime} placeholder="23:59" icon="clock-outline" testID="dc-to-time" />
                </View>
              </View>
              <Text style={s.hint}>Ora italiana. Il codice sblocca il manuale della casa e i servizi solo in questo intervallo; alla fine si blocca da solo, anche se l'ospite ha la pagina aperta.</Text>
              <Button testID="dc-one-minute" label="Prova: codice valido 1 minuto da adesso" icon="timer-outline" variant="outline" onPress={oneMinute} small />
            </>
          ) : null}
          <View style={s.switchRow}>
            <Text style={s.switchLabel}>Attivo</Text>
            <Switch value={active} onValueChange={setActive} trackColor={{ true: colors.brandPrimary }} testID="dc-active" />
          </View>
          <Button testID="dc-create" label="Crea codice" icon="plus" onPress={create} loading={saving} />
        </Card>
        <View style={{ marginTop: spacing.sm }}>
          <Button testID="dc-purge-expired" label="Elimina codici scaduti" icon="broom" variant="outline" onPress={purgeExpired} small />
        </View>

        <SectionTitle title={`Codici (${list.length})`} />
        {codes.isLoading ? (
          <Loading />
        ) : list.length === 0 ? (
          <EmptyState icon="ticket-outline" title="Nessun codice" subtitle="Crea il primo codice qui sopra." />
        ) : (
          <View style={{ gap: spacing.sm }}>
            {list.map((it) => (
              <Card key={it.id} style={s.item} testID={`dc-item-${it.code}`}>
                <View style={[s.tIcon, { backgroundColor: (it.type === "ai_access" ? colors.olive : colors.brandPrimary) + "22" }]}>
                  <Icon name={it.type === "ai_access" ? "key-variant" : "sale"} size={20} color={it.type === "ai_access" ? colors.olive : colors.brandPrimary} />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={s.code}>{it.code}{it.note ? <Text style={s.meta}>  · {it.note}</Text> : null}</Text>
                  <Text style={s.meta}>
                    {it.type === "ai_access" ? "Accesso ospite" : `Sconto ${it.percent}%`} ·{" "}
                    {it.type === "ai_access" && it.starts_at ? `${fmtWhen(it.starts_at)} → ${fmtWhen(it.ends_at)}` : `${it.valid_from} → ${it.valid_to}`}
                  </Text>
                  {!it.active ? <Text style={s.inactive}>disattivato</Text> : isOver(it) ? <Text style={s.inactive}>scaduto</Text> : null}
                </View>
                <Pressable testID={`dc-del-${it.code}`} onPress={() => remove(it.id)} hitSlop={8} style={s.del}>
                  <Icon name="trash-can-outline" size={20} color={colors.error} />
                </Pressable>
              </Card>
            ))}
          </View>
        )}
      </KeyboardAwareScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  dateRow: { flexDirection: "row", gap: spacing.sm },
  miniLabel: { color: c.muted, fontSize: 10, letterSpacing: 1.5, fontWeight: "700", fontFamily: fonts.body, marginBottom: 4 },
  hint: { color: c.muted, fontSize: 12.5, lineHeight: 18, fontFamily: fonts.body },
  switchRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 4 },
  switchLabel: { color: c.onSurface, fontSize: 15, fontFamily: fonts.body },
  item: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  tIcon: { width: 44, height: 44, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
  code: { color: c.onSurface, fontSize: 17, fontFamily: fonts.heading, letterSpacing: 1 },
  meta: { color: c.muted, fontSize: 12, fontFamily: fonts.body, marginTop: 2 },
  inactive: { color: c.error, fontSize: 11, fontFamily: fonts.body, marginTop: 2 },
  del: { padding: 6 },
}));
