import React, { useEffect, useState } from "react";
import { View, Text, Pressable, Linking } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import * as Clipboard from "expo-clipboard";
import { router } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Header } from "@/src/components/Header";
import { Card, Field, Button, Loading, SectionTitle, ChipRow, useToast } from "@/src/components/ui";
import { Icon, type IconName } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useAuth } from "@/src/lib/auth";
import { api } from "@/src/lib/api";
import { upcomingFestivals } from "@/src/lib/festivals";

// Carmelo Crescita: what to do, week by week, to be found more on Google and by AI assistants.
type Part = { key: string; label: string; score: number; max: number; notes: string[] };
type Task = {
  id: string; title: string; why: string; text: string; done: boolean; hint?: string; form?: string; action?: string;
  setup?: string; links: { label: string; url: string }[]; people?: { name: string; check_out: string; wa: string }[];
};
type Gbp = { date?: string; reviews?: number; rating?: number; photos?: number; unanswered?: number; last_post?: string;
  views?: number; calls?: number; website_clicks?: number; directions?: number; searches?: number };
type AiResult = { question: string; answer?: string; named?: boolean; site_cited?: boolean; site_found?: boolean;
  services?: boolean; sources?: { url: string; title: string }[]; error?: string };
type Growth = {
  site_url: string;
  score: { total: number; parts: Part[] };
  trend: { week: string; total: number }[];
  tasks: Task[];
  gbp: Gbp | null;
  gbp_history: Gbp[];
  setup: { id: string; group: string; title: string; why: string; how: string; link: string; done: boolean }[];
  checks: { key: string; label: string; ok: boolean; fix: string }[];
  ai_test: { at: string; results: AiResult[]; summary: { named: number; site_cited: number; services: number; total: number } } | null;
  ai_running: boolean;
  ai_available: boolean;
  questions: string[];
};
type Msg = { q: string; a: string; at: string };
type Post = { id: string; at: string; channel: "gbp" | "instagram" | "facebook"; topic: string; text: string; photo: string; published: boolean; ai: boolean };
type Trends = {
  site: {
    weeks: { week: string; start: string; visits: number }[];
    sources: { source: string; label: string; now: number; before: number }[];
    pages: { page: string; label: string; visits: number }[];
    insights: string[];
  };
  market: { at: string; text: string; sources: { url: string; title: string }[] } | null;
  market_running: boolean;
  ai_available: boolean;
};

const TABS = [
  { key: "week", label: "Settimana", icon: "calendar-check-outline" as IconName },
  { key: "posts", label: "Post", icon: "pencil-outline" as IconName },
  { key: "trends", label: "Tendenze", icon: "chart-line" as IconName },
  { key: "chat", label: "Chiedi a Carmelo", icon: "chat-outline" as IconName },
  { key: "setup", label: "Primi passi", icon: "format-list-checks" as IconName },
];
const CHANNELS = [
  { key: "gbp", label: "Scheda Google", icon: "google" as IconName },
  { key: "instagram", label: "Instagram", icon: "instagram" as IconName },
  { key: "facebook", label: "Facebook", icon: "facebook" as IconName },
];
const CH_LABEL: Record<string, string> = { gbp: "Scheda Google", instagram: "Instagram", facebook: "Facebook" };
const host = (u: string) => u.replace(/^https?:\/\/(www\.)?/, "").split("/")[0];

const GBP_FIELDS: { key: keyof Gbp; label: string; decimal?: boolean }[] = [
  { key: "reviews", label: "Recensioni" },
  { key: "rating", label: "Voto medio (es. 4,9)", decimal: true },
  { key: "photos", label: "Foto" },
  { key: "unanswered", label: "Recensioni senza risposta" },
  { key: "views", label: "Visualizzazioni (ultimo mese)" },
  { key: "searches", label: "Ricerche (ultimo mese)" },
  { key: "website_clicks", label: "Clic sul sito" },
  { key: "calls", label: "Chiamate" },
  { key: "directions", label: "Richieste di indicazioni" },
];
const GROUPS: Record<string, string> = { site: "Sito su Google", ai: "Assistenti AI (ChatGPT, Claude, Copilot)", gbp: "Scheda Google", links: "Link e presenza" };
const OLD_TOOLS: { icon: IconName; label: string; route: string }[] = [
  { icon: "google", label: "Google Business: impostazioni, risposte alle recensioni", route: "/admin/google-business" },
  { icon: "bullhorn-outline", label: "Marketing AI: post, video, calendario", route: "/admin/marketing" },
  { icon: "star-circle-outline", label: "Recensioni in vetrina sul sito", route: "/admin/booking-reviews" },
  { icon: "robot-happy-outline", label: "Carmelo IA per gli ospiti: chat, itinerari, PDF", route: "/admin/carmelo" },
];

const fmtDate = (iso?: string) => (iso ? new Date(iso).toLocaleDateString("it-IT", { day: "numeric", month: "long" }) : "");

export default function AdminCrescita() {
  const s = useStyles();
  const { colors } = useTheme();
  const { token, loading } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [gbpForm, setGbpForm] = useState<Record<string, string>>({});
  const [showGbp, setShowGbp] = useState(false);
  const [savingGbp, setSavingGbp] = useState(false);
  const [openTask, setOpenTask] = useState<string | null>(null);
  const [openAi, setOpenAi] = useState<number | null>(null);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [tab, setTab] = useState("week");
  const [channel, setChannel] = useState("gbp");
  const [topic, setTopic] = useState<string>("");
  const [festId, setFestId] = useState<string>("");
  const [note, setNote] = useState("");
  const [writing, setWriting] = useState(false);

  useEffect(() => {
    if (!loading && !token) router.replace("/admin/login");
  }, [loading, token]);

  const q = useQuery({
    queryKey: ["admin-growth"],
    enabled: !!token,
    queryFn: async () => (await api.get<Growth>("/admin/growth")).data,
    refetchInterval: (query) => (query.state.data?.ai_running ? 8000 : false),
  });
  const chat = useQuery({
    queryKey: ["admin-growth-chat"],
    enabled: !!token,
    queryFn: async () => (await api.get<{ messages: Msg[] }>("/admin/growth/chat")).data.messages,
  });

  const posts = useQuery({
    queryKey: ["admin-growth-posts"],
    enabled: !!token && tab === "posts",
    queryFn: async () => (await api.get<{ posts: Post[]; topics: { key: string; title: string }[] }>("/admin/growth/posts")).data,
  });
  const trends = useQuery({
    queryKey: ["admin-growth-trends"],
    enabled: !!token && tab === "trends",
    queryFn: async () => (await api.get<Trends>("/admin/growth/trends")).data,
    refetchInterval: (query) => (query.state.data?.market_running ? 8000 : false),
  });
  const festivals = React.useMemo(() => {
    const limit = new Date(Date.now() + 75 * 86400000).toISOString().slice(0, 10);
    return upcomingFestivals()
      .filter((f) => f.start <= limit && f.province !== "IT")
      .slice(0, 8);
  }, []);

  if (loading || !token || !q.data) return <Loading />;
  const d = q.data;
  const put = (data: Growth) => qc.setQueryData(["admin-growth"], data);

  const copy = async (txt: string) => {
    await Clipboard.setStringAsync(txt);
    toast.show("Testo copiato", "success");
  };
  const open = (url: string) => (url.startsWith("/") ? router.push(url as any) : Linking.openURL(url));

  const toggleTask = async (t: Task) => {
    try {
      put((await api.post<Growth>(`/admin/growth/tasks/${t.id}`, { done: !t.done })).data);
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };
  const toggleSetup = async (id: string, done: boolean) => {
    try {
      put((await api.post<Growth>(`/admin/growth/setup/${id}`, { done })).data);
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };

  const startGbp = () => {
    const g = d.gbp || {};
    const f: Record<string, string> = {};
    GBP_FIELDS.forEach((x) => (f[x.key] = g[x.key] != null ? String(g[x.key]).replace(".", ",") : ""));
    f.last_post = g.last_post || "";
    setGbpForm(f);
    setShowGbp(true);
  };
  const saveGbp = async () => {
    const body: Record<string, any> = {};
    for (const x of GBP_FIELDS) {
      const raw = (gbpForm[x.key] || "").trim().replace(",", ".");
      if (!raw) continue;
      const n = Number(raw);
      if (!Number.isFinite(n) || n < 0) return toast.show(`${x.label}: numero non valido`, "error");
      if (x.key === "rating" && n > 5) return toast.show("Il voto va da 0 a 5", "error");
      body[x.key] = x.decimal ? n : Math.round(n);
    }
    if (gbpForm.last_post?.trim()) body.last_post = gbpForm.last_post.trim();
    setSavingGbp(true);
    try {
      put((await api.put<Growth>("/admin/growth/gbp", body)).data);
      setShowGbp(false);
      toast.show("Numeri salvati", "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore nel salvataggio", "error");
    } finally {
      setSavingGbp(false);
    }
  };

  const runAiTest = async () => {
    try {
      await api.post("/admin/growth/ai-test");
      toast.show("Test avviato: ci vogliono 2–3 minuti", "success");
      q.refetch();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };

  const ask = async () => {
    const text = question.trim();
    if (!text) return;
    setAsking(true);
    try {
      await api.post("/admin/growth/chat", { message: text });
      setQuestion("");
      chat.refetch();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Carmelo non risponde ora", "error");
    } finally {
      setAsking(false);
    }
  };

  const writePost = async () => {
    const f = festivals.find((x) => x.id === festId);
    setWriting(true);
    try {
      await api.post("/admin/growth/posts", {
        channel,
        topic: f ? null : topic || null,
        festival: f ? { name: f.name, place: f.place, when: f.dateLabel, description: f.description, approx: !!f.approx } : null,
        note: note.trim() || null,
      });
      setNote("");
      posts.refetch();
      toast.show("Post pronto", "success");
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    } finally {
      setWriting(false);
    }
  };
  const markPublished = async (p: Post) => {
    try {
      await api.post(`/admin/growth/posts/${p.id}/published`, { done: !p.published });
      posts.refetch();
      q.refetch();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };
  const deletePost = async (p: Post) => {
    await api.delete(`/admin/growth/posts/${p.id}`);
    posts.refetch();
  };
  const refreshMarket = async () => {
    try {
      await api.post("/admin/growth/trends/refresh");
      toast.show("Analisi avviata: 1–2 minuti", "success");
      trends.refetch();
    } catch (e: any) {
      toast.show(e?.response?.data?.detail || "Errore", "error");
    }
  };

  const total = d.score.total;
  const scoreColor = total >= 70 ? colors.success : total >= 40 ? colors.warning : colors.error;
  const prev = d.trend.length > 1 ? d.trend[d.trend.length - 2].total : null;
  const doneCount = d.tasks.filter((t) => t.done).length;
  const setupLeft = d.setup.filter((x) => !x.done).length;

  return (
    <View style={s.screen}>
      <Header title="Carmelo Crescita" kicker="Admin" showBack showLang={false} />
      <KeyboardAwareScrollView
        contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.md }}
        keyboardShouldPersistTaps="handled"
        showsVerticalScrollIndicator={false}
      >
        <Text style={s.intro}>
          Ogni settimana Carmelo ti dice cosa fare per farti trovare di più su Google, su Maps e dagli assistenti AI
          (Gemini, ChatGPT, Claude). Fai le azioni, spunta quelle fatte e guarda il punteggio salire.
        </Text>

        <ChipRow items={TABS} selected={tab} onSelect={setTab} />

        {tab === "week" && (
          <>
        {/* Score */}
        <Card style={{ gap: spacing.sm }} testID="growth-score">
          <View style={s.scoreRow}>
            <View style={[s.scoreCircle, { borderColor: scoreColor }]}>
              <Text style={[s.scoreNum, { color: scoreColor }]}>{total}</Text>
              <Text style={s.scoreMax}>su 100</Text>
            </View>
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={s.cardTitle}>Visibilità</Text>
              {prev != null && (
                <Text style={s.small}>
                  {total > prev ? `+${total - prev} rispetto alla settimana scorsa` : total < prev ? `${total - prev} rispetto alla settimana scorsa` : "Uguale alla settimana scorsa"}
                </Text>
              )}
              <Text style={s.small}>
                Azioni di questa settimana: {doneCount} su {d.tasks.length}
              </Text>
            </View>
          </View>
          {d.score.parts.map((p) => (
            <View key={p.key} style={{ gap: 4 }}>
              <View style={s.partHead}>
                <Text style={s.partLabel}>{p.label}</Text>
                <Text style={s.partVal}>
                  {p.score}/{p.max}
                </Text>
              </View>
              <View style={s.bar}>
                <View style={[s.barFill, { width: `${Math.round((p.score / p.max) * 100)}%`, backgroundColor: colors.brandPrimary }]} />
              </View>
              {p.notes.length > 0 && <Text style={s.small}>{p.notes.join(" · ")}</Text>}
            </View>
          ))}
        </Card>

        {/* This week */}
        <SectionTitle kicker="Da fare" title="Questa settimana" />
        {d.tasks.length === 0 && (
          <Card>
            <Text style={s.body}>Niente da fare questa settimana: ottimo lavoro.</Text>
          </Card>
        )}
        {d.tasks.map((t) => {
          const isOpen = openTask === t.id || (!t.done && openTask === null && t.id === d.tasks.find((x) => !x.done)?.id);
          return (
            <Card key={t.id} style={[{ gap: spacing.sm }, t.done && { opacity: 0.6 }]} testID={`task-${t.id}`}>
              <View style={s.taskHead}>
                <Pressable
                  accessibilityRole="checkbox"
                  accessibilityState={{ checked: t.done }}
                  accessibilityLabel={`Fatto: ${t.title}`}
                  testID={`task-done-${t.id}`}
                  onPress={() => toggleTask(t)}
                  hitSlop={8}
                  style={[s.check, t.done && { backgroundColor: colors.success, borderColor: colors.success }]}
                >
                  {t.done && <Icon name="check" size={16} color="#fff" />}
                </Pressable>
                <Pressable style={{ flex: 1 }} onPress={() => setOpenTask(isOpen ? "" : t.id)} accessibilityRole="button">
                  <Text style={[s.taskTitle, t.done && { textDecorationLine: "line-through" }]}>{t.title}</Text>
                </Pressable>
                <Icon name={isOpen ? "chevron-up" : "chevron-down"} size={20} color={colors.muted} />
              </View>
              {isOpen && (
                <View style={{ gap: spacing.sm }}>
                  <Text style={s.why}>Perché: {t.why}</Text>
                  {!!t.text && (
                    <View style={s.textBox}>
                      <Text style={s.body} selectable>
                        {t.text}
                      </Text>
                      <Pressable onPress={() => copy(t.text)} style={s.copyBtn} accessibilityRole="button" testID={`task-copy-${t.id}`}>
                        <Icon name="content-copy" size={16} color={colors.brandPrimary} />
                        <Text style={s.linkTxt}>Copia testo</Text>
                      </Pressable>
                    </View>
                  )}
                  {!!t.hint && <Text style={s.small}>{t.hint}</Text>}
                  {t.people && t.people.length > 0 && (
                    <View style={{ gap: 6 }}>
                      {t.people.map((p, i) => (
                        <View key={i} style={s.personRow}>
                          <Text style={[s.body, { flex: 1 }]}>
                            {p.name} · partito il {fmtDate(p.check_out)}
                          </Text>
                          {p.wa ? (
                            <Pressable onPress={() => Linking.openURL(p.wa)} style={s.waBtn} accessibilityRole="link">
                              <Icon name="whatsapp" size={16} color="#fff" />
                              <Text style={s.waTxt}>Invia</Text>
                            </Pressable>
                          ) : (
                            <Text style={s.small}>senza telefono</Text>
                          )}
                        </View>
                      ))}
                    </View>
                  )}
                  {t.people && t.people.length === 0 && (
                    <Text style={s.small}>Nessun ospite partito nelle ultime 3 settimane: manda il messaggio agli ultimi ospiti che ricordi.</Text>
                  )}
                  {t.form === "gbp" && <Button small label="Inserisci i numeri" icon="pencil" onPress={startGbp} testID="task-gbp-form" />}
                  {t.action === "ai_test" && (
                    <Button small label={d.ai_running ? "Test in corso…" : "Avvia il test"} icon="robot-outline" onPress={runAiTest} disabled={d.ai_running} />
                  )}
                  {t.links.length > 0 && (
                    <View style={s.links}>
                      {t.links.map((l) => (
                        <Pressable key={l.url} onPress={() => open(l.url)} style={s.linkBtn} accessibilityRole="link">
                          <Icon name="open-in-new" size={15} color={colors.brandPrimary} />
                          <Text style={s.linkTxt}>{l.label}</Text>
                        </Pressable>
                      ))}
                    </View>
                  )}
                </View>
              )}
            </Card>
          );
        })}

        {/* Google profile numbers */}
        <SectionTitle kicker="Una volta al mese" title="Numeri della scheda Google" />
        <Card style={{ gap: spacing.sm }} testID="growth-gbp">
          {!showGbp && (
            <>
              {d.gbp ? (
                <>
                  <Text style={s.small}>Aggiornati il {fmtDate(d.gbp.date)}</Text>
                  <View style={s.stats}>
                    {GBP_FIELDS.filter((x) => d.gbp?.[x.key] != null).map((x) => {
                      const cur = d.gbp?.[x.key] as number;
                      const old = d.gbp_history[1]?.[x.key] as number | undefined;
                      const delta = old != null && x.key !== "unanswered" ? cur - old : null;
                      return (
                        <View key={x.key} style={s.stat}>
                          <Text style={s.statNum}>{String(cur).replace(".", ",")}</Text>
                          <Text style={s.statLabel}>{x.label.replace(" (ultimo mese)", "").replace(" (es. 4,9)", "")}</Text>
                          {delta != null && delta !== 0 && (
                            <Text style={[s.statDelta, { color: delta > 0 ? colors.success : colors.error }]}>
                              {delta > 0 ? "+" : ""}
                              {Number.isInteger(delta) ? delta : delta.toFixed(1).replace(".", ",")}
                            </Text>
                          )}
                        </View>
                      );
                    })}
                  </View>
                  {!!d.gbp.last_post && <Text style={s.small}>Ultimo aggiornamento pubblicato: {fmtDate(d.gbp.last_post)}</Text>}
                </>
              ) : (
                <Text style={s.body}>
                  Apri la tua scheda Google → «Rendimento» e copia qui i numeri. Bastano quelli che trovi: i campi vuoti restano come prima.
                </Text>
              )}
              <Button small variant="outline" label={d.gbp ? "Aggiorna i numeri" : "Inserisci i numeri"} icon="pencil" onPress={startGbp} testID="gbp-edit" />
            </>
          )}
          {showGbp && (
            <View style={{ gap: spacing.sm }}>
              {GBP_FIELDS.map((x) => (
                <View key={x.key} style={{ gap: 4 }}>
                  <Text style={s.fieldLabel}>{x.label}</Text>
                  <Field
                    value={gbpForm[x.key] || ""}
                    onChangeText={(v) => setGbpForm((f) => ({ ...f, [x.key]: v }))}
                    keyboardType={x.decimal ? "decimal-pad" : "number-pad"}
                    testID={`gbp-${x.key}`}
                  />
                </View>
              ))}
              <View style={{ gap: 4 }}>
                <Text style={s.fieldLabel}>Data dell'ultimo aggiornamento pubblicato (AAAA-MM-GG)</Text>
                <Field value={gbpForm.last_post || ""} onChangeText={(v) => setGbpForm((f) => ({ ...f, last_post: v }))} placeholder="2026-12-20" testID="gbp-last_post" />
              </View>
              <View style={{ flexDirection: "row", gap: spacing.sm }}>
                <View style={{ flex: 1 }}>
                  <Button label="Salva" icon="content-save" onPress={saveGbp} loading={savingGbp} testID="gbp-save" />
                </View>
                <View style={{ flex: 1 }}>
                  <Button label="Annulla" variant="outline" onPress={() => setShowGbp(false)} />
                </View>
              </View>
            </View>
          )}
        </Card>

        {/* AI test */}
        <SectionTitle kicker="Ogni settimana" title="Cosa sanno di te le AI" />
        <Card style={{ gap: spacing.sm }} testID="growth-ai">
          <Text style={s.body}>
            Carmelo fa a un assistente AI con ricerca web {d.questions.length} domande da turista e controlla se nomina
            l'Appartamento Matteo, se cita il sito e se parla dei servizi (spiagge, itinerari, manuale).
          </Text>
          {d.ai_test ? (
            <>
              <Text style={s.small}>Ultimo test: {fmtDate(d.ai_test.at)}</Text>
              <View style={s.stats}>
                <View style={s.stat}>
                  <Text style={s.statNum}>
                    {d.ai_test.summary.named}/{d.ai_test.summary.total}
                  </Text>
                  <Text style={s.statLabel}>ti nomina</Text>
                </View>
                <View style={s.stat}>
                  <Text style={s.statNum}>
                    {d.ai_test.summary.site_cited}/{d.ai_test.summary.total}
                  </Text>
                  <Text style={s.statLabel}>cita il sito</Text>
                </View>
                <View style={s.stat}>
                  <Text style={s.statNum}>
                    {d.ai_test.summary.services}/{d.ai_test.summary.total}
                  </Text>
                  <Text style={s.statLabel}>parla dei servizi</Text>
                </View>
              </View>
              {d.ai_test.results.map((r, i) => (
                <Pressable key={i} onPress={() => setOpenAi(openAi === i ? null : i)} style={s.aiRow} accessibilityRole="button">
                  <View style={s.taskHead}>
                    <Icon
                      name={r.error ? "alert-circle-outline" : r.named ? "check-circle" : "close-circle-outline"}
                      size={18}
                      color={r.error ? colors.warning : r.named ? colors.success : colors.error}
                    />
                    <Text style={[s.body, { flex: 1 }]}>{r.question}</Text>
                  </View>
                  {openAi === i && (
                    <View style={{ gap: 6, marginTop: 6 }}>
                      <Text style={s.small}>{r.error || r.answer}</Text>
                      {!!r.sources?.length && (
                        <Text style={s.small}>Fonti: {r.sources.map((x) => x.url.replace(/^https?:\/\/(www\.)?/, "").split("/")[0]).join(", ")}</Text>
                      )}
                    </View>
                  )}
                </Pressable>
              ))}
            </>
          ) : (
            <Text style={s.small}>Test non ancora fatto.</Text>
          )}
          {d.ai_available ? (
            <Button
              small
              variant="outline"
              label={d.ai_running ? "Test in corso (2–3 minuti)…" : "Rifai il test"}
              icon="robot-outline"
              onPress={runAiTest}
              disabled={d.ai_running}
              testID="ai-test-run"
            />
          ) : (
            <Text style={s.small}>Per il test e la chat serve la chiave di Claude nelle impostazioni di Render (ANTHROPIC_API_KEY).</Text>
          )}
        </Card>

          </>
        )}

        {tab === "posts" && (
          <>
            <Card style={{ gap: spacing.sm }} testID="growth-post-form">
              <Text style={s.cardTitle}>Scrivi un post</Text>
              <Text style={s.fieldLabel}>Dove lo pubblichi</Text>
              <ChipRow items={CHANNELS} selected={channel} onSelect={setChannel} />
              <Text style={s.fieldLabel}>Di cosa parla</Text>
              <View style={s.pills}>
                {(posts.data?.topics || []).map((t) => (
                  <Pressable key={t.key} onPress={() => { setTopic(topic === t.key ? "" : t.key); setFestId(""); }}
                    style={[s.pill, topic === t.key && s.pillOn]} accessibilityRole="button" accessibilityState={{ selected: topic === t.key }}>
                    <Text style={[s.pillTxt, topic === t.key && s.pillTxtOn]}>{t.title}</Text>
                  </Pressable>
                ))}
              </View>
              {festivals.length > 0 && (
                <>
                  <Text style={s.fieldLabel}>Oppure una festa dei prossimi giorni</Text>
                  <View style={s.pills}>
                    {festivals.map((f) => (
                      <Pressable key={f.id} onPress={() => { setFestId(festId === f.id ? "" : f.id); setTopic(""); }}
                        style={[s.pill, festId === f.id && s.pillOn]} accessibilityRole="button" accessibilityState={{ selected: festId === f.id }}>
                        <Text style={[s.pillTxt, festId === f.id && s.pillTxtOn]}>
                          {f.icon} {f.name} · {f.place}
                        </Text>
                      </Pressable>
                    ))}
                  </View>
                </>
              )}
              <Field value={note} onChangeText={setNote} placeholder="Indicazioni per Carmelo (facoltativo): es. offerta per maggio" icon="lightbulb-outline" multiline testID="post-note" />
              <Button label="Scrivi il post" icon="creation" onPress={writePost} loading={writing} testID="post-write" />
              <Text style={s.small}>
                {d.ai_available
                  ? "Carmelo scrive con i dati veri del sito e le tendenze del momento, senza ripetere i post recenti."
                  : "Senza la chiave di Claude ricevi il testo pronto del tema scelto, adattato al canale."}
              </Text>
            </Card>
            {(posts.data?.posts || []).map((p) => (
              <Card key={p.id} style={[{ gap: spacing.sm }, p.published && { opacity: 0.65 }]} testID={`post-${p.id}`}>
                <View style={s.taskHead}>
                  <Icon name={CHANNELS.find((c) => c.key === p.channel)?.icon || "text"} size={18} color={colors.brandPrimary} />
                  <Text style={[s.partLabel, { flex: 1 }]}>
                    {CH_LABEL[p.channel]}{p.topic ? ` · ${p.topic}` : ""}
                  </Text>
                  <Text style={s.small}>{fmtDate(p.at)}</Text>
                </View>
                <View style={s.textBox}>
                  <Text style={s.body} selectable>{p.text}</Text>
                </View>
                {!!p.photo && <Text style={s.small}>Foto: {p.photo}</Text>}
                <View style={s.links}>
                  <Pressable onPress={() => copy(p.text)} style={s.linkBtn} accessibilityRole="button">
                    <Icon name="content-copy" size={15} color={colors.brandPrimary} />
                    <Text style={s.linkTxt}>Copia</Text>
                  </Pressable>
                  <Pressable onPress={() => markPublished(p)} style={s.linkBtn} accessibilityRole="button" testID={`post-pub-${p.id}`}>
                    <Icon name={p.published ? "check-circle" : "check-circle-outline"} size={15} color={p.published ? colors.success : colors.brandPrimary} />
                    <Text style={s.linkTxt}>{p.published ? "Pubblicato" : "Segna pubblicato"}</Text>
                  </Pressable>
                  <Pressable onPress={() => deletePost(p)} style={s.linkBtn} accessibilityRole="button">
                    <Icon name="trash-can-outline" size={15} color={colors.muted} />
                    <Text style={[s.linkTxt, { color: colors.muted }]}>Elimina</Text>
                  </Pressable>
                </View>
              </Card>
            ))}
          </>
        )}

        {tab === "trends" && (
          <>
            {!trends.data ? (
              <Loading />
            ) : (
              <>
                <SectionTitle kicker="Ultime 4 settimane" title="Il tuo sito" />
                <Card style={{ gap: spacing.sm }} testID="trends-site">
                  {trends.data.site.insights.map((t, i) => (
                    <View key={i} style={s.checkRow}>
                      <Icon name="circle-small" size={18} color={colors.brandPrimary} />
                      <Text style={[s.body, { flex: 1 }]}>{t}</Text>
                    </View>
                  ))}
                  <Text style={s.fieldLabel}>Visite per settimana (data del lunedì)</Text>
                  <View style={s.chart}>
                    {(() => {
                      const max = Math.max(1, ...trends.data.site.weeks.map((w) => w.visits));
                      return trends.data.site.weeks.map((w) => (
                        <View key={w.week} style={s.chartCol} accessibilityLabel={`Settimana dal ${fmtDate(w.start)}: ${w.visits} visite`}>
                          <Text style={s.chartVal}>{w.visits}</Text>
                          <View style={[s.chartBar, { height: Math.max(2, (w.visits / max) * 90), backgroundColor: colors.brandPrimary }]} />
                          <Text style={s.chartLbl}>{w.start.slice(8, 10)}/{w.start.slice(5, 7)}</Text>
                        </View>
                      ));
                    })()}
                  </View>
                  {trends.data.site.sources.length > 0 && (
                    <>
                      <Text style={s.fieldLabel}>Da dove arrivano (ora · prima)</Text>
                      {trends.data.site.sources.map((x) => (
                        <View key={x.source} style={s.partHead}>
                          <Text style={s.body}>{x.label}</Text>
                          <Text style={s.partVal}>{x.now} · {x.before}</Text>
                        </View>
                      ))}
                    </>
                  )}
                </Card>
                <SectionTitle kicker="Dal web, ogni settimana" title="Il mercato" />
                <Card style={{ gap: spacing.sm }} testID="trends-market">
                  {trends.data.market ? (
                    <>
                      <Text style={s.small}>Analisi del {fmtDate(trends.data.market.at)}</Text>
                      {trends.data.market.text.split(/\n(?=### )/).map((blk, i) => {
                        const [title, ...rest] = blk.replace(/^### /, "").split("\n");
                        return (
                          <View key={i} style={s.trendBlk}>
                            <Text style={s.taskTitle}>{title}</Text>
                            <Text style={s.body} selectable>{rest.join("\n").trim()}</Text>
                          </View>
                        );
                      })}
                      {trends.data.market.sources.length > 0 && (
                        <Text style={s.small}>Fonti: {trends.data.market.sources.map((x) => host(x.url)).filter((v, i, a) => a.indexOf(v) === i).join(", ")}</Text>
                      )}
                    </>
                  ) : (
                    <Text style={s.body}>
                      Carmelo cerca sul web cosa cercano i viaggiatori per la Sicilia occidentale nei prossimi 3 mesi (paesi, eventi, voli,
                      prezzi) e ti dice cosa fare. I post usano queste tendenze.
                    </Text>
                  )}
                  {trends.data.ai_available ? (
                    <Button small variant="outline" icon="refresh" onPress={refreshMarket} disabled={trends.data.market_running}
                      label={trends.data.market_running ? "Analisi in corso…" : trends.data.market ? "Aggiorna l'analisi" : "Analizza il mercato"} testID="trends-refresh" />
                  ) : (
                    <Text style={s.small}>Serve la chiave di Claude nelle impostazioni di Render (ANTHROPIC_API_KEY).</Text>
                  )}
                </Card>
              </>
            )}
          </>
        )}

        {tab === "chat" && (
          <>
        {/* Chat */}
        <SectionTitle kicker="Chiedi a Carmelo" title="Consigli su misura" />
        <Card style={{ gap: spacing.sm }} testID="growth-chat">
          {(chat.data || []).slice(-6).map((m, i) => (
            <View key={i} style={{ gap: 6 }}>
              <View style={s.bubbleMe}>
                <Text style={s.body}>{m.q}</Text>
              </View>
              <View style={s.bubbleBot}>
                <Text style={s.body} selectable>
                  {m.a}
                </Text>
              </View>
            </View>
          ))}
          {!chat.data?.length && (
            <Text style={s.small}>Esempi: «Cosa scrivo nella descrizione della scheda Google?» · «Come rispondo a una recensione da 3 stelle?» · «Perché Gemini non mi trova?»</Text>
          )}
          <Field value={question} onChangeText={setQuestion} placeholder="Scrivi la tua domanda" icon="comment-question-outline" multiline testID="growth-question" />
          <Button label="Chiedi" icon="send" onPress={ask} loading={asking} disabled={!d.ai_available || !question.trim()} testID="growth-ask" />
        </Card>

          </>
        )}

        {tab === "setup" && (
          <>
        {/* Setup */}
        <SectionTitle kicker={setupLeft ? `Ne mancano ${setupLeft}` : "Tutto fatto"} title="Primi passi (una volta sola)" />
        {Object.entries(GROUPS).map(([g, label]) => (
          <Card key={g} style={{ gap: spacing.sm }}>
            <Text style={s.cardTitle}>{label}</Text>
            {d.setup
              .filter((x) => x.group === g)
              .map((x) => (
                <View key={x.id} style={s.setupRow}>
                  <Pressable
                    accessibilityRole="checkbox"
                    accessibilityState={{ checked: x.done }}
                    accessibilityLabel={`Fatto: ${x.title}`}
                    onPress={() => toggleSetup(x.id, !x.done)}
                    hitSlop={8}
                    style={[s.check, x.done && { backgroundColor: colors.success, borderColor: colors.success }]}
                    testID={`setup-${x.id}`}
                  >
                    {x.done && <Icon name="check" size={16} color="#fff" />}
                  </Pressable>
                  <View style={{ flex: 1, gap: 2 }}>
                    <Text style={[s.taskTitle, x.done && { textDecorationLine: "line-through", opacity: 0.6 }]}>{x.title}</Text>
                    {!x.done && (
                      <>
                        <Text style={s.small}>{x.why}</Text>
                        <Text style={s.small} selectable>
                          Come: {x.how}
                        </Text>
                        {!!x.link && (
                          <Pressable onPress={() => Linking.openURL(x.link)} accessibilityRole="link">
                            <Text style={s.linkTxt}>Apri</Text>
                          </Pressable>
                        )}
                      </>
                    )}
                  </View>
                </View>
              ))}
          </Card>
        ))}

        {/* Site checks */}
        <SectionTitle kicker="Controllo automatico" title="Il sito" />
        <Card style={{ gap: 6 }}>
          {d.checks.map((c) => (
            <View key={c.key} style={s.checkRow}>
              <Icon name={c.ok ? "check-circle" : "alert-circle-outline"} size={18} color={c.ok ? colors.success : colors.warning} />
              <View style={{ flex: 1 }}>
                <Text style={s.body}>{c.label}</Text>
                {!c.ok && !!c.fix && <Text style={s.small}>{c.fix}</Text>}
              </View>
            </View>
          ))}
        </Card>

        {/* Other tools */}
        <SectionTitle title="Altri strumenti" />
        <Card style={{ gap: 4 }}>
          {OLD_TOOLS.map((t) => (
            <Pressable key={t.route} onPress={() => router.push(t.route as any)} style={s.toolRow} accessibilityRole="link">
              <Icon name={t.icon} size={20} color={colors.brandPrimary} />
              <Text style={[s.body, { flex: 1 }]}>{t.label}</Text>
              <Icon name="chevron-right" size={20} color={colors.muted} />
            </Pressable>
          ))}
        </Card>
          </>
        )}
      </KeyboardAwareScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  intro: { color: c.muted, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  body: { color: c.onSurface, fontSize: 14, lineHeight: 20, fontFamily: fonts.body },
  small: { color: c.muted, fontSize: 12.5, lineHeight: 18, fontFamily: fonts.body },
  why: { color: c.muted, fontSize: 13, lineHeight: 19, fontFamily: fonts.body },
  cardTitle: { color: c.onSurface, fontSize: 16, fontWeight: "700", fontFamily: fonts.body },
  scoreRow: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  scoreCircle: { width: 84, height: 84, borderRadius: 42, borderWidth: 5, alignItems: "center", justifyContent: "center" },
  scoreNum: { fontSize: 28, fontWeight: "800", fontFamily: fonts.body, fontVariant: ["tabular-nums"] },
  scoreMax: { color: c.muted, fontSize: 11, fontFamily: fonts.body, marginTop: -2 },
  partHead: { flexDirection: "row", justifyContent: "space-between" },
  partLabel: { color: c.onSurface, fontSize: 14, fontWeight: "600", fontFamily: fonts.body },
  partVal: { color: c.muted, fontSize: 13, fontFamily: fonts.body, fontVariant: ["tabular-nums"] },
  bar: { height: 8, borderRadius: 4, backgroundColor: c.divider, overflow: "hidden" },
  barFill: { height: 8, borderRadius: 4 },
  taskHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  taskTitle: { color: c.onSurface, fontSize: 15, fontWeight: "600", lineHeight: 21, fontFamily: fonts.body },
  check: { width: 26, height: 26, borderRadius: 7, borderWidth: 2, borderColor: c.borderStrong, alignItems: "center", justifyContent: "center" },
  textBox: { backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: spacing.sm, gap: 8 },
  copyBtn: { flexDirection: "row", alignItems: "center", gap: 6, alignSelf: "flex-start" },
  links: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  linkBtn: { flexDirection: "row", alignItems: "center", gap: 6, paddingVertical: 6 },
  linkTxt: { color: c.brandPrimary, fontSize: 14, fontWeight: "600", fontFamily: fonts.body },
  personRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: 4, borderBottomWidth: 1, borderBottomColor: c.divider },
  waBtn: { flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: "#1F8A4C", borderRadius: radius.pill, paddingVertical: 6, paddingHorizontal: 12 },
  waTxt: { color: "#fff", fontSize: 13, fontWeight: "700", fontFamily: fonts.body },
  stats: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  stat: { minWidth: 96, flexGrow: 1, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: spacing.sm },
  statNum: { color: c.onSurface, fontSize: 20, fontWeight: "800", fontFamily: fonts.body, fontVariant: ["tabular-nums"] },
  statLabel: { color: c.muted, fontSize: 12, fontFamily: fonts.body },
  statDelta: { fontSize: 12, fontWeight: "700", fontFamily: fonts.body },
  fieldLabel: { color: c.onSurface, fontSize: 13, fontWeight: "600", fontFamily: fonts.body },
  aiRow: { paddingVertical: 8, borderTopWidth: 1, borderTopColor: c.divider },
  bubbleMe: { alignSelf: "flex-end", maxWidth: "88%", backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: spacing.sm },
  bubbleBot: { alignSelf: "flex-start", maxWidth: "95%", borderWidth: 1, borderColor: c.border, borderRadius: radius.md, padding: spacing.sm },
  setupRow: { flexDirection: "row", alignItems: "flex-start", gap: spacing.sm, paddingVertical: 6, borderTopWidth: 1, borderTopColor: c.divider },
  checkRow: { flexDirection: "row", alignItems: "flex-start", gap: spacing.sm, paddingVertical: 4 },
  pills: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  pill: { maxWidth: "100%", paddingVertical: 7, paddingHorizontal: 12, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surface },
  pillOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  pillTxt: { color: c.onSurface, fontSize: 13, fontFamily: fonts.body },
  pillTxtOn: { color: c.onBrandPrimary, fontWeight: "700" },
  chart: { flexDirection: "row", alignItems: "flex-end", gap: 6, height: 130, paddingTop: 8 },
  chartCol: { flex: 1, alignItems: "center", justifyContent: "flex-end", gap: 3 },
  chartBar: { width: "70%", borderRadius: 4 },
  chartVal: { color: c.muted, fontSize: 11, fontFamily: fonts.body, fontVariant: ["tabular-nums"] },
  chartLbl: { color: c.muted, fontSize: 10, fontFamily: fonts.body },
  trendBlk: { gap: 4, paddingVertical: 8, borderTopWidth: 1, borderTopColor: c.divider },
  toolRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: 10 },
}));
