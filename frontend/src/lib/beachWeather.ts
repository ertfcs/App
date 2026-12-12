import { windFromDegrees } from "./beaches";

// Current weather at Trappeto (Open-Meteo): the wind decides which beaches are recommended today.
export type Weather = { temp: number; windSpeed: number; windName: string; windLabel: string; uv: number; sunset: string };

export async function fetchWeather(): Promise<Weather> {
  const res = await fetch(
    "https://api.open-meteo.com/v1/forecast?latitude=38.0667&longitude=13.0333&current_weather=true&daily=sunset,uv_index_max&timezone=Europe%2FRome",
  );
  const data = await res.json();
  const w = windFromDegrees(data.current_weather.winddirection);
  return {
    temp: Math.round(data.current_weather.temperature),
    windSpeed: Math.round(data.current_weather.windspeed),
    windName: w.name,
    windLabel: w.label,
    uv: data.daily?.uv_index_max?.[0] ?? 6,
    sunset: data.daily?.sunset?.[0]?.split("T")[1] ?? "20:15",
  };
}
