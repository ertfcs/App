import { api } from "./api";
import { windFromDegrees } from "./beaches";

// Current weather at Trappeto: the wind decides which beaches are recommended today.
// First our server (it asks Open-Meteo at most every 10 minutes for all guests); if it cannot answer
// (Open-Meteo may refuse the hosting's shared address), the guest's browser asks Open-Meteo directly.
// A missing value stays null (never invented).
export type Weather = {
  temp: number;
  windSpeed: number;
  windName: string;
  windLabel: string;
  uv: number | null;
  sunset: string | null;
  /** Wind (and waves when known) in each zone of the provinces of Palermo and Trapani. Empty if not available. */
  zones: ZoneWeather[];
};

export type ZoneWeather = {
  id: string;
  name: string;
  lat: number;
  lng: number;
  temp: number | null;
  windSpeed: number;
  windName: string;
  windLabel: string;
  /** Significant wave height in metres; null when the sea model did not answer. */
  wave: number | null;
};

type RawZone = { id: string; name: string; lat: number; lng: number; temp: number | null; wind_speed: number; wind_dir: number; wave_height: number | null };

const OPEN_METEO =
  "https://api.open-meteo.com/v1/forecast?latitude=38.0667&longitude=13.0333&current_weather=true&daily=sunset,uv_index_max&timezone=Europe%2FRome";

type Raw = { temp: number; wind_speed: number; wind_dir: number; uv: number | null; sunset: string | null; zones?: RawZone[] };

async function fromServer(): Promise<Raw> {
  const { data } = await api.get<Raw>("/beaches/weather");
  return data;
}

async function fromBrowser(): Promise<Raw> {
  const res = await fetch(OPEN_METEO);
  if (!res.ok) throw new Error(`Open-Meteo ${res.status}`);
  const d = await res.json();
  const cw = d?.current_weather;
  if (!cw || typeof cw.temperature !== "number" || typeof cw.winddirection !== "number") throw new Error("Open-Meteo: no data");
  const uv = d.daily?.uv_index_max?.[0];
  const sunset = d.daily?.sunset?.[0];
  return {
    temp: Math.round(cw.temperature),
    wind_speed: Math.round(cw.windspeed),
    wind_dir: cw.winddirection,
    uv: typeof uv === "number" ? Math.round(uv) : null,
    sunset: typeof sunset === "string" && sunset.includes("T") ? sunset.split("T")[1].slice(0, 5) : null,
  };
}

export async function fetchWeather(): Promise<Weather> {
  let data: Raw;
  try {
    data = await fromServer();
  } catch {
    data = await fromBrowser();
  }
  const w = windFromDegrees(data.wind_dir);
  const zones: ZoneWeather[] = (data.zones ?? []).map((z) => {
    const zw = windFromDegrees(z.wind_dir);
    return { id: z.id, name: z.name, lat: z.lat, lng: z.lng, temp: z.temp, windSpeed: z.wind_speed, windName: zw.name, windLabel: zw.label, wave: z.wave_height };
  });
  return { temp: data.temp, windSpeed: data.wind_speed, windName: w.name, windLabel: w.label, uv: data.uv, sunset: data.sunset, zones };
}

/** The zone whose weather point is closest to a beach or town. */
export function nearestZone(zones: ZoneWeather[], lat: number, lng: number): ZoneWeather | undefined {
  if (!zones.length || !lat || !lng) return undefined;
  const k = Math.cos((lat * Math.PI) / 180);
  let best = zones[0];
  let bestD = Infinity;
  for (const z of zones) {
    const d = (z.lat - lat) ** 2 + ((z.lng - lng) * k) ** 2;
    if (d < bestD) {
      bestD = d;
      best = z;
    }
  }
  return best;
}

/** Sea state from the wave height (Douglas scale, simplified): key for the "ui.beaches.sea_*" texts. */
export function seaState(wave: number | null): "calm" | "slight" | "moderate" | "rough" | null {
  if (wave == null) return null;
  if (wave < 0.1) return "calm";
  if (wave < 0.5) return "slight";
  if (wave < 1.25) return "moderate";
  return "rough";
}

/** Wind and waves at one beach (its own coordinates). Missing values stay null. */
export type PointWeather = {
  temp: number | null;
  windSpeed: number | null;
  windName: string;
  windLabel: string;
  /** Wave height in metres from the sea model (cells of a few km); null when not available. */
  wave: number | null;
};

type RawPoint = { lat: number; lng: number; temp: number | null; wind_speed: number | null; wind_dir: number | null; wave_height: number | null };

/** Key of a point, rounded to 3 decimals (about 100 m), the same on the server. */
export function pointKey(lat: number, lng: number): string {
  return `${Number(lat.toFixed(3))},${Number(lng.toFixed(3))}`;
}

/** The guest's browser asks Open-Meteo directly (wind, then waves), when our server cannot answer. */
async function pointsFromBrowser(keys: string[]): Promise<RawPoint[]> {
  const ll = keys.map((k) => k.split(",").map(Number));
  const lats = ll.map((p) => p[0]).join(",");
  const lngs = ll.map((p) => p[1]).join(",");
  const res = await fetch(
    `https://api.open-meteo.com/v1/forecast?latitude=${lats}&longitude=${lngs}&current=temperature_2m,wind_speed_10m,wind_direction_10m&timezone=Europe%2FRome&forecast_days=1`,
  );
  if (!res.ok) throw new Error(`Open-Meteo ${res.status}`);
  const w = await res.json();
  const winds: any[] = Array.isArray(w) ? w : [w];
  let waves: any[] = [];
  try {
    const rw = await fetch(`https://marine-api.open-meteo.com/v1/marine?latitude=${lats}&longitude=${lngs}&current=wave_height`);
    if (rw.ok) {
      const j = await rw.json();
      waves = Array.isArray(j) ? j : [j];
    }
  } catch {
    // waves are a plus: the beaches keep their wind without them
  }
  const num = (v: unknown) => (typeof v === "number" ? v : null);
  return ll.map(([lat, lng], i) => {
    const cur = winds[i]?.current ?? {};
    const wave = num(waves[i]?.current?.wave_height);
    const temp = num(cur.temperature_2m);
    const speed = num(cur.wind_speed_10m);
    return {
      lat,
      lng,
      temp: temp == null ? null : Math.round(temp),
      wind_speed: speed == null ? null : Math.round(speed),
      wind_dir: num(cur.wind_direction_10m),
      wave_height: wave == null ? null : Math.round(wave * 10) / 10,
    };
  });
}

/** Wind and waves at every beach: one request to our server (readings kept there for one hour);
 *  if it cannot answer, the guest's browser asks Open-Meteo directly. */
export async function fetchPointWeather(points: { lat: number; lng: number }[]): Promise<Map<string, PointWeather>> {
  const keys = [...new Set(points.filter((p) => p.lat && p.lng).map((p) => pointKey(p.lat, p.lng)))].sort();
  const out = new Map<string, PointWeather>();
  if (!keys.length) return out;
  let data: RawPoint[];
  try {
    data = (await api.get<RawPoint[]>("/beaches/weather/points", { params: { pts: keys.join(";") } })).data ?? [];
    if (!data.length) throw new Error("no data");
  } catch {
    data = await pointsFromBrowser(keys);
  }
  for (const r of data ?? []) {
    const w = r.wind_dir != null ? windFromDegrees(r.wind_dir) : { name: "", label: "" };
    out.set(pointKey(r.lat, r.lng), { temp: r.temp, windSpeed: r.wind_speed, windName: w.name, windLabel: w.label, wave: r.wave_height });
  }
  return out;
}
