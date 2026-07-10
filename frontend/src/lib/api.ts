import { logout } from "./auth";

export class ApiError extends Error {}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers || {}),
    },
  });
  if (res.status === 401 || res.status === 403) {
    logout();
    throw new ApiError("Сессия истекла");
  }
  let data: any = null;
  try {
    data = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok || (data && data.ok === false)) {
    throw new ApiError(data?.detail || res.statusText || "Ошибка запроса");
  }
  return data as T;
}

// --- Types (mirror the FastAPI payloads) ---

export type TicketStatus = "new" | "reacted" | "answered";
export type SourceType = "direct" | "comment";

export interface Ticket {
  id: number;
  ticket_code: string | null;
  source_type: SourceType;
  status: TicketStatus;
  display_name: string;
  username?: string | null;
  user_id?: number | string | null;
  user_message_text: string | null;
  received_at_utc: string | null;
  created_at_utc?: string | null;
  is_overdue: boolean;
  support_url?: string | null;
}

export interface TicketEvent {
  time: string;
  type: string;
  text: string | null;
  url: string | null;
}

// --- Auth ---

export async function getSession() {
  const res = await fetch("/admin/me", { credentials: "same-origin" });
  if (!res.ok) return null;
  return (await res.json()) as { role: "support" | "broadcast" };
}

export async function login(username: string, password: string) {
  const res = await fetch("/admin/token", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  const data = await res.json();
  if (!res.ok) throw new ApiError(data.detail || "Ошибка входа");
  return data as { role: "support" | "broadcast" };
}

// --- Tickets ---

export function getTickets() {
  return request<{ ok: true; tickets: Ticket[] }>("/admin/api/tickets");
}

export function closeTicket(id: number) {
  return request<{ ok: true }>(`/admin/api/tickets/${id}/close`, { method: "POST" });
}

export function getTicketMessages(id: number) {
  return request<{ ok: true; ticket: Ticket; events: TicketEvent[] }>(
    `/admin/api/tickets/${id}/messages`
  );
}

// --- Broadcast ---

export interface BroadcastPayload {
  text: string;
  usernames: string[];
  direct_chat_id: number | null;
  dry_run: boolean;
  delay_seconds: number;
}

export function broadcast(payload: BroadcastPayload) {
  return request<any>("/admin/api/broadcast/by-usernames", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
