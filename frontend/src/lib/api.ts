const TOKEN_KEY = "sentinel.token";
const DEFAULT_API_BASE_URL = import.meta.env.PROD
  ? "https://sentinel-api-qn8x.onrender.com"
  : "";
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? DEFAULT_API_BASE_URL)
  .trim()
  .replace(/\/+$/, "");

function buildApiUrl(path: string): string {
  const cleanPath = path.replace(/^\/+/, "");
  const apiPath = cleanPath ? `/api/${cleanPath}` : "/api";
  return API_BASE_URL ? `${API_BASE_URL}${apiPath}` : apiPath;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string>),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(buildApiUrl(path), { ...init, headers });
  if (response.status === 401) {
    setToken(null);
    window.dispatchEvent(new CustomEvent("sentinel:unauthorized"));
  }
  if (!response.ok) {
    let detail = response.statusText || `HTTP ${response.status}`;
    try {
      const body = await response.json();
      const parsed = typeof body?.detail === "string" ? body.detail : body?.detail ? JSON.stringify(body.detail) : "";
      if (parsed) detail = parsed;
    } catch {
      /* keep status text or HTTP status fallback */
    }
    throw new ApiError(detail, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
};
