import React, { createContext, useContext, useEffect, useState, useCallback } from "react";
import { storage } from "@/src/utils/storage";
import { api, TOKEN_KEY } from "./api";
import { markStaffDevice } from "./visits";

type AuthState = {
  token: string | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState>({
  token: null,
  loading: true,
  login: async () => {},
  logout: async () => {},
});

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      const saved = await storage.secureGet<string>(TOKEN_KEY, "");
      if (saved) {
        try {
          await api.get("/auth/me");
        } catch (e: any) {
          if (e?.response?.status === 401) {
            await storage.secureRemove(TOKEN_KEY);
            setToken(null);
            setLoading(false);
            return;
          }
        }
      }
      setToken(saved || null);
      setLoading(false);
      if (saved) markStaffDevice();
    })();
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const res = await api.post("/auth/login", { username, password });
    const t = res.data.token as string;
    await storage.secureSet(TOKEN_KEY, t);
    setToken(t);
    markStaffDevice(); // the host's own visits are never counted
  }, []);

  const logout = useCallback(async () => {
    await storage.secureRemove(TOKEN_KEY);
    setToken(null);
  }, []);

  return (
    <AuthContext.Provider value={{ token, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
