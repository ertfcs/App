import type { TFunction } from "i18next";

/** Message to show for a failed API call.
 * Errors with a code (limits on bookings, too many requests) are translated; plain texts are shown as they are. */
export function apiErrorText(e: any, t: TFunction, fallback: string): string {
  const d = e?.response?.data?.detail;
  if (d && typeof d === "object" && typeof d.code === "string") {
    return t(`errors.${d.code}`, { max: d.max, defaultValue: d.message || fallback });
  }
  return typeof d === "string" && d ? d : fallback;
}
