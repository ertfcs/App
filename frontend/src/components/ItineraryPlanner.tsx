import React, { useEffect, useMemo, useState } from "react";
import {
  View,
  Text,
  Pressable,
  Modal,
  Switch,
  ScrollView,
  Linking,
} from "react-native";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";

import { Field, Button, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { LockedSection } from "@/src/components/LockedSection";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { api } from "@/src/lib/api";
import { storage } from "@/src/utils/storage";
import { Poi } from "@/src/lib/queries";
import { useItinerary } from "@/src/lib/itinerary";
import { downloadItineraryPdf } from "@/src/lib/pdf";
import {
  At,
  Leg,
  Mode,
  Place,
  Routes,
  Slot,
  SLOTS,
  dayStats,
  fmtDistance,
  fmtMinutes,
  makeTravel,
  smartPlan,
  visitOrder,
} from "@/src/lib/planner";

// Google Maps finds the apartment by its address (listed there as "Appartamento Matteo")
const HOME_ADDRESS = "Via Gioacchino Rossini 40, 90040 Trappeto PA";

const SLOT_ICON: Record<
  Slot,
  "weather-sunny" | "weather-partly-cloudy" | "weather-night"
> = {
  m: "weather-sunny",
  p: "weather-partly-cloudy",
  s: "weather-night",
};

/** Road times between the chosen places (server table), kept on the phone for use without internet. */
function useRoutes(ids: string[]) {
  const key = [...ids].sort().join(",");
  return useQuery<Routes | null>({
    queryKey: ["routes", key],
    enabled: ids.length > 0,
    staleTime: 6 * 3600 * 1000,
    queryFn: async () => {
      const cacheKey = "routes_cache";
      try {
        const r = await api.get("/routes", { params: { ids: key } });
        storage.setItem(cacheKey, r.data as any);
        return r.data;
      } catch {
        return (
          ((await storage.getItem<any>(cacheKey, null)) as Routes | null) ??
          null
        );
      }
    },
  });
}

export function ItineraryPlanner({
  pois,
  unlocked,
  code,
  onDetail,
  onDirections,
}: {
  pois: Poi[];
  unlocked: boolean;
  code: string;
  onDetail: (p: Poi) => void;
  onDirections: (p: Poi) => void;
}) {
  const { t, i18n } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const it = useItinerary();
  const [picking, setPicking] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [downloading, setDownloading] = useState(false);
  // From 3 days on, the days are shown one at a time (0 = all), so the page does not grow without end.
  const [tab, setTab] = useState(0);
  const tabs = it.days >= 3;
  const shownTab = tabs && tab <= it.days ? tab : 0;
  // when a stop moves to another day while one day is shown, follow it
  const follow = (d: number) => {
    if (shownTab) setTab(d);
  };

  const byId = useMemo(
    () => Object.fromEntries(pois.map((p) => [p.id, p])),
    [pois],
  );
  const ids = useMemo(() => it.ids.filter((id) => byId[id]), [it.ids, byId]);
  const places = byId as unknown as Record<string, Place>;
  const routes = useRoutes(ids);
  const travel = useMemo(
    () => makeTravel(routes.data, places),
    [routes.data, places],
  );
  const plan = it.plan;
  const at = (id: string): At | undefined => {
    const a = plan[id];
    return a && a.d <= it.days ? a : undefined;
  };
  const inSlot = (d: number, sl: Slot) =>
    ids.filter((id) => at(id)?.d === d && at(id)?.s === sl);
  const dayIds = (d: number) => SLOTS.flatMap((sl) => inSlot(d, sl));
  const todo = ids.filter((id) => !at(id));

  // Google Maps link for a stop placed in a day. A stretch by car opens just A → B (with live traffic).
  // Stops reached on foot one after the other form a walk: each of them opens the same whole walk, from
  // the stop where it starts to the last one. Google takes at most 9 waypoints, so a longer walk is split
  // into pieces and the piece holding the stop is opened.
  const where = (x: string) => {
    if (x === "home") return HOME_ADDRESS;
    // by name, so Google Maps finds the real place (entrance, name, opening hours) rather than a bare pin
    const q = byId[x]?.maps_query?.trim();
    return (
      q ||
      [byId[x]?.name, byId[x]?.town].filter(Boolean).join(", ") ||
      travel.pos(x).join(",")
    );
  };
  const routeLink = (id: string): string | undefined => {
    const a = at(id);
    if (!a) return undefined;
    const day = ["home", ...dayIds(a.d)];
    const k = day.indexOf(id);
    const foot = (i: number) =>
      travel.leg(day[i - 1], day[i], it.mode).kind === "foot";
    let pts = [day[k - 1], id];
    let walk = foot(k);
    if (walk) {
      let s = k - 1;
      while (s > 0 && foot(s)) s--;
      let e = k;
      while (e + 1 < day.length && foot(e + 1)) e++;
      const all = day.slice(s, e + 1);
      // pieces of up to 11 points (origin + 9 waypoints + destination) that share their end points
      let from = 0;
      while (all.indexOf(id) > from + 10) from += 10;
      pts = all.slice(from, from + 11);
    }
    const enc = (x: string) => encodeURIComponent(where(x));
    const mid = pts.slice(1, -1);
    return (
      `https://www.google.com/maps/dir/?api=1&origin=${enc(pts[0])}&destination=${enc(pts[pts.length - 1])}` +
      (mid.length ? `&waypoints=${mid.map(enc).join("%7C")}` : "") +
      `&travelmode=${walk ? "walking" : "driving"}`
    );
  };
  const directions = (id: string) => {
    const url = routeLink(id);
    if (!url) return onDirections(byId[id]);
    Linking.openURL(url).catch(() => {});
    if (unlocked && code)
      api.post("/guest/event", { code, kind: "dir" }).catch(() => {});
  };

  // With the smart itinerary on, new places, a different number of days or a change of transport are
  // arranged again straight away.
  const compute = () => smartPlan(ids, it.days, places, travel, it.mode);
  useEffect(() => {
    if (it.smart && ids.length && todo.length) it.apply(compute());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [it.smart, todo.length, ids.length]);
  const recompute = () => {
    if (it.smart && ids.length)
      setTimeout(
        () => it.apply(smartPlan(ids, it.days, places, travel, it.mode)),
        0,
      );
  };
  useEffect(recompute, [it.days, it.mode, routes.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const legText = (l: Leg) => {
    const how = l.kind === "foot" ? t("plan.on_foot") : t("plan.by_car");
    return `${how} · ${t("plan.about")} ${fmtMinutes(l.kind === "car" ? Math.max(60, l.sec - 600) : l.sec)} · ${fmtDistance(l.m, i18n.language)}`;
  };

  const download = async () => {
    if (!ids.length) return toast.show(t("guest.select_one"), "error");
    setDownloading(true);
    try {
      const order = visitOrder(
        ids,
        Object.fromEntries(ids.map((id) => [id, at(id)])),
        it.days,
      );
      const stops = order.map((id) => {
        const a = at(id);
        let move: string | undefined;
        if (a) {
          const day = dayIds(a.d);
          const k = day.indexOf(id);
          move = legText(travel.leg(k ? day[k - 1] : "home", id, it.mode));
          if (!k) move = `${t("plan.from_home")}: ${move}`;
        }
        return { poi_id: id, day: a?.d, slot: a?.s, move, url: routeLink(id) };
      });
      await downloadItineraryPdf({
        code,
        poiIds: order,
        travelerName: name.trim(),
        plan: stops,
        days: it.days,
      });
      toast.show(t("guest.itinerary_ready"), "success");
    } catch (e: any) {
      toast.show(e?.message || t("map_page.pdf_error"), "error");
    } finally {
      setDownloading(false);
    }
  };

  // Placed stops can always move on to the next/previous time of day, except at the very start of the
  // first day and the very end of the last one.
  const canMove = (id: string, list: string[], k: number, dir: -1 | 1) => {
    if (list[k + dir]) return true;
    const a = at(id);
    if (!a) return false;
    return dir === -1
      ? !(a.d === 1 && a.s === "m")
      : !(a.d === it.days && a.s === "s");
  };

  const stopRow = (
    id: string,
    list: string[] | null,
    k: number,
    leg?: Leg,
    fromHome = false,
  ) => {
    const p = byId[id];
    return (
      <View key={id} style={{ gap: 4 }}>
        {leg ? (
          <View style={s.leg}>
            <Icon
              name={leg.kind === "foot" ? "walk" : "car"}
              size={14}
              color={colors.muted}
            />
            <Text
              style={s.legTxt}
              testID={`leg-${id}`}
            >
              {fromHome ? `${t("plan.from_home")}: ` : ""}
              {legText(leg)}
            </Text>
          </View>
        ) : null}
        <View style={s.stop} testID={`stop-${id}`}>
          <Pressable
            style={s.nameBox}
            onPress={() => onDetail(p)}
            accessibilityRole="button"
          >
            <Text style={s.stopName} numberOfLines={2}>
              {p.name}
            </Text>
          </Pressable>
          <View style={s.tools}>
            {list ? (
              <>
                <Pressable
                  testID={`up-${id}`}
                  onPress={() => {
                    const a = at(id);
                    if (a && !list[k - 1] && a.s === "m") follow(a.d - 1);
                    it.move(id, -1);
                  }}
                  disabled={!canMove(id, list, k, -1)}
                  hitSlop={4}
                  style={s.ib}
                  accessibilityLabel={t("plan.move_up")}
                >
                  <Icon
                    name="arrow-up"
                    size={19}
                    color={
                      canMove(id, list, k, -1)
                        ? colors.onSurfaceSecondary
                        : colors.border
                    }
                  />
                </Pressable>
                <Pressable
                  testID={`down-${id}`}
                  onPress={() => {
                    const a = at(id);
                    if (a && !list[k + 1] && a.s === "s") follow(a.d + 1);
                    it.move(id, 1);
                  }}
                  disabled={!canMove(id, list, k, 1)}
                  hitSlop={4}
                  style={s.ib}
                  accessibilityLabel={t("plan.move_down")}
                >
                  <Icon
                    name="arrow-down"
                    size={19}
                    color={
                      canMove(id, list, k, 1)
                        ? colors.onSurfaceSecondary
                        : colors.border
                    }
                  />
                </Pressable>
              </>
            ) : null}
            <Pressable
              testID={`when-${id}`}
              onPress={() => setPicking(id)}
              style={[s.when, !at(id) && s.whenTodo]}
              accessibilityRole="button"
            >
              <Text
                style={[s.whenTxt, !at(id) && { color: colors.onBrandPrimary }]}
              >
                {at(id) ? t("plan.move") : t("plan.choose_when")}
              </Text>
            </Pressable>
            <Pressable
              testID={`dir-${id}`}
              onPress={() => directions(id)}
              hitSlop={4}
              style={s.ib}
              accessibilityLabel={t("map_page.directions")}
            >
              <Icon name="directions" size={19} color={colors.olive} />
            </Pressable>
            <Pressable
              testID={`rm-${id}`}
              onPress={() => it.remove(id)}
              hitSlop={4}
              style={s.ib}
              accessibilityLabel={t("map_page.remove")}
            >
              <Icon name="close" size={19} color={colors.muted} />
            </Pressable>
          </View>
        </View>
      </View>
    );
  };

  // Empty itinerary: three short steps in place of the planner; they go away with the first stop.
  if (!ids.length)
    return (
      <View style={s.steps} testID="itin-steps">
        {(["plus-circle-outline", "calendar-month-outline", "file-pdf-box"] as const).map((ic, i) => (
          <View key={ic} style={s.stepRow}>
            <View style={s.stepIcon}>
              <Icon name={ic} size={20} color={colors.brandText} />
            </View>
            <Text style={s.howTxt}>{t(`itin.step_${i + 1}`)}</Text>
          </View>
        ))}
      </View>
    );

  const pickAt = picking ? at(picking) : undefined;
  return (
    <View style={{ gap: spacing.sm }}>
      <View style={s.row}>
        <Text style={s.label}>{t("plan.days_q")}</Text>
        <View style={s.stepper}>
          <Pressable
            testID="days-minus"
            onPress={() => it.setDays(it.days - 1)}
            style={s.stepBtn}
            accessibilityLabel="-1"
          >
            <Text style={s.stepTxt}>−</Text>
          </Pressable>
          <Text style={s.stepVal} testID="days-value">
            {t("plan.days_count", { count: it.days })}
          </Text>
          <Pressable
            testID="days-plus"
            onPress={() => it.setDays(it.days + 1)}
            style={s.stepBtn}
            accessibilityLabel="+1"
          >
            <Text style={s.stepTxt}>+</Text>
          </Pressable>
        </View>
      </View>
      <View style={s.row}>
        <Text style={s.label}>{t("plan.how")}</Text>
        <View style={s.seg}>
          {(["foot", "car"] as Mode[]).map((m) => (
            <Pressable
              key={m}
              testID={`mode-${m}`}
              onPress={() => it.setMode(m)}
              style={[s.segBtn, it.mode === m && s.segOn]}
              accessibilityRole="button"
              accessibilityState={{ selected: it.mode === m }}
            >
              <Icon
                name={m === "foot" ? "walk" : "car"}
                size={16}
                color={
                  it.mode === m
                    ? colors.onBrandPrimary
                    : colors.onSurfaceSecondary
                }
              />
              <Text
                style={[
                  s.segTxt,
                  it.mode === m && { color: colors.onBrandPrimary },
                ]}
              >
                {m === "foot" ? t("plan.foot") : t("plan.car")}
              </Text>
            </Pressable>
          ))}
        </View>
      </View>

      <View style={s.smart}>
        <View style={{ flex: 1, gap: 2 }}>
          <Text style={s.smartTitle}>{t("plan.smart")}</Text>
          <Text style={s.hint}>{t("plan.smart_hint")}</Text>
          {it.smart ? (
            <Text style={[s.hint, { color: colors.olive }]}>
              {t("plan.smart_done")}
            </Text>
          ) : null}
        </View>
        <Switch
          testID="smart-switch"
          accessibilityLabel={t("plan.smart")}
          value={it.smart}
          onValueChange={(on) => it.setSmart(on, on ? compute() : undefined)}
          trackColor={{ true: colors.olive, false: colors.border }}
        />
      </View>

      {tabs ? (
        <View style={s.tabs} accessibilityRole="tablist">
          {Array.from({ length: it.days + 1 }, (_, d) => d).map((d) => {
            const on = shownTab === d;
            const n = d ? dayIds(d).length : 0;
            return (
              <Pressable
                key={d}
                testID={`tab-${d}`}
                onPress={() => setTab(d)}
                style={[s.tab, on && s.tabOn]}
                accessibilityRole="tab"
                accessibilityState={{ selected: on }}
              >
                <Text style={[s.tabTxt, on && s.tabTxtOn]}>
                  {d
                    ? `${t("plan.day_short", { n: d })} · ${n}`
                    : t("plan.all_days")}
                </Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}

      {Array.from({ length: it.days }, (_, i) => i + 1)
        .filter((d) => !shownTab || d === shownTab)
        .map((d) => {
          const list = dayIds(d);
          const st = dayStats(list, places, travel, it.mode);
          return (
            <View key={d} style={s.day} testID={`day-${d}`}>
              <View style={s.dayHead}>
                <Text style={s.dayTitle}>{t("plan.day", { n: d })}</Text>
                {list.length ? (
                  <Text style={s.dayMeta}>
                    {t("plan.about")} {st.km} km · {Math.round(st.hours)} h
                  </Text>
                ) : null}
              </View>
              {st.hours > 9 ? (
                <Text style={s.warn}>{t("plan.full_day")}</Text>
              ) : null}
              {st.legs.some((l) => l?.tooFar) ? (
                <Text style={s.warn}>{t("plan.too_far_day")}</Text>
              ) : null}
              {SLOTS.map((sl) => {
                const L = inSlot(d, sl);
                return (
                  <View
                    key={sl}
                    style={[s.slot, { backgroundColor: slotBg(sl, colors) }]}
                  >
                    <View style={s.slotHead}>
                      <Icon
                        name={SLOT_ICON[sl]}
                        size={15}
                        color={slotInk(sl, colors)}
                      />
                      <Text
                        style={[s.slotTitle, { color: slotInk(sl, colors) }]}
                      >
                        {t(`plan.slot_${sl}`)}
                      </Text>
                    </View>
                    {L.length ? (
                      L.map((id, k) =>
                        stopRow(
                          id,
                          L,
                          k,
                          st.legs[list.indexOf(id)],
                          list.indexOf(id) === 0,
                        ),
                      )
                    ) : (
                      <Text style={s.empty}>{t("plan.no_stops")}</Text>
                    )}
                  </View>
                );
              })}
            </View>
          );
        })}

      <View style={s.todo} testID="todo">
        <Text style={s.todoTitle}>
          {t("plan.todo")} · {todo.length}
        </Text>
        {todo.length ? (
          todo.map((id, k) => stopRow(id, todo, k))
        ) : (
          <Text style={s.empty}>{t("plan.todo_empty")}</Text>
        )}
        <Text style={s.hint}>{t("plan.todo_hint")}</Text>
      </View>

      <Text style={s.hint}>{t("plan.estimate_note")}</Text>

      {unlocked ? (
        <>
          <Field
            value={name}
            onChangeText={setName}
            placeholder={t("map_page.traveler_name_ph")}
            icon="account-outline"
            testID="traveler-name"
          />
          <Button
            testID="download-pdf"
            label={t("map_page.download_pdf")}
            icon="file-pdf-box"
            onPress={download}
            loading={downloading}
          />
        </>
      ) : (
        <LockedSection
          compact
          title={t("itin.pdf_locked_title")}
          text={t("itin.pdf_locked_text")}
        />
      )}

      <Modal
        visible={!!picking}
        transparent
        animationType="slide"
        onRequestClose={() => setPicking(null)}
      >
        <Pressable style={s.backdrop} onPress={() => setPicking(null)}>
          <Pressable style={s.sheet} onPress={(e) => e.stopPropagation()}>
            <ScrollView>
              <Text style={s.sheetTitle}>
                {picking ? byId[picking]?.name : ""}
              </Text>
              <Text style={[s.hint, { marginBottom: spacing.sm }]}>
                {t("plan.pick_hint")}
              </Text>
              <View style={s.gridRow}>
                <View style={s.gridLabel} />
                {SLOTS.map((sl) => (
                  <Text key={sl} style={s.gridHead}>
                    {t(`plan.slot_${sl}`)}
                  </Text>
                ))}
              </View>
              {Array.from({ length: it.days }, (_, i) => i + 1).map((d) => (
                <View key={d} style={s.gridRow}>
                  <Text style={s.gridLabel}>{t("plan.day", { n: d })}</Text>
                  {SLOTS.map((sl) => {
                    const on = pickAt?.d === d && pickAt?.s === sl;
                    return (
                      <Pressable
                        key={sl}
                        testID={`pick-${d}-${sl}`}
                        style={[s.gridBtn, on && s.gridOn]}
                        accessibilityLabel={`${t("plan.day", { n: d })}, ${t(`plan.slot_${sl}`)}`}
                        onPress={() => {
                          if (picking) {
                            it.place(picking, { d, s: sl });
                            follow(d);
                          }
                          setPicking(null);
                        }}
                      >
                        <Text
                          style={[
                            s.gridBtnTxt,
                            on && { color: colors.onBrandPrimary },
                          ]}
                        >
                          {on ? "✓" : "+"}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              ))}
              <View style={{ marginTop: spacing.sm }}>
                <Button
                  label={pickAt ? t("plan.back_todo") : t("plan.cancel")}
                  variant="outline"
                  onPress={() => {
                    if (picking && pickAt) it.place(picking, null);
                    setPicking(null);
                  }}
                />
              </View>
            </ScrollView>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

const EVENING = "#5A58A6"; // the theme has no blue: a dusk violet for the evening
const slotBg = (sl: Slot, c: any) =>
  sl === "m"
    ? c.warning + "1a"
    : sl === "p"
      ? c.brandPrimary + "1a"
      : EVENING + "1f";
const slotInk = (sl: Slot, c: any) =>
  sl === "m" ? c.warning : sl === "p" ? c.brandText : EVENING;

const useStyles = makeStyles((c) => ({
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    flexWrap: "wrap",
  },
  label: {
    color: c.onSurface,
    fontSize: 15,
    fontFamily: fonts.body,
    fontWeight: "600",
  },
  hint: {
    color: c.muted,
    fontSize: 13,
    fontFamily: fonts.body,
    lineHeight: 19,
  },
  stepper: {
    flexDirection: "row",
    alignItems: "center",
    borderWidth: 1.5,
    borderColor: c.border,
    borderRadius: radius.pill,
  },
  stepBtn: {
    width: 44,
    height: 40,
    alignItems: "center",
    justifyContent: "center",
  },
  stepTxt: {
    color: c.brandText,
    fontSize: 20,
    fontWeight: "700",
    fontFamily: fonts.body,
  },
  stepVal: {
    minWidth: 76,
    textAlign: "center",
    color: c.onSurface,
    fontWeight: "700",
    fontSize: 15,
    fontFamily: fonts.body,
  },
  seg: {
    flexDirection: "row",
    borderWidth: 1.5,
    borderColor: c.border,
    borderRadius: radius.pill,
    overflow: "hidden",
  },
  segBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 14,
    height: 40,
  },
  segOn: { backgroundColor: c.brandPrimary },
  tabs: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  steps: { gap: 10, paddingVertical: 4 },
  stepRow: { flexDirection: "row", alignItems: "center", gap: 12 },
  stepIcon: {
    width: 38,
    height: 38,
    borderRadius: 19,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: c.brandPrimary + "18",
  },
  howTxt: {
    flex: 1,
    color: c.onSurfaceSecondary,
    fontSize: 14,
    lineHeight: 20,
    fontFamily: fonts.body,
  },
  tab: {
    paddingHorizontal: 12,
    minHeight: 36,
    justifyContent: "center",
    borderRadius: radius.pill,
    borderWidth: 1.5,
    borderColor: c.border,
  },
  tabOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  tabTxt: {
    color: c.onSurfaceSecondary,
    fontSize: 14,
    fontWeight: "600",
    fontFamily: fonts.body,
  },
  tabTxtOn: { color: c.onBrandPrimary },
  segTxt: {
    color: c.onSurfaceSecondary,
    fontSize: 14,
    fontWeight: "600",
    fontFamily: fonts.body,
  },
  smart: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    padding: spacing.sm,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: c.olive + "55",
    backgroundColor: c.olive + "14",
  },
  smartTitle: { color: c.onSurface, fontSize: 16, fontFamily: fonts.heading },
  day: {
    borderTopWidth: 1,
    borderTopColor: c.divider,
    paddingTop: spacing.sm,
    gap: 6,
  },
  dayHead: {
    flexDirection: "row",
    alignItems: "baseline",
    gap: spacing.sm,
    flexWrap: "wrap",
  },
  dayTitle: { color: c.onSurface, fontSize: 19, fontFamily: fonts.heading },
  dayMeta: { color: c.muted, fontSize: 13, fontFamily: fonts.body },
  warn: { color: c.error, fontSize: 13, fontFamily: fonts.body },
  slot: { borderRadius: radius.md, padding: spacing.sm, gap: 6 },
  slotHead: { flexDirection: "row", alignItems: "center", gap: 6 },
  slotTitle: { fontSize: 13, fontWeight: "700", fontFamily: fonts.body },
  empty: { color: c.muted, fontSize: 13, fontFamily: fonts.body },
  leg: { flexDirection: "row", alignItems: "center", gap: 6, paddingLeft: 4 },
  legTxt: {
    color: c.muted,
    fontSize: 12.5,
    fontFamily: fonts.body,
    flexShrink: 1,
  },
  // the buttons go under the name when the name would be squeezed (long names, "Choose when")
  nameBox: { flexGrow: 1, flexShrink: 1, flexBasis: 130, paddingVertical: 4 },
  tools: {
    flexDirection: "row",
    alignItems: "center",
    gap: 2,
    marginLeft: "auto",
  },
  stop: {
    flexDirection: "row",
    flexWrap: "wrap",
    alignItems: "center",
    gap: 2,
    backgroundColor: c.surfaceSecondary,
    borderWidth: 1,
    borderColor: c.border,
    borderRadius: radius.md,
    paddingLeft: spacing.sm,
    paddingVertical: 4,
    paddingRight: 2,
  },
  stopName: {
    color: c.onSurface,
    fontSize: 14.5,
    fontFamily: fonts.body,
    lineHeight: 19,
  },
  ib: { width: 34, height: 38, alignItems: "center", justifyContent: "center" },
  when: {
    borderWidth: 1.5,
    borderColor: c.brandPrimary,
    borderRadius: radius.pill,
    paddingHorizontal: 9,
    paddingVertical: 5,
    marginHorizontal: 2,
  },
  whenTodo: { backgroundColor: c.brandPrimary },
  whenTxt: {
    color: c.brandText,
    fontSize: 12.5,
    fontWeight: "600",
    fontFamily: fonts.body,
  },
  todo: {
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: c.brandPrimary + "77",
    borderRadius: radius.md,
    padding: spacing.sm,
    gap: 6,
    marginTop: 4,
  },
  todoTitle: {
    color: c.brandText,
    fontSize: 13,
    fontWeight: "700",
    fontFamily: fonts.body,
  },
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(44,42,40,0.45)",
    justifyContent: "flex-end",
  },
  sheet: {
    backgroundColor: c.surfaceSecondary,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    padding: spacing.lg,
    maxHeight: "80%",
    width: "100%",
    maxWidth: 560,
    alignSelf: "center",
  },
  sheetTitle: {
    color: c.onSurface,
    fontSize: 19,
    fontFamily: fonts.heading,
    marginBottom: 4,
  },
  gridRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    marginBottom: 6,
  },
  gridLabel: {
    width: 76,
    color: c.onSurface,
    fontSize: 13,
    fontWeight: "700",
    fontFamily: fonts.body,
  },
  gridHead: {
    flex: 1,
    textAlign: "center",
    color: c.muted,
    fontSize: 12.5,
    fontWeight: "700",
    fontFamily: fonts.body,
  },
  gridBtn: {
    flex: 1,
    height: 42,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: c.border,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: c.surface,
  },
  gridOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  gridBtnTxt: {
    color: c.onSurface,
    fontSize: 15,
    fontWeight: "700",
    fontFamily: fonts.body,
  },
}));
