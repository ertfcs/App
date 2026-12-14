import { api } from "./api";
import { windFromDegrees } from "./beaches";

// Current weather at Trappeto: the wind decides which beaches are recommended today.
// Our server asks Open-Meteo at most every 10 minutes for all guests; a missing value stays null (never invented).
export type Weather = {
  temp: number;
  windSpeed: number;
  windName: string;
  windLabel: string;
  uv: number | null;
  sunset: string | null;
};

export async function fetchWeather(): Promise<Weather> {
  const { data } = await api.get<{ temp: number; wind_speed: number; wind_dir: number; uv: number | null; sunset: string | null }>(
    "/beaches/weather",
  );
  const w = windFromDegrees(data.wind_dir);
  return { temp: data.temp, windSpeed: data.wind_speed, windName: w.name, windLabel: w.label, uv: data.uv, sunset: data.sunset };
}
