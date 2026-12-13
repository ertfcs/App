import React, { createContext, useContext, useEffect, useState, useCallback, useRef, useMemo } from "react";
import { storage } from "@/src/utils/storage";
import type { At, Mode } from "./planner";
import { api } from "./api";
import { useGuestAccess } from "./guestAccess";

const KEY = "my_itinerary"; // the chosen places, in order (kept as before)
const PLAN_KEY = "my_itinerary_plan"; // days, time of day of each place, walking or car, smart on/off
// The guest's other itineraries. The open one always lives in KEY / PLAN_KEY, as before.
const LIST_KEY = "my_itineraries";
export const MAX_ITINERARIES = 10;

export type Plan = Record<string, At | undefined>;
type Saved = { days: number; mode: Mode; smart: boolean; plan: Plan; before?: { ids: string[]; plan: Plan } | null };

type Stored = { id: string; name: string; ids?: string[]; saved?: Saved };
type ListState = { active: string; items: Stored[] };
export type ItinSummary = { id: string; name: string; count: number };

type ItinCtx = {
  /** All the guest's itineraries (the open one included) and the open one. */
  itineraries: ItinSummary[];
  activeId: string;
  select: (id: string) => void;
  /** New empty itinerary, opened at once; false when there are already MAX_ITINERARIES. */
  create: (name: string) => boolean;
  /** Copy of an itinerary, opened at once. */
  duplicate: (id: string, name: string) => boolean;
  rename: (id: string, name: string) => void;
  /** Deletes an itinerary; the last one left is emptied instead. */
  removeItinerary: (id: string) => void;
  ids: string[];
  toggle: (id: string) => void;
  remove: (id: string) => void;
  clear: () => void;
  has: (id: string) => boolean;
  plan: Plan;
  days: number;
  mode: Mode;
  smart: boolean;
  setDays: (n: number) => void;
  setMode: (m: Mode) => void;
  /** Places a stop on a day and time of day (null: back to "to be placed"); it goes last there. */
  place: (id: string, at: At | null) => void;
  /** Moves a stop up or down among the stops of the same day and time of day. */
  move: (id: string, dir: -1 | 1) => void;
  /** Smart itinerary on: applies the computed order (the previous one is kept); off: back to the previous one. */
  setSmart: (on: boolean, computed?: { order: string[]; plan: Plan }) => void;
  /** Replaces order and plan (used when the smart itinerary recomputes). */
  apply: (computed: { order: string[]; plan: Plan }) => void;
};
const noop = () => {};
const Ctx = createContext<ItinCtx>({
  itineraries: [], activeId: "1", select: noop, create: () => false, duplicate: () => false, rename: noop, removeItinerary: noop,
  ids: [], toggle: noop, remove: noop, clear: noop, has: () => false, plan: {}, days: 1, mode: "car", smart: false,
  setDays: noop, setMode: noop, place: noop, move: noop, setSmart: noop, apply: noop,
});

export function ItineraryProvider({ children }: { children: React.ReactNode }) {
  const [ids, setIds] = useState<string[]>([]);
  const [saved, setSaved] = useState<Saved>({ days: 1, mode: "car", smart: false, plan: {}, before: null });
  const [list, setList] = useState<ListState>({ active: "1", items: [{ id: "1", name: "" }] });
  const loaded = useRef(false);
  const [isLoaded, setIsLoaded] = useState(false);

  useEffect(() => {
    (async () => {
      const ids0 = (await storage.getItem<any>(KEY, [])) as string[] | null;
      const p = (await storage.getItem<any>(PLAN_KEY, null)) as Partial<Saved> | null;
      const l = (await storage.getItem<any>(LIST_KEY, null)) as ListState | null;
      setIds(Array.isArray(ids0) ? ids0 : []);
      if (p && typeof p === "object") setSaved((d) => ({ ...d, ...p }));
      if (l && Array.isArray(l.items) && l.items.some((x) => x.id === l.active)) setList(l);
      loaded.current = true;
      setIsLoaded(true);
    })();
  }, []);
  useEffect(() => {
    if (loaded.current) storage.setItem(LIST_KEY, list as any);
  }, [list]);

  useEffect(() => {
    if (loaded.current) storage.setItem(KEY, ids as any);
  }, [ids]);
  useEffect(() => {
    if (loaded.current) storage.setItem(PLAN_KEY, saved as any);
  }, [saved]);

  const toggle = useCallback((id: string) => {
    setIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }, []);
  const remove = useCallback((id: string) => setIds((prev) => prev.filter((x) => x !== id)), []);
  const clear = useCallback(() => {
    setIds([]);
    setSaved((s) => ({ ...s, plan: {}, smart: false, before: null }));
  }, []);
  const has = useCallback((id: string) => ids.includes(id), [ids]);

  const setDays = useCallback((n: number) => setSaved((s) => ({ ...s, days: Math.max(1, Math.min(7, n)) })), []);
  const setMode = useCallback((m: Mode) => setSaved((s) => ({ ...s, mode: m })), []);
  const place = useCallback((id: string, at: At | null) => {
    setSaved((s) => ({ ...s, plan: { ...s.plan, [id]: at ?? undefined } }));
    setIds((prev) => [...prev.filter((x) => x !== id), id]); // last in its new day and time of day
  }, []);
  // Arrows: swap with the stop before/after in the same time of day. The last stop of a time of day goes
  // down to be the first of the next one (morning → afternoon → evening → next morning), and back up the
  // same way.
  const move = useCallback(
    (id: string, dir: -1 | 1) => {
      const plan = saved.plan;
      const at = plan[id] && plan[id]!.d <= saved.days ? plan[id] : undefined;
      const group = (prev: string[], d?: number, sl?: string) =>
        prev.filter((x) => {
          const a = plan[x] && plan[x]!.d <= saved.days ? plan[x] : undefined;
          return d === undefined ? !a : a?.d === d && a?.s === sl;
        });
      const same = group(ids, at?.d, at?.s);
      if (same[same.indexOf(id) + dir] || !at) {
        setIds((prev) => {
          const g = group(prev, at?.d, at?.s);
          const other = g[g.indexOf(id) + dir];
          if (!other) return prev;
          const next = prev.slice();
          const a = next.indexOf(id), b = next.indexOf(other);
          [next[a], next[b]] = [next[b], next[a]];
          return next;
        });
        return;
      }
      const SL = ["m", "p", "s"] as const;
      let i = SL.indexOf(at.s as (typeof SL)[number]) + dir;
      let d = at.d;
      if (i < 0) { d--; i = 2; } else if (i > 2) { d++; i = 0; }
      if (d < 1 || d > saved.days) return;
      const to = { d, s: SL[i] } as At;
      setSaved((s) => ({ ...s, plan: { ...s.plan, [id]: to } }));
      setIds((prev) => {
        const g = group(prev, to.d, to.s);
        const rest = prev.filter((x) => x !== id);
        if (!g.length) return [...rest, id];
        // first of the next time of day, or last of the one before
        const k = dir === 1 ? rest.indexOf(g[0]) : rest.indexOf(g[g.length - 1]) + 1;
        return [...rest.slice(0, k), id, ...rest.slice(k)];
      });
    },
    [saved.plan, saved.days, ids],
  );
  const apply = useCallback((c: { order: string[]; plan: Plan }) => {
    setIds((prev) => [...c.order.filter((x) => prev.includes(x)), ...prev.filter((x) => !c.order.includes(x))]);
    setSaved((s) => ({ ...s, plan: c.plan }));
  }, []);
  const setSmart = useCallback(
    (on: boolean, c?: { order: string[]; plan: Plan }) => {
      if (on && c) {
        setSaved((s) => ({ ...s, smart: true, before: { ids, plan: s.plan }, plan: c.plan }));
        setIds((prev) => [...c.order.filter((x) => prev.includes(x)), ...prev.filter((x) => !c.order.includes(x))]);
      } else {
        const before = saved.before;
        setSaved((s) => ({ ...s, smart: false, before: null, plan: before ? before.plan : s.plan }));
        if (before) setIds((prev) => [...before.ids.filter((x) => prev.includes(x)), ...prev.filter((x) => !before.ids.includes(x))]);
      }
    },
    [ids, saved.before],
  );

  const fresh = useMemo<Saved>(() => ({ days: 1, mode: saved.mode, smart: false, plan: {}, before: null }), [saved.mode]);
  // stores the open itinerary in the list and opens `next` (or a new one made from `data`)
  const open = useCallback(
    (items: Stored[], next: Stored) => {
      const kept = items.map((x) => (x.id === list.active ? { ...x, ids, saved } : x));
      const target = kept.find((x) => x.id === next.id) ?? next;
      setIds(target.ids ?? []);
      setSaved(target.saved ?? fresh);
      setList({ active: next.id, items: (kept.some((x) => x.id === next.id) ? kept : [...kept, next]).map((x) => (x.id === next.id ? { id: x.id, name: x.name } : x)) });
    },
    [list.active, ids, saved, fresh],
  );
  const newId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const select = useCallback((id: string) => {
    if (id !== list.active) open(list.items, list.items.find((x) => x.id === id) ?? { id, name: "" });
  }, [list, open]);
  const create = useCallback((name: string) => {
    if (list.items.length >= MAX_ITINERARIES) return false;
    open(list.items, { id: newId(), name: name.trim(), ids: [], saved: fresh });
    return true;
  }, [list, open, fresh]);
  const duplicate = useCallback((id: string, name: string) => {
    if (list.items.length >= MAX_ITINERARIES) return false;
    const src = id === list.active ? { ids, saved } : list.items.find((x) => x.id === id);
    open(list.items, { id: newId(), name: name.trim(), ids: [...(src?.ids ?? [])], saved: JSON.parse(JSON.stringify(src?.saved ?? fresh)) });
    return true;
  }, [list, open, ids, saved, fresh]);
  const rename = useCallback((id: string, name: string) => {
    setList((l) => ({ ...l, items: l.items.map((x) => (x.id === id ? { ...x, name: name.trim() } : x)) }));
  }, []);
  const removeItinerary = useCallback((id: string) => {
    if (list.items.length <= 1) {
      setIds([]);
      setSaved(fresh);
      setList((l) => ({ ...l, items: l.items.map((x) => ({ ...x, name: "" })) }));
      return;
    }
    const rest = list.items.filter((x) => x.id !== id);
    if (id !== list.active) return setList({ ...list, items: rest });
    const next = rest[rest.length - 1];
    setIds(next.ids ?? []);
    setSaved(next.saved ?? fresh);
    setList({ active: next.id, items: rest.map((x) => (x.id === next.id ? { id: x.id, name: x.name } : x)) });
  }, [list, fresh]);
  // With a valid code the itineraries are also kept on the server (for 5 days after the stay):
  // a phone with none of its own gets them back; otherwise every change is sent, a moment later.
  const { code, unlocked } = useGuestAccess();
  const synced = useRef("");
  const ready = useRef(""); // the code whose server copy has been checked: from then on changes are sent
  const [readyTick, setReadyTick] = useState(0);
  useEffect(() => {
    if (!isLoaded || !unlocked || !code || synced.current === code) return;
    synced.current = code;
    const done = () => {
      ready.current = code;
      setReadyTick((n) => n + 1);
    };
    const empty = list.items.length === 1 && ids.length === 0;
    if (!empty) return done();
    api
      .get("/guest/itineraries", { params: { code } })
      .then(({ data }) => {
        const got = (data?.itineraries ?? []) as { id: string; name: string; ids: string[]; days: number; mode: Mode; plan: Plan }[];
        if (!got.length) return;
        if (synced.current !== code) return;
        const items: Stored[] = got.map((x) => ({ id: x.id, name: x.name, ids: x.ids, saved: { days: x.days, mode: x.mode, smart: false, plan: x.plan, before: null } }));
        const act = items.find((x) => x.id === data.active) ?? items[0];
        setIds(act.ids ?? []);
        setSaved(act.saved ?? fresh);
        setList({ active: act.id, items: items.map((x) => (x.id === act.id ? { id: x.id, name: x.name } : x)) });
      })
      .catch(() => {})
      .finally(done);
  }, [isLoaded, unlocked, code, list.items.length, ids.length, fresh]);
  useEffect(() => {
    if (!isLoaded || !unlocked || !code || ready.current !== code) return;
    const all = list.items.map((x) => {
      const d = x.id === list.active ? { ids, saved } : { ids: x.ids ?? [], saved: x.saved ?? fresh };
      return { id: x.id, name: x.name, ids: d.ids, days: d.saved.days, mode: d.saved.mode, plan: d.saved.plan };
    });
    const t = setTimeout(() => {
      api.put("/guest/itineraries", { code, active: list.active, itineraries: all }).catch(() => {});
    }, 2500);
    return () => clearTimeout(t);
  }, [isLoaded, unlocked, code, list, ids, saved, fresh, readyTick]);

  const itineraries: ItinSummary[] = list.items.map((x) => ({ id: x.id, name: x.name, count: x.id === list.active ? ids.length : (x.ids ?? []).length }));

  return (
    <Ctx.Provider
      value={{ itineraries, activeId: list.active, select, create, duplicate, rename, removeItinerary, ids, toggle, remove, clear, has, plan: saved.plan, days: saved.days, mode: saved.mode, smart: saved.smart, setDays, setMode, place, move, setSmart, apply }}
    >
      {children}
    </Ctx.Provider>
  );
}

export const useItinerary = () => useContext(Ctx);
