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
};

const OPEN_METEO =
  "https://api.open-meteo.com/v1/forecast?latitude=38.0667&longitude=13.0333&current_weather=true&daily=sunset,uv_index_max&timezone=Europe%2FRome";

type Raw = { temp: number; wind_speed: number; wind_dir: number; uv: number | null; sunset: string | null };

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
  return { temp: data.temp, windSpeed: data.wind_speed, windName: w.name, windLabel: w.label, uv: data.uv, sunset: data.sunset };
}
