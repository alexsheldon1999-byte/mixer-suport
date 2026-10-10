import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { login as apiLogin, logout as apiLogout, me, type SessionUser } from "@/lib/api";

interface AuthState {
  user: SessionUser | null;
  loading: boolean;
  login: (username: string, password: string, code?: string) => Promise<SessionUser>;
  logout: () => Promise<void>;
  /** Перечитать сессию: открытие и закрытие смены меняют роль наблюдателя. */
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<SessionUser | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    me()
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);

  const value: AuthState = {
    user,
    loading,
    login: async (username, password, code) => {
      const u = await apiLogin(username, password, code);
      setUser(u);
      return u;
    },
    logout: async () => {
      await apiLogout().catch(() => {});
      setUser(null);
    },
    refresh: async () => {
      await me().then(setUser).catch(() => {});
    },
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}

export function homeFor(role: SessionUser["role"]) {
  if (role === "superuser") return "/overview";
  // У менеджера инвайтов нет ни дашборда, ни обращений — его работа здесь.
  if (role === "manager") return "/invites";
  // Аналитик начинает со списка игроков: там видно всю картину сразу, а
  // поиск по нику нужен точечно и живёт отдельной вкладкой.
  if (role === "analyst") return "/players";
  // Судья видит одну страницу — поиск. Меню ему не нужно, и вести его некуда.
  if (role === "judge") return "/verify";
  return "/dashboard";
}
