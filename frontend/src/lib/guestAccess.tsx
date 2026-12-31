import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { AppState, Platform } from "react-native";
import { storage } from "@/src/utils/storage";
import { api } from "@/src/lib/api";

// One guest code unlocks every guest section (places, beaches, food, festivals, itinerary PDF).
// A code is valid only for a time window (booking: until 23:59 of the check-out day; host codes: start and end
// chosen in the admin). The section locks itself again when the window ends, even with the page open.
const KEY = "guest_code";
const KEY_EXP = "guest_code_expires";
const RECHECK_MS = 5 * 60 * 1000;
const MAX_TIMER_MS = 2 ** 31 - 1;

type AccessCtx = {
  code: string;
  unlocked: boolean;
  /** When the code stops working (ISO), if known. */
  expiresAt: string;
  /** True once a remembered code has run out (cleared when a new code is entered). */
  expired: boolean;
  /** Checks the code with the server; on success it is remembered on this device. Throws with the server message. */
  unlock: (code: string) => Promise<void>;
  lock: () => void;
};
const Ctx = createContext<AccessCtx>({ code: "", unlocked: false, expiresAt: "", expired: false, unlock: async () => {}, lock: () => {} });

export function GuestAccessProvider({ children }: { children: React.ReactNode }) {
  const [code, setCode] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [expired, setExpired] = useState(false);
  const codeRef = useRef("");
  codeRef.current = code;

  const forget = useCallback((ran_out: boolean) => {
    setCode("");
    setExpiresAt("");
    setExpired(ran_out);
    storage.setItem(KEY, "");
    storage.setItem(KEY_EXP, "");
  }, []);

  const remember = useCallback((c: string, exp?: string) => {
    setCode(c);
    setExpiresAt(exp || "");
    setExpired(false);
    storage.setItem(KEY, c);
    storage.setItem(KEY_EXP, exp || "");
  }, []);

  // Ask the server again; only a clear "no" locks (offline keeps the code until its known end).
  const recheck = useCallback(async (c: string) => {
    if (!c) return;
    try {
      const r = await api.post("/verify-code", { code: c });
      if (codeRef.current === c) remember(c, r.data?.expires_at);
    } catch (e: any) {
      const status = e?.response?.status;
      if (status === 403 || status === 400) forget(true);
    }
  }, [forget, remember]);

  useEffect(() => {
    (async () => {
      const saved = await storage.getItem<string>(KEY, "");
      if (!saved) return;
      const exp = await storage.getItem<string>(KEY_EXP, "");
      if (exp && Date.parse(exp) <= Date.now()) return forget(true);
      setCode(saved);
      setExpiresAt(exp || "");
      recheck(saved);
    })();
  }, [forget, recheck]);

  // Lock exactly when the window ends.
  useEffect(() => {
    if (!code || !expiresAt) return;
    const ms = Date.parse(expiresAt) - Date.now();
    if (!(ms < MAX_TIMER_MS)) return;
    const id = setTimeout(() => forget(true), Math.max(0, ms) + 500);
    return () => clearTimeout(id);
  }, [code, expiresAt, forget]);

  // Re-check now and then, and when the guest comes back to the page/app (the host may have changed the code).
  useEffect(() => {
    if (!code) return;
    const id = setInterval(() => recheck(codeRef.current), RECHECK_MS);
    const onBack = () => recheck(codeRef.current);
    let sub: { remove: () => void } | undefined;
    if (Platform.OS === "web" && typeof document !== "undefined") {
      const h = () => document.visibilityState === "visible" && onBack();
      document.addEventListener("visibilitychange", h);
      sub = { remove: () => document.removeEventListener("visibilitychange", h) };
    } else {
      const s = AppState.addEventListener("change", (st) => st === "active" && onBack());
      sub = { remove: () => s.remove() };
    }
    return () => {
      clearInterval(id);
      sub?.remove();
    };
  }, [code, recheck]);

  const unlock = useCallback(async (raw: string) => {
    const c = raw.trim().toUpperCase();
    const r = await api.post("/verify-code", { code: c });
    remember(c, r.data?.expires_at);
  }, [remember]);

  const lock = useCallback(() => forget(false), [forget]);

  return <Ctx.Provider value={{ code, unlocked: !!code, expiresAt, expired, unlock, lock }}>{children}</Ctx.Provider>;
}

export const useGuestAccess = () => useContext(Ctx);
