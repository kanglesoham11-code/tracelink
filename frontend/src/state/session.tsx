import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, getToken, setToken } from "../lib/api";
import type { Tenant } from "../types";

interface Me {
  tenant_id: string;
  name: string;
  role: string;
  gln: string;
  tenant_type: string;
  expires_at: string;
}

interface SessionValue {
  me: Me | null;
  tenants: Tenant[];
  loading: boolean;
  login: (tenantId: string) => Promise<void>;
  logout: () => void;
  refreshTenants: () => Promise<void>;
}

const SessionContext = createContext<SessionValue>({
  me: null,
  tenants: [],
  loading: true,
  login: async () => undefined,
  logout: () => undefined,
  refreshTenants: async () => undefined,
});

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [loading, setLoading] = useState(true);

  const refreshTenants = useCallback(async () => {
    try {
      const payload = await api.get<{ tenants: Tenant[] }>("/auth/tenants");
      setTenants(payload.tenants);
    } catch {
      setTenants([]);
    }
  }, []);

  useEffect(() => {
    const boot = async () => {
      await refreshTenants();
      if (getToken()) {
        try {
          setMe(await api.get<Me>("/me"));
        } catch {
          setToken(null);
          setMe(null);
        }
      }
      setLoading(false);
    };
    void boot();
    const unauthorized = () => setMe(null);
    window.addEventListener("sentinel:unauthorized", unauthorized);
    return () => window.removeEventListener("sentinel:unauthorized", unauthorized);
  }, [refreshTenants]);

  const login = useCallback(async (tenantId: string) => {
    const payload = await api.post<{ access_token: string }>("/auth/login", { tenant_id: tenantId });
    setToken(payload.access_token);
    setMe(await api.get<Me>("/me"));
  }, []);

  const logout = useCallback(() => {
    setToken(null);
    setMe(null);
  }, []);

  const value = useMemo(
    () => ({ me, tenants, loading, login, logout, refreshTenants }),
    [me, tenants, loading, login, logout, refreshTenants],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  return useContext(SessionContext);
}
