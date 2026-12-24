import React, { useEffect, useMemo, useRef, useState } from "react";
import { View, Text, Pressable, ScrollView, Linking, Platform } from "react-native";
import { router, useLocalSearchParams } from "expo-router";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import * as Clipboard from "expo-clipboard";

import { Header } from "@/src/components/Header";
import { Button, Loading } from "@/src/components/ui";
import { Icon, IconName } from "@/src/components/Icon";
import { Photo } from "@/src/components/Photo";
import { LockedSection } from "@/src/components/LockedSection";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { api } from "@/src/lib/api";
import { fmtRome } from "@/src/lib/romeTime";
import { usePhotos } from "@/src/lib/queries";
import { useGuestAccess } from "@/src/lib/guestAccess";
import { useLayout, useHydrated } from "@/src/lib/layout";
import { storage } from "@/src/utils/storage";
import { SECTION_COLORS, SECTION_ICONS, RULE_ICONS, BIN_COLORS, DAY_ORDER, tint } from "@/src/lib/manualTheme";
import i18n from "@/src/i18n";
import { binsOn, covered, outFrom, romeDate, romeHour } from "@/src/lib/raccolta";

// The guest's house manual: one page with its own icon bar on top, a colour per section and a home
// with Wi-Fi and tonight's rubbish. Wi-Fi and "how to get in" need a valid guest code (also in the link: ?code=).
// The last copy is kept on the phone, so the manual still opens without internet.

type Item = { t?: string; p?: string; q?: string; a?: string; i?: string };
type Content = {
  benvenuto?: string; wifi_rete?: string; wifi_password?: string; wifi_dove?: string;
  checkin?: string; checkout?: string; entrare?: string; parcheggio?: string; pagare?: string;
  casa?: Item[]; regole?: Item[]; rifiuti_dove?: string; rifiuti_cal?: Record<string, string[]>;
  dintorni?: Item[]; faq?: Item[]; partenza?: string[]; saluto?: string;
  colori?: Record<string, string>; sezioni?: string[];
};
type ManualResp = { content: Content; unlocked: boolean; expires_at?: string | null; offline?: boolean };

const HERO_IMG = require("../assets/images/hero-trappeto.jpg");
const ADDRESS = "Via Gioacchino Rossini, 40 · 90040 Trappeto (PA)";
const MAPS = "https://www.google.com/maps/search/?api=1&query=Appartamento%20Matteo%2C%20Via%20Gioacchino%20Rossini%2040%2C%2090040%20Trappeto%20PA";

const cacheKey = (lang: string, code: string) => `manual_cache_${lang}_${code ? "c" : "x"}`;

function useManual(lang: string, code: string) {
  return useQuery<ManualResp>({
    queryKey: ["manual", lang, code],
    queryFn: async () => {
      try {
        const r = await api.get("/manual", { params: { lang, code: code || undefined } });
        storage.setItem(cacheKey(lang, code), JSON.stringify(r.data));
        return r.data;
      } catch (e: any) {
        if (e?.response) throw e;
        const saved = await storage.getItem<string>(cacheKey(lang, code), "");
        if (saved) return { ...JSON.parse(saved), offline: true };
        throw e;
      }
    },
    staleTime: 60_000,
  });
}

export default function ManualScreen() {
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const layout = useLayout();
  const hydrated = useHydrated();
  const params = useLocalSearchParams<{ code?: string; s?: string }>();
  const access = useGuestAccess();
  const lang = (i18n.language || "it").slice(0, 2);
  const [sec, setSec] = useState<string>(typeof params.s === "string" ? params.s : "home");
  const [badCode, setBadCode] = useState(false);
  const [startsAt, setStartsAt] = useState<string | null>(null);
  const scroll = useRef<ScrollView>(null);
  const photos = usePhotos();

  // A code in the link unlocks the guest area on this phone (once).
  useEffect(() => {
    const c = typeof params.code === "string" ? params.code.trim().toUpperCase() : "";
    if (!c || c === access.code) return;
    access.unlock(c).catch(async (e: any) => {
      if (!e?.response) return;
      // A code that will work later (the stay has not started yet) gets its own message.
      const r = await api.get("/manual/code-start", { params: { code: c } }).catch(() => null);
      if (r?.data?.starts_at) setStartsAt(r.data.starts_at);
      else setBadCode(true);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params.code]);

  // Keeps the page available offline (website only).
  useEffect(() => {
    if (Platform.OS !== "web" || typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
    navigator.serviceWorker.register("/manual-sw.js").catch(() => {});
  }, []);

  const q = useManual(lang, hydrated ? access.code : "");
  const c = q.data?.content ?? {};
  const color = (k: string) => c.colori?.[k] || SECTION_COLORS[k];

  // Official Trappeto calendar (see raccolta.ts): what goes out tonight is what is collected tomorrow
  // morning; between midnight and 6:00 it is still this morning's collection.
  const early = romeHour() < 6;
  const pickDate = romeDate(early ? 0 : 1);
  const official = binsOn(pickDate);
  const hasOfficial = official !== null;

  const visible = useMemo(() => {
    const has: Record<string, boolean> = {
      arrivo: true,
      casa: !!c.casa?.length,
      regole: !!c.regole?.length,
      rifiuti: hasOfficial || !!(c.rifiuti_dove || Object.keys(c.rifiuti_cal ?? {}).length),
      dintorni: !!c.dintorni?.length,
      servizi: true, itinerari: true, faq: true,
      partenza: !!(c.checkout || c.partenza?.length || c.saluto),
    };
    return (c.sezioni ?? Object.keys(has)).filter((k) => has[k]);
  }, [c, hasOfficial]);

  const go = (k: string) => {
    setSec(k);
    scroll.current?.scrollTo({ y: 0, animated: false });
  };

  const today = new Date().getDay();
  const cal = c.rifiuti_cal ?? {};
  const hasCal = hasOfficial || Object.keys(cal).length > 0;
  const binName = (b: string) => t(`manual.bins.${b}`, { defaultValue: b });
  const tonight = ((hasOfficial ? official : cal[String(today)]) ?? []).map(binName).join(" + ") || t("manual.no_collection");
  const nextDays = hasOfficial ? Array.from({ length: 7 }, (_, i) => romeDate((early ? 0 : 1) + i)).filter(covered) : [];
  const dateLabel = (d: string) =>
    new Intl.DateTimeFormat(i18n.language, { weekday: "long", timeZone: "UTC" }).format(new Date(d + "T12:00:00Z"));
  const binRow = (b: string) => (
    <View key={b} style={s.bin}>
      <View style={[s.dot, { backgroundColor: BIN_COLORS[b] ?? "#777" }]} />
      <Text style={s.binTxt}>{binName(b)}</Text>
    </View>
  );
  const dayName = (d: number) => new Intl.DateTimeFormat(i18n.language, { weekday: "long" }).format(new Date(2024, 0, 7 + d));
  const unlocked = !!q.data?.unlocked;
  const heroSrc = photos.data?.[0]?.data_url ? { uri: photos.data[0].data_url } : HERO_IMG;
  const open = (path: string) => router.push(path as never);

  const card = (children: React.ReactNode, key?: string | number) => (
    <View key={key} style={s.card}>
      {children}
    </View>
  );
  const textCard = (title: string, body?: string, key?: string | number) =>
    body ? card(<><Text style={s.cardTitle}>{title}</Text><Text style={s.cardText}>{body}</Text></>, key) : null;
  const times = () =>
    c.checkin || c.checkout ? (
      <View style={s.two}>
        {c.checkin ? card(<><Text style={s.k}>{t("manual.checkin")}</Text><Text style={s.v}>{c.checkin}</Text></>) : null}
        {c.checkout ? card(<><Text style={s.k}>{t("manual.checkout")}</Text><Text style={s.v}>{c.checkout}</Text></>) : null}
      </View>
    ) : null;
  const netNote = () =>
    card(<><Text style={[s.cardTitle, { color: colors.brandText }]}>{t("manual.net_title")}</Text><Text style={s.cardText}>{t("manual.net_text")}</Text></>);
  const tile = (key: string, icon: IconName, label: string, onPress: () => void, col: string, wide?: boolean) => (
    <Pressable key={key} onPress={onPress} style={[s.tile, wide && s.tileWide]} accessibilityRole="button" testID={`manual-tile-${key}`}>
      <View style={[s.tileIc, { backgroundColor: tint(col, 0.15, "#FFFFFF") }]}>
        <Icon name={icon} size={22} color={col} />
      </View>
      <Text style={s.tileTxt}>{label}</Text>
    </Pressable>
  );
  const locked = () => (
    <LockedSection compact title={t("manual.locked_title")} text={t("manual.locked_text")} />
  );

  const sections: Record<string, () => React.ReactNode> = {
    arrivo: () => (
      <>
        {times()}
        {card(<>
          <Text style={s.cardTitle}>{t("manual.address")}</Text>
          <Text style={s.cardText}>{ADDRESS}</Text>
          <Pressable onPress={() => Linking.openURL(MAPS)} accessibilityRole="link"><Text style={s.link}>{t("manual.open_maps")}</Text></Pressable>
        </>)}
        {unlocked ? textCard(t("manual.how_in"), c.entrare) : locked()}
        {textCard(t("manual.parking"), c.parcheggio)}
        {textCard(t("manual.pay"), c.pagare)}
      </>
    ),
    wifi: () =>
      unlocked ? (
        <View style={[s.card, { backgroundColor: color("wifi"), borderColor: color("wifi") }]}>
          {c.wifi_rete ? (
            <>
              <Text style={s.onColorSmall}>{t("manual.wifi_network")}</Text>
              <Text style={s.onColorBig} selectable>{c.wifi_rete}</Text>
            </>
          ) : null}
          {c.wifi_password ? (
            <View style={s.pw}>
              <Text style={s.pwTxt} selectable>{c.wifi_password}</Text>
              <CopyButton text={c.wifi_password} />
            </View>
          ) : null}
          {c.wifi_dove ? <Text style={[s.onColorSmall, { marginTop: spacing.sm }]}>{c.wifi_dove}</Text> : null}
        </View>
      ) : (
        locked()
      ),
    casa: () => (c.casa ?? []).map((it, i) => textCard(it.t || "", it.p || " ", i)),
    regole: () => (
      <View style={s.rules}>
        {(c.regole ?? []).map((r, i, all) => (
          <View key={i} style={[s.card, s.rule, all.length % 2 === 1 && i === all.length - 1 && s.ruleWide]}>
            <View style={[s.ruleIc, { backgroundColor: tint(color("regole"), 0.14, "#FFFFFF") }]}>
              <Icon name={RULE_ICONS[r.i || "regole"] ?? "clipboard-text-outline"} size={22} color={color("regole")} />
            </View>
            <Text style={s.ruleTxt}>{r.t}</Text>
          </View>
        ))}
      </View>
    ),
    rifiuti: () =>
      hasOfficial ? (
        <>
          <View style={[s.card, { backgroundColor: color("rifiuti"), borderColor: color("rifiuti") }]}>
            <Text style={s.onColorSmall}>{t("manual.tonight")}</Text>
            <Text style={s.onColorBig}>{tonight}</Text>
            {official?.length ? (
              <Text style={[s.onColorSmall, { marginTop: 6 }]}>
                {early ? t("manual.put_out_now") : t("manual.put_out_from", { from: outFrom(pickDate) })}
              </Text>
            ) : null}
          </View>
          {textCard(t("manual.bins_where"), c.rifiuti_dove)}
          {card(<>
            <Text style={s.cardTitle}>{t("manual.next_days")}</Text>
            <Text style={[s.binTxt, { marginBottom: 4 }]}>{t("manual.pickup_note")}</Text>
            {nextDays.map((d, i) => (
              <View key={d} style={[s.day, i === nextDays.length - 1 && { borderBottomWidth: 0 }]}>
                <Text style={[s.dayTxt, i === 0 && { fontWeight: "700", color: color("rifiuti") }]}>{dateLabel(d)}</Text>
                <View style={s.bins}>
                  {(binsOn(d) ?? []).length ? (binsOn(d) ?? []).map(binRow) : <Text style={s.binTxt}>{t("manual.no_collection")}</Text>}
                </View>
              </View>
            ))}
          </>)}
          {card(<>
            <Text style={s.cardTitle}>{t("manual.what_where")}</Text>
            {["Organico", "Pannolini", "Plastica", "Carta", "Vetro", "Indifferenziato"].map((b, i) => (
              <View key={b} style={[{ paddingVertical: 9, gap: 3 }, i > 0 && { borderTopWidth: 1, borderTopColor: colors.divider }]}>
                <View style={s.bin}>
                  <View style={[s.dot, { width: 14, height: 14, borderRadius: 7, backgroundColor: BIN_COLORS[b] }]} />
                  <Text style={[s.dayTxt, { fontWeight: "700", textTransform: "none" }]}>{binName(b)}</Text>
                </View>
                <Text style={s.cardText}>{t(`manual.bins_desc.${b}`)}</Text>
              </View>
            ))}
            <Text style={[s.cardText, { fontWeight: "700", color: colors.onSurface, marginTop: 6 }]}>{t("manual.no_black_bags")}</Text>
          </>)}
          <Text style={s.foot}>{t("manual.official_cal")}</Text>
        </>
      ) : (
      <>
        {hasCal ? (
          <View style={[s.card, { backgroundColor: color("rifiuti"), borderColor: color("rifiuti") }]}>
            <Text style={s.onColorSmall}>{t("manual.tonight")} · {dayName(today)}</Text>
            <Text style={s.onColorBig}>{tonight}</Text>
          </View>
        ) : null}
        {textCard(t("manual.bins_where"), c.rifiuti_dove)}
        {hasCal
          ? card(<>
              <Text style={s.cardTitle}>{t("manual.calendar")}</Text>
              {DAY_ORDER.map((d) => (
                <View key={d} style={[s.day, d === DAY_ORDER[6] && { borderBottomWidth: 0 }]}>
                  <Text style={[s.dayTxt, d === today && { fontWeight: "700", color: color("rifiuti") }]}>{dayName(d)}</Text>
                  <View style={s.bins}>
                    {(cal[String(d)] ?? []).length ? (
                      (cal[String(d)] ?? []).map((b) => (
                        <View key={b} style={s.bin}>
                          <View style={[s.dot, { backgroundColor: BIN_COLORS[b] ?? "#777" }]} />
                          <Text style={s.binTxt}>{binName(b)}</Text>
                        </View>
                      ))
                    ) : (
                      <Text style={s.binTxt}>{t("manual.no_collection")}</Text>
                    )}
                  </View>
                </View>
              ))}
            </>)
          : null}
      </>
      ),
    dintorni: () =>
      (c.dintorni ?? []).map((it, i) =>
        card(<>
          <Text style={s.cardTitle}>{it.t}</Text>
          {it.p ? <Text style={s.cardText}>{it.p}</Text> : null}
          <Pressable
            onPress={() => Linking.openURL("https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(`${it.t} Trappeto`))}
            accessibilityRole="link"
          >
            <Text style={s.link}>{t("manual.open_maps")}</Text>
          </Pressable>
        </>, i),
      ),
    servizi: () => (
      <>
        {netNote()}
        <View style={s.grid2}>
          {tile("places", "bank-outline", t("manual.svc.places"), () => open("/places"), color("servizi"))}
          {tile("beaches", "weather-sunny", t("manual.svc.beaches"), () => open("/beaches"), color("servizi"))}
          {tile("food", "silverware-fork-knife", t("manual.svc.food"), () => open("/food"), color("servizi"))}
          {tile("festivals", "party-popper", t("manual.svc.festivals"), () => open("/festivals"), color("servizi"))}
        </View>
      </>
    ),
    itinerari: () => (
      <>
        {netNote()}
        <View style={s.grid2}>
          {tile("suggested", "star-outline", t("manual.itin.suggested"), () => open("/map"), color("itinerari"))}
          {tile("create", "plus-circle-outline", t("manual.itin.create"), () => open("/places"), color("itinerari"))}
          {tile("pdf", "file-pdf-box", t("manual.itin.pdf"), () => open("/map"), color("itinerari"))}
        </View>
        <Text style={s.foot}>{t("manual.itin_note")}</Text>
      </>
    ),
    faq: () => (
      <>
        {(c.faq ?? []).map((f, i) => <Faq key={i} q={f.q || ""} a={f.a || ""} />)}
        {tile("faq-all", "help-circle-outline", t("manual.faq_all"), () => open("/info"), color("faq"), true)}
        <Text style={s.foot}>{t("manual.net_title")}</Text>
      </>
    ),
    partenza: () => (
      <>
        {c.checkout ? card(<><Text style={s.k}>{t("manual.checkout")}</Text><Text style={s.v}>{c.checkout}</Text></>) : null}
        {c.partenza?.length
          ? card(<>
              <Text style={s.cardTitle}>{t("manual.before_leaving")}</Text>
              {c.partenza.map((x, i) => (
                <View key={i} style={[s.chk, i > 0 && s.chkLine]}>
                  <Icon name="check" size={18} color={color("partenza")} />
                  <Text style={s.chkTxt}>{x}</Text>
                </View>
              ))}
            </>)
          : null}
        {textCard(t("manual.goodbye"), c.saluto)}
      </>
    ),
  };

  const home = () => (
    <>
      <View style={s.hero}>
        <Photo source={heroSrc} style={s.heroImg} contentFit="cover" priority="high" accessibilityLabel="Appartamento Matteo" />
        <View style={s.heroShade}>
          <Text style={s.heroSmall}>{t("manual.welcome")}</Text>
          <Text style={s.heroTitle}>Appartamento Matteo</Text>
          <Text style={s.heroSmall}>Trappeto, Sicilia</Text>
        </View>
      </View>
      <View style={s.body}>
        {c.benvenuto ? card(<Text style={s.cardText}>{c.benvenuto}</Text>) : null}
        <Pressable onPress={() => go("wifi")} style={[s.quick, { backgroundColor: color("wifi") }]} accessibilityRole="button" testID="manual-wifi">
          <View style={s.quickIc}><Icon name="wifi" size={22} color="#fff" /></View>
          <View style={{ flex: 1 }}>
            <Text style={s.quickTitle}>Wi-Fi</Text>
            <Text style={s.quickSmall}>{unlocked ? `${c.wifi_rete || ""}${c.wifi_rete ? " · " : ""}${t("manual.wifi_tap")}` : t("manual.wifi_locked")}</Text>
          </View>
          <Icon name="chevron-right" size={24} color="#fff" />
        </Pressable>
        {hasCal ? (
          <Pressable onPress={() => go("rifiuti")} style={[s.quick, { backgroundColor: color("rifiuti") }]} accessibilityRole="button">
            <View style={s.quickIc}><Icon name="trash-can-outline" size={22} color="#fff" /></View>
            <View style={{ flex: 1 }}>
              <Text style={s.quickSmall}>{t("manual.tonight")}</Text>
              <Text style={s.quickTitle}>{tonight}</Text>
            </View>
            <Icon name="chevron-right" size={24} color="#fff" />
          </Pressable>
        ) : null}
        {times()}
        <View style={s.grid3}>
          {visible.map((k) => tile(k, SECTION_ICONS[k], t(`manual.sec.${k}`), () => go(k), color(k)))}
        </View>
      </View>
    </>
  );

  const cur = sec === "home" || sec === "wifi" || visible.includes(sec) ? sec : "home";
  const curColor = color(cur);

  return (
    <View style={s.screen}>
      <Header title={t("manual.title")} kicker="Appartamento Matteo" showBack />
      <View style={s.tabsWrap}>
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={[s.tabs, layout.content]}>
          <View style={s.tabRow} accessibilityRole="tablist">
          {["home", ...visible].map((k) => {
            const on = k === cur;
            const col = color(k);
            return (
              <Pressable key={k} onPress={() => go(k)} style={s.tab} accessibilityRole="tab" accessibilityState={{ selected: on }} testID={`manual-tab-${k}`}>
                <View style={[s.tabIc, { backgroundColor: on ? col : tint(col, 0.15, "#FFFFFF") }]}>
                  <Icon name={SECTION_ICONS[k]} size={20} color={on ? "#fff" : col} />
                </View>
                <Text style={[s.tabTxt, on && { color: colors.onSurface, fontWeight: "700" }]} numberOfLines={1}>
                  {k === "home" ? t("manual.home") : t(`manual.sec.${k}`)}
                </Text>
              </Pressable>
            );
          })}
          </View>
        </ScrollView>
      </View>
      <ScrollView ref={scroll} style={{ backgroundColor: cur === "home" ? colors.surface : tint(curColor, 0.1) }} contentContainerStyle={{ paddingBottom: spacing.xxl }}>
        <View style={layout.content}>
          {q.data?.offline ? <Text style={s.notice}>{t("manual.offline")}</Text> : null}
          {badCode ? <Text style={[s.notice, { color: colors.error }]}>{t("manual.bad_code")}</Text> : null}
          {startsAt ? <Text style={s.notice}>{t("manual.code_later", { when: fmtRome(startsAt) })}</Text> : null}
          {q.isLoading && !q.data ? (
            <Loading />
          ) : q.isError && !q.data ? (
            <View style={s.body}>
              <Text style={s.cardText}>{t("manual.error")}</Text>
              <Button label={t("manual.retry")} icon="refresh" onPress={() => q.refetch()} />
            </View>
          ) : cur === "home" ? (
            home()
          ) : (
            <>
              <View style={[s.head, { backgroundColor: curColor }]}>
                <View style={s.headIc}><Icon name={SECTION_ICONS[cur]} size={22} color="#fff" /></View>
                <Text style={s.headTitle}>{t(`manual.sec.${cur}`)}</Text>
                <Pressable onPress={() => go("home")} style={s.back} accessibilityRole="button" testID="manual-back">
                  <Icon name="arrow-left" size={16} color="#fff" />
                  <Text style={s.backTxt}>{t("manual.home")}</Text>
                </Pressable>
              </View>
              <View style={s.body}>{sections[cur]?.()}</View>
            </>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

function CopyButton({ text }: { text: string }) {
  const { t } = useTranslation();
  const s = useStyles();
  const [done, setDone] = useState(false);
  return (
    <Pressable
      onPress={async () => {
        try {
          await Clipboard.setStringAsync(text);
          setDone(true);
        } catch {}
      }}
      style={s.copy}
      accessibilityRole="button"
    >
      <Text style={s.copyTxt}>{done ? t("manual.copied") : t("manual.copy")}</Text>
    </Pressable>
  );
}

function Faq({ q, a }: { q: string; a: string }) {
  const s = useStyles();
  const { colors } = useTheme();
  const [open, setOpen] = useState(false);
  return (
    <Pressable onPress={() => setOpen((o) => !o)} style={s.card} accessibilityRole="button" accessibilityState={{ expanded: open }}>
      <View style={{ flexDirection: "row", gap: spacing.sm, alignItems: "center" }}>
        <Icon name={open ? "chevron-down" : "chevron-right"} size={20} color={colors.onSurface} />
        <Text style={[s.cardTitle, { flex: 1, marginBottom: 0 }]}>{q}</Text>
      </View>
      {open ? <Text style={[s.cardText, { marginTop: spacing.sm }]}>{a}</Text> : null}
    </Pressable>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  tabsWrap: { borderBottomWidth: 1, borderBottomColor: c.border, backgroundColor: c.surface },
  tabs: { paddingHorizontal: spacing.sm, paddingVertical: spacing.sm },
  tabRow: { flexDirection: "row", gap: 2 },
  tab: { width: 70, alignItems: "center", gap: 4, paddingVertical: 2 },
  tabIc: { width: 40, height: 40, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  tabTxt: { fontSize: 12, color: c.muted, fontFamily: fonts.body },
  hero: { height: 230, position: "relative", backgroundColor: "#333" },
  heroImg: { width: "100%", height: "100%" },
  heroShade: { position: "absolute", left: 0, right: 0, bottom: 0, padding: spacing.md, paddingTop: 48, backgroundColor: "rgba(30,25,20,0.55)" },
  heroSmall: { color: "#fff", fontSize: 13, fontFamily: fonts.body, opacity: 0.92 },
  heroTitle: { color: "#fff", fontSize: 30, fontFamily: fonts.heading, marginVertical: 2 },
  body: { padding: spacing.md, gap: 10 },
  card: { backgroundColor: c.surfaceSecondary, borderRadius: 16, padding: 14, borderWidth: 1, borderColor: "transparent" },
  cardTitle: { fontSize: 16, fontWeight: "700", color: c.onSurface, fontFamily: fonts.body, marginBottom: 4 },
  cardText: { fontSize: 15, lineHeight: 22, color: c.onSurfaceSecondary, fontFamily: fonts.body },
  link: { color: c.brandText, fontWeight: "700", fontSize: 15, marginTop: 6, textDecorationLine: "underline", fontFamily: fonts.body },
  two: { flexDirection: "row", gap: 10 },
  k: { fontSize: 13, color: c.muted, fontFamily: fonts.body },
  v: { fontSize: 30, fontFamily: fonts.heading, color: c.onSurface },
  quick: { flexDirection: "row", alignItems: "center", gap: 12, borderRadius: 16, padding: 14 },
  quickIc: { width: 42, height: 42, borderRadius: 12, alignItems: "center", justifyContent: "center", backgroundColor: "rgba(255,255,255,0.18)" },
  quickTitle: { color: "#fff", fontSize: 17, fontWeight: "700", fontFamily: fonts.body },
  quickSmall: { color: "#fff", fontSize: 13.5, opacity: 0.92, fontFamily: fonts.body },
  grid3: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  grid2: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  tile: { flexGrow: 1, flexBasis: "30%", minHeight: 92, backgroundColor: c.surfaceSecondary, borderRadius: 16, borderWidth: 1, borderColor: c.border, alignItems: "center", justifyContent: "center", gap: 8, padding: 10 },
  tileWide: { flexBasis: "100%", flexDirection: "row" },
  tileIc: { width: 44, height: 44, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  tileTxt: { fontSize: 14, color: c.onSurface, textAlign: "center", fontFamily: fonts.body, fontWeight: "500" },
  head: { flexDirection: "row", alignItems: "center", gap: 12, padding: spacing.md },
  headIc: { width: 42, height: 42, borderRadius: 12, alignItems: "center", justifyContent: "center", backgroundColor: "rgba(255,255,255,0.18)" },
  headTitle: { flex: 1, color: "#fff", fontSize: 26, fontFamily: fonts.heading },
  back: { flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: "rgba(255,255,255,0.2)", borderRadius: 999, paddingHorizontal: 12, minHeight: 38 },
  backTxt: { color: "#fff", fontWeight: "700", fontSize: 14, fontFamily: fonts.body },
  onColorSmall: { color: "#fff", fontSize: 14, opacity: 0.92, fontFamily: fonts.body },
  onColorBig: { color: "#fff", fontSize: 20, fontWeight: "700", marginTop: 4, fontFamily: fonts.body },
  pw: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8, backgroundColor: "rgba(0,0,0,0.18)", borderRadius: 10, padding: 10, marginTop: 10 },
  pwTxt: { color: "#fff", fontSize: 17, fontWeight: "700", fontFamily: Platform.select({ web: "ui-monospace, Menlo, monospace", default: undefined }), flexShrink: 1 },
  copy: { backgroundColor: "#fff", borderRadius: 999, paddingHorizontal: 14, minHeight: 36, justifyContent: "center" },
  copyTxt: { color: c.brandPrimary, fontWeight: "700", fontSize: 14, fontFamily: fonts.body },
  rules: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  rule: { flexBasis: "45%", flexGrow: 1, alignItems: "center", gap: 8 },
  ruleWide: { flexBasis: "100%" },
  ruleIc: { width: 44, height: 44, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  ruleTxt: { fontSize: 15, color: c.onSurface, textAlign: "center", fontFamily: fonts.body, lineHeight: 21 },
  day: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: 8, paddingVertical: 9, borderBottomWidth: 1, borderBottomColor: c.divider },
  dayTxt: { fontSize: 15, color: c.onSurface, fontFamily: fonts.body, textTransform: "capitalize" },
  bins: { flexDirection: "row", flexWrap: "wrap", gap: 10, justifyContent: "flex-end", flexShrink: 1 },
  bin: { flexDirection: "row", alignItems: "center", gap: 6 },
  dot: { width: 10, height: 10, borderRadius: 5 },
  binTxt: { fontSize: 14, color: c.onSurfaceSecondary, fontFamily: fonts.body },
  chk: { flexDirection: "row", alignItems: "center", gap: 10, paddingVertical: 8 },
  chkLine: { borderTopWidth: 1, borderTopColor: c.divider },
  chkTxt: { flex: 1, fontSize: 15, color: c.onSurface, fontFamily: fonts.body },
  foot: { textAlign: "center", color: c.muted, fontSize: 13, fontFamily: fonts.body, paddingHorizontal: spacing.md },
  notice: { margin: spacing.md, marginBottom: 0, padding: 10, borderRadius: radius.md, backgroundColor: c.surfaceTertiary, color: c.onSurfaceSecondary, fontSize: 14, fontFamily: fonts.body },
}));
