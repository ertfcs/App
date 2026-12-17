/**
 * Calendario ufficiale della raccolta differenziata di Trappeto (Comune di Trappeto / Agesp,
 * utenze domestiche, 7 aprile 2026 – 31 gennaio 2027). Il giorno indicato è quello del ritiro:
 * i rifiuti si mettono fuori la sera prima.
 * Regola fissa: lunedì, mercoledì e sabato organico; giovedì plastica; venerdì carta; domenica niente.
 * Il martedì cambia (vetro, indifferenziato, oppure ingombranti/sfalci solo su prenotazione).
 */
export const RACCOLTA_FROM = "2026-04-07";
export const RACCOLTA_TO = "2027-01-31";

const V = "Vetro", I = "Indifferenziato";
// Martedì: solo vetro e indifferenziato interessano agli ospiti (ingombranti e sfalci sono su prenotazione).
const TUESDAYS: Record<string, string> = {
  "2026-04-07": I, "2026-04-14": V, "2026-04-21": I,
  "2026-05-05": V, "2026-05-12": I, "2026-05-26": V,
  "2026-06-02": I, "2026-06-16": V, "2026-06-23": I,
  "2026-07-07": V, "2026-07-14": I, "2026-07-21": V, "2026-07-28": I,
  "2026-08-04": V, "2026-08-11": I, "2026-08-18": V, "2026-08-25": I,
  "2026-09-01": V, "2026-09-08": I, "2026-09-15": V, "2026-09-29": I,
  "2026-10-06": V, "2026-10-20": I, "2026-10-27": V,
  "2026-11-10": I, "2026-11-17": V,
  "2026-12-01": I, "2026-12-08": V, "2026-12-22": I, "2026-12-29": V,
  "2027-01-12": I, "2027-01-19": V,
};
const NO_COLLECTION = new Set(["2026-05-01", "2026-12-25", "2027-01-01"]);
// I pannolini si ritirano negli stessi giorni dell'organico, in un sacchetto a parte.
const ORG = ["Organico", "Pannolini"];
const BY_WEEKDAY: Record<number, string[]> = { 0: [], 1: ORG, 2: [], 3: ORG, 4: ["Plastica"], 5: ["Carta"], 6: ORG };

/** "YYYY-MM-DD" di oggi in Italia, spostato di `add` giorni. */
export function romeDate(add = 0, now = new Date()): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome" }).format(now);
  const d = new Date(today + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + add);
  return d.toISOString().slice(0, 10);
}

/** Ora in Italia (0–23). */
export function romeHour(now = new Date()): number {
  return Number(new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Rome", hour: "2-digit", hourCycle: "h23" }).format(now));
}

export const covered = (date: string) => date >= RACCOLTA_FROM && date <= RACCOLTA_TO;

/** Bidoni ritirati la mattina di `date` (null se fuori dal calendario). */
export function binsOn(date: string): string[] | null {
  if (!covered(date)) return null;
  if (NO_COLLECTION.has(date)) return [];
  const wd = new Date(date + "T12:00:00Z").getUTCDay();
  if (wd === 2) return TUESDAYS[date] ? [TUESDAYS[date]] : [];
  return BY_WEEKDAY[wd];
}

/** Da che ora si può esporre la sera prima del ritiro di `date`: 23:00 da giugno a settembre, altrimenti 20:00. */
export const outFrom = (date: string) => (date.slice(5, 7) >= "06" && date.slice(5, 7) <= "09" ? "23:00" : "20:00");
