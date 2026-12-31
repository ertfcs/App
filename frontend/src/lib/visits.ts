import { useEffect } from "react";
import { Platform } from "react-native";
import { storage } from "@/src/utils/storage";
import { api, TOKEN_KEY } from "./api";

const KEY = "visit_session_id";
/** Where this device's first visit came from (instagram, tiktok, google…), sent with a booking request. */
const CHANNEL_KEY = "visit_first_channel";

export async function firstChannel(): Promise<string | null> {
  return (await storage.getItem<string>(CHANNEL_KEY, "")) || null;
}
/** Set on the host's devices (admin login): their visits are never counted. */
const STAFF_KEY = "staff_device";

async function sessionId(): Promise<string> {
  let sid = await storage.getItem<string>(KEY, "");
  if (!sid) {
    sid = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    storage.setItem(KEY, sid);
  }
  return sid;
}

/** This device belongs to the host: stop counting it and remove its earlier visits from the statistics. */
export async function markStaffDevice(): Promise<void> {
  try {
    storage.setItem(STAFF_KEY, "1");
    await api.post("/admin/visits/staff-device", { session_id: await sessionId() });
  } catch {
    // best-effort
  }
}

// Records one anonymous visit per session/day for the admin statistics (never the host's own visits).
export function useTrackVisit() {
  useEffect(() => {
    (async () => {
      try {
        const sid = await sessionId();
        const isWeb = Platform.OS === "web" && typeof window !== "undefined";
        const path = isWeb ? window.location.pathname : "/app";
        if (path.startsWith("/admin")) return;
        // utm_source of the link that opened the site now (posts and bio links carry ?utm_source=instagram…)
        const utm = isWeb ? new URLSearchParams(window.location.search).get("utm_source") : null;
        if ((await storage.getItem<string>(STAFF_KEY, "")) === "1") return;
        if (await storage.secureGet<string>(TOKEN_KEY, "")) {
          // logged into the admin on this device: it is the host's
          await markStaffDevice();
          return;
        }
        const res = await api.post("/track/visit", {
          session_id: sid,
          path,
          referrer: isWeb ? document.referrer || null : Platform.OS,
          code: (await storage.getItem<string>("guest_code", "")) || null,
          utm: utm ? utm.slice(0, 40) : null,
        });
        // keep the first real source: a later direct visit must not hide that the guest came from Instagram
        const ch = res.data?.channel;
        if (ch && ch !== "diretto" && !(await storage.getItem<string>(CHANNEL_KEY, ""))) storage.setItem(CHANNEL_KEY, ch);
      } catch {
        // stats are best-effort
      }
    })();
  }, []);
}
