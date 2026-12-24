// Itinerary maths: visit lengths, transfers between places and the "smart itinerary"
// (places split by area, one area a day, each day in the most convenient order).
// Times come from the road table built on the server (openrouteservice); without it they are
// estimated from the straight-line distance. Everything here is plain functions, no UI.

export type Slot = "m" | "p" | "s";
export type At = { d: number; s: Slot };
export type Mode = "car" | "foot";
export type BestTime = "" | "morning" | "afternoon" | "evening";
export type Place = { id: string; lat: number; lng: number; duration?: string; best_time?: BestTime | string };
export type Routes = {
  ids: string[];
  home: [number, number];
  car?: { s: (number | null)[][]; m: (number | null)[][] };
  foot?: { s: (number | null)[][]; m: (number | null)[][] };
};
export type Leg = { kind: Mode; sec: number; m: number; approx: boolean; tooFar: boolean };

export const HOME_FALLBACK: [number, number] = [38.067737, 13.036429]; // Via G. Rossini 40, Trappeto
export const SLOTS: Slot[] = ["m", "p", "s"];
const WALK_ALWAYS_M = 1000; // shorter than this, nobody takes the car
const WALK_MAX_M = 3500; // longer than this, walking is not a sensible plan
const PARKING_S = 10 * 60;
const ZONE_KM = 15;
const MORNING_HOURS = 4; // roughly 9:00–13:00
const DAY_HOURS = 8; // morning + afternoon

/** Visit length in hours from the free text of the place card ("1–2 ore", "Mezza giornata", "30 minuti"). */
export function visitHours(text?: string): number {
  const t = (text || "").toLowerCase();
  if (!t.trim()) return 1;
  if (/mezza giornata|half a day|half day/.test(t)) return 4;
  if (/(una|intera|1) giornata|full day|whole day/.test(t)) return 8;
  const m = t.match(/(\d+(?:[.,]\d+)?)(?:\s*[–-]\s*(\d+(?:[.,]\d+)?))?\s*(min|ora|ore|h)/);
  if (!m) return 1;
  const a = parseFloat(m[1].replace(",", "."));
  const b = m[2] ? parseFloat(m[2].replace(",", ".")) : a;
  const v = (a + b) / 2;
  return m[3].startsWith("min") ? v / 60 : v;
}

export function km(a: [number, number], b: [number, number]): number {
  const R = Math.PI / 180;
  const x = (b[1] - a[1]) * R * Math.cos(((a[0] + b[0]) / 2) * R);
  const y = (b[0] - a[0]) * R;
  return 6371 * Math.hypot(x, y);
}

/** Transfers between places: from the road table when it has the pair, else estimated. */
export function makeTravel(routes: Routes | null | undefined, places: Record<string, Place>) {
  const home: [number, number] = routes?.home && routes.home.length === 2 ? routes.home : HOME_FALLBACK;
  const index: Record<string, number> = {};
  (routes?.ids ?? []).forEach((id, i) => (index[id] = i));
  const pos = (id: string): [number, number] => (id === "home" ? home : [places[id]?.lat ?? home[0], places[id]?.lng ?? home[1]]);
  const table = (mode: Mode, a: string, b: string) => {
    const t = routes?.[mode];
    const i = index[a], j = index[b];
    if (!t || i === undefined || j === undefined) return null;
    const s = t.s[i]?.[j], m = t.m[i]?.[j];
    return s == null || m == null ? null : { sec: s, m };
  };
  const estimate = (mode: Mode, a: string, b: string) => {
    const d = km(pos(a), pos(b)) * 1300; // metres along real streets, about 30% more than straight
    return { sec: mode === "foot" ? d / (4000 / 3600) : d / (50000 / 3600), m: d };
  };

  function leg(a: string, b: string, mode: Mode): Leg {
    if (a === b) return { kind: "foot", sec: 0, m: 0, approx: false, tooFar: false };
    const foot = table("foot", a, b);
    const footM = foot?.m ?? estimate("foot", a, b).m;
    if (footM <= WALK_ALWAYS_M || mode === "foot") {
      if (footM <= WALK_MAX_M || mode === "car") {
        const f = foot ?? estimate("foot", a, b);
        return { kind: "foot", sec: f.sec, m: f.m, approx: !foot, tooFar: false };
      }
    }
    const car = table("car", a, b);
    const c = car ?? estimate("car", a, b);
    return { kind: "car", sec: c.sec + PARKING_S, m: c.m, approx: !car, tooFar: mode === "foot" };
  }
  return { leg, pos, home };
}

type Travel = ReturnType<typeof makeTravel>;

/** One tour through the places starting at `from`: the best order for up to 8 places, else nearest place first, then crossings removed (2-opt). */
function tour(ids: string[], from: string, cost: (a: string, b: string) => number): string[] {
  // up to 8 places: every order is tried and the one with the least travel wins (no zig-zag)
  if (ids.length > 1 && ids.length <= 8) {
    const n = ids.length;
    const start = ids.map((x) => cost(from, x));
    const c = ids.map((a) => ids.map((b) => cost(a, b)));
    let best = Infinity;
    let bestPath: number[] = [];
    const path: number[] = [];
    const used = new Array(n).fill(false);
    const go = (sum: number) => {
      if (sum >= best - 1e-6) return;
      if (path.length === n) { best = sum; bestPath = path.slice(); return; }
      const last = path[path.length - 1];
      for (let i = 0; i < n; i++) {
        if (used[i]) continue;
        used[i] = true; path.push(i);
        go(sum + (last === undefined ? start[i] : c[last][i]));
        path.pop(); used[i] = false;
      }
    };
    go(0);
    return bestPath.map((i) => ids[i]);
  }
  const out: string[] = [];
  let cur = from;
  const rest = ids.slice();
  while (rest.length) {
    rest.sort((a, b) => cost(cur, a) - cost(cur, b));
    cur = rest.shift()!;
    out.push(cur);
  }
  for (let improved = true, guard = 0; improved && guard < 50; guard++) {
    improved = false;
    for (let i = 0; i < out.length - 1; i++)
      for (let j = i + 1; j < out.length; j++) {
        const A = i ? out[i - 1] : from, B = out[i], C = out[j], D = out[j + 1];
        const before = cost(A, B) + (D ? cost(C, D) : 0);
        const after = cost(A, C) + (D ? cost(B, D) : 0);
        if (after < before - 1) {
          out.splice(i, j - i + 1, ...out.slice(i, j + 1).reverse());
          improved = true;
        }
      }
  }
  return out;
}

/** The smart itinerary: returns the places in order and the day / time of day of each. */
export function smartPlan(ids: string[], days: number, places: Record<string, Place>, travel: Travel, mode: Mode) {
  const H = (g: string[]) => g.reduce((a, id) => a + visitHours(places[id]?.duration), 0);
  const p = (id: string) => travel.pos(id);
  const cost = (a: string, b: string) => travel.leg(a, b, mode).sec;
  const dist = (a: string[], b: string[]) => Math.min(...a.flatMap((x) => b.map((y) => km(p(x), p(y)))));
  // 1. areas: a place within 15 km of another joins its area
  let zones: string[][] = [];
  for (const id of ids) {
    const z = zones.find((z) => z.some((o) => km(p(id), p(o)) < ZONE_KM));
    if (z) z.push(id);
    else zones.push([id]);
  }
  // 2. as many groups as days: join the two closest areas, or split the longest day in two halves
  while (zones.length > days) {
    let bi = 0, bj = 1, bd = Infinity;
    for (let i = 0; i < zones.length; i++)
      for (let j = i + 1; j < zones.length; j++) {
        const d = km(p(zones[i][0]), p(zones[j][0]));
        if (d < bd) [bd, bi, bj] = [d, i, j];
      }
    zones[bi] = zones[bi].concat(zones[bj]);
    zones.splice(bj, 1);
  }
  function splitHeaviest() {
    // split the day with the most hours in two: around its two farthest places, then even out the hours
    zones.sort((a, b) => H(b) - H(a));
    const g = zones[0];
    if (g.length < 2) return;
    let sa = g[0], sb = g[1], far = -1;
    for (const x of g) for (const y of g) if (km(p(x), p(y)) > far) [far, sa, sb] = [km(p(x), p(y)), x, y];
    let A = g.filter((x) => km(p(x), p(sa)) <= km(p(x), p(sb)));
    let B = g.filter((x) => !A.includes(x));
    for (let guard = 0; guard < g.length; guard++) {
      const [big, small] = H(A) >= H(B) ? [A, B] : [B, A];
      if (big.length < 2) break;
      // the place of the fuller half that lies closest to the other half moves over, if that evens things out
      const cand = big.slice().sort((x, y) => Math.min(...small.map((o) => km(p(x), p(o)))) - Math.min(...small.map((o) => km(p(y), p(o)))))[0];
      const h = visitHours(places[cand]?.duration);
      if (Math.abs(H(big) - h - (H(small) + h)) >= Math.abs(H(big) - H(small))) break;
      if (big === A) { A = A.filter((x) => x !== cand); B = [...B, cand]; } else { B = B.filter((x) => x !== cand); A = [...A, cand]; }
    }
    zones.splice(0, 1, A, B);
  }
  // a day is split only when it does not fit: about 8 hours of visits and moves between the places
  const load = (g: string[]) => {
    const r = tour(g, g[0], cost);
    return H(g) + r.reduce((a, id, i) => a + (i ? cost(r[i - 1], id) : 0), 0) / 3600;
  };
  while (zones.length < days) {
    zones.sort((a, b) => load(b) - load(a));
    if (load(zones[0]) <= DAY_HOURS) break;
    const n = zones.length;
    splitHeaviest();
    if (zones.length === n) break;
  }
  // a day with almost nothing (an isolated place) joins the nearest area when another day is overfull,
  // and that overfull day is split instead
  for (let guard = 0; guard < 10 && zones.length > 1; guard++) {
    zones.sort((a, b) => H(a) - H(b));
    const light = zones[0], heavy = zones[zones.length - 1];
    if (H(light) >= 3 || H(heavy) <= 9 || heavy.length < 2) break;
    const others = zones.slice(1);
    const near = others.reduce((best, z) => (dist(light, z) < dist(light, best) ? z : best), others[0]);
    if (dist(light, near) > 40) break;
    near.push(...light);
    zones.shift();
    const before = zones.length;
    splitHeaviest();
    if (zones.length === before) break;
  }
  zones = zones.filter((z) => z.length);
  zones.sort((a, b) => km(travel.home, p(a[0])) - km(travel.home, p(b[0])));
  // 3. each day: a tour from the apartment
  const order: string[] = [];
  const plan: Record<string, At> = {};
  zones.forEach((g, di) => {
    const d = di + 1;
    let r = tour(g, "home", cost);
    // places the host marked "evening" close the day, in the order of a short walk or drive among them
    const evening = r.filter((x) => places[x]?.best_time === "evening" && g.length > 1);
    r = r.filter((x) => !evening.includes(x));
    r = [...r, ...tour(evening, r.length ? r[r.length - 1] : "home", cost)];
    const daytime = r.filter((x) => !evening.includes(x));
    // the morning fills first (about 4 hours of visits and moves); what does not fit goes to the afternoon
    let t = 0;
    let afternoon = false;
    daytime.forEach((id, i) => {
      const h = visitHours(places[id]?.duration) + (i ? cost(daytime[i - 1], id) / 3600 : 0);
      const best = places[id]?.best_time;
      if (!afternoon && t > 0 && t + h > MORNING_HOURS + 0.25) afternoon = true;
      plan[id] = { d, s: best === "morning" ? "m" : best === "afternoon" ? "p" : afternoon ? "p" : "m" };
      t += h;
    });
    for (const id of r) if (evening.includes(id)) plan[id] = { d, s: "s" };
    // keep the tour order inside each time of day
    for (const s of SLOTS) order.push(...r.filter((id) => plan[id]?.s === s));
  });
  return { order, plan };
}

/** Places in the order they are visited: day by day, morning to evening, then those not placed yet. */
export function visitOrder(ids: string[], plan: Record<string, At | undefined>, days: number): string[] {
  const out: string[] = [];
  for (let d = 1; d <= days; d++) for (const s of SLOTS) out.push(...ids.filter((id) => plan[id]?.d === d && plan[id]?.s === s));
  return out.concat(ids.filter((id) => !out.includes(id)));
}

/** Kilometres and hours of a day (visits + transfers, leaving from and returning to the apartment). */
export function dayStats(dayIds: string[], places: Record<string, Place>, travel: Travel, mode: Mode) {
  if (!dayIds.length) return { km: 0, hours: 0, legs: [] as Leg[] };
  const legs = dayIds.map((id, i) => travel.leg(i ? dayIds[i - 1] : "home", id, mode));
  const back = travel.leg(dayIds[dayIds.length - 1], "home", mode);
  const metres = legs.reduce((a, l) => a + l.m, 0) + back.m;
  const secs = legs.reduce((a, l) => a + l.sec, 0) + back.sec;
  const visits = dayIds.reduce((a, id) => a + visitHours(places[id]?.duration), 0);
  return { km: Math.round(metres / 1000), hours: visits + secs / 3600, legs };
}

/** "5 min", "1 h 20 min". */
export function fmtMinutes(sec: number): string {
  const m = Math.max(1, Math.round(sec / 60 / (sec > 1800 ? 5 : 1)) * (sec > 1800 ? 5 : 1));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}

/** "350 m", "4,2 km", "41 km". */
export function fmtDistance(m: number, lang = "it"): string {
  if (m < 950) return `${Math.max(50, Math.round(m / 50) * 50)} m`;
  const k = m / 1000;
  return `${k < 10 ? k.toLocaleString(lang, { maximumFractionDigits: 1 }) : Math.round(k)} km`;
}
