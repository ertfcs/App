import React, { createContext, useContext, useEffect, useState, useCallback } from "react";
import { storage } from "@/src/utils/storage";
import { api, TOKEN_KEY } from "./api";
import { markStaffDevice } from "./visits";

export type Role = "admin" | "marketing";

const ROLE_KEY = "traap_admin_role";

type AuthState = {
  token: string | null;
  /** "marketing" sees only the marketing area (Marketing, Crescita, Google Business, Reel). */
  role: Role | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState>({
  token: null,
  role: null,
  loading: true,
  login: async () => {},
  logout: async () => {},
});

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [role, setRole] = useState<Role | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      const saved = await storage.secureGet<string>(TOKEN_KEY, "");
      let r: Role = ((await storage.secureGet<string>(ROLE_KEY, "")) as Role) || "admin";
      if (saved) {
        try {
          const me = await api.get("/auth/me");
          r = me.data?.role === "marketing" ? "marketing" : "admin";
          await storage.secureSet(ROLE_KEY, r);
        } catch (e: any) {
          if (e?.response?.status === 401) {
            await storage.secureRemove(TOKEN_KEY);
            await storage.secureRemove(ROLE_KEY);
            setToken(null);
            setLoading(false);
            return;
          }
        }
      }
      setToken(saved || null);
      setRole(saved ? r : null);
      setLoading(false);
      if (saved) markStaffDevice();
    })();
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const res = await api.post("/auth/login", { username, password });
    const t = res.data.token as string;
    const r: Role = res.data.role === "marketing" ? "marketing" : "admin";
    await storage.secureSet(TOKEN_KEY, t);
    await storage.secureSet(ROLE_KEY, r);
    setRole(r);
    setToken(t);
    markStaffDevice(); // the host's own visits are never counted
  }, []);

  const logout = useCallback(async () => {
    await storage.secureRemove(TOKEN_KEY);
    await storage.secureRemove(ROLE_KEY);
    setRole(null);
    setToken(null);
  }, []);

  return (
    <AuthContext.Provider value={{ token, role, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
