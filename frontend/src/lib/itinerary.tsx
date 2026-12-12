import React, { createContext, useContext, useEffect, useState, useCallback, useRef } from "react";
import { storage } from "@/src/utils/storage";
import type { At, Mode } from "./planner";

const KEY = "my_itinerary"; // the chosen places, in order (kept as before)
const PLAN_KEY = "my_itinerary_plan"; // days, time of day of each place, walking or car, smart on/off

export type Plan = Record<string, At | undefined>;
type Saved = { days: number; mode: Mode; smart: boolean; plan: Plan; before?: { ids: string[]; plan: Plan } | null };

type ItinCtx = {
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
  ids: [], toggle: noop, remove: noop, clear: noop, has: () => false, plan: {}, days: 1, mode: "car", smart: false,
  setDays: noop, setMode: noop, place: noop, move: noop, setSmart: noop, apply: noop,
});

export function ItineraryProvider({ children }: { children: React.ReactNode }) {
  const [ids, setIds] = useState<string[]>([]);
  const [saved, setSaved] = useState<Saved>({ days: 1, mode: "car", smart: false, plan: {}, before: null });
  const loaded = useRef(false);

  useEffect(() => {
    (async () => {
      const list = (await storage.getItem<any>(KEY, [])) as string[] | null;
      const p = (await storage.getItem<any>(PLAN_KEY, null)) as Partial<Saved> | null;
      setIds(Array.isArray(list) ? list : []);
      if (p && typeof p === "object") setSaved((d) => ({ ...d, ...p }));
      loaded.current = true;
    })();
  }, []);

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
  const move = useCallback(
    (id: string, dir: -1 | 1) => {
      setIds((prev) => {
        const at = saved.plan[id];
        const same = prev.filter((x) => (at ? saved.plan[x]?.d === at.d && saved.plan[x]?.s === at.s : !saved.plan[x]));
        const k = same.indexOf(id);
        const other = same[k + dir];
        if (!other) return prev;
        const next = prev.slice();
        const a = next.indexOf(id), b = next.indexOf(other);
        [next[a], next[b]] = [next[b], next[a]];
        return next;
      });
    },
    [saved.plan],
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

  return (
    <Ctx.Provider
      value={{ ids, toggle, remove, clear, has, plan: saved.plan, days: saved.days, mode: saved.mode, smart: saved.smart, setDays, setMode, place, move, setSmart, apply }}
    >
      {children}
    </Ctx.Provider>
  );
}

export const useItinerary = () => useContext(Ctx);
