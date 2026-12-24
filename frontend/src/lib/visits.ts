import { useEffect } from "react";
import { Platform } from "react-native";
import { storage } from "@/src/utils/storage";
import { api, TOKEN_KEY } from "./api";

const KEY = "visit_session_id";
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
        if ((await storage.getItem<string>(STAFF_KEY, "")) === "1") return;
        if (await storage.secureGet<string>(TOKEN_KEY, "")) {
          // logged into the admin on this device: it is the host's
          await markStaffDevice();
          return;
        }
        await api.post("/track/visit", {
          session_id: sid,
          path,
          referrer: isWeb ? document.referrer || null : Platform.OS,
          code: (await storage.getItem<string>("guest_code", "")) || null,
        });
      } catch {
        // stats are best-effort
      }
    })();
  }, []);
}
